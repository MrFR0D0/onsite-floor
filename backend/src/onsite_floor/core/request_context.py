"""What is known about the request being served, available to code that never sees the request itself."""

import ipaddress
import logging
import re
import uuid
from contextvars import ContextVar

REQUEST_ID_HEADER = "X-Request-ID"

# What a log line shows when it was written outside a request, for example at startup.
NO_REQUEST_ID = "-"

# An identifier sent by a client or a proxy is accepted only if it looks like one: short and made of plain
# characters. Anything else could break a log line or pose as another one.
_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

# Set by the middleware at the start of a request. Each request is served in its own task with its own copy of
# the context, so values of different requests never mix.
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

# The address the request came from, set in the same way. `None` outside a request, for example in a command.
client_ip_var: ContextVar[str | None] = ContextVar("client_ip", default=None)


def new_request_id() -> str:
    """Create an identifier for a request that arrived without a usable one."""
    return uuid.uuid4().hex


def accept_request_id(candidate: str | None) -> str:
    """Return `candidate` if it is a safe identifier, otherwise a freshly generated one.

    Args:
        candidate: The value of the `X-Request-ID` header, or `None` when the header is absent.

    Returns:
        An identifier that is safe to put into logs and into a response header.
    """
    if candidate is not None and _SAFE_REQUEST_ID.fullmatch(candidate):
        return candidate
    return new_request_id()


def accept_client_ip(host: str | None) -> str | None:
    """Return the address of the client if it is an IP address, otherwise `None`.

    The server may give a name or nothing instead of an address (a Unix socket, the test client).
    """
    try:
        address = ipaddress.ip_address(host or "")
    except ValueError:
        return None
    # An IPv6 address may end with the name of a network interface (`fe80::1%en0`), which PostgreSQL does not accept.
    return str(address).partition("%")[0]


class RequestIdFilter(logging.Filter):
    """Put the identifier of the current request on every log record, so that formatters can show it."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Attach `request_id` to the record.

        Args:
            record: The record about to be handled.

        Returns:
            Always `True`: the filter only enriches records, it never drops them.
        """
        record.request_id = request_id_var.get() or NO_REQUEST_ID
        return True
