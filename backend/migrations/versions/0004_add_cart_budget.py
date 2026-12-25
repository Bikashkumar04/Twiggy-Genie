"""Persist request-specific cart budgets."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("carts", sa.Column("budget_limit_paise", sa.Integer(), nullable=True))
    op.create_check_constraint("ck_carts_budget_limit", "carts", "budget_limit_paise >= 0")


def downgrade() -> None:
    op.drop_constraint("ck_carts_budget_limit", "carts", type_="check")
    op.drop_column("carts", "budget_limit_paise")
