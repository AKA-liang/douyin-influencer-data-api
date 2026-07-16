"""PostgreSQL integration tests for the irreversible cleanup migration.

Set ``RUN_MIGRATION_TESTS=1`` in an environment that can create databases.
The tests create and drop isolated temporary databases; they never migrate the
configured application database.
"""

from __future__ import annotations

import json
import os
import uuid
from contextlib import contextmanager

import pytest
import sqlalchemy as sa
from alembic.config import Config
from sqlalchemy.engine import URL, make_url

from alembic import command
from config.settings import settings

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_MIGRATION_TESTS") != "1",
    reason="set RUN_MIGRATION_TESTS=1 to run isolated PostgreSQL migration tests",
)

RETAINED_TABLES = {"alembic_version", "douyin_profile_search_tasks"}
LEGACY_TABLES = {
    "influencer_query_tasks",
    "influencer_lookup_aliases",
    "influencer_daily_lookup_results",
    "influencer_daily_snapshots",
    "influencer_scrape_attempts",
    "influencer_profiles",
}


@contextmanager
def _temporary_database():
    configured_url = make_url(settings.database_url_sync)
    admin_url = _admin_url(configured_url)
    database_name = f"shuju2_migration_test_{uuid.uuid4().hex}"
    admin_engine = sa.create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.exec_driver_sql(f'CREATE DATABASE "{database_name}"')

    test_url = configured_url.set(database=database_name)
    try:
        yield test_url
    finally:
        with admin_engine.connect() as connection:
            connection.execute(
                sa.text(
                    """
                    SELECT pg_terminate_backend(pid)
                    FROM pg_stat_activity
                    WHERE datname = :database_name AND pid <> pg_backend_pid()
                    """
                ),
                {"database_name": database_name},
            )
            connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{database_name}"')
        admin_engine.dispose()


def _admin_url(configured_url: URL) -> URL:
    override = os.getenv("MIGRATION_TEST_ADMIN_URL")
    return make_url(override) if override else configured_url.set(database="postgres")


def _upgrade(test_url: URL, revision: str) -> None:
    original_url = settings.database_url_sync
    settings.database_url_sync = test_url.render_as_string(hide_password=False)
    try:
        command.upgrade(Config("alembic.ini"), revision)
    finally:
        settings.database_url_sync = original_url


def test_empty_database_upgrade_retains_only_strict_task_table():
    with _temporary_database() as test_url:
        _upgrade(test_url, "head")
        engine = sa.create_engine(test_url)
        try:
            inspector = sa.inspect(engine)
            assert set(inspector.get_table_names()) == RETAINED_TABLES
            source = next(
                column
                for column in inspector.get_columns("douyin_profile_search_tasks")
                if column["name"] == "source"
            )
            assert "strict_id_chain" in str(source["default"])
        finally:
            engine.dispose()


def test_upgrade_from_0003_purges_legacy_and_unverified_history():
    with _temporary_database() as test_url:
        _upgrade(test_url, "20260707_0003")
        engine = sa.create_engine(test_url)
        valid_id = uuid.uuid4()
        douyin_id = uuid.uuid4()
        failed_id = uuid.uuid4()
        rows = [
            {
                "id": uuid.uuid4(),
                "source": "douyin_search",
                "status": "succeeded",
                "data": {"provider": "douyin_search"},
                "raw_data": {},
            },
            {
                "id": uuid.uuid4(),
                "source": "strict_id_chain",
                "status": "succeeded",
                "data": {"provider": "chanmama"},
                "raw_data": {"chanmama": {"matched_input_id": "exact.id"}},
            },
            {
                "id": valid_id,
                "source": "strict_id_chain",
                "status": "succeeded",
                "data": {"provider": "chanmama"},
                "raw_data": {
                    "chanmama": {
                        "identity_verification": {
                            "is_exact_match": True,
                            "matched_detail_field": "unique_id",
                            "detail": {"unique_id": "exact.id"},
                        }
                    }
                },
            },
            {
                "id": douyin_id,
                "source": "strict_id_chain",
                "status": "succeeded",
                "data": {"provider": "douyin_search"},
                "raw_data": {"douyin": {"strict_match": {"unique_id": "exact.id"}}},
            },
            {
                "id": failed_id,
                "source": "strict_id_chain",
                "status": "failed",
                "data": None,
                "raw_data": {},
            },
        ]
        insert_sql = sa.text(
            """
            INSERT INTO douyin_profile_search_tasks (
                id, input_value, lookup_key, alias_type, alias_value,
                source, status, input_mode, data, raw_data
            ) VALUES (
                :id, 'exact.id', 'exact.id', 'id', 'exact.id',
                :source, :status, 'id', CAST(:data AS jsonb), CAST(:raw_data AS jsonb)
            )
            """
        )
        with engine.begin() as connection:
            for row in rows:
                connection.execute(
                    insert_sql,
                    {
                        **row,
                        "data": json.dumps(row["data"]),
                        "raw_data": json.dumps(row["raw_data"]),
                    },
                )
        engine.dispose()

        _upgrade(test_url, "head")
        engine = sa.create_engine(test_url)
        try:
            inspector = sa.inspect(engine)
            tables = set(inspector.get_table_names())
            assert tables == RETAINED_TABLES
            assert tables.isdisjoint(LEGACY_TABLES)
            with engine.connect() as connection:
                kept_ids = set(
                    connection.execute(
                        sa.text("SELECT id FROM douyin_profile_search_tasks")
                    ).scalars()
                )
            assert kept_ids == {valid_id, douyin_id, failed_id}
        finally:
            engine.dispose()
