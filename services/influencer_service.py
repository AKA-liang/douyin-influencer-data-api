"""Influencer service — cache lookup, dedup coordination, snapshot & profile persistence."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, select, update
from sqlalchemy.dialects.postgresql import insert

from config.logging_config import logger
from config.settings import settings
from models.database import async_session_factory
from models.influencer_daily_lookup_result import InfluencerDailyLookupResult
from models.influencer_daily_snapshot import InfluencerDailySnapshot
from models.influencer_lookup_alias import InfluencerLookupAlias
from models.influencer_profile import InfluencerProfile
from models.influencer_query_task import InfluencerQueryTask
from models.influencer_scrape_attempt import InfluencerScrapeAttempt

CORE_FIELDS = {"fans_count", "nickname"}
TZ_SHANGHAI = timezone(timedelta(hours=8))
SNAPSHOT_SCHEMA_VERSION = 2


def _today() -> date:
    return datetime.now(TZ_SHANGHAI).date()


async def create_query_task(
    input_value: str,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
    input_mode: str = "resolve",
) -> uuid.UUID:
    """Create a new query_task record. Returns its query_id."""
    async with async_session_factory() as db:
        task = InfluencerQueryTask(
            input_value=input_value,
            lookup_key=lookup_key,
            alias_type=alias_type,
            alias_value=alias_value,
            source="scrape",
            status="pending",
            input_mode=input_mode,
        )
        db.add(task)
        await db.commit()
        return task.id


async def link_to_root_task(query_id: uuid.UUID, root_query_id: uuid.UUID) -> None:
    async with async_session_factory() as db:
        stmt = (
            update(InfluencerQueryTask)
            .where(InfluencerQueryTask.id == query_id)
            .values(deduped_to_query_id=root_query_id, status="pending", source="scrape")
        )
        await db.execute(stmt)
        await db.commit()


async def check_alias(alias_type: str, alias_value: str) -> dict | None:
    """Look up a canonical_douyin_id from the alias table."""
    async with async_session_factory() as db:
        stmt = select(InfluencerLookupAlias).where(
            InfluencerLookupAlias.alias_type == alias_type,
            InfluencerLookupAlias.alias_value == alias_value,
        )
        result = await db.execute(stmt)
        row = result.scalar_one_or_none()
        if row:
            return {"canonical_douyin_id": row.canonical_douyin_id, "profile_id": row.profile_id}
    return None


async def check_daily_snapshot(canonical_douyin_id: str) -> dict | None:
    """Check for today's high-quality snapshot by canonical ID."""
    today = _today()
    async with async_session_factory() as db:
        stmt = select(InfluencerDailySnapshot).where(
            InfluencerDailySnapshot.canonical_douyin_id == canonical_douyin_id,
            InfluencerDailySnapshot.snapshot_date == today,
            InfluencerDailySnapshot.status.in_(["succeeded", "partial"]),
        )
        result = await db.execute(stmt)
        row = result.scalar_one_or_none()
        if row:
            if not _snapshot_is_current(row.data):
                return None
            return {
                "snapshot_id": row.id,
                "profile_id": row.profile_id,
                "canonical_douyin_id": row.canonical_douyin_id,
                "snapshot_date": str(row.snapshot_date),
                "data": row.data,
                "completeness": float(row.completeness or 0),
                "status": row.status,
                "query_count": row.query_count,
            }
    return None


async def get_daily_snapshot_by_id(snapshot_id: int) -> dict | None:
    """Load a daily snapshot by primary key."""
    async with async_session_factory() as db:
        row = await db.get(InfluencerDailySnapshot, snapshot_id)
        if row:
            return {
                "snapshot_id": row.id,
                "profile_id": row.profile_id,
                "canonical_douyin_id": row.canonical_douyin_id,
                "snapshot_date": str(row.snapshot_date),
                "data": row.data,
                "completeness": float(row.completeness or 0),
                "status": row.status,
            }
    return None


