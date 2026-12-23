"""Storages of the `auth` feature that keep their data in memory. They are for fast tests of the rules."""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from types import TracebackType
from typing import Self

from onsite_floor.core.audit.entry import AuditEntry, AuditLog
from onsite_floor.core.audit.memory import MemoryAuditLog
from onsite_floor.features.auth.domain.exceptions import (
    LoginTakenException,
    RoleNotFoundException,
    UserNotFoundException,
)
from onsite_floor.features.auth.domain.login_throttle import FailedLogins
from onsite_floor.features.auth.domain.repositories import (
    FailedLoginRepository,
    RoleRepository,
    SessionRepository,
    UserRepository,
)
from onsite_floor.features.auth.domain.session import Session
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

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        """Find a user by id."""
        return self._users.get(user_id)

    async def set_password(self, user_id: uuid.UUID, password_hash: str, *, must_change_password: bool) -> None:
        """Give the user another password."""
        user = self._users.get(user_id)
        if user is None:
            raise UserNotFoundException
        self._users[user_id] = replace(user, password_hash=password_hash, must_change_password=must_change_password)


class MemorySessionRepository:
    """Sessions in a dictionary. It behaves like the PostgreSQL repository (the contract tests check that).

    Unlike the table, it does not check that the user of a session exists.
    """

    def __init__(self, sessions: dict[uuid.UUID, Session] | None = None) -> None:
        """Start with the given sessions (the dictionary is used as it is, not copied), or with none."""
        self._sessions: dict[uuid.UUID, Session] = {} if sessions is None else sessions

    async def add(self, session: Session) -> None:
        """Save a new session."""
        self._sessions[session.id] = session

    async def get_by_token_hash(self, token_hash: str) -> Session | None:
        """Find the session of a token by its hash."""
        return next((session for session in self._sessions.values() if session.token_hash == token_hash), None)

    async def touch(self, session_id: uuid.UUID, seen_at: datetime) -> None:
        """Record that the user was seen at the given moment; a session that does not exist is ignored."""
        session = self._sessions.get(session_id)
        if session is not None:
            self._sessions[session_id] = replace(session, last_seen_at=seen_at)

    async def delete(self, session_id: uuid.UUID) -> None:
        """End the session; a session that does not exist is ignored."""
        self._sessions.pop(session_id, None)

    async def delete_of_user(self, user_id: uuid.UUID, *, except_id: uuid.UUID | None = None) -> None:
        """End all sessions of the user, or all but one."""
        ended = [s.id for s in self._sessions.values() if s.user_id == user_id and s.id != except_id]
        for session_id in ended:
            del self._sessions[session_id]


class MemoryRoleRepository:
    """Roles in a dictionary and the roles of users in a set. It behaves like the PostgreSQL repository.

    Unlike the table, it does not check that the user exists.
    """

    def __init__(self, roles: dict[str, frozenset[str]], user_roles: set[tuple[uuid.UUID, str]]) -> None:
        """Use the given data as it is, not copied: the roles with their permissions, and who has which role."""
        self._roles = roles
        self._user_roles = user_roles

    async def get_role_names(self, user_id: uuid.UUID) -> frozenset[str]:
        """The names of the roles the user has."""
        return frozenset(name for owner, name in self._user_roles if owner == user_id)

    async def get_permissions(self, user_id: uuid.UUID) -> frozenset[str]:
        """Everything the roles of the user allow, put together."""
        names = await self.get_role_names(user_id)
        return frozenset(permission for name in names for permission in self._roles[name])

    async def is_held(self, role_name: str) -> bool:
        """Tell whether at least one user has the role."""
        return any(name == role_name for _, name in self._user_roles)

    async def assign(self, user_id: uuid.UUID, role_name: str) -> None:
        """Give the user a role; a role he has already is not added twice."""
        if role_name not in self._roles:
            raise RoleNotFoundException
        self._user_roles.add((user_id, role_name))


class MemoryFailedLoginRepository:
    """Counts of wrong attempts in a dictionary. It behaves like the PostgreSQL repository.

    Unlike it, it does not make other operations wait: the memory storage does not imitate several at once.
    """

    def __init__(self, failed_logins: dict[str, FailedLogins]) -> None:
        """Use the given dictionary as it is, not copied."""
        self._failed_logins = failed_logins

    async def get_for_update(self, login: str) -> FailedLogins | None:
        """Read the count of a login."""
        return self._failed_logins.get(login)

    async def save(self, login: str, failed: FailedLogins) -> None:
        """Record the count of a login."""
        self._failed_logins[login] = failed

    async def delete(self, login: str) -> None:
        """Forget the wrong attempts of a login."""
        self._failed_logins.pop(login, None)


