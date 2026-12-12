"""Fixtures for the tests that talk to a real PostgreSQL."""

import asyncio
import os

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from onsite_floor.core.database import Database
from onsite_floor.core.settings import Settings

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
