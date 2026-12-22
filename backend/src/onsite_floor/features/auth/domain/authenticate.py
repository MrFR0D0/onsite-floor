"""Recognizing a user by the token that the browser sends."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from onsite_floor.core.exceptions import AuthenticationException
from onsite_floor.core.utils import utc_now
from onsite_floor.features.auth.domain.session import Session, SessionPolicy
from onsite_floor.features.auth.domain.tokens import hash_token
from onsite_floor.features.auth.domain.unit_of_work import AuthUnitOfWork
from onsite_floor.features.auth.domain.user import User


@dataclass(frozen=True, slots=True)
class Authenticated:
    """Who is making the request.

    Attributes:
        user: The user the token belongs to.
        session: His session.
        permissions: Everything his roles allow, as it is at this moment.
    """

    user: User
    session: Session
    permissions: frozenset[str]


class AuthenticateInteractor:
    """The operation "the browser sent a token: who is this?". It runs on every request of a signed-in user."""

    def __init__(
        self,
        uow: AuthUnitOfWork,
        policy: SessionPolicy,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        """Remember what the operation works with.

        Args:
            uow: The unit of work to read the session and the user with.
            policy: The rules of how long a session lives.
            now: Gives the current time; tests pass a clock of their own.
        """
        self._uow = uow
        self._policy = policy
        self._now = now

    async def execute(self, token: str) -> Authenticated:
        """Find the user of the token.

        A session that is still valid is also marked "seen now" (not on every request: see
        `SessionPolicy.touch_interval`), which moves its idle limit forward.

        Raises:
            AuthenticationException: When there is no such session, it is over, or its user is switched off. The
                answer is always the same: the caller must sign in.
        """
        now = self._now()
        async with self._uow:
            session = await self._uow.sessions.get_by_token_hash(hash_token(token))
            if session is None:
                raise AuthenticationException

            if not self._policy.is_alive(session, now):
                # A session that is over is of no use to anyone, so it is removed here, not left for later.
                await self._uow.sessions.delete(session.id)
                await self._uow.commit()
                raise AuthenticationException

            user = await self._uow.users.get_by_id(session.user_id)
            if user is None or not user.is_active:
                raise AuthenticationException
            # Read on every request, so a role that is given or taken away works at once, without a new sign-in.
            permissions = await self._uow.roles.get_permissions(user.id)

            if self._policy.needs_touch(session, now):
                await self._uow.sessions.touch(session.id, now)
                await self._uow.commit()
                session = session.seen_at(now)
        return Authenticated(user=user, session=session, permissions=permissions)
