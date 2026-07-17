"""FastAPI application exposing the two retained influencer capabilities."""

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
    DouyinProfileSearchResponse,
    HealthResponse,
    InfluencerQueryRequest,
    InfluencerSalesSummaryResponse,
)
from config.logging_config import logger
from config.settings import settings
from models.database import engine
from services.douyin_id_normalizer import normalize_for_id
from services.douyin_profile_search_service import (
    create_douyin_profile_search_task,
    get_douyin_profile_search_task,
)
from tasks.douyin_search_tasks import search_strict_profile_with_fallback
from web.browser_manager import browser_manager
from web.chanmama.scraper import ChanmamaScraper


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("API started")
    yield
    if browser_manager._browser:
        await browser_manager.stop()
    logger.info("API stopped")


app = FastAPI(title="Strict Influencer Lookup API", version="1.0.0", lifespan=lifespan)
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.post(
    "/api/v1/strict-profile-search/by-id",
    response_model=DouyinProfileSearchResponse,
)
async def submit_strict_profile_search_by_id(req: InfluencerQueryRequest):
    """Submit a strict Chanmama lookup with a strict Douyin fallback."""
    input_value, lookup_key, alias_type, alias_value = normalize_for_id(req.douyin_id)
    query_id = await create_douyin_profile_search_task(
        input_value=input_value,
        lookup_key=lookup_key,
        alias_type=alias_type,
        alias_value=alias_value,
    )
    search_strict_profile_with_fallback.apply_async(
        args=[lookup_key, alias_type, alias_value, input_value, str(query_id)],
        queue="douyin",
    )
    return DouyinProfileSearchResponse(
        query_id=str(query_id),
        status="pending",
        source="strict_id_chain",
        input_mode="id",
        resolution_path="chanmama_then_douyin",
    )


@app.get(
    "/api/v1/strict-profile-search/{query_id}",
    response_model=DouyinProfileSearchResponse,
)
async def get_strict_profile_search_status(query_id: str):
    try:
        qid = uuid.UUID(query_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid query_id format") from exc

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


@app.post(
    "/api/v1/influencer-sales-summary/by-id",
    response_model=InfluencerSalesSummaryResponse,
)
async def submit_sales_summary_by_id(req: InfluencerQueryRequest):
    """Return strictly matched identity data plus the real 30-day sales total."""
    _, lookup_key, _, _ = normalize_for_id(req.douyin_id)
    try:
        result = await ChanmamaScraper().execute_sales_summary_by_id(lookup_key)
    except Exception as exc:
        error = str(exc)
        code = _sales_error_code(error)
        logger.error("Sales summary query failed", error=error, lookup_key=lookup_key)
        result = {
            "status": "failed",
            "source": "live",
            "snapshot_date": None,
            "data": None,
            "error_code": code,
            "error_detail": error,
            "input_mode": "id",
            "resolved_as": None,
            "resolution_path": "failed",
        }
    return InfluencerSalesSummaryResponse(**result)


def _sales_error_code(error: str) -> str:
    lowered = error.lower()
    if "captcha_required" in lowered:
        return "captcha_required"
    if "login_failed" in lowered or "not_logged_in" in lowered:
        return "login_failed"
    if "timeout" in lowered:
        return "timeout"
    return "upstream_unreachable"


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
        client = redis.from_url(settings.redis_url)
        client.ping()
        client.close()
    except Exception:
        redis_ok = "error"

    browser_ok = "running" if browser_manager._browser else "stopped"
    status = "ok" if db_ok == "ok" and redis_ok == "ok" else "degraded"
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
        return {"status": "disabled", "message": "BROWSER_CDP_URL is not configured"}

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
        logger.warning(
            "Douyin browser CDP health check failed",
            error=str(exc),
            endpoint=endpoint,
        )
        return {
            "status": "error",
            "cdp_endpoint": endpoint,
            "message": "CDP unreachable",
        }
