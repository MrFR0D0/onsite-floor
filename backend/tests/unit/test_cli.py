"""Tests of the commands for the administrator of the server, on a memory storage (no database)."""

import re
from datetime import UTC, datetime, timedelta

import pytest

from onsite_floor.cli import _make_parser, main, run_command
from onsite_floor.core.settings import Settings
from onsite_floor.features.auth.data.memory import MemoryAuthStorage
from onsite_floor.features.auth.domain.exceptions import (
    LoginTakenException,
    RoleNotFoundException,
    UserNotFoundException,
)
from onsite_floor.features.auth.domain.login_throttle import FailedLogins
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.session import SessionPolicy
from onsite_floor.features.auth.domain.user import User

_NOW = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
_HASHER = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)


@pytest.fixture
def storage() -> MemoryAuthStorage:
    """A storage as the migrations leave it: the role `admin` and no users."""
    storage = MemoryAuthStorage()
    storage.add_role("admin", ["*"])
    return storage


async def _run(storage: MemoryAuthStorage, *words: str) -> str:
    """Run a command and return what it shows."""
    return await run_command(_make_parser().parse_args(words), storage.unit_of_work(), _HASHER)


def _user(storage: MemoryAuthStorage, login: str) -> User:
    """The stored user with this login."""
    return next(user for user in storage.committed.users.values() if user.login == login)


def _assert_shows_the_password_of(output: str, user: User) -> None:
    """The text must contain the login and the password that opens the account, and the user must have to change it."""
    shown = re.search(r"^Password: (\S+)$", output, re.MULTILINE)
    assert shown is not None, output
    assert user.password_hash is not None
    assert _HASHER.verify(user.password_hash, shown[1]), "the password that is shown must be the right one"
    assert f"Login:    {user.login}\n" in output
    assert user.must_change_password is True, "somebody has seen the password, so it must be changed"


@pytest.mark.anyio
@pytest.mark.parametrize(("words", "login"), [((), "admin"), (("--login", " Anna "), "anna")])
async def test_the_first_administrator_is_created(
    storage: MemoryAuthStorage, words: tuple[str, ...], login: str
) -> None:
    """He gets the role that may do everything, and the password is shown."""
    output = await _run(storage, "create-admin", *words)

    user = _user(storage, login)
    _assert_shows_the_password_of(output, user)
    assert storage.committed.user_roles == {(user.id, "admin")}


@pytest.mark.anyio
async def test_a_second_run_changes_nothing(storage: MemoryAuthStorage) -> None:
    """The command may run at every start of the container; it must not make more administrators or passwords."""
    await _run(storage, "create-admin")
    before = storage.committed.copy()

    output = await _run(storage, "create-admin", "--login", "other")

    assert "already" in output
    assert storage.committed == before


@pytest.mark.anyio
async def test_a_login_of_an_ordinary_user_does_not_become_an_administrator(storage: MemoryAuthStorage) -> None:
    """An account that exists is never given the role silently."""
    user = User.create("admin", "a-hash")
    storage.committed.users[user.id] = user

    with pytest.raises(LoginTakenException):
        await _run(storage, "create-admin")

    assert storage.committed.users == {user.id: user}
    assert storage.committed.user_roles == set()


@pytest.mark.anyio
async def test_without_the_role_nobody_is_created() -> None:
    """If the migrations were not applied, a user without rights must not be left behind."""
    storage = MemoryAuthStorage()

    with pytest.raises(RoleNotFoundException):
        await _run(storage, "create-admin")

    assert storage.committed.users == {}


@pytest.mark.anyio
async def test_resetting_gives_a_new_password_and_ends_everything_old(storage: MemoryAuthStorage) -> None:
    """The user can sign in at once with the new password, and nobody stays signed in with the old one."""
    anna, boris = User.create("anna", _HASHER.hash("old")), User.create("boris", "a-hash")
    policy = SessionPolicy(idle_timeout=timedelta(hours=2), max_age=timedelta(hours=12))
    of_anna, of_boris = policy.start(anna.id, "1" * 64, _NOW), policy.start(boris.id, "2" * 64, _NOW)
    storage.committed.users.update({anna.id: anna, boris.id: boris})
    storage.committed.sessions.update({of_anna.id: of_anna, of_boris.id: of_boris})
    storage.committed.failed_logins["anna"] = FailedLogins(count=9, last_at=_NOW)

    output = await _run(storage, "reset-password", "ANNA")

    _assert_shows_the_password_of(output, _user(storage, "anna"))
    assert storage.committed.sessions == {of_boris.id: of_boris}, "only the sessions of Anna must end"
    assert storage.committed.failed_logins == {}, "the pause must be lifted"
    assert _user(storage, "boris") == boris, "another user must not change"


@pytest.mark.anyio
async def test_a_reset_for_an_unknown_login_is_refused(storage: MemoryAuthStorage) -> None:
    """A typo in the login must not look like success."""
    with pytest.raises(UserNotFoundException):
        await _run(storage, "reset-password", "nobody")


@pytest.mark.parametrize("login", ["", "   ", "a" * 65])
def test_an_impossible_login_is_refused_before_the_database(login: str, capsys: pytest.CaptureFixture[str]) -> None:
    """The person gets an explanation and not an error of the database."""
    with pytest.raises(SystemExit):
        main(["create-admin", "--login", login])

    assert "from 1 to 64 characters" in capsys.readouterr().err


def test_an_unreachable_database_is_explained_without_its_address(capsys: pytest.CaptureFixture[str]) -> None:
    """The exit code tells a script about the failure, and the address of the database is not printed."""
    settings = Settings(database_url="postgresql+asyncpg://user:secret@127.0.0.1:1/none")  # type: ignore[arg-type]

    assert main(["create-admin"], settings) == 1

    output = capsys.readouterr()
    assert "cannot work with the database" in output.err
    for part in ("secret", "127.0.0.1"):
        assert part not in output.err + output.out, "nothing of the address may be shown"
