"""Errors of the `auth` feature."""

from onsite_floor.core.exceptions import (
    AuthenticationException,
    ConflictException,
    ObjectNotFoundException,
    TooManyRequestsException,
)


class LoginTakenException(ConflictException):
    """A user with this login already exists."""

    default_message = "A user with this login already exists"
    default_code = "LOGIN_TAKEN"


class InvalidCredentialsException(AuthenticationException):
    """The login or the password is wrong.

    It is the same error, with the same message, for every reason of a refusal (no such login, a wrong password, a
    user who is switched off). If the answer told them apart, anyone could find out which logins exist.
    """

    default_message = "Invalid login or password"
    default_code = "INVALID_CREDENTIALS"


class UserNotFoundException(ObjectNotFoundException):
    """There is no such user."""

    default_message = "User was not found"
    default_code = "USER_NOT_FOUND"


class RoleNotFoundException(ObjectNotFoundException):
    """There is no role with this name."""

    default_message = "Role was not found"
    default_code = "ROLE_NOT_FOUND"


class TooManyFailedLoginsException(TooManyRequestsException):
    """There were too many wrong attempts with this login, and the pause is not over yet.

    It is raised for logins that do not exist too, so it does not tell which ones do.
    """

    default_message = "Too many failed attempts, try again later"
    default_code = "TOO_MANY_FAILED_LOGINS"
