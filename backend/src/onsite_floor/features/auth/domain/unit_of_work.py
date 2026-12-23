"""The unit of work of the `auth` feature: the general one plus the repositories of the feature."""

from typing import Protocol

from onsite_floor.core.audit.entry import AuditLog
from onsite_floor.core.unit_of_work import UnitOfWork
from onsite_floor.features.auth.domain.repositories import (
    FailedLoginRepository,
    RoleRepository,
    SessionRepository,
    UserRepository,
)


class AuthUnitOfWork(UnitOfWork, Protocol):
    """What the operations of the `auth` feature rely on: one transaction and the repositories that take part in it.

        async with uow:
            await uow.users.add(user)
            await uow.commit()

    The repositories are available only inside `async with`.
    """

    @property
    def users(self) -> UserRepository:
        """The users that take part in the running operation."""
        ...

    @property
    def sessions(self) -> SessionRepository:
        """The sessions that take part in the running operation."""
        ...

    @property
    def roles(self) -> RoleRepository:
        """The roles of users in the running operation."""
        ...

    @property
    def failed_logins(self) -> FailedLoginRepository:
        """The counts of wrong attempts to sign in, in the running operation."""
        ...

    @property
    def audit(self) -> AuditLog:
        """The audit log: an entry added here is saved together with the rest of the operation."""
        ...
