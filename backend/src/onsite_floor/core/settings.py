"""Application settings loaded from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# SQLAlchemy reads the driver from the part after the plus sign; the application is written for asyncpg.
_DATABASE_URL_PREFIX = "postgresql+asyncpg://"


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
    database_url: SecretStr = SecretStr("postgresql+asyncpg://onsite_floor:onsite_floor@localhost:5432/onsite_floor")

    @field_validator("database_url")
    @classmethod
    def _check_database_url(cls, value: SecretStr) -> SecretStr:
        """Refuse a URL that SQLAlchemy would open with a driver this application does not use."""
        if not value.get_secret_value().startswith(_DATABASE_URL_PREFIX):
            msg = f"database URL must start with {_DATABASE_URL_PREFIX!r} (PostgreSQL through the asyncpg driver)"
            raise ValueError(msg)
        return value


@lru_cache
def get_settings() -> Settings:
    """Return the settings, reading the environment only once.

    Returns:
        The cached `Settings` instance.
    """
    return Settings()
