"""Fixtures shared by the contract tests of the `auth` feature."""

from collections.abc import Callable

import pytest

from onsite_floor.core.database import Database
from onsite_floor.features.auth.data.memory import MemoryAuthStorage
from onsite_floor.features.auth.data.postgres import SqlAuthUnitOfWork
from onsite_floor.features.auth.domain.unit_of_work import AuthUnitOfWork

type UnitOfWorkFactory = Callable[[], AuthUnitOfWork]


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.db)])
def make_unit_of_work(request: pytest.FixtureRequest) -> UnitOfWorkFactory:
    """A way to start a new unit of work on an empty storage, once for each implementation."""
    if request.param == "memory":
        return MemoryAuthStorage().unit_of_work

    database: Database = request.getfixturevalue("migrated_database")
    return lambda: SqlAuthUnitOfWork(database.session_factory)
