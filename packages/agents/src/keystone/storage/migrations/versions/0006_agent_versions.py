"""The versions of edited agents, and with which versions a chat's run works."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keystone_agent_version",
        sa.Column("revision", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("spec", sa.JSON),
        sa.Column("base", sa.Text),
        sa.Column("restores", sa.Integer),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.Text),
        sa.Column("note", sa.Text),
        sa.UniqueConstraint("name", "version", name="keystone_agent_version_name"),
    )
    op.add_column("keystone_held_run", sa.Column("agents", sa.JSON))


def downgrade() -> None:
    op.drop_column("keystone_held_run", "agents")
    op.drop_table("keystone_agent_version")
