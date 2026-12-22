"""Tests of the session and of the rules of its lifetime."""

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from onsite_floor.features.auth.domain.session import SessionPolicy

_START = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)
_USER_ID = uuid.uuid7()
_TOKEN_HASH = "a" * 64  # noqa: S105
# Two hours of idling and twelve in all: the defaults of the settings.
_POLICY = SessionPolicy(idle_timeout=timedelta(hours=2), max_age=timedelta(hours=12))


def test_a_new_session_belongs_to_the_user_and_ends_after_the_maximum_age() -> None:
    """The session starts "seen now" and gets the moment of its absolute end at once."""
    session = _POLICY.start(_USER_ID, _TOKEN_HASH, _START)

    assert session.user_id == _USER_ID, "the session must belong to the user who signed in"
    assert session.token_hash == _TOKEN_HASH, "the session must keep the hash of the token"
    assert session.last_seen_at == _START, "the user is seen at the moment of signing in"
    assert session.expires_at == _START + timedelta(hours=12), "the absolute end must be the maximum age away"
    assert session.id.version == 7, "the id must be a UUID version 7"


@pytest.mark.parametrize(
    ("minutes_later", "alive"),
    [(0, True), (119, True), (120, False), (121, False)],
)
def test_the_session_ends_after_the_idle_timeout(minutes_later: int, alive: bool) -> None:
    """A user who does nothing is let go at the idle timeout; the limit itself already counts as the end."""
    session = _POLICY.start(_USER_ID, _TOKEN_HASH, _START)

    now = _START + timedelta(minutes=minutes_later)

    assert _POLICY.is_alive(session, now) is alive, f"after {minutes_later} minutes of idling alive must be {alive}"


def test_activity_moves_the_idle_limit_forward() -> None:
    """A user who is seen again at 1:59 is alive at 3:00, which would be too late without that."""
    session = _POLICY.start(_USER_ID, _TOKEN_HASH, _START)
    seen = session.seen_at(_START + timedelta(minutes=119))

    assert _POLICY.is_alive(seen, _START + timedelta(hours=3)) is True, "activity must restart the idle count"
    assert _POLICY.is_alive(session, _START + timedelta(hours=3)) is False, "without activity it would be over"


def test_activity_does_not_move_the_absolute_limit() -> None:
    """However busy the user is, the session ends at the maximum age."""
    session = _POLICY.start(_USER_ID, _TOKEN_HASH, _START)
    just_before = _START + timedelta(hours=12) - timedelta(minutes=1)
    busy = session.seen_at(just_before)

    assert _POLICY.is_alive(busy, just_before + timedelta(seconds=30)) is True, "still inside the maximum age"
    assert _POLICY.is_alive(busy, _START + timedelta(hours=12)) is False, "the maximum age must end the session"


def test_seeing_a_session_makes_a_new_object_and_keeps_the_old_one() -> None:
    """The session is frozen: the change is a copy, and only `last_seen_at` differs."""
    session = _POLICY.start(_USER_ID, _TOKEN_HASH, _START)
    later = _START + timedelta(minutes=5)

    seen = session.seen_at(later)

    assert session.last_seen_at == _START, "the original must stay as it was"
    assert seen.last_seen_at == later, "the copy must carry the new moment"
    assert dataclasses.replace(seen, last_seen_at=_START) == session, "nothing but the moment must change"


@pytest.mark.parametrize(
    ("seconds_later", "needs"),
    [(0, False), (59, False), (60, True), (600, True)],
)
def test_the_moment_the_user_was_seen_is_written_down_once_in_a_minute(seconds_later: int, needs: bool) -> None:
    """Requests that come one after another do not each write to the database."""
    session = _POLICY.start(_USER_ID, _TOKEN_HASH, _START)

    now = _START + timedelta(seconds=seconds_later)

    assert _POLICY.needs_touch(session, now) is needs, f"after {seconds_later} seconds needs_touch must be {needs}"
