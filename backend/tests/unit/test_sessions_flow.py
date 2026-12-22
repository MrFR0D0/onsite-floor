"""Tests of the whole life of a session: signing in, being recognized, signing out."""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from onsite_floor.core.exceptions import AuthenticationException
from onsite_floor.features.auth.data.memory import MemoryAuthStorage
from onsite_floor.features.auth.domain.exceptions import InvalidCredentialsException
from onsite_floor.features.auth.domain.interactors.authenticate import AuthenticateInteractor
from onsite_floor.features.auth.domain.interactors.sign_in import SignedIn, SignInInteractor
from onsite_floor.features.auth.domain.interactors.sign_out import SignOutInteractor
from onsite_floor.features.auth.domain.login_throttle import LoginThrottle
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.session import SessionPolicy
from onsite_floor.features.auth.domain.tokens import hash_token
from onsite_floor.features.auth.domain.user import User

_PASSWORD = "correct horse"  # noqa: S105
_THROTTLE = LoginThrottle(attempts_before_pause=5, max_pause=timedelta(minutes=15))
_POLICY = SessionPolicy(idle_timeout=timedelta(hours=2), max_age=timedelta(hours=12))


class Clock:
    """A clock that stands still until the test moves it."""

    def __init__(self) -> None:
        """Start at a fixed moment."""
        self.moment = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        """The current moment of the test."""
        return self.moment

    def pass_time(self, **delta: float) -> None:
        """Let some time pass."""
        self.moment += timedelta(**delta)


@pytest.fixture
def hasher() -> PasswordHasher:
    """A cheap hasher."""
    return PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)


@pytest.fixture
def clock() -> Clock:
    """The clock of the test."""
    return Clock()


@pytest.fixture
def storage() -> MemoryAuthStorage:
    """A storage with one user, anna, whose password is `_PASSWORD`."""
    return MemoryAuthStorage()


async def _add_user(storage: MemoryAuthStorage, hasher: PasswordHasher, *, active: bool = True) -> User:
    """Commit the user anna."""
    user = dataclasses.replace(User.create("anna", hasher.hash(_PASSWORD)), is_active=active)
    async with storage.unit_of_work() as uow:
        await uow.users.add(user)
        await uow.commit()
    return user


async def _sign_in(storage: MemoryAuthStorage, hasher: PasswordHasher, clock: Clock) -> SignedIn:
    """Sign anna in."""
    return await SignInInteractor(storage.unit_of_work(), hasher, _POLICY, _THROTTLE, clock).execute("anna", _PASSWORD)


async def _authenticate(storage: MemoryAuthStorage, clock: Clock, token: str) -> User:
    """Ask who the token belongs to."""
    return (await AuthenticateInteractor(storage.unit_of_work(), _POLICY, clock).execute(token)).user


def _stored_sessions(storage: MemoryAuthStorage) -> list[object]:
    """The sessions that are saved."""
    return list(storage.committed.sessions.values())


@pytest.mark.anyio
async def test_signing_in_gives_a_token_and_stores_only_its_hash(
    storage: MemoryAuthStorage, hasher: PasswordHasher, clock: Clock
) -> None:
    """The browser gets the token; the storage gets a session that can be found by the token's hash."""
    user = await _add_user(storage, hasher)

    signed_in = await _sign_in(storage, hasher, clock)

    assert signed_in.user == user, "the user who signed in must be returned"
    assert signed_in.session.token_hash == hash_token(signed_in.token), "the session must hold the hash of the token"
    assert signed_in.token not in str(signed_in.session), "the token must not be in the stored session"
    assert _stored_sessions(storage) == [signed_in.session], "exactly this session must be saved"
    assert signed_in.session.expires_at == clock.moment + _POLICY.max_age, "the absolute end must be set"


@pytest.mark.anyio
async def test_a_refused_sign_in_leaves_no_session(
    storage: MemoryAuthStorage, hasher: PasswordHasher, clock: Clock
) -> None:
    """A wrong password gives the usual error and saves nothing."""
    await _add_user(storage, hasher)

    with pytest.raises(InvalidCredentialsException):
        await SignInInteractor(storage.unit_of_work(), hasher, _POLICY, _THROTTLE, clock).execute("anna", "wrong")

    assert _stored_sessions(storage) == [], "a refused sign-in must not create a session"


