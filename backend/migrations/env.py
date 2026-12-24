"""Alembic environment: how migrations reach the database and what they are compared against.

Alembic runs this file for every command (`alembic upgrade head`, `alembic current`, ...).
"""

import asyncio

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from onsite_floor.core.audit import models as audit_models
from onsite_floor.core.logging import configure_logging
from onsite_floor.core.orm import Base
from onsite_floor.core.settings import MigrationSettings, get_settings
from onsite_floor.features.auth.data import models as auth_models

# Migrations log in the same format as the application, at the level from the same settings.
configure_logging(get_settings())

# The migrations have an address of their own (ONSITE_FLOOR_MIGRATION_DATABASE_URL): the same database as the
# application uses, but the account that owns the tables.
database_url = MigrationSettings().migration_database_url.get_secret_value()

# The description of the tables that Alembic compares the database with to propose migrations. A model registers
# its table here when its module is imported, so every module with models must be imported above this line.
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Print the SQL of the migrations instead of running it (`alembic upgrade head --sql`)."""
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Apply the migrations through an open connection."""
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Connect to the database with the asynchronous driver and apply the migrations."""
    # No pool: a migration is one short-lived run, so a connection that is kept for reuse has no purpose.
    engine = create_async_engine(database_url, poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_async_migrations())
