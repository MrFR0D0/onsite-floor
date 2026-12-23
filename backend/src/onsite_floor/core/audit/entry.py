"""An entry of the audit log, and what an operation needs from the log to write it down."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """One thing that happened, as the operation that did it describes it.

    The time, the address of the client and the identifier of the request are not here: the log adds them itself.

    Attributes:
        action: What happened, `<area>.<what>`: `auth.signed_in`, `equipment.renamed`.
        actor_id: Who did it. `None` when it was not a signed-in user: a stranger or a command on the server.
        actor_name: His login at that moment. It is written down because the user may be renamed or deleted later.
        target_id: What it was done to, if that is not the actor himself: another user, a machine.
        target_name: The name of the target at that moment.
        details: Anything else worth knowing, as plain JSON values.
    """

    action: str
    actor_id: uuid.UUID | None = None
    actor_name: str | None = None
    target_id: uuid.UUID | None = None
    target_name: str | None = None
    details: Mapping[str, Any] = field(default_factory=dict)


class AuditLog(Protocol):
    """Where the entries go. There is no way to change or remove one, on purpose. It never commits."""

    async def add(self, entry: AuditEntry) -> None:
        """Write an entry down."""
        ...
