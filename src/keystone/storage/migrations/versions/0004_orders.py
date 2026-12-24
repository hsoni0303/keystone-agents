"""What a person asks of a run that works on another server: stop, a message, answer now."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keystone_order",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        sa.Column("thread", sa.Text, nullable=False),
        sa.Column("run_id", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("body", sa.JSON, nullable=False),
        sa.Column("taken", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("done", sa.Boolean),
        sa.ForeignKeyConstraint(["thread", "run_id"], ["keystone_run.thread", "keystone_run.run_id"],
                                ondelete="CASCADE"),
    )
    op.create_index("keystone_order_run", "keystone_order", ["thread", "run_id"])


def downgrade() -> None:
    op.drop_table("keystone_order")
