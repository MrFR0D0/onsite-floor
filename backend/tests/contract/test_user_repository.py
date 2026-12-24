"""Contract tests of the user repository: what every implementation must do in the same way.

The tests run on every implementation listed in the `open_repository` fixture: the one in memory and the one in
PostgreSQL. The same checks passing on both prove that the fast fake and the real thing agree. The PostgreSQL run is
skipped when the database is unreachable, like every test that needs it.
"""

import dataclasses
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import pytest

from onsite_floor.core.database import Database
from onsite_floor.features.auth.data.memory import MemoryUserRepository
from onsite_floor.features.auth.data.postgres import PostgresUserRepository
from onsite_floor.features.auth.domain.exceptions import LoginTakenException, UserNotFoundException
from onsite_floor.features.auth.domain.repositories import UserRepository
from onsite_floor.features.auth.domain.user import User

type RepositoryOpener = Callable[[], AbstractAsyncContextManager[UserRepository]]


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.db)])
def open_repository(request: pytest.FixtureRequest) -> RepositoryOpener:
    """A way to get a repository without users, once for each implementation.

    It is a plain function, not an async fixture: the database fixture is requested only for PostgreSQL, and pytest
    cannot request an async fixture from inside another one.
    """
    if request.param == "memory":

        @asynccontextmanager
        async def open_memory() -> AsyncIterator[UserRepository]:
            yield MemoryUserRepository()

        return open_memory

    database: Database = request.getfixturevalue("application_database")

    @asynccontextmanager
    async def open_postgres() -> AsyncIterator[UserRepository]:
        # The session is never committed: the rows live in its transaction, and closing the session undoes them.
        async with database.session_factory() as session:
            yield PostgresUserRepository(session)

    return open_postgres


@pytest.fixture
async def repository(open_repository: RepositoryOpener) -> AsyncIterator[UserRepository]:
    """A repository without users."""
    async with open_repository() as opened:
        yield opened


@pytest.mark.anyio
async def test_a_saved_user_can_be_found_by_login(repository: UserRepository) -> None:
    """What was added comes back unchanged."""
    user = User.create("anna", "hash")

    await repository.add(user)

    assert await repository.get_by_login("anna") == user, "the user must be found by his login, as he was saved"


@pytest.mark.anyio
async def test_an_unknown_login_gives_nothing(repository: UserRepository) -> None:
    """Not finding a user is a normal answer, not an error."""
    await repository.add(User.create("anna", "hash"))

    assert await repository.get_by_login("boris") is None, "a login nobody has must give None"


@pytest.mark.anyio
async def test_the_login_is_taken_by_the_first_user(repository: UserRepository) -> None:
    """A second user with the same login is refused, and the first one stays as he was."""
    first = User.create("anna", "hash-1")
    await repository.add(first)

    with pytest.raises(LoginTakenException):
        await repository.add(User.create("anna", "hash-2"))

    assert await repository.get_by_login("anna") == first, "the refused user must not replace the first one"


@pytest.mark.anyio
async def test_a_user_without_a_password_hash_can_be_saved(repository: UserRepository) -> None:
    """A user of an external service has no hash here."""
    user = User.create("sso-user", None)

    await repository.add(user)

    assert await repository.get_by_login("sso-user") == user, "a user without a hash must be saved and found"


@pytest.mark.anyio
async def test_a_saved_user_can_be_found_by_id(repository: UserRepository) -> None:
    """The id is the other way to find a user: the one a session knows."""
    user = User.create("anna", "hash")
    await repository.add(user)

    assert await repository.get_by_id(user.id) == user, "the user must be found by his id, as he was saved"


@pytest.mark.anyio
async def test_an_unknown_id_gives_nothing(repository: UserRepository) -> None:
    """Not finding a user by id is a normal answer too."""
    await repository.add(User.create("anna", "hash"))

    assert await repository.get_by_id(uuid.uuid7()) is None, "an id nobody has must give None"


@pytest.mark.anyio
async def test_a_new_password_replaces_the_old_one_and_nothing_else(open_repository: RepositoryOpener) -> None:
    """The hash and the duty to change it are replaced; the rest, and the other users, stay as they were."""
    anna = dataclasses.replace(User.create("anna", "old-hash", must_change_password=True), is_active=False)
    boris = User.create("boris", "boris-hash")
    async with open_repository() as repository:
        await repository.add(anna)
        await repository.add(boris)

        await repository.set_password(anna.id, "new-hash", must_change_password=False)

        expected = dataclasses.replace(anna, password_hash="new-hash", must_change_password=False)  # noqa: S106
        assert await repository.get_by_id(anna.id) == expected
        assert await repository.get_by_login("anna") == expected
        assert await repository.get_by_id(boris.id) == boris, "another user must not change"


@pytest.mark.anyio
async def test_a_password_for_a_user_who_does_not_exist_is_refused(open_repository: RepositoryOpener) -> None:
    """Otherwise the caller would think that the password was changed."""
    async with open_repository() as repository:
        with pytest.raises(UserNotFoundException):
            await repository.set_password(uuid.uuid7(), "new-hash", must_change_password=False)
