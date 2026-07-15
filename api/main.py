"""FastAPI application for the influencer query API."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import redis
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from api.schemas import (
    ConfirmCandidateRequest,
    DouyinProfileSearchResponse,
    HealthResponse,
    InfluencerQueryRequest,
    InfluencerQueryResponse,
    InfluencerSalesSummaryResponse,
    LatestProfileResponse,
)
from config.logging_config import logger
from config.settings import settings
from models.database import engine
from services.douyin_id_normalizer import (
    is_id_like,
    normalize,
    normalize_for_id,
    normalize_for_nickname,
)
from services.douyin_profile_search_service import (
    create_douyin_profile_search_task,
    get_douyin_profile_search_task,
)
from services.influencer_service import (
    check_alias,
    check_daily_lookup,
    check_daily_snapshot,
    check_in_flight,
    confirm_query_candidate,
    create_query_task,
    get_daily_lookup_by_id,
    get_daily_snapshot_by_id,
    get_latest_profile,
    hit_daily_lookup,
    hit_daily_snapshot,
    link_to_root_task,
    mark_query_cache,
    resolve_query,
)
from tasks.douyin_search_tasks import search_douyin_profile
from tasks.scrape_tasks import scrape_influencer
from web.browser_manager import browser_manager
from web.chanmama.scraper import ChanmamaScraper


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("API started")
    yield
    if browser_manager._browser:
        await browser_manager.stop()
    logger.info("API stopped")


app = FastAPI(title="Influencer Query API", version="0.2.0", lifespan=lifespan)
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.post("/api/v1/influencer-queries/by-id", response_model=InfluencerQueryResponse)
async def submit_by_id(req: InfluencerQueryRequest):
    return await _submit_query(req, "id")


@app.post("/api/v1/influencer-queries/by-nickname", response_model=InfluencerQueryResponse)
async def submit_by_nickname(req: InfluencerQueryRequest):
    return await _submit_query(req, "nickname")


@app.post("/api/v1/influencer-queries/resolve", response_model=InfluencerQueryResponse)
async def submit_resolve(req: InfluencerQueryRequest):
    return await _submit_query(req, "resolve")


@app.post("/api/v1/influencer-queries", response_model=InfluencerQueryResponse)
async def submit_influencer_query(req: InfluencerQueryRequest):
    return await _submit_query(req, "resolve")


@app.post("/api/v1/influencer-sales-summary/by-id", response_model=InfluencerSalesSummaryResponse)
async def submit_sales_summary_by_id(req: InfluencerQueryRequest):
    _, lookup_key, _, _ = normalize_for_id(req.douyin_id)
    scraper = ChanmamaScraper()
    try:
        result = await scraper.execute_sales_summary_by_id(lookup_key)
    except Exception as exc:
        error = str(exc)
        code = "upstream_unreachable"
        if "login_failed" in error:
            code = "login_failed"
        elif "captcha_required" in error:
            code = "captcha_required"
        elif "not_logged_in" in error:
            code = "login_failed"
        logger.error("Sales summary query failed", error=error, lookup_key=lookup_key)
        return InfluencerSalesSummaryResponse(
            status="failed",
            source="live",
            snapshot_date=None,
            data=None,
            error_code=code,
            error_detail=error,
            input_mode="id",
            resolved_as=None,
            resolution_path="failed",
        )
    return InfluencerSalesSummaryResponse(**result)


@app.post("/api/v1/douyin-profile-search/by-id", response_model=DouyinProfileSearchResponse)
async def submit_douyin_profile_search_by_id(req: InfluencerQueryRequest):
    input_value, lookup_key, alias_type, alias_value = normalize_for_id(req.douyin_id)
    query_id = await create_douyin_profile_search_task(
        input_value=input_value,
        lookup_key=lookup_key,
        alias_type=alias_type,
        alias_value=alias_value,
    )
    search_douyin_profile.apply_async(
        args=[lookup_key, alias_type, alias_value, input_value, str(query_id)],
        queue="douyin",
    )
    return DouyinProfileSearchResponse(
        query_id=str(query_id),
        status="pending",
        source="douyin_search",
        input_mode="id",
    )


@app.get("/api/v1/douyin-profile-search/{query_id}", response_model=DouyinProfileSearchResponse)
async def get_douyin_profile_search_status(query_id: str):
    try:
        qid = uuid.UUID(query_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid query_id format")

    result = await get_douyin_profile_search_task(qid)
    if result is None:
        raise HTTPException(status_code=404, detail="Query not found")

    return DouyinProfileSearchResponse(
        query_id=result["query_id"],
        status=result["status"],
        source=result["source"],
        data=result.get("data"),
        candidates=result.get("candidates"),
        error_code=result.get("error_code"),
        error_detail=result.get("error_detail"),
        input_mode=result.get("input_mode"),
        resolved_as=result.get("resolved_as"),
        resolution_path=result.get("resolution_path"),
    )


@app.post("/api/v1/influencer-queries/{query_id}/confirm", response_model=InfluencerQueryResponse)
async def confirm_candidate(query_id: str, req: ConfirmCandidateRequest):
    try:
        qid = uuid.UUID(query_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid query_id format")

    try:
        task = await confirm_query_candidate(qid, req.candidate_id)
    except ValueError as exc:
        code = str(exc)
        if code == "query_not_found":
            raise HTTPException(status_code=404, detail=code)
        if code == "confirmation_expired":
            raise HTTPException(status_code=409, detail=code)
        if code == "different_candidate_already_selected":
            raise HTTPException(status_code=409, detail=code)
        raise HTTPException(status_code=400, detail=code)

    if task["action"] == "start":
        scrape_influencer.apply_async(
            args=[
                task["lookup_key"],
                task["alias_type"],
                task["alias_value"],
                task["input_value"],
                None,
                str(task["root_query_id"]),
                task["input_mode"],
                task["selected_candidate"],
            ],
            queue="chanmama",
        )

    return await _query_response(task["root_query_id"], str(task["root_query_id"]))


async def _submit_query(req: InfluencerQueryRequest, input_mode: str) -> InfluencerQueryResponse:
    input_value, lookup_key, alias_type, alias_value = _normalize_for_mode(req.douyin_id, input_mode)
    query_id = uuid.uuid4()

    alias = await check_alias(alias_type, alias_value)
    canonical = alias["canonical_douyin_id"] if alias else None

    if canonical:
        snap = await check_daily_snapshot(canonical)
        if snap:
            await hit_daily_snapshot(snap["snapshot_id"])
            dl = await check_daily_lookup(alias_type, alias_value)
            await mark_query_cache(
                query_id,
                lookup_key,
                alias_type,
                alias_value,
                input_value,
                canonical,
                snap["snapshot_id"],
                dl["id"] if dl else None,
                snap["profile_id"],
                snap["status"],
                input_mode=input_mode,
                resolved_as="id" if alias_type != "search_term" else "nickname",
                resolution_path="cache_hit",
                selection_mode="auto_id" if alias_type != "search_term" else "auto_nickname",
            )
            return InfluencerQueryResponse(
                query_id=str(query_id),
                status=snap["status"],
                source="cache",
                snapshot_date=snap["snapshot_date"],
                data=snap["data"],
                completeness=snap["completeness"],
                input_mode=input_mode,
                resolved_as="id" if alias_type != "search_term" else "nickname",
                resolution_path="cache_hit",
            )

    allow_negative_cache = not (input_mode == "resolve" and is_id_like(alias_type, alias_value))
    cached = await _check_lookup_cache(
        query_id,
        input_value,
        lookup_key,
        alias_type,
        alias_value,
        input_mode,
        allow_negative_cache=allow_negative_cache,
    )
    if cached:
        return cached

    if input_mode == "resolve" and is_id_like(alias_type, alias_value):
        _, nick_lookup, nick_alias_type, nick_alias_value = normalize_for_nickname(input_value)
        cached = await _check_lookup_cache(
            query_id, input_value, nick_lookup, nick_alias_type, nick_alias_value, input_mode
        )
        if cached:
            return cached

    in_flight_id = await check_in_flight(canonical, alias_type, alias_value)
    if in_flight_id:
        child_id = await create_query_task(input_value, lookup_key, alias_type, alias_value, input_mode)
        await link_to_root_task(child_id, in_flight_id)
        return InfluencerQueryResponse(
            query_id=str(child_id),
            status="pending",
            source="scrape",
            input_mode=input_mode,
        )

    root_id = await create_query_task(input_value, lookup_key, alias_type, alias_value, input_mode)
    scrape_influencer.apply_async(
        args=[lookup_key, alias_type, alias_value, input_value, canonical, str(root_id), input_mode, None],
        queue="chanmama",
    )

    return InfluencerQueryResponse(
        query_id=str(root_id), status="pending", source="scrape", input_mode=input_mode
    )


async def _check_lookup_cache(
    query_id: uuid.UUID,
    input_value: str,
    lookup_key: str,
    alias_type: str,
    alias_value: str,
    input_mode: str,
    allow_negative_cache: bool = True,
) -> InfluencerQueryResponse | None:
    dl = await check_daily_lookup(alias_type, alias_value)
    if not dl:
        return None

    dl_id = dl["id"]
    if dl["result"] == "ambiguous":
        if not allow_negative_cache:
            return None
        await hit_daily_lookup(dl_id)
        await mark_query_cache(
            query_id,
            lookup_key,
            alias_type,
            alias_value,
            input_value,
            dl.get("canonical_douyin_id"),
            None,
            dl_id,
            dl.get("profile_id"),
            "needs_confirmation",
            input_mode=input_mode,
            resolved_as=dl.get("resolved_as") or "nickname",
            resolution_path=dl.get("resolution_path") or "nickname_candidates",
            candidates=dl.get("candidates") or [],
        )
        return InfluencerQueryResponse(
            query_id=str(query_id),
            status="needs_confirmation",
            source="cache",
            snapshot_date=dl.get("snapshot_date"),
            candidates=dl.get("candidates") or [],
            input_mode=input_mode,
            resolved_as=dl.get("resolved_as") or "nickname",
            resolution_path=dl.get("resolution_path") or "nickname_candidates",
        )

    if dl["result"] == "not_found":
        if not allow_negative_cache:
            return None
        await hit_daily_lookup(dl_id)
        await mark_query_cache(
            query_id,
            lookup_key,
            alias_type,
            alias_value,
            input_value,
            None,
            None,
            dl_id,
            None,
            "not_found",
            input_mode=input_mode,
            resolved_as=dl.get("resolved_as"),
            resolution_path=dl.get("resolution_path") or "not_found",
        )
        return InfluencerQueryResponse(
            query_id=str(query_id),
            status="not_found",
            source="cache",
            snapshot_date=dl.get("snapshot_date"),
            input_mode=input_mode,
            resolved_as=dl.get("resolved_as"),
            resolution_path=dl.get("resolution_path") or "not_found",
        )

    if dl["result"] == "low_quality_partial":
        if not allow_negative_cache:
            return None
        await hit_daily_lookup(dl_id)
        await mark_query_cache(
            query_id,
            lookup_key,
            alias_type,
            alias_value,
            input_value,
            dl.get("canonical_douyin_id"),
            None,
            dl_id,
            dl.get("profile_id"),
            "partial",
            input_mode=input_mode,
            resolved_as=dl.get("resolved_as"),
            resolution_path=dl.get("resolution_path") or "low_quality_partial",
        )
        return InfluencerQueryResponse(
            query_id=str(query_id),
            status="partial",
            source="cache",
            snapshot_date=dl.get("snapshot_date"),
            input_mode=input_mode,
            resolved_as=dl.get("resolved_as"),
            resolution_path=dl.get("resolution_path") or "low_quality_partial",
        )

    if dl["result"] == "hit" and dl["snapshot_id"]:
        snap = await check_daily_snapshot(dl["canonical_douyin_id"])
        if snap:
            await hit_daily_snapshot(snap["snapshot_id"])
            await hit_daily_lookup(dl_id)
            await mark_query_cache(
                query_id,
                lookup_key,
                alias_type,
                alias_value,
                input_value,
                dl["canonical_douyin_id"],
                snap["snapshot_id"],
                dl_id,
                snap["profile_id"],
                snap["status"],
                input_mode=input_mode,
                resolved_as=dl.get("resolved_as"),
                resolution_path=dl.get("resolution_path") or "cache_hit",
            )
            return InfluencerQueryResponse(
                query_id=str(query_id),
                status=snap["status"],
                source="cache",
                snapshot_date=snap["snapshot_date"],
                data=snap["data"],
                completeness=snap["completeness"],
                input_mode=input_mode,
                resolved_as=dl.get("resolved_as"),
                resolution_path=dl.get("resolution_path") or "cache_hit",
            )

    return None


def _normalize_for_mode(input_value: str, input_mode: str) -> tuple[str, str, str, str]:
    if input_mode == "id":
        return normalize_for_id(input_value)
    if input_mode == "nickname":
        return normalize_for_nickname(input_value)
    return normalize(input_value)


@app.get("/api/v1/influencer-queries/{query_id}", response_model=InfluencerQueryResponse)
async def get_query_status(query_id: str):
    try:
        qid = uuid.UUID(query_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid query_id format")

    return await _query_response(qid, query_id)


async def _query_response(qid: uuid.UUID, response_query_id: str | None = None) -> InfluencerQueryResponse:
    result = await resolve_query(qid)
    if result is None:
        raise HTTPException(status_code=404, detail="Query not found")

    data = None
    snapshot_date = None
    completeness = None
    if result.get("snapshot_id"):
        snap = await get_daily_snapshot_by_id(result["snapshot_id"])
        if snap:
            data = snap["data"]
            snapshot_date = snap["snapshot_date"]
            completeness = snap["completeness"]
    elif result.get("lookup_result_id"):
        dl = await get_daily_lookup_by_id(result["lookup_result_id"])
        if dl:
            snapshot_date = dl["snapshot_date"]
        if dl and dl.get("snapshot_id"):
            snap = await get_daily_snapshot_by_id(dl["snapshot_id"])
            if snap:
                data = snap["data"]
                completeness = snap["completeness"]

    return InfluencerQueryResponse(
        query_id=response_query_id or str(qid),
        status=result["status"],
        source=result["source"],
        snapshot_date=snapshot_date,
        data=data,
        candidates=result.get("candidates"),
        completeness=completeness,
        error_code=result.get("error_code"),
        error_detail=result.get("error_detail"),
        resolution_path=result.get("resolution_path"),
        input_mode=result.get("input_mode"),
        resolved_as=result.get("resolved_as"),
    )


@app.get("/api/v1/influencers/{douyin_id}/latest", response_model=LatestProfileResponse)
async def get_latest(douyin_id: str):
    _, _, alias_type, alias_value = normalize(douyin_id)

    alias = await check_alias(alias_type, alias_value)
    lookup_id = alias["canonical_douyin_id"] if alias else alias_value

    profile = await get_latest_profile(lookup_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="No profile found")

    return LatestProfileResponse(
        canonical_douyin_id=profile["canonical_douyin_id"],
        data=profile["data"],
        snapshot_date=profile["snapshot_date"],
        is_today=profile["is_today"],
        stale_days=profile["stale_days"],
        completeness=profile["completeness"],
    )


@app.get("/health", response_model=HealthResponse)
async def health():
    db_ok = "ok"
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        db_ok = "error"

    redis_ok = "ok"
    try:
        r = redis.from_url(settings.redis_url)
        r.ping()
    except Exception:
        redis_ok = "error"

    browser_ok = "running" if browser_manager._browser else "stopped"
    status = "ok" if (db_ok == "ok" and redis_ok == "ok") else "degraded"

    return HealthResponse(
        status=status,
        browser=browser_ok,
        database=db_ok,
        redis=redis_ok,
        chanmama_auth=ChanmamaScraper.api_auth_status(),
    )


@app.get("/health/douyin-browser")
async def douyin_browser_health():
    if not settings.browser_cdp_url:
        return {
            "status": "disabled",
            "message": "BROWSER_CDP_URL is not configured",
        }

    endpoint = settings.browser_cdp_url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(f"{endpoint}/json/version")
            response.raise_for_status()
            data = response.json()
        return {
            "status": "ok",
            "cdp_endpoint": endpoint,
            "browser": data.get("Browser", "unknown"),
            "protocol_version": data.get("Protocol-Version", "unknown"),
        }
    except Exception as exc:
        logger.warning("Douyin browser CDP health check failed", error=str(exc), endpoint=endpoint)
        return {
            "status": "error",
            "cdp_endpoint": endpoint,
            "message": "CDP unreachable",
        }
