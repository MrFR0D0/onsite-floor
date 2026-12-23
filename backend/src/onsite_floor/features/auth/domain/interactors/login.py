"""Signing in: checking a login and a password."""

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta

from onsite_floor.core.audit.entry import AuditEntry
from onsite_floor.core.utils import utc_now
from onsite_floor.features.auth.domain.audit_actions import AuthAction
from onsite_floor.features.auth.domain.exceptions import InvalidCredentialsException, TooManyFailedLoginsException
from onsite_floor.features.auth.domain.login_throttle import FailedLogins, LoginThrottle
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

    async def execute(
        self, login: str, password: str, *, failure_action: AuthAction = AuthAction.SIGN_IN_FAILED
    ) -> User:
        """Check the login and the password.

        Args:
            login: The login as the person typed it; it is normalized here.
            password: The password as the person typed it.
            failure_action: How a refusal is called in the audit log.

        Returns:
            The user who signed in.

        Raises:
            InvalidCredentialsException: For every kind of refusal, always the same, so that the answer does not
                tell which logins exist. The real reason goes into the audit log.
            TooManyFailedLoginsException: When the pause after the earlier wrong attempts is not over. The password
                is not checked then, so even the right one is refused.
        """
        login = normalize_login(login)
        user, failed = await self._start_attempt(login)
        reason = await self._why_refused(user, password)
        if user is None or reason is not None:
            await self._record_refusal(failure_action, user, reason, failed)
            raise InvalidCredentialsException
        async with self._uow:
            await self._uow.failed_logins.delete(login)
            await self._uow.commit()
        return user

    async def _start_attempt(self, login: str) -> tuple[User | None, FailedLogins]:
        """Refuse the attempt if it comes during a pause; otherwise count it and find the user.

        The attempt is counted as a wrong one before the password is checked, and the count is removed if the password
        is right. Counting afterwards would let a hundred attempts sent at once through before the first is counted.

        Returns:
            The user, if there is one, and the count with this attempt in it.
        """
        # The transaction ends before the password is checked: that takes tens of milliseconds, and neither the
        # database connection nor the other attempts with this login must wait for it.
        async with self._uow:
            earlier = await self._uow.failed_logins.get_for_update(login)
            now = self._now()  # after the line above, which may have waited for another attempt
            time_to_wait = self._throttle.time_to_wait(earlier, now)
            if time_to_wait > timedelta(0):
                # Not written into the audit log: a program that does not stop would fill it with the same line. The
                # start of the pause is there, in the entry of the attempt that caused it.
                raise TooManyFailedLoginsException(retry_after=time_to_wait)
            failed = self._throttle.add_failure(earlier, now)
            await self._uow.failed_logins.save(login, failed)
            user = await self._uow.users.get_by_login(login)
            await self._uow.commit()
        return user, failed

    async def _why_refused(self, user: User | None, password: str) -> str | None:
        """Check the password. Return the reason of the refusal for the audit log, or `None` to let the user in.

        Every way through this method costs one check of a password, so the time does not tell the reason.
        """
        password_hash = user.password_hash if user is not None and user.auth_source == LOCAL_AUTH_SOURCE else None
        if user is None or password_hash is None:
            # Nothing to check against, but the refusal must take as long as a real check.
            await asyncio.to_thread(self._hasher.check_dummy, password)
            return "unknown_login" if user is None else "no_password_here"

        # A hash takes tens of milliseconds of the processor, so it is made in a thread and does not stop the server.
        if not await asyncio.to_thread(self._hasher.verify, password_hash, password):
            return "wrong_password"
        return None if user.is_active else "switched_off"

    async def _record_refusal(
        self, action: AuthAction, user: User | None, reason: str | None, failed: FailedLogins
    ) -> None:
        """Write the refusal into the audit log.

        A login that does not exist is not written down: people type a password into that field by mistake.
        """
        pause = self._throttle.time_to_wait(failed, failed.last_at)
        entry = AuditEntry(
            action=action,
            target_id=None if user is None else user.id,
            target_name=None if user is None else user.login,
            details={"reason": reason, "failed_count": failed.count, "pause_seconds": int(pause.total_seconds())},
        )
        async with self._uow:
            await self._uow.audit.add(entry)
            await self._uow.commit()
