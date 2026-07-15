"""Scrape task — executed by Celery worker (single concurrency, chanmama queue)."""

from __future__ import annotations

import asyncio
import time
import uuid

import redis

from config.logging_config import logger
from config.settings import settings
from services.influencer_service import (
    check_daily_lookup,
    check_daily_snapshot,
    persist_ambiguous_result,
    persist_scrape_result,
    update_task_running,
)
from services.douyin_id_normalizer import is_id_like, normalize_for_nickname
from tasks.celery_app import app
from web.browser_manager import browser_manager
from web.chanmama.scraper import ChanmamaScraper
from web.session import BrowserSession

REDIS_LOCK_TTL = 360


@app.task(bind=True, queue="chanmama")
def scrape_influencer(
    self,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
    input_value: str,
    canonical_douyin_id: str | None,
    root_query_id: str,
    input_mode: str = "resolve",
    selected_candidate: dict | None = None,
) -> dict:
    """Scrape an influencer from chanmama and persist results.

    Parameters sent from API handler (all serializable):
    - lookup_key: what to type in the search box
    - alias_type: search_term / sec_uid / short_id / short_link
    - alias_value: normalized value
    - input_value: user's original input
    - canonical_douyin_id: from alias lookup, or None
    - root_query_id: UUID string of the root query_task
    """
    return asyncio.run(
        _async_scrape(
            celery_task_id=uuid.UUID(self.request.id),
            lookup_key=lookup_key,
            alias_type=alias_type,
            alias_value=alias_value,
            input_value=input_value,
            canonical_douyin_id=canonical_douyin_id,
            root_query_id=uuid.UUID(root_query_id),
            input_mode=input_mode,
            selected_candidate=selected_candidate,
        )
    )


