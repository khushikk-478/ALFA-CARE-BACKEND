"""add enable_export_options to clinic_settings

Revision ID: 5b3c6d95b8fe
Revises: 0a761a874a10
Create Date: 2026-12-18 16:33:33.616835

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = '5b3c6d95b8fe'
down_revision: Union[str, None] = '0a761a874a10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("clinic_settings")}
    if "enable_export_options" not in cols:
        op.add_column(
            "clinic_settings",
            sa.Column("enable_export_options", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        )


def downgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("clinic_settings")}
    if "enable_export_options" in cols:
        op.drop_column("clinic_settings", "enable_export_options")