@dataclass
class _Data:
    """Everything the memory "database" of the `auth` feature holds."""

    users: dict[uuid.UUID, User]
    sessions: dict[uuid.UUID, Session]
    roles: dict[str, frozenset[str]]
    user_roles: set[tuple[uuid.UUID, str]]
    failed_logins: dict[str, FailedLogins]
    audit: list[AuditEntry]

    def copy(self) -> _Data:
        """A copy with containers of their own; the objects in them are immutable, so they can be shared."""
        return _Data(
            users=dict(self.users),
            sessions=dict(self.sessions),
            roles=dict(self.roles),
            user_roles=set(self.user_roles),
            failed_logins=dict(self.failed_logins),
            audit=list(self.audit),
        )


class MemoryAuthStorage:
    """What the memory "database" of the `auth` feature holds: the committed data, shared by all units of work.

    In a test it plays the role of the PostgreSQL database: an operation that is committed in one unit of work is
    seen by the next one.
    """

    def __init__(self) -> None:
        """Start with nothing."""
        self.committed = _Data(users={}, sessions={}, roles={}, user_roles=set(), failed_logins={}, audit=[])

    def add_role(self, name: str, permissions: Iterable[str] = ()) -> None:
        """Create a role, the way a migration does it in PostgreSQL. Call it before the units of work start."""
        self.committed.roles[name] = frozenset(permissions)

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
        self._working: _Data | None = None

    @property
    def users(self) -> UserRepository:
        """The users of the running operation: the committed ones and the changes made in this block.

        Raises:
            RuntimeError: When used outside `async with`.
        """
        return MemoryUserRepository(self._running().users)

    @property
    def sessions(self) -> SessionRepository:
        """The sessions of the running operation.

        Raises:
            RuntimeError: When used outside `async with`.
        """
        return MemorySessionRepository(self._running().sessions)

    @property
    def roles(self) -> RoleRepository:
        """The roles of users in the running operation.

        Raises:
            RuntimeError: When used outside `async with`.
        """
        working = self._running()
        return MemoryRoleRepository(working.roles, working.user_roles)

    @property
    def failed_logins(self) -> FailedLoginRepository:
        """The counts of wrong attempts in the running operation.

        Raises:
            RuntimeError: When used outside `async with`.
        """
        return MemoryFailedLoginRepository(self._running().failed_logins)

    @property
    def audit(self) -> AuditLog:
        """The audit log of the running operation.

        Raises:
            RuntimeError: When used outside `async with`.
        """
        return MemoryAuditLog(self._running().audit)

    async def __aenter__(self) -> Self:
        """Start the operation with a copy of the committed data.

        Raises:
            RuntimeError: When this unit of work is already running; one block is one transaction.
        """
        if self._working is not None:
            msg = "UnitOfWork is already running; use a new one for a separate operation"
            raise RuntimeError(msg)
        self._working = self._storage.committed.copy()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """End the operation; whatever was not committed is thrown away. An error raised inside the block goes on."""
        self._working = None

    async def commit(self) -> None:
        """Save everything done in this block: the storage gets the data as it is now."""
        self._storage.committed = self._running().copy()

    async def rollback(self) -> None:
        """Throw away everything done since the start of the block or the last `commit()`."""
        # The dictionaries are refilled, not replaced, so that a repository taken earlier sees the restored data.
        working, committed = self._running(), self._storage.committed
        working.users.clear()
        working.users.update(committed.users)
        working.sessions.clear()
        working.sessions.update(committed.sessions)
        working.roles.clear()
        working.roles.update(committed.roles)
        working.user_roles.clear()
        working.user_roles.update(committed.user_roles)
        working.failed_logins.clear()
        working.failed_logins.update(committed.failed_logins)
        working.audit[:] = committed.audit

    def _running(self) -> _Data:
        """The data of the running block."""
        if self._working is None:
            msg = "UnitOfWork is only available inside `async with`"
            raise RuntimeError(msg)
        return self._working
