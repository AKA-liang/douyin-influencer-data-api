"""Celery task for the retained strict-ID lookup chain."""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

from config.logging_config import logger
from services.douyin_profile_search_service import (
    persist_douyin_profile_search_result,
    update_douyin_profile_search_running,
)
from tasks.celery_app import app
from web.browser_manager import browser_manager
from web.chanmama.scraper import ChanmamaScraper
from web.douyin.search_scraper import DouyinProfileSearchScraper
from web.session import BrowserSession


@app.task(bind=True, queue="douyin")
def search_strict_profile_with_fallback(
    self,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
    input_value: str,
    query_id: str,
) -> dict[str, Any]:
    """Try Chanmama with strict proof, then the strict Douyin fallback."""
    return asyncio.run(
        _async_search_strict_profile_with_fallback(
            celery_task_id=uuid.UUID(self.request.id),
            lookup_key=lookup_key,
            alias_type=alias_type,
            alias_value=alias_value,
            input_value=input_value,
            query_id=uuid.UUID(query_id),
        )
    )


async def _async_search_strict_profile_with_fallback(
    *,
    celery_task_id: uuid.UUID,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
    input_value: str,
    query_id: uuid.UUID,
) -> dict[str, Any]:
    start_time = time.monotonic()
    await update_douyin_profile_search_running(query_id, celery_task_id)
    chanmama_trace: dict[str, Any] = {}

    try:
        chanmama_result = await ChanmamaScraper().execute_strict_by_id(lookup_key)
        chanmama_verification = (chanmama_result.get("raw_data") or {}).get(
            "identity_verification"
        )
        chanmama_trace = {
            "status": chanmama_result.get("status"),
            "returned_douyin_id": chanmama_result.get("canonical_douyin_id"),
            "matched_input_id": chanmama_result.get("matched_input_id"),
            "matched_id_field": chanmama_result.get("matched_id_field"),
            "error_detail": chanmama_result.get("error_detail"),
            "identity_verification": chanmama_verification,
        }
        if _strict_result_matches(lookup_key, chanmama_result):
            return await _persist_strict_chain_result(
                query_id,
                status="succeeded",
                data=_strict_identity_data(
                    chanmama_result.get("data"),
                    lookup_key,
                    "chanmama",
                    chanmama_result.get("matched_id_field"),
                ),
                raw_data={"chanmama": chanmama_trace, "fallback_used": False},
                duration_ms=_elapsed_ms(start_time),
                resolved_as="id",
                resolution_path="chanmama_strict_id_hit",
            )
    except Exception as exc:
        chanmama_trace = {"status": "failed", "error": str(exc)}
        logger.warning(
            "Strict Chanmama lookup failed; using Douyin fallback",
            query_id=str(query_id),
            error=str(exc),
        )

    browser_started = False
    try:
        await browser_manager.start()
        browser_started = True
        session = BrowserSession.create("douyin")
        async with browser_manager.new_page(session, stealth=True) as page:
            douyin_result = await DouyinProfileSearchScraper().execute_strict_by_id(
                page, lookup_key
            )

        raw_data = {
            "chanmama": chanmama_trace,
            "douyin": douyin_result.get("raw_data") or {},
            "fallback_used": True,
            "input_value": input_value,
            "lookup_key": lookup_key,
            "alias_type": alias_type,
            "alias_value": alias_value,
        }
        if _strict_result_matches(lookup_key, douyin_result):
            return await _persist_strict_chain_result(
                query_id,
                status="succeeded",
                data=_strict_identity_data(
                    douyin_result.get("data"),
                    lookup_key,
                    "douyin_search",
                    _douyin_matched_id_field(douyin_result.get("data"), lookup_key),
                ),
                raw_data=raw_data,
                duration_ms=_elapsed_ms(start_time),
                resolved_as="id",
                resolution_path="chanmama_miss_douyin_strict_id_hit",
            )

        return await _persist_strict_chain_result(
            query_id,
            status="not_found",
            data=None,
            raw_data=raw_data,
            duration_ms=_elapsed_ms(start_time),
            error_code="not_found",
            error_detail="strict_id_not_found_in_chanmama_or_douyin",
            resolved_as=None,
            resolution_path="strict_id_not_found",
        )
    except Exception as exc:
        error_detail = str(exc)
        logger.error("Strict ID fallback chain failed", query_id=str(query_id), error=error_detail)
        return await _persist_strict_chain_result(
            query_id,
            status="failed",
            data=None,
            raw_data={
                "chanmama": chanmama_trace,
                "fallback_used": True,
                "input_value": input_value,
                "lookup_key": lookup_key,
                "alias_type": alias_type,
                "alias_value": alias_value,
            },
            duration_ms=_elapsed_ms(start_time),
            error_code=_error_code(error_detail),
            error_detail=error_detail,
            resolved_as=None,
            resolution_path="failed",
        )
    finally:
        if browser_started:
            try:
                await browser_manager.stop()
            except Exception:
                logger.warning("Failed to close strict-search browser connection")


def _strict_result_matches(lookup_key: str, result: dict[str, Any]) -> bool:
    """Accept only a result carrying exact, case-sensitive identity proof."""
    target = str(lookup_key or "").strip()
    if not target or result.get("status") not in {"succeeded", "partial"}:
        return False
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    if not str(data.get("nickname") or "").strip():
        return False

    raw_data = result.get("raw_data") if isinstance(result.get("raw_data"), dict) else {}
    verification = raw_data.get("identity_verification")
    if not isinstance(verification, dict):
        verification = data.get("verification")
    if not isinstance(verification, dict) or verification.get("is_exact_match") is not True:
        return False

    checked_values: list[Any] = []
    for key in ("detail", "checked_fields"):
        fields = verification.get(key)
        if isinstance(fields, dict):
            checked_values.extend(fields.values())
    return any(str(value or "").strip() == target for value in checked_values)


def _strict_identity_data(
    data: dict[str, Any] | None,
    lookup_key: str,
    provider: str,
    matched_id_type: str | None,
) -> dict[str, Any]:
    source = data or {}
    return {
        "canonical_douyin_id": lookup_key,
        "douyin_id": lookup_key,
        "nickname": source.get("nickname"),
        "avatar_url": source.get("avatar_url"),
        "fans_count": source.get("fans_count"),
        "provider": provider,
        "matched_id_type": matched_id_type,
    }


def _douyin_matched_id_field(data: dict[str, Any] | None, lookup_key: str) -> str | None:
    checked = ((data or {}).get("verification") or {}).get("checked_fields") or {}
    target = str(lookup_key or "").strip()
    return next(
        (field for field, value in checked.items() if str(value or "").strip() == target),
        None,
    )


async def _persist_strict_chain_result(query_id: uuid.UUID, **values: Any) -> dict[str, Any]:
    persisted = await persist_douyin_profile_search_result(query_id, **values)
    return persisted or {"query_id": str(query_id), "status": values["status"]}


def _elapsed_ms(start_time: float) -> int:
    return int((time.monotonic() - start_time) * 1000)


def _error_code(error_detail: str) -> str:
    lowered = error_detail.lower()
    if "not_logged_in" in lowered or "login" in lowered:
        return "not_logged_in"
    if "captcha_required" in lowered or "captcha" in lowered or "verification" in lowered:
        return "captcha_required"
    if "browser lock timeout" in lowered:
        return "browser_lock_timeout"
    if "browser" in lowered or "cdp" in lowered:
        return "browser_unavailable"
    if "timeout" in lowered:
        return "timeout"
    return "upstream_unreachable"
