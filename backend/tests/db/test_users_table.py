"""Tests of the `users` table as the migrations build it, in a real PostgreSQL."""

import uuid
from datetime import UTC

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from onsite_floor.core.database import Database
from onsite_floor.features.auth.data.models import UserRow

pytestmark = pytest.mark.db


@pytest.mark.anyio
async def test_a_saved_user_gets_the_standard_values(migrated_database: Database) -> None:
    """The application fills the id and the times; the other columns take the defaults of the table."""
    async with migrated_database.session_factory() as session:
        user = UserRow(login="anna")
        session.add(user)
        await session.commit()

        saved = (await session.execute(text("SELECT * FROM users"))).mappings().one()

    assert saved["id"].version == 7, "the id must be a UUID version 7"
    assert saved["created_at"].tzinfo is not None, "the creation time must carry a time zone"
    assert saved["created_at"].astimezone(UTC) == user.created_at, "the time must be the one the application set"
    assert saved["password_hash"] is None, "a user without a password hash must be allowed"
    assert saved["auth_source"] == "local", "the password is checked by this service unless said otherwise"
    assert saved["is_active"] is True, "a new user must be active"
    assert saved["must_change_password"] is False, "a user keeps his password unless said otherwise"


@pytest.mark.anyio
async def test_the_database_fills_the_values_when_the_application_does_not(migrated_database: Database) -> None:
    """A row inserted by plain SQL still gets an id and times: the defaults live in the table, not only in the code."""
    async with migrated_database.session_factory() as session:
        await session.execute(text("INSERT INTO users (login) VALUES ('boris')"))
        await session.commit()

        saved = (await session.execute(text("SELECT * FROM users"))).mappings().one()

    assert isinstance(saved["id"], uuid.UUID), "the database must make the id itself"
    assert saved["id"].version == 7, "the id made by the database must also be a UUID version 7"
    assert saved["created_at"] is not None, "the database must set the creation time"
    assert saved["updated_at"] is not None, "the database must set the update time"
    assert saved["must_change_password"] is False, "the users who are already there keep their passwords"


@pytest.mark.anyio
async def test_two_users_cannot_have_the_same_login(migrated_database: Database) -> None:
    """The login is unique: the database refuses the second user, even if the application did not check."""
    async with migrated_database.session_factory() as session:
        session.add(UserRow(login="anna"))
        await session.commit()

        session.add(UserRow(login="anna"))
        with pytest.raises(IntegrityError, match="uq_users_login"):
            await session.commit()


@pytest.mark.anyio
async def test_the_login_must_be_in_lower_case(migrated_database: Database) -> None:
    """`Admin` and `admin` would be two users that look the same, so the database refuses a login with capitals."""
    async with migrated_database.session_factory() as session:
        session.add(UserRow(login="Admin"))
        with pytest.raises(IntegrityError, match="ck_users_login_is_lowercase"):
            await session.commit()
