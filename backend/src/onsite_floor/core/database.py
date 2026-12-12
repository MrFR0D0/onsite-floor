"""Connection to PostgreSQL: the connection pool, the session factory and the FastAPI dependency."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from onsite_floor.core.settings import Settings


class Database:
    """The connection pool and the factory of sessions. One instance lives as long as the application.

    Creating it does not connect to the database: the first connection is opened by the first query.
    The application therefore starts even when the database is down, and readiness checks report the problem.

    Attributes:
        engine: The pool of connections to PostgreSQL.
        session_factory: Creates a `AsyncSession` (one unit of work with the database) on every call.
    """

    def __init__(self, settings: Settings) -> None:
        """Prepare the pool for the database address from the settings.

        Args:
            settings: Application settings; `database_url` says where the database is.
        """
        # `pool_pre_ping` checks that a pooled connection is alive before handing it out, so the application
        # survives a restart of the database instead of failing on the first request after it.
        self.engine: AsyncEngine = create_async_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
        # `expire_on_commit=False` keeps loaded objects readable after `commit()`. With the default, reading
        # them would silently start a new query, which is not allowed in asynchronous code.
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(self.engine, expire_on_commit=False)

    async def dispose(self) -> None:
        """Close all pooled connections. Called once when the application stops."""
        await self.engine.dispose()


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Give a request its own database session and close it when the request is finished.

    The session never commits by itself: code that changes data calls `await session.commit()`.
    Changes that were not committed are rolled back when the session closes.

    Args:
        request: The current request; the application keeps its `Database` in `app.state`.

    Yields:
        A session that belongs to this request only.
    """
    database: Database = request.app.state.database
    async with database.session_factory() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]
"""Type of an endpoint parameter that receives the session of the current request."""
