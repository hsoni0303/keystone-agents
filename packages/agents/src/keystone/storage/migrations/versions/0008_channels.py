"""Channels, and the chats that stand in one or were opened by an agent."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "keystone_channel",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("about", sa.Text, nullable=False, server_default=""),
        sa.Column("by_agent", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("archived", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )
    op.create_index("keystone_channel_named", "keystone_channel", ["owner", sa.text("lower(name)")], unique=True,
                    postgresql_where=sa.text("NOT archived"))
    op.create_table(
        "keystone_placed",
        sa.Column("thread", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("channel", sa.Text, sa.ForeignKey("keystone_channel.id", ondelete="SET NULL")),
        sa.Column("by_agent", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("asked_in", sa.Text),
        sa.Column("run_id", sa.Text),
        sa.Column("said", sa.JSON, nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )
    newest = [sa.text("created_at DESC"), sa.text("thread DESC")]
    op.create_index("keystone_placed_channel", "keystone_placed", ["channel", *newest])
    op.create_index("keystone_placed_asked_in", "keystone_placed", ["asked_in", *newest],
                    postgresql_where=sa.text("asked_in IS NOT NULL"))
    op.create_index("keystone_placed_run", "keystone_placed", ["run_id"],
                    postgresql_where=sa.text("run_id IS NOT NULL"))


def downgrade() -> None:
    op.drop_table("keystone_placed")
    op.drop_table("keystone_channel")
