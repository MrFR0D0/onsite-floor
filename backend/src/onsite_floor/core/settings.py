"""Application settings loaded from environment variables."""

from functools import lru_cache
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# SQLAlchemy reads the driver from the part after the plus sign; the application is written for asyncpg.
_DATABASE_URL_PREFIX = "postgresql+asyncpg://"


def _check_database_url(value: SecretStr) -> SecretStr:
    """Refuse a URL that SQLAlchemy would open with a driver this application does not use."""
    if not value.get_secret_value().startswith(_DATABASE_URL_PREFIX):
        msg = f"database URL must start with {_DATABASE_URL_PREFIX!r} (PostgreSQL through the asyncpg driver)"
        raise ValueError(msg)
    return value


type DatabaseUrl = Annotated[SecretStr, AfterValidator(_check_database_url)]
"""The address of a PostgreSQL database. It contains a password, so it is never printed."""


class Settings(BaseSettings):
    """Runtime configuration.

    Every field can be set through an environment variable with the `ONSITE_FLOOR_` prefix
    (for example `ONSITE_FLOOR_FASTAPI_DEBUG_MODE=true`) or through a `.env` file in the working directory.
    """

    # `hide_input_in_errors` keeps rejected values (a database URL contains the password) out of error messages.
    model_config = SettingsConfigDict(
        env_prefix="ONSITE_FLOOR_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    fastapi_debug_mode: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["text", "json"] = "text"
    access_log: bool = True
    # The default matches the throw-away database from `compose.yaml`. Real deployments must override it.
    # The role in it has only the rights that the migrations grant. The owner of the tables does not belong here.
    database_url: DatabaseUrl = SecretStr(
        "postgresql+asyncpg://onsite_floor_app:onsite_floor_app@localhost:5432/onsite_floor"
    )

    # How long a signed-in user may do nothing (every request starts the count again), and how long a session may
    # live in all, however busy the user is. The first limit that is reached ends the session.
    session_idle_timeout_minutes: int = Field(default=120, gt=0)
    session_max_age_minutes: int = Field(default=720, gt=0)

    # The protection against guessing passwords: which wrong attempt in a row starts the pauses, and how long a pause
    # may grow. The bounds keep a typo from switching the protection off or locking people out for days.
    login_attempts_before_pause: int = Field(default=5, ge=1, le=20)
    login_max_pause_minutes: int = Field(default=15, ge=1, le=1440)

    # The cookie that holds the session token is sent by the browser only over HTTPS when this is true (and it is
    # then named `__Host-session`). Turn it off only for a network without TLS that nobody untrusted can reach: over
    # plain HTTP the password and the token travel in the clear. The right fix is TLS in front of the service.
    cookie_secure: bool = True

    @model_validator(mode="after")
    def _check_session_limits(self) -> Self:
        """Refuse an idle timeout that is longer than the whole lifetime: it could never be reached."""
        if self.session_idle_timeout_minutes > self.session_max_age_minutes:
            msg = "the session idle timeout must not be longer than the maximum age of a session"
            raise ValueError(msg)
        return self


class MigrationSettings(BaseSettings):
    """The configuration that only the migrations need (see `migrations/env.py`).

    It is not a part of `Settings` on purpose. The migrations sign in to the database as the owner of the tables, who
    may do anything with them. The service must not know that password, so it never reads this class.
    """

    model_config = SettingsConfigDict(
        env_prefix="ONSITE_FLOOR_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    # The default matches the throw-away database from `compose.yaml`. Real deployments must override it.
    migration_database_url: DatabaseUrl = SecretStr(
        "postgresql+asyncpg://onsite_floor:onsite_floor@localhost:5432/onsite_floor"
    )


@lru_cache
def get_settings() -> Settings:
    """Return the settings, reading the environment only once.

    Returns:
        The cached `Settings` instance.
    """
    return Settings()
