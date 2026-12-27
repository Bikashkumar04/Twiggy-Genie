"""Record an optional reason on cancelled order history events."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("order_status_history", sa.Column("reason", sa.String(250), nullable=True))


def downgrade() -> None:
    op.drop_column("order_status_history", "reason")
