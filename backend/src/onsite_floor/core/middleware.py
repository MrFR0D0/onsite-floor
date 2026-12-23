"""Middleware that gives every request an identifier and writes one access-log line per request.

It is written as a plain ASGI middleware, not on top of Starlette's `BaseHTTPMiddleware`: that helper runs the
application in a separate task, so values set in the context would not reach the code that handles the request.
"""

import logging
import time
from urllib.parse import quote

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from onsite_floor.core.request_context import (
    REQUEST_ID_HEADER,
    accept_client_ip,
    accept_request_id,
    client_ip_var,
    request_id_var,
)

# A logger of its own, not `__name__`: the access log is a separate stream that can be filtered and routed alone.
access_logger = logging.getLogger("onsite_floor.access")

# Probes by Docker or Kubernetes arrive every few seconds; their lines go to DEBUG so that they do not drown the log.
_QUIET_PATHS = frozenset({"/api/health", "/api/health/ready"})


class RequestContextMiddleware:
    """Assign a request identifier, return it in a header and log the request when it is finished."""

    def __init__(self, app: ASGIApp, *, access_log: bool = True) -> None:
        """Wrap an ASGI application.

        Args:
            app: The application to wrap.
            access_log: Whether to write the access-log line. The identifier works either way.
        """
        self.app = app
        self.access_log = access_log

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Serve one connection; only HTTP requests are touched, other kinds (lifespan) pass through."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = accept_request_id(Headers(scope=scope).get(REQUEST_ID_HEADER))
        # The scope travels with the request, so handlers that run outside this middleware (the one that answers
        # an unexpected error) can still find the identifier there.
        scope.setdefault("state", {})["request_id"] = request_id
        # Deliberately not reset afterwards: the context belongs to this request's task, which ends with the
        # request, and a reset would hide the identifier from the server's own log line about an unhandled error.
        request_id_var.set(request_id)
        # Behind a reverse proxy this is the address of the proxy, unless the server is told to trust its headers.
        client = scope.get("client")
        client_ip_var.set(accept_client_ip(client[0] if client else None))

        started = time.perf_counter()
        status_code = 500  # what the client gets if the application fails before it answers

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            if self.access_log:
                self._log(scope, status_code, (time.perf_counter() - started) * 1000)

    @staticmethod
    def _log(scope: Scope, status_code: int, duration_ms: float) -> None:
        """Write the access-log line: method, path (without the query string, which may hold secrets), status, time."""
        method = scope["method"]
        # The decoded path may contain line breaks or control characters; quoting keeps one request on one line.
        path = quote(scope["path"])
        level = logging.DEBUG if scope["path"] in _QUIET_PATHS else logging.INFO
        access_logger.log(
            level,
            "%s %s %d %.1f ms",
            method,
            path,
            status_code,
            duration_ms,
            extra={"method": method, "path": path, "status": status_code, "duration_ms": round(duration_ms, 1)},
        )