async def check_daily_lookup(alias_type: str, alias_value: str) -> dict | None:
    """Check today's input-value-level cache."""
    today = _today()
    async with async_session_factory() as db:
        stmt = select(InfluencerDailyLookupResult).where(
            InfluencerDailyLookupResult.alias_type == alias_type,
            InfluencerDailyLookupResult.alias_value == alias_value,
            InfluencerDailyLookupResult.snapshot_date == today,
        )
        result = await db.execute(stmt)
        row = result.scalar_one_or_none()
        if row:
            return {
                "id": row.id,
                "result": row.result,
                "profile_id": row.profile_id,
                "canonical_douyin_id": row.canonical_douyin_id,
                "snapshot_id": row.snapshot_id,
                "snapshot_date": str(row.snapshot_date),
                "resolved_as": row.resolved_as,
                "resolution_path": row.resolution_path,
                "candidates": row.candidates,
            }
    return None


async def get_daily_lookup_by_id(lookup_result_id: int) -> dict | None:
    """Load a daily lookup result by primary key."""
    async with async_session_factory() as db:
        row = await db.get(InfluencerDailyLookupResult, lookup_result_id)
        if row:
            return {
                "id": row.id,
                "result": row.result,
                "profile_id": row.profile_id,
                "canonical_douyin_id": row.canonical_douyin_id,
                "snapshot_id": row.snapshot_id,
                "snapshot_date": str(row.snapshot_date),
                "resolved_as": row.resolved_as,
                "resolution_path": row.resolution_path,
                "candidates": row.candidates,
            }
    return None


async def hit_daily_snapshot(snapshot_id: int) -> None:
    """Increment query_count on a daily_snapshot."""
    async with async_session_factory() as db:
        now = datetime.now(TZ_SHANGHAI)
        stmt = (
            update(InfluencerDailySnapshot)
            .where(InfluencerDailySnapshot.id == snapshot_id)
            .values(query_count=InfluencerDailySnapshot.query_count + 1, last_hit_at=now)
        )
        await db.execute(stmt)
        await db.commit()


async def hit_daily_lookup(lookup_id: int) -> None:
    """Increment query_count on a daily_lookup_result."""
    async with async_session_factory() as db:
        now = datetime.now(TZ_SHANGHAI)
        stmt = (
            update(InfluencerDailyLookupResult)
            .where(InfluencerDailyLookupResult.id == lookup_id)
            .values(
                query_count=InfluencerDailyLookupResult.query_count + 1,
                last_hit_at=now,
            )
        )
        await db.execute(stmt)
        await db.commit()


async def mark_query_cache(
    query_id: uuid.UUID,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
    input_value: str,
    canonical_douyin_id: str | None,
    snapshot_id: int | None,
    lookup_result_id: int | None,
    profile_id: int | None,
    status: str,
    input_mode: str = "resolve",
    resolved_as: str | None = None,
    resolution_path: str | None = None,
    candidates: list[dict[str, Any]] | None = None,
    selection_mode: str | None = None,
) -> None:
    """Insert a query_task record for a cache hit."""
    async with async_session_factory() as db:
        task = InfluencerQueryTask(
            id=query_id,
            input_value=input_value,
            lookup_key=lookup_key,
            alias_type=alias_type,
            alias_value=alias_value,
            source="cache",
            status=status,
            input_mode=input_mode,
            resolved_as=resolved_as,
            resolution_path=resolution_path,
            candidates=candidates,
            selection_mode=selection_mode,
            canonical_douyin_id=canonical_douyin_id,
            snapshot_id=snapshot_id,
            lookup_result_id=lookup_result_id,
            profile_id=profile_id,
        )
        db.add(task)
        await db.commit()