async def _async_scrape(
    celery_task_id: uuid.UUID,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
    input_value: str,
    canonical_douyin_id: str | None,
    root_query_id: uuid.UUID,
    input_mode: str,
    selected_candidate: dict | None,
) -> dict:
    start_time = time.monotonic()
    r = redis.from_url(settings.redis_url)
    lock_key = f"scrape:{alias_type}:{alias_value}:{_today_str()}"
    browser_started = False

    # 1. Mark task running
    await update_task_running(root_query_id, celery_task_id)

    # 2. Acquire Redis lock
    lock = r.lock(lock_key, timeout=REDIS_LOCK_TTL)
    acquired = lock.acquire(blocking=True, blocking_timeout=60)
    if not acquired:
        return await _finish_failed(
            root_query_id, input_value, lookup_key, alias_type, alias_value,
            "lock_timeout", "Could not acquire scrape lock", int((time.monotonic() - start_time) * 1000),
            input_mode,
        )

    try:
        # 3. Double-check caches
        if canonical_douyin_id:
            snap = await check_daily_snapshot(canonical_douyin_id)
            if snap:
                return await _finish_from_cache(
                    root_query_id, input_value, lookup_key, alias_type, alias_value,
                    snap, canonical_douyin_id, int((time.monotonic() - start_time) * 1000),
                    input_mode, "id" if input_mode == "id" else None, "cache_hit", None,
                )

        dl = await check_daily_lookup(alias_type, alias_value)
        if dl:
            if dl["result"] == "not_found":
                if not (input_mode == "resolve" and is_id_like(alias_type, alias_value)):
                    return await _finish_not_found(
                        root_query_id, input_value, lookup_key, alias_type, alias_value,
                        int((time.monotonic() - start_time) * 1000),
                        input_mode, "not_found",
                    )
            if dl["result"] == "ambiguous" and not selected_candidate:
                return await persist_ambiguous_result(
                    root_query_id=root_query_id,
                    input_value=input_value,
                    lookup_key=lookup_key,
                    alias_type=alias_type,
                    alias_value=alias_value,
                    candidates=dl.get("candidates") or [],
                    duration_ms=int((time.monotonic() - start_time) * 1000),
                    input_mode=input_mode,
                    resolution_path=dl.get("resolution_path") or "nickname_candidates",
                )
            if dl["result"] == "low_quality_partial":
                return await _finish_lqp(
                    root_query_id, input_value, lookup_key, alias_type, alias_value,
                    int((time.monotonic() - start_time) * 1000),
                    input_mode,
                )
            if dl["result"] == "hit" and dl["snapshot_id"]:
                snap = await check_daily_snapshot(dl["canonical_douyin_id"])
                if snap:
                    return await _finish_from_cache(
                        root_query_id, input_value, lookup_key, alias_type, alias_value,
                        snap, dl["canonical_douyin_id"],
                        int((time.monotonic() - start_time) * 1000),
                        input_mode, dl.get("resolved_as"), dl.get("resolution_path"), None,
                    )

        scraper = ChanmamaScraper()

        try:
            # Prefer Chanmama's frontend API flow. The live web login page is QR-only,
            # so browser automation is now just a fallback for future selector tuning.
            result, effective_alias_type, effective_alias_value, resolution_path, resolved_as, selection_mode = (
                await _run_resolution(scraper, lookup_key, alias_type, alias_value, input_value, input_mode, selected_candidate)
            )
        except Exception:
            if not settings.browser_fallback_enabled:
                raise
            await browser_manager.start()
            browser_started = True
            session = BrowserSession.create("chanmama")
            async with browser_manager.new_page(session) as page:
                result = await scraper.execute(page, lookup_key)
                effective_alias_type = alias_type
                effective_alias_value = alias_value
                resolution_path = "browser_fallback"
                resolved_as = None
                selection_mode = None
                await browser_manager.save_session(page, session)

        # 5. Persist
        duration_ms = int((time.monotonic() - start_time) * 1000)
        if result["status"] == "needs_confirmation":
            return await persist_ambiguous_result(
                root_query_id=root_query_id,
                input_value=input_value,
                lookup_key=lookup_key,
                alias_type=effective_alias_type,
                alias_value=effective_alias_value,
                candidates=result.get("candidates") or [],
                duration_ms=duration_ms,
                input_mode=input_mode,
                resolution_path=resolution_path,
            )

        return await persist_scrape_result(
            root_query_id=root_query_id,
            input_value=input_value,
            lookup_key=lookup_key,
            alias_type=effective_alias_type,
            alias_value=effective_alias_value,
            canonical_douyin_id=result["canonical_douyin_id"],
            chanmama_author_id=result["chanmama_author_id"],
            data=result["data"],
            completeness=result["completeness"],
            status=result["status"],
            error_code=None,
            error_detail=None,
            duration_ms=duration_ms,
            raw_data=result.get("raw_data"),
            input_mode=input_mode,
            resolved_as=resolved_as,
            resolution_path=resolution_path,
            selection_mode=selection_mode,
        )

    except Exception as exc:
        error_str = str(exc)
        error_code = "upstream_unreachable"
        if "login_failed" in error_str:
            error_code = "login_failed"
        elif "captcha_required" in error_str:
            error_code = "captcha_required"
        elif "extraction_failed" in error_str:
            error_code = "extraction_failed"
        logger.error("Scrape failed", error=error_str, query_id=str(root_query_id))
        return await _finish_failed(
            root_query_id, input_value, lookup_key, alias_type, alias_value,
            error_code, error_str,
            int((time.monotonic() - start_time) * 1000),
            input_mode,
        )
    finally:
        if browser_started:
            try:
                await browser_manager.stop()
            except Exception:
                pass
        try:
            lock.release()
        except Exception:
            pass


