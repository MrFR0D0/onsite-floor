"""Tests of the `auth` endpoints, from the request to the cookie, on a memory storage (no database)."""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from onsite_floor.app import create_app
from onsite_floor.core.settings import Settings
from onsite_floor.features.auth.data.memory import MemoryAuthStorage
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.tokens import csrf_token_for, hash_token
from onsite_floor.features.auth.domain.user import User
from onsite_floor.features.auth.presentation.dependencies import (
    CurrentUserDep,
    get_auth_unit_of_work,
    get_clock,
    get_password_hasher,
)

_PASSWORD = "correct horse"  # noqa: S105


class Clock:
    """A clock that stands still until the test moves it."""

    def __init__(self) -> None:
        """Start at the real time, then stand still."""
        self.moment = datetime.now(UTC)

    def __call__(self) -> datetime:
        """The current moment of the test."""
        return self.moment


@dataclasses.dataclass
class World:
    """Everything a test needs: the application, its client, the storage behind it and the clock."""

    app: FastAPI
    client: TestClient
    storage: MemoryAuthStorage
    clock: Clock


def _make_world(*, cookie_secure: bool = True) -> World:
    """An application whose storage, hasher and clock are replaced by fast ones that the test controls."""
    hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    storage = MemoryAuthStorage()
    storage.committed.users.update(
        {
            user.id: user
            for user in (
                User.create("anna", hasher.hash(_PASSWORD)),
                dataclasses.replace(User.create("off", hasher.hash(_PASSWORD)), is_active=False),
            )
        }
    )
    clock = Clock()
    app = create_app(Settings(cookie_secure=cookie_secure))
    app.dependency_overrides[get_auth_unit_of_work] = storage.unit_of_work
    app.dependency_overrides[get_password_hasher] = lambda: hasher
    app.dependency_overrides[get_clock] = lambda: clock
    # Secure cookies are kept and sent back by the client only for an https address.
    scheme = "https" if cookie_secure else "http"
    return World(app, TestClient(app, base_url=f"{scheme}://testserver"), storage, clock)


@pytest.fixture
def world() -> World:
    """The application in its default, secure mode."""
    return _make_world()


def _sign_in(world: World, login: str = "anna", password: str = _PASSWORD) -> dict[str, str]:
    """Sign in through the API; the client keeps the cookie. Returns the header that the page must send back."""
    response = world.client.post("/api/auth/login", json={"login": login, "password": password})
    assert response.status_code == 200, f"sign-in must succeed, got {response.status_code}: {response.text}"
    return {"X-CSRF-Token": response.json()["data"]["csrf_token"]}


def test_signing_in_returns_the_user_and_sets_a_safe_cookie(world: World) -> None:
    """The answer is the user, without a trace of his password, and the cookie carries every protective flag."""
    response = world.client.post("/api/auth/login", json={"login": "Anna ", "password": _PASSWORD})

    assert response.status_code == 200, response.text
    assert response.json()["data"]["login"] == "anna", "the user must be returned, with the login as it is stored"
    fields = {"id", "login", "csrf_token", "must_change_password"}
    assert set(response.json()["data"]) == fields, "nothing else may be in the answer, above all the password hash"
    cookie = response.headers["set-cookie"].lower()
    for flag in ("__host-session=", "httponly", "secure", "samesite=lax", "path=/", f"max-age={12 * 3600}"):
        assert flag in cookie, f"the cookie must have {flag!r}: {cookie}"
    assert "domain" not in cookie, "a `__Host-` cookie must not name a domain"
    assert response.headers["cache-control"] == "no-store", "the answer must not be cached"


def test_only_the_hash_of_the_token_is_stored(world: World) -> None:
    """What the browser holds is the token; the storage holds what cannot be turned back into it."""
    _sign_in(world)

    token = world.client.cookies["__Host-session"]
    (stored,) = world.storage.committed.sessions.values()

    assert stored.token_hash == hash_token(token), "the storage must hold the hash of the cookie's token"
    assert token != stored.token_hash, "the token itself must not be stored"


@pytest.mark.parametrize(
    ("login", "password"),
    [("anna", "wrong password"), ("nobody", _PASSWORD), ("off", _PASSWORD)],
    ids=["wrong password", "unknown login", "switched off user"],
)
def test_every_refusal_to_sign_in_looks_the_same_and_sets_no_cookie(world: World, login: str, password: str) -> None:
    """A wrong password, an unknown login and a switched off user get the same answer, and no session."""
    response = world.client.post("/api/auth/login", json={"login": login, "password": password})

    assert response.status_code == 401, response.text
    assert response.json()["code"] == "INVALID_CREDENTIALS", "the code must be the same for every reason"
    assert response.json()["message"] == "Invalid login or password", "the message must be the same too"
    assert "set-cookie" not in response.headers, "a refusal must not set a cookie"
    assert world.storage.committed.sessions == {}, "a refusal must not create a session"


