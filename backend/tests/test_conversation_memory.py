import asyncio
from contextlib import asynccontextmanager
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch
from uuid import uuid4

from mcp.types import ListToolsResult

from backend.app.genie.conversations import conversation_context, redact, save_turn
from backend.app.genie.discovery import requested_constraints
from backend.app.genie.mcp_client import LazyGenieMcp
from backend.app.models import Conversation


class ConversationMemoryTests(TestCase):
    def test_model_context_is_bounded_and_tool_traces_are_separate(self):
        thread = Conversation(id=uuid4(), turns=[])
        for index in range(12):
            save_turn(thread, [
                {"role": "user", "content": f"Meal idea {index}"},
                {"role": "assistant", "tool_calls": [], "content": f"Answer {index}"},
                {"role": "tool", "content": "A large tool result"},
            ])
        context = conversation_context(thread)
        self.assertEqual(len(context), 8)
        self.assertEqual(context[0]["content"], "Meal idea 8")
        self.assertNotIn("tool", [message["role"] for message in context])

    def test_credentials_are_redacted(self):
        text = 'My password is example-secret and API key: "example-hidden" plus Bearer a.b.c'
        self.assertEqual(redact(text), "My [redacted] and [redacted] plus [redacted]")

    def test_spice_question_does_not_change_search_preference(self):
        self.assertNotIn("min_spice", requested_constraints("Is the first one spicy?"))
        self.assertEqual(requested_constraints("Show me spicy food")["min_spice"], 3)


class McpLifecycleTests(IsolatedAsyncioTestCase):
    async def test_metadata_never_opens_transport_and_tools_share_one_owner_task(self):
        tasks = []

        class Client:
            async def call_tool(self, name, arguments):
                tasks.append(asyncio.current_task())
                return name

        @asynccontextmanager
        async def connect(*_):
            owner = asyncio.current_task()
            yield Client()
            self.assertIs(asyncio.current_task(), owner)

        with patch("backend.app.genie.mcp_client.connect_mcp", side_effect=connect) as open_mcp:
            async with LazyGenieMcp("http://127.0.0.1/mcp", "test-token", None, ListToolsResult(tools=[])) as client:
                await client.list_tools()
                open_mcp.assert_not_called()
                self.assertEqual(await asyncio.create_task(client.call_tool("get_menu", {})), "get_menu")
                self.assertEqual(await asyncio.create_task(client.call_tool("view_cart", {})), "view_cart")
            open_mcp.assert_called_once()
        self.assertIs(tasks[0], tasks[1])
