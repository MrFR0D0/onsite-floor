"""Tests for the health endpoints: `/api/health` (is the process alive) and `/api/health/ready` (can it work)."""

import asyncio
import logging
import socket
import struct
import threading
from collections.abc import AsyncIterator, Callable, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import onsite_floor.app as app_module
from onsite_floor.app import create_app
from onsite_floor.core.database import get_session
from onsite_floor.core.settings import Settings

# Nothing listens on this port, so a connection attempt is refused at once.
UNREACHABLE = Settings(database_url="postgresql+asyncpg://nobody:hunter2-secret@127.0.0.1:1/nothing")  # type: ignore[arg-type]

ACCESS_LOGGER = "onsite_floor.access"

# Starting the application configures logging for the whole process, so every test here undoes it.
pytestmark = pytest.mark.usefixtures("restore_logging")


_SSL_REQUEST_CODE = 80877103  # the first message of a client that wants to encrypt the connection


def _read_exactly(connection: socket.socket, size: int) -> bytes:
    """Read exactly `size` bytes from the connection."""
    return connection.recv(size, socket.MSG_WAITALL)


def _pretend_to_be_postgres(listener: socket.socket) -> None:
    """Accept one connection and answer it the way PostgreSQL answers a wrong password."""
    connection, _ = listener.accept()
    with connection:
        length, code = struct.unpack("!II", _read_exactly(connection, 8))
        if code == _SSL_REQUEST_CODE:
            connection.sendall(b"N")  # "no encryption here"; the client then sends its real first message
            length, _code = struct.unpack("!II", _read_exactly(connection, 8))
        _read_exactly(connection, length - 8)
        fields = b"SFATAL\0VFATAL\0C28P01\0Mpassword authentication failed for user secret-user\0\0"
        connection.sendall(b"E" + struct.pack("!I", len(fields) + 4) + fields)  # an ErrorResponse message


@pytest.fixture
def port_rejecting_the_password() -> Iterator[int]:
    """A local port where something answers like PostgreSQL with a wrong password (no real database needed)."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = threading.Thread(target=_pretend_to_be_postgres, args=(listener,), daemon=True)
        thread.start()
        yield listener.getsockname()[1]
        thread.join(timeout=5)


class FakeSession:
    """Stands in for `AsyncSession`: runs the given behaviour instead of talking to a database."""

    def __init__(self, behaviour: Callable[[], object]) -> None:
        self._behaviour = behaviour

    async def execute(self, _statement: object) -> None:
        """Run the behaviour; it may raise or wait."""
        result = self._behaviour()
        if asyncio.iscoroutine(result):
            await result


def app_with_session(behaviour: Callable[[], object]) -> FastAPI:
    """An application whose requests receive a fake session that behaves as told."""
    app = create_app(Settings(fastapi_debug_mode=False))

    async def fake_get_session() -> AsyncIterator[FakeSession]:
        yield FakeSession(behaviour)

    app.dependency_overrides[get_session] = fake_get_session
    return app


def test_health_returns_ok(client: TestClient) -> None:
    """The health check answers 200 with a fixed `{"status": "ok"}` payload.

    Monitoring tools and Docker use this endpoint to learn that the service is alive.
    """
    response = client.get("/api/health")

    assert response.status_code == 200, "Health endpoint must answer with HTTP 200"
    assert response.json() == {"status": "ok"}, "Health check must report the service as ok"


def test_ready_returns_ok_when_the_database_answers() -> None:
    """When the trivial query succeeds, the service reports that it is ready."""
    client = TestClient(app_with_session(lambda: None))

    response = client.get("/api/health/ready")

    assert response.status_code == 200, "a working database must give HTTP 200"
    assert response.json() == {"status": "ok"}, "readiness must report the service as ok"


def test_ready_answers_503_in_the_error_format_when_the_database_is_down() -> None:
    """A really unreachable database (connection refused) gives the uniform error, not a crash."""
    with TestClient(create_app(UNREACHABLE)) as client:
        response = client.get("/api/health/ready")

    assert response.status_code == 503, "an unreachable database must give HTTP 503"
    assert response.json() == {"message": "Database is unavailable", "code": "DATABASE_UNAVAILABLE"}, (
        "the answer must use the uniform error format"
    )


def test_ready_hides_connection_details_from_the_client_and_the_log(capsys: pytest.CaptureFixture[str]) -> None:
    """Neither the password nor the address of the database may leak through the answer or the log.

    Starting the application replaces the log handlers, so the log is read from the standard error stream.
    """
    settings = Settings(database_url=UNREACHABLE.database_url, log_level="DEBUG", log_format="text")
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/health/ready")

    log = capsys.readouterr().err
    everything = response.text + log
    assert "hunter2-secret" not in everything, "the password must not leak"
    assert "127.0.0.1" not in everything, "the database address must not leak"
    assert "readiness check failed: ConnectionRefusedError" in log, "the kind of failure must be logged"


def test_ready_answers_503_when_the_database_rejects_the_login(port_rejecting_the_password: int) -> None:
    """An error reported by the database itself (a wrong password) is also 'not ready'.

    The driver talks to a small stand-in that answers like PostgreSQL does, so the error is a real one.
    """
    url = f"postgresql+asyncpg://secret-user:hunter2-secret@127.0.0.1:{port_rejecting_the_password}/nothing"
    with TestClient(create_app(Settings(database_url=url))) as client:  # type: ignore[arg-type]
        response = client.get("/api/health/ready")

    assert response.status_code == 503, "a rejected login must give HTTP 503"
    assert response.json() == {"message": "Database is unavailable", "code": "DATABASE_UNAVAILABLE"}
    assert "password authentication failed" not in response.text, "the database's own message must not reach the client"


def test_ready_does_not_wait_for_a_database_that_never_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    """A database that accepts the connection but never replies must not hold the probe for a minute."""
    monkeypatch.setattr(app_module, "_READINESS_TIMEOUT_SECONDS", 0.05)

    response = TestClient(app_with_session(lambda: asyncio.sleep(60))).get("/api/health/ready")

    assert response.status_code == 503, "a silent database must give HTTP 503 after the time limit"
    assert response.json()["code"] == "DATABASE_UNAVAILABLE"


def test_liveness_does_not_depend_on_the_database() -> None:
    """`/api/health` stays 200 while the database is down, so a healthy process is not restarted."""
    with TestClient(create_app(UNREACHABLE)) as client:
        assert client.get("/api/health").status_code == 200, "liveness must not look at the database"


def test_ready_probes_are_logged_at_debug_only(caplog: pytest.LogCaptureFixture) -> None:
    """Readiness probes arrive as often as liveness probes and must not drown the log either."""
    client = TestClient(app_with_session(lambda: None))

    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER)
    client.get("/api/health/ready")
    assert [r for r in caplog.records if r.name == ACCESS_LOGGER] == [], "a probe must not appear at INFO level"

    caplog.set_level(logging.DEBUG, logger=ACCESS_LOGGER)
    client.get("/api/health/ready")
    [record] = [r for r in caplog.records if r.name == ACCESS_LOGGER]
    assert record.levelno == logging.DEBUG, "a probe must be logged at DEBUG"
