"""Contract tests of the role repository: what the one in memory and the one in PostgreSQL must do alike.

The roles are made by migrations in the real application, so a test makes the ones it needs with `define_role`
before the work starts. The PostgreSQL run is skipped when the database is unreachable.
"""

import uuid

import pytest

from onsite_floor.features.auth.domain.exceptions import RoleNotFoundException
from onsite_floor.features.auth.domain.user import User
from tests.contract.conftest import AuthStorage


async def _save_a_user(storage: AuthStorage, login: str = "anna") -> uuid.UUID:
    """Commit a new user (the tables have foreign keys to `users`) and return his id."""
    user = User.create(login, "a-hash")
    async with storage.make_unit_of_work() as uow:
        await uow.users.add(user)
        await uow.commit()
    return user.id


async def _assign(storage: AuthStorage, user_id: uuid.UUID, *role_names: str) -> None:
    """Give the user the roles and commit."""
    async with storage.make_unit_of_work() as uow:
        for role_name in role_names:
            await uow.roles.assign(user_id, role_name)
        await uow.commit()


async def _roles_and_permissions(storage: AuthStorage, user_id: uuid.UUID) -> tuple[frozenset[str], frozenset[str]]:
    """What a unit of work of its own sees: the role names and the permissions of the user."""
    async with storage.make_unit_of_work() as uow:
        return await uow.roles.get_role_names(user_id), await uow.roles.get_permissions(user_id)


async def _assign_an_unknown_role(storage: AuthStorage, user_id: uuid.UUID) -> None:
    """Give a role that does not exist; `pytest.raises` needs the failing code in one statement."""
    async with storage.make_unit_of_work() as uow:
        await uow.roles.assign(user_id, "ghost")


@pytest.mark.anyio
async def test_a_user_without_roles_has_no_permissions(auth_storage: AuthStorage) -> None:
    """Nobody is allowed anything until a role is given."""
    await auth_storage.define_role("viewer", ["equipment.read"])
    user_id = await _save_a_user(auth_storage)

    assert await _roles_and_permissions(auth_storage, user_id) == (frozenset(), frozenset())


@pytest.mark.anyio
async def test_a_role_gives_its_permissions_to_the_user(auth_storage: AuthStorage) -> None:
    """The user has the role and everything the role allows."""
    await auth_storage.define_role("viewer", ["equipment.read", "events.read"])
    user_id = await _save_a_user(auth_storage)

    await _assign(auth_storage, user_id, "viewer")

    assert await _roles_and_permissions(auth_storage, user_id) == (
        frozenset({"viewer"}),
        frozenset({"equipment.read", "events.read"}),
    )


@pytest.mark.anyio
async def test_the_permissions_of_several_roles_are_put_together(auth_storage: AuthStorage) -> None:
    """A permission that two roles share is counted once."""
    await auth_storage.define_role("viewer", ["equipment.read"])
    await auth_storage.define_role("technologist", ["equipment.read", "equipment.write"])
    user_id = await _save_a_user(auth_storage)

    await _assign(auth_storage, user_id, "viewer", "technologist")

    assert await _roles_and_permissions(auth_storage, user_id) == (
        frozenset({"viewer", "technologist"}),
        frozenset({"equipment.read", "equipment.write"}),
    )


@pytest.mark.anyio
async def test_a_role_without_permissions_is_still_a_role(auth_storage: AuthStorage) -> None:
    """The user has the role, which allows nothing yet."""
    await auth_storage.define_role("empty", [])
    user_id = await _save_a_user(auth_storage)

    await _assign(auth_storage, user_id, "empty")

    assert await _roles_and_permissions(auth_storage, user_id) == (frozenset({"empty"}), frozenset())


@pytest.mark.anyio
async def test_a_role_of_one_user_is_not_seen_by_another(auth_storage: AuthStorage) -> None:
    """Roles belong to the user who was given them."""
    await auth_storage.define_role("viewer", ["equipment.read"])
    anna = await _save_a_user(auth_storage, "anna")
    boris = await _save_a_user(auth_storage, "boris")

    await _assign(auth_storage, anna, "viewer")

    assert await _roles_and_permissions(auth_storage, boris) == (frozenset(), frozenset())


@pytest.mark.anyio
async def test_giving_the_same_role_twice_changes_nothing(auth_storage: AuthStorage) -> None:
    """The second time is not an error, and the role is still given once."""
    await auth_storage.define_role("viewer", ["equipment.read"])
    user_id = await _save_a_user(auth_storage)
    await _assign(auth_storage, user_id, "viewer")

    await _assign(auth_storage, user_id, "viewer", "viewer")

    assert await _roles_and_permissions(auth_storage, user_id) == (
        frozenset({"viewer"}),
        frozenset({"equipment.read"}),
    )


@pytest.mark.anyio
async def test_a_role_that_does_not_exist_is_refused(auth_storage: AuthStorage) -> None:
    """A mistake in the name must not pass silently."""
    user_id = await _save_a_user(auth_storage)

    with pytest.raises(RoleNotFoundException):
        await _assign_an_unknown_role(auth_storage, user_id)


@pytest.mark.anyio
async def test_a_role_that_was_not_committed_is_not_given(auth_storage: AuthStorage) -> None:
    """Like everything else in the unit of work: no `commit()`, no role."""
    await auth_storage.define_role("viewer", ["equipment.read"])
    user_id = await _save_a_user(auth_storage)

    async with auth_storage.make_unit_of_work() as uow:
        await uow.roles.assign(user_id, "viewer")

    assert await _roles_and_permissions(auth_storage, user_id) == (frozenset(), frozenset())


@pytest.mark.anyio
async def test_the_user_sees_his_new_role_inside_the_operation(auth_storage: AuthStorage) -> None:
    """Before the commit the operation already sees what it did, and `rollback()` takes it back."""
    await auth_storage.define_role("viewer", ["equipment.read"])
    user_id = await _save_a_user(auth_storage)

    async with auth_storage.make_unit_of_work() as uow:
        await uow.roles.assign(user_id, "viewer")
        assert await uow.roles.get_role_names(user_id) == frozenset({"viewer"}), "the operation must see its own role"

        await uow.rollback()

        assert await uow.roles.get_role_names(user_id) == frozenset(), "rollback must take the role back"


@pytest.mark.anyio
async def test_a_role_is_held_only_when_somebody_has_it(auth_storage: AuthStorage) -> None:
    """A role nobody has, another role and a role that does not exist all give `False`."""
    await auth_storage.define_role("admin", ["*"])
    await auth_storage.define_role("viewer", [])
    user_id = await _save_a_user(auth_storage)
    await _assign(auth_storage, user_id, "viewer")

    async with auth_storage.make_unit_of_work() as uow:
        assert await uow.roles.is_held("viewer") is True
        assert await uow.roles.is_held("admin") is False, "nobody has this role yet"
        assert await uow.roles.is_held("ghost") is False, "there is no such role"