@pytest.mark.anyio
async def test_each_sign_in_gets_its_own_session_and_token(
    storage: MemoryAuthStorage, hasher: PasswordHasher, clock: Clock
) -> None:
    """The same person on two computers has two sessions, and signing out of one does not touch the other."""
    await _add_user(storage, hasher)
    first = await _sign_in(storage, hasher, clock)
    second = await _sign_in(storage, hasher, clock)

    await SignOutInteractor(storage.unit_of_work()).execute(first.token)

    assert first.token != second.token, "every sign-in must get a new token"
    assert (await _authenticate(storage, clock, second.token)).login == "anna", "the other session must stay"


@pytest.mark.anyio
async def test_the_token_is_recognized(storage: MemoryAuthStorage, hasher: PasswordHasher, clock: Clock) -> None:
    """With the token from signing in, the user is known."""
    user = await _add_user(storage, hasher)
    signed_in = await _sign_in(storage, hasher, clock)

    assert await _authenticate(storage, clock, signed_in.token) == user, "the token must lead to its user"


@pytest.mark.anyio
async def test_an_unknown_token_is_refused(storage: MemoryAuthStorage, hasher: PasswordHasher, clock: Clock) -> None:
    """A made-up token gives the error "sign in"."""
    await _add_user(storage, hasher)
    await _sign_in(storage, hasher, clock)

    with pytest.raises(AuthenticationException):
        await _authenticate(storage, clock, "not-a-real-token")


@pytest.mark.anyio
async def test_the_session_ends_after_the_idle_timeout_and_is_removed(
    storage: MemoryAuthStorage, hasher: PasswordHasher, clock: Clock
) -> None:
    """Two hours without a request end the session; the dead row is deleted when it is found."""
    await _add_user(storage, hasher)
    signed_in = await _sign_in(storage, hasher, clock)
    clock.pass_time(hours=2)

    with pytest.raises(AuthenticationException):
        await _authenticate(storage, clock, signed_in.token)

    assert _stored_sessions(storage) == [], "a session that is over must be removed"


@pytest.mark.anyio
async def test_requests_keep_the_session_alive_until_the_maximum_age(
    storage: MemoryAuthStorage, hasher: PasswordHasher, clock: Clock
) -> None:
    """A user who asks every hour stays in for twelve hours and not a minute longer."""
    await _add_user(storage, hasher)
    signed_in = await _sign_in(storage, hasher, clock)
    for _ in range(11):
        clock.pass_time(hours=1)
        await _authenticate(storage, clock, signed_in.token)

    clock.pass_time(hours=1)
    with pytest.raises(AuthenticationException):
        await _authenticate(storage, clock, signed_in.token)


@pytest.mark.anyio
async def test_the_moment_the_user_was_seen_is_written_down_only_once_in_a_while(
    storage: MemoryAuthStorage, hasher: PasswordHasher, clock: Clock
) -> None:
    """Two requests within a few seconds write once; the next one, a minute later, writes again."""
    await _add_user(storage, hasher)
    signed_in = await _sign_in(storage, hasher, clock)
    started = clock.moment

    clock.pass_time(seconds=5)
    await _authenticate(storage, clock, signed_in.token)
    assert storage.committed.sessions[signed_in.session.id].last_seen_at == started, "5 seconds are too soon to write"

    clock.pass_time(seconds=60)
    await _authenticate(storage, clock, signed_in.token)
    assert storage.committed.sessions[signed_in.session.id].last_seen_at == clock.moment, "a minute is time to write"


@pytest.mark.anyio
async def test_a_user_who_was_switched_off_is_refused_with_a_valid_session(
    storage: MemoryAuthStorage, hasher: PasswordHasher, clock: Clock
) -> None:
    """Switching a user off stops him at the next request, not when his session would have ended."""
    user = await _add_user(storage, hasher)
    signed_in = await _sign_in(storage, hasher, clock)
    # There is no operation for switching a user off yet, so the test changes the stored user itself.
    storage.committed.users[user.id] = dataclasses.replace(user, is_active=False)

    with pytest.raises(AuthenticationException):
        await _authenticate(storage, clock, signed_in.token)


@pytest.mark.anyio
async def test_signing_out_ends_the_session(storage: MemoryAuthStorage, hasher: PasswordHasher, clock: Clock) -> None:
    """After signing out the token is useless, and signing out again is not an error."""
    await _add_user(storage, hasher)
    signed_in = await _sign_in(storage, hasher, clock)

    await SignOutInteractor(storage.unit_of_work()).execute(signed_in.token)
    await SignOutInteractor(storage.unit_of_work()).execute(signed_in.token)
    await SignOutInteractor(storage.unit_of_work()).execute("not-a-real-token")

    with pytest.raises(AuthenticationException):
        await _authenticate(storage, clock, signed_in.token)
