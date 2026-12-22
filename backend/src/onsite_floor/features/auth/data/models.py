"""Database tables of the `auth` feature."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, func, true
from sqlalchemy.orm import Mapped, mapped_column

from onsite_floor.core.orm import StandardTable
from onsite_floor.core.utils import utc_now


class UserRow(StandardTable):
    """A person who can sign in to the service.

    The class describes a table row, nothing more: the rules about users live in the `domain` package.
    """

    __tablename__ = "users"
    __table_args__ = (
        # The login is compared as it is stored, so `Admin` and `admin` must not become two different users.
        # The application lowercases the login before it saves it; this check makes the database refuse a mistake.
        CheckConstraint("login = lower(login)", name="login_is_lowercase"),
    )

    login: Mapped[str] = mapped_column(String(64), unique=True)
    # The hash of the password, never the password itself. It is empty for a user who signs in through an external
    # service (see `auth_source`), because the password is not kept here.
    password_hash: Mapped[str | None] = mapped_column(Text)
    # Where the password is checked: `local` is this service. Another value is for an external service (SSO) later.
    auth_source: Mapped[str] = mapped_column(String(32), default="local", server_default="local")
    # A user who is switched off cannot sign in, and the history that refers to the user stays.
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())


class SessionRow(StandardTable):
    """The stay of a user who has signed in: the browser holds a token, the table holds only its hash.

    A session ends by itself in two ways: when the user has been idle for too long (`last_seen_at`) or when the
    absolute lifetime is over (`expires_at`). Signing out deletes the row. The rules about lifetime live in the
    `domain` package; the table only keeps the moments.
    """

    __tablename__ = "sessions"

    # A session goes away with its user. Users are normally switched off (`is_active`) and not deleted, so this
    # only keeps the table free of rows that nobody can use.
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # SHA-256 of the token in hexadecimal form. The token is 32 random bytes, so a fast hash is enough: there is
    # nothing to guess, as there is with a password. A stolen table does not give anyone a working token.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # The last moment the user was seen; the idle timeout counts from it.
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, server_default=func.now())
    # The moment after which the session is over, whatever the user does.
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
