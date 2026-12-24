"""The notes of people."""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keystone_note",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("thread", sa.Text),
        sa.Column("body", sa.JSON, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("keystone_note_owner", "keystone_note", ["owner", sa.text("updated_at DESC"), sa.text("id DESC")])
    op.create_index("keystone_note_thread", "keystone_note", ["thread"],
                    postgresql_where=sa.text("thread IS NOT NULL"))


def downgrade() -> None:
    op.drop_table("keystone_note")