@pytest.mark.parametrize(
    "body",
    [
        {"login": "anna"},
        {"login": "", "password": _PASSWORD},
        {"login": "anna", "password": ""},
        {"login": "a" * 65, "password": _PASSWORD},
        {"login": "anna", "password": "p" * 1025},
        {"login": "anna", "password": _PASSWORD, "role": "admin"},
        {"login": "an\x00na", "password": _PASSWORD},
    ],
    ids=[
        "no password",
        "empty login",
        "empty password",
        "login too long",
        "password too long",
        "extra field",
        "zero byte in the login",
    ],
)
def test_a_malformed_sign_in_is_refused_before_anything_is_checked(world: World, body: dict[str, str]) -> None:
    """A request of the wrong shape never reaches the password check, so it cannot make the server work for nothing."""
    response = world.client.post("/api/auth/login", json=body)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "REQUEST_INVALID", "the usual error of an invalid request must be given"


def test_me_tells_who_is_signed_in(world: World) -> None:
    """With the cookie from signing in, the user is known."""
    _sign_in(world)

    response = world.client.get("/api/auth/me")

    assert response.status_code == 200, response.text
    assert response.json()["data"]["login"] == "anna", "me must return the user of the cookie"
    assert response.headers["cache-control"] == "no-store", "the answer must not be cached"


def test_me_without_a_cookie_or_with_a_wrong_one_asks_to_sign_in(world: World) -> None:
    """No cookie, and a made-up cookie, give the same answer."""
    no_cookie = world.client.get("/api/auth/me")
    world.client.cookies.set("__Host-session", "not-a-real-token")
    wrong_cookie = world.client.get("/api/auth/me")

    for response in (no_cookie, wrong_cookie):
        assert response.status_code == 401, response.text
        assert response.json()["code"] == "AUTHENTICATION_REQUIRED", "the user must be asked to sign in"


def test_a_session_ends_after_the_idle_timeout(world: World) -> None:
    """Two hours of silence, and the cookie is of no use; signing in again works."""
    _sign_in(world)
    world.clock.moment += timedelta(hours=2)

    assert world.client.get("/api/auth/me").status_code == 401, "an idle session must be over"

    _sign_in(world)
    assert world.client.get("/api/auth/me").status_code == 200, "a new sign-in must give a working session"


def test_signing_out_ends_the_session_and_removes_the_cookie(world: World) -> None:
    """The session is gone from the storage, the browser is told to drop the cookie, and `me` says "sign in"."""
    csrf = _sign_in(world)
    token = world.client.cookies["__Host-session"]

    response = world.client.post("/api/auth/logout", headers=csrf)

    assert response.status_code == 204, response.text
    assert response.content == b"", "a 204 answer has no body"
    assert "max-age=0" in response.headers["set-cookie"].lower(), "the cookie must be removed"
    assert world.storage.committed.sessions == {}, "the session must be deleted from the storage"
    world.client.cookies.set("__Host-session", token)  # a thief who kept the token gains nothing
    assert world.client.get("/api/auth/me").status_code == 401, "the old token must not work any more"


def test_signing_out_when_not_signed_in_is_not_an_error(world: World) -> None:
    """The same request twice, or without a cookie, gives the same quiet answer."""
    assert world.client.post("/api/auth/logout").status_code == 204, "signing out without a cookie must be fine"


def test_without_secure_cookies_the_name_and_the_flags_change() -> None:
    """For a network without TLS the cookie is named `session` and has no `Secure` flag."""
    world = _make_world(cookie_secure=False)

    response = world.client.post("/api/auth/login", json={"login": "anna", "password": _PASSWORD})

    cookie = response.headers["set-cookie"].lower()
    assert cookie.startswith("session="), f"the cookie must be named `session`: {cookie}"
    assert "secure" not in cookie, "the cookie must not be `Secure`"
    assert "httponly" in cookie, "HttpOnly must stay on in every mode"
    assert world.client.get("/api/auth/me").status_code == 200, "the cookie must work over plain HTTP"


@pytest.mark.usefixtures("restore_logging")
def test_a_warning_is_logged_at_startup_when_secure_cookies_are_off(capsys: pytest.CaptureFixture[str]) -> None:
    """An administrator who turns the protection off is told, in the log, what that means."""
    with TestClient(create_app(Settings(cookie_secure=False, log_format="text"))):
        pass

    assert "COOKIE_SECURE is off" in capsys.readouterr().err, "the warning must be in the log"


@pytest.mark.usefixtures("restore_logging")
def test_no_warning_is_logged_when_secure_cookies_are_on(capsys: pytest.CaptureFixture[str]) -> None:
    """The default mode is quiet."""
    with TestClient(create_app(Settings(cookie_secure=True, log_format="text"))):
        pass

    assert "COOKIE_SECURE" not in capsys.readouterr().err, "the default mode must not warn"


def test_signing_in_and_asking_who_is_signed_in_both_hand_over_the_csrf_token(world: World) -> None:
    """The page gets the token with the sign-in, and again from `me` after it was reloaded."""
    login = world.client.post("/api/auth/login", json={"login": "anna", "password": _PASSWORD})
    token = world.client.cookies["__Host-session"]

    me = world.client.get("/api/auth/me")

    expected = csrf_token_for(token)
    assert login.json()["data"]["csrf_token"] == expected, "the sign-in must hand over the token of the session"
    assert me.json()["data"]["csrf_token"] == expected, "`me` must hand over the same token"
    assert token not in login.text, "the session token itself must never be in the body"
    assert hash_token(token) not in login.text, "nor its stored hash"


