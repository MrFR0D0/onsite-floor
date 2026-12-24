"""create the application role

Revision ID: 8c73842eb2d2
Revises: afe988fd0057
Create Date: 2026-12-13 10:30:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8c73842eb2d2"
down_revision: str | Sequence[str] | None = "afe988fd0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# A role belongs to the whole server and not to one database, so another database may have brought it already.
CREATE_ROLE = """
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'onsite_floor_app') THEN
        CREATE ROLE onsite_floor_app NOLOGIN;
    END IF;
END
$$
"""


def upgrade() -> None:
    """Upgrade schema: add the role under which the service works with the database.

    The tables belong to the role that runs the migrations. The service gets a role of its own, which may do only
    what the migrations grant to it, table by table. It has no password here, because this file is public: the
    password, and with it the right to sign in, is given where the database is installed.
    """
    op.execute(sa.text(CREATE_ROLE))


def downgrade() -> None:
    """Downgrade schema: nothing to do. The role stays, because other databases of the server may use it."""
