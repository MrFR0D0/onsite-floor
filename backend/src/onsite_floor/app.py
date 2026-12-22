"""FastAPI application factory."""

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from onsite_floor.core.database import Database, SessionDep
from onsite_floor.core.exceptions import ServiceUnavailableException
from onsite_floor.core.feature import Feature
from onsite_floor.core.http_errors import COMMON_ERROR_RESPONSES, add_exception_handlers
from onsite_floor.core.logging import configure_logging
from onsite_floor.core.middleware import RequestContextMiddleware
from onsite_floor.core.responses import ErrorResponse
from onsite_floor.core.settings import Settings, get_settings
from onsite_floor.features.auth.module import auth_feature

logger = logging.getLogger(__name__)

# A readiness probe must answer quickly. Without a limit, a database that accepts connections but never replies
# would keep the probe waiting for the driver's own timeout (60 seconds by default).
_READINESS_TIMEOUT_SECONDS = 3

# Features that are always part of the service. Plugins will be added to them later.
CORE_FEATURES: tuple[Feature, ...] = (auth_feature,)


def create_app(settings: Settings | None = None, features: Sequence[Feature] = CORE_FEATURES) -> FastAPI:
    """Build and configure the FastAPI application.

    Args:
        settings: Configuration to use. Loaded from the environment when omitted.
        features: Features to plug in. Tests pass their own small set instead of the default.

    Returns:
        A ready-to-serve application instance.
    """
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Configure logging and open the database pool when the server starts; undo both when it stops."""
        configure_logging(settings)
        database = Database(settings)
        app.state.database = database
        logger.info("onsite-floor started (log level: %s, format: %s)", settings.log_level, settings.log_format)
        if not settings.cookie_secure:
            logger.warning(
                "COOKIE_SECURE is off: the session cookie is sent over plain HTTP, so the password and the token can "
                "be read by anyone on the network. Use it only in an isolated trusted network; put TLS in front of "
                "the service otherwise"
            )
        yield
        await database.dispose()
        logger.info("onsite-floor stopped")

    app = FastAPI(
        title="onsite-floor",
        debug=settings.fastapi_debug_mode,
        lifespan=lifespan,
        responses=COMMON_ERROR_RESPONSES,
    )
    app.state.settings = settings
    add_exception_handlers(app)
    app.add_middleware(RequestContextMiddleware, access_log=settings.access_log)

    @app.get("/api/health", tags=["system"])
    async def health() -> dict[str, str]:
        """Report that the service is up."""
        return {"status": "ok"}

    @app.get(
        "/api/health/ready",
        tags=["system"],
        responses={
            503: {"model": ErrorResponse, "description": "The database is unreachable (`DATABASE_UNAVAILABLE`)"}
        },
    )
    async def ready(session: SessionDep) -> dict[str, str]:
        """Report that the service can do its work: the database answers a trivial query."""
        try:
            async with asyncio.timeout(_READINESS_TIMEOUT_SECONDS):
                await session.execute(text("SELECT 1"))
        except (OSError, SQLAlchemyError) as error:
            # `OSError` covers a refused connection and a timeout; `SQLAlchemyError` covers errors the database reports
            # itself, such as a wrong password. Only the kind of error is logged: its text may contain the address.
            logger.warning("readiness check failed: %s", type(error).__name__)
            raise ServiceUnavailableException("Database is unavailable", "DATABASE_UNAVAILABLE") from error
        return {"status": "ok"}

    for feature in features:
        app.include_router(feature.router)

    return app


app = create_app()
