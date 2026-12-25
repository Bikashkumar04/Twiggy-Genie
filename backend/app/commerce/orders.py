from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy.orm import Session

from backend.app.models import Order, OrderStatusEvent

ACCEPTANCE_DELAY = timedelta(seconds=8)


class OrderStatus(StrEnum):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    PREPARING = "PREPARING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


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
