"""The audit log in PostgreSQL."""

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from onsite_floor.core.audit.entry import AuditEntry
from onsite_floor.core.audit.models import AuditLogRow
from onsite_floor.core.request_context import client_ip_var, request_id_var


class PostgresAuditLog:
    """The audit log in the `audit_log` table. It works through the session of a unit of work and never commits."""

    def __init__(self, session: AsyncSession) -> None:
        """Remember the session of the running unit of work."""
        self._session = session

    async def add(self, entry: AuditEntry) -> None:
        """Write an entry down, with the address of the client and the request it came in, if there is one."""
        await self._session.execute(
            insert(AuditLogRow).values(
                action=entry.action,
                actor_id=entry.actor_id,
                actor_name=entry.actor_name,
                target_id=entry.target_id,
                target_name=entry.target_name,
                client_ip=client_ip_var.get(),
                request_id=request_id_var.get(),
                details=dict(entry.details),
            )
        )
