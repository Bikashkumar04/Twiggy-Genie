from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from backend.app.commerce.cart import CartView, describe_cart, load_cart_items, lock_profile
from backend.app.commerce.errors import CommerceError
from backend.app.models import Cart, OrderConfirmation, UserProfile

CONFIRMATION_LIFETIME = timedelta(minutes=5)
HIGH_VALUE_THRESHOLD_PAISE = 200_000


class DeliveryDetails(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    city: str
    address: str | None
    latitude: float | None
    longitude: float | None


class CheckoutQuote(BaseModel):
    cart: CartView
    delivery: DeliveryDetails


class OrderPreview(BaseModel):
    confirmation_id: UUID
    expires_at: datetime
    additional_confirmation_required: bool
    cart: CartView


def lock_checkout_cart(session: Session, user_id: UUID) -> tuple[UserProfile, Cart]:
    profile = lock_profile(session, user_id)
    cart = session.get(Cart, user_id, with_for_update=True)
    if cart is None:
        raise CommerceError("empty_cart", "Add a dish before checking out")
    return profile, cart


def quote_cart(session: Session, profile: UserProfile, cart: Cart) -> CheckoutQuote:
    quantities = {
        dish_id: item.quantity for dish_id, item in load_cart_items(session, cart.user_id).items()
    }
    if not quantities:
        raise CommerceError("empty_cart", "Add a dish before checking out")
    cart_view = describe_cart(
        session, profile, quantities, cart.version, cart.budget_limit_paise, validate=True
    )
    return CheckoutQuote(cart=cart_view, delivery=DeliveryDetails.model_validate(profile))


def preview_order(session: Session, user_id: UUID) -> OrderPreview:
    profile, cart = lock_checkout_cart(session, user_id)
    quote = quote_cart(session, profile, cart)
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