async def check_in_flight(
    canonical_douyin_id: str | None,
    alias_type: str,
    alias_value: str,
) -> uuid.UUID | None:
    """Check if there's an active (root) task for the same target."""
    now = datetime.now(TZ_SHANGHAI)
    cutoff = now - timedelta(minutes=settings.task_timeout_minutes)
    async with async_session_factory() as db:
        conditions = [
            InfluencerQueryTask.status.in_(["pending", "running"]),
            InfluencerQueryTask.created_at > cutoff,
            InfluencerQueryTask.deduped_to_query_id.is_(None),
        ]
        if canonical_douyin_id:
            c = conditions + [
                InfluencerQueryTask.canonical_douyin_id == canonical_douyin_id
            ]
        else:
            c = conditions + [
                InfluencerQueryTask.alias_type == alias_type,
                InfluencerQueryTask.alias_value == alias_value,
            ]
        stmt = select(InfluencerQueryTask.id).where(and_(*c)).limit(1)
        result = await db.execute(stmt)
        row = result.scalar_one_or_none()
        return row if row else None


async def resolve_query(query_id: uuid.UUID) -> dict | None:
    """Resolve a query_task by id, following dedup chain and applying lazy timeout."""
    async with async_session_factory() as db:
        task = await db.get(InfluencerQueryTask, query_id)
        if task is None:
            return None

        # Follow dedup chain to root
        root = task
        if root.deduped_to_query_id:
            root = await db.get(InfluencerQueryTask, root.deduped_to_query_id)
            if root is None:
                root = task

        # Lazy timeout
        now = datetime.now(TZ_SHANGHAI)
        cutoff = now - timedelta(minutes=settings.task_timeout_minutes)
        if root.status in ("pending", "running") and root.created_at < cutoff:
            # Mark root + all children as timed out
            await _batch_timeout(db, root.id)
            root.status = "failed"
            root.error_code = "task_timeout"

        # If current task is deduped, sync root result back
        _sync_result(task, root)

        return {
            "query_id": str(task.id),
            "status": task.status,
            "source": task.source,
            "input_mode": task.input_mode,
            "resolved_as": task.resolved_as,
            "resolution_path": task.resolution_path,
            "candidates": task.candidates,
            "selected_candidate_id": task.selected_candidate_id,
            "selection_mode": task.selection_mode,
            "alias_type": task.alias_type,
            "alias_value": task.alias_value,
            "canonical_douyin_id": task.canonical_douyin_id,
            "snapshot_id": task.snapshot_id,
            "profile_id": task.profile_id,
            "lookup_result_id": task.lookup_result_id,
            "error_code": task.error_code,
            "error_detail": task.error_detail,
        }


async def _batch_timeout(db, root_id: uuid.UUID) -> None:
    """Mark root + all deduped children as failed/task_timeout."""
    now = datetime.now(TZ_SHANGHAI)
    stmt = (
        update(InfluencerQueryTask)
        .where(
            (InfluencerQueryTask.id == root_id)
            | (InfluencerQueryTask.deduped_to_query_id == root_id)
        )
        .values(status="failed", error_code="task_timeout", updated_at=now)
    )
    await db.execute(stmt)
    await db.commit()


def _sync_result(task: InfluencerQueryTask, root: InfluencerQueryTask) -> None:
    """Sync root result fields onto the child task (in-memory, for API response)."""
    if task.id == root.id:
        return
    task.status = root.status
    task.source = root.source
    task.input_mode = root.input_mode
    task.resolved_as = root.resolved_as
    task.resolution_path = root.resolution_path
    task.candidates = root.candidates
    task.selected_candidate_id = root.selected_candidate_id
    task.selection_mode = root.selection_mode
    task.canonical_douyin_id = root.canonical_douyin_id
    task.snapshot_id = root.snapshot_id
    task.profile_id = root.profile_id
    task.lookup_result_id = root.lookup_result_id
    task.error_code = root.error_code
    task.error_detail = root.error_detail


