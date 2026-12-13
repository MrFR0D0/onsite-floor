"""Tests of the migrations against a real PostgreSQL.

Every test creates a database of its own and runs Alembic against it as a separate process, the same way it is run
in a terminal. The working database stays untouched: reverting a migration drops the extension, and a test that
fails in the middle must not leave the shared database without it.
"""

import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from onsite_floor.core.settings import Settings

pytestmark = pytest.mark.db

# Alembic finds its settings in the `pyproject.toml` of the directory it is started from.
BACKEND_DIRECTORY = Path(__file__).resolve().parents[2]
_COMMAND_TIMEOUT_SECONDS = 60


async def _fetch_first_column(url: str, query: str) -> list[str]:
    """Run a query and return the first column of every row as text."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(query))
            return [str(row[0]) for row in result]
    finally:
        await engine.dispose()


async def _execute_without_transaction(url: str, statement: str) -> None:
    """Run a statement that PostgreSQL refuses to run inside a transaction, such as `CREATE DATABASE`."""
    engine = create_async_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(statement))
    finally:
        await engine.dispose()


def _extensions(url: str) -> list[str]:
    """Names of the extensions that are enabled in the database."""
    return asyncio.run(_fetch_first_column(url, "SELECT extname FROM pg_extension"))


def _applied_revisions(url: str) -> list[str]:
    """Numbers of the migrations that Alembic has recorded as applied."""
    return asyncio.run(_fetch_first_column(url, "SELECT version_num FROM alembic_version"))


def _alembic(url: str, *arguments: str) -> str:
    """Run `alembic` against the given database as a separate process and return what it printed.

    A separate process, and not `alembic.command.upgrade(...)` called from the test, for three reasons:

    - The address goes through the environment variable that the application reads as well. Called from the test,
      `env.py` would use the settings this process has already read (they may be cached), and the migration could
      reach the working database instead of the test one.
    - `env.py` configures logging for the whole process and starts an event loop of its own. In a separate process
      this cannot disturb the other tests.
    - The test follows the whole path a developer or a deployment takes: `alembic` started in `backend/`, its
      settings read from `pyproject.toml`, `env.py` run as a script. A mistake anywhere on that path fails the test.
    """
    result = subprocess.run(  # noqa: S603 - the command is fixed, only the arguments come from the tests
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_DIRECTORY,
        env={**os.environ, "ONSITE_FLOOR_DATABASE_URL": url},
        capture_output=True,
        text=True,
        check=False,
        timeout=_COMMAND_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, f"`alembic {' '.join(arguments)}` failed:\n{result.stderr}"
    return result.stdout


@pytest.fixture
def empty_database_url(database_settings: Settings) -> Iterator[str]:
    """The address of a new database with nothing in it, dropped after the test.

    It is made from `template0`, which is always empty. The usual template, `template1`, may already have
    extensions: the TimescaleDB image enables its extension there.
    """
    working_database_url = database_settings.database_url.get_secret_value()
    name = f"onsite_floor_migration_test_{uuid.uuid4().hex[:8]}"
    asyncio.run(_execute_without_transaction(working_database_url, f"CREATE DATABASE {name} TEMPLATE template0"))
    try:
        yield make_url(working_database_url).set(database=name).render_as_string(hide_password=False)
    finally:
        asyncio.run(_execute_without_transaction(working_database_url, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


def test_migrations_can_be_applied_reverted_and_applied_again(empty_database_url: str) -> None:
    """The whole life of the migrations: apply, revert, apply again, and the database follows each step."""
    head = _alembic(empty_database_url, "heads").split()[0]
    assert "timescaledb" not in _extensions(empty_database_url), "the test database must start without the extension"

    _alembic(empty_database_url, "upgrade", "head")
    assert "timescaledb" in _extensions(empty_database_url), "upgrade must enable the extension"
    assert _applied_revisions(empty_database_url) == [head], "upgrade must record the latest migration"

    _alembic(empty_database_url, "downgrade", "base")
    assert "timescaledb" not in _extensions(empty_database_url), "downgrade must disable the extension"
    assert _applied_revisions(empty_database_url) == [], "downgrade must clear the record"

    _alembic(empty_database_url, "upgrade", "head")
    assert "timescaledb" in _extensions(empty_database_url), "a second upgrade must enable the extension again"
    assert _applied_revisions(empty_database_url) == [head], "a second upgrade must record the migration again"


def test_upgrade_works_when_the_extension_is_already_enabled(empty_database_url: str) -> None:
    """The image enables the extension in the working database, so the migration meets it already there."""
    asyncio.run(_execute_without_transaction(empty_database_url, "CREATE EXTENSION timescaledb"))

    _alembic(empty_database_url, "upgrade", "head")

    assert "timescaledb" in _extensions(empty_database_url), "the extension must stay enabled"
    assert _applied_revisions(empty_database_url) != [], "the migration must be recorded even if it had nothing to do"
