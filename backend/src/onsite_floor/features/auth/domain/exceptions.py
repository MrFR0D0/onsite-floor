"""Errors of the `auth` feature."""

from onsite_floor.core.exceptions import AuthenticationException, ConflictException, ObjectNotFoundException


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


class RoleNotFoundException(ObjectNotFoundException):
    """There is no role with this name."""

    default_message = "Role was not found"
    default_code = "ROLE_NOT_FOUND"
