"""retain only strict-ID task history and remove legacy influencer storage

Revision ID: 20260715_0004
Revises: 20260707_0003
Create Date: 2026-07-15

This migration intentionally destroys legacy business data and cannot be
downgraded. Historical migrations remain in the chain so both empty databases
and databases already at 0003 converge on the same retained schema.
"""

import sqlalchemy as sa

from alembic import op

revision = "20260715_0004"
down_revision = "20260707_0003"
branch_labels = None
depends_on = None


LEGACY_TABLES = (
    "influencer_query_tasks",
    "influencer_lookup_aliases",
    "influencer_daily_lookup_results",
    "influencer_daily_snapshots",
    "influencer_scrape_attempts",
    "influencer_profiles",
)


def _has_table(table_name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(table_name)


def upgrade() -> None:
    retained_table = "douyin_profile_search_tasks"
    if _has_table(retained_table):
        # The standalone Douyin endpoint is gone; only strict-chain history is
        # meaningful to the retained product.
        op.execute(
            sa.text(
                """
                DELETE FROM douyin_profile_search_tasks
                WHERE source IS DISTINCT FROM 'strict_id_chain'
                """
            )
        )

        # Before strict detail validation was introduced, Chanmama could return
        # a same-nickname profile whose actual ID differed. Keep a successful
        # Chanmama row only when its stored detail field proves the exact lookup.
        op.execute(
            sa.text(
                """
                DELETE FROM douyin_profile_search_tasks
                WHERE source = 'strict_id_chain'
                  AND status = 'succeeded'
                  AND data ->> 'provider' = 'chanmama'
                  AND NOT (
                    raw_data #>> '{chanmama,identity_verification,is_exact_match}' = 'true'
                    AND COALESCE(
                      raw_data #>> '{chanmama,identity_verification,matched_detail_field}',
                      ''
                    ) <> ''
                    AND (
                      raw_data #> '{chanmama,identity_verification,detail}'
                    ) ->> (
                      raw_data #>> '{chanmama,identity_verification,matched_detail_field}'
                    ) = lookup_key
                  )
                """
            )
        )

        op.alter_column(
            retained_table,
            "source",
            existing_type=sa.String(length=30),
            nullable=False,
            server_default="strict_id_chain",
        )

    for table_name in LEGACY_TABLES:
        if _has_table(table_name):
            op.drop_table(table_name)


def downgrade() -> None:
    raise RuntimeError(
        "20260715_0004 is intentionally irreversible: legacy tables and data were deleted"
    )
