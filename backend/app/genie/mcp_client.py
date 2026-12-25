from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, ListToolsResult

Emit = Callable[[str, dict], None]


class GenieMcp:
    def __init__(self, client: ClientSession, emit: Emit | None):
        self.client = client
        self.emit = emit

    async def list_tools(self) -> ListToolsResult:
        return await self.client.list_tools()

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        if self.emit:
            self.emit("tool_started", {"name": name})
        result = await self.client.call_tool(name, arguments)
        if self.emit:
            self.emit("tool", {"name": name, "ok": not result.isError})
            if not result.isError and result.structuredContent and name in {"view_cart", "add_to_cart"}:
                self.emit("cart", result.structuredContent)
        return result


@asynccontextmanager
async def connect_mcp(url: str, bearer: str, emit: Emit | None = None) -> AsyncIterator[GenieMcp]:
    async with httpx.AsyncClient(
        headers={"Authorization": f"Bearer {bearer}"}, timeout=15, trust_env=False
    ) as http:
        async with streamable_http_client(url, http_client=http) as (reader, writer, _):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                yield GenieMcp(client, emit)
