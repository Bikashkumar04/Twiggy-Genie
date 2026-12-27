import re
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from backend.app.commerce.errors import CommerceError
from backend.app.models import Conversation, ConversationMessage

SAVED_TURNS = 8
CONTEXT_TURNS = 4
SECRET = re.compile(
    r"(?i)\b(?:Bearer\s+[\w.~-]+|(?:gsk_|sk-)[\w-]{12,}|eyJ[\w-]+\.[\w-]+\.[\w-]+|"
    r"(?:password|api[_ -]?key|access[_ -]?token)(?:\s*[:=]\s*|\s+is\s+)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+))"
)


def redact(text: str) -> str:
    return SECRET.sub("[redacted]", text)


def clean_data(value):
    if isinstance(value, dict):
        return {key: clean_data(item) for key, item in value.items() if key.lower() not in {"authorization", "api_key", "access_token", "password"}}
    if isinstance(value, list):
        return [clean_data(item) for item in value]
    return redact(value) if isinstance(value, str) else value


def short_title(text: str) -> str | None:
    text = " ".join(redact(text).split()).strip(" .!?")
    if text.casefold() in {"", "hi", "hey", "hello", "namaste", "नमस्ते", "[redacted]"}:
        return None
    return " ".join(text.split()[:10])[:95]


def lock_conversation(session: Session, user_id: UUID, conversation_id: UUID | None) -> Conversation:
    if conversation_id is None:
        # Insert after MCP returns so the profile foreign key does not lock the cart edit.
        return Conversation(id=uuid4(), user_id=user_id, turns=[], memory={}, title="New chat")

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
    return [
        {"role": entry["role"], "content": entry["content"][:1800]}
        for turn in conversation.turns[-CONTEXT_TURNS:] for entry in turn
        if entry["role"] in ("user", "assistant") and not entry.get("tool_calls") and isinstance(entry.get("content"), str)
    ]


def save_turn(conversation: Conversation, entries: list[dict]) -> None:
    recent = [entry for entry in entries if entry.get("role") != "tool" and not entry.get("tool_calls")]
    conversation.turns = [*conversation.turns, clean_data(recent)][-SAVED_TURNS:]


def recall_messages(session: Session, conversation_id: UUID, query: str) -> list[dict]:
    words = sorted(set(re.findall(r"\w{3,}", query.casefold())), key=len, reverse=True)[:5]
    if not words:
        return []
    content = func.coalesce(ConversationMessage.data["scoped_text"].astext, ConversationMessage.content)
    matches = session.execute(select(ConversationMessage.role, content.label("content")).where(
        ConversationMessage.conversation_id == conversation_id,
        ConversationMessage.data["scope"].astext.is_distinct_from("out_of_scope"),
        or_(*(content.icontains(word, autoescape=True) for word in words)),
    ).order_by(ConversationMessage.sequence.desc()).limit(6))
    return [{"role": row.role, "content": redact(row.content[:500])} for row in reversed(list(matches))]


def append_transcript(session: Session, conversation: Conversation, user_text: str, reply, entries: list[dict], *, scoped_text: str = "") -> None:
    now = datetime.now(timezone.utc)
    conversation.updated_at = now
    if conversation.title == "New chat" and not (conversation.memory or {}).get("renamed"):
        conversation.title = short_title(user_text) or conversation.title
    session.add(conversation)
    if conversation in session.new:
        session.flush()
    data = reply.model_dump(mode="json", include={"components", "tools", "order_id", "intent", "scope", "scope_notice"})
    data["tool_trace"] = [entry for entry in entries if entry.get("role") == "tool" or entry.get("tool_calls")]
    session.add_all([
        ConversationMessage(conversation_id=conversation.id, role="user", content=redact(user_text), data={
            "scope": reply.scope, **({"scoped_text": redact(scoped_text)} if reply.scope == "mixed" else {}),
        }, created_at=now),
        ConversationMessage(conversation_id=conversation.id, role="assistant", content=redact(reply.message), data=clean_data(data), created_at=now),
    ])
