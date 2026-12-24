"""Requests people send and approve."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keystone_request",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("workspace", sa.Text, nullable=False),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("roles", sa.ARRAY(sa.Text), nullable=False),
        sa.Column("people", sa.ARRAY(sa.Text), nullable=False),
        sa.Column("approver", sa.Text),
        sa.Column("decided_by", sa.Text),
        sa.Column("thread", sa.Text),
        sa.Column("body", sa.JSON, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    newest = [sa.text("updated_at DESC"), sa.text("id DESC")]
    op.create_index("keystone_request_owner", "keystone_request", ["workspace", "owner", *newest])
    op.create_index("keystone_request_decided", "keystone_request", ["workspace", "decided_by", *newest],
                    postgresql_where=sa.text("decided_by IS NOT NULL"))
    op.create_index("keystone_request_waiting", "keystone_request", ["workspace", *newest],
                    postgresql_where=sa.text("status = 'sent'"))
    op.create_index("keystone_request_thread", "keystone_request", ["thread"],
                    postgresql_where=sa.text("thread IS NOT NULL"))


def downgrade() -> None:
    op.drop_table("keystone_request")
