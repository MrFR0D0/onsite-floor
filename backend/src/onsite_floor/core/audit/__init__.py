"""The audit log: who did what and when. Entries are only ever added.

It is shared by all features. An operation adds its entry through its own unit of work, so the entry is saved together
with the change it describes, or not at all:

    async with uow:
        await uow.users.set_password(...)
        await uow.audit.add(AuditEntry(action="auth.password_changed", actor_id=user.id, actor_name=user.login))
        await uow.commit()

Never put a password, a token or anything else secret into an entry: it stays there for good.
"""
