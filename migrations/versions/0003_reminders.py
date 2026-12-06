"""reminders

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-06 15:40:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0003'
down_revision: Union[str, None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('remind_morning', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column('remind_evening', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column('last_morning_on', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('last_evening_on', sa.Date(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('last_evening_on')
        batch_op.drop_column('last_morning_on')
        batch_op.drop_column('remind_evening')
        batch_op.drop_column('remind_morning')
