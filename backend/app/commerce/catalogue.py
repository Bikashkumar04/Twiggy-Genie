from collections import defaultdict
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.commerce.eligibility import CATALOGUE_ALLERGENS, allergen_labels, avoids_allergens, meets_diet
from backend.app.commerce.errors import CommerceError
from backend.app.commerce.eta import delivery_destination, travel_minutes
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


class RestaurantMenu(BaseModel):
    restaurant: RestaurantSummary
    dishes: list[MenuItem]


def city_restaurants(session: Session, city: str) -> list[Restaurant]:
    city = normalize_city(city)
    names = ["bengaluru", "bangalore"] if city == "bengaluru" else [city]
    statement = select(Restaurant).where(func.lower(func.trim(Restaurant.city)).in_(names))
    return list(session.scalars(statement))


def check_catalogue_allergens(profile: UserProfile, filters: MenuFilters) -> None:
    if allergen_labels([*profile.allergens, *filters.exclude_allergens]) - CATALOGUE_ALLERGENS:
        raise CommerceError("unsupported_allergen", "The catalogue cannot verify an allergen in your profile or request", 422)


def matching_dishes(
    restaurant: Restaurant,
    dishes: list[Dish],
    travel_time: int,
    profile: UserProfile,
    filters: MenuFilters,
) -> list[MenuItem]:
    price_limit = (profile.budget_paise - DELIVERY_FEE_PAISE) // filters.servings
    if filters.max_price is not None:
        price_limit = min(price_limit, filters.max_price * 100)

    query = filters.query.casefold() if filters.query else ""
    restaurant_matches = any(
        query in value.casefold() for value in (restaurant.name, restaurant.cuisine)
    )
    allergens = allergen_labels([*profile.allergens, *filters.exclude_allergens])
    matches = []
    for dish in dishes:
        eta = dish.prep_minutes + travel_time
        if (
            not meets_diet(dish, profile.diet)
            or (filters.diet is not None and not meets_diet(dish, filters.diet))
            or not avoids_allergens(dish, allergens)
            or dish.price_paise > price_limit
            or dish.spice_level < filters.min_spice
            or (filters.max_eta_minutes is not None and eta > filters.max_eta_minutes)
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
    jain_search = filters.diet == "jain" or profile.diet == "jain"
    return sorted(matches, key=lambda dish: (
        -dish.rating if jain_search else 0, dish.eta_minutes, dish.price_paise, dish.id,
    ))


def search_restaurants(
    session: Session, profile: UserProfile, filters: SearchFilters
) -> list[RestaurantMatch]:
    check_catalogue_allergens(profile, filters)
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
        )
        if dishes:
            results.append(
                RestaurantMatch(
                    restaurant=RestaurantSummary.model_validate(restaurant),
                    matching_dish=dishes[0],
                )
            )
    jain_search = filters.diet == "jain" or profile.diet == "jain"
    results.sort(key=lambda match: (
        -match.matching_dish.rating if jain_search else 0,
        -match.restaurant.rating, match.matching_dish.eta_minutes, match.restaurant.id,
    ))
    return results[filters.offset:filters.offset + filters.limit]


def get_menu(
    session: Session, profile: UserProfile, restaurant_id: str, filters: MenuFilters
) -> RestaurantMenu | None:
    check_catalogue_allergens(profile, filters)
    restaurants = city_restaurants(session, profile.city)
    restaurant = next((row for row in restaurants if row.id.casefold() == restaurant_id.strip().casefold()), None)
    destination = delivery_destination(profile, restaurants)
    if restaurant is None or destination is None:
        return None

    dishes = list(session.scalars(select(Dish).where(Dish.restaurant_id == restaurant.id)))
    return RestaurantMenu(
        restaurant=RestaurantSummary.model_validate(restaurant),
        dishes=matching_dishes(
            restaurant, dishes, travel_minutes(restaurant, destination), profile, filters
        ),
    )
