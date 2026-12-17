"""Signing in: checking a login and a password."""

import asyncio

from onsite_floor.features.auth.domain.exceptions import InvalidCredentialsException
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.unit_of_work import AuthUnitOfWork
from onsite_floor.features.auth.domain.user import LOCAL_AUTH_SOURCE, User, normalize_login


class LoginInteractor:
    """The operation "a person gives a login and a password": it finds the user and checks the password.

    It answers only "who is this" and does not start a session: what happens after a successful check is decided by
    the code that calls it.
    """

    def __init__(self, uow: AuthUnitOfWork, hasher: PasswordHasher) -> None:
        """Remember what the operation works with.

        Args:
            uow: The unit of work to read the user with.
            hasher: Checks the password.
        """
        self._uow = uow
        self._hasher = hasher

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
        """
        # The transaction is held only for the search. The check of the password takes tens of milliseconds, and the
        # database connection must not wait for it.
        async with self._uow:
            user = await self._uow.users.get_by_login(normalize_login(login))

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
