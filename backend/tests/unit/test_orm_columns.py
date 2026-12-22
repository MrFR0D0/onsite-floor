"""Tests for the columns that most tables share: the id and the creation and update times."""

import uuid
from datetime import UTC, timedelta

import pytest
from sqlalchemy import MetaData, Table
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped
from sqlalchemy.schema import CreateTable

from onsite_floor.core.orm import NAMING_CONVENTION, Base, StandardTable, TimestampMixin, UuidPrimaryKeyMixin
from onsite_floor.core.utils import utc_now


class _ProbeBase(DeclarativeBase):
    """A base of its own: a table added to the application's `Base.metadata` would stay there for every other test."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Widget(_ProbeBase, UuidPrimaryKeyMixin, TimestampMixin):
    """A table with both mixins."""

    __tablename__ = "widgets"
    name: Mapped[str]


class OnlyId(_ProbeBase, UuidPrimaryKeyMixin):
    """A table that takes just the id."""

    __tablename__ = "only_id"


@pytest.fixture
def widget_ddl() -> str:
    """The PostgreSQL SQL that creates the table `widgets`."""
    # The engine is only a source of the PostgreSQL dialect: it never connects to anything.
    dialect = create_async_engine("postgresql+asyncpg://").dialect
    table = Widget.__table__
    assert isinstance(table, Table), "a model must have a table"
    return str(CreateTable(table).compile(dialect=dialect))


@pytest.mark.parametrize(
    "expected",
    [
        "id UUID DEFAULT uuidv7() NOT NULL",
        "created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL",
        "updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL",
        "CONSTRAINT pk_widgets PRIMARY KEY (id)",
    ],
)
def test_the_table_gets_the_usual_columns(widget_ddl: str, expected: str) -> None:
    """The id is a UUID that the database can also make, and both times carry a time zone."""
    assert expected in widget_ddl, f"{expected!r} not found in the generated SQL:\n{widget_ddl}"


def test_the_mixins_are_independent() -> None:
    """A table can take the id without the times."""
    assert list(OnlyId.__table__.columns.keys()) == ["id"], "the id mixin must add only the id"


def test_the_application_makes_ids_of_version_7() -> None:
    """The default of the id is made in Python, so an object has its id before it is saved."""
    default = Widget.__table__.c.id.default

    assert default is not None, "the id column must have a default made by the application"
    generated = default.arg(None)
    assert isinstance(generated, uuid.UUID), "the id must be a UUID"
    assert generated.version == 7, "the id must be a UUID of version 7"


def test_ids_grow_in_the_order_they_are_made() -> None:
    """New ids are never smaller than the old ones, which is why they keep the index tidy."""
    ids = [uuid.uuid7() for _ in range(1000)]

    assert ids == sorted(ids), "ids made one after another must be in increasing order"


def test_times_have_a_time_zone_and_it_is_utc() -> None:
    """A moment without a time zone is ambiguous; ours always has one, and it is UTC."""
    moment = utc_now()

    assert moment.tzinfo is not None, "the time must have a time zone"
    assert moment.utcoffset() == timedelta(0), "the time must be in UTC"
    assert moment.tzinfo is UTC, "the time zone must be UTC itself, not some zone that happens to match"


def test_updated_at_changes_on_update() -> None:
    """The column is refreshed by the ORM on every update; the creation time is not."""
    table = Widget.__table__

    assert table.c.updated_at.onupdate is not None, "updated_at must be refreshed on update"
    assert table.c.created_at.onupdate is None, "created_at must not change on update"


def test_standard_table_is_the_usual_table_without_a_table_of_its_own() -> None:
    """`StandardTable` gives its subclasses the id and both times and does not create a table itself."""
    assert issubclass(StandardTable, Base), (
        "a standard table is a model like any other and shares the metadata of `Base`"
    )
    assert issubclass(StandardTable, UuidPrimaryKeyMixin), "a standard table must have the id"
    assert issubclass(StandardTable, TimestampMixin), "a standard table must have both times"
    assert StandardTable.__abstract__ is True, "`StandardTable` must be abstract: only its subclasses are tables"
    assert "__table__" not in vars(StandardTable), "`StandardTable` must not have a table of its own"


def test_the_usual_columns_come_first_and_in_the_same_order() -> None:
    """In every table `id`, `created_at` and `updated_at` stand together at the beginning, before the table's own."""
    assert list(Widget.__table__.columns.keys()) == ["id", "created_at", "updated_at", "name"], (
        "the usual columns must come first: id, created_at, updated_at"
    )
