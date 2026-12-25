from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials

from backend.app.api.dependencies import CurrentProfile, DbSession, bearer, unauthorized
from backend.app.genie.graph import GenieReply
from backend.app.genie.service import ChatRequest, chat_turn

router = APIRouter(prefix="/api/genie", tags=["genie"])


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
