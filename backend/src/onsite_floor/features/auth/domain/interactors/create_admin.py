"""Creating the first administrator."""

import asyncio

from onsite_floor.core.audit.entry import AuditEntry
from onsite_floor.features.auth.domain.audit_actions import AuthAction
from onsite_floor.features.auth.domain.passwords import PasswordHasher, new_temporary_password
from onsite_floor.features.auth.domain.unit_of_work import AuthUnitOfWork
from onsite_floor.features.auth.domain.user import User

ADMIN_ROLE = "admin"
"""The role that may do everything. It is made by a migration."""


class CreateAdminInteractor:
    """The operation "make a user who can manage a service that has no users yet"."""

    def __init__(self, uow: AuthUnitOfWork, hasher: PasswordHasher) -> None:
        """Remember what the operation works with."""
        self._uow = uow
        self._hasher = hasher

    async def execute(self, login: str) -> str | None:
        """Create a user with the role `admin` and a random password that he must change after the first sign-in.

        If somebody has the role already, nothing is done, so the operation can run at every start of the service.

        Returns:
            The password. It is not stored anywhere, so this is the only chance to show it. `None` when there is an
            administrator already.

        Raises:
            LoginTakenException: When a user who is not an administrator has this login.
            RoleNotFoundException: When there is no role `admin`: the migrations were not applied.
        """
        password = new_temporary_password()
        password_hash = await asyncio.to_thread(self._hasher.hash, password)
        async with self._uow:
            if await self._uow.roles.is_held(ADMIN_ROLE):
                return None
            user = User.create(login, password_hash, must_change_password=True)
            await self._uow.users.add(user)
            await self._uow.roles.assign(user.id, ADMIN_ROLE)
            # Nobody is signed in at the server, so there is no actor.
            await self._uow.audit.add(
                AuditEntry(action=AuthAction.ADMIN_CREATED, target_id=user.id, target_name=user.login)
            )
            await self._uow.commit()
        return password
