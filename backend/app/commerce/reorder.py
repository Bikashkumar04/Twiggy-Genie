from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.commerce.cart import (
    MAX_QUANTITY, CartConstraints, CartView, describe_cart, get_cart_menu, load_cart_items,
    lock_profile, save_cart_contents, validate_eligibility,
)
from backend.app.commerce.catalogue import city_restaurants
from backend.app.commerce.errors import CommerceError
from backend.app.commerce.eta import delivery_destination, travel_minutes
from backend.app.commerce.orders import ACTIVE_STATUSES, get_owned_order
from backend.app.commerce.pricing import DELIVERY_FEE_PAISE
from backend.app.models import Cart, Dish, OrderItem, Restaurant


class ReorderLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    previous_price_paise: int
    current_price_paise: int | None = None
    outcome: Literal["added", "skipped"]
    reason: str | None = None


class ReorderResult(BaseModel):
    cart: CartView
    lines: list[ReorderLine]


def reorder(session: Session, user_id: UUID, order_id: UUID, constraints: CartConstraints | None = None) -> ReorderResult:
    profile = lock_profile(session, user_id)
    cart = session.get(Cart, user_id, with_for_update=True)
    order = get_owned_order(session, user_id, order_id, write=False)
    if cart is not None and cart.dietary_order:
        raise CommerceError("separate_dietary_order", "Finish or empty your temporary dietary cart before reordering a past meal")
    if order.status in ACTIVE_STATUSES:
        raise CommerceError("order_still_active", "Reorder is available once the original order has ended")
    old_lines = list(session.scalars(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.dish_id)))
    items = load_cart_items(session, user_id) if cart else {}
    quantities = {dish_id: item.quantity for dish_id, item in items.items()}
    version = cart.version if cart else 0
    budget_limit = cart.budget_limit_paise if cart else None
    if constraints and constraints.max_total is not None:
        budget_limit = constraints.max_total * 100
    budget = profile.budget_paise if budget_limit is None else budget_limit
    if quantities:
        existing_restaurant, _ = get_cart_menu(session, quantities, lock=False)
        if existing_restaurant.id != order.restaurant_id:
            raise CommerceError("mixed_restaurants", "Remove items from the other restaurant before reordering")

    restaurant = session.get(Restaurant, order.restaurant_id, with_for_update={"read": True}, populate_existing=True)
    dishes = {
        dish.id: dish for dish in session.scalars(
            select(Dish).where(Dish.id.in_({*quantities, *(line.dish_id for line in old_lines)}))
            .order_by(Dish.id).with_for_update(read=True).execution_options(populate_existing=True)
        )
    }
    subtotal = sum(dishes[dish_id].price_paise * quantity for dish_id, quantity in quantities.items())
    destination = delivery_destination(profile, city_restaurants(session, profile.city))
    travel = travel_minutes(restaurant, destination) if restaurant is not None and destination is not None else None
    results = []
    for line in old_lines:
        dish = dishes.get(line.dish_id)
        result = ReorderLine(
            dish_id=line.dish_id, name=line.name, quantity=line.quantity, previous_price_paise=line.unit_price_paise,
            current_price_paise=dish.price_paise if dish is not None and dish.restaurant_id == order.restaurant_id else None,
            outcome="skipped",
        )
        results.append(result)
        if restaurant is None or result.current_price_paise is None or dish is None:
            result.reason = "This dish is no longer available from the restaurant"
            continue
        try:
            validate_eligibility(profile, restaurant, [dish], constraints)
        except CommerceError as error:
            result.reason = str(error)
            continue
        quantity = quantities.get(dish.id, 0) + line.quantity
        added_cost = dish.price_paise * line.quantity
        if not 1 <= line.quantity <= quantity <= MAX_QUANTITY:
            result.reason = f"The cart allows up to {MAX_QUANTITY} of each dish"
        elif subtotal + added_cost + DELIVERY_FEE_PAISE > budget:
            result.reason = "This quantity would exceed your current budget including delivery"
        elif constraints and constraints.max_eta_minutes is not None and (
            travel is None or dish.prep_minutes + travel > constraints.max_eta_minutes
        ):
            result.reason = "This dish exceeds your requested delivery time"
        else:
            quantities[dish.id] = quantity
            subtotal += added_cost
            result.outcome = "added"

    if any(line.outcome == "added" for line in results):
        updated = describe_cart(session, profile, quantities, version + 1, budget_limit, validate=True, edit=constraints)
        save_cart_contents(session, user_id, cart, items, quantities, updated.version, budget_limit)
    else:
        updated = describe_cart(session, profile, quantities, version, cart.budget_limit_paise if cart else None)
    return ReorderResult(cart=updated, lines=results)
