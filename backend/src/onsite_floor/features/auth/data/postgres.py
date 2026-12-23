"""Storages of the `auth` feature in PostgreSQL."""

import hashlib
import uuid
from datetime import datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from onsite_floor.core.audit.entry import AuditLog
from onsite_floor.core.audit.postgres import PostgresAuditLog
from onsite_floor.core.unit_of_work import SqlUnitOfWork
from onsite_floor.features.auth.data.models import (
    FailedLoginRow,
    RolePermissionRow,
    RoleRow,
    SessionRow,
    UserRoleRow,
    UserRow,
)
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

# The name that the naming convention gives to the unique constraint of `users.login` (see `core/orm.py`).
_LOGIN_UNIQUE_CONSTRAINT = "uq_users_login"


def _to_user(row: UserRow) -> User:
    """Make the user of the rules from a row of the table."""
    return User(
        id=row.id,
        login=row.login,
        password_hash=row.password_hash,
        auth_source=row.auth_source,
        is_active=row.is_active,
        must_change_password=row.must_change_password,
    )


def _to_row(user: User) -> UserRow:
    """Make a row of the table from the user of the rules."""
    return UserRow(
        id=user.id,
        login=user.login,
        password_hash=user.password_hash,
        auth_source=user.auth_source,
        is_active=user.is_active,
        must_change_password=user.must_change_password,
    )


class PostgresUserRepository:
    """Users in the `users` table. It works through the session of a unit of work and never commits."""

    def __init__(self, session: AsyncSession) -> None:
        """Remember the session of the running unit of work."""
        self._session = session

    async def add(self, user: User) -> None:
        """Save a new user; a login that is taken is refused.

        The insert runs inside a savepoint. When the database refuses it, only the savepoint is undone, so the
        users added earlier in the same operation stay, exactly as in the repository that keeps users in memory.
        """
        try:
            async with self._session.begin_nested():
                self._session.add(_to_row(user))
        except IntegrityError as error:
            # A refused login is the only error this method explains. Any other broken rule (a login that is not in
            # lower case, for example) is a mistake in the code and goes on as it is.
            if _LOGIN_UNIQUE_CONSTRAINT in str(error.orig):
                raise LoginTakenException from error
            raise

    async def get_by_login(self, login: str) -> User | None:
        """Find a user by login."""
        row = (await self._session.execute(select(UserRow).where(UserRow.login == login))).scalar_one_or_none()
        return None if row is None else _to_user(row)

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        """Find a user by id."""
        row = await self._session.get(UserRow, user_id)
        return None if row is None else _to_user(row)

    async def set_password(self, user_id: uuid.UUID, password_hash: str, *, must_change_password: bool) -> None:
        """Give the user another password.

        Only these columns are written. Saving the whole user would also write back the values that were read
        earlier, and could undo a change that somebody made in between, such as switching the user off.
        """
        statement = (
            update(UserRow)
            .where(UserRow.id == user_id)
            .values(password_hash=password_hash, must_change_password=must_change_password)
            .returning(UserRow.id)
        )
        if (await self._session.execute(statement)).scalar_one_or_none() is None:
            raise UserNotFoundException


def _to_session(row: SessionRow) -> Session:
    """Make the session of the rules from a row of the table."""
    return Session(
        id=row.id,
        user_id=row.user_id,
        token_hash=row.token_hash,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
    )


class PostgresSessionRepository:
    """Sessions in the `sessions` table. It works through the session of a unit of work and never commits."""

    def __init__(self, session: AsyncSession) -> None:
        """Remember the session of the running unit of work."""
        self._session = session

    async def add(self, session: Session) -> None:
        """Save a new session.

        The row is sent to the database at once, so that a mistake (a user who does not exist, for example) shows
        itself here, where it was made, and not later at the commit.
        """
        self._session.add(
            SessionRow(
                id=session.id,
                user_id=session.user_id,
                token_hash=session.token_hash,
                last_seen_at=session.last_seen_at,
                expires_at=session.expires_at,
            )
        )
        await self._session.flush()

    async def get_by_token_hash(self, token_hash: str) -> Session | None:
        """Find the session of a token by its hash."""
        # `populate_existing` makes the row show what the database holds now, also when the same row was read
        # earlier in this operation and changed by `touch` since.
        statement = (
            select(SessionRow).where(SessionRow.token_hash == token_hash).execution_options(populate_existing=True)
        )
        row = (await self._session.execute(statement)).scalar_one_or_none()
        return None if row is None else _to_session(row)

    async def touch(self, session_id: uuid.UUID, seen_at: datetime) -> None:
        """Record that the user was seen at the given moment."""
        await self._session.execute(update(SessionRow).where(SessionRow.id == session_id).values(last_seen_at=seen_at))

    async def delete(self, session_id: uuid.UUID) -> None:
        """End the session."""
        await self._session.execute(delete(SessionRow).where(SessionRow.id == session_id))

    async def delete_of_user(self, user_id: uuid.UUID, *, except_id: uuid.UUID | None = None) -> None:
        """End all sessions of the user, or all but one."""
        statement = delete(SessionRow).where(SessionRow.user_id == user_id)
        if except_id is not None:
            statement = statement.where(SessionRow.id != except_id)
        await self._session.execute(statement)


