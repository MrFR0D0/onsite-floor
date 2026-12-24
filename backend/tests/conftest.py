"""Shared fixtures."""

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from onsite_floor.app import create_app
from onsite_floor.core.database import Database
from onsite_floor.core.settings import MigrationSettings, Settings
from tests.db.helpers import as_application, run_alembic, temporary_database, truncate_all_tables


@pytest.fixture
def client() -> TestClient:
    """A test client for a fresh application with explicit, environment-independent settings."""
    app = create_app(Settings(fastapi_debug_mode=False))
    return TestClient(app)


@pytest.fixture
def restore_logging() -> Iterator[None]:
    """Undo any logging configuration a test applies, so other tests are not affected.

    The state of every logger that exists before the test is saved and restored afterwards,
    so new libraries need no changes here. Loggers created during the test go back to defaults.
    """

    def all_loggers() -> list[logging.Logger]:
        known = [item for item in logging.root.manager.loggerDict.values() if isinstance(item, logging.Logger)]
        return [logging.root, *known]

    saved = {logger: (logger.handlers[:], logger.level, logger.propagate, logger.disabled) for logger in all_loggers()}
    disable_level = logging.root.manager.disable
    yield
    for logger in all_loggers():
        handlers, level, propagate, disabled = saved.get(logger, ([], logging.NOTSET, True, False))
        logger.handlers[:] = handlers
        logger.setLevel(level)
        logger.propagate = propagate
        logger.disabled = disabled
    logging.disable(disable_level)


# Fixtures for the tests that talk to a real PostgreSQL. They live here, and not in `tests/db`, because the contract
# tests in `tests/contract` use the same database as well.
#
# Two accounts are used, as in a real installation. The owner prepares: creates databases, applies migrations, empties
# tables. The code of the service runs as `onsite_floor_app`, so a right it lacks fails a test and not a customer.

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
    """Settings that point at the real database as its owner, after checking once that it answers.

    On a developer's machine an absent database skips the tests with a hint how to start it. In CI (GitHub Actions
    sets `CI`) the database is always expected, so its absence is a failure: a skip there would hide broken tests.
    """
    settings = Settings(database_url=MigrationSettings().migration_database_url)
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
    """The owner's settings for a temporary database with all migrations applied, made once for the whole test run.

    The migrations are applied by the same command a developer or a deployment uses, so every run of the tests
    also shows that the migrations build a working schema from an empty database. The working database, with the
    developer's own data, is never touched. The temporary database is dropped when the tests end.
    """
    working_database_url = database_settings.database_url.get_secret_value()
    with temporary_database(working_database_url, "onsite_floor_test") as url:
        run_alembic(url, "upgrade", "head")
        yield database_settings.model_copy(update={"database_url": SecretStr(url)})


@pytest.fixture(scope="session")
def application_settings(migrated_database_settings: Settings) -> Settings:
    """The settings of the service for the same temporary database."""
    url = as_application(migrated_database_settings.database_url.get_secret_value())
    return migrated_database_settings.model_copy(update={"database_url": SecretStr(url)})


@pytest.fixture
async def migrated_database(migrated_database_settings: Settings) -> AsyncIterator[Database]:
    """The owner's `Database` for a temporary database with all migrations applied and no rows in any table.

    Every test that uses it starts from the same empty state, whatever the tests before it did.
    """
    database = Database(migrated_database_settings)
    try:
        await truncate_all_tables(database)
        yield database
    finally:
        await database.dispose()


@pytest.fixture
async def application_database(
    migrated_database: Database,  # it empties the tables, which the service may not do
    application_settings: Settings,
) -> AsyncIterator[Database]:
    """The same empty temporary database, as the service sees it."""
    database = Database(application_settings)
    try:
        yield database
    finally:
        await database.dispose()
