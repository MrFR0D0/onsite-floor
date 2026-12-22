"""Tests of signing in: who is let in, who is refused, and that every refusal looks the same."""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from onsite_floor.features.auth.data.memory import MemoryAuthStorage
from onsite_floor.features.auth.domain.exceptions import InvalidCredentialsException, TooManyFailedLoginsException
from onsite_floor.features.auth.domain.interactors.login import LoginInteractor
from onsite_floor.features.auth.domain.login_throttle import FailedLogins, LoginThrottle
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.user import User

_PASSWORD = "correct horse"  # noqa: S105
_THROTTLE = LoginThrottle(attempts_before_pause=3, max_pause=timedelta(minutes=15))
_NOW = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)


class CountingHasher(PasswordHasher):
    """A cheap hasher that counts the expensive checks, to see that every kind of refusal does exactly one."""

    def __init__(self) -> None:
        """Make a cheap hasher with zeroed counters."""
        super().__init__(time_cost=1, memory_cost=8, parallelism=1)
        self.real_checks = 0
        self.dummy_checks = 0

    def verify(self, password_hash: str, password: str) -> bool:
        """Count a real check, then do it."""
        self.real_checks += 1
        return super().verify(password_hash, password)

    def check_dummy(self, password: str) -> None:
        """Count a dummy check, then do it."""
        self.dummy_checks += 1
        super().check_dummy(password)


@pytest.fixture
def hasher() -> CountingHasher:
    """A cheap hasher with counters."""
    return CountingHasher()


@pytest.fixture
def storage() -> MemoryAuthStorage:
    """An empty memory storage."""
    return MemoryAuthStorage()


async def _save(storage: MemoryAuthStorage, user: User) -> None:
    """Put a user into the storage the way a committed operation does."""
    async with storage.unit_of_work() as uow:
        await uow.users.add(user)
        await uow.commit()


@pytest.mark.anyio
async def test_the_right_login_and_password_let_the_user_in(storage: MemoryAuthStorage, hasher: CountingHasher) -> None:
    """The user is returned, and the login may be typed with capitals and spaces."""
    user = User.create("anna", hasher.hash(_PASSWORD))
    await _save(storage, user)

    signed_in = await LoginInteractor(storage.unit_of_work(), hasher, _THROTTLE).execute("  ANNA ", _PASSWORD)

    assert signed_in == user, "the user who typed the right password must be let in"


async def _refusal(
    storage: MemoryAuthStorage, hasher: CountingHasher, login: str, password: str
) -> InvalidCredentialsException:
    """Sign in and return the error; the test fails if the person was let in."""
    try:
        await LoginInteractor(storage.unit_of_work(), hasher, _THROTTLE).execute(login, password)
    except InvalidCredentialsException as error:
        return error
    pytest.fail(f"{login!r} must have been refused")


@pytest.mark.anyio
async def test_every_kind_of_refusal_gives_the_same_error_and_costs_one_check(
    storage: MemoryAuthStorage, hasher: CountingHasher
) -> None:
    """Five kinds of refusal give one error, and each costs one expensive check.

    The kinds: a wrong password, an unknown login, a switched off user, a user without a hash and a user of another
    source.
    """
    password_hash = hasher.hash(_PASSWORD)
    await _save(storage, User.create("anna", password_hash))
    await _save(storage, dataclasses.replace(User.create("off", password_hash), is_active=False))
    await _save(storage, User.create("no-hash", None))
    await _save(storage, dataclasses.replace(User.create("sso", password_hash), auth_source="ldap"))
    cases = [
        ("anna", "wrong password"),
        ("nobody", _PASSWORD),
        ("off", _PASSWORD),
        ("no-hash", _PASSWORD),
        ("sso", _PASSWORD),
    ]

    errors = []
    for login, password in cases:
        hasher.real_checks = hasher.dummy_checks = 0
        errors.append(await _refusal(storage, hasher, login, password))
        assert hasher.real_checks + hasher.dummy_checks == 1, f"{login!r}: a refusal must cost exactly one check"

    messages = {(error.message, error.code) for error in errors}
    assert messages == {("Invalid login or password", "INVALID_CREDENTIALS")}, "the answer must be the same"