class PostgresRoleRepository:
    """Roles in the `roles`, `role_permissions` and `user_roles` tables. It never commits."""

    def __init__(self, session: AsyncSession) -> None:
        """Remember the session of the running unit of work."""
        self._session = session

    async def get_role_names(self, user_id: uuid.UUID) -> frozenset[str]:
        """The names of the roles the user has."""
        statement = (
            select(RoleRow.name)
            .join(UserRoleRow, UserRoleRow.role_id == RoleRow.id)
            .where(UserRoleRow.user_id == user_id)
        )
        return frozenset((await self._session.execute(statement)).scalars())

    async def get_permissions(self, user_id: uuid.UUID) -> frozenset[str]:
        """Everything the roles of the user allow, put together."""
        statement = (
            select(RolePermissionRow.permission)
            .join(UserRoleRow, UserRoleRow.role_id == RolePermissionRow.role_id)
            .where(UserRoleRow.user_id == user_id)
        )
        return frozenset((await self._session.execute(statement)).scalars())

    async def is_held(self, role_name: str) -> bool:
        """Tell whether at least one user has the role."""
        statement = (
            select(UserRoleRow.user_id)
            .join(RoleRow, RoleRow.id == UserRoleRow.role_id)
            .where(RoleRow.name == role_name)
            .limit(1)
        )
        return (await self._session.execute(statement)).first() is not None

    async def assign(self, user_id: uuid.UUID, role_name: str) -> None:
        """Give the user a role; if he has it already, the database is left as it is."""
        role_id = (
            await self._session.execute(select(RoleRow.id).where(RoleRow.name == role_name))
        ).scalar_one_or_none()
        if role_id is None:
            raise RoleNotFoundException
        statement = insert(UserRoleRow).values(user_id=user_id, role_id=role_id).on_conflict_do_nothing()
        await self._session.execute(statement)


class PostgresFailedLoginRepository:
    """Counts of wrong attempts in the `failed_logins` table. It never commits."""

    def __init__(self, session: AsyncSession) -> None:
        """Remember the session of the running unit of work."""
        self._session = session

    async def get_for_update(self, login: str) -> FailedLogins | None:
        """Read the count of a login and make other operations with the same login wait."""
        digest = hashlib.sha256(login.encode()).digest()
        # `SELECT ... FOR UPDATE` locks a row, and before the first mistake there is no row to lock. An advisory lock
        # is a lock on a number: here on one made from the login. PostgreSQL lets it go when the transaction ends.
        lock_key = int.from_bytes(digest[:8], signed=True)
        await self._session.execute(select(func.pg_advisory_xact_lock(lock_key)))
        # This must be a statement of its own: it starts after the wait, so it sees what the others have committed.
        statement = select(FailedLoginRow.failed_count, FailedLoginRow.last_failed_at).where(
            FailedLoginRow.login_hash == digest.hex()
        )
        row = (await self._session.execute(statement)).one_or_none()
        return None if row is None else FailedLogins(count=row.failed_count, last_at=row.last_failed_at)

    async def save(self, login: str, failed: FailedLogins) -> None:
        """Record the count of a login: a new row, or new values in the one that is there."""
        values = {"failed_count": failed.count, "last_failed_at": failed.last_at}
        statement = insert(FailedLoginRow).values(login_hash=_hash_login(login), **values)
        await self._session.execute(statement.on_conflict_do_update(index_elements=["login_hash"], set_=values))

    async def delete(self, login: str) -> None:
        """Forget the wrong attempts of a login."""
        await self._session.execute(delete(FailedLoginRow).where(FailedLoginRow.login_hash == _hash_login(login)))


def _hash_login(login: str) -> str:
    """The form in which the table keeps a login (see `FailedLoginRow.login_hash`)."""
    return hashlib.sha256(login.encode()).hexdigest()


class SqlAuthUnitOfWork(SqlUnitOfWork):
    """The unit of work of the `auth` feature in PostgreSQL: one session, and repositories that work through it."""

    @property
    def users(self) -> UserRepository:
        """The users of the running operation.

        Raises:
            RuntimeError: When used outside `async with`, where there is no session.
        """
        return PostgresUserRepository(self.session)

    @property
    def sessions(self) -> SessionRepository:
        """The sessions of the running operation.

        Raises:
            RuntimeError: When used outside `async with`, where there is no session.
        """
        return PostgresSessionRepository(self.session)

    @property
    def roles(self) -> RoleRepository:
        """The roles of users in the running operation.

        Raises:
            RuntimeError: When used outside `async with`, where there is no session.
        """
        return PostgresRoleRepository(self.session)

    @property
    def failed_logins(self) -> FailedLoginRepository:
        """The counts of wrong attempts in the running operation.

        Raises:
            RuntimeError: When used outside `async with`, where there is no session.
        """
        return PostgresFailedLoginRepository(self.session)

    @property
    def audit(self) -> AuditLog:
        """The audit log of the running operation.

        Raises:
            RuntimeError: When used outside `async with`, where there is no session.
        """
        return PostgresAuditLog(self.session)
