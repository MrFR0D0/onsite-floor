"""Tests of the `sessions` table as the migrations build it, in a real PostgreSQL."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from onsite_floor.core.database import Database
from onsite_floor.features.auth.data.models import SessionRow, UserRow

pytestmark = pytest.mark.db

_TOKEN_HASH = "a" * 64  # noqa: S105


def _session(user: UserRow, token_hash: str = _TOKEN_HASH) -> SessionRow:
    """A session of the user that ends in twelve hours."""
    return SessionRow(user_id=user.id, token_hash=token_hash, expires_at=datetime.now(UTC) + timedelta(hours=12))


@pytest.mark.anyio
async def test_a_saved_session_gets_the_standard_values(migrated_database: Database) -> None:
    """The application sets the id and the times; the last moment the user was seen starts at the creation."""
    async with migrated_database.session_factory() as session:
        user = UserRow(login="anna")
        session.add(user)
        await session.flush()
        session.add(_session(user))
        await session.commit()

        saved = (await session.execute(text("SELECT * FROM sessions"))).mappings().one()

    assert saved["id"].version == 7, "the id must be a UUID version 7"
    assert saved["user_id"] == user.id, "the session must belong to the user"
    assert saved["last_seen_at"].tzinfo is not None, "the time must carry a time zone"
    assert saved["expires_at"] > saved["last_seen_at"], "the session must end after the moment it was last seen"


@pytest.mark.anyio
async def test_the_database_fills_the_times_when_the_application_does_not(migrated_database: Database) -> None:
    """A row inserted by plain SQL still gets the times that have a default."""
    async with migrated_database.session_factory() as session:
        user_id = (await session.execute(text("INSERT INTO users (login) VALUES ('anna') RETURNING id"))).scalar_one()
        await session.execute(
            text("INSERT INTO sessions (user_id, token_hash, expires_at) VALUES (:user_id, :hash, now())"),
            {"user_id": user_id, "hash": _TOKEN_HASH},
        )
        await session.commit()

        saved = (await session.execute(text("SELECT id, created_at, last_seen_at FROM sessions"))).mappings().one()

    assert isinstance(saved["id"], uuid.UUID), "the database must make the id itself"
    assert saved["created_at"] is not None, "the database must set the creation time"
    assert saved["last_seen_at"] is not None, "the database must set the moment the user was last seen"


@pytest.mark.anyio
async def test_two_sessions_cannot_have_the_same_token(migrated_database: Database) -> None:
    """The token identifies the session, so the table refuses a second session with the same hash."""
    async with migrated_database.session_factory() as session:
        user = UserRow(login="anna")
        session.add(user)
        await session.flush()
        session.add(_session(user))
        await session.commit()

        session.add(_session(user))
        with pytest.raises(IntegrityError, match="uq_sessions_token_hash"):
            await session.commit()


@pytest.mark.anyio
async def test_a_session_needs_an_existing_user(migrated_database: Database) -> None:
    """A session of a user who does not exist is refused."""
    async with migrated_database.session_factory() as session:
        session.add(SessionRow(user_id=uuid.uuid7(), token_hash=_TOKEN_HASH, expires_at=datetime.now(UTC)))
        with pytest.raises(IntegrityError, match="fk_sessions_user_id_users"):
            await session.commit()


@pytest.mark.anyio
async def test_sessions_go_away_with_their_user(migrated_database: Database) -> None:
    """Deleting a user deletes his sessions, so no one is left holding a token of a user who is gone."""
    async with migrated_database.session_factory() as session:
        user = UserRow(login="anna")
        session.add(user)
        await session.flush()
        session.add(_session(user))
        await session.commit()

        await session.execute(text("DELETE FROM users"))
        await session.commit()

        remaining = (await session.execute(text("SELECT count(*) FROM sessions"))).scalar_one()

    assert remaining == 0, "the sessions of a deleted user must be deleted with him"
