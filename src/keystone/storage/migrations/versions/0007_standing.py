"""Standing agents, their runs and what their people are told."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def _time(name: str, *, needed: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=not needed)


def _whose() -> sa.Column:
    return sa.Column("agent", sa.Text, sa.ForeignKey("keystone_standing.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "keystone_standing",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column("asked_in", sa.Text),
        _time("next_at"), _time("created_at", needed=True), _time("updated_at", needed=True),
        sa.Column("body", sa.JSON, nullable=False),
    )
    op.create_index("keystone_standing_owner", "keystone_standing",
                    ["owner", sa.text("created_at DESC"), sa.text("id DESC")])
    op.create_index("keystone_standing_due", "keystone_standing", ["next_at"],
                    postgresql_where=sa.text("next_at IS NOT NULL"))
    op.create_index("keystone_standing_asked_in", "keystone_standing", ["asked_in"],
                    postgresql_where=sa.text("asked_in IS NOT NULL"))
    op.create_table(
        "keystone_standing_run",
        sa.Column("id", sa.Text, primary_key=True),
        _whose(),
        sa.Column("server", sa.Text),
        _time("due_at", needed=True), _time("ready_at", needed=True), _time("beat_at"), _time("ended_at"),
        sa.Column("body", sa.JSON, nullable=False),
    )
    op.create_index("keystone_standing_run_agent", "keystone_standing_run",
                    ["agent", sa.text("due_at DESC"), sa.text("id DESC")])
    op.create_index("keystone_standing_run_open", "keystone_standing_run", ["agent"], unique=True,
                    postgresql_where=sa.text("ended_at IS NULL"))
    op.create_table(
        "keystone_standing_news",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        _whose(),
        _time("at", needed=True), _time("seen_at"),
        sa.Column("body", sa.JSON, nullable=False),
    )
    op.create_index("keystone_standing_news_owner", "keystone_standing_news",
                    ["owner", sa.text("at DESC"), sa.text("id DESC")])
    op.create_index("keystone_standing_news_agent", "keystone_standing_news", ["agent"])


def downgrade() -> None:
    for table in ("news", "run"):
        op.drop_table(f"keystone_standing_{table}")
    op.drop_table("keystone_standing")
