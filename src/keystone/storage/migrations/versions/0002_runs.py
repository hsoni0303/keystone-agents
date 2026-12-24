"""The runs of every chat with their events, and the questions that wait in its queue."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "keystone_run",
        sa.Column("thread", sa.Text, primary_key=True),
        sa.Column("run_id", sa.Text, primary_key=True),
        sa.Column("agent", sa.Text, nullable=False),
        sa.Column("person", sa.JSON, nullable=False),
        sa.Column("request", sa.JSON, nullable=False),
        sa.Column("outcome", sa.Text),
        sa.Column("server", sa.Text, nullable=False),
        sa.Column("tries", sa.Integer, nullable=False, server_default="1"),
        sa.Column("beat_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("replays", sa.Boolean, nullable=False, server_default="true"),
    )
    op.create_index("keystone_run_going", "keystone_run", ["thread"], unique=True,
                    postgresql_where=sa.text("outcome IS NULL"))
    op.create_index("keystone_run_ended", "keystone_run", ["ended_at"],
                    postgresql_where=sa.text("replays AND outcome IS NOT NULL"))
    op.create_index("keystone_run_started", "keystone_run", ["thread", "started_at"])
    op.create_table(
        "keystone_run_event",
        sa.Column("thread", sa.Text, primary_key=True),
        sa.Column("run_id", sa.Text, primary_key=True),
        sa.Column("n", sa.Integer, primary_key=True),
        sa.Column("event", sa.JSON, nullable=False),
        sa.ForeignKeyConstraint(["thread", "run_id"], ["keystone_run.thread", "keystone_run.run_id"],
                                ondelete="CASCADE"),
    )
    op.create_table(
        "keystone_queue",
        sa.Column("thread", sa.Text, primary_key=True),
        sa.Column("doc", sa.JSON, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("keystone_queue")
    op.drop_table("keystone_run_event")
    op.drop_table("keystone_run")
