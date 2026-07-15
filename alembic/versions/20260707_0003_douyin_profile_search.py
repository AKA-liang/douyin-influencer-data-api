"""douyin profile search fallback tasks

Revision ID: 20260707_0003
Revises: 20260703_0002
Create Date: 2026-07-07
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260707_0003"
down_revision = "20260703_0002"
branch_labels = None
depends_on = None


def _has_table(table_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return inspector.has_table(table_name)


def _has_index(table_name: str, index_name: str) -> bool:
    if not _has_table(table_name):
        return False
    inspector = sa.inspect(op.get_bind())
    return index_name in {index["name"] for index in inspector.get_indexes(table_name)}


def _create_index_if_missing(index_name: str, table_name: str, columns: list[str]) -> None:
    if not _has_index(table_name, index_name):
        op.create_index(index_name, table_name, columns)


def _drop_index_if_exists(index_name: str, table_name: str) -> None:
    if _has_index(table_name, index_name):
        op.drop_index(index_name, table_name=table_name)


def upgrade() -> None:
    table_name = "douyin_profile_search_tasks"

    if not _has_table(table_name):
        op.create_table(
            table_name,
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("input_value", sa.Text(), nullable=False),
            sa.Column("lookup_key", sa.String(length=500), nullable=False),
            sa.Column("alias_type", sa.String(length=50), nullable=False),
            sa.Column("alias_value", sa.String(length=500), nullable=False),
            sa.Column("celery_task_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("source", sa.String(length=30), nullable=False, server_default="douyin_search"),
            sa.Column("status", sa.String(length=30), nullable=False, server_default="pending"),
            sa.Column("input_mode", sa.String(length=20), nullable=False, server_default="id"),
            sa.Column("resolved_as", sa.String(length=20), nullable=True),
            sa.Column("resolution_path", sa.String(length=80), nullable=True),
            sa.Column("data", postgresql.JSONB(), nullable=True),
            sa.Column("candidates", postgresql.JSONB(), nullable=True),
            sa.Column("raw_data", postgresql.JSONB(), nullable=True),
            sa.Column("error_code", sa.String(length=100), nullable=True),
            sa.Column("error_detail", sa.Text(), nullable=True),
            sa.Column("duration_ms", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )

    _create_index_if_missing(
        "ix_douyin_profile_search_task_alias_created",
        table_name,
        ["alias_type", "alias_value", "created_at"],
    )
    _create_index_if_missing(
        "ix_douyin_profile_search_task_status_created",
        table_name,
        ["status", "created_at"],
    )


def downgrade() -> None:
    table_name = "douyin_profile_search_tasks"

    _drop_index_if_exists(
        "ix_douyin_profile_search_task_status_created",
        table_name,
    )
    _drop_index_if_exists(
        "ix_douyin_profile_search_task_alias_created",
        table_name,
    )
    if _has_table(table_name):
        op.drop_table(table_name)
