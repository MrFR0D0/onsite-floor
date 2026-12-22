"""Contract tests of the session repository: what the one in memory and the one in PostgreSQL must do alike.

A session needs a user (the table has a foreign key), so every test saves one first. The PostgreSQL run is skipped
when the database is unreachable.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from onsite_floor.features.auth.domain.session import Session, SessionPolicy
from onsite_floor.features.auth.domain.user import User
from tests.contract.conftest import UnitOfWorkFactory

_NOW = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)
_POLICY = SessionPolicy(idle_timeout=timedelta(hours=2), max_age=timedelta(hours=12))
_TOKEN_HASH = "a" * 64  # noqa: S105


async def _save_a_user_with_a_session(make_unit_of_work: UnitOfWorkFactory) -> Session:
    """Commit a user and his session, the way signing in does; return the session."""
    user = User.create("anna", "a-hash")
    session = _POLICY.start(user.id, _TOKEN_HASH, _NOW)
    async with make_unit_of_work() as uow:
        await uow.users.add(user)
        await uow.sessions.add(session)
        await uow.commit()
    return session


async def _find(make_unit_of_work: UnitOfWorkFactory, token_hash: str = _TOKEN_HASH) -> Session | None:
    """Look a session up in a unit of work of its own: it sees only what was committed."""
    async with make_unit_of_work() as uow:
        return await uow.sessions.get_by_token_hash(token_hash)


@pytest.mark.anyio
async def test_a_saved_session_is_found_by_the_hash_of_its_token(make_unit_of_work: UnitOfWorkFactory) -> None:
    """What was added comes back unchanged, to the next operation too."""
    session = await _save_a_user_with_a_session(make_unit_of_work)

    assert await _find(make_unit_of_work) == session, "the session must be found by the hash, as it was saved"


@pytest.mark.anyio
async def test_an_unknown_hash_gives_nothing(make_unit_of_work: UnitOfWorkFactory) -> None:
    """A token nobody has is a normal answer, not an error."""
    await _save_a_user_with_a_session(make_unit_of_work)

    assert await _find(make_unit_of_work, "b" * 64) is None, "an unknown hash must give None"


@pytest.mark.anyio
async def test_a_session_that_was_not_committed_is_not_saved(make_unit_of_work: UnitOfWorkFactory) -> None:
    """Like everything else in the unit of work: no `commit()`, no session."""
    user = User.create("anna", "a-hash")
    async with make_unit_of_work() as uow:
        await uow.users.add(user)
        await uow.sessions.add(_POLICY.start(user.id, _TOKEN_HASH, _NOW))

    assert await _find(make_unit_of_work) is None, "a session that was not committed must not be saved"


@pytest.mark.anyio
async def test_rollback_throws_away_the_sessions_made_after_the_last_commit(
    make_unit_of_work: UnitOfWorkFactory,
) -> None:
    """`rollback()` goes back to the last commit for the sessions too, and not only for the users."""
    kept = await _save_a_user_with_a_session(make_unit_of_work)

    async with make_unit_of_work() as uow:
        user = await uow.users.get_by_login("anna")
        assert user is not None
        await uow.sessions.add(_POLICY.start(user.id, "c" * 64, _NOW))
        await uow.sessions.delete(kept.id)
        await uow.rollback()

        assert await uow.sessions.get_by_token_hash("c" * 64) is None, "the new session must be gone at once"
        assert await uow.sessions.get_by_token_hash(_TOKEN_HASH) == kept, "the deleted session must be back"

    assert await _find(make_unit_of_work, "c" * 64) is None, "the rolled back session must not be saved"
    assert await _find(make_unit_of_work) == kept, "the committed session must stay"


@pytest.mark.anyio
async def test_touching_a_session_changes_only_the_moment_the_user_was_seen(
    make_unit_of_work: UnitOfWorkFactory,
) -> None:
    """The user was seen again: `last_seen_at` moves, and nothing else about the session changes."""
    session = await _save_a_user_with_a_session(make_unit_of_work)
    later = _NOW + timedelta(minutes=30)

    async with make_unit_of_work() as uow:
        await uow.sessions.touch(session.id, later)
        await uow.commit()

    assert await _find(make_unit_of_work) == session.seen_at(later), "only last_seen_at must have changed"


@pytest.mark.anyio
async def test_the_operation_sees_its_own_touch_before_the_commit(make_unit_of_work: UnitOfWorkFactory) -> None:
    """Inside the block, what was just changed can be read."""
    session = await _save_a_user_with_a_session(make_unit_of_work)
    later = _NOW + timedelta(minutes=30)

    async with make_unit_of_work() as uow:
        await uow.sessions.get_by_token_hash(_TOKEN_HASH)  # read it first, so that it is "known" to the operation
        await uow.sessions.touch(session.id, later)

        assert await uow.sessions.get_by_token_hash(_TOKEN_HASH) == session.seen_at(later), "the touch must be seen"


@pytest.mark.anyio
async def test_touching_a_session_that_does_not_exist_changes_nothing(make_unit_of_work: UnitOfWorkFactory) -> None:
    """A session that ended in the meantime is not an error."""
    session = await _save_a_user_with_a_session(make_unit_of_work)

    async with make_unit_of_work() as uow:
        await uow.sessions.touch(uuid.uuid7(), _NOW + timedelta(hours=1))
        await uow.commit()

    assert await _find(make_unit_of_work) == session, "the other session must stay as it was"


@pytest.mark.anyio
async def test_a_deleted_session_is_gone(make_unit_of_work: UnitOfWorkFactory) -> None:
    """Signing out ends the session for good."""
    session = await _save_a_user_with_a_session(make_unit_of_work)

    async with make_unit_of_work() as uow:
        await uow.sessions.delete(session.id)
        await uow.commit()

    assert await _find(make_unit_of_work) is None, "a deleted session must not be found"


@pytest.mark.anyio
async def test_deleting_a_session_that_does_not_exist_is_not_an_error(make_unit_of_work: UnitOfWorkFactory) -> None:
    """Signing out twice gives the same result as signing out once."""
    session = await _save_a_user_with_a_session(make_unit_of_work)

    async with make_unit_of_work() as uow:
        await uow.sessions.delete(uuid.uuid7())
        await uow.commit()

    assert await _find(make_unit_of_work) == session, "the other session must stay"


async def _save_two_users_with_sessions(make_unit_of_work: UnitOfWorkFactory) -> tuple[Session, Session, Session]:
    """Commit Anna with two sessions and Boris with one."""
    anna, boris = User.create("anna", "a-hash"), User.create("boris", "a-hash")
    sessions = (
        _POLICY.start(anna.id, "1" * 64, _NOW),
        _POLICY.start(anna.id, "2" * 64, _NOW),
        _POLICY.start(boris.id, "3" * 64, _NOW),
    )
    async with make_unit_of_work() as uow:
        await uow.users.add(anna)
        await uow.users.add(boris)
        for session in sessions:
            await uow.sessions.add(session)
        await uow.commit()
    return sessions


@pytest.mark.anyio
@pytest.mark.parametrize("keep_first", [False, True], ids=["all", "all but one"])
async def test_the_sessions_of_a_user_can_be_ended_together(
    make_unit_of_work: UnitOfWorkFactory, keep_first: bool
) -> None:
    """All sessions of Anna end, or all but the one she is using now; the session of Boris stays."""
    first, second, of_boris = await _save_two_users_with_sessions(make_unit_of_work)

    async with make_unit_of_work() as uow:
        await uow.sessions.delete_of_user(first.user_id, except_id=first.id if keep_first else None)
        await uow.commit()

    assert await _find(make_unit_of_work, first.token_hash) == (first if keep_first else None)
    assert await _find(make_unit_of_work, second.token_hash) is None, "the other session of Anna must end"
    assert await _find(make_unit_of_work, of_boris.token_hash) == of_boris, "another user must not be signed out"
