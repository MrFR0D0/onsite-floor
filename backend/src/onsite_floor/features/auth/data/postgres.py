"""Storages of the `auth` feature in PostgreSQL."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from onsite_floor.core.unit_of_work import SqlUnitOfWork
from onsite_floor.features.auth.data.models import UserRow
from onsite_floor.features.auth.domain.exceptions import LoginTakenException
from onsite_floor.features.auth.domain.repositories import UserRepository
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
    )


def _to_row(user: User) -> UserRow:
    """Make a row of the table from the user of the rules."""
    return UserRow(
        id=user.id,
        login=user.login,
        password_hash=user.password_hash,
        auth_source=user.auth_source,
        is_active=user.is_active,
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


class SqlAuthUnitOfWork(SqlUnitOfWork):
    """The unit of work of the `auth` feature in PostgreSQL: one session, and repositories that work through it."""

    @property
    def users(self) -> UserRepository:
        """The users of the running operation.

        Raises:
            RuntimeError: When used outside `async with`, where there is no session.
        """
        return PostgresUserRepository(self.session)
