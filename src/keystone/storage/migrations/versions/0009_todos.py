"""The to-do lists of people."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keystone_todo",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("due", sa.Date),
        sa.Column("thread", sa.Text),
        sa.Column("work", sa.Text),
        sa.Column("run_id", sa.Text),
        sa.Column("body", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("keystone_todo_owner", "keystone_todo", ["owner", "state", sa.text("updated_at DESC")])
    for column in ("thread", "work", "run_id"):
        op.create_index(f"keystone_todo_{column}", "keystone_todo", [column],
                        postgresql_where=sa.text(f"{column} IS NOT NULL"))


def downgrade() -> None:
    op.drop_table("keystone_todo")
