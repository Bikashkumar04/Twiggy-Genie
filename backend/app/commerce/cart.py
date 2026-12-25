from collections.abc import Mapping
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.commerce.catalogue import city_restaurants
from backend.app.commerce.errors import CommerceError
from backend.app.commerce.eta import delivery_destination, travel_minutes
from backend.app.models import Cart, CartItem, Dish, Restaurant, UserProfile

DELIVERY_FEE_PAISE = 3_000
MAX_QUANTITY = 99


class CartEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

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
        return self


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price_paise: int
    subtotal_paise: int


class CartView(BaseModel):
    version: int
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    items: list[CartLine] = Field(default_factory=list)
    subtotal_paise: int = 0
    delivery_fee_paise: int = 0
    total_paise: int = 0
    eta_minutes: int | None = None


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
            quantities[edit.dish_id] = edit.quantity
        else:
            del quantities[edit.dish_id]
            if edit.operation == "replace":
                replacement = edit.replacement_dish_id
                quantities[replacement] = quantities.get(replacement, 0) + (edit.quantity or old_quantity)
    if any(quantity > MAX_QUANTITY for quantity in quantities.values()):
        raise CommerceError("quantity_limit", f"Each dish is limited to {MAX_QUANTITY} per cart")
    return quantities


def describe_cart(
    session: Session, profile: UserProfile, quantities: dict[str, int], version: int
) -> CartView:
    if not quantities:
        return CartView(version=version)

    dishes = list(session.scalars(select(Dish).where(Dish.id.in_(quantities)).order_by(Dish.id)))
    if len(dishes) != len(quantities):
        raise CommerceError("dish_not_found", "Dish not found", 404)
    restaurant_id = dishes[0].restaurant_id
    if any(dish.restaurant_id != restaurant_id for dish in dishes):
        raise CommerceError("mixed_restaurants", "A cart can only contain dishes from one restaurant")
    restaurant = session.get(Restaurant, restaurant_id)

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
    destination = delivery_destination(profile, city_restaurants(session, profile.city))
    eta = None
    if destination is not None:
        eta = max(dish.prep_minutes for dish in dishes) + travel_minutes(restaurant, destination)
    return CartView(
        version=version,
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        items=lines,
        subtotal_paise=subtotal,
        delivery_fee_paise=DELIVERY_FEE_PAISE,
        total_paise=subtotal + DELIVERY_FEE_PAISE,
        eta_minutes=eta,
    )


def view_cart(session: Session, profile: UserProfile) -> CartView:
    cart = session.get(Cart, profile.user_id, with_for_update={"read": True})
    if cart is None:
        return CartView(version=0)
    quantities = {dish_id: item.quantity for dish_id, item in load_cart_items(session, cart.user_id).items()}
    return describe_cart(session, profile, quantities, cart.version)


def edit_cart(session: Session, user_id: UUID, edit: CartEdit) -> CartView:
    profile = lock_profile(session, user_id)
    cart = session.get(Cart, user_id, with_for_update=True)
    items = load_cart_items(session, user_id) if cart is not None else {}
    quantities = proposed_quantities(items, edit)
    version = (cart.version if cart else 0) + 1
    result = describe_cart(session, profile, quantities, version)

    if cart is None:
        cart = Cart(user_id=user_id, version=version)
        session.add(cart)
        session.flush()
    else:
        cart.version = version
    for dish_id, item in items.items():
        if dish_id in quantities:
            item.quantity = quantities[dish_id]
        else:
            session.delete(item)
    for dish_id in quantities.keys() - items.keys():
        session.add(CartItem(user_id=user_id, dish_id=dish_id, quantity=quantities[dish_id]))
    return result
