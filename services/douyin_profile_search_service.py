"""Persistence helpers for Douyin profile search fallback tasks."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, update

from config.settings import settings
from models.database import async_session_factory
from models.douyin_profile_search_task import DouyinProfileSearchTask

TZ_SHANGHAI = timezone(timedelta(hours=8))


async def create_douyin_profile_search_task(
    input_value: str,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
) -> uuid.UUID:
    async with async_session_factory() as db:
        task = DouyinProfileSearchTask(
            input_value=input_value,
            lookup_key=lookup_key,
            alias_type=alias_type,
            alias_value=alias_value,
            source="douyin_search",
            status="pending",
            input_mode="id",
        )
        db.add(task)
        await db.commit()
        return task.id


async def update_douyin_profile_search_running(
    query_id: uuid.UUID,
    celery_task_id: uuid.UUID,
) -> None:
    async with async_session_factory() as db:
        now = datetime.now(TZ_SHANGHAI)
        stmt = (
            update(DouyinProfileSearchTask)
            .where(DouyinProfileSearchTask.id == query_id)
            .values(status="running", celery_task_id=celery_task_id, updated_at=now)
        )
        await db.execute(stmt)
        await db.commit()


async def persist_douyin_profile_search_result(
    query_id: uuid.UUID,
    *,
    status: str,
    data: dict[str, Any] | None = None,
    candidates: list[dict[str, Any]] | None = None,
    raw_data: dict[str, Any] | None = None,
    error_code: str | None = None,
    error_detail: str | None = None,
    duration_ms: int | None = None,
    resolved_as: str | None = None,
    resolution_path: str | None = None,
) -> dict[str, Any] | None:
    async with async_session_factory() as db:
        now = datetime.now(TZ_SHANGHAI)
        stmt = (
            update(DouyinProfileSearchTask)
            .where(DouyinProfileSearchTask.id == query_id)
            .values(
                status=status,
                data=data,
                candidates=candidates,
                raw_data=raw_data,
                error_code=error_code,
                error_detail=error_detail,
                duration_ms=duration_ms,
                resolved_as=resolved_as,
                resolution_path=resolution_path,
                updated_at=now,
            )
            .returning(DouyinProfileSearchTask)
        )
        result = await db.execute(stmt)
        row = result.scalar_one_or_none()
        await db.commit()
        return _task_dict(row) if row else None


async def get_douyin_profile_search_task(query_id: uuid.UUID) -> dict[str, Any] | None:
    async with async_session_factory() as db:
        row = await db.get(DouyinProfileSearchTask, query_id)
        if row is None:
            return None

        now = datetime.now(TZ_SHANGHAI)
        cutoff = now - timedelta(minutes=settings.task_timeout_minutes)
        if row.status in ("pending", "running") and row.created_at < cutoff:
            row.status = "failed"
            row.error_code = "task_timeout"
            row.error_detail = "Douyin profile search task timed out"
            row.resolution_path = "failed"
            row.updated_at = now
            await db.commit()

        return _task_dict(row)


def _task_dict(row: DouyinProfileSearchTask | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "query_id": str(row.id),
        "status": row.status,
        "source": row.source,
        "input_mode": row.input_mode,
        "resolved_as": row.resolved_as,
        "resolution_path": row.resolution_path,
        "data": row.data,
        "candidates": row.candidates,
        "raw_data": row.raw_data,
        "error_code": row.error_code,
        "error_detail": row.error_detail,
        "duration_ms": row.duration_ms,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
