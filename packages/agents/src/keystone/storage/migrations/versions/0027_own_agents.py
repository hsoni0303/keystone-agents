"""The agents that people made, the chats that are theirs, and whom of the project's team a person removed."""

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keystone_own_agent",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("body", sa.JSON, nullable=False),
    )
    op.create_index("keystone_own_agent_owner", "keystone_own_agent", ["owner"])
    # no foreign key: the chat of an agent that is gone still says whose it was
    op.create_table(
        "keystone_own_chat",
        sa.Column("thread", sa.Text, primary_key=True),
        sa.Column("agent", sa.Text, nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("keystone_own_chat_agent", "keystone_own_chat",
                    ["agent", sa.text("at DESC"), sa.text("thread DESC")])
    op.create_table(
        "keystone_removed",
        sa.Column("owner", sa.Text, primary_key=True),
        sa.Column("agent", sa.Text, primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("keystone_removed")
    op.drop_table("keystone_own_chat")
    op.drop_table("keystone_own_agent")
