"""How deep a chat that an agent opened is worked on, and what it was given of the chat it was opened from."""

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("keystone_placed", sa.Column("depth", sa.Text))
    op.add_column("keystone_placed", sa.Column("chat", sa.JSON, nullable=False, server_default="[]"))
    op.create_index("keystone_placed_work", "keystone_placed", ["owner", sa.text("created_at DESC"),
                                                                sa.text("thread DESC")],
                    postgresql_where=sa.text("by_agent"))


def downgrade() -> None:
    op.drop_index("keystone_placed_work", "keystone_placed")
    op.drop_column("keystone_placed", "chat")
    op.drop_column("keystone_placed", "depth")
