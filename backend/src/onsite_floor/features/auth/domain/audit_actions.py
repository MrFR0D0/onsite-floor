"""What the `auth` feature writes into the audit log."""

from enum import StrEnum


class AuthAction(StrEnum):
    """The names of the events. They are stored for good, so a name must not be changed once it is in use."""

    SIGNED_IN = "auth.signed_in"
    SIGN_IN_FAILED = "auth.sign_in_failed"
    SIGNED_OUT = "auth.signed_out"
    PASSWORD_CHANGED = "auth.password_changed"  # noqa: S105
    PASSWORD_CHANGE_FAILED = "auth.password_change_failed"  # noqa: S105
    PASSWORD_RESET = "auth.password_reset"  # noqa: S105
    ADMIN_CREATED = "auth.admin_created"
