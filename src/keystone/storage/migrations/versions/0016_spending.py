"""What people's questions used, by day and by chat."""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0014"
branch_labels = None
depends_on = None


def _counts() -> list[sa.Column]:
    tokens = [sa.Column(name, sa.BigInteger, nullable=False, server_default="0")
              for name in ("read", "cached", "stored", "written", "reasoning")]
    return [*tokens, sa.Column("cost", sa.Double, nullable=False, server_default="0")]


def upgrade() -> None:
    op.create_table(
        "keystone_spent_day",
        sa.Column("owner", sa.Text, primary_key=True),
        sa.Column("day", sa.Date, primary_key=True),
        *_counts(),
        sa.Column("more_cost", sa.Double, nullable=False, server_default="0"),
        sa.Column("more_tokens", sa.BigInteger, nullable=False, server_default="0"),
    )
    op.create_index("keystone_spent_day_day", "keystone_spent_day", ["day"])
    op.create_table("keystone_spent_chat", sa.Column("thread", sa.Text, primary_key=True), *_counts())


def downgrade() -> None:
    op.drop_table("keystone_spent_chat")
    op.drop_table("keystone_spent_day")
