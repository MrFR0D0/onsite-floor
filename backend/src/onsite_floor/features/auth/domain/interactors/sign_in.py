"""Signing in: the login is checked, and the user gets a session."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from onsite_floor.core.audit.entry import AuditEntry
from onsite_floor.core.utils import utc_now
from onsite_floor.features.auth.domain.audit_actions import AuthAction
from onsite_floor.features.auth.domain.interactors.login import LoginInteractor
from onsite_floor.features.auth.domain.login_throttle import LoginThrottle
from onsite_floor.features.auth.domain.passwords import PasswordHasher
from onsite_floor.features.auth.domain.session import Session, SessionPolicy
from onsite_floor.features.auth.domain.tokens import hash_token, new_token
from onsite_floor.features.auth.domain.unit_of_work import AuthUnitOfWork
from onsite_floor.features.auth.domain.user import User


@dataclass(frozen=True, slots=True)
class SignedIn:
    """The result of signing in.

    Attributes:
        user: The user who signed in.
        session: His new session, as it is stored (it holds the hash of the token).
        token: The token itself. This is the only moment it exists in the clear: it goes to the browser and is
            never stored.
    """

    user: User
    session: Session
    token: str


class SignInInteractor:
    """The operation "a person gives a login and a password and gets a session"."""

    def __init__(
        self,
        uow: AuthUnitOfWork,
        hasher: PasswordHasher,
        policy: SessionPolicy,
        throttle: LoginThrottle,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        """Remember what the operation works with.

        Args:
            uow: The unit of work to read the user and to save the session with.
            hasher: Checks the password.
            policy: The rules of how long a session lives.
            throttle: The rules of the pauses after wrong attempts.
            now: Gives the current time; tests pass a clock of their own.
        """
        self._uow = uow
        self._login = LoginInteractor(uow, hasher, throttle, now)
        self._policy = policy
        self._now = now

    async def execute(self, login: str, password: str) -> SignedIn:
        """Check the login and the password and start a session.

        Raises:
            InvalidCredentialsException: When the login or the password is wrong (see `LoginInteractor`).
            TooManyFailedLoginsException: When there were too many wrong attempts, and the pause is not over.
        """
        # The check of the password is a transaction of its own that ends before the session is saved: the slow
        # hashing must not keep the database connection waiting.
        user = await self._login.execute(login, password)

        token = new_token()
        session = self._policy.start(user.id, hash_token(token), self._now())
        async with self._uow:
            await self._uow.sessions.add(session)
            await self._uow.audit.add(AuditEntry(action=AuthAction.SIGNED_IN, actor_id=user.id, actor_name=user.login))
            await self._uow.commit()
        return SignedIn(user=user, session=session, token=token)
