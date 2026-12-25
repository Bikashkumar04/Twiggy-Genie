import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from groq import APIError, AsyncGroq
from pydantic import BaseModel, StringConstraints

from backend.app.api.dependencies import CurrentProfile, DbSession, bearer, unauthorized
from backend.app.genie.cart_changes import try_milder_swap
from backend.app.genie.conversations import conversation_context, lock_conversation, save_turn
from backend.app.genie.graph import CHAT_TOOLS, SYSTEM_PROMPT, GenieReply, Usage, run_turn
from backend.app.genie.mcp_client import connect_mcp

router = APIRouter(prefix="/api/genie", tags=["genie"])
logger = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    conversation_id: UUID | None = None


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
    settings = request.app.state.genie_settings
    if settings.groq_api_key is None or not settings.groq_api_key.get_secret_value():
        raise HTTPException(status_code=503, detail="Genie needs a Groq API key")
    conversation = lock_conversation(session, profile.user_id, data.conversation_id)
    preferences = f"City: {profile.city}. Diet: {profile.diet}. Default budget: ₹{profile.budget_paise // 100}."
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT + "\n" + preferences},
        *conversation_context(conversation),
    ]
    try:
        async with AsyncGroq(api_key=settings.groq_api_key.get_secret_value(), timeout=20, max_retries=0) as groq:
            async with connect_mcp(settings.genie_mcp_url, credentials.credentials) as mcp:
                entry = {"role": "user", "content": data.message}
                change = await try_milder_swap(mcp, data.message)
                if change is None:
                    result = await run_turn(groq, settings.groq_model, mcp, [*messages, entry], CHAT_TOOLS)
                else:
                    result = {
                        "reply": change.reply, "events": change.events, "cart": change.cart,
                        "messages": [*messages, entry, {"role": "assistant", "content": change.reply}],
                        "input_tokens": 0, "output_tokens": 0,
                    }
    except (APIError, ExceptionGroup) as error:
        logger.warning("Genie request failed (%s)", type(error).__name__)
        raise HTTPException(status_code=502, detail="Genie could not complete the request") from None
    reply = GenieReply(
        message=result["reply"] or "Could you narrow down what you’d like?",
        conversation_id=conversation.id,
        tools=result["events"],
        usage=Usage(input_tokens=result["input_tokens"], output_tokens=result["output_tokens"]),
        cart=result["cart"],
    )
    save_turn(conversation, result["messages"][len(messages):])
    session.add(conversation)
    session.commit()
    return reply
