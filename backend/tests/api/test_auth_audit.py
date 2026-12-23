"""Tests of what the `auth` feature writes into the audit log, from the request to the entry, without a database."""

import dataclasses

import pytest
from fastapi.testclient import TestClient

from onsite_floor.app import create_app
from onsite_floor.cli import _make_parser, run_command
from onsite_floor.core.audit.entry import AuditEntry
from onsite_floor.core.settings import Settings
from onsite_floor.features.auth.data.memory import MemoryAuthStorage
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.user import User
from onsite_floor.features.auth.presentation.dependencies import get_auth_unit_of_work, get_password_hasher

_PASSWORD = "correct horse"  # noqa: S105
_HASHER = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
_ANNA = User.create("anna", _HASHER.hash(_PASSWORD))
_OFF = dataclasses.replace(User.create("off", _HASHER.hash(_PASSWORD)), is_active=False)
_SSO = User.create("sso", None)


@pytest.fixture
def storage() -> MemoryAuthStorage:
    """Anna, a user who is switched off, a user without a password here, and the role `admin`."""
    storage = MemoryAuthStorage()
    storage.committed.users.update({user.id: user for user in (_ANNA, _OFF, _SSO)})
    storage.add_role("admin", ["*"])
    return storage


@pytest.fixture
def client(storage: MemoryAuthStorage) -> TestClient:
    """The application on this storage."""
    app = create_app(Settings())
    app.dependency_overrides[get_auth_unit_of_work] = storage.unit_of_work
    app.dependency_overrides[get_password_hasher] = lambda: _HASHER
    return TestClient(app, base_url="https://testserver")


def _sign_in(client: TestClient, login: str = "anna", password: str = _PASSWORD) -> dict[str, str]:
    """Try to sign in; return the CSRF header if it worked."""
    response = client.post("/api/auth/login", json={"login": login, "password": password})
    return {"X-CSRF-Token": response.json()["data"]["csrf_token"]} if response.status_code == 200 else {}


def _by_anna(action: str) -> AuditEntry:
    """An entry about something Anna did herself."""
    return AuditEntry(action=action, actor_id=_ANNA.id, actor_name="anna")


def test_signing_in_and_out_is_written_down(client: TestClient, storage: MemoryAuthStorage) -> None:
    """One entry for each; signing out for the second time, without a session, adds nothing."""
    csrf = _sign_in(client)
    client.get("/api/auth/me")
    client.post("/api/auth/logout", headers=csrf)
    client.post("/api/auth/logout")

    assert storage.committed.audit == [_by_anna("auth.signed_in"), _by_anna("auth.signed_out")]


@pytest.mark.parametrize(
    ("login", "password", "user", "reason"),
    [
        ("anna", "wrong", _ANNA, "wrong_password"),
        ("off", _PASSWORD, _OFF, "switched_off"),
        ("sso", _PASSWORD, _SSO, "no_password_here"),
        ("nobody", _PASSWORD, None, "unknown_login"),
    ],
)
def test_a_refusal_is_written_down_with_the_real_reason(
    client: TestClient, storage: MemoryAuthStorage, login: str, password: str, user: User | None, reason: str
) -> None:
    """The person is told nothing, the log everything. Nobody is the actor: it is not known who was trying."""
    _sign_in(client, login, password)

    assert storage.committed.audit == [
        AuditEntry(
            action="auth.sign_in_failed",
            target_id=user.id if user else None,
            target_name=user.login if user else None,
            details={"reason": reason, "failed_count": 1, "pause_seconds": 0},
        )
    ]


def test_what_was_typed_is_never_written_down(client: TestClient, storage: MemoryAuthStorage) -> None:
    """Neither a password nor an unknown login, which may be a password typed into the wrong field."""
    _sign_in(client, login="my-secret-password", password="another-secret")  # noqa: S106
    _sign_in(client, login="anna", password="third-secret")  # noqa: S106

    assert len(storage.committed.audit) == 2
    assert "secret" not in str(storage.committed.audit)


def test_the_start_of_a_pause_is_written_down_once(client: TestClient, storage: MemoryAuthStorage) -> None:
    """The fifth mistake starts the pause and says so; the attempts during the pause do not fill the log."""
    for _ in range(10):
        _sign_in(client, password="guess")  # noqa: S106

    details = [entry.details for entry in storage.committed.audit]
    assert [entry["failed_count"] for entry in details] == [1, 2, 3, 4, 5]
    assert [entry["pause_seconds"] for entry in details] == [0, 0, 0, 0, 30]


def test_changing_the_password_is_written_down(client: TestClient, storage: MemoryAuthStorage) -> None:
    """A wrong current password has a name of its own: it was not an attempt to sign in."""
    csrf = _sign_in(client)
    for current in ("wrong", _PASSWORD):
        body = {"current_password": current, "new_password": "a brand new password"}
        client.post("/api/auth/change-password", json=body, headers=csrf)

    signed_in, failed, changed = storage.committed.audit
    assert signed_in == _by_anna("auth.signed_in")
    assert (failed.action, failed.target_id) == ("auth.password_change_failed", _ANNA.id)
    assert failed.details["reason"] == "wrong_password"
    assert changed == _by_anna("auth.password_changed")


@pytest.mark.anyio
async def test_the_commands_are_written_down(storage: MemoryAuthStorage) -> None:
    """They have a target and no actor. The password that was shown is not in the log."""
    shown = ""
    for words in (["create-admin"], ["create-admin"], ["reset-password", "anna"]):
        shown += await run_command(_make_parser().parse_args(words), storage.unit_of_work(), _HASHER)

    admin = next(user for user in storage.committed.users.values() if user.login == "admin")
    assert storage.committed.audit == [
        AuditEntry(action="auth.admin_created", target_id=admin.id, target_name="admin"),
        AuditEntry(action="auth.password_reset", target_id=_ANNA.id, target_name="anna"),
    ], "the second `create-admin` did nothing, so it must not be in the log"
    passwords = [line.split()[1] for line in shown.splitlines() if line.startswith("Password:")]
    assert len(passwords) == 2
    assert not any(password in str(storage.committed.audit) for password in passwords)
