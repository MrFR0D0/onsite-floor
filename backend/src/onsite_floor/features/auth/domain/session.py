"""The session: how long a signed-in user stays signed in."""

import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta


@dataclass(frozen=True, slots=True)
class Session:
    """The stay of a user who has signed in.

    Attributes:
        id: Identifier, made in the code when the session starts.
        user_id: The user the session belongs to.
        token_hash: The hash of the token the browser holds (see `tokens.py`); the token itself is never stored.
        last_seen_at: The last moment the user was seen; the idle timeout counts from it.
        expires_at: The moment after which the session is over, whatever the user does.
    """

    id: uuid.UUID
    user_id: uuid.UUID
    token_hash: str
    last_seen_at: datetime
    expires_at: datetime

    def seen_at(self, now: datetime) -> Session:
        """The same session, seen at the given moment. The session itself does not change: a new object is made."""
        return replace(self, last_seen_at=now)


@dataclass(frozen=True, slots=True)
class SessionPolicy:
    """The rules of how long a session lives. Two limits, and the first one reached ends the session.

    Attributes:
        idle_timeout: How long a user may do nothing. Every request moves this limit forward.
        max_age: How long a session may live in all, however busy the user is. A stolen token cannot be used forever.
        touch_interval: How often the moment "the user was seen" is written down. A write on every request would
            load the database for nothing: the idle timeout is hours, so a minute of inexactness does not matter.
    """

    idle_timeout: timedelta
    max_age: timedelta
    touch_interval: timedelta = timedelta(minutes=1)

    def start(self, user_id: uuid.UUID, token_hash: str, now: datetime) -> Session:
        """Start a session for a user who has just signed in."""
        return Session(
            id=uuid.uuid7(),
            user_id=user_id,
            token_hash=token_hash,
            last_seen_at=now,
            expires_at=now + self.max_age,
        )

    def is_alive(self, session: Session, now: datetime) -> bool:
        """Tell whether the session is still valid at the given moment.

        The limit itself already counts as the end: a session that expires at 12:00 is not valid at 12:00.
        """
        return now < session.expires_at and now < session.last_seen_at + self.idle_timeout

    def needs_touch(self, session: Session, now: datetime) -> bool:
        """Tell whether the moment the user was seen is old enough to be written down again."""
        return now - session.last_seen_at >= self.touch_interval
