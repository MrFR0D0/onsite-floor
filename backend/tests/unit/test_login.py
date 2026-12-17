"""Tests of signing in: who is let in, who is refused, and that every refusal looks the same."""

import dataclasses

import pytest

from onsite_floor.features.auth.data.memory import MemoryAuthStorage
from onsite_floor.features.auth.domain.exceptions import InvalidCredentialsException
from onsite_floor.features.auth.domain.login import LoginInteractor
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.user import User

_PASSWORD = "correct horse"  # noqa: S105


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

    signed_in = await LoginInteractor(storage.unit_of_work(), hasher).execute("  ANNA ", _PASSWORD)

    assert signed_in == user, "the user who typed the right password must be let in"


async def _refusal(
    storage: MemoryAuthStorage, hasher: CountingHasher, login: str, password: str
) -> InvalidCredentialsException:
    """Sign in and return the error; the test fails if the person was let in."""
    try:
        await LoginInteractor(storage.unit_of_work(), hasher).execute(login, password)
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
