"""Tests of the unit of work against a real PostgreSQL: what is saved and what is undone."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import text

from onsite_floor.core.database import Database
from onsite_floor.core.settings import Settings
from onsite_floor.core.unit_of_work import SqlUnitOfWork

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("database_settings")]


@asynccontextmanager
async def probe_table(settings: Settings) -> AsyncIterator[Database]:
    """A `Database` with an empty table `uow_probe`; the table is dropped and the pool closed afterwards."""
    database = Database(settings)
    try:
        async with database.session_factory() as session:
            await session.execute(text("DROP TABLE IF EXISTS uow_probe"))
            await session.execute(text("CREATE TABLE uow_probe (x integer)"))
            await session.commit()
        try:
            yield database
        finally:
            async with database.session_factory() as session:
                await session.execute(text("DROP TABLE IF EXISTS uow_probe"))
                await session.commit()
    finally:
        await database.dispose()


async def count_rows(database: Database) -> int:
    """How many rows `uow_probe` holds, seen by a new session."""
    async with database.session_factory() as session:
        return int((await session.execute(text("SELECT count(*) FROM uow_probe"))).scalar_one())


async def commit_one_row_then_fail(database: Database) -> None:
    """Commit one row, add a second one, and fail before the second is committed."""
    async with SqlUnitOfWork(database.session_factory) as unit_of_work:
        await unit_of_work.session.execute(text("INSERT INTO uow_probe VALUES (1)"))
        await unit_of_work.commit()
        await unit_of_work.session.execute(text("INSERT INTO uow_probe VALUES (2)"))
        msg = "boom"
        raise ValueError(msg)


@pytest.mark.anyio
async def test_committed_work_is_saved_together(database_settings: Settings) -> None:
    """Two changes in one block, one `commit()`: both stay."""
    async with probe_table(database_settings) as database:
        async with SqlUnitOfWork(database.session_factory) as unit_of_work:
            await unit_of_work.session.execute(text("INSERT INTO uow_probe VALUES (1)"))
            await unit_of_work.session.execute(text("INSERT INTO uow_probe VALUES (2)"))
            await unit_of_work.commit()

        rows = await count_rows(database)

    assert rows == 2, "both changes of the committed block must be saved"


@pytest.mark.anyio
async def test_work_without_commit_is_undone(database_settings: Settings) -> None:
    """Leaving the block without `commit()` leaves no trace."""
    async with probe_table(database_settings) as database:
        async with SqlUnitOfWork(database.session_factory) as unit_of_work:
            await unit_of_work.session.execute(text("INSERT INTO uow_probe VALUES (1)"))

        rows = await count_rows(database)

    assert rows == 0, "changes of a block that did not commit must be undone"


@pytest.mark.anyio
async def test_an_error_undoes_everything_not_committed(database_settings: Settings) -> None:
    """The first change is committed, the second is followed by an error: only the first stays."""
    async with probe_table(database_settings) as database:
        with pytest.raises(ValueError, match="boom"):
            await commit_one_row_then_fail(database)

        rows = await count_rows(database)

    assert rows == 1, "the committed change must stay and the change after it must be undone"
