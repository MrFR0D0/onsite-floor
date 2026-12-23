"""Tests for the request identifier, the access log and how they behave around errors."""

import asyncio
import json
import logging
import re

import pytest
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from onsite_floor.app import create_app
from onsite_floor.core.exceptions import ObjectNotFoundException
from onsite_floor.core.logging import configure_logging
from onsite_floor.core.middleware import RequestContextMiddleware
from onsite_floor.core.request_context import REQUEST_ID_HEADER, client_ip_var, request_id_var
from onsite_floor.core.settings import Settings

GENERATED_ID = re.compile(r"[0-9a-f]{32}")
ACCESS_LOGGER = "onsite_floor.access"


def make_client(*, access_log: bool = True) -> TestClient:
    """Build a client for an application that has a few extra routes to provoke different answers."""
    app = create_app(Settings(fastapi_debug_mode=False, access_log=access_log))

    @app.get("/ping")
    async def ping() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/whoami")
    async def whoami() -> dict[str, str | None]:
        return {"request_id": request_id_var.get()}

    @app.get("/address")
    async def address() -> dict[str, str | None]:
        return {"client_ip": client_ip_var.get()}

    @app.get("/missing")
    async def missing() -> None:
        raise ObjectNotFoundException("Nothing here", "NOTHING_HERE")

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("internal secret")

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def client() -> TestClient:
    """A client for an application with the access log on."""
    return make_client()


def access_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """The access-log records captured so far."""
    return [record for record in caplog.records if record.name == ACCESS_LOGGER]


def test_response_carries_a_generated_request_id(client: TestClient) -> None:
    """A request that came without an identifier gets a fresh one, returned in the response header."""
    response = client.get("/ping")

    assert GENERATED_ID.fullmatch(response.headers[REQUEST_ID_HEADER])


def test_every_request_gets_its_own_id(client: TestClient) -> None:
    """Two requests must never share an identifier, otherwise their log lines could not be told apart."""
    first = client.get("/ping").headers[REQUEST_ID_HEADER]
    second = client.get("/ping").headers[REQUEST_ID_HEADER]

    assert first != second


def test_safe_id_from_the_client_is_kept(client: TestClient) -> None:
    """An identifier set by a proxy or a frontend is taken over, so one id can be searched in all logs."""
    response = client.get("/ping", headers={REQUEST_ID_HEADER: "trace-1.a"})

    assert response.headers[REQUEST_ID_HEADER] == "trace-1.a"


def test_unsafe_id_from_the_client_is_replaced(client: TestClient) -> None:
    """A value that could break a log line is not echoed back; a generated one is used instead."""
    response = client.get("/ping", headers={REQUEST_ID_HEADER: "bad id with spaces"})

    assert GENERATED_ID.fullmatch(response.headers[REQUEST_ID_HEADER])


@pytest.mark.parametrize("sent", [None, "abc-1"], ids=["generated", "from-client"])
def test_endpoint_code_sees_the_same_id(client: TestClient, sent: str | None) -> None:
    """Code deep inside a request can read the identifier without receiving the request object."""
    headers = {REQUEST_ID_HEADER: sent} if sent else {}

    response = client.get("/whoami", headers=headers)

    assert response.json() == {"request_id": response.headers[REQUEST_ID_HEADER]}


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [("GET", "/missing", 404), ("GET", "/no-such-route", 404), ("POST", "/ping", 405), ("GET", "/boom", 500)],
    ids=["domain-error", "unknown-route", "wrong-method", "unexpected-error"],
)
def test_error_answers_carry_the_request_id_too(client: TestClient, method: str, path: str, status: int) -> None:
    """The identifier matters most when something went wrong: the user can quote it to find the log lines."""
    response = client.request(method, path)

    assert response.status_code == status
    assert GENERATED_ID.fullmatch(response.headers[REQUEST_ID_HEADER])


def test_unexpected_error_answer_keeps_the_id_the_request_came_with(client: TestClient) -> None:
    """The 500 answer is produced outside the middleware, so it must take the identifier from the request."""
    response = client.get("/boom", headers={REQUEST_ID_HEADER: "boom-1"})

    assert response.status_code == 500
    assert response.headers[REQUEST_ID_HEADER] == "boom-1"
    assert "internal secret" not in response.text, "the text of the error must not reach the client"


def test_access_log_has_one_line_per_request(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    """A finished request is written once, with method, path, status and the time it took."""
    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER)

    client.get("/ping")

    [record] = access_records(caplog)
    assert re.fullmatch(r"GET /ping 200 \d+\.\d ms", record.getMessage()), record.getMessage()
    fields = vars(record)
    assert (fields["method"], fields["path"], fields["status"]) == ("GET", "/ping", 200)
    assert fields["duration_ms"] >= 0


