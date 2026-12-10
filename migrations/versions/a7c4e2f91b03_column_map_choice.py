"""column mapping choices people confirm on a work list upload

Revision ID: a7c4e2f91b03
Revises: e5b7c3d19a44
Create Date: 2026-12-10 15:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = 'a7c4e2f91b03'
down_revision = 'e5b7c3d19a44'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The app runs create_all on startup, so the table may already exist when bootstrap runs after a restart.
    if 'column_map_choice' in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table('column_map_choice',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('email', sa.String(length=200), nullable=False),
    sa.Column('header_key', sa.String(length=300), nullable=False),
    sa.Column('attribute_code', sa.String(length=64), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('email', 'header_key', name='uq_column_map_choice')
    )


def downgrade() -> None:
    op.drop_table('column_map_choice')
