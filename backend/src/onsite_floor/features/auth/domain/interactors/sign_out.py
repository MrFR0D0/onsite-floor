"""Signing out: the session of the token ends."""

from onsite_floor.core.audit.entry import AuditEntry
from onsite_floor.features.auth.domain.audit_actions import AuthAction
from onsite_floor.features.auth.domain.tokens import hash_token
from onsite_floor.features.auth.domain.unit_of_work import AuthUnitOfWork


class SignOutInteractor:
    """The operation "the user signs out"."""

    def __init__(self, uow: AuthUnitOfWork) -> None:
        """Remember the unit of work to end the session with."""
        self._uow = uow

    async def execute(self, token: str) -> None:
        """End the session of the token.

        A token that has no session (it was ended already, or never existed) is not an error: the user wanted to be
        signed out, and he is.
        """
        async with self._uow:
            session = await self._uow.sessions.get_by_token_hash(hash_token(token))
            if session is not None:
                user = await self._uow.users.get_by_id(session.user_id)
                await self._uow.sessions.delete(session.id)
                await self._uow.audit.add(
                    AuditEntry(
                        action=AuthAction.SIGNED_OUT,
                        actor_id=session.user_id,
                        actor_name=None if user is None else user.login,
                    )
                )
                await self._uow.commit()