async def _run_resolution(
    scraper: ChanmamaScraper,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
    input_value: str,
    input_mode: str,
    selected_candidate: dict | None,
):
    if selected_candidate:
        _, nick_lookup, nick_alias_type, nick_alias_value = normalize_for_nickname(input_value)
        result = await scraper.execute_candidate(nick_lookup, selected_candidate)
        return (
            result,
            nick_alias_type,
            nick_alias_value,
            "nickname_confirmed",
            "nickname",
            "confirmed",
        )

    if input_mode == "id":
        result = await scraper.execute_by_id(lookup_key)
        if result["status"] == "not_found":
            return result, alias_type, alias_value, "not_found", None, None
        return result, alias_type, alias_value, "id_hit", "id", "auto_id"

    if input_mode == "nickname":
        result = await scraper.execute_by_nickname(lookup_key)
        return _nickname_resolution_tuple(result, lookup_key, alias_type, alias_value, "nickname")

    if input_mode == "resolve" and is_id_like(alias_type, alias_value):
        id_result = await scraper.execute_by_id(lookup_key)
        if id_result["status"] != "not_found":
            return id_result, alias_type, alias_value, "id_hit", "id", "auto_id"

        _, nick_lookup, nick_alias_type, nick_alias_value = normalize_for_nickname(input_value)
        nick_result = await scraper.execute_by_nickname(nick_lookup)
        path_prefix = "id_miss_"
        return _nickname_resolution_tuple(
            nick_result, nick_lookup, nick_alias_type, nick_alias_value, "resolve", path_prefix
        )

    result = await scraper.execute_by_nickname(lookup_key)
    return _nickname_resolution_tuple(result, lookup_key, alias_type, alias_value, "resolve")


def _nickname_resolution_tuple(
    result: dict,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
    input_mode: str,
    path_prefix: str = "",
):
    if result["status"] == "needs_confirmation":
        return result, alias_type, alias_value, f"{path_prefix}nickname_candidates", "nickname", None
    if result["status"] == "not_found":
        return result, alias_type, alias_value, "not_found", None, None
    selection_mode = "fallback_nickname" if path_prefix else "auto_nickname"
    return result, alias_type, alias_value, f"{path_prefix}nickname_hit", "nickname", selection_mode


async def _finish_failed(
    root_query_id, input_value, lookup_key, alias_type, alias_value,
    error_code, error_detail, duration_ms, input_mode,
) -> dict:
    return await persist_scrape_result(
        root_query_id=root_query_id,
        input_value=input_value,
        lookup_key=lookup_key,
        alias_type=alias_type,
        alias_value=alias_value,
        canonical_douyin_id=None,
        chanmama_author_id=None,
        data={},
        completeness=0.0,
        status="failed",
        error_code=error_code,
        error_detail=error_detail,
        duration_ms=duration_ms,
        input_mode=input_mode,
        resolution_path="failed",
    )


async def _finish_from_cache(
    root_query_id, input_value, lookup_key, alias_type, alias_value,
    snap, canonical_douyin_id, duration_ms, input_mode, resolved_as, resolution_path, selection_mode,
) -> dict:
    return await persist_scrape_result(
        root_query_id=root_query_id,
        input_value=input_value,
        lookup_key=lookup_key,
        alias_type=alias_type,
        alias_value=alias_value,
        canonical_douyin_id=canonical_douyin_id,
        chanmama_author_id=None,
        data=snap["data"],
        completeness=snap["completeness"],
        status=snap["status"],
        error_code=None,
        error_detail=None,
        duration_ms=duration_ms,
        input_mode=input_mode,
        resolved_as=resolved_as,
        resolution_path=resolution_path,
        selection_mode=selection_mode,
    )


async def _finish_not_found(
    root_query_id, input_value, lookup_key, alias_type, alias_value, duration_ms,
    input_mode, resolution_path,
) -> dict:
    return await persist_scrape_result(
        root_query_id=root_query_id,
        input_value=input_value,
        lookup_key=lookup_key,
        alias_type=alias_type,
        alias_value=alias_value,
        canonical_douyin_id=None,
        chanmama_author_id=None,
        data={},
        completeness=0.0,
        status="not_found",
        error_code=None,
        error_detail=None,
        duration_ms=duration_ms,
        input_mode=input_mode,
        resolution_path=resolution_path,
    )


async def _finish_lqp(
    root_query_id, input_value, lookup_key, alias_type, alias_value, duration_ms, input_mode,
) -> dict:
    return await persist_scrape_result(
        root_query_id=root_query_id,
        input_value=input_value,
        lookup_key=lookup_key,
        alias_type=alias_type,
        alias_value=alias_value,
        canonical_douyin_id=None,
        chanmama_author_id=None,
        data={},
        completeness=0.0,
        status="partial",
        error_code=None,
        error_detail=None,
        duration_ms=duration_ms,
        input_mode=input_mode,
        resolution_path="low_quality_partial",
    )


def _today_str() -> str:
    from datetime import datetime, timezone, timedelta
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
