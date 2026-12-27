from collections.abc import Mapping
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.commerce.catalogue import city_restaurants
from backend.app.commerce.dietary import OrderDietPolicy, matches_policy, stricter_policy, validate_cart_policy
from backend.app.commerce.eligibility import allergen_labels, avoids_allergens
from backend.app.commerce.errors import CommerceError
from backend.app.commerce.eta import delivery_destination, travel_minutes
from backend.app.models import Cart, CartItem, Dish, Restaurant, UserProfile
from backend.app.commerce.pricing import DELIVERY_FEE_PAISE
from backend.app.profiles import Allergen, Budget, Diet, normalize_city

MAX_QUANTITY = 99


class CartConstraints(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_total: Budget | None = None
    max_item_price: Budget | None = None
    diet: Diet | None = None
    exclude_allergens: list[Allergen] = Field(default_factory=list, max_length=40)
    max_eta_minutes: int | None = Field(default=None, ge=0)
    min_spice: int | None = Field(default=None, ge=0, le=5)
    max_spice: int | None = Field(default=None, ge=0, le=5)


class CartEdit(CartConstraints):
    operation: Literal["add", "set", "remove", "replace"] = "add"
    dish_id: str = Field(min_length=1, max_length=20)
    quantity: int | None = Field(default=None, strict=True, ge=1, le=MAX_QUANTITY)
    replacement_dish_id: str | None = Field(default=None, min_length=1, max_length=20)

    @model_validator(mode="after")
    def validate_operation(self) -> Self:
        if self.operation == "replace":
            if self.replacement_dish_id is None or self.replacement_dish_id == self.dish_id:
                raise ValueError("Replacement requires a different replacement_dish_id")
        elif self.replacement_dish_id is not None:
            raise ValueError("replacement_dish_id is only valid for replace")
        if self.operation == "set" and self.quantity is None:
            raise ValueError("set requires quantity")
        if self.operation == "remove" and self.quantity is not None:
            raise ValueError("remove takes no quantity")
        if self.operation == "remove" and self.max_total is not None:
            raise ValueError("remove takes no budget override")
        return self


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price_paise: int
    subtotal_paise: int


class CartView(BaseModel):
    version: int
    budget_paise: int
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    items: list[CartLine] = Field(default_factory=list)
    subtotal_paise: int = 0
    delivery_fee_paise: int = 0
    total_paise: int = 0
    eta_minutes: int | None = None
    dietary_order: OrderDietPolicy | None = None


def lock_profile(session: Session, user_id: UUID) -> UserProfile:
    profile = session.get(UserProfile, user_id, with_for_update=True, populate_existing=True)
    if profile is None:
        raise CommerceError("profile_not_found", "Profile not found", 404)
    return profile


def load_cart_items(session: Session, user_id: UUID) -> dict[str, CartItem]:
    items = session.scalars(select(CartItem).where(CartItem.user_id == user_id))
    return {item.dish_id: item for item in items}


def proposed_quantities(items: Mapping[str, CartItem], edit: CartEdit) -> dict[str, int]:
    quantities = {dish_id: item.quantity for dish_id, item in items.items()}
    old_quantity = quantities.get(edit.dish_id, 0)
    if edit.operation == "add":
        quantities[edit.dish_id] = old_quantity + (edit.quantity or 1)
    else:
        if not old_quantity:
            raise CommerceError("cart_item_not_found", "Dish is not in the cart", 404)
        if edit.operation == "set":
            assert edit.quantity is not None
            quantities[edit.dish_id] = edit.quantity
        else:
            del quantities[edit.dish_id]
            if edit.operation == "replace":
                replacement = edit.replacement_dish_id
                assert replacement is not None
                quantities[replacement] = quantities.get(replacement, 0) + (edit.quantity or old_quantity)
    if any(quantity > MAX_QUANTITY for quantity in quantities.values()):
        raise CommerceError("quantity_limit", f"Each dish is limited to {MAX_QUANTITY} per cart")
    return quantities


def get_cart_menu(
    session: Session, quantities: dict[str, int], *, lock: bool
) -> tuple[Restaurant, list[Dish]]:
    restaurant_ids = set(session.scalars(
        select(Dish.restaurant_id).where(Dish.id.in_(quantities)).distinct()
    ))
    if not restaurant_ids:
        raise CommerceError("dish_not_found", "Dish not found", 404)
    if len(restaurant_ids) != 1:
        raise CommerceError("mixed_restaurants", "A cart can only contain dishes from one restaurant")
    # Lock the restaurant before its dishes, matching the catalogue import's write order.
    restaurant = session.get(
        Restaurant, restaurant_ids.pop(), with_for_update={"read": True} if lock else None,
        populate_existing=lock,
    )
    if restaurant is None:
        raise CommerceError("restaurant_not_found", "Restaurant not found", 404)
    statement = select(Dish).where(Dish.id.in_(quantities)).order_by(Dish.id)
    if lock:
        statement = statement.with_for_update(read=True).execution_options(populate_existing=True)
    dishes = list(session.scalars(statement))
    if len(dishes) != len(quantities):
        raise CommerceError("dish_not_found", "Dish not found", 404)
    if any(dish.restaurant_id != restaurant.id for dish in dishes):
        raise CommerceError("catalogue_changed", "The menu changed. Try again")
    return restaurant, dishes


def validate_eligibility(
    profile: UserProfile, restaurant: Restaurant, dishes: list[Dish], edit: CartConstraints | None = None,
    policy: OrderDietPolicy | None = None,
) -> None:
    if normalize_city(restaurant.city) != normalize_city(profile.city):
        raise CommerceError("restaurant_outside_city", "Restaurant is outside your city")
    if not restaurant.is_open:
        raise CommerceError("restaurant_closed", "Restaurant is closed")
    allergens = allergen_labels([*profile.allergens, *(edit.exclude_allergens if edit else []), *(policy.allergens if policy else [])])
    for dish in dishes:
        if not matches_policy(dish, profile.diet, edit.diet if edit else None, policy):
            raise CommerceError("diet_conflict", f"Dish {dish.id} conflicts with your diet")
        if not avoids_allergens(dish, allergens):
            raise CommerceError("allergen_conflict", f"Dish {dish.id} does not meet your allergen profile")
        if edit and edit.min_spice is not None and dish.spice_level < edit.min_spice:
            raise CommerceError("spice_conflict", f"Dish {dish.id} is milder than requested")
        if edit and edit.max_spice is not None and dish.spice_level > edit.max_spice:
            raise CommerceError("spice_conflict", f"Dish {dish.id} is spicier than requested")
        if edit and edit.max_item_price is not None and dish.price_paise > edit.max_item_price * 100:
            raise CommerceError("item_budget_exceeded", f"Dish {dish.id} exceeds the per-dish budget")
        if policy:
            if policy.max_item_price_paise is not None and dish.price_paise > policy.max_item_price_paise:
                raise CommerceError("item_budget_exceeded", f"Dish {dish.id} exceeds the per-dish budget")
            if (policy.min_spice is not None and dish.spice_level < policy.min_spice) or (
                policy.max_spice is not None and dish.spice_level > policy.max_spice
            ):
                raise CommerceError("spice_conflict", f"Dish {dish.id} conflicts with the order's spice limits")


def describe_cart(
    session: Session,
    profile: UserProfile,
    quantities: dict[str, int],
    version: int,
    budget_limit_paise: int | None = None,
    *,
    validate: bool = False,
    edit: CartConstraints | None = None,
    policy: OrderDietPolicy | None = None,
) -> CartView:
    budget = profile.budget_paise
    if budget_limit_paise is not None:
        budget = budget_limit_paise
    if policy and policy.budget_paise is not None:
        budget = min(budget, policy.budget_paise)
    if not quantities:
        return CartView(version=version, budget_paise=budget)

    restaurant, dishes = get_cart_menu(session, quantities, lock=validate)
    if validate:
        validate_eligibility(profile, restaurant, dishes, edit, policy)

    lines = [
        CartLine(
            dish_id=dish.id,
            name=dish.name,
            quantity=quantities[dish.id],
            unit_price_paise=dish.price_paise,
            subtotal_paise=dish.price_paise * quantities[dish.id],
        )
        for dish in dishes
    ]
    subtotal = sum(line.subtotal_paise for line in lines)
    total = subtotal + DELIVERY_FEE_PAISE
    if validate and total > budget:
        raise CommerceError(
            "budget_exceeded",
            f"The total including delivery exceeds the budget by ₹{(total - budget) / 100:,.2f}. Try a smaller quantity or a lower-priced dish.",
        )
    destination = delivery_destination(profile, city_restaurants(session, profile.city))
    eta = None
    if destination is not None:
        eta = max(dish.prep_minutes for dish in dishes) + travel_minutes(restaurant, destination)
    if validate and edit and edit.max_eta_minutes is not None and (eta is None or eta > edit.max_eta_minutes):
        raise CommerceError("eta_exceeded", "The cart exceeds the requested delivery time")
    if validate and policy and policy.max_eta_minutes is not None and (eta is None or eta > policy.max_eta_minutes):
        raise CommerceError("eta_exceeded", "The cart exceeds the requested delivery time")
    return CartView(
        version=version,
        budget_paise=budget,
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        items=lines,
        subtotal_paise=subtotal,
        delivery_fee_paise=DELIVERY_FEE_PAISE,
        total_paise=total,
        eta_minutes=eta,
        dietary_order=policy,
    )


def view_cart(session: Session, profile: UserProfile) -> CartView:
    cart = session.get(Cart, profile.user_id, with_for_update={"read": True})
    if cart is None:
        return CartView(version=0, budget_paise=profile.budget_paise)
    quantities = {dish_id: item.quantity for dish_id, item in load_cart_items(session, cart.user_id).items()}
    return describe_cart(session, profile, quantities, cart.version, cart.budget_limit_paise, policy=stored_policy(cart))


def stored_policy(cart: Cart | None) -> OrderDietPolicy | None:
    return OrderDietPolicy.model_validate(cart.dietary_order) if cart is not None and cart.dietary_order else None


def edit_cart(session: Session, user_id: UUID, edit: CartEdit, policy: OrderDietPolicy | None = None) -> CartView:
    profile = lock_profile(session, user_id)
    cart = session.get(Cart, user_id, with_for_update=True)
    items = load_cart_items(session, user_id) if cart is not None else {}
    quantities = proposed_quantities(items, edit)
    stored = stored_policy(cart)
    if edit.operation == "remove":
        policy = stored
    else:
        if items:
            validate_cart_policy(stored, policy)
        if policy:
            policy = stricter_policy(stored, policy)
    version = (cart.version if cart else 0) + 1
    budget_limit = cart.budget_limit_paise if cart else None
    if edit.max_total is not None:
        budget_limit = edit.max_total * 100
    if not quantities:
        budget_limit = None
        policy = None
    requires_validation = any(
        dish_id not in items or quantity > items[dish_id].quantity
        for dish_id, quantity in quantities.items()
    )
    result = describe_cart(session, profile, quantities, version, budget_limit, validate=requires_validation, edit=edit, policy=policy)
    save_cart_contents(session, user_id, cart, items, quantities, version, budget_limit, policy)
    return result


def save_cart_contents(
    session: Session, user_id: UUID, cart: Cart | None, items: dict[str, CartItem],
    quantities: dict[str, int], version: int, budget_limit: int | None, policy: OrderDietPolicy | None = None,
) -> None:
    dietary_order = policy.model_dump(mode="json") if policy else None
    if cart is None:
        cart = Cart(user_id=user_id, version=version, budget_limit_paise=budget_limit, dietary_order=dietary_order)
        session.add(cart)
        session.flush()
    else:
        cart.version = version
        cart.budget_limit_paise = budget_limit
        cart.dietary_order = dietary_order
    for dish_id, item in items.items():
        if dish_id in quantities:
            item.quantity = quantities[dish_id]
        else:
            session.delete(item)
    for dish_id in quantities.keys() - items.keys():
        session.add(CartItem(user_id=user_id, dish_id=dish_id, quantity=quantities[dish_id]))
