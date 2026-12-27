import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, ListToolsResult
from backend.app.commerce.dietary import GRANT_META

Emit = Callable[[str, dict], None]


class GenieMcp:
    dietary_grant: str | None = None
    def __init__(self, client: ClientSession, emit: Emit | None):
        self.client = client
        self.emit = emit

    async def list_tools(self) -> ListToolsResult:
        return await self.client.list_tools()

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        if self.emit:
            self.emit("tool_started", {"name": name})
        if self.dietary_grant:
            result = await self.client.call_tool(name, arguments, meta={GRANT_META: self.dietary_grant})
        else:
            result = await self.client.call_tool(name, arguments)
        if self.emit:
            self.emit("tool", {"name": name, "ok": not result.isError})
            if not result.isError and result.structuredContent and name in {"view_cart", "add_to_cart"}:
                self.emit("cart", result.structuredContent)
        return result


class LazyGenieMcp(GenieMcp):
    def __init__(self, url: str, bearer: str, emit: Emit | None, tools: ListToolsResult | None):
        self.url, self.bearer, self.emit, self.tools = url, bearer, emit, tools
        self.requests: asyncio.Queue[tuple[str | None, dict, asyncio.Future, str | None] | None] = asyncio.Queue()
        self.task: asyncio.Task | None = None
        self.error: Exception | None = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        if self.task:
            if exc_type is asyncio.CancelledError:
                self.task.cancel()
            else:
                self.requests.put_nowait(None)
            with suppress(asyncio.CancelledError):
                await self.task

    async def serve(self) -> None:
        # LangGraph can invoke tools in different tasks. Keep the MCP transport and its cancel scope in one task.
        try:
            async with connect_mcp(self.url, self.bearer, self.emit) as client:
                while (request := await self.requests.get()) is not None:
                    name, arguments, future, grant = request
                    if future.cancelled():
                        continue
                    try:
                        client.dietary_grant = grant
                        result = await client.call_tool(name, arguments) if name else await client.list_tools()
                    except Exception as error:
                        if not future.done():
                            future.set_exception(error)
                    else:
                        if not future.done():
                            future.set_result(result)
        except Exception as error:
            self.error = error
            while not self.requests.empty():
                request = self.requests.get_nowait()
                if request is not None and not request[2].done():
                    request[2].set_exception(error)

    async def submit(self, name: str | None, arguments: dict):
        if self.error:
            raise self.error
        if self.task is None:
            self.task = asyncio.create_task(self.serve())
        future = asyncio.get_running_loop().create_future()
        self.requests.put_nowait((name, arguments, future, self.dietary_grant))
        return await future

    async def list_tools(self) -> ListToolsResult:
        return self.tools if self.tools is not None else await self.submit(None, {})

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        return await self.submit(name, arguments)


@asynccontextmanager
async def connect_mcp(url: str, bearer: str, emit: Emit | None = None) -> AsyncIterator[GenieMcp]:
    async with httpx.AsyncClient(
        headers={"Authorization": f"Bearer {bearer}"}, timeout=15, trust_env=False
    ) as http:
        async with streamable_http_client(url, http_client=http) as (reader, writer, _):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                yield GenieMcp(client, emit)
