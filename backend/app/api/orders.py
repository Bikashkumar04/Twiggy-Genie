from uuid import UUID

from fastapi import APIRouter

from backend.app.api.dependencies import CurrentProfile, DbSession
from backend.app.commerce.checkout import (
    AdditionalConfirmation,
    OrderPreview,
    PlaceOrder,
    PlacedOrder,
    place_order,
    preview_order,
)
from backend.app.commerce.orders import OrderView, cancel_order, track_order

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post("/preview")
def create_order_preview(profile: CurrentProfile, session: DbSession) -> OrderPreview:
    preview = preview_order(session, profile.user_id)
    session.commit()
    return preview


@router.post("")
def submit_order(
    data: PlaceOrder, profile: CurrentProfile, session: DbSession
) -> PlacedOrder | AdditionalConfirmation:
    result = place_order(session, profile.user_id, data)
    session.commit()
    return result


@router.get("/{order_id}")
def read_order(order_id: UUID, profile: CurrentProfile, session: DbSession) -> OrderView:
    return track_order(session, profile.user_id, order_id)


@router.post("/{order_id}/cancel")
def request_cancellation(
    order_id: UUID, profile: CurrentProfile, session: DbSession
) -> OrderView:
    result = cancel_order(session, profile.user_id, order_id)
    session.commit()
    return result
