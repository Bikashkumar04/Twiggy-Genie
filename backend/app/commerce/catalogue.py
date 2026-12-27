from collections import defaultdict
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.commerce.dietary import OrderDietPolicy, matches_policy
from backend.app.commerce.eligibility import CATALOGUE_ALLERGENS, allergen_labels, avoids_allergens
from backend.app.commerce.errors import CommerceError
from backend.app.commerce.eta import delivery_destination, distance_km, travel_minutes
from backend.app.models import Dish, Restaurant, UserProfile
from backend.app.commerce.pricing import DELIVERY_FEE_PAISE
from backend.app.profiles import Allergen, Diet, normalize_city

SearchText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class MenuFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: SearchText | None = None
    diet: Diet | None = None
    exclude_allergens: list[Allergen] = Field(default_factory=list, max_length=40)
    servings: int = Field(default=1, ge=1, le=99)
    max_price: int | None = Field(default=None, ge=0)
    max_eta_minutes: int | None = Field(default=None, ge=0)
    min_spice: int = Field(default=0, ge=0, le=5)
    max_spice: int = Field(default=5, ge=0, le=5)
    use_saved_budget: bool = True
    sort: Literal["recommended", "top_rated", "nearby", "quick", "price"] = "recommended"


class SearchFilters(MenuFilters):
    cuisine: SearchText | None = None
    min_rating: float = Field(default=0, ge=0, le=5)
    limit: int = Field(default=20, ge=1, le=50)
    offset: int = Field(default=0, ge=0)


class RestaurantSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    open_hours: str
    price_band: int


class MenuItem(BaseModel):
    id: str
    name: str
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    price_paise: int
    prep_minutes: int
    eta_minutes: int
    spice_level: int
    rating: float


class RestaurantMatch(BaseModel):
    restaurant: RestaurantSummary
    matching_dish: MenuItem
    compatible_dish_count: int | None = None
    starting_price_paise: int | None = None
    distance_km: float | None = None
    distance_estimated: bool = False


class RestaurantMenu(BaseModel):
    restaurant: RestaurantSummary
    dishes: list[MenuItem]


def city_restaurants(session: Session, city: str) -> list[Restaurant]:
    city = normalize_city(city)
    names = ["bengaluru", "bangalore"] if city == "bengaluru" else [city]
    statement = select(Restaurant).where(func.lower(func.trim(Restaurant.city)).in_(names))
    return list(session.scalars(statement))


def catalogue_allergens(profile: UserProfile, filters: MenuFilters, policy: OrderDietPolicy | None) -> set[str]:
    return allergen_labels([*profile.allergens, *filters.exclude_allergens, *(policy.allergens if policy else [])])


def check_catalogue_allergens(profile: UserProfile, filters: MenuFilters, policy: OrderDietPolicy | None = None) -> None:
    if catalogue_allergens(profile, filters, policy) - CATALOGUE_ALLERGENS:
        raise CommerceError("unsupported_allergen", "The catalogue cannot verify an allergen in your profile or request", 422)


def matching_dishes(
    restaurant: Restaurant,
    dishes: list[Dish],
    travel_time: int,
    profile: UserProfile,
    filters: MenuFilters,
    policy: OrderDietPolicy | None = None,
) -> list[MenuItem]:
    price_limit = (profile.budget_paise - DELIVERY_FEE_PAISE) // filters.servings if filters.use_saved_budget else None
    if filters.max_price is not None:
        explicit_limit = filters.max_price * 100
        price_limit = explicit_limit if price_limit is None else min(price_limit, explicit_limit)
    if policy:
        limits = [value for value in (price_limit, policy.max_item_price_paise) if value is not None]
        if policy.budget_paise is not None:
            minimum = (policy.budget_paise - DELIVERY_FEE_PAISE) // filters.servings
            limits.append(minimum)
        price_limit = min(limits) if limits else None

    query = filters.query.casefold() if filters.query else ""
    restaurant_matches = any(
        query in value.casefold() for value in (restaurant.name, restaurant.cuisine)
    )
    allergens = catalogue_allergens(profile, filters, policy)
    matches = []
    for dish in dishes:
        eta = dish.prep_minutes + travel_time
        if (
            not matches_policy(dish, profile.diet, filters.diet, policy)
            or not avoids_allergens(dish, allergens)
            or (price_limit is not None and dish.price_paise > price_limit)
            or not filters.min_spice <= dish.spice_level <= filters.max_spice
            or (filters.max_eta_minutes is not None and eta > filters.max_eta_minutes)
            or (policy is not None and (
                (policy.max_eta_minutes is not None and eta > policy.max_eta_minutes)
                or (policy.min_spice is not None and dish.spice_level < policy.min_spice)
                or (policy.max_spice is not None and dish.spice_level > policy.max_spice)
            ))
            or (not restaurant_matches and query not in dish.name.casefold())
        ):
            continue
        matches.append(
            MenuItem(
                id=dish.id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                allergens=dish.allergens,
                price_paise=dish.price_paise,
                prep_minutes=dish.prep_minutes,
                eta_minutes=eta,
                spice_level=dish.spice_level,
                rating=dish.rating,
            )
        )
    jain_search = policy.diet == "jain" if policy else filters.diet == "jain" or profile.diet == "jain"
    return sorted(matches, key=lambda dish: (
        dish.price_paise if filters.sort == "price" else 0,
        -dish.rating if jain_search or filters.sort == "top_rated" else 0,
        dish.eta_minutes, dish.price_paise, dish.id,
    ))


