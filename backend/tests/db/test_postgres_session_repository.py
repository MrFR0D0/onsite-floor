"""Tests of the PostgreSQL session repository for what the contract tests cannot see: the table itself."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from onsite_floor.core.database import Database
from onsite_floor.features.auth.data.postgres import PostgresSessionRepository, PostgresUserRepository
from onsite_floor.features.auth.domain.session import SessionPolicy
from onsite_floor.features.auth.domain.user import User

pytestmark = pytest.mark.db

_NOW = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)
_POLICY = SessionPolicy(idle_timeout=timedelta(hours=2), max_age=timedelta(hours=12))
_TOKEN_HASH = "a" * 64  # noqa: S105


@pytest.mark.anyio
async def test_touching_a_session_also_moves_updated_at(migrated_database: Database) -> None:
    """`updated_at` is set by the application on every change of a row; a change made by `touch` is one too."""
    user = User.create("anna", "a-hash")
    async with migrated_database.session_factory() as session:
        await PostgresUserRepository(session).add(user)
        sessions = PostgresSessionRepository(session)
        started = _POLICY.start(user.id, _TOKEN_HASH, _NOW)
        await sessions.add(started)
        before = (await session.execute(text("SELECT updated_at FROM sessions"))).scalar_one()
        await asyncio.sleep(0.01)  # the times have microseconds, but a clock may tick slower than the test runs

        await sessions.touch(started.id, _NOW + timedelta(minutes=5))
        after = (await session.execute(text("SELECT updated_at FROM sessions"))).scalar_one()

    assert after > before, "touching a session must bump updated_at"


@pytest.mark.anyio
async def test_a_session_of_a_user_who_does_not_exist_fails_at_once(migrated_database: Database) -> None:
    """The row is sent to the database in `add`, so the foreign key refuses it there and not at the commit."""
    async with migrated_database.session_factory() as session:
        stranger = _POLICY.start(User.create("ghost", None).id, _TOKEN_HASH, _NOW)

        with pytest.raises(IntegrityError, match="fk_sessions_user_id_users"):
            await PostgresSessionRepository(session).add(stranger)
