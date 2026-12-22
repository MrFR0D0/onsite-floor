"""Small helpers that the whole application uses and that depend on nothing else in it."""

from datetime import UTC, datetime


def utc_now() -> datetime:
    """The current moment, as a time with a time zone (UTC). Times without a zone are not used in the application."""
    return datetime.now(UTC)
