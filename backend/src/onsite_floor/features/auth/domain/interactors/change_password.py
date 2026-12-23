"""Changing one's own password."""

import asyncio
import uuid
from collections.abc import Callable
from datetime import datetime

from onsite_floor.core.audit.entry import AuditEntry
from onsite_floor.core.utils import utc_now
from onsite_floor.features.auth.domain.audit_actions import AuthAction
from onsite_floor.features.auth.domain.exceptions import (
    CurrentPasswordWrongException,
    InvalidCredentialsException,
    PasswordNotNewException,
    PasswordTooShortException,
)
from onsite_floor.features.auth.domain.interactors.login import LoginInteractor
from onsite_floor.features.auth.domain.login_throttle import LoginThrottle
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.unit_of_work import AuthUnitOfWork
from onsite_floor.features.auth.domain.user import User

MIN_PASSWORD_LENGTH = 12
"""The only rule about what a password is made of. A long one is hard to guess whatever it consists of, while a demand
for digits and special characters makes people write `Password1!`."""


class ChangePasswordInteractor:
    """The operation "a signed-in user replaces his password with a new one"."""

    def __init__(
        self,
        uow: AuthUnitOfWork,
        hasher: PasswordHasher,
        throttle: LoginThrottle,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        """Remember what the operation works with.

        Args:
            uow: The unit of work to save the password with.
            hasher: Checks the current password and makes the hash of the new one.
            throttle: The rules of the pauses after wrong attempts.
            now: Gives the current time; tests pass a clock of their own.
        """
        self._uow = uow
        self._hasher = hasher
        self._login = LoginInteractor(uow, hasher, throttle, now)

    async def execute(self, user: User, session_id: uuid.UUID, current_password: str, new_password: str) -> None:
        """Replace the password and end the sessions of the user on all other devices.

        Args:
            user: The user who is signed in.
            session_id: The session he is using now; it goes on.
            current_password: The password he has now. It is asked for so that a stranger at a computer left unlocked
                cannot take the account over.
            new_password: The password he wants.

        Raises:
            PasswordTooShortException: When the new password is shorter than `MIN_PASSWORD_LENGTH`.
            PasswordNotNewException: When the new password is the current one.
            CurrentPasswordWrongException: When the current password is wrong.
            TooManyFailedLoginsException: When there were too many wrong attempts, here or at signing in.
        """
        if len(new_password) < MIN_PASSWORD_LENGTH:
            raise PasswordTooShortException
        if new_password == current_password:
            raise PasswordNotNewException
        try:
            # The same check as at signing in, with the same count of mistakes: otherwise this would be a way to guess
            # the password without the pauses.
            await self._login.execute(user.login, current_password, failure_action=AuthAction.PASSWORD_CHANGE_FAILED)
        except InvalidCredentialsException:
            raise CurrentPasswordWrongException from None

        password_hash = await asyncio.to_thread(self._hasher.hash, new_password)
        async with self._uow:
            await self._uow.users.set_password(user.id, password_hash, must_change_password=False)
            await self._uow.sessions.delete_of_user(user.id, except_id=session_id)
            await self._uow.audit.add(
                AuditEntry(action=AuthAction.PASSWORD_CHANGED, actor_id=user.id, actor_name=user.login)
            )
            await self._uow.commit()
