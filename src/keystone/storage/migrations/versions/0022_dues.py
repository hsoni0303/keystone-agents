"""What is to be done for people at a time: what is sent once their quiet hours end, a brief, a reminder."""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keystone_due",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("what", sa.Text, nullable=False),
        sa.Column("ready_at", sa.DateTime(timezone=True)),
        sa.Column("body", sa.JSON, nullable=False),
    )
    op.create_index("keystone_due_ready", "keystone_due", ["what", "ready_at"],
                    postgresql_where=sa.text("ready_at IS NOT NULL"))


def downgrade() -> None:
    op.drop_table("keystone_due")