async def update_task_running(query_id: uuid.UUID, celery_task_id: uuid.UUID) -> None:
    async with async_session_factory() as db:
        now = datetime.now(TZ_SHANGHAI)
        stmt = (
            update(InfluencerQueryTask)
            .where(InfluencerQueryTask.id == query_id)
            .values(status="running", celery_task_id=celery_task_id, updated_at=now)
        )
        await db.execute(stmt)
        await db.commit()


async def persist_scrape_result(
    root_query_id: uuid.UUID,
    input_value: str,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
    canonical_douyin_id: str | None,
    chanmama_author_id: str | None,
    data: dict[str, Any],
    completeness: float,
    status: str,
    error_code: str | None,
    error_detail: str | None,
    duration_ms: int,
    raw_data: dict[str, Any] | None = None,
    input_mode: str | None = None,
    resolved_as: str | None = None,
    resolution_path: str | None = None,
    selection_mode: str | None = None,
) -> dict:
    """Persist a completed scrape attempt and all derived records.

    Returns the snapshot data dict for the API response.
    """
    today = _today()
    now = datetime.now(TZ_SHANGHAI)
    raw_payload = raw_data if raw_data is not None else data

    async with async_session_factory() as db:
        # 1. Write scrape_attempt (always)
        attempt = InfluencerScrapeAttempt(
            canonical_douyin_id=canonical_douyin_id,
            alias_type=alias_type,
            alias_value=alias_value,
            input_value=input_value,
            snapshot_date=today,
            status=status,
            completeness=completeness,
            data=data,
            raw_data=raw_payload,
            error_code=error_code,
            error_detail=error_detail,
            duration_ms=duration_ms,
        )
        db.add(attempt)
        await db.flush()

        profile_id = None
        snapshot_id = None
        lookup_result_id = None
        response_data = {}
        response_completeness = completeness

        if status in ("succeeded", "partial"):
            is_qualifying = _is_qualifying(status, data)
            if is_qualifying:
                # 2a. Write daily_snapshot
                profile_id = await _upsert_profile(
                    db, canonical_douyin_id, chanmama_author_id, data, completeness, today
                )
                result = await db.execute(
                    insert(InfluencerDailySnapshot)
                    .values(
                        profile_id=profile_id,
                        canonical_douyin_id=canonical_douyin_id,
                        snapshot_date=today,
                        data=data,
                        raw_data=raw_payload,
                        attempt_id=attempt.id,
                        completeness=completeness,
                        status="succeeded" if status == "succeeded" else "partial",
                    )
                    .on_conflict_do_nothing()
                    .returning(InfluencerDailySnapshot.id)
                )
                row = result.scalar_one_or_none()
                if row:
                    snapshot_id = row
                    await db.flush()
                else:
                    # Conflict — read existing snapshot
                    existing = await db.execute(
                        select(InfluencerDailySnapshot).where(
                            InfluencerDailySnapshot.canonical_douyin_id == canonical_douyin_id,
                            InfluencerDailySnapshot.snapshot_date == today,
                        )
                    )
                    existing_row = existing.scalar_one_or_none()
                    if existing_row:
                        snapshot_id = existing_row.id
                        if not _snapshot_is_current(existing_row.data):
                            existing_row.data = data
                            existing_row.raw_data = raw_payload
                            existing_row.attempt_id = attempt.id
                            existing_row.completeness = completeness
                            existing_row.status = "succeeded" if status == "succeeded" else "partial"
                            response_data = data
                            response_completeness = completeness
                        else:
                            response_data = existing_row.data
                            response_completeness = float(existing_row.completeness or 0)

                if snapshot_id:
                    await db.execute(
                        update(InfluencerProfile)
                        .where(InfluencerProfile.id == profile_id)
                        .values(
                            snapshot_id=snapshot_id,
                            snapshot_date=today,
                            completeness=response_completeness,
                            updated_at=now,
                        )
                    )

                # 2b. Upsert daily_lookup_results
                lr_result = await db.execute(
                    insert(InfluencerDailyLookupResult)
                    .values(
                        alias_type=alias_type,
                        alias_value=alias_value,
                        snapshot_date=today,
                        result="hit",
                        profile_id=profile_id,
                        canonical_douyin_id=canonical_douyin_id,
                        snapshot_id=snapshot_id,
                        resolved_as=resolved_as,
                        resolution_path=resolution_path,
                    )
                    .on_conflict_do_update(
                        index_elements=["alias_type", "alias_value", "snapshot_date"],
                        set_=dict(
                            result="hit",
                            profile_id=profile_id,
                            canonical_douyin_id=canonical_douyin_id,
                            snapshot_id=snapshot_id,
                            resolved_as=resolved_as,
                            resolution_path=resolution_path,
                        ),
                    )
                    .returning(InfluencerDailyLookupResult.id)
                )
                lr_row = lr_result.scalar_one_or_none()
                if lr_row:
                    lookup_result_id = lr_row

                # 2c. Upsert lookup_aliases (stable types + confirmed nickname)
                await _upsert_aliases(db, alias_type, alias_value, canonical_douyin_id, profile_id)

                if not response_data:
                    response_data = data

            else:
                # Low quality partial — only daily_lookup_results, no daily_snapshot
                lr_result = await db.execute(
                    insert(InfluencerDailyLookupResult)
                    .values(
                        alias_type=alias_type,
                        alias_value=alias_value,
                        snapshot_date=today,
                        result="low_quality_partial",
                        profile_id=None,
                        canonical_douyin_id=canonical_douyin_id,
                        snapshot_id=None,
                        resolved_as=resolved_as,
                        resolution_path=resolution_path,
                    )
                    .on_conflict_do_update(
                        index_elements=["alias_type", "alias_value", "snapshot_date"],
                        set_=dict(
                            result="low_quality_partial",
                            canonical_douyin_id=canonical_douyin_id,
                            resolved_as=resolved_as,
                            resolution_path=resolution_path,
                        ),
                    )
                    .returning(InfluencerDailyLookupResult.id)
                )
                lr_row = lr_result.scalar_one_or_none()
                if lr_row:
                    lookup_result_id = lr_row
                response_data = data

        elif status == "not_found":
            # Write daily_lookup_results (not_found negative cache)
            lr_result = await db.execute(
                insert(InfluencerDailyLookupResult)
                .values(
                    alias_type=alias_type,
                    alias_value=alias_value,
                    snapshot_date=today,
                    result="not_found",
                    resolved_as=resolved_as,
                    resolution_path=resolution_path,
                )
                .on_conflict_do_update(
                    index_elements=["alias_type", "alias_value", "snapshot_date"],
                    set_=dict(
                        result="not_found",
                        resolved_as=resolved_as,
                        resolution_path=resolution_path,
                    ),
                )
                .returning(InfluencerDailyLookupResult.id)
            )
            lr_row = lr_result.scalar_one_or_none()
            if lr_row:
                lookup_result_id = lr_row

        # 3. Update attempt with profile_id
        attempt.profile_id = profile_id
        await db.flush()

        # 4. Update root query + all deduped children
        task_status = status if status != "partial" else "partial"
        _status = task_status
        _error = error_code
        stmt = (
            update(InfluencerQueryTask)
            .where(
                (InfluencerQueryTask.id == root_query_id)
                | (InfluencerQueryTask.deduped_to_query_id == root_query_id)
            )
            .values(
                status=_status,
                input_mode=input_mode or InfluencerQueryTask.input_mode,
                resolved_as=resolved_as,
                resolution_path=resolution_path,
                selection_mode=selection_mode,
                canonical_douyin_id=canonical_douyin_id,
                profile_id=profile_id,
                snapshot_id=snapshot_id,
                lookup_result_id=lookup_result_id,
                error_code=_error,
                error_detail=error_detail,
                updated_at=now,
            )
        )
        await db.execute(stmt)

        await db.commit()

        return {
            "status": _status,
            "canonical_douyin_id": canonical_douyin_id,
            "snapshot_id": snapshot_id,
            "profile_id": profile_id,
            "lookup_result_id": lookup_result_id,
            "data": response_data,
            "completeness": response_completeness,
            "snapshot_date": str(today),
            "input_mode": input_mode,
            "resolved_as": resolved_as,
            "resolution_path": resolution_path,
            "selection_mode": selection_mode,
        }


