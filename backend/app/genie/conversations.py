from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from backend.app.commerce.errors import CommerceError
from backend.app.models import Conversation

SAVED_TURNS = 8
CONTEXT_TURNS = 4


def lock_conversation(session: Session, user_id: UUID, conversation_id: UUID | None) -> Conversation:
    if conversation_id is None:
        # Insert after MCP returns so the profile foreign key does not lock the cart edit.
        return Conversation(id=uuid4(), user_id=user_id, turns=[])

    query = select(Conversation).where(
        Conversation.id == conversation_id, Conversation.user_id == user_id
    ).with_for_update(nowait=True)
    try:
        conversation = session.scalar(query)
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) == "55P03":
            raise CommerceError("conversation_busy", "Wait for the current reply to finish") from error
        raise
    if conversation is None:
        raise CommerceError("conversation_not_found", "Conversation not found", 404)
    return conversation


def conversation_context(conversation: Conversation) -> list[dict]:
    recent = conversation.turns[-CONTEXT_TURNS:]
    if not recent:
        return []
    context = [
        entry for turn in recent[:-1] for entry in turn
        if entry["role"] in ("user", "assistant") and not entry.get("tool_calls")
    ]
    return [*context, *(entry for entry in recent[-1] if entry["role"] in ("user", "assistant", "tool"))]


def save_turn(conversation: Conversation, entries: list[dict]) -> None:
    conversation.turns = [*conversation.turns, entries][-SAVED_TURNS:]
