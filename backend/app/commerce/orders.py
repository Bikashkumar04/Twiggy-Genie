from datetime import datetime, timedelta, timezone
from enum import StrEnum
from math import ceil
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.commerce.cart import CartLine
from backend.app.commerce.errors import CommerceError
from backend.app.models import Order, OrderItem, OrderStatusEvent
from backend.app.profiles import valid_address

ACCEPTANCE_DELAY = timedelta(seconds=8)


class OrderStatus(StrEnum):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    PREPARING = "PREPARING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


TRANSITIONS = {
    OrderStatus.PLACED: (OrderStatus.ACCEPTED, timedelta(seconds=8)),
    OrderStatus.ACCEPTED: (OrderStatus.PREPARING, timedelta(seconds=20)),
    OrderStatus.PREPARING: (OrderStatus.OUT_FOR_DELIVERY, timedelta(seconds=15)),
    OrderStatus.OUT_FOR_DELIVERY: (OrderStatus.DELIVERED, None),
}
ACTIVE_STATUSES = tuple(TRANSITIONS)
CANCELLABLE = (OrderStatus.PLACED, OrderStatus.ACCEPTED)
OrderFilter = Literal["all", "active", "delivered", "cancelled"]
CancellationReason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]


class StatusEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: OrderStatus
    occurred_at: datetime
    reason: str | None = None


class DeliveryDetails(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    city: str
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class OrderSummary(BaseModel):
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
    can_cancel: bool = False
    simulated_seconds_remaining: int | None = None


class OrderView(OrderSummary):
    history: list[StatusEvent]
    delivery: DeliveryDetails | None = None


class OrderPage(BaseModel):
    orders: list[OrderSummary]
    next_offset: int | None = None


def record_status(
    session: Session,
    order: Order,
    status: OrderStatus,
    occurred_at: datetime,
    next_transition_at: datetime | None,
    reason: str | None = None,
) -> None:
    expected = TRANSITIONS.get(OrderStatus(order.status))
    cancellation = status == OrderStatus.CANCELLED and order.status in CANCELLABLE
    initial = status == order.status == OrderStatus.PLACED and order.next_transition_at is None
    if not (initial or cancellation or (expected and expected[0] == status)):
        raise CommerceError("invalid_order_transition", "Invalid order status transition")
    order.status = status
    order.next_transition_at = next_transition_at
    session.add(OrderStatusEvent(order_id=order.id, status=status, occurred_at=occurred_at, reason=reason))


def advance_order(session: Session, order: Order, now: datetime) -> None:
    while order.next_transition_at is not None and order.next_transition_at <= now and order.status in TRANSITIONS:
        deadline = order.next_transition_at
        status, delay = TRANSITIONS[OrderStatus(order.status)]
        record_status(session, order, status, deadline, deadline + delay if delay is not None else None)


def get_owned_order(session: Session, user_id: UUID, order_id: UUID, *, write: bool) -> Order:
    statement = (
        select(Order).where(Order.id == order_id, Order.user_id == user_id)
        .with_for_update(read=not write)
    )
    order = session.scalar(statement)
    if order is None:
        raise CommerceError("order_not_found", "Order not found", 404)
    return order


def simulated_remaining(order: Order, now: datetime) -> int | None:
    if order.status not in TRANSITIONS or order.next_transition_at is None:
        return None
    deadline = order.next_transition_at
    status = OrderStatus(order.status)
    while status in TRANSITIONS:
        status, delay = TRANSITIONS[status]
        if delay:
            deadline += delay
    return max(0, ceil((deadline - now).total_seconds()))


def summarize_order(order: Order, items: list[OrderItem]) -> OrderSummary:
    return OrderSummary(
        order_id=order.id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant_name,
        status=OrderStatus(order.status),
        placed_at=order.placed_at,
        eta_minutes=order.eta_minutes,
        subtotal_paise=order.subtotal_paise,
        delivery_fee_paise=order.delivery_fee_paise,
        total_paise=order.total_paise,
        can_cancel=order.status in CANCELLABLE,
        simulated_seconds_remaining=simulated_remaining(order, datetime.now(timezone.utc)),
        items=[
            CartLine(
                dish_id=item.dish_id, name=item.name, quantity=item.quantity,
                unit_price_paise=item.unit_price_paise,
                subtotal_paise=item.quantity * item.unit_price_paise,
            )
            for item in items
        ],
    )


def describe_order(session: Session, order: Order) -> OrderView:
    items = list(session.scalars(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.dish_id)))
    events = session.scalars(
        select(OrderStatusEvent).where(OrderStatusEvent.order_id == order.id)
        .order_by(OrderStatusEvent.occurred_at, OrderStatusEvent.status)
    )
    delivery = DeliveryDetails.model_validate(order.delivery)
    if not valid_address(delivery.address):
        delivery = DeliveryDetails(city=delivery.city)
    return OrderView(
        **summarize_order(order, items).model_dump(), delivery=delivery,
        history=[StatusEvent.model_validate(event) for event in events],
    )


def list_orders(session: Session, user_id: UUID, status: OrderFilter, limit: int, offset: int) -> OrderPage:
    statement = select(Order).where(Order.user_id == user_id)
    if status == "active":
        statement = statement.where(Order.status.in_(ACTIVE_STATUSES))
    elif status != "all":
        statement = statement.where(Order.status == status.upper())
    found = list(session.scalars(statement.order_by(Order.placed_at.desc(), Order.id.desc()).offset(offset).limit(limit + 1)))
    page = found[:limit]
    rows: dict[UUID, list[OrderItem]] = {order.id: [] for order in page}
    if rows:
        for item in session.scalars(select(OrderItem).where(OrderItem.order_id.in_(rows)).order_by(OrderItem.dish_id)):
            rows[item.order_id].append(item)
    return OrderPage(
        orders=[summarize_order(order, rows[order.id]) for order in page],
        next_offset=offset + limit if len(found) > limit else None,
    )


def track_order(session: Session, user_id: UUID, order_id: UUID) -> OrderView:
    return describe_order(session, get_owned_order(session, user_id, order_id, write=False))


def cancel_order(session: Session, user_id: UUID, order_id: UUID, reason: CancellationReason | None = None) -> OrderView:
    order = get_owned_order(session, user_id, order_id, write=True)
    if order.status == OrderStatus.CANCELLED:
        return describe_order(session, order)
    now = datetime.now(timezone.utc)
    advance_order(session, order, now)
    if order.status not in CANCELLABLE:
        raise CommerceError("order_cannot_be_cancelled", "Only placed or accepted orders can be cancelled")
    record_status(session, order, OrderStatus.CANCELLED, now, None, reason)
    return describe_order(session, order)
