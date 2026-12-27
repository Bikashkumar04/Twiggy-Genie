import asyncio
import json
import logging
from contextlib import suppress
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session
from starlette.responses import StreamingResponse

from backend.app.api.dependencies import CurrentProfile, DbSession, bearer, unauthorized
from backend.app.commerce.cart import CartEdit, CartView
from backend.app.commerce.catalogue import RestaurantMenu
from backend.app.commerce.dietary import OrderDietPolicy, Recipient, issue_grant
from backend.app.commerce.errors import CommerceError
from backend.app.genie.approval import PendingApproval
from backend.app.genie.conversations import lock_conversation, redact
from backend.app.genie.discovery import apply_user_constraints
from backend.app.genie.dietary import card_policy, get_plan, put_plan, summary
from backend.app.genie.graph import GenieReply
from backend.app.genie.mcp_client import connect_mcp
from backend.app.genie.recommendations import discovery_context
from backend.app.genie.service import ChatRequest, chat_turn, profile_scope
from backend.app.models import Cart, Conversation, ConversationMessage, UserProfile

router = APIRouter(prefix="/api/genie", tags=["genie"])
logger = logging.getLogger(__name__)
Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


class MenuCartEdit(BaseModel):
    edit: CartEdit
    conversation_id: UUID | None = None
    order_scope_id: UUID | None = None
    recipient: Recipient | None = None


class ThreadSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class ThreadList(BaseModel):
    conversations: list[ThreadSummary]
    next_offset: int | None = None


class TranscriptMessage(BaseModel):
    id: UUID
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    data: dict


class ThreadDetail(ThreadSummary):
    messages: list[TranscriptMessage]
    before: int | None = None
    pending: PendingApproval | None = None
    menu_context: str = ""
    selection: dict | None = None
    dietary_order: dict | None = None


