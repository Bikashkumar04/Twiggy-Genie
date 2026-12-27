"""Add conversation metadata and a durable transcript."""
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("conversations", sa.Column("title", sa.String(100), nullable=False, server_default="New chat"))
    for name in ("created_at", "updated_at"):
        op.add_column("conversations", sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.add_column("conversations", sa.Column("memory", postgresql.JSONB, nullable=False, server_default="{}"))
    op.create_index("ix_conversations_owner_updated", "conversations", ["user_id", "updated_at"])
    messages = op.create_table(
        "conversation_messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sequence", sa.BigInteger(), sa.Identity(), unique=True, nullable=False),
        sa.Column("role", sa.String(12), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("data", postgresql.JSONB, nullable=False, server_default="{}"),
    )
    op.create_index("ix_conversation_messages_thread_sequence", "conversation_messages", ["conversation_id", "sequence"])
    connection = op.get_bind()
    from backend.app.genie.conversations import redact, short_title

    conversations = sa.table("conversations", sa.column("id", sa.Uuid), sa.column("turns", postgresql.JSONB), sa.column("title"))
    for conversation in connection.execute(sa.select(conversations.c.id, conversations.c.turns)):
        rows = [
            {"id": uuid4(), "conversation_id": conversation.id, "role": entry["role"], "content": redact(entry["content"])}
            for turn in conversation.turns for entry in turn
            if entry.get("role") in {"user", "assistant"} and not entry.get("tool_calls") and isinstance(entry.get("content"), str)
        ]
        if rows:
            connection.execute(sa.insert(messages), rows)
        title = next((short_title(row["content"]) for row in rows if row["role"] == "user" and short_title(row["content"])), None)
        if title:
            connection.execute(sa.update(conversations).where(conversations.c.id == conversation.id).values(title=title))


def downgrade():
    op.drop_table("conversation_messages")
    op.drop_index("ix_conversations_owner_updated", table_name="conversations")
    for name in ("memory", "updated_at", "created_at", "title"):
        op.drop_column("conversations", name)
