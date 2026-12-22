"""Errors of the `auth` feature."""

from onsite_floor.core.exceptions import (
    AuthenticationException,
    AuthorizationException,
    ConflictException,
    ObjectNotFoundException,
    TooManyRequestsException,
    ValidationException,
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


class CurrentPasswordWrongException(ValidationException):
    """The current password, asked for before a change, is wrong.

    It is not an `AuthenticationException`: the user is signed in, and an answer 401 would make his page ask him to
    sign in again.
    """

    default_message = "The current password is wrong"
    default_code = "CURRENT_PASSWORD_WRONG"


class PasswordTooShortException(ValidationException):
    """The new password is too short."""

    default_message = "The password must have at least 12 characters"
    default_code = "PASSWORD_TOO_SHORT"


class PasswordNotNewException(ValidationException):
    """The new password is the same as the current one."""

    default_message = "The new password must differ from the current one"
    default_code = "PASSWORD_NOT_NEW"


class PasswordChangeRequiredException(AuthorizationException):
    """The user has a password made by the service and must choose his own before he may do anything else."""

    default_message = "Change the password first"
    default_code = "PASSWORD_CHANGE_REQUIRED"