class ThreadTitle(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class DishSelection(BaseModel):
    restaurant_id: str = Field(min_length=1, max_length=20)
    dish_id: str = Field(min_length=1, max_length=20)
    quantity: int = Field(ge=1, le=99)
    order_scope_id: UUID | None = None
    recipient: Recipient | None = None


@router.get("/conversations")
def read_threads(
    profile: CurrentProfile, session: DbSession, q: Annotated[str, Query(max_length=100)] = "",
    offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> ThreadList:
    query = select(Conversation).where(Conversation.user_id == profile.user_id)
    if q.strip():
        term = q.strip()
        query = query.where(or_(Conversation.title.icontains(term, autoescape=True), exists().where(
            ConversationMessage.conversation_id == Conversation.id, ConversationMessage.content.icontains(term, autoescape=True),
        )))
    rows = list(session.scalars(query.order_by(Conversation.updated_at.desc(), Conversation.id.desc()).offset(offset).limit(limit + 1)))
    return ThreadList(
        conversations=[ThreadSummary.model_validate(row) for row in rows[:limit]],
        next_offset=offset + limit if len(rows) > limit else None,
    )


@router.get("/conversations/{conversation_id}")
def read_thread(
    conversation_id: UUID, profile: CurrentProfile, session: DbSession,
    before: Annotated[int | None, Query(ge=1)] = None,
) -> ThreadDetail:
    row = session.scalar(select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == profile.user_id))
    if row is None:
        raise CommerceError("conversation_not_found", "Conversation not found", 404)
    query = select(ConversationMessage).where(ConversationMessage.conversation_id == row.id)
    if before is not None:
        query = query.where(ConversationMessage.sequence < before)
    messages = list(session.scalars(query.order_by(ConversationMessage.sequence.desc()).limit(61)))
    pending = PendingApproval.model_validate(row.pending_approval) if row.pending_approval else None
    if pending:
        cart = session.get(Cart, profile.user_id)
        if pending.preview.expires_at <= datetime.now(timezone.utc) or cart is None or cart.version != pending.preview.cart.version:
            pending = None
    constraints, _ = discovery_context(row)
    return ThreadDetail(
        **ThreadSummary.model_validate(row).model_dump(), before=messages[59].sequence if len(messages) > 60 else None,
        messages=[TranscriptMessage(id=item.id, role=item.role, content=item.content, created_at=item.created_at,
                                    data={key: item.data[key] for key in ("components", "tools", "order_id", "scope_notice") if key in item.data})
                  for item in reversed(messages[:60])],
        pending=pending, menu_context=json.dumps(constraints, sort_keys=True), selection=(row.memory or {}).get("selection"),
        dietary_order=summary(get_plan(row)),
    )


@router.patch("/conversations/{conversation_id}")
def rename_thread(conversation_id: UUID, data: ThreadTitle, profile: CurrentProfile, session: DbSession) -> ThreadSummary:
    row = lock_conversation(session, profile.user_id, conversation_id)
    row.title = redact(data.title)
    row.memory = {**(row.memory or {}), "renamed": True}
    session.commit()
    return ThreadSummary.model_validate(row)


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_thread(conversation_id: UUID, profile: CurrentProfile, session: DbSession) -> None:
    row = lock_conversation(session, profile.user_id, conversation_id)
    session.delete(row)
    session.commit()


async def mcp_action(
    request: Request, credentials: Bearer, name: str, arguments: dict,
    *, policy: OrderDietPolicy | None = None, profile: UserProfile | None = None,
):
    if credentials is None:
        raise unauthorized()
    try:
        async with connect_mcp(request.app.state.genie_settings.genie_mcp_url, credentials.credentials) as client:
            if policy and profile:
                client.dietary_grant = issue_grant(policy, profile.user_id, request.app.state.auth_settings)
            result = await client.call_tool(name, arguments)
    except (ExceptionGroup, OSError) as error:
        logger.warning("Genie action failed (%s, %s)", name, type(error).__name__)
        raise CommerceError("genie_unavailable", "The food service is temporarily unavailable", 502) from None
    return tool_payload(result)


def tool_payload(result):
    if result.isError:
        for block in result.content:
            if block.type != "text":
                continue
            for code in (
                "budget_exceeded", "item_budget_exceeded", "restaurant_not_found", "restaurant_closed",
                "mixed_restaurants", "diet_conflict", "allergen_conflict", "unsupported_allergen",
                "quantity_limit", "eta_exceeded", "dish_not_found", "cart_item_not_found", "spice_conflict",
                "order_not_found", "order_cannot_be_cancelled", "order_still_active", "restaurant_outside_city",
                "separate_dietary_order", "invalid_dietary_order",
            ):
                _, marker, detail = block.text.partition(f"{code}: ")
                if marker:
                    status = 404 if code.endswith("not_found") else 422
                    raise CommerceError(code, detail, status)
        raise CommerceError("action_failed", "Twiggy couldn’t complete this action. Please try again", 422)
    return result.structuredContent


@router.get("/restaurants/{restaurant_id}/menu")
async def restaurant_menu(
    restaurant_id: Annotated[str, Path(min_length=1, max_length=20)],
    request: Request, profile: CurrentProfile, session: DbSession, credentials: Bearer,
    conversation_id: UUID | None = None,
    order_scope_id: UUID | None = None, recipient: Recipient | None = None,
) -> RestaurantMenu:
    conversation = lock_conversation(session, profile.user_id, conversation_id)
    constraints, _ = discovery_context(conversation)
    arguments = {"restaurant_id": restaurant_id}
    apply_user_constraints("get_menu", arguments, "", previous=constraints)
    arguments["use_saved_budget"] = False
    policy = card_policy(conversation, profile, order_scope_id, recipient)
    data = await mcp_action(request, credentials, "get_menu", arguments, policy=policy, profile=profile)
    return RestaurantMenu.model_validate(data)


@router.post("/cart/items")
async def edit_menu_cart(
    data: MenuCartEdit, request: Request, profile: CurrentProfile, session: DbSession, credentials: Bearer,
) -> CartView:
    conversation = lock_conversation(session, profile.user_id, data.conversation_id)
    constraints, _ = discovery_context(conversation)
    policy = None if data.edit.operation == "remove" else card_policy(conversation, profile, data.order_scope_id, data.recipient)
    arguments = data.edit.model_dump(
        include={"operation", "dish_id", "quantity", "replacement_dish_id"}, exclude_none=True,
    )
    apply_user_constraints("add_to_cart", arguments, "", previous=constraints)
    try:
        edit = CartEdit.model_validate(arguments)
    except ValidationError:
        raise CommerceError("invalid_quantity", "Choose a quantity from 1 to 99", 422) from None
    result = await mcp_action(
        request, credentials, "add_to_cart", edit.model_dump(exclude_none=True), policy=policy, profile=profile,
    )
    cart = CartView.model_validate(result)
    if data.conversation_id is not None:
        if policy:
            plan = get_plan(conversation)
            plan.active = policy.recipient
            put_plan(conversation, plan)
        selection = next((item for item in cart.items if item.dish_id == edit.dish_id), None)
        if selection:
            conversation.memory = {**(conversation.memory or {}), "selection": {
                "dish_id": selection.dish_id, "dish_name": selection.name, "restaurant_id": cart.restaurant_id, "quantity": selection.quantity,
            }}
        conversation.pending_approval = None
        session.commit()
    return cart


@router.put("/conversations/{conversation_id}/selection")
async def select_dish(
    conversation_id: UUID, data: DishSelection, request: Request, profile: CurrentProfile, session: DbSession, credentials: Bearer,
) -> dict:
    row = lock_conversation(session, profile.user_id, conversation_id)
    constraints, _ = discovery_context(row)
    policy = card_policy(row, profile, data.order_scope_id, data.recipient)
    arguments = {"restaurant_id": data.restaurant_id}
    apply_user_constraints("get_menu", arguments, "", previous=constraints)
    arguments["use_saved_budget"] = False
    menu = RestaurantMenu.model_validate(await mcp_action(request, credentials, "get_menu", arguments, policy=policy, profile=profile))
    dish = next((item for item in menu.dishes if item.id == data.dish_id), None)
    if dish is None or not menu.restaurant.is_open:
        raise CommerceError("dish_unavailable", "This dish is no longer available with your preferences", 409)
    selection = {"restaurant_id": menu.restaurant.id, "dish_id": dish.id, "dish_name": dish.name, "quantity": data.quantity}
    if policy:
        plan = get_plan(row)
        if plan.active != policy.recipient:
            row.pending_approval = None
        plan.active = policy.recipient
        put_plan(row, plan)
    row.memory = {**(row.memory or {}), "selection": selection | {
        "price_paise": dish.price_paise, "eta_minutes": dish.eta_minutes, "spice_level": dish.spice_level,
        "observed_at": datetime.now(timezone.utc).isoformat(), "profile_scope": profile_scope(profile),
    }}
    session.commit()
    return selection | {"dietary_order": summary(get_plan(row))}


@router.post("/chat")
async def chat(
    data: ChatRequest,
    request: Request,
    profile: CurrentProfile,
    session: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> GenieReply:
    if credentials is None:
        raise unauthorized()
    return await chat_turn(session, request.app.state.genie_settings, profile, credentials.credentials, data,
                           tool_specs=request.app.state.genie_tools, auth=request.app.state.auth_settings)


@router.post("/chat/stream")
async def chat_stream(
    data: ChatRequest,
    request: Request,
    profile: CurrentProfile,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> StreamingResponse:
    if credentials is None:
        raise unauthorized()

    state = request.app.state
    user_id = profile.user_id

    async def events():
        queue: asyncio.Queue[tuple[str, dict] | None] = asyncio.Queue()

        def emit(event: str, payload: dict) -> None:
            queue.put_nowait((event, payload))

        async def run() -> None:
            try:
                with Session(state.database) as session:
                    current_profile = session.get(UserProfile, user_id)
                    if current_profile is None:
                        raise CommerceError("profile_not_found", "Profile not found", 404)
                    reply = await chat_turn(session, state.genie_settings, current_profile, credentials.credentials,
                                            data, emit, state.genie_tools, state.auth_settings)
                    emit("done", reply.model_dump(mode="json"))
            except CommerceError as error:
                emit("error", {"code": error.code, "message": str(error)})
            except Exception as error:
                logger.warning("Genie stream failed (%s)", type(error).__name__)
                emit("error", {"code": "genie_unavailable", "message": "Genie could not complete the request"})
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(run())
        try:
            while True:
                try:
                    entry = await asyncio.wait_for(queue.get(), timeout=12)
                except TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if entry is None:
                    break
                event, payload = entry
                yield f"event: {event}\ndata: {json.dumps(payload)}\n\n"
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return StreamingResponse(
        events(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
