"""Celery task for Douyin profile search fallback."""

from __future__ import annotations

import asyncio
import time
import uuid

from config.logging_config import logger
from services.douyin_profile_search_service import (
    persist_douyin_profile_search_result,
    update_douyin_profile_search_running,
)
from tasks.celery_app import app
from web.browser_manager import browser_manager
from web.douyin.search_scraper import DouyinProfileSearchScraper
from web.session import BrowserSession


@app.task(bind=True, queue="douyin")
def search_douyin_profile(
    self,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
    input_value: str,
    query_id: str,
) -> dict:
    return asyncio.run(
        _async_search_douyin_profile(
            celery_task_id=uuid.UUID(self.request.id),
            lookup_key=lookup_key,
            alias_type=alias_type,
            alias_value=alias_value,
            input_value=input_value,
            query_id=uuid.UUID(query_id),
        )
    )


async def _async_search_douyin_profile(
    *,
    celery_task_id: uuid.UUID,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
    input_value: str,
    query_id: uuid.UUID,
) -> dict:
    start_time = time.monotonic()
    await update_douyin_profile_search_running(query_id, celery_task_id)

    browser_started = False
    try:
        await browser_manager.start()
        browser_started = True
        session = BrowserSession.create("douyin")
        scraper = DouyinProfileSearchScraper()

        async with browser_manager.new_page(session, stealth=True) as page:
            result = await scraper.execute_by_id(page, lookup_key)
            duration_ms = int((time.monotonic() - start_time) * 1000)
            persisted = await persist_douyin_profile_search_result(
                query_id,
                status=result["status"],
                data=result.get("data"),
                candidates=result.get("candidates"),
                raw_data={
                    **(result.get("raw_data") or {}),
                    "input_value": input_value,
                    "lookup_key": lookup_key,
                    "alias_type": alias_type,
                    "alias_value": alias_value,
                },
                error_code=result.get("error_code"),
                error_detail=result.get("error_detail"),
                duration_ms=duration_ms,
                resolved_as=result.get("resolved_as"),
                resolution_path=result.get("resolution_path"),
            )
            return persisted or {"query_id": str(query_id), "status": result["status"]}

    except Exception as exc:
        error_detail = str(exc)
        error_code = _error_code(error_detail)
        logger.error("Douyin profile search failed", query_id=str(query_id), error=error_detail)
        duration_ms = int((time.monotonic() - start_time) * 1000)
        persisted = await persist_douyin_profile_search_result(
            query_id,
            status="failed",
            data=None,
            candidates=None,
            raw_data={
                "input_value": input_value,
                "lookup_key": lookup_key,
                "alias_type": alias_type,
                "alias_value": alias_value,
            },
            error_code=error_code,
            error_detail=error_detail,
            duration_ms=duration_ms,
            resolved_as=None,
            resolution_path="failed",
        )
        return persisted or {"query_id": str(query_id), "status": "failed"}
    finally:
        if browser_started:
            try:
                await browser_manager.stop()
            except Exception:
                pass


def _error_code(error_detail: str) -> str:
    text = error_detail.lower()
    if "not_logged_in" in text or "login" in text:
        return "not_logged_in"
    if "captcha_required" in text or "captcha" in text or "verification" in text:
        return "captcha_required"
    if "browser lock timeout" in text:
        return "browser_lock_timeout"
    if "browser" in text or "cdp" in text:
        return "browser_unavailable"
    if "timeout" in text:
        return "timeout"
    return "upstream_unreachable"