async def persist_ambiguous_result(
    root_query_id: uuid.UUID,
    input_value: str,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
    candidates: list[dict[str, Any]],
    duration_ms: int,
    input_mode: str,
    resolution_path: str = "nickname_candidates",
) -> dict:
    """Persist a candidate-confirmation result without creating a snapshot."""
    today = _today()
    now = datetime.now(TZ_SHANGHAI)

    async with async_session_factory() as db:
        attempt = InfluencerScrapeAttempt(
            alias_type=alias_type,
            alias_value=alias_value,
            input_value=input_value,
            snapshot_date=today,
            status="needs_confirmation",
            completeness=0.0,
            data={"candidates": candidates},
            raw_data={"candidates": candidates},
            duration_ms=duration_ms,
        )
        db.add(attempt)
        await db.flush()

        lr_result = await db.execute(
            insert(InfluencerDailyLookupResult)
            .values(
                alias_type=alias_type,
                alias_value=alias_value,
                snapshot_date=today,
                result="ambiguous",
                resolved_as="nickname",
                resolution_path=resolution_path,
                candidates=candidates,
            )
            .on_conflict_do_update(
                index_elements=["alias_type", "alias_value", "snapshot_date"],
                set_=dict(
                    result="ambiguous",
                    resolved_as="nickname",
                    resolution_path=resolution_path,
                    candidates=candidates,
                ),
            )
            .returning(InfluencerDailyLookupResult.id)
        )
        lookup_result_id = lr_result.scalar_one_or_none()

        stmt = (
            update(InfluencerQueryTask)
            .where(
                (InfluencerQueryTask.id == root_query_id)
                | (InfluencerQueryTask.deduped_to_query_id == root_query_id)
            )
            .values(
                status="needs_confirmation",
                input_mode=input_mode,
                resolved_as="nickname",
                resolution_path=resolution_path,
                candidates=candidates,
                lookup_result_id=lookup_result_id,
                error_code=None,
                error_detail=None,
                updated_at=now,
            )
        )
        await db.execute(stmt)
        await db.commit()

        return {
            "status": "needs_confirmation",
            "canonical_douyin_id": None,
            "snapshot_id": None,
            "profile_id": None,
            "lookup_result_id": lookup_result_id,
            "data": {},
            "completeness": 0.0,
            "snapshot_date": str(today),
            "input_mode": input_mode,
            "resolved_as": "nickname",
            "resolution_path": resolution_path,
            "candidates": candidates,
        }


