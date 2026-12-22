"""Errors of the HTTP layer of the `auth` feature."""

from onsite_floor.core.exceptions import AuthorizationException


class CsrfTokenInvalidException(AuthorizationException):
    """A request that changes something came without the right CSRF token."""

    default_message = "The CSRF token is missing or wrong"
    default_code = "CSRF_TOKEN_INVALID"
