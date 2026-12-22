"""What the rules of the `auth` feature need from the storage of users.

This is a description only (a `Protocol`): the code that uses a repository knows these methods and nothing about
PostgreSQL. The real implementation is in `data/postgres.py`, the one for fast tests is in `data/memory.py`.
Both must behave in the same way, which the contract tests in `tests/contract` check.
"""

import uuid
from datetime import datetime
from typing import Protocol

from onsite_floor.features.auth.domain.login_throttle import FailedLogins
from onsite_floor.features.auth.domain.session import Session
from onsite_floor.features.auth.domain.user import User


class UserRepository(Protocol):
    """The storage of users. It never commits: the unit of work that owns it decides when the work is saved."""

    async def add(self, user: User) -> None:
        """Save a new user.

        Raises:
            LoginTakenException: When another user has the same login.
        """
        ...

    async def get_by_login(self, login: str) -> User | None:
        """Find a user by login, which must already be normalized (see `normalize_login`). `None` if there is none."""
        ...

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        """Find a user by id. `None` if there is none."""
        ...

    async def set_password(self, user_id: uuid.UUID, password_hash: str, *, must_change_password: bool) -> None:
        """Give the user another password. Nothing else about him changes.

        Args:
            user_id: The user.
            password_hash: The hash of the new password.
            must_change_password: Whether he has to choose his own password after the next sign-in.

        Raises:
            UserNotFoundException: When there is no such user.
        """
        ...


class SessionRepository(Protocol):
    """The storage of sessions. Like every repository, it never commits."""

    async def add(self, session: Session) -> None:
        """Save a new session of an existing user."""
        ...

    async def get_by_token_hash(self, token_hash: str) -> Session | None:
        """Find the session of a token by the hash of the token. `None` if there is none.

        The session is returned as it is, even if its time is over: whether it is still valid is decided by the
        rules (`SessionPolicy.is_alive`), not by the storage.
        """
        ...

    async def touch(self, session_id: uuid.UUID, seen_at: datetime) -> None:
        """Record that the user was seen at the given moment. A session that does not exist is ignored."""
        ...

    async def delete(self, session_id: uuid.UUID) -> None:
        """End the session (signing out). A session that does not exist is ignored: it is already ended."""
        ...

    async def delete_of_user(self, user_id: uuid.UUID, *, except_id: uuid.UUID | None = None) -> None:
        """End all sessions of the user, on every device, or all but the one with the id `except_id`."""
        ...


class RoleRepository(Protocol):
    """The roles of users and what the roles allow. Like every repository, it never commits.

    A role is a named set of permissions; a permission is a code such as `equipment.write`, and `*` means all of
    them. The roles themselves are created by migrations (each feature adds the ones it needs), so this repository
    only reads them and gives them to users.
    """

    async def get_role_names(self, user_id: uuid.UUID) -> frozenset[str]:
        """The names of the roles the user has. Empty if he has none."""
        ...

    async def get_permissions(self, user_id: uuid.UUID) -> frozenset[str]:
        """Everything the roles of the user allow, put together. Empty if he has no roles."""
        ...

    async def is_held(self, role_name: str) -> bool:
        """Tell whether at least one user has the role. `False` also when there is no such role."""
        ...

    async def assign(self, user_id: uuid.UUID, role_name: str) -> None:
        """Give the user a role. If he has it already, nothing changes.

        Raises:
            RoleNotFoundException: When there is no role with this name.
        """
        ...


class FailedLoginRepository(Protocol):
    """The count of wrong attempts to sign in, for each login. Like every repository, it never commits.

    The logins must already be normalized (see `normalize_login`). They do not have to belong to a user.
    """

    async def get_for_update(self, login: str) -> FailedLogins | None:
        """Read the count of a login and hold it until the end of the transaction. `None` if there is none.

        Another operation that asks for the same login waits until this one ends. So when many attempts arrive at
        once, each sees the ones before it, and none is lost from the count. Keep the transaction short.
        """
        ...

    async def save(self, login: str, failed: FailedLogins) -> None:
        """Record the count of a login in place of the one that was there."""
        ...

    async def delete(self, login: str) -> None:
        """Forget the wrong attempts of a login. If there are none, nothing happens."""
        ...
