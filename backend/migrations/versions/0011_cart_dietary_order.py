"""Bind carts to temporary dietary orders when applicable."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("carts", sa.Column("dietary_order", postgresql.JSONB(), nullable=True))


def downgrade():
    op.drop_column("carts", "dietary_order")
