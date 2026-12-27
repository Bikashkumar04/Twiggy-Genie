from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from backend.app.commerce.checkout import OrderPreview
from backend.app.genie.discovery import apply_user_constraints
from backend.app.genie.graph import ToolEvent
from backend.app.genie.mcp_client import GenieMcp

ApprovalStage = Literal["preview", "high_value"]
YES = {"yes", "yes please", "confirm", "confirm order", "place the order", "place order"}
HIGH_VALUE_YES = {"confirm high-value order", "confirm high value order"}
NO = {"no", "no thanks", "don't order", "do not order", "decline"}
PREVIEW = {"preview order", "preview the order", "checkout", "check out", "order now", "place order", "place the order"}
UNSURE = {"maybe", "not sure", "hold on", "wait", "perhaps", "ok", "okay", "sure"}


class PendingApproval(BaseModel):
    preview: OrderPreview
    challenge_id: UUID | None = None

    @property
    def stage(self) -> ApprovalStage:
        return "high_value" if self.challenge_id is not None else "preview"


def normalized_choice(message: str) -> str:
    return " ".join(message.casefold().strip().rstrip(".! ").replace("’", "'").split())


def quote_message(pending: PendingApproval) -> str:
    amount = f"₹{pending.preview.cart.total_paise / 100:,.2f}"
    if pending.stage == "high_value":
        return f"The total is {amount}. Please confirm again by choosing Confirm again or typing ‘confirm high-value order’."
    eta = pending.preview.cart.eta_minutes
    arrival = f" Estimated arrival is {eta} minutes." if eta is not None else ""
    return f"Your total is {amount}, including delivery.{arrival} Would you like me to place this order?"


async def create_preview(client: GenieMcp, previous: dict) -> tuple[PendingApproval | None, ToolEvent]:
    constraints: dict = {}
    apply_user_constraints("preview_order", constraints, "", previous=previous)
    result = await client.call_tool("preview_order", {"constraints": constraints} if constraints else {})
    event = ToolEvent(name="preview_order", ok=not result.isError)
    if result.isError:
        return None, event
    return PendingApproval(preview=OrderPreview.model_validate(result.structuredContent)), event


async def approve_preview(
    client: GenieMcp, pending: PendingApproval
) -> tuple[str, PendingApproval | None, UUID | None, list[ToolEvent]]:
    if pending.preview.expires_at <= datetime.now(timezone.utc):
        return "That quote expired. Ask me to preview the order again.", None, None, []
    arguments = {"confirmation_id": str(pending.preview.confirmation_id)}
    if pending.challenge_id is not None:
        arguments["challenge_id"] = str(pending.challenge_id)
    result = await client.call_tool("place_order", arguments)
    events = [ToolEvent(name="place_order", ok=not result.isError)]
    if result.isError:
        return "Checkout could not use that quote. Ask me for a fresh preview.", None, None, events

    outcome = result.structuredContent or {}
    if outcome.get("status") == "additional_confirmation_required":
        pending = pending.model_copy(update={"challenge_id": UUID(outcome["challenge_id"])})
        return quote_message(pending), pending, None, events
    order_id = UUID(outcome["order_id"])
    return f"Order placed with {pending.preview.cart.restaurant_name}.", None, order_id, events
