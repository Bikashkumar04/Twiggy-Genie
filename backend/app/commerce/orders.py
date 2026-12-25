from datetime import datetime, timedelta, timezone
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.commerce.cart import CartLine
from backend.app.commerce.errors import CommerceError
from backend.app.models import Order, OrderItem, OrderStatusEvent

ACCEPTANCE_DELAY = timedelta(seconds=8)


class OrderStatus(StrEnum):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    PREPARING = "PREPARING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class StatusEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: OrderStatus
    occurred_at: datetime


class OrderView(BaseModel):
    order_id: UUID
    restaurant_id: str
    restaurant_name: str
    status: OrderStatus
    placed_at: datetime
    eta_minutes: int
    subtotal_paise: int
    delivery_fee_paise: int
    total_paise: int
    items: list[CartLine]
    history: list[StatusEvent]


def record_status(
    session: Session,
    order: Order,
    status: OrderStatus,
    occurred_at: datetime,
    next_transition_at: datetime | None,
) -> None:
    order.status = status
    order.next_transition_at = next_transition_at
    session.add(OrderStatusEvent(order_id=order.id, status=status, occurred_at=occurred_at))


def get_owned_order(session: Session, user_id: UUID, order_id: UUID, *, write: bool) -> Order:
    statement = (
        select(Order).where(Order.id == order_id, Order.user_id == user_id)
        .with_for_update(read=not write)
    )
    order = session.scalar(statement)
    if order is None:
        raise CommerceError("order_not_found", "Order not found", 404)
    return order


def describe_order(session: Session, order: Order) -> OrderView:
    items = session.scalars(
        select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.dish_id)
    )
    events = session.scalars(
        select(OrderStatusEvent).where(OrderStatusEvent.order_id == order.id)
        .order_by(OrderStatusEvent.occurred_at, OrderStatusEvent.status)
    )
    return OrderView(
        order_id=order.id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant_name,
        status=OrderStatus(order.status),
        placed_at=order.placed_at,
        eta_minutes=order.eta_minutes,
        subtotal_paise=order.subtotal_paise,
        delivery_fee_paise=order.delivery_fee_paise,
        total_paise=order.total_paise,
        items=[
            CartLine(
                dish_id=item.dish_id, name=item.name, quantity=item.quantity,
                unit_price_paise=item.unit_price_paise,
                subtotal_paise=item.quantity * item.unit_price_paise,
            )
            for item in items
        ],
        history=[StatusEvent.model_validate(event) for event in events],
    )


def track_order(session: Session, user_id: UUID, order_id: UUID) -> OrderView:
    return describe_order(session, get_owned_order(session, user_id, order_id, write=False))


def cancel_order(session: Session, user_id: UUID, order_id: UUID) -> OrderView:
    order = get_owned_order(session, user_id, order_id, write=True)
    if order.status == OrderStatus.CANCELLED:
        return describe_order(session, order)
    if order.status not in (OrderStatus.PLACED, OrderStatus.ACCEPTED):
        raise CommerceError("order_cannot_be_cancelled", "Only placed or accepted orders can be cancelled")
    record_status(session, order, OrderStatus.CANCELLED, datetime.now(timezone.utc), None)
    return describe_order(session, order)
