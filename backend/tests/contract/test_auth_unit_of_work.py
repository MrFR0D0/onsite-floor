"""Contract tests of the unit of work of the `auth` feature: the same behavior in memory and in PostgreSQL.

Each test makes several units of work from one `make_unit_of_work`, as the application makes one per request, and
looks at what a later unit of work sees: only what was committed. The PostgreSQL run is skipped when the database is
unreachable.
"""

from collections.abc import Callable

import pytest

from onsite_floor.core.database import Database
from onsite_floor.features.auth.data.memory import MemoryAuthStorage
from onsite_floor.features.auth.data.postgres import SqlAuthUnitOfWork
from onsite_floor.features.auth.domain.exceptions import LoginTakenException
from onsite_floor.features.auth.domain.unit_of_work import AuthUnitOfWork
from onsite_floor.features.auth.domain.user import User

type UnitOfWorkFactory = Callable[[], AuthUnitOfWork]


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.db)])
def make_unit_of_work(request: pytest.FixtureRequest) -> UnitOfWorkFactory:
    """A way to start a new unit of work on an empty storage, once for each implementation."""
    if request.param == "memory":
        return MemoryAuthStorage().unit_of_work

    database: Database = request.getfixturevalue("migrated_database")
    return lambda: SqlAuthUnitOfWork(database.session_factory)


async def _find(make_unit_of_work: UnitOfWorkFactory, login: str) -> User | None:
    """Look a user up in a unit of work of its own: it sees only what was committed."""
    async with make_unit_of_work() as uow:
        return await uow.users.get_by_login(login)


class FailureInsideTheBlockError(Exception):
    """The mistake that the tests raise on purpose in the middle of an operation."""


async def _add_and_fail(make_unit_of_work: UnitOfWorkFactory) -> None:
    """An operation that adds a user and then fails; `pytest.raises` needs the failing code in one statement."""
    async with make_unit_of_work() as uow:
        await uow.users.add(User.create("anna", "a-hash"))
        raise FailureInsideTheBlockError


async def _add_a_list_with_a_taken_login(make_unit_of_work: UnitOfWorkFactory) -> None:
    """An operation that adds a list in which the second login is taken, and does not catch the error."""
    async with make_unit_of_work() as uow:
        await uow.users.add(User.create("anna", "a-hash"))
        await uow.users.add(User.create("boris", "other-hash"))  # taken
        await uow.users.add(User.create("viktor", "a-hash"))
        await uow.commit()


@pytest.mark.anyio
async def test_committed_work_is_seen_by_the_next_operation(make_unit_of_work: UnitOfWorkFactory) -> None:
    """What was saved with `commit()` stays."""
    user = User.create("anna", "a-hash")
    async with make_unit_of_work() as uow:
        await uow.users.add(user)
        await uow.commit()

    assert await _find(make_unit_of_work, "anna") == user, "a committed user must be found by the next operation"


@pytest.mark.anyio
async def test_an_operation_sees_its_own_work_before_the_commit(make_unit_of_work: UnitOfWorkFactory) -> None:
    """Inside the block, what was just added can be read."""
    user = User.create("anna", "a-hash")
    async with make_unit_of_work() as uow:
        await uow.users.add(user)

        assert await uow.users.get_by_login("anna") == user, "the operation must see the user it has just added"


@pytest.mark.anyio
async def test_leaving_the_block_without_a_commit_saves_nothing(make_unit_of_work: UnitOfWorkFactory) -> None:
    """Forgetting `commit()` is the same as cancelling the operation."""
    async with make_unit_of_work() as uow:
        await uow.users.add(User.create("anna", "a-hash"))

    assert await _find(make_unit_of_work, "anna") is None, "work that was not committed must not be saved"


@pytest.mark.anyio
async def test_an_error_inside_the_block_saves_nothing_and_goes_on(make_unit_of_work: UnitOfWorkFactory) -> None:
    """A mistake in the middle of the operation throws the work away and is not hidden from the caller."""
    with pytest.raises(FailureInsideTheBlockError):
        await _add_and_fail(make_unit_of_work)

    assert await _find(make_unit_of_work, "anna") is None, "work of a failed operation must not be saved"


@pytest.mark.anyio
async def test_rollback_throws_away_only_what_came_after_the_last_commit(make_unit_of_work: UnitOfWorkFactory) -> None:
    """`rollback()` goes back to the last commit, and not to the beginning of the block."""
    async with make_unit_of_work() as uow:
        await uow.users.add(User.create("anna", "a-hash"))
        await uow.commit()
        await uow.users.add(User.create("boris", "a-hash"))
        await uow.rollback()

        assert await uow.users.get_by_login("boris") is None, "the work after the commit must be gone at once"

    assert await _find(make_unit_of_work, "anna") is not None, "the committed user must stay"
    assert await _find(make_unit_of_work, "boris") is None, "the rolled back user must not be saved"


@pytest.mark.anyio
async def test_all_or_nothing_when_the_error_is_not_caught(make_unit_of_work: UnitOfWorkFactory) -> None:
    """A list with a taken login, added without catching the error, saves nobody, not even the users before it."""
    async with make_unit_of_work() as uow:
        await uow.users.add(User.create("boris", "a-hash"))
        await uow.commit()

    with pytest.raises(LoginTakenException):
        await _add_a_list_with_a_taken_login(make_unit_of_work)

    assert await _find(make_unit_of_work, "anna") is None, "the user before the mistake must not be saved"
    assert await _find(make_unit_of_work, "viktor") is None, "the user after the mistake was never reached"


@pytest.mark.anyio
async def test_partial_save_when_the_error_is_caught(make_unit_of_work: UnitOfWorkFactory) -> None:
    """A list with a taken login, where the error is caught, saves everybody except the taken one."""
    async with make_unit_of_work() as uow:
        await uow.users.add(User.create("boris", "first-hash"))
        await uow.commit()

    skipped = []
    async with make_unit_of_work() as uow:
        for login in ["anna", "boris", "viktor"]:
            try:
                await uow.users.add(User.create(login, "new-hash"))
            except LoginTakenException:
                skipped.append(login)
        await uow.commit()

    assert skipped == ["boris"], "only the taken login must be skipped"
    assert await _find(make_unit_of_work, "anna") is not None, "the user before the taken login must be saved"
    assert await _find(make_unit_of_work, "viktor") is not None, "the user after the taken login must be saved"
    existing = await _find(make_unit_of_work, "boris")
    assert existing is not None
    assert existing.password_hash == "first-hash", "the taken login must keep its first owner"  # noqa: S105


@pytest.mark.anyio
async def test_the_repositories_are_not_available_outside_the_block(make_unit_of_work: UnitOfWorkFactory) -> None:
    """Outside `async with` there is no transaction, so there is nothing to take part in."""
    uow = make_unit_of_work()

    with pytest.raises(RuntimeError, match="only available inside"):
        _ = uow.users


@pytest.mark.anyio
async def test_a_unit_of_work_cannot_be_entered_twice(make_unit_of_work: UnitOfWorkFactory) -> None:
    """One block is one transaction: a second operation needs a unit of work of its own."""
    async with make_unit_of_work() as uow:
        with pytest.raises(RuntimeError, match="already running"):
            await uow.__aenter__()
