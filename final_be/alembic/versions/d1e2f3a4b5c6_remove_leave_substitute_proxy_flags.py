"""remove leave requests, substitute assignments, proxy flags and device check-ins

Revision ID: d1e2f3a4b5c6
Revises: c6cc080506aa
Create Date: 2026-12-07 12:00:00.000000

This is an attendance portal, not an ERP: the leave workflow (student and
faculty), substitute assignments and the proxy-alert queue were removed.
DESTRUCTIVE: dropping these tables deletes their rows for good.
Tables are dropped only if they exist (a DB built by create_all may not
have all of them).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd1e2f3a4b5c6'
down_revision: Union[str, None] = 'c6cc080506aa'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# children first (substitute_assignments has an FK to leave_requests)
_TABLES = ['substitute_assignments', 'leave_requests', 'attendance_flags', 'device_checkins']


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    for t in _TABLES:
        if t in existing:
            op.drop_table(t)


def downgrade() -> None:
    raise NotImplementedError(
        "Dropped leave/substitute/flag tables are not recreated; restore from a backup if needed."
    )
