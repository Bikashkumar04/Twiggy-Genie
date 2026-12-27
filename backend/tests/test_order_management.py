from datetime import datetime, timedelta, timezone
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from mcp.types import CallToolResult
from pydantic import ValidationError

from backend.app.commerce.errors import CommerceError
from backend.app.commerce.orders import ACCEPTANCE_DELAY, OrderStatus, advance_order, record_status
from backend.app.genie.graph import GenieReply
from backend.app.genie.order_management import manage_orders
from backend.app.models import Order
from backend.app.profiles import DeliveryProfile


class OrderTransitionTests(TestCase):
    def test_restart_catches_up_from_persisted_deadline_without_duplicates(self):
        placed_at = datetime.now(timezone.utc)
        order = Order(id=uuid4(), status=OrderStatus.PLACED, next_transition_at=placed_at + ACCEPTANCE_DELAY)
        session = Mock()
        advance_order(session, order, placed_at + timedelta(minutes=5))
        advance_order(session, order, placed_at + timedelta(minutes=6))
        events = [call.args[0] for call in session.add.call_args_list]
        self.assertEqual([event.status for event in events], [
            OrderStatus.ACCEPTED, OrderStatus.PREPARING, OrderStatus.OUT_FOR_DELIVERY, OrderStatus.DELIVERED,
        ])
        self.assertEqual([(event.occurred_at - placed_at).total_seconds() for event in events], [8, 16, 36, 51])
        self.assertEqual(order.status, OrderStatus.DELIVERED)
        self.assertIsNone(order.next_transition_at)
        with self.assertRaises(CommerceError):
            record_status(session, order, OrderStatus.CANCELLED, placed_at + timedelta(minutes=6), None)

    def test_cancelled_orders_do_not_advance(self):
        now = datetime.now(timezone.utc)
        order = Order(id=uuid4(), status=OrderStatus.CANCELLED, next_transition_at=now - timedelta(seconds=30))
        session = Mock()
        advance_order(session, order, now)
        session.add.assert_not_called()

    def test_rejects_example_address(self):
        with self.assertRaises(ValidationError):
            DeliveryProfile(address="string, Bengaluru", city="Bengaluru", diet="veg", allergens=[], budget=500)


class ChatOrderTests(IsolatedAsyncioTestCase):
    async def test_cancel_intent_lists_choices_and_never_cancels(self):
        client = AsyncMock()
        client.call_tool.return_value = CallToolResult(content=[], structuredContent={"orders": [], "next_offset": None})
        reply = GenieReply(conversation_id=uuid4(), message="")
        self.assertTrue(await manage_orders(client, "Cancel my order", reply, {}))
        client.call_tool.assert_awaited_once_with("list_orders", {"status": "active", "limit": 20})
        self.assertEqual(reply.message, "You have no active orders.")
