"""Tests for how the database is attached to the application."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from onsite_floor.app import create_app
from onsite_floor.core.database import Database, SessionDep
from onsite_floor.core.settings import Settings

# Starting the application configures logging for the whole process, so every test here undoes it.
pytestmark = pytest.mark.usefixtures("restore_logging")

UNREACHABLE = Settings(database_url="postgresql+asyncpg://nobody:nopass@127.0.0.1:1/nothing")  # type: ignore[arg-type]


def test_application_starts_without_a_reachable_database() -> None:
    """The pool is created at startup but does not connect, so a missing database does not stop the server."""
    app = create_app(UNREACHABLE)

    with TestClient(app) as client:
        assert isinstance(app.state.database, Database), "startup must put the database into app.state"
        assert client.get("/api/health").status_code == 200, "the service must answer while the database is down"


def test_shutdown_closes_the_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    """When the application stops, the pool of connections is closed exactly once."""
    calls: list[str] = []

    async def spy(_self: Database) -> None:
        calls.append("dispose")

    monkeypatch.setattr(Database, "dispose", spy)

    with TestClient(create_app(UNREACHABLE)):
        assert calls == [], "the pool must stay open while the application runs"

    assert calls == ["dispose"], "shutdown must close the pool exactly once"


def _app_with_session_endpoint() -> FastAPI:
    app = create_app(UNREACHABLE)
    # The sessions are kept alive: an `id` is unique only among live objects, and the memory of a session that was
    # freed after its request can be given to the next one, so two requests could report the same `id` by chance.
    seen_sessions: list[AsyncSession] = []

    @app.get("/_session")
    async def session_info(session: SessionDep) -> dict[str, object]:
        seen_sessions.append(session)
        return {"is_session": isinstance(session, AsyncSession), "id": id(session)}

    return app


def test_endpoint_receives_a_session() -> None:
    """A parameter typed `SessionDep` receives an `AsyncSession` without any connection being opened."""
    with TestClient(_app_with_session_endpoint()) as client:
        body = client.get("/_session").json()

    assert body["is_session"] is True, "SessionDep must inject an AsyncSession"


def test_every_request_gets_its_own_session() -> None:
    """Sessions are not shared between requests: a session is one unit of work of one request."""
    with TestClient(_app_with_session_endpoint()) as client:
        first = client.get("/_session").json()["id"]
        second = client.get("/_session").json()["id"]

    assert first != second, "two requests must not share a session"
