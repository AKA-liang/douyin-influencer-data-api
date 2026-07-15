"""init

Revision ID: 20260702_0001
Revises:
Create Date: 2026-07-02
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260702_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "influencer_profiles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("canonical_douyin_id", sa.String(length=255), nullable=False),
        sa.Column("chanmama_author_id", sa.String(length=255), nullable=True),
        sa.Column("nickname", sa.String(length=255), nullable=True),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column("bio", sa.Text(), nullable=True),
        sa.Column("verified", sa.Boolean(), nullable=True),
        sa.Column("verification_reason", sa.String(length=255), nullable=True),
        sa.Column("category_tags", postgresql.JSONB(), nullable=True),
        sa.Column("fans_count", sa.BigInteger(), nullable=True),
        sa.Column("following_count", sa.BigInteger(), nullable=True),
        sa.Column("total_likes_received", sa.BigInteger(), nullable=True),
        sa.Column("total_videos", sa.BigInteger(), nullable=True),
        sa.Column("avg_video_views", sa.BigInteger(), nullable=True),
        sa.Column("avg_video_likes", sa.BigInteger(), nullable=True),
        sa.Column("avg_video_comments", sa.BigInteger(), nullable=True),
        sa.Column("avg_video_shares", sa.BigInteger(), nullable=True),
        sa.Column("total_live_sessions", sa.Integer(), nullable=True),
        sa.Column("avg_live_viewers", sa.Integer(), nullable=True),
        sa.Column("peak_live_viewers", sa.Integer(), nullable=True),
        sa.Column("avg_live_duration_minutes", sa.Integer(), nullable=True),
        sa.Column("total_products", sa.Integer(), nullable=True),
        sa.Column("total_gmv", sa.Numeric(18, 2), nullable=True),
        sa.Column("avg_gmv_per_live", sa.Numeric(18, 2), nullable=True),
        sa.Column("conversion_rate", sa.Numeric(5, 2), nullable=True),
        sa.Column("audience_gender_male_pct", sa.Numeric(5, 2), nullable=True),
        sa.Column("audience_gender_female_pct", sa.Numeric(5, 2), nullable=True),
        sa.Column("audience_age_distribution", postgresql.JSONB(), nullable=True),
        sa.Column("audience_top_cities", postgresql.JSONB(), nullable=True),
        sa.Column("estimated_fee_range", sa.String(length=100), nullable=True),
        sa.Column("recent_brands", postgresql.JSONB(), nullable=True),
        sa.Column("snapshot_id", sa.Integer(), nullable=True),
        sa.Column("snapshot_date", sa.Date(), nullable=True),
        sa.Column("completeness", sa.Numeric(5, 2), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_influencer_profiles_canonical_douyin_id",
        "influencer_profiles",
        ["canonical_douyin_id"],
        unique=True,
    )
    op.create_index(
        "ix_influencer_profiles_chanmama_author_id",
        "influencer_profiles",
        ["chanmama_author_id"],
    )
    op.create_index("ix_influencer_profiles_snapshot_id", "influencer_profiles", ["snapshot_id"])

    op.create_table(
        "influencer_scrape_attempts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("profile_id", sa.Integer(), nullable=True),
        sa.Column("canonical_douyin_id", sa.String(length=255), nullable=True),
        sa.Column("alias_type", sa.String(length=50), nullable=True),
        sa.Column("alias_value", sa.String(length=500), nullable=True),
        sa.Column("input_value", sa.Text(), nullable=True),
        sa.Column("snapshot_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("completeness", sa.Numeric(5, 2), nullable=True),
        sa.Column("data", postgresql.JSONB(), nullable=True),
        sa.Column("raw_data", postgresql.JSONB(), nullable=True),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["profile_id"], ["influencer_profiles.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_influencer_scrape_attempt_alias_date",
        "influencer_scrape_attempts",
        ["alias_type", "alias_value", "snapshot_date"],
    )
    op.create_index(
        "ix_influencer_scrape_attempt_canonical_date",
        "influencer_scrape_attempts",
        ["canonical_douyin_id", "snapshot_date"],
    )

    op.create_table(
        "influencer_daily_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("profile_id", sa.Integer(), nullable=False),
        sa.Column("canonical_douyin_id", sa.String(length=255), nullable=False),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("raw_data", postgresql.JSONB(), nullable=True),
        sa.Column("attempt_id", sa.Integer(), nullable=True),
        sa.Column("completeness", sa.Numeric(5, 2), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("scraped_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("query_count", sa.Integer(), nullable=True),
        sa.Column("last_hit_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["attempt_id"], ["influencer_scrape_attempts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["profile_id"], ["influencer_profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "canonical_douyin_id",
            "snapshot_date",
            name="uq_influencer_daily_snapshot",
        ),
    )
    op.create_index(
        "ix_influencer_daily_snapshot_profile_date",
        "influencer_daily_snapshots",
        ["profile_id", "snapshot_date"],
    )

    op.create_table(
        "influencer_daily_lookup_results",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("alias_type", sa.String(length=50), nullable=False),
        sa.Column("alias_value", sa.String(length=500), nullable=False),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("result", sa.String(length=30), nullable=False),
        sa.Column("profile_id", sa.Integer(), nullable=True),
        sa.Column("canonical_douyin_id", sa.String(length=255), nullable=True),
        sa.Column("snapshot_id", sa.Integer(), nullable=True),
        sa.Column("query_count", sa.Integer(), nullable=True),
        sa.Column("last_hit_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["profile_id"], ["influencer_profiles.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["influencer_daily_snapshots.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "alias_type",
            "alias_value",
            "snapshot_date",
            name="uq_influencer_daily_lookup_result",
        ),
    )
    op.create_index(
        "ix_influencer_daily_lookup_result_canonical",
        "influencer_daily_lookup_results",
        ["canonical_douyin_id"],
    )

    op.create_table(
        "influencer_lookup_aliases",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("alias_type", sa.String(length=50), nullable=False),
        sa.Column("alias_value", sa.String(length=500), nullable=False),
        sa.Column("canonical_douyin_id", sa.String(length=255), nullable=False),
        sa.Column("profile_id", sa.Integer(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["profile_id"], ["influencer_profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("alias_type", "alias_value", name="uq_influencer_lookup_alias"),
    )
    op.create_index(
        "ix_influencer_lookup_alias_canonical",
        "influencer_lookup_aliases",
        ["canonical_douyin_id"],
    )

    op.create_table(
        "influencer_query_tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("input_value", sa.Text(), nullable=False),
        sa.Column("lookup_key", sa.String(length=500), nullable=False),
        sa.Column("alias_type", sa.String(length=50), nullable=False),
        sa.Column("alias_value", sa.String(length=500), nullable=False),
        sa.Column("deduped_to_query_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("celery_task_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("canonical_douyin_id", sa.String(length=255), nullable=True),
        sa.Column("profile_id", sa.Integer(), nullable=True),
        sa.Column("snapshot_id", sa.Integer(), nullable=True),
        sa.Column("lookup_result_id", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["deduped_to_query_id"],
            ["influencer_query_tasks.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["lookup_result_id"],
            ["influencer_daily_lookup_results.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["profile_id"], ["influencer_profiles.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["influencer_daily_snapshots.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_influencer_query_task_alias_created",
        "influencer_query_tasks",
        ["alias_type", "alias_value", "created_at"],
    )
    op.create_index(
        "ix_influencer_query_task_canonical_created",
        "influencer_query_tasks",
        ["canonical_douyin_id", "created_at"],
    )
    op.create_index("ix_influencer_query_task_created", "influencer_query_tasks", ["created_at"])


def downgrade() -> None:
    op.drop_table("influencer_query_tasks")
    op.drop_table("influencer_lookup_aliases")
    op.drop_table("influencer_daily_lookup_results")
    op.drop_table("influencer_daily_snapshots")
    op.drop_table("influencer_scrape_attempts")
    op.drop_table("influencer_profiles")
