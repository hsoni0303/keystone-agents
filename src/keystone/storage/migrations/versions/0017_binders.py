"""Binders, and the chats in them."""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keystone_binder",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("body", sa.JSON, nullable=False),
    )
    op.create_index("keystone_binder_owner", "keystone_binder", ["owner"])
    op.create_table(
        "keystone_filed",
        sa.Column("thread", sa.Text, primary_key=True),
        sa.Column("binder", sa.Text, sa.ForeignKey("keystone_binder.id", ondelete="CASCADE"), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("keystone_filed_binder", "keystone_filed",
                    ["binder", sa.text("at DESC"), sa.text("thread DESC")])


def downgrade() -> None:
    op.drop_table("keystone_filed")
    op.drop_table("keystone_binder")
