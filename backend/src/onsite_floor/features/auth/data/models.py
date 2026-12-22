"""Database tables of the `auth` feature."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, PrimaryKeyConstraint, String, Text, false, func, true
from sqlalchemy.orm import Mapped, mapped_column

from onsite_floor.core.orm import Base, StandardTable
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
    # Set when the service made the password itself (the first administrator, a reset) and somebody has seen it.
    must_change_password: Mapped[bool] = mapped_column(default=False, server_default=false())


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


class RoleRow(StandardTable):
    """A role: a named set of permissions that can be given to users, for example `technologist`.

    The roles that the service needs to work (`is_system`) are made by the migrations and cannot be deleted; an
    administrator may add roles of his own.
    """

    __tablename__ = "roles"
    __table_args__ = (CheckConstraint("name = lower(name)", name="name_is_lowercase"),)

    name: Mapped[str] = mapped_column(String(64), unique=True)
    is_system: Mapped[bool] = mapped_column(default=False, server_default=false())


class RolePermissionRow(Base):
    """One permission of a role.

    The permission is a short code written by the feature that checks it, `<area>.<action>` (`equipment.write`), or
    `*`, which stands for every permission, present and future (the administrator has it). There is no table of
    permissions: a feature, or a plugin, starts using a new code without a change here. A role has each permission
    once, so the role and the code together are the key.
    """

    __tablename__ = "role_permissions"
    __table_args__ = (
        PrimaryKeyConstraint("role_id", "permission"),
        CheckConstraint(
            r"permission = '*' OR permission ~ '^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$'", name="permission_format"
        ),
    )

    # The permissions go away with their role.
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"))
    permission: Mapped[str] = mapped_column(String(128))


class UserRoleRow(Base):
    """A role given to a user. A user may have several roles, and has the permissions of all of them."""

    __tablename__ = "user_roles"
    __table_args__ = (PrimaryKeyConstraint("user_id", "role_id"),)

    # The roles of a user go away with him.
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # A role that somebody still has cannot be deleted by accident: its members must be taken off it first.
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id", ondelete="RESTRICT"), index=True)


class FailedLoginRow(Base):
    """The wrong attempts to sign in with one login, whether a user with this login exists or not.

    Counting the unknown logins too keeps the answers the same for all of them: a pause that only the real logins
    get would tell an attacker which ones are real. That is also why this is not a pair of columns in `users`.
    """

    __tablename__ = "failed_logins"
    __table_args__ = (CheckConstraint("failed_count > 0", name="failed_count_is_positive"),)

    # The SHA-256 of the login as text (64 hexadecimal characters), not the login: people type a password into the
    # login field by mistake, and it must not end up here. The hash also fits whatever a stranger may send.
    login_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    failed_count: Mapped[int]
    # The pause counts from this moment. It is indexed for the removal of old rows.
    last_failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
