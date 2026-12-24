"""Accounts of chat apps and whose they are, the codes that link them, and which server reads each app."""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keystone_chat_app_link",
        sa.Column("app", sa.Text, primary_key=True),
        sa.Column("account", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("body", sa.JSON, nullable=False),
        sa.UniqueConstraint("app", "owner"),
    )
    op.create_index("keystone_chat_app_link_owner", "keystone_chat_app_link", ["owner"])
    op.create_table(
        "keystone_chat_app_code",
        sa.Column("app", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, primary_key=True),
        sa.Column("hashed", sa.Text, nullable=False),
        sa.Column("person", sa.JSON, nullable=False),
        sa.Column("until", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "keystone_chat_app_miss",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("app", sa.Text, nullable=False),
        sa.Column("account", sa.Text, nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("keystone_chat_app_miss_account", "keystone_chat_app_miss", ["app", "account"])
    op.create_table(
        "keystone_chat_app_reader",
        sa.Column("app", sa.Text, primary_key=True),
        sa.Column("server", sa.Text, nullable=False),
        sa.Column("until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("position", sa.Text),
    )


def downgrade() -> None:
    for name in ("reader", "miss", "code", "link"):
        op.drop_table(f"keystone_chat_app_{name}")
