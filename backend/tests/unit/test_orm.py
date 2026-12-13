"""Tests for the naming rules of constraints and indexes."""

import pytest
from sqlalchemy import CheckConstraint, Column, ForeignKey, Integer, MetaData, String, Table, UniqueConstraint
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.schema import CreateIndex, CreateTable

from onsite_floor.core.orm import NAMING_CONVENTION, Base


@pytest.fixture
def ddl() -> str:
    """The SQL that creates two related tables, with the naming rules of the application.

    The tables live in a metadata of their own: a table added to `Base.metadata` would stay there for every other
    test and for Alembic.
    """
    metadata = MetaData(naming_convention=Base.metadata.naming_convention)
    machines = Table(
        "machines",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("name", String, nullable=False),
        UniqueConstraint("name"),
    )
    events = Table(
        "events",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("machine_id", Integer, ForeignKey("machines.id"), nullable=False, index=True),
        Column("quantity", Integer),
        CheckConstraint("quantity >= 0", name="quantity_not_negative"),
    )
    # The engine is only a source of the PostgreSQL dialect: it never connects to anything.
    dialect = create_async_engine("postgresql+asyncpg://").dialect
    statements = [str(CreateTable(table).compile(dialect=dialect)) for table in (machines, events)]
    statements += [str(CreateIndex(index).compile(dialect=dialect)) for index in events.indexes]
    return "\n".join(statements)


def test_models_use_the_naming_rules() -> None:
    """Every model inherits the rules from `Base`, so no table can end up with names invented by PostgreSQL."""
    assert Base.metadata.naming_convention == NAMING_CONVENTION, "Base.metadata must carry the naming rules"


@pytest.mark.parametrize(
    "expected",
    [
        "CONSTRAINT pk_machines PRIMARY KEY (id)",
        "CONSTRAINT uq_machines_name UNIQUE (name)",
        "CONSTRAINT fk_events_machine_id_machines FOREIGN KEY(machine_id) REFERENCES machines (id)",
        "CONSTRAINT ck_events_quantity_not_negative CHECK (quantity >= 0)",
        "CREATE INDEX ix_events_machine_id ON events (machine_id)",
    ],
)
def test_names_are_built_from_the_table_and_the_columns(ddl: str, expected: str) -> None:
    """Primary key, unique, foreign key, check and index get predictable names, the same in every database."""
    assert expected in ddl, f"{expected!r} not found in the generated SQL:\n{ddl}"
