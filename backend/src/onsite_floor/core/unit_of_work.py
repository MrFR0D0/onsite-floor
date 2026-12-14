"""Unit of Work: one business operation, one database transaction.

`UnitOfWork` describes what the code that runs an operation (an interactor) may rely on, and `SqlUnitOfWork` is the
implementation on top of a SQLAlchemy session. The interactor knows only the description, so it can be run on another
implementation (one that keeps its data in memory, for tests) without a change.
"""

from collections.abc import Callable
from types import TracebackType
from typing import TYPE_CHECKING, Annotated, Protocol, Self, runtime_checkable

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from onsite_floor.core.database import Database


@runtime_checkable
class UnitOfWork(Protocol):
    """What an operation can rely on: a block that saves its work together or not at all.

        async with uow:
            ...                  # the work: repositories of the unit of work add and read objects
            await uow.commit()   # the work is complete: save it

    Leaving the block without `commit()`, because of an error or simply by forgetting, undoes the changes.
    Repositories never commit: the code that runs the whole operation decides when the work is complete.

    A feature extends this description with its own repositories (`uow.machines`, `uow.events`). It says nothing
    about SQLAlchemy: a session belongs to `SqlUnitOfWork` only.
    """

    async def __aenter__(self) -> Self:
        """Start the operation."""
        ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """End the operation; whatever was not committed is undone. An error raised inside the block goes on."""
        ...

    async def commit(self) -> None:
        """Save everything done in this block."""
        ...

    async def rollback(self) -> None:
        """Undo everything done in this block since the start or the last `commit()`."""
        ...


class SqlUnitOfWork:
    """The unit of work on top of a SQLAlchemy session: the implementation of `UnitOfWork` for PostgreSQL.

    Everything done between `async with` and its end is saved together by `commit()` or not saved at all.
    Repositories add and read objects through `session`; they never commit.

        async with uow:
            uow.session.add(...)
            uow.session.add(...)
            await uow.commit()
    """

    def __init__(self, session_factory: Callable[[], AsyncSession]) -> None:
        """Remember how to make a session; no session (and no connection) exists until the block starts.

        Args:
            session_factory: Creates a new `AsyncSession`, for example `Database.session_factory`.
        """
        self._session_factory = session_factory
        self._session: AsyncSession | None = None

    @property
    def session(self) -> AsyncSession:
        """The session of the running block.

        Raises:
            RuntimeError: When used outside `async with`, where there is no transaction to take part in.
        """
        if self._session is None:
            msg = "UnitOfWork.session is only available inside `async with`"
            raise RuntimeError(msg)
        return self._session

    async def __aenter__(self) -> Self:
        """Start the operation: open a new session.

        Raises:
            RuntimeError: When this unit of work is already running; one block is one transaction.
        """
        if self._session is not None:
            msg = "UnitOfWork is already running; use a new one for a separate operation"
            raise RuntimeError(msg)
        self._session = self._session_factory()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """End the operation: close the session, which undoes everything that was not committed.

        An error raised inside the block is not swallowed: it goes on to the caller.
        """
        session = self.session
        self._session = None
        await session.close()

    async def commit(self) -> None:
        """Save everything done in this block."""
        await self.session.commit()

    async def rollback(self) -> None:
        """Undo everything done in this block since the start or the last `commit()`."""
        await self.session.rollback()


def get_unit_of_work(request: Request) -> SqlUnitOfWork:
    """Give a request its own unit of work; the code that uses it starts and ends it with `async with`.

    Args:
        request: The current request; the application keeps its `Database` in `app.state`.
    """
    database: Database = request.app.state.database
    return SqlUnitOfWork(database.session_factory)


UnitOfWorkDep = Annotated[SqlUnitOfWork, Depends(get_unit_of_work)]
"""Type of an endpoint parameter that receives a new unit of work for the current request."""
