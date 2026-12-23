"""Tests of the audit log in memory: it follows the unit of work, as the one in PostgreSQL does."""

import pytest

from onsite_floor.core.audit.entry import AuditEntry
from onsite_floor.features.auth.data.memory import MemoryAuthStorage

_FIRST = AuditEntry(action="auth.signed_in", actor_name="anna")
_SECOND = AuditEntry(action="auth.signed_out", actor_name="anna")


@pytest.mark.anyio
async def test_entries_are_kept_in_order_and_only_when_committed() -> None:
    """A committed entry stays; what was rolled back, or never committed, does not."""
    storage = MemoryAuthStorage()

    async with storage.unit_of_work() as uow:
        await uow.audit.add(_FIRST)
        await uow.commit()
        await uow.audit.add(AuditEntry(action="auth.mistake"))
        await uow.rollback()
        await uow.audit.add(_SECOND)
        await uow.commit()
        await uow.audit.add(AuditEntry(action="auth.forgotten"))

    assert storage.committed.audit == [_FIRST, _SECOND]
