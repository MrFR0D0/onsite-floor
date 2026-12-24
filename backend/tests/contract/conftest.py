"""Fixtures shared by the contract tests of the `auth` feature."""

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass

import pytest
from sqlalchemy import text

from onsite_floor.core.database import Database
from onsite_floor.features.auth.data.memory import MemoryAuthStorage
from onsite_floor.features.auth.data.postgres import SqlAuthUnitOfWork
from onsite_floor.features.auth.domain.unit_of_work import AuthUnitOfWork

type UnitOfWorkFactory = Callable[[], AuthUnitOfWork]
type RoleDefiner = Callable[[str, Iterable[str]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class AuthStorage:
    """An empty storage of the `auth` feature, in memory or in PostgreSQL, and the ways to work with it in a test."""

    make_unit_of_work: UnitOfWorkFactory
    """Start a new unit of work on the storage."""

    define_role: RoleDefiner
    """Create a role with the given permissions, the way a migration does it. The application cannot do it."""


async def _define_role_in_postgres(database: Database, name: str, permissions: Iterable[str]) -> None:
    """Insert a role and its permissions with plain SQL; the tables are empty in every test."""
    async with database.session_factory() as session:
        result = await session.execute(text("INSERT INTO roles (name) VALUES (:name) RETURNING id"), {"name": name})
        role_id = result.scalar_one()
        for permission in permissions:
            await session.execute(
                text("INSERT INTO role_permissions (role_id, permission) VALUES (:role_id, :permission)"),
                {"role_id": role_id, "permission": permission},
            )
        await session.commit()


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.db)])
def auth_storage(request: pytest.FixtureRequest) -> AuthStorage:
    """An empty storage, once for each implementation."""
    if request.param == "memory":
        storage = MemoryAuthStorage()

        async def define_in_memory(name: str, permissions: Iterable[str]) -> None:
            storage.add_role(name, permissions)

        return AuthStorage(make_unit_of_work=storage.unit_of_work, define_role=define_in_memory)

    owner_database: Database = request.getfixturevalue("migrated_database")
    database: Database = request.getfixturevalue("application_database")

    async def define_in_postgres(name: str, permissions: Iterable[str]) -> None:
        await _define_role_in_postgres(owner_database, name, permissions)

    return AuthStorage(
        make_unit_of_work=lambda: SqlAuthUnitOfWork(database.session_factory),
        define_role=define_in_postgres,
    )


@pytest.fixture
def make_unit_of_work(auth_storage: AuthStorage) -> UnitOfWorkFactory:
    """A way to start a new unit of work on an empty storage, once for each implementation."""
    return auth_storage.make_unit_of_work