def test_a_request_that_changes_something_needs_the_csrf_token(world: World) -> None:
    """With the cookie but without the header, or with a wrong one, signing out is refused and nothing happens."""
    csrf = _sign_in(world)

    missing = world.client.post("/api/auth/logout")
    wrong = world.client.post("/api/auth/logout", headers={"X-CSRF-Token": "0" * 64})
    empty = world.client.post("/api/auth/logout", headers={"X-CSRF-Token": ""})

    for refused in (missing, wrong, empty):
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == "CSRF_TOKEN_INVALID", "the refusal must name the reason"
    assert len(world.storage.committed.sessions) == 1, "a refused request must not end the session"
    assert world.client.post("/api/auth/logout", headers=csrf).status_code == 204, "the right token must work"


def test_the_csrf_token_of_another_session_is_refused(world: World) -> None:
    """A token that belongs to somebody else's session proves nothing about this request."""
    other = _make_world()
    other_csrf = _sign_in(other)
    _sign_in(world)

    response = world.client.post("/api/auth/logout", headers=other_csrf)

    assert response.status_code == 403, "the token of another session must be refused"


def test_requests_that_only_read_do_not_need_the_csrf_token(world: World) -> None:
    """`me` works with the cookie alone, as it must for a page that has just been loaded."""
    _sign_in(world)

    assert world.client.get("/api/auth/me").status_code == 200, "reading must not need the token"


def test_signing_out_without_a_session_does_not_need_the_csrf_token(world: World) -> None:
    """With no cookie there is nothing to protect, and the answer is the same quiet one."""
    assert world.client.post("/api/auth/logout").status_code == 204, "no session, no token needed"


def test_any_endpoint_of_any_feature_gets_the_csrf_check_with_the_signed_in_user(world: World) -> None:
    """An endpoint that asks for `CurrentUserDep` is protected without a line of its own: here is a made-up one."""

    @world.app.post("/api/_probe")
    async def probe(current: CurrentUserDep) -> dict[str, str]:
        return {"login": current.user.login}

    assert world.client.post("/api/_probe").status_code == 401, "not signed in: asked to sign in, not refused as CSRF"
    csrf = _sign_in(world)
    assert world.client.post("/api/_probe").status_code == 403, "signed in but without the token: refused"
    response = world.client.post("/api/_probe", headers=csrf)
    assert response.status_code == 200, response.text
    assert response.json() == {"login": "anna"}, "with the token the endpoint must see who is calling"


def test_too_many_wrong_passwords_make_the_next_attempt_wait(world: World) -> None:
    """Five mistakes, then 429 with the time to wait, even for the right password; after the pause it works."""
    wrong = {"login": "anna", "password": "guess"}
    right = {"login": "anna", "password": _PASSWORD}
    for _ in range(5):
        assert world.client.post("/api/auth/login", json=wrong).status_code == 401
    world.clock.moment += timedelta(seconds=9.5)

    refused = world.client.post("/api/auth/login", json=right)

    assert refused.status_code == 429, refused.text
    assert refused.json()["code"] == "TOO_MANY_FAILED_LOGINS"
    assert refused.headers["retry-after"] == "21", "20.5 seconds are left, rounded up to whole ones"
    assert "set-cookie" not in refused.headers, "a refusal must not set a cookie"
    world.clock.moment += timedelta(seconds=21)
    assert world.client.post("/api/auth/login", json=right).status_code == 200, "after the pause the user gets in"


def test_the_pause_does_not_touch_who_is_already_signed_in(world: World) -> None:
    """Mistakes made on purpose under Anna's login do not stop her work."""
    _sign_in(world)
    stranger = TestClient(world.app, base_url="https://testserver")
    for _ in range(6):
        refused = stranger.post("/api/auth/login", json={"login": "anna", "password": "guess"})
    assert refused.status_code == 429, "the login must be paused"

    assert world.client.get("/api/auth/me").status_code == 200, "her session must go on working"


def test_the_number_of_attempts_comes_from_the_settings(world: World) -> None:
    """With the limit of one, the second attempt already waits."""
    world.app.state.settings = Settings(login_attempts_before_pause=1)
    wrong = {"login": "anna", "password": "guess"}

    assert [world.client.post("/api/auth/login", json=wrong).status_code for _ in range(2)] == [401, 429]


def test_the_documentation_offers_a_place_for_the_csrf_token(world: World) -> None:
    """Without it the page /docs could not send the header, and only reading would work there."""
    schema = world.client.get("/openapi.json").json()

    (name, scheme), *others = schema["components"]["securitySchemes"].items()
    assert not others
    assert (scheme["in"], scheme["name"]) == ("header", "X-CSRF-Token")
    for path in ("/api/auth/logout", "/api/auth/change-password"):
        assert schema["paths"][path]["post"]["security"] == [{name: []}], path