async def confirm_query_candidate(query_id: uuid.UUID, candidate_id: str) -> dict[str, Any]:
    """Confirm a candidate once; repeated confirmation of the same candidate is idempotent."""
    async with async_session_factory() as db:
        task = await db.get(InfluencerQueryTask, query_id)
        if task is None:
            raise ValueError("query_not_found")

        root = task
        if root.deduped_to_query_id:
            root = await db.get(InfluencerQueryTask, root.deduped_to_query_id)
            if root is None:
                raise ValueError("query_not_found")

        candidates = root.candidates or []
        selected = None
        for candidate in candidates:
            if str(candidate.get("candidate_id")) == str(candidate_id):
                selected = candidate
                break

        if root.status != "needs_confirmation":
            if root.selected_candidate_id and str(root.selected_candidate_id) == str(candidate_id):
                return {
                    "action": "current",
                    "root_query_id": root.id,
                }
            if root.selected_candidate_id and str(root.selected_candidate_id) != str(candidate_id):
                raise ValueError("different_candidate_already_selected")
            raise ValueError("query_not_confirmable")

        created_date = root.created_at.astimezone(TZ_SHANGHAI).date()
        if created_date != _today():
            raise ValueError("confirmation_expired")

        if selected is None:
            raise ValueError("invalid_candidate")

        now = datetime.now(TZ_SHANGHAI)
        stmt = (
            update(InfluencerQueryTask)
            .where(
                (InfluencerQueryTask.id == root.id)
                | (InfluencerQueryTask.deduped_to_query_id == root.id)
            )
            .values(
                status="pending",
                source="scrape",
                resolved_as="nickname",
                selected_candidate_id=candidate_id,
                selection_mode="confirmed",
                error_code=None,
                error_detail=None,
                updated_at=now,
            )
        )
        await db.execute(stmt)
        await db.commit()

        return {
            "action": "start",
            "root_query_id": root.id,
            "input_value": root.input_value,
            "lookup_key": root.lookup_key,
            "alias_type": root.alias_type,
            "alias_value": root.alias_value,
            "input_mode": root.input_mode,
            "selected_candidate": selected,
        }


