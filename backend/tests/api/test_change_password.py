"""Tests of changing a password and of what is closed until it is changed, on a memory storage (no database)."""

import dataclasses
from typing import Annotated, Any

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from httpx2 import Response

from onsite_floor.app import create_app
from onsite_floor.core.settings import Settings
from onsite_floor.features.auth.data.memory import MemoryAuthStorage
from onsite_floor.features.auth.domain.exceptions import PasswordTooShortException
from onsite_floor.features.auth.domain.interactors.change_password import MIN_PASSWORD_LENGTH
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.user import User
from onsite_floor.features.auth.presentation.dependencies import (
    CurrentUser,
    CurrentUserDep,
    get_auth_unit_of_work,
    get_password_hasher,
    require_permission,
)

_OLD = "made by the service"
_NEW = "chosen by the user"


@dataclasses.dataclass
class World:
    """One application with one user, admin, whose password was made by the service."""

    storage: MemoryAuthStorage
    client: TestClient
    other_device: TestClient

    def sign_in(self, password: str, client: TestClient | None = None) -> Response:
        """Sign in from the first device, or from the given one."""
        body = {"login": "admin", "password": password}
        return (client or self.client).post("/api/auth/login", json=body)

    def change(self, current: str, new: str) -> Response:
        """Change the password from the first device, with the right CSRF token."""
        csrf = self.client.get("/api/auth/me").json()["data"]["csrf_token"]
        body = {"current_password": current, "new_password": new}
        return self.client.post("/api/auth/change-password", json=body, headers={"X-CSRF-Token": csrf})


@pytest.fixture
def world() -> World:
    """The application with two made-up endpoints of a feature, and the user who must change his password."""
    hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    storage = MemoryAuthStorage()
    user = User.create("admin", hasher.hash(_OLD), must_change_password=True)
    storage.committed.users[user.id] = user
    storage.add_role("admin", ["*"])
    storage.committed.user_roles.add((user.id, "admin"))
    app = create_app(Settings())
    app.dependency_overrides[get_auth_unit_of_work] = storage.unit_of_work
    app.dependency_overrides[get_password_hasher] = lambda: hasher

    @app.get("/api/_any")
    async def for_any_user(current: CurrentUserDep) -> str:
        return current.user.login

    @app.get("/api/_machines")
    async def by_permission(current: Annotated[CurrentUser, Depends(require_permission("machines.read"))]) -> str:
        return current.user.login

    base_url = "https://testserver"
    return World(storage, TestClient(app, base_url=base_url), TestClient(app, base_url=base_url))


def _code(response: Response) -> tuple[int, Any]:
    """The status and the code of a refusal."""
    return response.status_code, response.json()["code"]


def test_until_the_password_is_changed_everything_else_is_closed(world: World) -> None:
    """Even the administrator may only ask who he is, change the password and sign out."""
    signed_in = world.sign_in(_OLD)

    assert signed_in.json()["data"]["must_change_password"] is True, "the page must learn it from the sign-in"
    assert world.client.get("/api/auth/me").json()["data"]["must_change_password"] is True, "and after a reload"
    for path in ("/api/_any", "/api/_machines"):
        assert _code(world.client.get(path)) == (403, "PASSWORD_CHANGE_REQUIRED"), path


def test_after_the_change_everything_works_and_the_new_password_is_the_only_one(world: World) -> None:
    """The same session goes on, without a new sign-in."""
    world.sign_in(_OLD)

    assert world.change(_OLD, _NEW).status_code == 204

    assert world.client.get("/api/_machines").status_code == 200, "the work must be open at once"
    assert world.client.get("/api/auth/me").json()["data"]["must_change_password"] is False
    assert _code(world.sign_in(_OLD)) == (401, "INVALID_CREDENTIALS"), "the old password must not work any more"
    assert world.sign_in(_NEW).status_code == 200, "the new password must work"


def test_the_other_devices_are_signed_out(world: World) -> None:
    """If somebody else is signed in with the old password, the change must stop him."""
    world.sign_in(_OLD)
    world.sign_in(_OLD, world.other_device)

    world.change(_OLD, _NEW)

    assert world.other_device.get("/api/auth/me").status_code == 401, "the other device must be signed out"
    assert world.client.get("/api/auth/me").status_code == 200, "the device that made the change must not"


@pytest.mark.parametrize(
    ("current", "new", "code"),
    [
        (_OLD, "eleven char", "PASSWORD_TOO_SHORT"),
        (_OLD, _OLD, "PASSWORD_NOT_NEW"),
        ("not my password", _NEW, "CURRENT_PASSWORD_WRONG"),
        (_OLD, "", "REQUEST_INVALID"),
        (_OLD, "p" * 1025, "REQUEST_INVALID"),
    ],
)
def test_a_wrong_change_is_refused_and_changes_nothing(world: World, current: str, new: str, code: str) -> None:
    """The page is told the reason, the old password stays, and so does the duty to change it."""
    world.sign_in(_OLD)
    before = dict(world.storage.committed.users)

    assert _code(world.change(current, new)) == (422, code)

    assert world.storage.committed.users == before, "the user must stay as he was"


def test_twelve_characters_are_enough(world: World) -> None:
    """The limit itself is allowed, and the message names the same number as the rule."""
    world.sign_in(_OLD)

    assert world.change(_OLD, "twelve chars").status_code == 204
    assert str(MIN_PASSWORD_LENGTH) in PasswordTooShortException.default_message


def test_the_current_password_cannot_be_guessed_here_either(world: World) -> None:
    """The mistakes are counted together with those at the sign-in, and the pauses are the same."""
    world.sign_in(_OLD)
    for _ in range(5):
        assert _code(world.change("a wrong guess", _NEW)) == (422, "CURRENT_PASSWORD_WRONG")

    assert _code(world.change(_OLD, _NEW)) == (429, "TOO_MANY_FAILED_LOGINS")
    assert world.sign_in(_OLD).status_code == 429, "the pause is one for both places"


def test_the_change_needs_a_session_and_the_csrf_token(world: World) -> None:
    """Without a cookie 401, with the cookie alone 403, like any other change."""
    body = {"current_password": _OLD, "new_password": _NEW}
    assert world.client.post("/api/auth/change-password", json=body).status_code == 401
    world.sign_in(_OLD)

    assert _code(world.client.post("/api/auth/change-password", json=body)) == (403, "CSRF_TOKEN_INVALID")


def test_signing_out_is_possible_before_the_change(world: World) -> None:
    """Whoever does not want to choose a password now can leave."""
    csrf = world.sign_in(_OLD).json()["data"]["csrf_token"]

    assert world.client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 204
