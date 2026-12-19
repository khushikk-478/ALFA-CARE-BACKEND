"""add gst fields to services packages invoices and invoice_items

Revision ID: f07d19e3baf4
Revises: 796990cdf5d2
Create Date: 2026-12-19 12:10:24.291181

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = 'f07d19e3baf4'
down_revision: Union[str, None] = '796990cdf5d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for tbl in (
        'pathology_tests',
        'pathology_packages',
        'physio_therapies',
        'physio_packages',
        'panchakarma_treatments',
        'panchakarma_packages',
    ):
        op.add_column(tbl, sa.Column('gst_rate', sa.Float(), nullable=False, server_default='0'))

    for col in ('taxable_amount', 'cgst_amount', 'sgst_amount', 'gst_amount'):
        op.add_column('invoices', sa.Column(col, sa.Float(), nullable=False, server_default='0'))

    for col in (
        'taxable_amount',
        'gst_rate',
        'cgst_rate',
        'sgst_rate',
        'cgst_amount',
        'sgst_amount',
        'gst_amount',
        'total_amount',
    ):
        op.add_column('invoice_items', sa.Column(col, sa.Float(), nullable=False, server_default='0'))

    op.execute(
        """
        UPDATE invoices
        SET taxable_amount = ROUND(CASE WHEN subtotal - discount_amount > 0 THEN subtotal - discount_amount ELSE 0 END, 2),
            cgst_amount = 0,
            sgst_amount = 0,
            gst_amount = 0
        """
    )
    op.execute(
        """
        UPDATE invoice_items
        SET taxable_amount = ROUND(line_total, 2),
            total_amount = ROUND(line_total, 2)
        """
    )


def downgrade() -> None:
    with op.batch_alter_table('invoice_items') as batch_op:
        for col in (
            'total_amount',
            'gst_amount',
            'sgst_amount',
            'cgst_amount',
            'sgst_rate',
            'cgst_rate',
            'gst_rate',
            'taxable_amount',
        ):
            batch_op.drop_column(col)

    with op.batch_alter_table('invoices') as batch_op:
        for col in ('gst_amount', 'sgst_amount', 'cgst_amount', 'taxable_amount'):
            batch_op.drop_column(col)

    for tbl in (
        'panchakarma_packages',
        'panchakarma_treatments',
        'physio_packages',
        'physio_therapies',
        'pathology_packages',
        'pathology_tests',
    ):
        with op.batch_alter_table(tbl) as batch_op:
            batch_op.drop_column('gst_rate')