async def _upsert_profile(
    db,
    canonical_douyin_id: str,
    chanmama_author_id: str | None,
    data: dict[str, Any],
    completeness: float,
    snapshot_date: date,
) -> int:
    """Insert or field-level-merge the profile. Returns profile_id."""
    # Build COALESCE-based upsert for field-level merge
    field_cols = [
        "nickname", "avatar_url", "bio", "verified", "verification_reason",
        "category_tags", "fans_count", "following_count", "total_likes_received",
        "total_videos", "avg_video_views", "avg_video_likes", "avg_video_comments",
        "avg_video_shares", "total_live_sessions", "avg_live_viewers",
        "peak_live_viewers", "avg_live_duration_minutes", "total_products",
        "total_gmv", "avg_gmv_per_live", "conversion_rate",
        "audience_gender_male_pct", "audience_gender_female_pct",
        "audience_age_distribution", "audience_top_cities",
        "estimated_fee_range", "recent_brands",
    ]

    existing = await db.execute(
        select(InfluencerProfile).where(
            InfluencerProfile.canonical_douyin_id == canonical_douyin_id
        )
    )
    existing_row = existing.scalar_one_or_none()

    if existing_row:
        # Field-level merge: non-NULL new values overwrite, NULL keeps old
        for col_name in field_cols:
            new_val = data.get(col_name)
            if new_val is not None:
                setattr(existing_row, col_name, new_val)
        existing_row.chanmama_author_id = chanmama_author_id or existing_row.chanmama_author_id
        existing_row.snapshot_date = snapshot_date
        existing_row.completeness = completeness
        existing_row.updated_at = datetime.now(TZ_SHANGHAI)
        await db.flush()
        return existing_row.id
    else:
        # Insert new profile
        profile_data = {"canonical_douyin_id": canonical_douyin_id}
        if chanmama_author_id:
            profile_data["chanmama_author_id"] = chanmama_author_id
        for col_name in field_cols:
            profile_data[col_name] = data.get(col_name)
        profile_data["snapshot_date"] = snapshot_date
        profile_data["completeness"] = completeness
        profile = InfluencerProfile(**profile_data)
        db.add(profile)
        await db.flush()
        return profile.id


