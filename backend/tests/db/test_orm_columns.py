"""Tests of the usual columns against a real PostgreSQL: what the database really stores and fills in."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import MetaData, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped

from onsite_floor.core.database import Database
from onsite_floor.core.orm import NAMING_CONVENTION, TimestampMixin, UuidPrimaryKeyMixin
from onsite_floor.core.settings import Settings

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("database_settings")]


class _ProbeBase(DeclarativeBase):
    """A base of its own, so the probe table never appears in the application's `Base.metadata`."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class OrmProbe(_ProbeBase, UuidPrimaryKeyMixin, TimestampMixin):
    """A table with both mixins."""

    __tablename__ = "orm_probe"
    name: Mapped[str]


@asynccontextmanager
async def probe_table(settings: Settings) -> AsyncIterator[Database]:
    """A `Database` with an empty table `orm_probe`; the table is dropped and the pool closed afterwards."""
    database = Database(settings)
    try:
        async with database.engine.begin() as connection:
            await connection.run_sync(_ProbeBase.metadata.drop_all)
            await connection.run_sync(_ProbeBase.metadata.create_all)
        try:
            yield database
        finally:
            async with database.engine.begin() as connection:
                await connection.run_sync(_ProbeBase.metadata.drop_all)
    finally:
        await database.dispose()


@pytest.mark.anyio
async def test_an_object_gets_its_id_and_times_when_saved(database_settings: Settings) -> None:
    """The application makes the id and the times; the database stores them with the time zone."""
    before = datetime.now(UTC)
    async with probe_table(database_settings) as database:
        async with database.session_factory() as session:
            probe = OrmProbe(name="a")
            session.add(probe)
            await session.commit()
            saved_id = probe.id

        async with database.session_factory() as session:
            stored = (await session.execute(select(OrmProbe).where(OrmProbe.id == saved_id))).scalar_one()

    after = datetime.now(UTC)
    assert stored.id.version == 7, "the id must be a UUID of version 7"
    assert stored.created_at.utcoffset() == timedelta(0), "the time must come back with a time zone, in UTC"
    assert before <= stored.created_at <= after, "created_at must be the moment of saving"
    assert before <= stored.updated_at <= after, "updated_at must be the moment of saving too"


@pytest.mark.anyio
async def test_the_database_fills_the_columns_for_a_plain_sql_insert(database_settings: Settings) -> None:
    """A row added without the application still gets a version 7 id and the times: the defaults are in the table."""
    query = text("INSERT INTO orm_probe (name) VALUES ('raw') RETURNING id, created_at, updated_at")
    async with probe_table(database_settings) as database, database.session_factory() as session:
        row = (await session.execute(query)).one()

    assert isinstance(row.id, uuid.UUID), "the database must make an id"
    assert row.id.version == 7, "the database must make a UUID of version 7"
    assert row.created_at.tzinfo is not None, "the time must come back with a time zone"
    assert row.updated_at.tzinfo is not None, "the time must come back with a time zone"


@pytest.mark.anyio
async def test_an_update_changes_updated_at_but_not_created_at(database_settings: Settings) -> None:
    """`updated_at` follows every change made through the ORM; `created_at` stays what it was."""
    async with probe_table(database_settings) as database:
        async with database.session_factory() as session:
            probe = OrmProbe(name="before")
            session.add(probe)
            await session.commit()
            saved_id = probe.id

        await asyncio.sleep(0.01)  # a clear gap between the two moments

        async with database.session_factory() as session:
            probe = (await session.execute(select(OrmProbe).where(OrmProbe.id == saved_id))).scalar_one()
            created_at = probe.created_at
            first_updated_at = probe.updated_at
            probe.name = "after"
            await session.commit()

        async with database.session_factory() as session:
            stored = (await session.execute(select(OrmProbe).where(OrmProbe.id == saved_id))).scalar_one()

    assert stored.name == "after", "the change must be saved"
    assert stored.created_at == created_at, "created_at must not change"
    assert stored.updated_at > first_updated_at, "updated_at must move forward after an update"
