"""Tests for how settings are loaded and validated."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from onsite_floor.core.settings import MigrationSettings, Settings, get_settings


def test_defaults_when_nothing_is_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without any environment variable or `.env` file, `debug` is off."""
    monkeypatch.delenv("ONSITE_FLOOR_FASTAPI_DEBUG_MODE", raising=False)

    settings = Settings(_env_file=None)

    assert settings.fastapi_debug_mode is False, "debug must default to False when nothing is configured"


def test_reads_environment_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    """A variable with the `ONSITE_FLOOR_` prefix fills the matching field."""
    monkeypatch.setenv("ONSITE_FLOOR_FASTAPI_DEBUG_MODE", "true")

    settings = Settings(_env_file=None)

    assert settings.fastapi_debug_mode is True, "ONSITE_FLOOR_FASTAPI_DEBUG_MODE from the environment must be applied"


def test_reads_env_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Values from a `.env` file are used when no environment variable is set."""
    monkeypatch.delenv("ONSITE_FLOOR_FASTAPI_DEBUG_MODE", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("ONSITE_FLOOR_FASTAPI_DEBUG_MODE=true\n")

    settings = Settings(_env_file=env_file)

    assert settings.fastapi_debug_mode is True, "A value from the .env file must be applied"


def test_environment_variable_overrides_env_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Priority rule: a real environment variable wins over the same key in `.env`.

    This lets a server override local file values without editing the file.
    """
    env_file = tmp_path / ".env"
    env_file.write_text("ONSITE_FLOOR_FASTAPI_DEBUG_MODE=true\n")
    monkeypatch.setenv("ONSITE_FLOOR_FASTAPI_DEBUG_MODE", "false")

    settings = Settings(_env_file=env_file)

    assert settings.fastapi_debug_mode is False, "A real environment variable must win over the .env file"


def test_rejects_invalid_value(monkeypatch: pytest.MonkeyPatch) -> None:
    """A value that cannot be read as a boolean stops startup with a validation error.

    A typo in configuration should fail loudly at launch, not surprise us later.
    """
    monkeypatch.setenv("ONSITE_FLOOR_FASTAPI_DEBUG_MODE", "maybe")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_logging_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without configuration, logs are readable text at INFO level."""
    monkeypatch.delenv("ONSITE_FLOOR_LOG_LEVEL", raising=False)
    monkeypatch.delenv("ONSITE_FLOOR_LOG_FORMAT", raising=False)

    settings = Settings(_env_file=None)

    assert settings.log_level == "INFO", "log level must default to INFO"
    assert settings.log_format == "text", "log format must default to text"


def test_reads_logging_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    """Level and format can be changed through environment variables."""
    monkeypatch.setenv("ONSITE_FLOOR_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("ONSITE_FLOOR_LOG_FORMAT", "json")

    settings = Settings(_env_file=None)

    assert settings.log_level == "DEBUG", "ONSITE_FLOOR_LOG_LEVEL from the environment must be applied"
    assert settings.log_format == "json", "ONSITE_FLOOR_LOG_FORMAT from the environment must be applied"


@pytest.mark.parametrize(
    ("variable", "value"),
    [("ONSITE_FLOOR_LOG_LEVEL", "LOUD"), ("ONSITE_FLOOR_LOG_FORMAT", "xml")],
)
def test_rejects_unknown_logging_value(monkeypatch: pytest.MonkeyPatch, variable: str, value: str) -> None:
    """A level or format outside the allowed list stops startup instead of being silently ignored."""
    monkeypatch.setenv(variable, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_access_log_is_on_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without configuration every request is written to the access log."""
    monkeypatch.delenv("ONSITE_FLOOR_ACCESS_LOG", raising=False)

    assert Settings(_env_file=None).access_log is True, "the access log must default to on"


def test_access_log_can_be_switched_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """`ONSITE_FLOOR_ACCESS_LOG=false` turns the access log off."""
    monkeypatch.setenv("ONSITE_FLOOR_ACCESS_LOG", "false")

    assert Settings(_env_file=None).access_log is False, "ONSITE_FLOOR_ACCESS_LOG from the environment must be applied"


