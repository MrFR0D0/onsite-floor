"""The table of the audit log."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, String, func, text
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from onsite_floor.core.orm import Base, UuidPrimaryKeyMixin


class AuditLogRow(Base, UuidPrimaryKeyMixin):
    """An entry of the audit log. A trigger, made by the migration, refuses to change or delete the rows.

    There are no foreign keys: the history must stay when a user or a machine is deleted.
    """

    __tablename__ = "audit_log"
    __table_args__ = (CheckConstraint(r"action ~ '^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$'", name="action_format"),)

    # Unlike in the other tables, only the database sets the time: the code has no say in when something happened.
    # `clock_timestamp()` is the real moment; `now()` would be the moment when the transaction started.
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp(), index=True
    )
    action: Mapped[str] = mapped_column(String(128))
    actor_id: Mapped[uuid.UUID | None]
    actor_name: Mapped[str | None] = mapped_column(String(255))
    target_id: Mapped[uuid.UUID | None]
    target_name: Mapped[str | None] = mapped_column(String(255))
    client_ip: Mapped[str | None] = mapped_column(INET)
    # The same identifier as in the log of the application, so the two can be read together.
    request_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
