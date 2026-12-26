"""What a piece of work waits for: the chats whose results it needs."""

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("keystone_placed", sa.Column("after", sa.JSON, nullable=False, server_default="[]"))


def downgrade() -> None:
    op.drop_column("keystone_placed", "after")
