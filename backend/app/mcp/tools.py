from collections.abc import Callable
from typing import TypeVar, cast

from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

from backend.app.commerce.errors import CommerceError
from backend.app.commerce.dietary import GRANT_META, OrderDietPolicy, read_grant
from backend.app.models import UserProfile

Result = TypeVar("Result")


def dietary_policy(ctx: Context) -> OrderDietPolicy | None:
    request = cast(Request, ctx.request_context.request)
    metadata = ctx.request_context.meta
    value = metadata.model_dump().get(GRANT_META) if metadata is not None else None
    if value is None:
        return None
    try:
        return read_grant(value, request.state.twiggy_user_id, request.state.twiggy_auth_settings)
    except CommerceError as error:
        raise ToolError(f"{error.code}: {error}") from error


async def run_commerce(
    ctx: Context, operation: Callable[[Session, UserProfile], Result], *, write: bool = False
) -> Result:
    request = cast(Request, ctx.request_context.request)

    def run() -> Result:
        with Session(request.state.twiggy_database) as session:
            profile = session.get(UserProfile, request.state.twiggy_user_id)
            if profile is None:
                raise ToolError("profile_not_found: Profile not found")
            try:
                result = operation(session, profile)
                if write:
                    session.commit()
                return result
            except CommerceError as error:
                raise ToolError(f"{error.code}: {error}") from error

    return await run_in_threadpool(run)
