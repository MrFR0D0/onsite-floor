"""The audit log that keeps its entries in memory. It is for fast tests."""

from onsite_floor.core.audit.entry import AuditEntry


class MemoryAuditLog:
    """The audit log in a list, for fast tests."""

    def __init__(self, entries: list[AuditEntry]) -> None:
        """Use the given list as it is, not copied."""
        self._entries = entries

    async def add(self, entry: AuditEntry) -> None:
        """Write an entry down."""
        self._entries.append(entry)
