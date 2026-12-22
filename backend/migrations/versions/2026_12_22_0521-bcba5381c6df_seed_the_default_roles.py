"""seed the default roles

Revision ID: bcba5381c6df
Revises: 467d08be61e3
Create Date: 2026-12-22 05:21:21.481328+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "bcba5381c6df"
down_revision: str | Sequence[str] | None = "467d08be61e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema: add the administrator role, which may do everything (`*`).

    The role is a system one, so the application never deletes it. Other roles are added together with the
    features whose permissions they hold.
    """
    op.execute(sa.text("INSERT INTO roles (name, is_system) VALUES ('admin', true)"))
    op.execute(
        sa.text("INSERT INTO role_permissions (role_id, permission) SELECT id, '*' FROM roles WHERE name = 'admin'")
    )


def downgrade() -> None:
    """Downgrade schema: remove the administrator role; its permissions go away with it.

    If the role is still given to someone, the database refuses and the downgrade stops: the role has to be taken
    away from the users first.
    """
    op.execute(sa.text("DELETE FROM roles WHERE name = 'admin'"))
