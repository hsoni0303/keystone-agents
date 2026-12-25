"""Alembic's entry: runs the migrations on the database that `keystone.storage.database` names."""

from alembic import context
from sqlalchemy import create_engine, pool

from keystone.storage.database import VERSION_TABLE

engine = create_engine(context.config.attributes["url"], poolclass=pool.NullPool)
with engine.connect() as connection:
    context.configure(connection=connection, version_table=VERSION_TABLE)
    with context.begin_transaction():
        context.run_migrations()
