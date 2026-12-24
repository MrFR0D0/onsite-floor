"""Tests of what the role of the service may do with the tables. `alembic check` does not compare rights."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from onsite_floor.core.audit.entry import AuditEntry
from onsite_floor.core.database import Database
from onsite_floor.features.auth.data.postgres import SqlAuthUnitOfWork

pytestmark = pytest.mark.db

_READ = {"SELECT"}
_READ_AND_ADD = {"SELECT", "INSERT"}
_EVERYTHING_WITH_ROWS = {"SELECT", "INSERT", "UPDATE", "DELETE"}

# A migration that creates a table grants the rights on it, and the table is added here.
_EXPECTED_RIGHTS = {
    "alembic_version": set(),
    # The right to insert is given by column, see the test below.
    "audit_log": _READ,
    "failed_logins": _EVERYTHING_WITH_ROWS,
    "role_permissions": _READ,
    "roles": _READ,
    "sessions": _EVERYTHING_WITH_ROWS,
    "user_roles": _READ_AND_ADD,
    "users": {"SELECT", "INSERT", "UPDATE"},
}

_RIGHTS_ON_TABLES = """
    SELECT
        tables.relname,
        array_remove(array_agg(
            CASE WHEN has_table_privilege('onsite_floor_app', tables.oid, kind) THEN kind END
        ), NULL)
    FROM pg_class AS tables
    CROSS JOIN unnest(ARRAY[
        'SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER', 'MAINTAIN'
    ]) AS kind
    WHERE tables.relnamespace = 'public'::regnamespace AND tables.relkind IN ('r', 'p')
    GROUP BY tables.relname
"""

_AUDIT_LOG_COLUMNS_WITHOUT_INSERT = """
    SELECT attname FROM pg_attribute
    WHERE attrelid = 'audit_log'::regclass AND attnum > 0 AND NOT attisdropped
        AND NOT has_column_privilege('onsite_floor_app', attrelid, attnum, 'INSERT')
"""


@pytest.mark.anyio
async def test_the_service_has_exactly_the_expected_rights(migrated_database: Database) -> None:
    """Every table is on the list, so a new one cannot be left without rights, or get too many, unnoticed."""
    async with migrated_database.session_factory() as session:
        rows = (await session.execute(text(_RIGHTS_ON_TABLES))).all()

    assert {table: set(rights) for table, rights in rows} == _EXPECTED_RIGHTS, (
        "grant the rights in the migration that creates the table, and add the table to _EXPECTED_RIGHTS"
    )


@pytest.mark.anyio
async def test_the_service_cannot_set_the_time_of_an_audit_entry(migrated_database: Database) -> None:
    """The service may fill every column of the audit log except the time, which only the database sets."""
    async with migrated_database.session_factory() as session:
        columns = (await session.execute(text(_AUDIT_LOG_COLUMNS_WITHOUT_INSERT))).scalars().all()

    assert columns == ["occurred_at"], "a new column of the audit log needs the right to insert in its migration"


# What somebody who has taken over the service could try, to hide what he did.
_ATTACKS_ON_THE_AUDIT_LOG = {
    "change an entry": "UPDATE audit_log SET actor_name = 'boris'",
    "delete the entries": "DELETE FROM audit_log",
    "empty the table": "TRUNCATE audit_log",
    "write an entry with a false time": (
        "INSERT INTO audit_log (action, occurred_at) VALUES ('auth.signed_in', '2020-01-01T00:00:00Z')"
    ),
    "switch the trigger off": "ALTER TABLE audit_log DISABLE TRIGGER audit_log_is_append_only",
    "switch all triggers off for the connection": "SET session_replication_role = replica",
    "remove the trigger": "DROP TRIGGER audit_log_is_append_only ON audit_log",
    "make the trigger do nothing": (
        "CREATE OR REPLACE FUNCTION refuse_audit_log_change() RETURNS trigger LANGUAGE plpgsql "
        "AS 'BEGIN RETURN NULL; END'"
    ),
    "remove the table": "DROP TABLE audit_log",
}


@pytest.mark.anyio
@pytest.mark.parametrize("statement", _ATTACKS_ON_THE_AUDIT_LOG.values(), ids=_ATTACKS_ON_THE_AUDIT_LOG.keys())
async def test_the_service_cannot_tamper_with_the_audit_log(application_database: Database, statement: str) -> None:
    """The service writes an entry and reads it, but has no right to do anything else to the log.

    The error must be about rights. The trigger refuses some of this too, with another error, but the trigger alone
    is not enough: the owner of the table can switch it off.
    """
    async with SqlAuthUnitOfWork(application_database.session_factory) as uow:
        await uow.audit.add(AuditEntry(action="auth.signed_in", actor_name="anna"))
        await uow.commit()

    async with application_database.session_factory() as session:
        with pytest.raises(DBAPIError, match="permission denied|must be owner"):
            await session.execute(text(statement))
        await session.rollback()
        names = (await session.execute(text("SELECT actor_name FROM audit_log"))).scalars().all()

    assert names == ["anna"], "the entry must stay as it was, and nothing may be added"
