"""Slowing down the guessing of passwords: the more wrong attempts in a row, the longer the pause before the next."""

from dataclasses import dataclass
from datetime import datetime, timedelta

_NO_PAUSE = timedelta(0)
# Enough to reach any pause the settings allow. Without a limit the doubling would overflow after a long attack.
_MAX_DOUBLINGS = 20


@dataclass(frozen=True, slots=True)
class FailedLogins:
    """The wrong attempts to sign in with one login, counted since the last success.

    Attributes:
        count: How many there were in a row.
        last_at: The moment of the last one; the pause counts from it.
    """

    count: int
    last_at: datetime


@dataclass(frozen=True, slots=True)
class LoginThrottle:
    """The rules of the pauses. `None` instead of `FailedLogins` means that nothing is recorded for the login.

    Attributes:
        attempts_before_pause: The wrong attempt after which the first pause starts.
        max_pause: The pause never grows longer than this. It is a pause and not a lock for good, because anybody
            can make mistakes under somebody else's login on purpose.
        first_pause: The first pause; each further mistake doubles it.
        forget_after: After this time without mistakes the count starts again.
    """

    attempts_before_pause: int
    max_pause: timedelta
    first_pause: timedelta = timedelta(seconds=30)
    forget_after: timedelta = timedelta(days=1)

    def time_to_wait(self, failed: FailedLogins | None, now: datetime) -> timedelta:
        """How long is left until the next attempt is accepted. Zero when it is accepted now."""
        if failed is None:
            return _NO_PAUSE
        return max(failed.last_at + self._pause_after(failed.count) - now, _NO_PAUSE)

    def add_failure(self, failed: FailedLogins | None, now: datetime) -> FailedLogins:
        """Count one more wrong attempt."""
        if failed is None or now - failed.last_at >= self.forget_after:
            return FailedLogins(count=1, last_at=now)
        return FailedLogins(count=failed.count + 1, last_at=now)

    def _pause_after(self, count: int) -> timedelta:
        """The pause that follows this many wrong attempts in a row."""
        doublings = count - self.attempts_before_pause
        if doublings < 0:
            return _NO_PAUSE
        factor: int = 2 ** min(doublings, _MAX_DOUBLINGS)
        return min(self.first_pause * factor, self.max_pause)
