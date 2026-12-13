"""Foundation of the database models: the base class they inherit from and the naming rules for constraints.

Every table of the application is a class that inherits from `Base`. The classes register their tables in
`Base.metadata`, which Alembic reads when it proposes migrations (see `migrations/env.py`).
"""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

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
