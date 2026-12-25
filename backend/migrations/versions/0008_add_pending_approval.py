"""Persist the exact order quote a Genie user can approve."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("pending_approval", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("conversations", "pending_approval")
