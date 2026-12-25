import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

import httpx
from groq import AsyncGroq, BadRequestError
from mcp.types import ListToolsResult, Tool

from backend.app.genie.graph import run_turn


class GroqToolRetryTests(IsolatedAsyncioTestCase):
    async def run_with_responses(self, responses):
        mcp = AsyncMock()
        mcp.list_tools.return_value = ListToolsResult(tools=[
            Tool(name="search_restaurants", description="Search", inputSchema={"type": "object"}),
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
                [{"role": "user", "content": "Find lunch"}], {"search_restaurants"},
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
