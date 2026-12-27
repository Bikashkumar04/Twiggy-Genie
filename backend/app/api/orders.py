import asyncio
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from backend.app.api.dependencies import CurrentProfile, DbSession
from backend.app.api.genie import Bearer, mcp_action, tool_payload
from backend.app.commerce.checkout import (
    AdditionalConfirmation,
    OrderPreview,
    PlaceOrder,
    PlacedOrder,
    place_order,
    preview_order,
)
from backend.app.commerce.errors import CommerceError
from backend.app.commerce.orders import CancellationReason, OrderFilter, OrderPage, OrderView, list_orders
from backend.app.commerce.reorder import ReorderResult
from backend.app.genie.conversations import lock_conversation
from backend.app.genie.discovery import apply_user_constraints
from backend.app.genie.mcp_client import connect_mcp
from backend.app.genie.recommendations import discovery_context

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


@router.get("")
def read_orders(
    profile: CurrentProfile, session: DbSession, status: OrderFilter = "all",
    limit: Annotated[int, Query(ge=1, le=50)] = 20, offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderPage:
    return list_orders(session, profile.user_id, status, limit, offset)


class TrackingRequest(BaseModel):
    order_ids: list[UUID] = Field(min_length=1, max_length=50)


@router.post("/track")
async def track_orders(data: TrackingRequest, request: Request, profile: CurrentProfile, credentials: Bearer) -> list[OrderView]:
    assert credentials is not None
    try:
        async with connect_mcp(request.app.state.genie_settings.genie_mcp_url, credentials.credentials) as client:
            results = await asyncio.gather(*(client.call_tool("track_order", {"order_id": str(order_id)})
                for order_id in dict.fromkeys(data.order_ids)))
    except (ExceptionGroup, OSError) as error:
        raise CommerceError("tracking_unavailable", "Live tracking is temporarily unavailable", 502) from error
    return [OrderView.model_validate(tool_payload(result)) for result in results]


@router.get("/{order_id}")
async def read_order(order_id: UUID, request: Request, profile: CurrentProfile, credentials: Bearer) -> OrderView:
    return OrderView.model_validate(await mcp_action(request, credentials, "track_order", {"order_id": str(order_id)}))


class CancellationRequest(BaseModel):
    confirmed: Literal[True]
    reason: CancellationReason | None = None


@router.post("/{order_id}/cancel")
async def request_cancellation(
    order_id: UUID, data: CancellationRequest, request: Request, profile: CurrentProfile, credentials: Bearer,
) -> OrderView:
    arguments = {"order_id": str(order_id)}
    if data.reason:
        arguments["reason"] = data.reason
    return OrderView.model_validate(await mcp_action(request, credentials, "cancel_order", arguments))


class ReorderRequest(BaseModel):
    conversation_id: UUID | None = None


@router.post("/{order_id}/reorder")
async def request_reorder(
    order_id: UUID, data: ReorderRequest, request: Request, profile: CurrentProfile, session: DbSession, credentials: Bearer,
) -> ReorderResult:
    conversation = lock_conversation(session, profile.user_id, data.conversation_id)
    previous, _ = discovery_context(conversation)
    constraints: dict = {}
    apply_user_constraints("preview_order", constraints, "", previous=previous)
    arguments = {"order_id": str(order_id), **({"constraints": constraints} if constraints else {})}
    result = ReorderResult.model_validate(await mcp_action(request, credentials, "reorder_items", arguments))
    if data.conversation_id and any(line.outcome == "added" for line in result.lines):
        conversation.pending_approval = None
        session.commit()
    return result
