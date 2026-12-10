"""work lists and saved export templates (simplified workflow, 2026-12-10)

Revision ID: e5b7c3d19a44
Revises: d4a8b5c61e92
Create Date: 2026-12-10 13:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = 'e5b7c3d19a44'
down_revision = 'd4a8b5c61e92'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The app runs create_all on startup, so when the app restarts before the bootstrap job runs, both tables
    # already exist with this exact shape. Skip what is there instead of failing the whole upgrade.
    existing = sa.inspect(op.get_bind()).get_table_names()
    if 'work_list' not in existing:
        _work_list()
    if 'export_template' not in existing:
        _export_template()


def _work_list() -> None:
    op.create_table('work_list',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('created_by', sa.String(length=200), nullable=False),
    sa.Column('source_file_name', sa.String(length=300), nullable=True),
    sa.Column('entity_ids', sa.JSON(), nullable=True),
    sa.Column('lines', sa.Integer(), nullable=True),
    sa.Column('unmatched', sa.JSON(), nullable=True),
    sa.Column('key_kinds', sa.JSON(), nullable=True),
    sa.Column('loaded_columns', sa.JSON(), nullable=True),
    sa.Column('skipped_columns', sa.JSON(), nullable=True),
    sa.Column('values_written', sa.Integer(), nullable=True),
    sa.Column('change_set_id', sa.String(length=36), nullable=True),
    sa.Column('template_id', sa.String(length=64), nullable=True),
    sa.Column('last_exported_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_work_list_owner', 'work_list', ['created_by', 'created_at'])


def _export_template() -> None:
    op.create_table('export_template',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('file_format', sa.String(length=8), nullable=True),
    sa.Column('columns', sa.JSON(), nullable=True),
    sa.Column('key_headers', sa.JSON(), nullable=True),
    sa.Column('source_file_name', sa.String(length=300), nullable=True),
    sa.Column('created_by', sa.String(length=200), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=True),
    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_export_template_name', 'export_template', ['name'])


def downgrade() -> None:
    op.drop_index('ix_export_template_name', table_name='export_template')
    op.drop_table('export_template')
    op.drop_index('ix_work_list_owner', table_name='work_list')
    op.drop_table('work_list')
