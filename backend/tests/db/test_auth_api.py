"""One walk through the `auth` endpoints on a real PostgreSQL, with nothing replaced except the speed of hashing.

The tests in `tests/api` replace the storage with a memory one, so they cannot show that the real unit of work is
wired to the application's database, and that the tables and the code agree. This test shows it.
"""

import asyncio

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from onsite_floor.app import create_app
from onsite_floor.core.database import Database
from onsite_floor.core.settings import Settings
from onsite_floor.features.auth.data.postgres import SqlAuthUnitOfWork
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.user import User
from onsite_floor.features.auth.presentation.dependencies import get_password_hasher
from tests.db.helpers import fetch_first_column, truncate_all_tables

pytestmark = pytest.mark.db

_PASSWORD = "correct horse"  # noqa: S105


def _prepare_database_with_one_user(settings: Settings, hasher: PasswordHasher) -> None:
    """Empty the tables and save the user anna."""

    async def prepare() -> None:
        database = Database(settings)
        try:
            await truncate_all_tables(database)
            async with SqlAuthUnitOfWork(database.session_factory) as uow:
                await uow.users.add(User.create("anna", hasher.hash(_PASSWORD)))
                await uow.commit()
        finally:
            await database.dispose()

    asyncio.run(prepare())


@pytest.mark.usefixtures("restore_logging")
def test_signing_in_and_out_works_on_a_real_database(
    migrated_database_settings: Settings, application_settings: Settings
) -> None:
    """Sign in, be recognized, sign out, and see the session appear in the table and disappear from it."""
    hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    _prepare_database_with_one_user(migrated_database_settings, hasher)
    url = migrated_database_settings.database_url.get_secret_value()
    app = create_app(application_settings)
    app.dependency_overrides[get_password_hasher] = lambda: hasher

    # The `with` runs the start of the application, which opens the database pool, as a real server does.
    with TestClient(app, base_url="https://testserver") as client:
        login = client.post("/api/auth/login", json={"login": "anna", "password": _PASSWORD})
        assert login.status_code == 200, login.text
        assert fetch_first_column_sync(url, "SELECT count(*) FROM sessions") == ["1"], "the session must be saved"

        csrf = {"X-CSRF-Token": login.json()["data"]["csrf_token"]}
        me = client.get("/api/auth/me")
        assert me.status_code == 200, me.text
        assert me.json()["data"]["login"] == "anna", "the cookie must lead to the user"

        wrong = client.post("/api/auth/login", json={"login": "anna", "password": "wrong"})
        assert wrong.status_code == 401, "a wrong password must be refused"
        assert fetch_first_column_sync(url, "SELECT count(*) FROM sessions") == ["1"], "a refusal must save nothing"

        assert client.post("/api/auth/logout", headers=csrf).status_code == 204
        assert fetch_first_column_sync(url, "SELECT count(*) FROM sessions") == ["0"], "signing out must delete it"
        assert client.get("/api/auth/me").status_code == 401, "the old cookie must not work any more"


@pytest.mark.usefixtures("restore_logging")
def test_wrong_passwords_are_counted_on_a_real_database(
    migrated_database_settings: Settings, application_settings: Settings
) -> None:
    """The count survives from request to request, stops the sixth attempt, and is removed by a sign-in."""
    hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    _prepare_database_with_one_user(migrated_database_settings, hasher)
    url = migrated_database_settings.database_url.get_secret_value()
    app = create_app(application_settings)
    app.dependency_overrides[get_password_hasher] = lambda: hasher

    with TestClient(app, base_url="https://testserver") as client:

        def try_password(login: str, password: str) -> int:
            return client.post("/api/auth/login", json={"login": login, "password": password}).status_code

        assert try_password("anna", "typo") == 401
        assert fetch_first_column_sync(url, "SELECT failed_count FROM failed_logins") == ["1"], "it must be counted"
        assert try_password("anna", _PASSWORD) == 200
        assert fetch_first_column_sync(url, "SELECT failed_count FROM failed_logins") == [], "it must be forgotten"

        assert [try_password("nobody", "guess") for _ in range(6)] == [401] * 5 + [429]

        actions = fetch_first_column_sync(url, "SELECT action FROM audit_log ORDER BY occurred_at")
        assert actions == ["auth.sign_in_failed", "auth.signed_in"] + ["auth.sign_in_failed"] * 5
        requests = fetch_first_column_sync(url, "SELECT count(DISTINCT request_id) FROM audit_log")
        assert requests == ["7"], "every entry must know the request it came in"


@pytest.mark.usefixtures("restore_logging")
def test_a_password_is_changed_on_a_real_database(
    migrated_database_settings: Settings, application_settings: Settings
) -> None:
    """The new password works, the old one does not, and only the session that made the change is left."""
    hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    _prepare_database_with_one_user(migrated_database_settings, hasher)
    url = migrated_database_settings.database_url.get_secret_value()
    app = create_app(application_settings)
    app.dependency_overrides[get_password_hasher] = lambda: hasher
    new_password = "a brand new password"  # noqa: S105

    with TestClient(app, base_url="https://testserver") as client:

        def sign_in(password: str) -> Response:
            return client.post("/api/auth/login", json={"login": "anna", "password": password})

        sign_in(_PASSWORD)
        csrf = {"X-CSRF-Token": sign_in(_PASSWORD).json()["data"]["csrf_token"]}
        assert fetch_first_column_sync(url, "SELECT count(*) FROM sessions") == ["2"]

        body = {"current_password": _PASSWORD, "new_password": new_password}
        changed = client.post("/api/auth/change-password", json=body, headers=csrf)

        assert changed.status_code == 204, changed.text
        assert fetch_first_column_sync(url, "SELECT count(*) FROM sessions") == ["1"], "the other session must end"
        assert client.get("/api/auth/me").status_code == 200, "this session must go on"
        assert sign_in(_PASSWORD).status_code == 401, "the old password must not work any more"
        assert sign_in(new_password).status_code == 200, "the new password must work"


def fetch_first_column_sync(url: str, query: str) -> list[str]:
    """Run a query from a test that is not asynchronous."""
    return asyncio.run(fetch_first_column(url, query))