def search_restaurants(
    session: Session, profile: UserProfile, filters: SearchFilters, policy: OrderDietPolicy | None = None,
) -> list[RestaurantMatch]:
    check_catalogue_allergens(profile, filters, policy)
    restaurants = city_restaurants(session, profile.city)
    destination = delivery_destination(profile, restaurants)
    if destination is None:
        return []

    cuisine = filters.cuisine.casefold() if filters.cuisine else None
    candidates = [
        restaurant
        for restaurant in restaurants
        if restaurant.is_open
        and restaurant.rating >= filters.min_rating
        and (cuisine is None or cuisine == restaurant.cuisine.casefold())
    ]
    if not candidates:
        return []

    dishes_by_restaurant = defaultdict(list)
    candidate_ids = [restaurant.id for restaurant in candidates]
    for dish in session.scalars(select(Dish).where(Dish.restaurant_id.in_(candidate_ids))):
        dishes_by_restaurant[dish.restaurant_id].append(dish)

    results = []
    for restaurant in candidates:
        dishes = matching_dishes(
            restaurant,
            dishes_by_restaurant[restaurant.id],
            travel_minutes(restaurant, destination),
            profile,
            filters,
            policy,
        )
        if dishes:
            results.append(
                RestaurantMatch(
                    restaurant=RestaurantSummary.model_validate(restaurant),
                    matching_dish=dishes[0],
                    compatible_dish_count=len(dishes),
                    starting_price_paise=min(dish.price_paise for dish in dishes),
                    distance_km=round(distance_km(restaurant, destination), 2),
                    distance_estimated=profile.latitude is None,
                )
            )
    jain_search = policy.diet == "jain" if policy else filters.diet == "jain" or profile.diet == "jain"
    results.sort(key=lambda match: (
        match.matching_dish.price_paise if filters.sort == "price" else 0,
        (match.distance_km or 0) if filters.sort == "nearby" else 0,
        match.matching_dish.eta_minutes if filters.sort in ("nearby", "quick") else 0,
        -match.matching_dish.rating if jain_search or filters.sort == "top_rated" else 0,
        -match.restaurant.rating, match.matching_dish.eta_minutes,
        -(match.compatible_dish_count or 0), match.distance_km or 0, match.restaurant.id,
    ))
    return results[filters.offset:filters.offset + filters.limit]


def get_menu(
    session: Session, profile: UserProfile, restaurant_id: str, filters: MenuFilters, policy: OrderDietPolicy | None = None,
) -> RestaurantMenu | None:
    check_catalogue_allergens(profile, filters, policy)
    restaurants = city_restaurants(session, profile.city)
    restaurant = next((row for row in restaurants if row.id.casefold() == restaurant_id.strip().casefold()), None)
    destination = delivery_destination(profile, restaurants)
    if restaurant is None or destination is None:
        return None

    dishes = list(session.scalars(select(Dish).where(Dish.restaurant_id == restaurant.id)))
    return RestaurantMenu(
        restaurant=RestaurantSummary.model_validate(restaurant),
        dishes=matching_dishes(
            restaurant, dishes, travel_minutes(restaurant, destination), profile, filters, policy,
        ),
    )
