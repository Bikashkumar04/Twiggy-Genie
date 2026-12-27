import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

import httpx
from groq import AsyncGroq, BadRequestError
from mcp.types import CallToolResult, ListToolsResult, Tool

from backend.app.genie.graph import run_turn


class GroqToolRetryTests(IsolatedAsyncioTestCase):
    async def run_with_responses(self, responses, *, user="Find lunch", allowed=None, selection=None):
        mcp = AsyncMock()
        payload = {"version": 1, "budget_paise": 30000} if selection else {"restaurants": []}
        mcp.call_tool.return_value = CallToolResult(content=[], structuredContent=payload)
        mcp.list_tools.return_value = ListToolsResult(tools=[
            Tool(name="search_restaurants", description="Search", inputSchema={"type": "object"}),
            Tool(name="add_to_cart", description="Add a dish", inputSchema={"type": "object"}),
        ])
        requests = []

        def respond(request):
            requests.append(json.loads(request.content))
            status, payload = next(responses)
            return httpx.Response(status, json=payload)

        self.requests = requests
        self.mcp = mcp
        http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        async with AsyncGroq(api_key="test-only", http_client=http, max_retries=0) as groq:
            return await run_turn(
                groq, "openai/gpt-oss-120b", mcp,
                [{"role": "user", "content": user}], allowed or {"search_restaurants"},
                known_ids={"D1", "D2"} if selection else None, selection=selection,
            )

    async def test_retries_a_rejected_tool_generation_once(self):
        result = await self.run_with_responses(iter([
            (400, {"error": {"code": "tool_use_failed", "failed_generation": "invalid output"}}),
            (200, {"id": "test", "object": "chat.completion", "created": 0, "model": "test",
                   "choices": [{"index": 0, "finish_reason": "stop",
                                "message": {"role": "assistant", "content": "What cuisine?"}}]}),
        ]))
        self.assertEqual(result["reply"], "What cuisine?")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[0]["messages"], self.requests[1]["messages"])
        self.assertEqual(self.requests[1]["temperature"], 0.2)
        self.mcp.call_tool.assert_not_awaited()

    async def test_other_bad_requests_are_not_retried(self):
        with self.assertRaises(BadRequestError):
            await self.run_with_responses(iter([
                (400, {"error": {"code": "model_decommissioned"}}),
            ]))
        self.assertEqual(len(self.requests), 1)

    async def test_equivalent_catalogue_reads_call_mcp_only_once(self):
        def completion(message, reason):
            return 200, {"id": "test", "object": "chat.completion", "created": 0, "model": "test",
                         "choices": [{"index": 0, "finish_reason": reason, "message": message}]}

        def call(call_id, arguments):
            return completion({"role": "assistant", "tool_calls": [
                {"id": call_id, "type": "function", "function": {
                    "name": "search_restaurants", "arguments": json.dumps(arguments),
                }},
            ]}, "tool_calls")

        await self.run_with_responses(iter([
            call("first", {}), call("second", {"query": "Find lunch", "min_rating": 0, "max_price": None}),
            completion({"role": "assistant", "content": "No matches."}, "stop"),
        ]))
        self.mcp.call_tool.assert_awaited_once_with("search_restaurants", {"limit": 6})

    async def test_referential_add_uses_the_selected_dish_not_the_model_guess(self):
        await self.run_with_responses(iter([
            (200, {"id": "test", "object": "chat.completion", "created": 0, "model": "test",
                   "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {"role": "assistant", "tool_calls": [
                       {"id": "call", "type": "function", "function": {"name": "add_to_cart", "arguments": '{"dish_id":"D2"}'}},
                   ]}}]}),
            (200, {"id": "test", "object": "chat.completion", "created": 0, "model": "test",
                   "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "Added."}}]}),
        ]), user="Add that to my cart", allowed={"add_to_cart"}, selection={"dish_id": "D1", "quantity": 2})
        self.mcp.call_tool.assert_awaited_once_with("add_to_cart", {"operation": "add", "dish_id": "D1", "quantity": 2})
