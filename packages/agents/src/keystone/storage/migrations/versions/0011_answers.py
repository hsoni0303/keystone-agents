"""Answers kept to be looked at later, and their scores."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    texts = sa.text("'{}'")
    op.create_table(
        "keystone_answer",
        sa.Column("run_id", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("workspace", sa.Text, nullable=False),
        sa.Column("thread", sa.Text, nullable=False, index=True),
        sa.Column("names", ARRAY(sa.Text), nullable=False, server_default=texts),
        sa.Column("support", sa.Text, nullable=False, index=True),
        sa.Column("due", ARRAY(sa.Text), nullable=False, server_default=texts),
        sa.Column("taken_until", sa.DateTime(timezone=True)),
        sa.Column("tries", sa.Integer, nullable=False, server_default="0"),
        sa.Column("body", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("keystone_answer_newest", "keystone_answer", ["created_at", "run_id"])
    op.create_index("keystone_answer_due", "keystone_answer", ["created_at"], postgresql_where=sa.text("due <> '{}'"))
    op.create_table(
        "keystone_score",
        sa.Column("run_id", sa.Text, sa.ForeignKey("keystone_answer.run_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("name", sa.Text, primary_key=True),
        sa.Column("good", sa.Boolean, nullable=False),
        sa.Column("withdrawn", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("sent", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("body", sa.JSON, nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("keystone_score_bad", "keystone_score", ["run_id"], postgresql_where=sa.text("NOT good"))
    op.create_index("keystone_score_unsent", "keystone_score", ["changed_at"], postgresql_where=sa.text("NOT sent"))


def downgrade() -> None:
    op.drop_table("keystone_score")
    op.drop_table("keystone_answer")
