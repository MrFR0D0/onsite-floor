"""Tests for the request identifier and for the log filter that shows it."""

import logging
import re

import pytest

from onsite_floor.core.request_context import (
    NO_REQUEST_ID,
    RequestIdFilter,
    accept_client_ip,
    accept_request_id,
    new_request_id,
    request_id_var,
)

GENERATED_ID = re.compile(r"[0-9a-f]{32}")


def make_record() -> logging.LogRecord:
    """A log record like the ones loggers create."""
    return logging.LogRecord("demo", logging.INFO, __file__, 1, "message", None, None)


def test_generated_id_is_32_hex_characters_and_unique() -> None:
    """A generated identifier is a UUID without dashes, and two of them never coincide."""
    first, second = new_request_id(), new_request_id()

    assert GENERATED_ID.fullmatch(first), first
    assert first != second


@pytest.mark.parametrize("candidate", ["abc123", "trace-1.a_b", "X", "a" * 64, "0123456789abcdef0123456789abcdef"])
def test_safe_incoming_id_is_kept(candidate: str) -> None:
    """Short values made of letters, digits and `. _ -` are taken over as they are."""
    assert accept_request_id(candidate) == candidate


@pytest.mark.parametrize(
    "candidate",
    [None, "", "a" * 65, "has space", "line\nbreak", 'quote"', "<script>", "юникод", "semi;colon"],
    ids=["missing", "empty", "too-long", "space", "newline", "quote", "tag", "non-ascii", "semicolon"],
)
def test_unsafe_incoming_id_is_replaced_with_a_generated_one(candidate: str | None) -> None:
    """Anything that could break a log line or pose as another one is not trusted."""
    accepted = accept_request_id(candidate)

    assert accepted != candidate
    assert GENERATED_ID.fullmatch(accepted), f"a replacement must be a generated identifier, got {accepted!r}"


def test_filter_puts_the_current_id_on_the_record() -> None:
    """Inside a request the record carries the identifier of that request."""
    record = make_record()

    token = request_id_var.set("req-1")
    try:
        passed = RequestIdFilter().filter(record)
    finally:
        request_id_var.reset(token)

    assert passed is True, "the filter only enriches records and must never drop them"
    assert vars(record)["request_id"] == "req-1"


def test_filter_marks_records_written_outside_a_request() -> None:
    """Startup and shutdown lines have no request, which the log shows with a dash."""
    record = make_record()

    RequestIdFilter().filter(record)

    assert vars(record)["request_id"] == NO_REQUEST_ID


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("192.168.1.15", "192.168.1.15"),
        ("::1", "::1"),
        ("fe80::1%en0", "fe80::1"),
        ("testclient", None),
        ("", None),
        (None, None),
    ],
)
def test_only_an_ip_address_is_accepted_as_the_address_of_the_client(host: str | None, expected: str | None) -> None:
    """The value goes into a column that holds nothing but addresses, so a name must not get there."""
    assert accept_client_ip(host) == expected
