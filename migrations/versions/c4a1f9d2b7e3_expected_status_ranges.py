"""support expected status ranges

Changes ``monitors.expected_status`` from an integer to a string so it can hold
either a single code (``"200"``) or an inclusive range (``"200-299"``). Existing
integer values are preserved as their string representation.

Revision ID: c4a1f9d2b7e3
Revises: 9f1b7c2a4d10
Create Date: 2026-12-23 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c4a1f9d2b7e3'
down_revision = '9f1b7c2a4d10'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('monitors', schema=None) as batch_op:
        batch_op.alter_column(
            'expected_status',
            existing_type=sa.Integer(),
            type_=sa.String(length=32),
            existing_nullable=False,
            postgresql_using='expected_status::text',
        )

    bind = op.get_bind()
    rows = bind.execute(sa.text('SELECT id, expected_status FROM monitors')).fetchall()
    for monitor_id, value in rows:
        bind.execute(
            sa.text('UPDATE monitors SET expected_status = :value WHERE id = :id'),
            {'value': str(value).strip(), 'id': monitor_id},
        )


def downgrade():
    # Ranges cannot be represented by the old integer column; keep the lower
    # bound so existing monitors retain a meaningful expected status.
    bind = op.get_bind()
    rows = bind.execute(sa.text('SELECT id, expected_status FROM monitors')).fetchall()
    for monitor_id, value in rows:
        text = str(value).strip()
        if '-' in text:
            text = text.split('-', 1)[0].strip()
        try:
            number = int(text)
        except (TypeError, ValueError):
            number = 200
        bind.execute(
            sa.text('UPDATE monitors SET expected_status = :value WHERE id = :id'),
            {'value': str(number), 'id': monitor_id},
        )

    with op.batch_alter_table('monitors', schema=None) as batch_op:
        batch_op.alter_column(
            'expected_status',
            existing_type=sa.String(length=32),
            type_=sa.Integer(),
            existing_nullable=False,
            postgresql_using='expected_status::integer',
        )
