"""Foundation of the database models: the base class, the naming rules for constraints and the usual columns.

Every table of the application is a class that inherits from `Base`. The classes register their tables in
`Base.metadata`, which Alembic reads when it proposes migrations (see `migrations/env.py`).

The usual columns come as mixins. Most tables take all of them by inheriting from `StandardTable`:

    class MachineRow(StandardTable):
        __tablename__ = "machines"
        name: Mapped[str]

A table that must look different (a large time-series table, for example) inherits from `Base` directly and
takes only the mixins it needs.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, MetaData, func, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# PostgreSQL invents a name for every constraint and index that has none, and the names it invents depend on
# the order of the columns and on the version. A migration that has to drop or change such a constraint would
# need its name, so the names must not be left to chance: with these templates every constraint gets a name
# that is built from the table and the columns, and is therefore the same in every database.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Base class of every database model."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def utc_now() -> datetime:
    """The current moment, as a time with a time zone (UTC). Times without a zone are not used in the application."""
    return datetime.now(UTC)


class UuidPrimaryKeyMixin:
    """The primary key `id`: a UUID of version 7, which starts with the time of creation.

    The application makes the id itself (`uuid.uuid7`), so an object has its id before it is saved. The database
    can make one too (`uuidv7()`, PostgreSQL 18 and newer), for a row that is added with plain SQL.
    Ids of version 7 grow with time, so new rows land at the end of the index instead of all over it.
    """

    # `sort_order` puts the usual columns at the beginning of the table: SQLAlchemy sorts columns by it in ascending
    # order, and the columns of the table itself have the default 0. Without it they would go after the table's own.
    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid7, server_default=text("uuidv7()"), sort_order=-30
    )


class TimestampMixin:
    """The columns `created_at` and `updated_at`: moments in time with a time zone, kept in UTC.

    The values are made by the application (`utc_now`), so they are known in the object right after saving, and
    the database fills them for a row that is added with plain SQL. `updated_at` changes on every update made
    through the ORM; an update written as plain SQL has to set it itself.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), sort_order=-20
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, server_default=func.now(), sort_order=-10
    )


class StandardTable(Base, UuidPrimaryKeyMixin, TimestampMixin):
    """Base class of the usual table: a UUID `id` and the times `created_at` and `updated_at`.

    It is abstract: it makes no table of its own and only passes the three columns on to its subclasses.
    """

    __abstract__ = True
