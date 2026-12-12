"""Tests against a real PostgreSQL with TimescaleDB: what the tests without a database can only imitate."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from onsite_floor.app import create_app
from onsite_floor.core.database import Database
from onsite_floor.core.settings import Settings

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("database_settings")]

_TERMINATION_WAIT_MILLISECONDS = 5000


@asynccontextmanager
async def open_database(settings: Settings) -> AsyncIterator[Database]:
    """A `Database` that is closed when the block ends, so no test leaves connections behind."""
    database = Database(settings)
    try:
        yield database
    finally:
        await database.dispose()


@pytest.mark.anyio
async def test_a_session_runs_a_query(database_settings: Settings) -> None:
    """The whole chain works: settings, driver, pool, session, and the database answers."""
    async with open_database(database_settings) as database, database.session_factory() as session:
        answer = (await session.execute(text("SELECT 1"))).scalar_one()

    assert answer == 1, "a trivial query must return its value"


@pytest.mark.anyio
async def test_timescaledb_extension_is_installed(database_settings: Settings) -> None:
    """The image brings TimescaleDB and the database has it enabled; the first migration relies on that."""
    query = text("SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'")
    async with open_database(database_settings) as database, database.session_factory() as session:
        version = (await session.execute(query)).scalar_one_or_none()

    assert version is not None, "the timescaledb extension must be enabled in the database"


@pytest.mark.anyio
async def test_work_is_kept_only_after_commit(database_settings: Settings) -> None:
    """A session that is closed without `commit()` leaves no trace; after `commit()` the data stays."""
    async with open_database(database_settings) as database:
        async with database.session_factory() as session:
            await session.execute(text("DROP TABLE IF EXISTS session_probe"))
            await session.execute(text("CREATE TABLE session_probe (x integer)"))
            await session.commit()
        try:
            async with database.session_factory() as session:
                await session.execute(text("INSERT INTO session_probe VALUES (1)"))
                # no commit: closing the session must undo the insert

            async with database.session_factory() as session:
                rows_after_close = (await session.execute(text("SELECT count(*) FROM session_probe"))).scalar_one()
                await session.execute(text("INSERT INTO session_probe VALUES (2)"))
                await session.commit()

            async with database.session_factory() as session:
                rows_after_commit = (await session.execute(text("SELECT count(*) FROM session_probe"))).scalar_one()
        finally:
            async with database.session_factory() as session:
                await session.execute(text("DROP TABLE IF EXISTS session_probe"))
                await session.commit()

    assert rows_after_close == 0, "an uncommitted insert must be rolled back when the session closes"
    assert rows_after_commit == 1, "a committed insert must stay"


@pytest.mark.anyio
async def test_pool_replaces_a_connection_that_the_database_closed(database_settings: Settings) -> None:
    """After the database drops an idle connection (a restart, a network cut), the next query still works.

    A second `Database` plays the part of the outage: it terminates the connection our pool is keeping.
    """
    async with open_database(database_settings) as database, open_database(database_settings) as other:
        async with database.session_factory() as session:
            first_backend = (await session.execute(text("SELECT pg_backend_pid()"))).scalar_one()

        async with other.session_factory() as session:
            terminate = text("SELECT pg_terminate_backend(:pid, :wait)")
            terminated = await session.execute(
                terminate, {"pid": first_backend, "wait": _TERMINATION_WAIT_MILLISECONDS}
            )
            assert terminated.scalar_one() is True, "the test could not close the connection"

        async with database.session_factory() as session:
            second_backend = (await session.execute(text("SELECT pg_backend_pid()"))).scalar_one()

    assert second_backend != first_backend, "the pool must have opened a new connection instead of failing"


@pytest.mark.usefixtures("restore_logging")
def test_ready_endpoint_answers_ok_with_the_real_database(database_settings: Settings) -> None:
    """`/api/health/ready` through the real application, the real pool and the real database."""
    with TestClient(create_app(database_settings)) as client:
        response = client.get("/api/health/ready")

    assert response.status_code == 200, "a working database must give HTTP 200"
    assert response.json() == {"status": "ok"}, "readiness must report the service as ok"
