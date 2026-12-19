"""add department to patients invoices and invoice_items

Revision ID: 9066ae9b050c
Revises: 5b3c6d95b8fe
Create Date: 2026-12-18 17:52:24.160692

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = '9066ae9b050c'
down_revision: Union[str, None] = '5b3c6d95b8fe'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'patients',
        sa.Column('department', sa.String(length=30), nullable=False, server_default='Common'),
    )
    op.create_index('ix_patients_department', 'patients', ['department'], unique=False)

    op.add_column(
        'invoices',
        sa.Column('department', sa.String(length=30), nullable=False, server_default='Common'),
    )
    op.create_index('ix_invoices_department', 'invoices', ['department'], unique=False)

    op.add_column(
        'invoice_items',
        sa.Column('department', sa.String(length=30), nullable=False, server_default='Common'),
    )
    op.create_index('ix_invoice_items_department', 'invoice_items', ['department'], unique=False)

    op.execute(
        """
        UPDATE invoice_items
        SET department = CASE
            WHEN item_type IN ('pathology_test', 'pathology_package') THEN 'Pathology'
            WHEN item_type IN ('physio_therapy', 'physio_package') THEN 'Physiotherapy'
            WHEN item_type IN ('panchakarma_treatment', 'panchakarma_package') THEN 'Panchakarma'
            ELSE 'Common'
        END
        """
    )

    op.execute(
        """
        UPDATE invoices
        SET department = COALESCE(
            (
                SELECT CASE
                    WHEN COUNT(DISTINCT ii.department) = 1 THEN MAX(ii.department)
                    ELSE 'Common'
                END
                FROM invoice_items ii
                WHERE ii.invoice_id = invoices.id
                  AND ii.department IN ('Pathology', 'Physiotherapy', 'Panchakarma')
            ),
            'Common'
        )
        """
    )


def downgrade() -> None:
    op.drop_index('ix_invoice_items_department', table_name='invoice_items')
    with op.batch_alter_table('invoice_items') as batch_op:
        batch_op.drop_column('department')

    op.drop_index('ix_invoices_department', table_name='invoices')
    with op.batch_alter_table('invoices') as batch_op:
        batch_op.drop_column('department')

    op.drop_index('ix_patients_department', table_name='patients')
    with op.batch_alter_table('patients') as batch_op:
        batch_op.drop_column('department')
