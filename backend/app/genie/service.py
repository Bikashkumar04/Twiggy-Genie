import logging
import re
from typing import Annotated, Self
from uuid import UUID

from groq import APIError, APIStatusError, AsyncGroq, BadRequestError, RateLimitError
from pydantic import BaseModel, StringConstraints, model_validator
from sqlalchemy.orm import Session

from backend.app.commerce.cart import CartView
from backend.app.commerce.errors import CommerceError
from backend.app.config import GenieSettings
from backend.app.genie.approval import (
    HIGH_VALUE_YES, NO, PREVIEW, UNSURE, YES, ApprovalStage, PendingApproval,
    approve_preview, create_preview, normalized_choice, quote_message,
)
from backend.app.genie.cart_changes import try_milder_swap
from backend.app.genie.conversations import conversation_context, lock_conversation, save_turn
from backend.app.genie.discovery import UNVERIFIED_CART_CLAIM, apply_user_constraints, single_order_choice
from backend.app.genie.graph import CHAT_TOOLS, SYSTEM_PROMPT, GenieReply, ToolEvent, Usage, run_turn
from backend.app.genie.groq_errors import is_tool_call_failure, provider_error_body
from backend.app.genie.mcp_client import Emit, GenieMcp, connect_mcp
from backend.app.models import Conversation, UserProfile

logger = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    conversation_id: UUID | None = None
    confirmation_id: UUID | None = None
    approval_stage: ApprovalStage | None = None

    @model_validator(mode="after")
    def validate_button(self) -> Self:
        if (self.confirmation_id is None) != (self.approval_stage is None):
            raise ValueError("Supply both confirmation_id and approval_stage for a confirmation button")
        return self


async def run_model_turn(
    client: GenieMcp, settings: GenieSettings, profile: UserProfile,
    conversation: Conversation, entry: dict, reply: GenieReply, emit: Emit | None,
) -> list[dict]:
    change = await try_milder_swap(client, entry["content"])
    if change is not None:
        reply.message, reply.tools, reply.cart = change.reply, change.events, change.cart
        return [entry]

    if settings.groq_api_key is None or not settings.groq_api_key.get_secret_value():
        raise CommerceError("groq_not_configured", "Genie needs a Groq API key", 503)
    allergens = ", ".join(profile.allergens) or "none listed"
    preferences = (
        f"City: {profile.city}. Diet: {profile.diet}. Allergens: {allergens}. "
        f"Default budget including delivery: ₹{profile.budget_paise // 100}."
    )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT + "\n" + preferences},
        *conversation_context(conversation),
    ]
    async with AsyncGroq(api_key=settings.groq_api_key.get_secret_value(), timeout=20, max_retries=0) as groq:
        result = await run_turn(groq, settings.groq_model, client, [*messages, entry], CHAT_TOOLS)
        reply.message = result["reply"] or "Could you narrow down what you’d like?"
        reply.tools, reply.cart = result["events"], result["cart"]
        reply.catalogue_dish_ids = result["catalogue_dish_ids"]
        reply.usage = Usage(input_tokens=result["input_tokens"], output_tokens=result["output_tokens"])
        if not any(event.name == "add_to_cart" and event.ok for event in reply.tools):
            selected = single_order_choice(entry["content"], result["search_dish_ids"])
            if selected:
                await add_verified_match(client, selected, entry["content"], reply)
            if not any(event.name == "add_to_cart" and event.ok for event in reply.tools):
                if UNVERIFIED_CART_CLAIM.search(reply.message):
                    reply.message = "Which dish would you like me to add to your cart?"
                elif emit and any(event.ok for event in reply.tools):
                    await stream_answer(groq, settings.groq_model, result["messages"], reply, emit)
    entries = result["messages"][len(messages):]
    if entries[-1]["role"] == "assistant":
        entries.pop()
    return entries


async def add_verified_match(client: GenieMcp, dish_id: str, message: str, reply: GenieReply) -> None:
    result = await client.call_tool("view_cart", {})
    reply.tools.append(ToolEvent(name="view_cart", ok=not result.isError))
    if result.isError or not result.structuredContent or result.structuredContent["items"]:
        return
    arguments = {"dish_id": dish_id}
    apply_user_constraints("add_to_cart", arguments, message)
    added = await client.call_tool("add_to_cart", arguments)
    reply.tools.append(ToolEvent(name="add_to_cart", ok=not added.isError))
    if not added.isError:
        reply.cart = CartView.model_validate(added.structuredContent)


