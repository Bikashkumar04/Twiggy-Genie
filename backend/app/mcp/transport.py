from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from backend.app.auth import read_token_subject
from backend.app.models import UserProfile


def profile_exists(engine: Engine, user_id: UUID) -> bool:
    with Session(engine) as session:
        return session.get(UserProfile, user_id) is not None


class MCPTransport:
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        connection = HTTPConnection(scope)
        state = connection.app.state
        scheme, _, token = connection.headers.get("Authorization", "").partition(" ")
        user_id = read_token_subject(token, state.auth_settings) if scheme.lower() == "bearer" else None
        if user_id is None or not await run_in_threadpool(profile_exists, state.database, user_id):
            response = JSONResponse(
                {"detail": "Invalid or missing bearer token"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return

        connection.state.twiggy_user_id = user_id
        connection.state.twiggy_database = state.database
        connection.state.twiggy_auth_settings = state.auth_settings
        await state.mcp_http_app(scope, receive, send)
