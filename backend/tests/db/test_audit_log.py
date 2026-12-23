"""Tests of the audit log in a real PostgreSQL: what is written down, and that it cannot be changed afterwards."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from onsite_floor.core.audit.entry import AuditEntry
from onsite_floor.core.database import Database
from onsite_floor.core.request_context import client_ip_var, request_id_var
from onsite_floor.features.auth.data.postgres import SqlAuthUnitOfWork

pytestmark = pytest.mark.db


@contextmanager
def _request_from(address: str) -> Iterator[None]:
    """Pretend that a request from this address is being served."""
    ip_token, id_token = client_ip_var.set(address), request_id_var.set("request-7")
    try:
        yield
    finally:
        client_ip_var.reset(ip_token)
        request_id_var.reset(id_token)


async def _add(database: Database, entry: AuditEntry, *, commit: bool = True) -> None:
    """Write an entry in a unit of work of its own."""
    async with SqlAuthUnitOfWork(database.session_factory) as uow:
        await uow.audit.add(entry)
        if commit:
            await uow.commit()


@pytest.mark.anyio
async def test_an_entry_is_written_down_in_full(migrated_database: Database) -> None:
    """The columns hold what the operation said, where the request came from, and the time of the database."""
    actor, target = uuid.uuid7(), uuid.uuid7()
    entry = AuditEntry(
        action="auth.password_reset",
        actor_id=actor,
        actor_name="admin",
        target_id=target,
        target_name="Анна",
        details={"sessions": 2},
    )
    with _request_from("192.168.1.15"):
        await _add(migrated_database, entry)

    async with migrated_database.session_factory() as session:
        saved = (await session.execute(text("SELECT *, host(client_ip) AS ip FROM audit_log"))).mappings().one()

    assert saved["action"] == "auth.password_reset"
    assert (saved["actor_id"], saved["actor_name"]) == (actor, "admin")
    assert (saved["target_id"], saved["target_name"]) == (target, "Анна")
    assert (saved["ip"], saved["request_id"]) == ("192.168.1.15", "request-7")
    assert saved["id"].version == 7, "the id must be a UUID version 7"
    assert abs(saved["occurred_at"] - datetime.now(UTC)) < timedelta(minutes=5), "the database must set the time"


@pytest.mark.anyio
async def test_an_entry_from_outside_a_request_needs_only_the_action(migrated_database: Database) -> None:
    """A command on the server has no address and no request, and the details are empty and not missing."""
    await _add(migrated_database, AuditEntry(action="auth.admin_created"))

    async with migrated_database.session_factory() as session:
        saved = (await session.execute(text("SELECT *, details::text AS json FROM audit_log"))).mappings().one()

    assert (saved["client_ip"], saved["request_id"], saved["actor_id"]) == (None, None, None)
    assert saved["json"] == "{}"


@pytest.mark.anyio
async def test_an_entry_is_not_saved_without_a_commit(migrated_database: Database) -> None:
    """The entry shares the fate of the operation: undone together."""
    await _add(migrated_database, AuditEntry(action="auth.signed_in"), commit=False)

    async with migrated_database.session_factory() as session:
        assert (await session.execute(text("SELECT count(*) FROM audit_log"))).scalar_one() == 0


@pytest.mark.anyio
@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_log SET actor_name = 'boris'", "DELETE FROM audit_log", "TRUNCATE audit_log"],
    ids=["update", "delete", "truncate"],
)
async def test_the_history_cannot_be_rewritten(migrated_database: Database, statement: str) -> None:
    """The database itself refuses to change or remove an entry, whatever the code asks for."""
    await _add(migrated_database, AuditEntry(action="auth.signed_in", actor_name="anna"))

    async with migrated_database.session_factory() as session:
        with pytest.raises(DBAPIError, match="audit_log is append-only"):
            await session.execute(text(statement))
        await session.rollback()
        names = (await session.execute(text("SELECT actor_name FROM audit_log"))).scalars().all()

    assert names == ["anna"], "the entry must stay as it was"


@pytest.mark.anyio
@pytest.mark.parametrize("action", ["", "signed_in", "auth.Signed", "auth.signed.in"])
async def test_a_badly_written_action_is_refused(migrated_database: Database, action: str) -> None:
    """One format for all features keeps the log searchable."""
    with pytest.raises(IntegrityError, match="ck_audit_log_action_format"):
        await _add(migrated_database, AuditEntry(action=action))
