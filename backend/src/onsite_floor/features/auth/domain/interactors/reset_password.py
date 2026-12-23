"""Giving a new password to a user who has forgotten his own."""

import asyncio

from onsite_floor.core.audit.entry import AuditEntry
from onsite_floor.features.auth.domain.audit_actions import AuthAction
from onsite_floor.features.auth.domain.exceptions import UserNotFoundException
from onsite_floor.features.auth.domain.passwords import PasswordHasher, new_temporary_password
from onsite_floor.features.auth.domain.unit_of_work import AuthUnitOfWork
from onsite_floor.features.auth.domain.user import normalize_login


class ResetPasswordInteractor:
    """The operation "replace a forgotten password with a random one"."""

    def __init__(self, uow: AuthUnitOfWork, hasher: PasswordHasher) -> None:
        """Remember what the operation works with."""
        self._uow = uow
        self._hasher = hasher

    async def execute(self, login: str) -> str:
        """Give the user a random password that he must change after the next sign-in.

        All his sessions end, and the pause after wrong attempts is lifted, so he can sign in at once.

        Returns:
            The password. It is not stored anywhere, so this is the only chance to show it.

        Raises:
            UserNotFoundException: When there is no user with this login.
        """
        login = normalize_login(login)
        password = new_temporary_password()
        password_hash = await asyncio.to_thread(self._hasher.hash, password)
        async with self._uow:
            user = await self._uow.users.get_by_login(login)
            if user is None:
                raise UserNotFoundException
            await self._uow.users.set_password(user.id, password_hash, must_change_password=True)
            await self._uow.sessions.delete_of_user(user.id)
            await self._uow.failed_logins.delete(login)
            # Nobody is signed in at the server, so there is no actor.
            await self._uow.audit.add(
                AuditEntry(action=AuthAction.PASSWORD_RESET, target_id=user.id, target_name=user.login)
            )
            await self._uow.commit()
        return password