async def _try(
    storage: MemoryAuthStorage, hasher: PasswordHasher, login: str, password: str, now: datetime = _NOW
) -> str:
    """Try to sign in at the given moment and tell how it ended."""
    try:
        await LoginInteractor(storage.unit_of_work(), hasher, _THROTTLE, lambda: now).execute(login, password)
    except InvalidCredentialsException:
        return "wrong"
    except TooManyFailedLoginsException as error:
        return "wait" if error.retry_after is None else f"wait {error.retry_after.total_seconds():.0f}"
    return "in"


@pytest.mark.anyio
@pytest.mark.parametrize("login", ["anna", "nobody"], ids=["real login", "unknown login"])
async def test_the_pause_is_the_same_for_a_real_and_an_unknown_login(
    storage: MemoryAuthStorage, hasher: CountingHasher, login: str
) -> None:
    """After the third mistake the fourth attempt waits, and costs no check of the password."""
    await _save(storage, User.create("anna", hasher.hash(_PASSWORD)))

    results = [await _try(storage, hasher, login, "guess") for _ in range(5)]

    assert results == ["wrong", "wrong", "wrong", "wait 30", "wait 30"]
    assert hasher.real_checks + hasher.dummy_checks == 3, "an attempt during a pause must not check the password"


@pytest.mark.anyio
async def test_during_the_pause_even_the_right_password_waits(
    storage: MemoryAuthStorage, hasher: CountingHasher
) -> None:
    """Otherwise a guessing program would go on and see which guess was right. After the pause the user is let in."""
    await _save(storage, User.create("anna", hasher.hash(_PASSWORD)))
    for _ in range(3):
        await _try(storage, hasher, "anna", "guess")

    assert await _try(storage, hasher, "anna", _PASSWORD, _NOW + timedelta(seconds=29)) == "wait 1"
    assert await _try(storage, hasher, "anna", _PASSWORD, _NOW + timedelta(seconds=30)) == "in"


@pytest.mark.anyio
async def test_the_next_mistake_after_a_pause_makes_a_longer_one(
    storage: MemoryAuthStorage, hasher: CountingHasher
) -> None:
    """The count goes on after the pause; attempts made during it were not counted."""
    for _ in range(6):
        await _try(storage, hasher, "anna", "guess")
    later = _NOW + timedelta(seconds=30)

    assert await _try(storage, hasher, "anna", "guess", later) == "wrong"
    assert await _try(storage, hasher, "anna", "guess", later) == "wait 60"


@pytest.mark.anyio
async def test_signing_in_forgets_the_mistakes(storage: MemoryAuthStorage, hasher: CountingHasher) -> None:
    """Two typos and then the right password leave nothing behind."""
    await _save(storage, User.create("anna", hasher.hash(_PASSWORD)))
    await _try(storage, hasher, "anna", "typo")
    await _try(storage, hasher, "anna", "typo")

    assert await _try(storage, hasher, "anna", _PASSWORD) == "in"

    assert storage.committed.failed_logins == {}, "a successful sign-in must remove the count"


@pytest.mark.anyio
async def test_the_mistakes_of_one_login_do_not_stop_another(
    storage: MemoryAuthStorage, hasher: CountingHasher
) -> None:
    """Capitals and spaces do not make another login, but Boris is not Anna."""
    await _save(storage, User.create("boris", hasher.hash(_PASSWORD)))
    for typed in ("anna", " ANNA", "Anna "):
        await _try(storage, hasher, typed, "guess")

    assert await _try(storage, hasher, "anna", "guess") == "wait 30", "all three were the same login"
    assert await _try(storage, hasher, "boris", _PASSWORD) == "in"


@pytest.mark.anyio
async def test_the_attempt_is_counted_before_the_password_is_checked(storage: MemoryAuthStorage) -> None:
    """While the slow check runs, the other attempts sent at the same time must already see this one."""
    seen: list[dict[str, FailedLogins]] = []

    class WatchingHasher(CountingHasher):
        """A hasher that looks at what is committed at the moment of the check."""

        def check_dummy(self, password: str) -> None:
            """Remember the counts, then do the check."""
            seen.append(dict(storage.committed.failed_logins))
            super().check_dummy(password)

    await _try(storage, WatchingHasher(), "anna", "guess")

    assert seen == [{"anna": FailedLogins(count=1, last_at=_NOW)}]
