from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.app.commerce.cart import CartConstraints, CartView, describe_cart, load_cart_items, lock_profile, stored_policy
from backend.app.commerce.dietary import OrderDietPolicy, stricter_policy, validate_cart_policy
from backend.app.commerce.errors import CommerceError
from backend.app.commerce.orders import ACCEPTANCE_DELAY, DeliveryDetails, OrderStatus, record_status
from backend.app.models import Cart, CartItem, Order, OrderConfirmation, OrderItem, UserProfile
from backend.app.profiles import valid_address

CONFIRMATION_LIFETIME = timedelta(minutes=5)
HIGH_VALUE_THRESHOLD_PAISE = 200_000


class CheckoutQuote(BaseModel):
    cart: CartView
    delivery: DeliveryDetails
    constraints: CartConstraints | None = None


class OrderPreview(BaseModel):
    confirmation_id: UUID
    expires_at: datetime
    additional_confirmation_required: bool
    cart: CartView


class PlaceOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: UUID
    challenge_id: UUID | None = None


class AdditionalConfirmation(BaseModel):
    status: Literal["additional_confirmation_required"] = "additional_confirmation_required"
    confirmation_id: UUID
    challenge_id: UUID
    expires_at: datetime
    total_paise: int


class PlacedOrder(BaseModel):
    status: Literal["PLACED"] = "PLACED"
    order_id: UUID
    restaurant_id: str
    total_paise: int
    eta_minutes: int
    placed_at: datetime


def lock_checkout_cart(session: Session, user_id: UUID) -> tuple[UserProfile, Cart]:
    profile = lock_profile(session, user_id)
    cart = session.get(Cart, user_id, with_for_update=True)
    if cart is None:
        raise CommerceError("empty_cart", "Add a dish before checking out")
    return profile, cart


def quote_cart(
    session: Session, profile: UserProfile, cart: Cart, constraints: CartConstraints | None = None,
    policy: OrderDietPolicy | None = None,
) -> CheckoutQuote:
    if profile.address is not None and not valid_address(profile.address):
        raise CommerceError("invalid_delivery_address", "Confirm your delivery address before checkout")
    quantities = {
        dish_id: item.quantity for dish_id, item in load_cart_items(session, cart.user_id).items()
    }
    if not quantities:
        raise CommerceError("empty_cart", "Add a dish before checking out")
    stored = stored_policy(cart)
    validate_cart_policy(stored, policy)
    if policy is not None:
        policy = stricter_policy(stored, policy)
    budget_limit = cart.budget_limit_paise
    if constraints and constraints.max_total is not None:
        budget_limit = constraints.max_total * 100
    cart_view = describe_cart(session, profile, quantities, cart.version, budget_limit, validate=True, edit=constraints, policy=policy)
    return CheckoutQuote(cart=cart_view, delivery=DeliveryDetails.model_validate(profile), constraints=constraints)


def preview_order(
    session: Session, user_id: UUID, constraints: CartConstraints | None = None, policy: OrderDietPolicy | None = None,
) -> OrderPreview:
    profile, cart = lock_checkout_cart(session, user_id)
    quote = quote_cart(session, profile, cart, constraints, policy)
    confirmation_id = uuid4()
    expires_at = datetime.now(timezone.utc) + CONFIRMATION_LIFETIME
    session.add(
        OrderConfirmation(
            id=confirmation_id,
            user_id=user_id,
            cart_version=cart.version,
            quote=quote.model_dump(mode="json"),
            expires_at=expires_at,
        )
    )
    return OrderPreview(
        confirmation_id=confirmation_id,
        expires_at=expires_at,
        additional_confirmation_required=quote.cart.total_paise > HIGH_VALUE_THRESHOLD_PAISE,
        cart=quote.cart,
    )


def get_confirmation(
    session: Session, user_id: UUID, confirmation_id: UUID
) -> OrderConfirmation:
    statement = select(OrderConfirmation).where(
        OrderConfirmation.id == confirmation_id, OrderConfirmation.user_id == user_id
    ).with_for_update()
    confirmation = session.scalar(statement)
    if confirmation is None:
        raise CommerceError("confirmation_not_found", "Checkout confirmation not found", 404)
    if confirmation.consumed_at is not None:
        raise CommerceError("confirmation_used", "Checkout confirmation has already been used")
    return confirmation


def create_order_snapshot(
    session: Session, user_id: UUID, confirmation: OrderConfirmation,
    quote: CheckoutQuote, now: datetime,
) -> Order:
    cart = quote.cart
    assert cart.restaurant_id and cart.restaurant_name and cart.eta_minutes is not None
    order = Order(
        id=uuid4(),
        user_id=user_id,
        confirmation_id=confirmation.id,
        restaurant_id=cart.restaurant_id,
        restaurant_name=cart.restaurant_name,
        status=OrderStatus.PLACED,
        subtotal_paise=cart.subtotal_paise,
        delivery_fee_paise=cart.delivery_fee_paise,
        total_paise=cart.total_paise,
        eta_minutes=cart.eta_minutes,
        delivery=quote.delivery.model_dump(mode="json"),
        placed_at=now,
    )
    session.add(order)
    session.flush()
    session.add_all(
        OrderItem(
            order_id=order.id, dish_id=line.dish_id, name=line.name,
            quantity=line.quantity, unit_price_paise=line.unit_price_paise,
        )
        for line in cart.items
    )
    record_status(session, order, OrderStatus.PLACED, now, now + ACCEPTANCE_DELAY)
    return order


def place_order(
    session: Session, user_id: UUID, data: PlaceOrder, policy: OrderDietPolicy | None = None,
) -> PlacedOrder | AdditionalConfirmation:
    profile, cart = lock_checkout_cart(session, user_id)
    confirmation = get_confirmation(session, user_id, data.confirmation_id)
    if confirmation.expires_at <= datetime.now(timezone.utc):
        raise CommerceError("confirmation_expired", "Preview the order again")
    if confirmation.cart_version != cart.version:
        raise CommerceError("confirmation_stale", "The cart changed. Preview the order again")
    saved_quote = CheckoutQuote.model_validate(confirmation.quote)
    quote = quote_cart(session, profile, cart, saved_quote.constraints, policy)
    if quote != saved_quote:
        raise CommerceError("quote_changed", "The quote changed. Preview the order again")
    now = datetime.now(timezone.utc)
    if confirmation.expires_at <= now:
        raise CommerceError("confirmation_expired", "Preview the order again")

    if quote.cart.total_paise > HIGH_VALUE_THRESHOLD_PAISE:
        if data.challenge_id is None:
            if confirmation.challenge_id is None:
                confirmation.challenge_id = uuid4()
            return AdditionalConfirmation(
                confirmation_id=confirmation.id,
                challenge_id=confirmation.challenge_id,
                expires_at=confirmation.expires_at,
                total_paise=quote.cart.total_paise,
            )
        if data.challenge_id != confirmation.challenge_id:
            raise CommerceError("invalid_challenge", "The additional confirmation is invalid")
    elif data.challenge_id is not None:
        raise CommerceError("invalid_challenge", "This order does not need a second confirmation")

    order = create_order_snapshot(session, user_id, confirmation, quote, now)
    confirmation.consumed_at = now
    session.execute(delete(CartItem).where(CartItem.user_id == user_id))
    cart.version += 1
    cart.budget_limit_paise = None
    cart.dietary_order = None
    return PlacedOrder(
        order_id=order.id, restaurant_id=order.restaurant_id, total_paise=order.total_paise,
        eta_minutes=order.eta_minutes, placed_at=order.placed_at,
    )
