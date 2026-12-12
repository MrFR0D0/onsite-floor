"""Tests for the database pool and session factory that need no running database."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from onsite_floor.core.database import Database
from onsite_floor.core.settings import Settings

# Nothing listens on this port, so any test that accidentally opens a connection fails at once.
UNREACHABLE = Settings(database_url="postgresql+asyncpg://nobody:nopass@127.0.0.1:1/nothing")  # type: ignore[arg-type]


def test_engine_points_to_the_configured_database() -> None:
    """The pool is prepared for the address from the settings."""
    database = Database(UNREACHABLE)

    assert database.engine.url.host == "127.0.0.1", "the engine must use the host from database_url"
    assert database.engine.url.database == "nothing", "the engine must use the database name from database_url"


def test_engine_password_is_not_printed() -> None:
    """Printing the engine address (a log line, a traceback) hides the password."""
    database = Database(UNREACHABLE)

    assert "nopass" not in str(database.engine.url), "the password must be masked when the URL is printed"


@pytest.mark.anyio
async def test_creating_the_pool_and_a_session_does_not_connect() -> None:
    """The first connection is opened by the first query, so the application starts without a database."""
    database = Database(UNREACHABLE)

    async with database.session_factory() as session:
        assert isinstance(session, AsyncSession), "the factory must produce asynchronous sessions"
        assert session.in_transaction() is False, "a new session must not hold a connection before the first query"

    await database.dispose()


@pytest.mark.anyio
async def test_objects_stay_readable_after_commit() -> None:
    """Sessions keep loaded objects readable after `commit()`, because asynchronous code cannot reload them lazily."""
    database = Database(UNREACHABLE)

    async with database.session_factory() as session:
        assert session.sync_session.expire_on_commit is False, "expire_on_commit must be switched off"

    await database.dispose()


@pytest.mark.anyio
async def test_dispose_can_be_repeated() -> None:
    """Stopping the pool twice, or before it was ever used, does not fail."""
    database = Database(UNREACHABLE)

    await database.dispose()
    await database.dispose()
