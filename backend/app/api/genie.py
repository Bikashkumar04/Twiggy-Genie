import asyncio
import json
import logging
from contextlib import suppress
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from starlette.responses import StreamingResponse

from backend.app.api.dependencies import CurrentProfile, DbSession, bearer, unauthorized
from backend.app.commerce.errors import CommerceError
from backend.app.genie.graph import GenieReply
from backend.app.genie.service import ChatRequest, chat_turn
from backend.app.models import UserProfile

router = APIRouter(prefix="/api/genie", tags=["genie"])
logger = logging.getLogger(__name__)


@router.post("/chat")
async def chat(
    data: ChatRequest,
    request: Request,
    profile: CurrentProfile,
    session: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> GenieReply:
    if credentials is None:
        raise unauthorized()
    return await chat_turn(session, request.app.state.genie_settings, profile, credentials.credentials, data)


@router.post("/chat/stream")
async def chat_stream(
    data: ChatRequest,
    request: Request,
    profile: CurrentProfile,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> StreamingResponse:
    if credentials is None:
        raise unauthorized()

    state = request.app.state
    user_id = profile.user_id

    async def events():
        queue: asyncio.Queue[tuple[str, dict] | None] = asyncio.Queue()

        def emit(event: str, payload: dict) -> None:
            queue.put_nowait((event, payload))

        async def run() -> None:
            try:
                with Session(state.database) as session:
                    current_profile = session.get(UserProfile, user_id)
                    if current_profile is None:
                        raise CommerceError("profile_not_found", "Profile not found", 404)
                    reply = await chat_turn(session, state.genie_settings, current_profile, credentials.credentials, data, emit)
                    emit("done", reply.model_dump(mode="json"))
            except CommerceError as error:
                emit("error", {"code": error.code, "message": str(error)})
            except Exception as error:
                logger.warning("Genie stream failed (%s)", type(error).__name__)
                emit("error", {"code": "genie_unavailable", "message": "Genie could not complete the request"})
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(run())
        try:
            while True:
                try:
                    entry = await asyncio.wait_for(queue.get(), timeout=12)
                except TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if entry is None:
                    break
                event, payload = entry
                yield f"event: {event}\ndata: {json.dumps(payload)}\n\n"
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return StreamingResponse(
        events(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
