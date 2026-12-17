"""What the rules of the `auth` feature need from the storage of users.

This is a description only (a `Protocol`): the code that uses a repository knows these methods and nothing about
PostgreSQL. The real implementation is in `data/postgres.py`, the one for fast tests is in `data/memory.py`.
Both must behave in the same way, which the contract tests in `tests/contract` check.
"""

from typing import Protocol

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
