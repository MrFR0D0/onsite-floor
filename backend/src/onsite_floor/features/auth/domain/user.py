"""The user: who can sign in to the service."""

import uuid
from dataclasses import dataclass

LOCAL_AUTH_SOURCE = "local"
"""The password of such a user is checked by this service. A user of an external service (SSO) has another source."""


def normalize_login(login: str) -> str:
    """Bring a login to the form in which it is stored and compared: no spaces around it, in lower case.

    `" Anna "`, `"ANNA"` and `"anna"` are one person, so every place that looks a user up or saves one must use this
    form. The database refuses a login that is not in lower case.
    """
    return login.strip().lower()


@dataclass(frozen=True, slots=True)
class User:
    """A user as the rules of the service see him: plain data, with no knowledge of the database or HTTP.

    The object cannot be changed after it is made (`frozen`). A change is a new object with the changed field
    (`dataclasses.replace`), which keeps the objects safe to pass around and to keep in memory in the tests.

    Attributes:
        id: Identifier, made in the code when the user is created.
        login: The name used to sign in, in the form given by `normalize_login`.
        password_hash: The hash of the password (never the password); empty for a user of an external service.
        auth_source: Where the password is checked; `LOCAL_AUTH_SOURCE` for this service.
        is_active: A user who is switched off cannot sign in.
        must_change_password: The password was made by the service and shown to somebody, so the user has to choose his
            own before he may do anything else.
    """

    id: uuid.UUID
    login: str
    password_hash: str | None
    auth_source: str = LOCAL_AUTH_SOURCE
    is_active: bool = True
    must_change_password: bool = False

    @classmethod
    def create(cls, login: str, password_hash: str | None, *, must_change_password: bool = False) -> User:
        """Make a new active user with a local password, giving him a new id.

        Args:
            login: The login as the person typed it; it is normalized here.
            password_hash: The hash of the password, made by `PasswordHasher`.
            must_change_password: Whether the user has to choose his own password after the first sign-in.
        """
        return cls(
            id=uuid.uuid7(),
            login=normalize_login(login),
            password_hash=password_hash,
            must_change_password=must_change_password,
        )