def test_database_url_defaults_to_the_compose_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without configuration both URLs point to the database that `docker compose up -d db` starts.

    The service signs in with limited rights, and only the migrations as the owner.
    """
    monkeypatch.delenv("ONSITE_FLOOR_DATABASE_URL", raising=False)
    monkeypatch.delenv("ONSITE_FLOOR_MIGRATION_DATABASE_URL", raising=False)

    service = Settings(_env_file=None).database_url.get_secret_value()
    migrations = MigrationSettings(_env_file=None).migration_database_url.get_secret_value()

    assert service == "postgresql+asyncpg://onsite_floor_app:onsite_floor_app@localhost:5432/onsite_floor", (
        "the default database URL must match the role that compose.yaml creates for the service"
    )
    assert migrations == "postgresql+asyncpg://onsite_floor:onsite_floor@localhost:5432/onsite_floor", (
        "the default URL of the migrations must match the owner in compose.yaml"
    )


def test_reads_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """The URL can be set through an environment variable, for example on a server."""
    monkeypatch.setenv("ONSITE_FLOOR_DATABASE_URL", "postgresql+asyncpg://app:pw@db.internal:5433/floor")

    url = Settings(_env_file=None).database_url.get_secret_value()

    assert url == "postgresql+asyncpg://app:pw@db.internal:5433/floor", "ONSITE_FLOOR_DATABASE_URL must be applied"


def test_database_password_is_not_printed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Printing the settings (a log line, a traceback, the debug page) must not reveal the password."""
    monkeypatch.setenv("ONSITE_FLOOR_DATABASE_URL", "postgresql+asyncpg://app:hunter2-secret@localhost/floor")

    settings = Settings(_env_file=None)

    assert "hunter2-secret" not in repr(settings), "repr(settings) must hide the database password"
    assert "hunter2-secret" not in str(settings), "str(settings) must hide the database password"


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://app:hunter2-secret@localhost/floor",
        "postgres://app:hunter2-secret@localhost/floor",
        "mysql://app:hunter2-secret@localhost/f",
        "hunter2-secret",
    ],
)
def test_rejects_database_url_for_another_driver(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    """A URL that does not select the asyncpg driver stops startup, and the error does not repeat the password."""
    monkeypatch.setenv("ONSITE_FLOOR_DATABASE_URL", url)

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    message = str(error.value)
    assert "postgresql+asyncpg://" in message, "the error must say which URL format is expected"
    assert "hunter2-secret" not in message, "the error must not contain the rejected URL"


def test_migrations_have_an_address_of_their_own(monkeypatch: pytest.MonkeyPatch) -> None:
    """The two addresses are set apart, and the settings of the service do not know the one of the migrations."""
    monkeypatch.setenv("ONSITE_FLOOR_DATABASE_URL", "postgresql+asyncpg://app:pw@localhost/floor")
    monkeypatch.setenv("ONSITE_FLOOR_MIGRATION_DATABASE_URL", "postgresql+asyncpg://owner:owner-secret@localhost/floor")

    service, migrations = Settings(_env_file=None), MigrationSettings(_env_file=None)

    assert service.database_url.get_secret_value() == "postgresql+asyncpg://app:pw@localhost/floor"
    assert migrations.migration_database_url.get_secret_value() == (
        "postgresql+asyncpg://owner:owner-secret@localhost/floor"
    )
    assert "migration_database_url" not in Settings.model_fields, "the service must not read the owner's password"
    assert "owner-secret" not in repr(migrations), "repr(settings) must hide the database password"


def test_rejects_migration_url_for_another_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    """The address of the migrations is checked by the same rule, and the error does not repeat the password."""
    monkeypatch.setenv("ONSITE_FLOOR_MIGRATION_DATABASE_URL", "postgresql://owner:hunter2-secret@localhost/floor")

    with pytest.raises(ValidationError) as error:
        MigrationSettings(_env_file=None)

    assert "postgresql+asyncpg://" in str(error.value), "the error must say which URL format is expected"
    assert "hunter2-secret" not in str(error.value), "the error must not contain the rejected URL"


def test_get_settings_is_cached() -> None:
    """`get_settings` reads the environment once and returns the same object afterwards."""
    get_settings.cache_clear()

    assert get_settings() is get_settings(), "get_settings must return the same cached object"


def test_session_limits_default_to_two_hours_idle_and_twelve_in_all() -> None:
    """The defaults suit a working shift: a user who steps away for two hours signs in again; a day never passes."""
    settings = Settings(_env_file=None)

    assert settings.session_idle_timeout_minutes == 120, "the default idle timeout must be two hours"
    assert settings.session_max_age_minutes == 720, "the default maximum age must be twelve hours"


def test_session_limits_can_be_set_through_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both limits come from the environment."""
    monkeypatch.setenv("ONSITE_FLOOR_SESSION_IDLE_TIMEOUT_MINUTES", "30")
    monkeypatch.setenv("ONSITE_FLOOR_SESSION_MAX_AGE_MINUTES", "480")

    settings = Settings(_env_file=None)

    assert settings.session_idle_timeout_minutes == 30, "the idle timeout from the environment must be applied"
    assert settings.session_max_age_minutes == 480, "the maximum age from the environment must be applied"


@pytest.mark.parametrize(
    ("idle", "max_age"),
    [(0, 720), (-5, 720), (120, 0), (121, 120)],
)
def test_nonsense_session_limits_are_refused(idle: int, max_age: int) -> None:
    """A limit of zero or less, and an idle timeout longer than the whole lifetime, stop the application at start."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, session_idle_timeout_minutes=idle, session_max_age_minutes=max_age)


def test_login_pauses_default_to_five_attempts_and_fifteen_minutes() -> None:
    """The defaults forgive a few typos and leave a guessing program about a hundred attempts a day."""
    settings = Settings(_env_file=None)

    assert settings.login_attempts_before_pause == 5, "the pauses must start at the fifth mistake by default"
    assert settings.login_max_pause_minutes == 15, "the longest pause must be fifteen minutes by default"


def test_login_pauses_can_be_set_through_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both numbers come from the environment."""
    monkeypatch.setenv("ONSITE_FLOOR_LOGIN_ATTEMPTS_BEFORE_PAUSE", "3")
    monkeypatch.setenv("ONSITE_FLOOR_LOGIN_MAX_PAUSE_MINUTES", "60")

    settings = Settings(_env_file=None)

    assert settings.login_attempts_before_pause == 3, "the number of attempts from the environment must be applied"
    assert settings.login_max_pause_minutes == 60, "the longest pause from the environment must be applied"


@pytest.mark.parametrize(("attempts", "minutes"), [(0, 15), (21, 15), (5, 0), (5, 1441)])
def test_login_pauses_that_switch_the_protection_off_are_refused(attempts: int, minutes: int) -> None:
    """Numbers outside the bounds stop the application at start."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, login_attempts_before_pause=attempts, login_max_pause_minutes=minutes)
