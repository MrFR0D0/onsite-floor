"""Tests of the PostgreSQL user repository for what the contract tests do not cover: the work of the database."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from onsite_floor.core.database import Database
from onsite_floor.features.auth.data.postgres import PostgresUserRepository
from onsite_floor.features.auth.domain.user import User

pytestmark = pytest.mark.db


@pytest.mark.anyio
async def test_a_login_that_breaks_another_rule_is_not_reported_as_taken(migrated_database: Database) -> None:
    """Only a taken login becomes `LoginTakenException`; a login with capitals is a mistake of the caller.

    The user is made without `User.create`, which would have lowercased the login, to reach the check of the table.
    """
    not_normalized = User(id=uuid.uuid7(), login="Anna", password_hash=None)
    async with migrated_database.session_factory() as session:
        with pytest.raises(IntegrityError, match="ck_users_login_is_lowercase"):
            await PostgresUserRepository(session).add(not_normalized)


@pytest.mark.anyio
async def test_a_saved_user_survives_a_commit_and_a_new_session(migrated_database: Database) -> None:
    """The repository does not commit, but what the unit of work commits is really in the table."""
    user = User.create("anna", "a-hash")
    async with migrated_database.session_factory() as session:
        await PostgresUserRepository(session).add(user)
        await session.commit()

    async with migrated_database.session_factory() as other_session:
        found = await PostgresUserRepository(other_session).get_by_login("anna")
        count = (await other_session.execute(text("SELECT count(*) FROM users"))).scalar_one()

    assert found == user, "a new session must find the committed user, with every field as it was saved"
    assert count == 1, "exactly one row must be saved"