async def _upsert_aliases(
    db,
    alias_type: str,
    alias_value: str,
    canonical_douyin_id: str,
    profile_id: int,
) -> None:
    """Write lookup_aliases for stable identifier types.

    Rules:
    - sec_uid, short_id, chanmama_author_id → always write
    - short_link → never write to aliases (only daily_lookup_results)
    - search_term → never write directly; only nickname_confirmed after exact match
    """
    if alias_type in ("short_link", "search_term"):
        return

    now = datetime.now(TZ_SHANGHAI)
    await db.execute(
        insert(InfluencerLookupAlias)
        .values(
            alias_type=alias_type,
            alias_value=alias_value,
            canonical_douyin_id=canonical_douyin_id,
            profile_id=profile_id,
            last_seen_at=now,
        )
        .on_conflict_do_update(
            index_elements=["alias_type", "alias_value"],
            set_=dict(
                canonical_douyin_id=canonical_douyin_id,
                profile_id=profile_id,
                last_seen_at=now,
            ),
        )
    )


def _is_qualifying(status: str, data: dict[str, Any]) -> bool:
    """Determine if a partial result qualifies for daily_snapshot and profile update."""
    if status == "succeeded":
        return True
    # Core fields must be present: fans_count AND nickname
    return data.get("fans_count") is not None and data.get("nickname") is not None


def _snapshot_is_current(data: dict[str, Any] | None) -> bool:
    if not isinstance(data, dict):
        return False
    meta = data.get("_meta") or {}
    return int(meta.get("schema_version") or 0) >= SNAPSHOT_SCHEMA_VERSION


async def get_latest_profile(douyin_id: str) -> dict | None:
    """Get the latest profile by canonical ID (or alias lookup)."""
    async with async_session_factory() as db:
        stmt = select(InfluencerProfile).where(
            InfluencerProfile.canonical_douyin_id == douyin_id
        )
        result = await db.execute(stmt)
        row = result.scalar_one_or_none()
        if row:
            today = _today()
            is_today = row.snapshot_date == today
            stale_days = (today - row.snapshot_date).days if row.snapshot_date else None
            snapshot_data = None
            if row.snapshot_id:
                snapshot = await db.get(InfluencerDailySnapshot, row.snapshot_id)
                if snapshot:
                    snapshot_data = snapshot.data
            return {
                "canonical_douyin_id": row.canonical_douyin_id,
                "data": snapshot_data or _profile_to_dict(row),
                "snapshot_date": str(row.snapshot_date),
                "is_today": is_today,
                "stale_days": stale_days,
                "completeness": float(row.completeness or 0),
            }
    return None


def _profile_to_dict(row: InfluencerProfile) -> dict[str, Any]:
    """Convert a profile ORM row to a dict for API response."""
    def decimal_or_none(value: Any) -> float | None:
        return float(value) if value is not None else None

    return {
        "nickname": row.nickname,
        "avatar_url": row.avatar_url,
        "bio": row.bio,
        "verified": row.verified,
        "verification_reason": row.verification_reason,
        "category_tags": row.category_tags,
        "fans_count": row.fans_count,
        "following_count": row.following_count,
        "total_likes_received": row.total_likes_received,
        "total_videos": row.total_videos,
        "avg_video_views": row.avg_video_views,
        "avg_video_likes": row.avg_video_likes,
        "avg_video_comments": row.avg_video_comments,
        "avg_video_shares": row.avg_video_shares,
        "total_live_sessions": row.total_live_sessions,
        "avg_live_viewers": row.avg_live_viewers,
        "peak_live_viewers": row.peak_live_viewers,
        "avg_live_duration_minutes": row.avg_live_duration_minutes,
        "total_products": row.total_products,
        "total_gmv": decimal_or_none(row.total_gmv),
        "avg_gmv_per_live": decimal_or_none(row.avg_gmv_per_live),
        "conversion_rate": decimal_or_none(row.conversion_rate),
        "audience_gender_male_pct": decimal_or_none(row.audience_gender_male_pct),
        "audience_gender_female_pct": decimal_or_none(row.audience_gender_female_pct),
        "audience_age_distribution": row.audience_age_distribution,
        "audience_top_cities": row.audience_top_cities,
        "estimated_fee_range": row.estimated_fee_range,
        "recent_brands": row.recent_brands,
    }
