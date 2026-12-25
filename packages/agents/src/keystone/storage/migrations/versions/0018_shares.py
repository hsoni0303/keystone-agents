"""Chats shared to be read, and which chats are incognito."""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("keystone_chat", sa.Column("incognito", sa.Boolean, nullable=False, server_default="false"))
    op.create_table(
        "keystone_share",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("key_hash", sa.Text, nullable=False, unique=True),
        sa.Column("thread", sa.Text, nullable=False),
        sa.Column("body", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("keystone_share_owner", "keystone_share", ["owner", sa.text("created_at DESC"), sa.text("id DESC")])
    for column in ("thread", "expires_at"):
        op.create_index(f"keystone_share_{column}", "keystone_share", [column])


def downgrade() -> None:
    op.drop_table("keystone_share")
    op.drop_column("keystone_chat", "incognito")
