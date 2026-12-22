"""Tests of `require_permission`: who gets into an endpoint and who does not, on a memory storage (no database)."""

import uuid
from typing import Annotated

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from onsite_floor.app import create_app
from onsite_floor.core.settings import Settings
from onsite_floor.features.auth.data.memory import MemoryAuthStorage
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.user import User
from onsite_floor.features.auth.presentation.dependencies import (
    CurrentUser,
    get_auth_unit_of_work,
    get_password_hasher,
    require_permission,
)

_PASSWORD = "correct horse"  # noqa: S105

# The logins are the names of the roles; `nobody` has no role at all.
_ROLES = {"viewer": ["machines.read"], "technologist": ["machines.read", "machines.write"], "admin": ["*"]}


@pytest.fixture
def storage() -> MemoryAuthStorage:
    """A user for each role, and one without any."""
    hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    storage = MemoryAuthStorage()
    for name, permissions in _ROLES.items():
        storage.add_role(name, permissions)
    for login in (*_ROLES, "nobody"):
        user = User.create(login, hasher.hash(_PASSWORD))
        storage.committed.users[user.id] = user
        if login in _ROLES:
            storage.committed.user_roles.add((user.id, login))
    return storage


@pytest.fixture
def client(storage: MemoryAuthStorage) -> TestClient:
    """The application with two made-up endpoints, one for reading and one for writing."""
    app = create_app(Settings())
    app.dependency_overrides[get_auth_unit_of_work] = storage.unit_of_work
    app.dependency_overrides[get_password_hasher] = lambda: PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)

    @app.get("/api/_machines")
    async def read(current: Annotated[CurrentUser, Depends(require_permission("machines.read"))]) -> str:
        return current.user.login

    @app.post("/api/_machines")
    async def write(current: Annotated[CurrentUser, Depends(require_permission("machines.write"))]) -> str:
        return current.user.login

    return TestClient(app, base_url="https://testserver")


def _sign_in(client: TestClient, login: str) -> dict[str, str]:
    """Sign in and return the header that a request that changes something must carry."""
    response = client.post("/api/auth/login", json={"login": login, "password": _PASSWORD})
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["data"]["csrf_token"]}


@pytest.mark.parametrize(
    ("login", "read_status", "write_status"),
    [("nobody", 403, 403), ("viewer", 200, 403), ("technologist", 200, 200), ("admin", 200, 200)],
)
def test_the_permission_matrix(client: TestClient, login: str, read_status: int, write_status: int) -> None:
    """Each role gets into exactly the endpoints its permissions allow."""
    csrf = _sign_in(client, login)

    assert client.get("/api/_machines").status_code == read_status, f"reading as {login}"
    assert client.post("/api/_machines", headers=csrf).status_code == write_status, f"writing as {login}"


def test_the_refusal_names_the_missing_permission(client: TestClient) -> None:
    """The user can tell his administrator what exactly he lacks."""
    csrf = _sign_in(client, "viewer")

    response = client.post("/api/_machines", headers=csrf)

    assert response.json()["code"] == "PERMISSION_DENIED", response.text
    assert "machines.write" in response.json()["message"], "the message must name the permission"


def test_who_is_not_signed_in_is_asked_to_sign_in(client: TestClient) -> None:
    """401 and not 403: the application does not know yet who is asking."""
    assert client.get("/api/_machines").status_code == 401


def test_the_permission_does_not_replace_the_csrf_token(client: TestClient) -> None:
    """Even the administrator is refused without the token."""
    _sign_in(client, "admin")

    response = client.post("/api/_machines")

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "CSRF_TOKEN_INVALID", "the refusal must be about the token"


def test_a_role_works_and_stops_working_without_a_new_sign_in(client: TestClient, storage: MemoryAuthStorage) -> None:
    """A role given or taken away changes the very next request of a user who is already signed in."""
    _sign_in(client, "nobody")
    user_id: uuid.UUID = next(user.id for user in storage.committed.users.values() if user.login == "nobody")

    storage.committed.user_roles.add((user_id, "viewer"))
    assert client.get("/api/_machines").status_code == 200, "the new role must work at once"

    storage.committed.user_roles.remove((user_id, "viewer"))
    assert client.get("/api/_machines").status_code == 403, "the role that was taken away must stop working at once"


def test_a_badly_written_permission_is_found_when_the_endpoint_is_declared() -> None:
    """The mistake stops the start of the application and does not wait for the first request."""
    with pytest.raises(ValueError, match="must look like"):
        require_permission("machines")
