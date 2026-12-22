"""Contract tests of the counts of wrong sign-ins: what the memory and the PostgreSQL repository must do alike.

No test saves a user: the counts are kept for any login. The PostgreSQL run is skipped when the database is
unreachable.
"""

from datetime import UTC, datetime, timedelta

import pytest

from onsite_floor.features.auth.domain.login_throttle import FailedLogins
from tests.contract.conftest import UnitOfWorkFactory

_NOW = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
_TWO = FailedLogins(count=2, last_at=_NOW)


async def _save(make_unit_of_work: UnitOfWorkFactory, login: str, failed: FailedLogins) -> None:
    """Record a count and commit."""
    async with make_unit_of_work() as uow:
        await uow.failed_logins.save(login, failed)
        await uow.commit()


async def _find(make_unit_of_work: UnitOfWorkFactory, login: str) -> FailedLogins | None:
    """Read a count in a unit of work of its own: it sees only what was committed."""
    async with make_unit_of_work() as uow:
        return await uow.failed_logins.get_for_update(login)


@pytest.mark.anyio
async def test_a_login_without_mistakes_has_no_count(make_unit_of_work: UnitOfWorkFactory) -> None:
    """Nothing recorded is a normal answer, not an error."""
    assert await _find(make_unit_of_work, "anna") is None


@pytest.mark.anyio
async def test_a_saved_count_comes_back_and_belongs_to_its_login_only(make_unit_of_work: UnitOfWorkFactory) -> None:
    """The mistakes of one login do not slow down another."""
    await _save(make_unit_of_work, "anna", _TWO)

    assert await _find(make_unit_of_work, "anna") == _TWO, "the count must come back as it was saved"
    assert await _find(make_unit_of_work, "boris") is None, "another login must have no count"


@pytest.mark.anyio
async def test_a_new_count_replaces_the_old_one(make_unit_of_work: UnitOfWorkFactory) -> None:
    """There is one count for a login: the last one that was saved."""
    three = FailedLogins(count=3, last_at=_NOW + timedelta(minutes=1))
    await _save(make_unit_of_work, "anna", _TWO)

    await _save(make_unit_of_work, "anna", three)

    assert await _find(make_unit_of_work, "anna") == three


@pytest.mark.anyio
async def test_a_deleted_count_is_gone_and_can_be_deleted_again(make_unit_of_work: UnitOfWorkFactory) -> None:
    """Deleting forgets the mistakes; when there are none, it is not an error."""
    await _save(make_unit_of_work, "anna", _TWO)

    async with make_unit_of_work() as uow:
        await uow.failed_logins.delete("anna")
        await uow.failed_logins.delete("anna")
        await uow.commit()

    assert await _find(make_unit_of_work, "anna") is None


@pytest.mark.anyio
async def test_any_text_can_be_a_login(make_unit_of_work: UnitOfWorkFactory) -> None:
    """A stranger may send anything, and the count must work for it: a long text, a zero byte, other alphabets."""
    for login in ("я" * 500, "a\x00b", "İ", "😀"):
        await _save(make_unit_of_work, login, _TWO)

        assert await _find(make_unit_of_work, login) == _TWO, f"the count of {login[:5]!r} must be saved"


@pytest.mark.anyio
async def test_rollback_and_leaving_without_commit_save_nothing(make_unit_of_work: UnitOfWorkFactory) -> None:
    """The counts follow the unit of work, like everything else."""
    async with make_unit_of_work() as uow:
        await uow.failed_logins.save("anna", _TWO)
        await uow.rollback()
        assert await uow.failed_logins.get_for_update("anna") is None, "rollback must take the count back"
        await uow.failed_logins.save("anna", _TWO)

    assert await _find(make_unit_of_work, "anna") is None, "without a commit nothing must be saved"
