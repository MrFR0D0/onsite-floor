"""Tools shared by the tests that use a real PostgreSQL: temporary databases, plain queries and Alembic."""

import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from onsite_floor.core.database import Database
from onsite_floor.core.settings import Settings

# Alembic finds its settings in the `pyproject.toml` of the directory it is started from.
BACKEND_DIRECTORY = Path(__file__).resolve().parents[2]
_COMMAND_TIMEOUT_SECONDS = 60


async def fetch_first_column(url: str, query: str) -> list[str]:
    """Run a query and return the first column of every row as text."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(query))
            return [str(row[0]) for row in result]
    finally:
        await engine.dispose()


async def execute_without_transaction(url: str, statement: str) -> None:
    """Run a statement that PostgreSQL refuses to run inside a transaction, such as `CREATE DATABASE`."""
    engine = create_async_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(statement))
    finally:
        await engine.dispose()


def extensions(url: str) -> list[str]:
    """Names of the extensions that are enabled in the database."""
    return asyncio.run(fetch_first_column(url, "SELECT extname FROM pg_extension"))


def applied_revisions(url: str) -> list[str]:
    """Numbers of the migrations that Alembic has recorded as applied."""
    return asyncio.run(fetch_first_column(url, "SELECT version_num FROM alembic_version"))


@contextmanager
def temporary_database(working_database_url: str, name_prefix: str) -> Iterator[str]:
    """A new database with nothing in it, next to the working one; it is dropped when the block ends.

    It is made from `template0`, which is always empty. The usual template, `template1`, may already have
    extensions: the TimescaleDB image enables its extension there.

    Args:
        working_database_url: The address of the working database; the new one is created on the same server.
        name_prefix: The beginning of the new database's name, which says which tests it belongs to.

    Yields:
        The address of the new database.
    """
    name = f"{name_prefix}_{uuid.uuid4().hex[:8]}"
    asyncio.run(execute_without_transaction(working_database_url, f"CREATE DATABASE {name} TEMPLATE template0"))
    try:
        yield make_url(working_database_url).set(database=name).render_as_string(hide_password=False)
    finally:
        asyncio.run(execute_without_transaction(working_database_url, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


def as_application(owner_url: str) -> str:
    """The address of the same database for the role of the service, which has only the rights it was granted.

    The name and the password are the ones the service itself is configured with.
    """
    service = make_url(Settings().database_url.get_secret_value())
    url = make_url(owner_url).set(username=service.username, password=service.password)
    return url.render_as_string(hide_password=False)


def run_alembic(url: str, *arguments: str) -> str:
    """Run `alembic` against the given database as a separate process and return what it printed.

    A separate process, and not `alembic.command.upgrade(...)` called from the test, for three reasons:

    - The address goes through the environment variable that `env.py` reads. It is set for the new process only, so
      the migration cannot reach the working database instead of the test one.
    - `env.py` configures logging for the whole process and starts an event loop of its own. In a separate process
      this cannot disturb the other tests.
    - The test follows the whole path a developer or a deployment takes: `alembic` started in `backend/`, its
      settings read from `pyproject.toml`, `env.py` run as a script. A mistake anywhere on that path fails the test.
    """
    result = subprocess.run(  # noqa: S603 - the command is fixed, only the arguments come from the tests
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_DIRECTORY,
        env={**os.environ, "ONSITE_FLOOR_MIGRATION_DATABASE_URL": url},
        capture_output=True,
        text=True,
        check=False,
        timeout=_COMMAND_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, f"`alembic {' '.join(arguments)}` failed:\n{result.stderr}"
    return result.stdout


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
            # The audit log has a trigger that forbids this. In the role `replica` triggers do not fire. The setting
            # ends with the transaction, and only a superuser of the database may use it, as the user of the tests is.
            await connection.execute(text("SET LOCAL session_replication_role = replica"))
            # The names come from the database catalog and are quoted, so nothing from outside reaches the statement.
            await connection.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))  # noqa: S608
