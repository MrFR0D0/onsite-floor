"""Signing in: checking a login and a password."""

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta

from onsite_floor.core.utils import utc_now
from onsite_floor.features.auth.domain.exceptions import InvalidCredentialsException, TooManyFailedLoginsException
from onsite_floor.features.auth.domain.login_throttle import LoginThrottle
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.unit_of_work import AuthUnitOfWork
from onsite_floor.features.auth.domain.user import LOCAL_AUTH_SOURCE, User, normalize_login


class LoginInteractor:
    """The operation "a person gives a login and a password": it finds the user and checks the password.

    It answers only "who is this" and does not start a session: what happens after a successful check is decided by
    the code that calls it.
    """

    def __init__(
        self,
        uow: AuthUnitOfWork,
        hasher: PasswordHasher,
        throttle: LoginThrottle,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        """Remember what the operation works with.

        Args:
            uow: The unit of work to read the user and to count the wrong attempts with.
            hasher: Checks the password.
            throttle: The rules of the pauses after wrong attempts.
            now: Gives the current time; tests pass a clock of their own.
        """
        self._uow = uow
        self._hasher = hasher
        self._throttle = throttle
        self._now = now

    async def execute(self, login: str, password: str) -> User:
        """Check the login and the password.

        Args:
            login: The login as the person typed it; it is normalized here.
            password: The password as the person typed it.

        Returns:
            The user who signed in.

        Raises:
            InvalidCredentialsException: For every kind of refusal, always the same, so that the answer does not
                tell which logins exist.
            TooManyFailedLoginsException: When the pause after the earlier wrong attempts is not over. The password
                is not checked then, so even the right one is refused.
        """
        login = normalize_login(login)
        user = await self._check_password(await self._start_attempt(login), password)
        async with self._uow:
            await self._uow.failed_logins.delete(login)
            await self._uow.commit()
        return user

    async def _start_attempt(self, login: str) -> User | None:
        """Refuse the attempt if it comes during a pause; otherwise count it and find the user.

        The attempt is counted as a wrong one before the password is checked, and the count is removed if the password
        is right. Counting afterwards would let a hundred attempts sent at once through before the first is counted.
        """
        # The transaction ends before the password is checked: that takes tens of milliseconds, and neither the
        # database connection nor the other attempts with this login must wait for it.
        async with self._uow:
            failed = await self._uow.failed_logins.get_for_update(login)
            now = self._now()  # after the line above, which may have waited for another attempt
            time_to_wait = self._throttle.time_to_wait(failed, now)
            if time_to_wait > timedelta(0):
                raise TooManyFailedLoginsException(retry_after=time_to_wait)
            await self._uow.failed_logins.save(login, self._throttle.add_failure(failed, now))
            user = await self._uow.users.get_by_login(login)
            await self._uow.commit()
        return user

    async def _check_password(self, user: User | None, password: str) -> User:
        """Return the user if the password is his, and refuse in the same way for every other reason."""
        password_hash = user.password_hash if user is not None and user.auth_source == LOCAL_AUTH_SOURCE else None
        if user is None or password_hash is None:
            # Nothing to check against, but the refusal must take as long as a real check.
            await asyncio.to_thread(self._hasher.check_dummy, password)
            raise InvalidCredentialsException

        # A hash takes tens of milliseconds of the processor, so it is made in a thread and does not stop the server.
        password_is_right = await asyncio.to_thread(self._hasher.verify, password_hash, password)
        # The password is checked even for a user who is switched off, so that this refusal takes as long as the others.
        if not password_is_right or not user.is_active:
            raise InvalidCredentialsException
        return user
