"""Tests of the migrations against a real PostgreSQL.

Every test creates a database of its own and runs Alembic against it as a separate process, the same way it is run
in a terminal. The working database stays untouched: reverting a migration drops the extension, and a test that
fails in the middle must not leave the shared database without it.
"""

import asyncio
from collections.abc import Iterator

import pytest

from onsite_floor.core.settings import Settings
from tests.db.helpers import (
    applied_revisions,
    execute_without_transaction,
    extensions,
    fetch_first_column,
    run_alembic,
    temporary_database,
)

pytestmark = pytest.mark.db


@pytest.fixture
def empty_database_url(database_settings: Settings) -> Iterator[str]:
    """The address of a new database with nothing in it, dropped after the test."""
    working_database_url = database_settings.database_url.get_secret_value()
    with temporary_database(working_database_url, "onsite_floor_migration_test") as url:
        yield url


def test_migrations_can_be_applied_reverted_and_applied_again(empty_database_url: str) -> None:
    """The whole life of the migrations: apply, revert, apply again, and the database follows each step."""
    head = run_alembic(empty_database_url, "heads").split()[0]
    assert "timescaledb" not in extensions(empty_database_url), "the test database must start without the extension"

    run_alembic(empty_database_url, "upgrade", "head")
    assert "timescaledb" in extensions(empty_database_url), "upgrade must enable the extension"
    assert applied_revisions(empty_database_url) == [head], "upgrade must record the latest migration"

    run_alembic(empty_database_url, "downgrade", "base")
    assert "timescaledb" not in extensions(empty_database_url), "downgrade must disable the extension"
    assert applied_revisions(empty_database_url) == [], "downgrade must clear the record"

    run_alembic(empty_database_url, "upgrade", "head")
    assert "timescaledb" in extensions(empty_database_url), "a second upgrade must enable the extension again"
    assert applied_revisions(empty_database_url) == [head], "a second upgrade must record the migration again"


def test_upgrade_works_when_the_extension_is_already_enabled(empty_database_url: str) -> None:
    """The image enables the extension in the working database, so the migration meets it already there."""
    asyncio.run(execute_without_transaction(empty_database_url, "CREATE EXTENSION timescaledb"))

    run_alembic(empty_database_url, "upgrade", "head")

    assert "timescaledb" in extensions(empty_database_url), "the extension must stay enabled"
    assert applied_revisions(empty_database_url) != [], "the migration must be recorded even if it had nothing to do"


def test_migrations_match_the_models(empty_database_url: str) -> None:
    """After all migrations the database looks exactly as the models describe it.

    `alembic check` compares the two and fails if a model was changed without a migration. The test makes the same
    check that runs in CI, so a developer sees the problem before the push.
    """
    run_alembic(empty_database_url, "upgrade", "head")

    output = run_alembic(empty_database_url, "check")

    assert "No new upgrade operations detected" in output, f"models and migrations disagree:\n{output}"


def test_the_application_role_has_no_special_rights(empty_database_url: str) -> None:
    """The migrations bring the role of the service, and it is an ordinary one: no superuser, no way around the rules.

    Whether it may sign in is not checked: the migration does not allow it, but the installation does, and the role is
    one for the whole server.
    """
    run_alembic(empty_database_url, "upgrade", "head")

    special_rights = asyncio.run(
        fetch_first_column(
            empty_database_url,
            "SELECT rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls "
            "FROM pg_roles WHERE rolname = 'onsite_floor_app'",
        )
    )

    assert special_rights == ["False"], "the role must exist and have none of the special rights"


def test_the_administrator_role_exists_after_the_migrations(empty_database_url: str) -> None:
    """A fresh database already has the administrator role with the permission to do everything.

    The test database fixture empties the tables before each test, so this is the only place where the seed is seen.
    """
    run_alembic(empty_database_url, "upgrade", "head")

    roles = asyncio.run(fetch_first_column(empty_database_url, "SELECT name || ':' || is_system FROM roles"))
    permissions = asyncio.run(fetch_first_column(empty_database_url, "SELECT permission FROM role_permissions"))

    assert roles == ["admin:true"], "the only seeded role is the system role `admin`"
    assert permissions == ["*"], "the administrator holds the single permission `*`"


def test_the_administrator_role_is_removed_by_the_downgrade(empty_database_url: str) -> None:
    """Reverting the seed migration takes the role away together with its permissions."""
    run_alembic(empty_database_url, "upgrade", "head")

    # The revision just before the seed, by its number: "one step back" would mean another migration later.
    run_alembic(empty_database_url, "downgrade", "467d08be61e3")

    roles = asyncio.run(fetch_first_column(empty_database_url, "SELECT name FROM roles"))
    permissions = asyncio.run(fetch_first_column(empty_database_url, "SELECT permission FROM role_permissions"))
    assert roles == [], "the downgrade must remove the role"
    assert permissions == [], "the permissions must go away with the role"
