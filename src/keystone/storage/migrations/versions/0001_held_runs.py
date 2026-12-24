"""What a chat's runs hold: their results, and what a run needs to go on in another process.

Documents are `json`, not `jsonb`: the order of a row's columns is the order they are shown in.
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keystone_result",
        sa.Column("thread", sa.Text, primary_key=True),
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("doc", sa.JSON, nullable=False),
        sa.Column("position", sa.BigInteger, sa.Identity(), nullable=False),
    )
    op.create_table(
        "keystone_held_run",
        sa.Column("thread", sa.Text, primary_key=True),
        sa.Column("notes", sa.JSON, nullable=False),
        sa.Column("waiting", sa.Text),
        sa.Column("taken_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )


def downgrade() -> None:
    op.drop_table("keystone_held_run")
    op.drop_table("keystone_result")
