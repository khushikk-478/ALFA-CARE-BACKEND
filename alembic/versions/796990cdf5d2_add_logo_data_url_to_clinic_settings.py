"""add logo_data_url to clinic_settings

Revision ID: 796990cdf5d2
Revises: 9066ae9b050c
Create Date: 2026-12-19 00:47:47.748098

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = '796990cdf5d2'
down_revision: Union[str, None] = '9066ae9b050c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'clinic_settings',
        sa.Column('logo_data_url', sa.Text(), nullable=False, server_default=''),
    )


def downgrade() -> None:
    with op.batch_alter_table('clinic_settings') as batch_op:
        batch_op.drop_column('logo_data_url')
