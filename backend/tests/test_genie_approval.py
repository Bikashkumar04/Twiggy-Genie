from datetime import datetime, timedelta, timezone
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
from uuid import uuid4

from mcp.types import CallToolResult

from backend.app.commerce.cart import CartView
from backend.app.commerce.checkout import OrderPreview
from backend.app.config import GenieSettings
from backend.app.genie.approval import PendingApproval
from backend.app.genie.graph import GenieReply
from backend.app.genie.service import ChatRequest, handle_turn
from backend.app.models import Conversation, UserProfile


class GenieApprovalTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.profile = UserProfile(user_id=uuid4())
        self.conversation = Conversation(id=uuid4(), user_id=self.profile.user_id, turns=[])
        self.pending = PendingApproval(
            preview=OrderPreview(
                confirmation_id=uuid4(),
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                additional_confirmation_required=True,
                cart=CartView(version=1, budget_paise=300_000, total_paise=250_000),
            ),
            challenge_id=uuid4(),
        )
        self.conversation.pending_approval = self.pending.model_dump(mode="json")
        self.mcp = AsyncMock()
        self.reply = GenieReply(conversation_id=self.conversation.id, message="")

    async def turn(self, message: str, **fields):
        return await handle_turn(
            self.mcp, GenieSettings(_env_file=None), self.profile, self.conversation,
            ChatRequest(message=message, **fields), self.reply, emit=None,
        )

    async def test_retrying_first_button_does_not_confirm_high_value(self) -> None:
        _, waiting = await self.turn(
            "Confirm order", confirmation_id=self.pending.preview.confirmation_id, approval_stage="preview"
        )
        self.assertEqual(waiting, self.pending)
        self.mcp.call_tool.assert_not_awaited()

    async def test_plain_yes_does_not_reuse_first_approval(self) -> None:
        _, waiting = await self.turn("Yes")
        self.assertEqual(waiting, self.pending)
        self.mcp.call_tool.assert_not_awaited()

    async def test_approving_the_second_stage_submits_both_ids(self) -> None:
        order_id = uuid4()
        self.mcp.call_tool.return_value = CallToolResult(
            content=[], structuredContent={"status": "PLACED", "order_id": str(order_id)}
        )
        _, waiting = await self.turn(
            "Confirm high-value order", confirmation_id=self.pending.preview.confirmation_id,
            approval_stage="high_value",
        )
        self.assertIsNone(waiting)
        self.assertEqual(self.reply.order_id, order_id)
        self.mcp.call_tool.assert_awaited_once_with("place_order", {
            "confirmation_id": str(self.pending.preview.confirmation_id),
            "challenge_id": str(self.pending.challenge_id),
        })

    async def test_preview_rechecks_budget_and_allergens_added_after_cart_selection(self) -> None:
        self.conversation.pending_approval = None
        self.conversation.turns = [[{"role": "user", "content": "A meal under ₹500 without peanuts"}]]
        self.mcp.call_tool.return_value = CallToolResult(content=[], isError=True)
        _, waiting = await self.turn("Preview order")
        self.assertIsNone(waiting)
        self.mcp.call_tool.assert_awaited_once_with(
            "preview_order", {"constraints": {"max_total": 500, "exclude_allergens": ["peanut"]}},
        )

    async def test_chat_cancellation_clears_checkout_before_a_generic_yes(self) -> None:
        self.conversation.pending_approval = self.pending.model_copy(update={"challenge_id": None}).model_dump(mode="json")
        self.mcp.call_tool.return_value = CallToolResult(content=[], structuredContent={"orders": [], "next_offset": None})
        _, waiting = await self.turn("Cancel my order")
        self.assertIsNone(waiting)
        self.conversation.pending_approval = None
        await self.turn("Yes")
        self.mcp.call_tool.assert_awaited_once_with("list_orders", {"status": "active", "limit": 20})
        self.assertIsNone(self.reply.order_id)
