"""add_counters_table_and_counter_tracking

Revision ID: 7ff93ee993ca
Revises: f07d19e3baf4
Create Date: 2026-12-19 12:35:59.581110

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = '7ff93ee993ca'
down_revision: Union[str, None] = 'f07d19e3baf4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'counters',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('code', sa.String(length=20), nullable=False),
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('initials', sa.String(length=8), nullable=False, server_default='C1'),
        sa.Column('description', sa.String(length=200), nullable=True, server_default=''),
        sa.Column('printer_name', sa.String(length=160), nullable=True, server_default=''),
        sa.Column('is_default', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('purge_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.String(length=120), nullable=True, server_default=''),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('code'),
        sa.UniqueConstraint('name'),
    )
    op.create_index('ix_counters_code', 'counters', ['code'], unique=True)
    op.create_index('ix_counters_name', 'counters', ['name'], unique=True)
    op.create_index('ix_counters_is_active', 'counters', ['is_active'], unique=False)
    op.create_index('ix_counters_is_deleted', 'counters', ['is_deleted'], unique=False)
    op.create_index('ix_counters_purge_at', 'counters', ['purge_at'], unique=False)

    op.add_column('users', sa.Column('assigned_counter_id', sa.Integer(), nullable=True))
    op.create_index('ix_users_assigned_counter_id', 'users', ['assigned_counter_id'], unique=False)

    op.add_column('invoices', sa.Column('counter_id', sa.Integer(), nullable=True))
    op.create_index('ix_invoices_counter_id', 'invoices', ['counter_id'], unique=False)

    op.add_column('payments', sa.Column('counter_id', sa.Integer(), nullable=True))
    op.create_index('ix_payments_counter_id', 'payments', ['counter_id'], unique=False)

    bind = op.get_bind()
    row = bind.execute(
        sa.text("SELECT operator_name, operator_initials FROM clinic_settings ORDER BY id ASC LIMIT 1")
    ).fetchone()
    op_name = (row[0] if row and row[0] and str(row[0]).strip() else "Counter 1").strip()
    op_init = (row[1] if row and row[1] and str(row[1]).strip() else "C1").strip().upper()[:8]
    bind.execute(
        sa.text(
            "INSERT INTO counters (code, name, initials, description, printer_name, is_default, is_active, created_at, is_deleted, deleted_by) "
            "VALUES (:code, :name, :initials, :description, '', 1, 1, CURRENT_TIMESTAMP, 0, '')"
        ),
        {
            "code": "C1",
            "name": op_name,
            "initials": op_init,
            "description": "Primary Reception Desk",
        },
    )
    counter_id = bind.execute(sa.text("SELECT id FROM counters WHERE code = 'C1' LIMIT 1")).scalar()
    if counter_id:
        bind.execute(sa.text("UPDATE invoices SET counter_id = :cid WHERE counter_id IS NULL"), {"cid": counter_id})
        bind.execute(sa.text("UPDATE payments SET counter_id = :cid WHERE counter_id IS NULL"), {"cid": counter_id})


def downgrade() -> None:
    with op.batch_alter_table('payments') as batch_op:
        batch_op.drop_index('ix_payments_counter_id')
        batch_op.drop_column('counter_id')

    with op.batch_alter_table('invoices') as batch_op:
        batch_op.drop_index('ix_invoices_counter_id')
        batch_op.drop_column('counter_id')

    with op.batch_alter_table('users') as batch_op:
        batch_op.drop_index('ix_users_assigned_counter_id')
        batch_op.drop_column('assigned_counter_id')

    op.drop_index('ix_counters_purge_at', table_name='counters')
    op.drop_index('ix_counters_is_deleted', table_name='counters')
    op.drop_index('ix_counters_is_active', table_name='counters')
    op.drop_index('ix_counters_name', table_name='counters')
    op.drop_index('ix_counters_code', table_name='counters')
    op.drop_table('counters')
