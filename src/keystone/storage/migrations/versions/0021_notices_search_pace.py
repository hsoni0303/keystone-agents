"""What people are told, what was said in their chats, to be searched, and how fast they ask."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TSVECTOR

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keystone_notice",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("about", sa.Text, nullable=False),
        sa.Column("thread", sa.Text),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True)),
        sa.Column("body", sa.JSON, nullable=False),
    )
    op.create_index("keystone_notice_owner", "keystone_notice", ["owner", sa.text("at DESC"), sa.text("id DESC")])
    op.create_index("keystone_notice_about", "keystone_notice", ["kind", "about"])
    for column in ("thread", "at"):
        op.create_index(f"keystone_notice_{column}", "keystone_notice", [column])
    op.add_column("keystone_chat", sa.Column("searchable", sa.Boolean, nullable=False, server_default="false"))
    op.create_table(
        "keystone_exchange",
        sa.Column("thread", sa.Text, primary_key=True),
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("question", sa.Text, nullable=False),
        sa.Column("answer", sa.Text, nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("words", TSVECTOR, nullable=False),
    )
    op.create_index("keystone_exchange_owner", "keystone_exchange", ["owner"])
    op.create_index("keystone_exchange_words", "keystone_exchange", ["words"], postgresql_using="gin")
    op.create_table(  # written with every request, and worth nothing after a crash
        "keystone_pace",
        sa.Column("owner", sa.Text, primary_key=True),
        sa.Column("free_at", sa.DateTime(timezone=True), nullable=False),
        prefixes=["UNLOGGED"],
    )


def downgrade() -> None:
    op.drop_table("keystone_pace")
    op.drop_table("keystone_exchange")
    op.drop_column("keystone_chat", "searchable")
    op.drop_table("keystone_notice")
