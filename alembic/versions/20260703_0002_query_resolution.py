"""query resolution and candidate confirmation

Revision ID: 20260703_0002
Revises: 20260702_0001
Create Date: 2026-07-03
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260703_0002"
down_revision = "20260702_0001"
branch_labels = None
depends_on = None


def _has_column(table_name: str, column_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return column_name in {column["name"] for column in inspector.get_columns(table_name)}


def _add_column_if_missing(table_name: str, column: sa.Column) -> None:
    if not _has_column(table_name, column.name):
        op.add_column(table_name, column)


def _drop_column_if_exists(table_name: str, column_name: str) -> None:
    if _has_column(table_name, column_name):
        op.drop_column(table_name, column_name)


def upgrade() -> None:
    _add_column_if_missing(
        "influencer_query_tasks",
        sa.Column("input_mode", sa.String(length=20), nullable=False, server_default="resolve"),
    )
    _add_column_if_missing(
        "influencer_query_tasks", sa.Column("resolved_as", sa.String(length=20), nullable=True)
    )
    _add_column_if_missing(
        "influencer_query_tasks", sa.Column("resolution_path", sa.String(length=50), nullable=True)
    )
    _add_column_if_missing(
        "influencer_query_tasks", sa.Column("candidates", postgresql.JSONB(), nullable=True)
    )
    _add_column_if_missing(
        "influencer_query_tasks",
        sa.Column("selected_candidate_id", sa.String(length=255), nullable=True),
    )
    _add_column_if_missing(
        "influencer_query_tasks", sa.Column("selection_mode", sa.String(length=30), nullable=True)
    )

    _add_column_if_missing(
        "influencer_daily_lookup_results",
        sa.Column("resolved_as", sa.String(length=20), nullable=True),
    )
    _add_column_if_missing(
        "influencer_daily_lookup_results",
        sa.Column("resolution_path", sa.String(length=50), nullable=True),
    )
    _add_column_if_missing(
        "influencer_daily_lookup_results",
        sa.Column("candidates", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    _drop_column_if_exists("influencer_daily_lookup_results", "candidates")
    _drop_column_if_exists("influencer_daily_lookup_results", "resolution_path")
    _drop_column_if_exists("influencer_daily_lookup_results", "resolved_as")

    _drop_column_if_exists("influencer_query_tasks", "selection_mode")
    _drop_column_if_exists("influencer_query_tasks", "selected_candidate_id")
    _drop_column_if_exists("influencer_query_tasks", "candidates")
    _drop_column_if_exists("influencer_query_tasks", "resolution_path")
    _drop_column_if_exists("influencer_query_tasks", "resolved_as")
    _drop_column_if_exists("influencer_query_tasks", "input_mode")
