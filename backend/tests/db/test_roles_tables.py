"""Tests of the tables of roles, permissions and the roles of users, as the migrations build them."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from onsite_floor.core.database import Database

pytestmark = pytest.mark.db


async def _add_role(session: AsyncSession, name: str = "technologist") -> uuid.UUID:
    """Insert a role by plain SQL, the way a migration would, and return its id."""
    result = await session.execute(text("INSERT INTO roles (name) VALUES (:name) RETURNING id"), {"name": name})
    role_id: uuid.UUID = result.scalar_one()
    return role_id


async def _add_user(session: AsyncSession, login: str = "anna") -> uuid.UUID:
    """Insert a user by plain SQL and return his id."""
    result = await session.execute(text("INSERT INTO users (login) VALUES (:login) RETURNING id"), {"login": login})
    user_id: uuid.UUID = result.scalar_one()
    return user_id


async def _grant(session: AsyncSession, role_id: uuid.UUID, permission: str) -> None:
    """Give a role a permission."""
    await session.execute(
        text("INSERT INTO role_permissions (role_id, permission) VALUES (:role_id, :permission)"),
        {"role_id": role_id, "permission": permission},
    )


@pytest.mark.anyio
async def test_a_role_gets_an_id_and_times_from_the_database_and_is_not_a_system_role_by_default(
    migrated_database: Database,
) -> None:
    """A role added by plain SQL gets the standard columns; the roles that the service needs are marked on purpose."""
    async with migrated_database.session_factory() as session:
        await _add_role(session)
        saved = (await session.execute(text("SELECT id, created_at, is_system FROM roles"))).mappings().one()

    assert saved["id"].version == 7, "the id must be a UUID version 7"
    assert saved["created_at"] is not None, "the database must set the creation time"
    assert saved["is_system"] is False, "a role is not a system role unless it is marked"


@pytest.mark.anyio
async def test_role_names_are_unique_and_in_lower_case(migrated_database: Database) -> None:
    """`Admin` and `admin` must not be two roles, and a name cannot be used twice."""
    async with migrated_database.session_factory() as session:
        await _add_role(session, "technologist")
        with pytest.raises(IntegrityError, match="uq_roles_name"):
            await _add_role(session, "technologist")

    async with migrated_database.session_factory() as session:
        with pytest.raises(IntegrityError, match="ck_roles_name_is_lowercase"):
            await _add_role(session, "Technologist")


@pytest.mark.anyio
@pytest.mark.parametrize("permission", ["*", "equipment.read", "events.write_batch", "a1.b2"])
async def test_valid_permission_codes_are_accepted(migrated_database: Database, permission: str) -> None:
    """The code is `<area>.<action>` in lower case, or `*` for everything."""
    async with migrated_database.session_factory() as session:
        role_id = await _add_role(session)
        await _grant(session, role_id, permission)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "permission", ["", "read", "Equipment.read", "equipment.Read", "a.b.c", "equipment.", ".read", "1a.b"]
)
async def test_malformed_permission_codes_are_refused(migrated_database: Database, permission: str) -> None:
    """A mistyped code would silently grant or deny nothing, so the table refuses it."""
    async with migrated_database.session_factory() as session:
        role_id = await _add_role(session)
        with pytest.raises(IntegrityError, match="ck_role_permissions_permission_format"):
            await _grant(session, role_id, permission)


@pytest.mark.anyio
async def test_a_role_has_each_permission_once_and_only_if_the_role_exists(migrated_database: Database) -> None:
    """The role and the code together are the key, and the role must exist."""
    async with migrated_database.session_factory() as session:
        role_id = await _add_role(session)
        await _grant(session, role_id, "equipment.read")
        with pytest.raises(IntegrityError, match="pk_role_permissions"):
            await _grant(session, role_id, "equipment.read")

    async with migrated_database.session_factory() as session:
        with pytest.raises(IntegrityError, match="fk_role_permissions_role_id_roles"):
            await _grant(session, uuid.uuid7(), "equipment.read")


@pytest.mark.anyio
async def test_the_permissions_go_away_with_their_role(migrated_database: Database) -> None:
    """Deleting a role deletes what it allowed."""
    async with migrated_database.session_factory() as session:
        role_id = await _add_role(session)
        await _grant(session, role_id, "equipment.read")

        await session.execute(text("DELETE FROM roles"))
        remaining = (await session.execute(text("SELECT count(*) FROM role_permissions"))).scalar_one()

    assert remaining == 0, "the permissions of a deleted role must be deleted with it"


@pytest.mark.anyio
async def test_a_user_has_each_role_once(migrated_database: Database) -> None:
    """A role is given to a user once, and both must exist."""
    async with migrated_database.session_factory() as session:
        role_id, user_id = await _add_role(session), await _add_user(session)
        query = text("INSERT INTO user_roles (user_id, role_id) VALUES (:user_id, :role_id)")
        await session.execute(query, {"user_id": user_id, "role_id": role_id})
        with pytest.raises(IntegrityError, match="pk_user_roles"):
            await session.execute(query, {"user_id": user_id, "role_id": role_id})

    async with migrated_database.session_factory() as session:
        role_id = await _add_role(session)
        with pytest.raises(IntegrityError, match="fk_user_roles_user_id_users"):
            await session.execute(
                text("INSERT INTO user_roles (user_id, role_id) VALUES (:user_id, :role_id)"),
                {"user_id": uuid.uuid7(), "role_id": role_id},
            )


@pytest.mark.anyio
async def test_the_roles_of_a_user_go_away_with_him_but_a_role_in_use_cannot_be_deleted(
    migrated_database: Database,
) -> None:
    """Deleting a user takes his roles off him; deleting a role that somebody has is refused."""
    async with migrated_database.session_factory() as session:
        role_id, user_id = await _add_role(session), await _add_user(session)
        await session.execute(
            text("INSERT INTO user_roles (user_id, role_id) VALUES (:user_id, :role_id)"),
            {"user_id": user_id, "role_id": role_id},
        )
        await session.commit()

        with pytest.raises(IntegrityError, match="fk_user_roles_role_id_roles"):
            await session.execute(text("DELETE FROM roles"))
        await session.rollback()

        await session.execute(text("DELETE FROM users"))
        remaining = (await session.execute(text("SELECT count(*) FROM user_roles"))).scalar_one()
        await session.execute(text("DELETE FROM roles"))

    assert remaining == 0, "the roles of a deleted user must be deleted with him"
