"""Tests of the PostgreSQL counts of wrong sign-ins for what the contract tests cannot see."""

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from onsite_floor.core.database import Database
from onsite_floor.features.auth.data.postgres import SqlAuthUnitOfWork
from onsite_floor.features.auth.domain.login_throttle import FailedLogins

pytestmark = pytest.mark.db

_NOW = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)


async def _add_one_mistake(database: Database, login: str) -> None:
    """Read the count, add one and save it, the way a sign-in does."""
    async with SqlAuthUnitOfWork(database.session_factory) as uow:
        failed = await uow.failed_logins.get_for_update(login)
        await asyncio.sleep(0.01)  # gives the others time to read the same old count, if nothing stops them
        await uow.failed_logins.save(login, FailedLogins(count=1 if failed is None else failed.count + 1, last_at=_NOW))
        await uow.commit()


@pytest.mark.anyio
async def test_no_mistake_is_lost_when_many_come_at_once(migrated_database: Database) -> None:
    """Ten attempts at the same moment, the very first ones of the login, make a count of ten.

    Without the lock they would all read "nothing yet" and save 1, and a program could guess as fast as it likes.
    """
    async with asyncio.TaskGroup() as tasks:
        for _ in range(10):
            tasks.create_task(_add_one_mistake(migrated_database, "anna"))

    async with SqlAuthUnitOfWork(migrated_database.session_factory) as uow:
        assert await uow.failed_logins.get_for_update("anna") == FailedLogins(count=10, last_at=_NOW)


@pytest.mark.anyio
async def test_different_logins_do_not_wait_for_each_other(migrated_database: Database) -> None:
    """While one login is held, another one is free: an attack on Anna must not stop Boris."""
    async with (
        SqlAuthUnitOfWork(migrated_database.session_factory) as anna,
        SqlAuthUnitOfWork(migrated_database.session_factory) as boris,
    ):
        await anna.failed_logins.get_for_update("anna")

        async with asyncio.timeout(5):
            await boris.failed_logins.get_for_update("boris")


@pytest.mark.anyio
async def test_the_login_itself_is_not_stored(migrated_database: Database) -> None:
    """A password typed into the login field by mistake must not be readable in the table."""
    async with SqlAuthUnitOfWork(migrated_database.session_factory) as uow:
        await uow.failed_logins.save("my-secret-password", FailedLogins(count=1, last_at=_NOW))
        row = (await uow.session.execute(text("SELECT CAST(failed_logins AS text) FROM failed_logins"))).scalar_one()

    assert "secret" not in row, f"the row must hold only the hash: {row}"


@pytest.mark.anyio
async def test_a_count_of_zero_is_refused(migrated_database: Database) -> None:
    """No mistakes means no row, so a row with zero is a mistake in the code."""
    async with SqlAuthUnitOfWork(migrated_database.session_factory) as uow:
        with pytest.raises(IntegrityError, match="ck_failed_logins_failed_count_is_positive"):
            await uow.failed_logins.save("anna", FailedLogins(count=0, last_at=_NOW))
