"""Errors of the `auth` feature."""

from onsite_floor.core.exceptions import ConflictException


class LoginTakenException(ConflictException):
    """A user with this login already exists."""

    default_message = "A user with this login already exists"
    default_code = "LOGIN_TAKEN"
