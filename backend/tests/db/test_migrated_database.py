"""Tests of the fixtures that give a database with the migrations applied."""

import pytest
from sqlalchemy import text

from onsite_floor.core.database import Database
from tests.db.helpers import truncate_all_tables

pytestmark = pytest.mark.db


@pytest.mark.anyio
async def test_the_database_has_the_migrations_applied(migrated_database: Database) -> None:
    """The first migration has run: it is recorded, and the extension that it enables is there."""
    async with migrated_database.session_factory() as session:
        revisions = (await session.execute(text("SELECT version_num FROM alembic_version"))).scalars().all()
        extension = (await session.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'"))).first()

    assert len(revisions) == 1, "exactly one revision (the latest) must be recorded"
    assert extension is not None, "the migration must have enabled the timescaledb extension"


@pytest.mark.anyio
async def test_the_tests_do_not_work_in_the_working_database(migrated_database: Database) -> None:
    """The fixture gives a database of its own, so the data of the developer's working database is safe."""
    async with migrated_database.session_factory() as session:
        name = (await session.execute(text("SELECT current_database()"))).scalar_one()

    assert name.startswith("onsite_floor_test_"), f"the tests must use a temporary database, got {name!r}"


@pytest.mark.anyio
async def test_the_service_is_tested_with_its_own_rights(application_database: Database) -> None:
    """The owner may do anything, so tests that run as the owner would not notice a right that the service lacks."""
    async with application_database.session_factory() as session:
        user = (await session.execute(text("SELECT current_user"))).scalar_one()

    assert user == "onsite_floor_app", f"the code of the service must not run as {user!r} in the tests"


@pytest.mark.anyio
async def test_cleaning_removes_rows_but_keeps_tables_and_the_migration_record(migrated_database: Database) -> None:
    """After cleaning, every table is empty and still exists, and the database still knows which migration it is on."""
    async with migrated_database.engine.begin() as connection:
        await connection.execute(text("CREATE TABLE cleaning_probe (x integer)"))
        await connection.execute(text("INSERT INTO cleaning_probe VALUES (1), (2)"))
    try:
        await truncate_all_tables(migrated_database)

        async with migrated_database.session_factory() as session:
            rows = (await session.execute(text("SELECT count(*) FROM cleaning_probe"))).scalar_one()
            revisions = (await session.execute(text("SELECT count(*) FROM alembic_version"))).scalar_one()
    finally:
        async with migrated_database.engine.begin() as connection:
            await connection.execute(text("DROP TABLE IF EXISTS cleaning_probe"))

    assert rows == 0, "cleaning must delete the rows of the table"
    assert revisions == 1, "cleaning must not delete the record of the applied migration"