async def stream_answer(
    groq: AsyncGroq, model: str, messages: list[dict], reply: GenieReply, emit: Emit
) -> None:
    # The planning pass can use tools. This reply pass only reads its completed context.
    if messages[-1]["role"] != "assistant" or messages[-1].get("tool_calls"):
        return
    pieces = []
    try:
        stream = await groq.chat.completions.create(
            model=model, messages=messages[:-1], max_completion_tokens=500,
            stream=True,
        )
        async with stream:
            async for chunk in stream:
                usage = chunk.usage or getattr(chunk.x_groq, "usage", None)
                if usage:
                    reply.usage.input_tokens += usage.prompt_tokens
                    reply.usage.output_tokens += usage.completion_tokens
                if chunk.choices and chunk.choices[0].delta.content:
                    text = chunk.choices[0].delta.content
                    pieces.append(text)
                    emit("delta", {"text": text})
    except APIError:
        return
    if pieces:
        reply.message = "".join(pieces).strip() or reply.message


async def handle_turn(
    client: GenieMcp, settings: GenieSettings, profile: UserProfile,
    conversation: Conversation, data: ChatRequest, reply: GenieReply, emit: Emit | None,
) -> tuple[list[dict], PendingApproval | None]:
    pending = PendingApproval.model_validate(conversation.pending_approval) if conversation.pending_approval else None
    choice = normalized_choice(data.message)
    entry = {"role": "user", "content": data.message}
    if data.confirmation_id is not None and (
        pending is None or data.confirmation_id != pending.preview.confirmation_id or data.approval_stage != pending.stage
    ):
        reply.message = quote_message(pending) if pending else "Ask me to preview your cart for a new quote."
        return [entry], pending

    if pending is not None:
        if choice in NO:
            reply.message = "Your cart is still available whenever you’re ready."
            return [entry], None
        if (pending.stage == "preview" and choice in YES) or (pending.stage == "high_value" and choice in HIGH_VALUE_YES):
            reply.message, waiting, reply.order_id, reply.tools = await approve_preview(client, pending)
            return [entry], waiting
        if choice in UNSURE or choice in YES or choice in HIGH_VALUE_YES:
            reply.message = quote_message(pending)
            return [entry], pending

    if choice in PREVIEW:
        pending, event = await create_preview(client)
        reply.tools = [event]
        reply.message = quote_message(pending) if pending else "I couldn’t preview the cart. Check your items or budget and try again."
        return [entry], pending
    if choice in YES or choice in HIGH_VALUE_YES or choice in NO:
        reply.message = "Ask me to preview your cart when you’re ready to order."
        return [entry], None

    entries = await run_model_turn(client, settings, profile, conversation, entry, reply, emit)
    if reply.cart and reply.cart.items and any(tool.ok and tool.name == "add_to_cart" for tool in reply.tools):
        pending, event = await create_preview(client)
        reply.tools.append(event)
        if pending:
            reply.message = quote_message(pending)
            reply.cart = pending.preview.cart
        return entries, pending
    return entries, None


async def chat_turn(
    session: Session, settings: GenieSettings, profile: UserProfile, token: str, data: ChatRequest,
    emit: Emit | None = None,
) -> GenieReply:
    conversation = lock_conversation(session, profile.user_id, data.conversation_id)
    reply = GenieReply(conversation_id=conversation.id, message="")
    try:
        async with connect_mcp(settings.genie_mcp_url, token, emit) as client:
            entries, pending = await handle_turn(client, settings, profile, conversation, data, reply, emit)
    except (APIError, ExceptionGroup) as error:
        provider_error = error
        if isinstance(error, ExceptionGroup):
            commerce_errors, _ = error.split(CommerceError)
            if commerce_errors:
                failure = commerce_errors.exceptions[0]
                while isinstance(failure, ExceptionGroup):
                    failure = failure.exceptions[0]
                raise failure from None
            provider_error = error.subgroup(APIError)
            while isinstance(provider_error, ExceptionGroup):
                provider_error = provider_error.exceptions[0]
        if isinstance(provider_error, RateLimitError):
            raise CommerceError("groq_rate_limited", "Genie is busy. Please try again in a moment", 429) from None
        if isinstance(provider_error, APIStatusError):
            code = provider_error_body(provider_error).get("code")
            safe_code = code if isinstance(code, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", code) else "unknown"
            logger.warning("Groq rejected the Genie request (HTTP %s, code=%s)", provider_error.status_code, safe_code)
            if isinstance(provider_error, BadRequestError):
                if is_tool_call_failure(provider_error):
                    raise CommerceError(
                        "groq_tool_call_failed", "Genie couldn't form a valid catalogue request. Try rephrasing.", 502
                    ) from None
                raise CommerceError(
                    "groq_request_rejected", "Groq rejected Genie's request. Check the configured Groq model.", 502
                ) from None
            raise CommerceError("genie_unavailable", "Genie could not complete the request", 502) from None
        logger.warning("Genie request failed (%s)", type(error).__name__)
        raise CommerceError("genie_unavailable", "Genie could not complete the request", 502) from None

    if pending:
        reply.preview = pending.preview
        reply.approval_stage = pending.stage
        reply.cart = pending.preview.cart
    conversation.pending_approval = pending.model_dump(mode="json") if pending else None
    save_turn(conversation, [*entries, {"role": "assistant", "content": reply.message}])
    session.add(conversation)
    session.commit()
    return reply
