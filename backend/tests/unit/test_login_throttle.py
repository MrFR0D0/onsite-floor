"""Tests of the pauses after wrong attempts to sign in."""

from datetime import UTC, datetime, timedelta

import pytest

from onsite_floor.features.auth.domain.login_throttle import FailedLogins, LoginThrottle

_NOW = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
_THROTTLE = LoginThrottle(attempts_before_pause=5, max_pause=timedelta(minutes=15))


@pytest.mark.parametrize(
    ("count", "seconds"),
    [(1, 0), (4, 0), (5, 30), (6, 60), (7, 120), (8, 240), (9, 480), (10, 900), (11, 900), (1_000_000, 900)],
)
def test_the_pause_doubles_with_each_mistake_up_to_the_limit(count: int, seconds: int) -> None:
    """The first mistakes cost nothing, then the pause grows, and a long attack neither exceeds the limit nor fails."""
    failed = FailedLogins(count=count, last_at=_NOW)

    assert _THROTTLE.time_to_wait(failed, _NOW) == timedelta(seconds=seconds), f"the pause after {count} mistakes"


@pytest.mark.parametrize(("seconds_later", "left"), [(10, 20), (29, 1), (30, 0), (500, 0)])
def test_the_pause_runs_out(seconds_later: int, left: int) -> None:
    """The time to wait gets shorter, and is never negative after the end."""
    failed = FailedLogins(count=5, last_at=_NOW)

    assert _THROTTLE.time_to_wait(failed, _NOW + timedelta(seconds=seconds_later)) == timedelta(seconds=left)


def test_a_login_without_mistakes_does_not_wait() -> None:
    """Nothing is recorded: the attempt is accepted at once."""
    assert _THROTTLE.time_to_wait(None, _NOW) == timedelta(0)


def test_mistakes_are_counted_one_after_another() -> None:
    """The first one starts the count, the next one adds to it and moves the moment the pause counts from."""
    later = _NOW + timedelta(minutes=1)

    first = _THROTTLE.add_failure(None, _NOW)
    second = _THROTTLE.add_failure(first, later)

    assert first == FailedLogins(count=1, last_at=_NOW)
    assert second == FailedLogins(count=2, last_at=later)


@pytest.mark.parametrize(
    ("passed", "count"),
    [(timedelta(days=1) - timedelta(seconds=1), 10), (timedelta(days=1), 1)],
    ids=["just before a day", "after a day"],
)
def test_old_mistakes_are_forgotten_after_a_day(passed: timedelta, count: int) -> None:
    """A mistake a day later is the first one again, not the tenth."""
    failed = FailedLogins(count=9, last_at=_NOW)

    assert _THROTTLE.add_failure(failed, _NOW + passed).count == count


def test_the_limits_can_be_stricter() -> None:
    """The two numbers from the settings change the pauses."""
    strict = LoginThrottle(attempts_before_pause=3, max_pause=timedelta(hours=1))

    assert strict.time_to_wait(FailedLogins(2, _NOW), _NOW) == timedelta(0), "two mistakes are still free"
    assert strict.time_to_wait(FailedLogins(3, _NOW), _NOW) == timedelta(seconds=30), "the third starts the pause"
    assert strict.time_to_wait(FailedLogins(50, _NOW), _NOW) == timedelta(hours=1), "the limit is the one given"
