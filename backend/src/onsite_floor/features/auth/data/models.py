"""Database tables of the `auth` feature."""

from sqlalchemy import CheckConstraint, String, Text, true
from sqlalchemy.orm import Mapped, mapped_column

from onsite_floor.core.orm import StandardTable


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
