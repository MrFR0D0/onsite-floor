"""Storages of the `auth` feature that keep their data in memory. They are for fast tests of the rules."""

import uuid
from types import TracebackType
from typing import Self

from onsite_floor.features.auth.domain.exceptions import LoginTakenException
from onsite_floor.features.auth.domain.repositories import UserRepository
from onsite_floor.features.auth.domain.user import User


class MemoryUserRepository:
    """Users in a dictionary. It behaves like the PostgreSQL repository (the contract tests check that)."""

    def __init__(self, users: dict[uuid.UUID, User] | None = None) -> None:
        """Start with the given users (the dictionary is used as it is, not copied), or with none."""
        self._users: dict[uuid.UUID, User] = {} if users is None else users

    async def add(self, user: User) -> None:
        """Save a new user; a login that is taken is refused, as the unique index of the table refuses it."""
        if await self.get_by_login(user.login) is not None:
            raise LoginTakenException
        self._users[user.id] = user

    async def get_by_login(self, login: str) -> User | None:
        """Find a user by login."""
        return next((user for user in self._users.values() if user.login == login), None)


class MemoryAuthStorage:
    """What the memory "database" of the `auth` feature holds: the committed users, shared by all units of work.

    In a test it plays the role of the PostgreSQL database: an operation that is committed in one unit of work is
    seen by the next one.
    """

    def __init__(self) -> None:
        """Start with no users."""
        self.users: dict[uuid.UUID, User] = {}

    def unit_of_work(self) -> MemoryAuthUnitOfWork:
        """Start a new unit of work on this storage, the way `SqlAuthUnitOfWork` is made from a session factory."""
        return MemoryAuthUnitOfWork(self)


class MemoryAuthUnitOfWork:
    """The unit of work of the `auth` feature that keeps everything in memory.

    It follows the same rules as the one in PostgreSQL (the contract tests check that): inside the block the
    operation sees its own changes; they reach the storage only on `commit()`; leaving the block without `commit()`
    or calling `rollback()` throws them away. It does not imitate several operations running at once.
    """

    def __init__(self, storage: MemoryAuthStorage) -> None:
        """Remember the storage; the operation starts working on its copy when the block starts."""
        self._storage = storage
        self._working_users: dict[uuid.UUID, User] | None = None

    @property
    def users(self) -> UserRepository:
        """The users of the running operation: the committed ones and the changes made in this block.

        Raises:
            RuntimeError: When used outside `async with`.
        """
        if self._working_users is None:
            msg = "UnitOfWork.users is only available inside `async with`"
            raise RuntimeError(msg)
        return MemoryUserRepository(self._working_users)

    async def __aenter__(self) -> Self:
        """Start the operation with a copy of the committed users.

        Raises:
            RuntimeError: When this unit of work is already running; one block is one transaction.
        """
        if self._working_users is not None:
            msg = "UnitOfWork is already running; use a new one for a separate operation"
            raise RuntimeError(msg)
        self._working_users = dict(self._storage.users)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """End the operation; whatever was not committed is thrown away. An error raised inside the block goes on."""
        self._working_users = None

    async def commit(self) -> None:
        """Save everything done in this block: the storage gets the users as they are now."""
        self._storage.users = dict(self._working())

    async def rollback(self) -> None:
        """Throw away everything done since the start of the block or the last `commit()`."""
        self._working_users = dict(self._storage.users)

    def _working(self) -> dict[uuid.UUID, User]:
        """The users of the running block."""
        if self._working_users is None:
            msg = "UnitOfWork is only available inside `async with`"
            raise RuntimeError(msg)
        return self._working_users