def test_failed_request_is_logged_with_status_500(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    """A request that ended in an unhandled error is still logged, as the failure it was."""
    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER)

    client.get("/boom")

    [record] = access_records(caplog)
    assert vars(record)["status"] == 500


def test_query_string_is_not_logged(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    """Query strings often carry tokens and personal data, so only the path is written."""
    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER)

    client.get("/ping", params={"token": "secret-value"})

    assert "secret-value" not in caplog.text
    assert vars(access_records(caplog)[0])["path"] == "/ping"


def test_path_with_a_line_break_stays_on_one_line(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    """A decoded path may contain a line break; written as is, it would fake a second log line."""
    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER)

    client.get("/a%0AERROR%20fake")

    [record] = access_records(caplog)
    assert "\n" not in record.getMessage()
    assert "%0A" in record.getMessage()


def test_health_probes_are_logged_at_debug_only(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    """Probes by Docker or Kubernetes come every few seconds and would drown the log at INFO."""
    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER)
    client.get("/api/health")
    assert access_records(caplog) == [], "a health probe must not appear at INFO level"

    caplog.set_level(logging.DEBUG, logger=ACCESS_LOGGER)
    client.get("/api/health")

    [record] = access_records(caplog)
    assert record.levelno == logging.DEBUG
    assert vars(record)["path"] == "/api/health"


def test_access_log_can_be_switched_off(caplog: pytest.LogCaptureFixture) -> None:
    """With `access_log=False` nothing is written, but the identifier still works."""
    caplog.set_level(logging.DEBUG, logger=ACCESS_LOGGER)

    response = make_client(access_log=False).get("/ping")

    assert access_records(caplog) == []
    assert GENERATED_ID.fullmatch(response.headers[REQUEST_ID_HEADER])


@pytest.mark.usefixtures("restore_logging")
def test_log_lines_and_response_header_carry_the_same_id(capsys: pytest.CaptureFixture[str]) -> None:
    """All lines a request writes share its identifier, so they can be found with the one from the response."""
    configure_logging(Settings(log_format="json", log_level="INFO"))

    response = make_client().get("/missing")

    everything = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line]
    # The HTTP client of the test writes its own lines too; they belong to no request and are not our concern.
    payloads = [payload for payload in everything if payload["logger"].startswith("onsite_floor")]
    assert {payload["logger"] for payload in payloads} == {"onsite_floor.core.http_errors", ACCESS_LOGGER}
    assert {payload["request_id"] for payload in payloads} == {response.headers[REQUEST_ID_HEADER]}


def test_other_kinds_of_connection_pass_through_untouched() -> None:
    """Only HTTP requests get an identifier; the lifespan connection of the server is left alone."""
    seen: list[Scope] = []

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(scope)

    async def receive() -> Message:
        return {"type": "lifespan.startup"}

    async def send(message: Message) -> None:
        raise AssertionError(f"nothing must be sent, got {message}")

    scope: Scope = {"type": "lifespan"}
    asyncio.run(RequestContextMiddleware(inner)(scope, receive, send))

    assert seen == [scope]
    assert "state" not in scope, "a non-HTTP scope must not be modified"


def test_id_survives_an_unhandled_error_so_the_servers_own_log_line_carries_it() -> None:
    """The identifier is not reset when the application fails.

    The server writes its traceback after the middleware has let the error pass, in the same task. A tidy-looking
    reset in the middleware would silently remove the identifier from that most important log line.
    """

    async def failing_app(scope: Scope, receive: Receive, send: Send) -> None:
        raise RuntimeError("boom")

    async def receive() -> Message:
        return {"type": "http.request"}

    async def send(message: Message) -> None:
        return None

    scope: Scope = {"type": "http", "method": "GET", "path": "/x", "headers": [(b"x-request-id", b"keep-me")]}

    async def run() -> str | None:
        with pytest.raises(RuntimeError):
            await RequestContextMiddleware(failing_app, access_log=False)(scope, receive, send)
        return request_id_var.get()

    assert asyncio.run(run()) == "keep-me"


@pytest.mark.usefixtures("restore_logging")
def test_application_still_starts_and_stops_with_the_middleware() -> None:
    """The server's startup and shutdown run through the same middleware stack and must keep working."""
    app = create_app(Settings(fastapi_debug_mode=False))

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200


@pytest.mark.parametrize(("host", "expected"), [("192.168.1.15", "192.168.1.15"), ("testclient", None)])
def test_endpoint_code_sees_the_address_of_the_client(client: TestClient, host: str, expected: str | None) -> None:
    """The audit log reads it there; something that is not an address is not passed on."""
    caller = TestClient(client.app, client=(host, 50000))

    assert caller.get("/address").json() == {"client_ip": expected}
