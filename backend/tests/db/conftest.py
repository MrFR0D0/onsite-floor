"""Fixtures for the tests that talk to a real PostgreSQL."""

import asyncio
import os
from collections.abc import AsyncIterator, Iterator

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from onsite_floor.core.database import Database
from onsite_floor.core.settings import Settings
from tests.db.helpers import run_alembic, temporary_database

_REACHABILITY_TIMEOUT_SECONDS = 5


async def _ping(settings: Settings) -> None:
    """Run a trivial query; raise if the database cannot be reached."""
    database = Database(settings)
    try:
        async with asyncio.timeout(_REACHABILITY_TIMEOUT_SECONDS), database.session_factory() as session:
            await session.execute(text("SELECT 1"))
    finally:
        await database.dispose()


@pytest.fixture(scope="session")
def database_settings() -> Settings:
    """Settings that point at the real database, after checking once that it answers.

    On a developer's machine an absent database skips the tests with a hint how to start it. In CI (GitHub Actions
    sets `CI`) the database is always expected, so its absence is a failure: a skip there would hide broken tests.
    """
    settings = Settings()
    try:
        asyncio.run(_ping(settings))
    except (OSError, SQLAlchemyError) as error:
        message = f"the database is not reachable ({type(error).__name__}); start it with `docker compose up -d db`"
        if os.environ.get("CI"):
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    return settings


@pytest.fixture(scope="session")
def migrated_database_settings(database_settings: Settings) -> Iterator[Settings]:
    """Settings that point at a temporary database with all migrations applied, made once for the whole test run.

    The migrations are applied by the same command a developer or a deployment uses, so every run of the tests
    also shows that the migrations build a working schema from an empty database. The working database, with the
    developer's own data, is never touched. The temporary database is dropped when the tests end.
    """
    working_database_url = database_settings.database_url.get_secret_value()
    with temporary_database(working_database_url, "onsite_floor_test") as url:
        run_alembic(url, "upgrade", "head")
        yield database_settings.model_copy(update={"database_url": SecretStr(url)})


_LIST_TABLES = """
    SELECT tablename FROM pg_tables
    WHERE schemaname = 'public' AND tablename <> 'alembic_version'
"""


async def truncate_all_tables(database: Database) -> None:
    """Delete the rows of every table of the application, keeping the tables and the migration record.

    The tables are taken from the database itself, so a table of any new feature is cleaned without a change here.
    `alembic_version` stays: without it the database would look as if no migration had been applied.
    """
    async with database.engine.begin() as connection:
        result = await connection.execute(text(_LIST_TABLES))
        names = result.scalars().all()
        if names:
            quote = connection.dialect.identifier_preparer.quote
            tables = ", ".join(quote(name) for name in names)
            # The names come from the database catalog and are quoted, so nothing from outside reaches the statement.
            await connection.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))  # noqa: S608


@pytest.fixture
async def migrated_database(migrated_database_settings: Settings) -> AsyncIterator[Database]:
    """A `Database` for a temporary database with all migrations applied and no rows in any table.

    Every test that uses it starts from the same empty state, whatever the tests before it did.
    """
    database = Database(migrated_database_settings)
    try:
        await truncate_all_tables(database)
        yield database
    finally:
        await database.dispose()
