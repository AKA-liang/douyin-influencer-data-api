"""Chanmama influencer scraper.

The current Chanmama web login page exposes QR-code login only, but the web
bundle still uses a password token endpoint. We therefore prefer the same API
flow as the browser frontend and keep Playwright page automation as a fallback
for later selector tuning.
"""
from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import json
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from playwright.async_api import Page

from config.logging_config import logger
from config.settings import settings
from web.base_scraper import BaseScraper

try:
    from Crypto.Cipher import AES
except ImportError:  # pragma: no cover - handled gracefully in environments without pycryptodome
    AES = None

CHANMAMA_BASE = "https://www.chanmama.com"
CHANMAMA_DOUYIN_HOME = f"{CHANMAMA_BASE}/douyin/#/login"
CHANMAMA_LOGIN = f"{CHANMAMA_BASE}/login.html"
CHANMAMA_API_BASE = "https://api-service.chanmama.com"
CLIENT_HASH = "8a619f192888d54c8157895f1988c9939fc09927"
DECRYPT_KEY = b"Kj7pQr4Df8s6tXbW"
SENTINEL_NUMBERS = {-2147483648, "-2147483648", "-2147483648.00"}
TZ_SHANGHAI = timezone(timedelta(hours=8))
DETAIL_SECTIONS = ("basic", "live", "video", "commerce", "fans", "ad", "diagnosis")

# All fields that can be extracted from the page/API.
ALL_FIELDS = [
    "nickname", "avatar_url", "bio", "verified", "verification_reason", "category_tags",
    "fans_count", "following_count", "total_likes_received", "total_videos",
    "avg_video_views", "avg_video_likes", "avg_video_comments", "avg_video_shares",
    "total_live_sessions", "avg_live_viewers", "peak_live_viewers", "avg_live_duration_minutes",
    "total_products", "total_gmv", "avg_gmv_per_live", "conversion_rate",
    "audience_gender_male_pct", "audience_gender_female_pct",
    "audience_age_distribution", "audience_top_cities",
    "estimated_fee_range", "recent_brands",
]


class ChanmamaScraper(BaseScraper):
    _token_lock = asyncio.Lock()

    def __init__(self):
        super().__init__(name="chanmama")

    async def execute(
        self,
        page: Page | None,
        lookup_key: str,
        search_mode: str = "resolve",
        selected_candidate: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return data_dict, completeness, canonical_douyin_id and chanmama_author_id."""
        try:
            if selected_candidate:
                return await self.execute_candidate(lookup_key, selected_candidate)
            if search_mode == "id":
                return await self.execute_by_id(lookup_key)
            if search_mode == "nickname":
                return await self.execute_by_nickname(lookup_key)
            return await self._execute_via_api(lookup_key)
        except Exception as exc:
            if page is None:
                logger.warning("Influencer query API scrape failed", error=str(exc))
                raise
            logger.warning("Influencer query API scrape failed; trying browser fallback", error=str(exc))

        await self._ensure_logged_in(page)
        search_result = await self._search_influencer(page, lookup_key)
        if search_result is None:
            return self._not_found()

        canonical_id, author_id = search_result
        data = await self._extract_data(page)
        completeness = self._calc_completeness(data)
        return {
            "data": data,
            "completeness": completeness,
            "canonical_douyin_id": canonical_id or lookup_key,
            "chanmama_author_id": author_id,
            "status": "succeeded" if completeness >= 60 else "partial",
        }

    async def execute_by_id(self, lookup_key: str) -> dict[str, Any]:
        candidates = await self.search_candidates(lookup_key)
        author = next(
            (item for item in candidates if self._candidate_matches_id(item, lookup_key)),
            None,
        )
        if not author:
            return self._not_found()
        return await self.execute_candidate(lookup_key, author)

    async def execute_by_nickname(self, lookup_key: str) -> dict[str, Any]:
        candidates = await self.search_candidates(lookup_key)
        if not candidates:
            return self._not_found()

        selected = self._auto_select_nickname_candidate(candidates, lookup_key)
        if selected:
            result = await self.execute_candidate(lookup_key, selected)
            result["selection_mode"] = "auto_nickname"
            return result

        return {
            "data": {},
            "completeness": 0.0,
            "canonical_douyin_id": None,
            "chanmama_author_id": None,
            "status": "needs_confirmation",
            "candidates": [self._format_candidate(item, lookup_key) for item in candidates[: settings.candidate_limit]],
        }

    async def execute_candidate(
        self, lookup_key: str, candidate: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._execute_candidate_via_api(lookup_key, candidate)

    async def execute_sales_summary_by_id(self, lookup_key: str) -> dict[str, Any]:
        """Fetch only ID-matched profile basics and 30-day real sales-volume range."""
        token = await self._get_api_token()
        headers = self._api_headers(token=token, referer=CHANMAMA_DOUYIN_HOME)

        async with httpx.AsyncClient(timeout=30.0, headers=headers, follow_redirects=True) as client:
            candidates = await self._api_search_candidates(client, lookup_key)
            author = next(
                (item for item in candidates if self._candidate_matches_id(item, lookup_key)),
                None,
            )
            if not author:
                return {
                    "status": "not_found",
                    "source": "live",
                    "snapshot_date": None,
                    "data": None,
                    "error_code": "not_found",
                    "error_detail": "strict_id_not_found",
                    "input_mode": "id",
                    "resolved_as": None,
                    "resolution_path": "not_found",
                }

            author_id = self._clean_text(author.get("author_id") or author.get("candidate_id"))
            if not author_id:
                return {
                    "status": "not_found",
                    "source": "live",
                    "snapshot_date": None,
                    "data": None,
                    "error_code": "not_found",
                    "error_detail": "strict_id_not_found",
                    "input_mode": "id",
                    "resolved_as": None,
                    "resolution_path": "not_found",
                }

            detail = await self._api_author_detail(client, author_id)
            request_window = self._default_request_window()
            product_count = await self._api_sales_summary_product_count(
                client, author_id, request_window
            )

        canonical_id = self._canonical_id(author, detail) or lookup_key
        data = {
            "canonical_douyin_id": canonical_id,
            "douyin_id": canonical_id,
            "nickname": self._first_text(detail.get("nickname"), author.get("nickname")),
            "fans_count": self._as_int(
                self._first_value(detail.get("follower_count"), author.get("follower_count"))
            ),
            "sales_volume_text": self._range_text(
                product_count.get("total_volume_text"),
                product_count.get("volume_text"),
            ),
            "request_window": request_window,
        }

        return {
            "status": "succeeded",
            "source": "live",
            "snapshot_date": datetime.now(TZ_SHANGHAI).date().isoformat(),
            "data": data,
            "error_code": None,
            "error_detail": None,
            "input_mode": "id",
            "resolved_as": "id",
            "resolution_path": "id_hit",
        }

    async def search_candidates(self, lookup_key: str) -> list[dict[str, Any]]:
        token = await self._get_api_token()
        headers = self._api_headers(token=token, referer=CHANMAMA_DOUYIN_HOME)

        async with httpx.AsyncClient(timeout=30.0, headers=headers, follow_redirects=True) as client:
            return await self._api_search_candidates(client, lookup_key)

    async def _execute_via_api(self, lookup_key: str) -> dict[str, Any]:
        candidates = await self.search_candidates(lookup_key)
        if not candidates:
            return self._not_found()
        return await self.execute_candidate(lookup_key, candidates[0])

    async def _execute_candidate_via_api(
        self, lookup_key: str, author: dict[str, Any]
    ) -> dict[str, Any]:
        author_id = self._clean_text(author.get("author_id") or author.get("candidate_id"))
        if not author_id:
            return self._not_found()

        token = await self._get_api_token()
        headers = self._api_headers(token=token, referer=CHANMAMA_DOUYIN_HOME)

        async with httpx.AsyncClient(timeout=30.0, headers=headers, follow_redirects=True) as client:
            detail = await self._api_author_detail(client, author_id)
            sections, raw_data, request_window = await self._collect_detail_sections(
                client, author_id, author, detail
            )

        charts = raw_data["endpoints"].get("basic.roughly_charts", {}).get("data") or {}
        videos = sections.get("video", {}).get("recent_videos") or []
        data = self._map_api_data(author, detail, charts, videos, sections)
        data["_meta"] = {
            "request_window": request_window,
            "schema_version": 2,
            "section_status": self._build_section_status(raw_data["endpoints"]),
        }
        completeness = self._calc_completeness(data)
        canonical_id = self._canonical_id(author, detail) or lookup_key
        data["canonical_douyin_id"] = canonical_id
        data["chanmama_author_id"] = author_id

        return {
            "data": data,
            "raw_data": raw_data,
            "completeness": completeness,
            "canonical_douyin_id": canonical_id,
            "chanmama_author_id": author_id,
            "status": "succeeded" if completeness >= 60 else "partial",
        }

    async def _get_api_token(self, force: bool = False) -> str:
        if not force:
            cached = self._load_cached_token()
            if cached:
                return cached

        async with self._token_lock:
            if not force:
                cached = self._load_cached_token()
                if cached:
                    return cached

            username = settings.chanmama_username.strip()
            password = settings.chanmama_password.strip()
            if not username or not password:
                raise RuntimeError("login_failed: missing influencer query credentials")

            payload = {
                "from_platform": "",
                "appId": 10000,
                "timeStamp": int(time.time()),
                "grant_type": "password",
                "username": username,
                "password": hashlib.md5(password.encode("utf-8")).hexdigest(),
                "device": "PC",
            }

            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                response = await client.post(
                    f"{CHANMAMA_API_BASE}/v1/access/token",
                    headers=self._api_headers(referer=CHANMAMA_LOGIN),
                    json=payload,
                )
            body = self._unwrap_api_response(response)
            token_data = body.get("data") or {}
            token = self._clean_text(token_data.get("token"))
            if not token:
                raise RuntimeError("login_failed: token missing in influencer query response")

            self._save_cached_token(token, token_data.get("expire_time"))
            logger.info("Influencer query API login succeeded")
            return token

    async def _api_request(
        self,
        client: httpx.AsyncClient,
        method: str,
        path: str,
        retry_auth: bool = True,
        **kwargs: Any,
    ) -> dict[str, Any]:
        url = path if path.startswith("http") else f"{CHANMAMA_API_BASE}{path}"
        response = await client.request(method, url, **kwargs)
        try:
            return self._unwrap_api_response(response)
        except RuntimeError as exc:
            if retry_auth and "not_logged_in" in str(exc):
                self._clear_cached_token()
                token = await self._get_api_token(force=True)
                client.headers.update(self._api_headers(token=token, referer=CHANMAMA_DOUYIN_HOME))
                response = await client.request(method, url, **kwargs)
                return self._unwrap_api_response(response)
            raise

    async def _api_search_candidates(
        self, client: httpx.AsyncClient, lookup_key: str
    ) -> list[dict[str, Any]]:
        body = await self._api_request(
            client,
            "GET",
            "/v5/home/author/search",
            params={"keyword": lookup_key, "page": 1, "page_size": 30},
        )
        data = body.get("data") or {}
        candidates = []
        for key in ("list", "dy_authors"):
            values = data.get(key)
            if isinstance(values, list):
                candidates.extend(x for x in values if isinstance(x, dict))

        candidates.sort(key=lambda item: self._candidate_score(item, lookup_key), reverse=True)
        return candidates

    async def _api_search_author(
        self, client: httpx.AsyncClient, lookup_key: str
    ) -> dict[str, Any] | None:
        candidates = await self._api_search_candidates(client, lookup_key)
        return candidates[0] if candidates else None

    async def _api_author_detail(
        self, client: httpx.AsyncClient, author_id: str
    ) -> dict[str, Any]:
        body = await self._api_request(
            client,
            "GET",
            "/v1/author/detail/info",
            params={"author_id": author_id},
        )
        data, _ = self._normalize_api_payload(body.get("data") or {})
        return data if isinstance(data, dict) else {}

    async def _api_optional_get(
        self, client: httpx.AsyncClient, path: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            body = await self._api_request(client, "GET", path, params=params)
            data, _ = self._normalize_api_payload(body.get("data") or {})
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.info("Optional influencer query API request failed", path=path, error=str(exc))
            return {}

    async def _api_recent_videos(
        self, client: httpx.AsyncClient, author_id: str
    ) -> list[dict[str, Any]]:
        try:
            body = await self._api_request(
                client,
                "POST",
                "/v1/author/detail/awemeList",
                json={"author_id": author_id, "page": 1, "page_size": 5},
            )
            data, _ = self._normalize_api_payload(body.get("data") or {})
            videos = data.get("search_results") or []
            return [self._map_video(v) for v in videos[:5] if isinstance(v, dict)]
        except Exception as exc:
            logger.info("Recent video request failed", error=str(exc))
            return []

    async def _api_sales_summary_product_count(
        self,
        client: httpx.AsyncClient,
        author_id: str,
        request_window: dict[str, str | int],
    ) -> dict[str, Any]:
        body = await self._api_request(
            client,
            "GET",
            "/v5/author/detail/productAnalysisCount",
            params={
                "author_id": author_id,
                "start_date": request_window["start_date"],
                "end_date": request_window["end_date"],
            },
        )
        data, _ = self._normalize_api_payload(body.get("data") or {})
        return data if isinstance(data, dict) else {}

    async def _collect_detail_sections(
        self,
        client: httpx.AsyncClient,
        author_id: str,
        search_item: dict[str, Any],
        detail: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, str | int]]:
        request_window = self._default_request_window()
        start_date = str(request_window["start_date"])
        end_date = str(request_window["end_date"])
        base = {"author_id": author_id}
        dated = {"author_id": author_id, "start_date": start_date, "end_date": end_date}

        endpoints: dict[str, dict[str, Any]] = {
            "basic.search_item": self._local_endpoint_result("search_item", search_item),
            "basic.detail_info": self._local_endpoint_result("/v1/author/detail/info", detail),
        }

        async def get(
            key: str,
            path: str,
            params: dict[str, Any] | None = None,
            *,
            timeout: float | None = None,
        ) -> dict[str, Any]:
            result = await self._api_optional_endpoint(
                client, "GET", path, params=params or base, timeout=timeout
            )
            endpoints[key] = result
            return result

        async def post(
            key: str,
            path: str,
            payload: dict[str, Any],
            *,
            timeout: float | None = None,
        ) -> dict[str, Any]:
            result = await self._api_optional_endpoint(
                client, "POST", path, json_body=payload, timeout=timeout
            )
            endpoints[key] = result
            return result

        await get("basic.roughly_charts", "/v5/author/detail/roughlyCharts", base)
        await get("basic.info_extend", "/v1/author/detail/infoExtend", base)
        await get("basic.rank", "/v5/author/detail/rank", base)
        await get("basic.sales_records", "/v1/author/detail/basic/analysis/dataList", dated)

        await get("commerce.business_overview", "/v5/author/detail/businessOverview", dated)
        await get("commerce.business_charts", "/v2/author/detail/businessAnalysisCharts", dated)
        await get("commerce.product_count", "/v5/author/detail/productAnalysisCount", dated)
        await self._collect_paginated_endpoint(
            client,
            endpoints,
            "commerce.product_analysis",
            "GET",
            "/v5/author/detail/productAnalysis",
            {**dated, "is_new_corp": 0},
            records_key_candidates=("list",),
        )
        await get("commerce.product_visual_list", "/v5/author/detail/productVisualList", dated)
        await get("commerce.product_live_rate", "/v2/author/detail/productLiveRate", dated)
        await get("commerce.top_live_products", "/v1/author/detail/topLiveProducts", dated)

        await get("video.aweme_analysis", "/v1/author/detail/awemeAnalysis", dated)
        await get("video.times_chart", "/v1/author/detail/awemeAnalysis/timesChart", dated)
        await get("video.aweme_charts", "/v1/author/detail/aweme/charts", dated)
        await self._collect_paginated_endpoint(
            client,
            endpoints,
            "video.aweme_list",
            "POST",
            "/v1/author/detail/awemeList",
            dated,
            records_key_candidates=("search_results", "list"),
        )

        await get("live.live_analysis", "/v2/author/detail/liveAnalysisV2", dated)
        await get("live.penetration_trend", "/v2/author/detail/livePenetrationTrend", dated)
        await get("live.turnover_rate_trend", "/v2/author/detail/turnoverRateTrend", dated)
        await get("live.live_charts", "/v1/author/detail/live/charts", dated)
        await self._collect_paginated_endpoint(
            client,
            endpoints,
            "live.room_records",
            "GET",
            "/v1/author/detail/room",
            dated,
            records_key_candidates=("list",),
        )

        await get("fans.fans_picture", "/v5/author/detail/fansPicture", base)
        await get("fans.club_users", "/v1/author/detail/fansClubUsers", base)
        await get("fans.club_chart", "/v1/author/detail/fansClubDataChart", base)

        await get("ad.qianchuan_indicate", "/v1/author/detail/ad/qianchuan/indicate", dated)
        await get("ad.live_chart", "/v1/author/detail/ad/live/chart", dated)
        await self._collect_paginated_endpoint(
            client,
            endpoints,
            "ad.live_rooms",
            "GET",
            "/v1/author/detail/ad/live/rooms",
            dated,
            records_key_candidates=("list",),
        )
        await get("ad.product_indicate", "/v1/author/detail/ad/product/indicate", dated)
        await get("ad.product_chart", "/v1/author/detail/ad/product/chart", dated)
        await self._collect_paginated_endpoint(
            client,
            endpoints,
            "ad.product_list",
            "GET",
            "/v1/author/detail/ad/product/list",
            dated,
            records_key_candidates=("list",),
        )
        await get("ad.user_image_analysis", "/v1/author/detail/ad/user/image/analysis", dated)
        await self._collect_paginated_endpoint(
            client,
            endpoints,
            "ad.live_daily_materials",
            "GET",
            "/v1/author/detail/ad/live/daily/materials",
            dated,
            records_key_candidates=("list",),
        )
        await self._collect_paginated_endpoint(
            client,
            endpoints,
            "ad.product_daily_awemes",
            "GET",
            "/v1/author/detail/ad/product/daily/awemes",
            dated,
            records_key_candidates=("list",),
        )

        diagnosis_category = await get(
            "diagnosis.category", "/v1/author/detail/diagnosis/category", base
        )
        category_id = self._diagnosis_category_id(diagnosis_category.get("data"))
        diag_params = {**base, "category_id": category_id}
        await get("diagnosis.overview", "/v1/author/detail/diagnosis/overview", diag_params)
        await get("diagnosis.ability", "/v1/author/detail/diagnosis/ability", diag_params)
        await get("diagnosis.rank", "/v1/author/detail/diagnosis/rank", diag_params)
        await get(
            "diagnosis.ai_summarize",
            "/v1/author/detail/diagnosis/aiSummarize",
            diag_params,
            timeout=60.0,
        )
        await get(
            "diagnosis.ai_suggestion",
            "/v1/author/detail/diagnosis/aiSuggestion",
            diag_params,
            timeout=60.0,
        )
        await get("diagnosis.matrix", "/v1/author/detail/diagnosis/matrix", diag_params)
        await get("diagnosis.block_detail", "/v1/author/detail/diagnosis/block_detail", diag_params)

        sections = self._build_sections(search_item, detail, endpoints)
        raw_data = {
            "request_window": request_window,
            "endpoints": endpoints,
        }
        return sections, raw_data, request_window

    async def _api_optional_endpoint(
        self,
        client: httpx.AsyncClient,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        request_kwargs: dict[str, Any] = {}
        if params is not None:
            request_kwargs["params"] = params
        if json_body is not None:
            request_kwargs["json"] = json_body
        if timeout is not None:
            request_kwargs["timeout"] = timeout

        try:
            body = await self._api_request(client, method, path, **request_kwargs)
            data, meta = self._normalize_api_payload(body.get("data"))
            return {
                "ok": True,
                "method": method,
                "path": path,
                "params": params or json_body or {},
                "data": data,
                "meta": meta,
            }
        except Exception as exc:
            error = self._safe_error(exc)
            logger.info("Optional influencer query API request failed", path=path, error=error)
            return {
                "ok": False,
                "method": method,
                "path": path,
                "params": params or json_body or {},
                "data": None,
                "error": error,
                "meta": {},
            }

    async def _collect_paginated_endpoint(
        self,
        client: httpx.AsyncClient,
        endpoints: dict[str, dict[str, Any]],
        key: str,
        method: str,
        path: str,
        base_payload: dict[str, Any],
        records_key_candidates: tuple[str, ...],
    ) -> None:
        page_size = settings.chanmama_page_size
        max_pages = settings.chanmama_max_pages
        all_records: list[dict[str, Any]] = []
        first_data: dict[str, Any] = {}
        page_info: dict[str, Any] = {}
        page_results: list[dict[str, Any]] = []
        has_more = False

        for page in range(1, max_pages + 1):
            payload = {**base_payload, "page": page, "page_size": page_size}
            result = await self._api_optional_endpoint(
                client,
                method,
                path,
                params=payload if method == "GET" else None,
                json_body=payload if method != "GET" else None,
            )
            page_results.append(result)
            if not result.get("ok"):
                if page == 1:
                    endpoints[key] = result
                    return
                break

            data = result.get("data") if isinstance(result.get("data"), dict) else {}
            if page == 1:
                first_data = {k: v for k, v in data.items() if k not in records_key_candidates}

            page_info = data.get("page_info") or page_info
            records = self._first_list(data, records_key_candidates)
            all_records.extend(records)

            total_page = self._as_int(page_info.get("totalPage") if isinstance(page_info, dict) else None)
            if total_page and page >= total_page:
                break
            if len(records) < page_size:
                break
        else:
            has_more = True

        first_data["records"] = all_records
        first_data["page_info"] = page_info
        first_data["has_more"] = has_more
        endpoints[key] = {
            "ok": any(page.get("ok") for page in page_results),
            "method": method,
            "path": path,
            "params": {**base_payload, "page_size": page_size, "max_pages": max_pages},
            "data": first_data,
            "meta": {"paginated": True, "pages_fetched": len(page_results)},
        }

    def _normalize_api_payload(self, data: Any) -> tuple[Any, dict[str, Any]]:
        meta: dict[str, Any] = {"encrypted": False, "decrypted": False}
        if isinstance(data, dict) and data.get("is_encrypt") is True and isinstance(data.get("data"), str):
            meta["encrypted"] = True
            encrypted = data.get("data") or ""
            try:
                decrypted = self._decrypt_payload(encrypted)
            except Exception as exc:
                meta["decrypt_error"] = self._safe_error(exc)
                return {"encrypted_payload_length": len(encrypted)}, meta
            meta["decrypted"] = True
            return decrypted, meta
        return data, meta

    def _decrypt_payload(self, encrypted: str) -> Any:
        if AES is None:
            raise RuntimeError("decrypt_failed: pycryptodome is not installed")
        cipher = AES.new(DECRYPT_KEY, AES.MODE_ECB)
        decrypted = cipher.decrypt(base64.b64decode(encrypted))
        pad_len = decrypted[-1]
        if 1 <= pad_len <= 16:
            decrypted = decrypted[:-pad_len]
        return json.loads(gzip.decompress(decrypted).decode("utf-8"))

    @staticmethod
    def _local_endpoint_result(path: str, data: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "method": "LOCAL",
            "path": path,
            "params": {},
            "data": data,
            "meta": {"local": True, "encrypted": False, "decrypted": False},
        }

    @staticmethod
    def _safe_error(exc: Exception) -> str:
        text = str(exc)
        text = re.sub(r"Authorization[:=]\s*[^,\s]+", "Authorization:<redacted>", text)
        return text[:300]

    @staticmethod
    def _default_request_window() -> dict[str, str | int]:
        end = datetime.now(TZ_SHANGHAI).date() - timedelta(days=1)
        start = end - timedelta(days=max(settings.chanmama_snapshot_days, 1) - 1)
        return {
            "range_days": settings.chanmama_snapshot_days,
            "start_date": str(start),
            "end_date": str(end),
        }

    @classmethod
    def _first_list(cls, data: dict[str, Any], keys: tuple[str, ...]) -> list[dict[str, Any]]:
        for key in keys:
            value = data.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        return []

    def _unwrap_api_response(self, response: httpx.Response) -> dict[str, Any]:
        if response.status_code in (401, 403):
            raise RuntimeError(f"not_logged_in: http_{response.status_code}")
        if response.status_code >= 500:
            raise RuntimeError(f"upstream_unreachable: http_{response.status_code}")
        try:
            body = response.json()
        except ValueError as exc:
            raise RuntimeError("upstream_unreachable: invalid_json") from exc

        err_code = body.get("errCode", body.get("code", 0))
        if err_code in (0, 200, None):
            return body

        err_msg = body.get("errMsg") or body.get("msg") or ""
        if err_code in (40004, 40005, 401, 403) or "登录状态已过期" in err_msg:
            raise RuntimeError(f"not_logged_in: {err_msg}")
        raise RuntimeError(f"api_error:{err_code}:{err_msg}")

    def _api_headers(self, token: str | None = None, referer: str = CHANMAMA_BASE) -> dict[str, str]:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/138.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": CHANMAMA_BASE,
            "Referer": referer,
            "X-Client-Hash": CLIENT_HASH,
            "X-Client-Version": "1",
            "X-Encrypt-Version": "2",
            "X-Platform-Id": "10000",
            "X-Client-Id": self._client_id(),
        }
        if token:
            headers["Authorization"] = token
        return headers

    def _client_id(self) -> str:
        cache_file = settings.session_dir / "chanmama_client_id.txt"
        try:
            if cache_file.exists():
                value = cache_file.read_text(encoding="utf-8").strip()
                if value:
                    return value
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            value = uuid.uuid4().hex[:16]
            cache_file.write_text(value, encoding="utf-8")
            return value
        except Exception:
            return uuid.uuid4().hex[:16]

    @staticmethod
    def token_cache_file():
        return settings.session_dir / "chanmama_api_token.json"

    def _token_cache_file(self):
        return self.token_cache_file()

    @classmethod
    def api_auth_status(cls) -> str:
        path = cls.token_cache_file()
        if not path.exists():
            return "missing"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            token = str(data.get("token") or "").strip()
            expire_time = int(data.get("expire_time") or 0)
            if not token:
                return "missing"
            return "cached" if expire_time > int(time.time()) + 300 else "expired"
        except Exception:
            return "expired"

    def _load_cached_token(self) -> str | None:
        path = self._token_cache_file()
        try:
            if not path.exists():
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
            expire_time = int(data.get("expire_time") or 0)
            token = self._clean_text(data.get("token"))
            if token and expire_time > int(time.time()) + 300:
                return token
        except Exception:
            return None
        return None

    def _save_cached_token(self, token: str, expire_time: Any) -> None:
        path = self._token_cache_file()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"token": token, "expire_time": int(expire_time or 0)}
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            logger.warning("Could not save influencer query API token", error=str(exc))

    def _clear_cached_token(self) -> None:
        try:
            self._token_cache_file().unlink(missing_ok=True)
        except Exception:
            pass

    def _build_sections(
        self,
        search_item: dict[str, Any],
        detail: dict[str, Any],
        endpoints: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        basic_charts = self._endpoint_data(endpoints, "basic.roughly_charts", {})
        info_extend = self._endpoint_data(endpoints, "basic.info_extend", {})
        sales_records = self._endpoint_data(endpoints, "basic.sales_records", {})

        aweme_analysis = self._endpoint_data(endpoints, "video.aweme_analysis", {})
        aweme_list = self._endpoint_data(endpoints, "video.aweme_list", {})
        aweme_records = aweme_list.get("records") if isinstance(aweme_list, dict) else []
        recent_videos = [
            self._map_video(item)
            for item in (aweme_records or [])[:5]
            if isinstance(item, dict)
        ]

        live_rooms = self._endpoint_data(endpoints, "live.room_records", {})
        product_count = self._endpoint_data(endpoints, "commerce.product_count", {})
        product_analysis = self._endpoint_data(endpoints, "commerce.product_analysis", {})
        business_overview = self._endpoint_data(endpoints, "commerce.business_overview", {})
        fans_picture = self._endpoint_data(endpoints, "fans.fans_picture", {})
        diagnosis_category = self._endpoint_data(endpoints, "diagnosis.category", {})

        commerce = self._commerce_section(product_count, product_analysis, business_overview)
        commerce["business_charts"] = self._endpoint_data(endpoints, "commerce.business_charts", None)
        commerce["product_visual_list"] = self._endpoint_data(
            endpoints, "commerce.product_visual_list", []
        )
        commerce["product_live_rate"] = self._endpoint_data(
            endpoints, "commerce.product_live_rate", None
        )
        commerce["top_live_products"] = self._endpoint_data(
            endpoints, "commerce.top_live_products", None
        )
        fans = self._fans_section(fans_picture)
        video = {
            "summary": aweme_analysis.get("summary") if isinstance(aweme_analysis, dict) else None,
            "durations": aweme_analysis.get("durations") if isinstance(aweme_analysis, dict) else None,
            "today": aweme_analysis.get("today") if isinstance(aweme_analysis, dict) else None,
            "times_chart": self._endpoint_data(endpoints, "video.times_chart", []),
            "charts": self._endpoint_data(endpoints, "video.aweme_charts", None),
            "recent_videos": recent_videos,
            "records": aweme_records or [],
            "has_more": bool(aweme_list.get("has_more")) if isinstance(aweme_list, dict) else False,
        }

        live = {
            "analysis": self._endpoint_data(endpoints, "live.live_analysis", None),
            "penetration_trend": self._endpoint_data(endpoints, "live.penetration_trend", None),
            "turnover_rate_trend": self._endpoint_data(endpoints, "live.turnover_rate_trend", None),
            "charts": self._endpoint_data(endpoints, "live.live_charts", None),
            "room_records": live_rooms.get("records") if isinstance(live_rooms, dict) else [],
            "room_summary": self._omit_keys(live_rooms, {"records"}) if isinstance(live_rooms, dict) else None,
            "has_more": bool(live_rooms.get("has_more")) if isinstance(live_rooms, dict) else False,
        }

        ad_product_list = self._endpoint_data(endpoints, "ad.product_list", {})
        ad_live_rooms = self._endpoint_data(endpoints, "ad.live_rooms", {})
        ad_live_materials = self._endpoint_data(endpoints, "ad.live_daily_materials", {})
        ad_product_awemes = self._endpoint_data(endpoints, "ad.product_daily_awemes", {})
        ad = {
            "qianchuan_indicate": self._endpoint_data(endpoints, "ad.qianchuan_indicate", None),
            "live_chart": self._endpoint_data(endpoints, "ad.live_chart", None),
            "live_rooms": ad_live_rooms.get("records") if isinstance(ad_live_rooms, dict) else [],
            "product_indicate": self._endpoint_data(endpoints, "ad.product_indicate", None),
            "product_chart": self._endpoint_data(endpoints, "ad.product_chart", None),
            "product_list": ad_product_list.get("records") if isinstance(ad_product_list, dict) else [],
            "user_image_analysis": self._endpoint_data(endpoints, "ad.user_image_analysis", None),
            "live_daily_materials": (
                ad_live_materials.get("records") if isinstance(ad_live_materials, dict) else []
            ),
            "product_daily_awemes": (
                ad_product_awemes.get("records") if isinstance(ad_product_awemes, dict) else []
            ),
        }

        return {
            "basic": {
                "account": {
                    "nickname": self._first_text(detail.get("nickname"), search_item.get("nickname")),
                    "avatar_url": self._first_text(detail.get("avatar"), search_item.get("avatar")),
                    "bio": self._first_text(detail.get("signature"), search_item.get("signature")),
                    "douyin_id": self._canonical_id(search_item, detail),
                    "chanmama_author_id": self._clean_text(
                        detail.get("author_id") or search_item.get("author_id")
                    ),
                    "verified": self._to_bool(
                        self._first_value(
                            detail.get("is_star"),
                            detail.get("is_verified"),
                            detail.get("enterprise_verify_reason"),
                        )
                    ),
                    "verification_reason": self._first_text(
                        detail.get("enterprise_verify_reason"),
                        detail.get("custom_verify"),
                        detail.get("verification_reason"),
                    ),
                },
                "metrics": {
                    "fans_count": self._as_int(
                        self._first_value(detail.get("follower_count"), search_item.get("follower_count"))
                    ),
                    "following_count": self._as_int(detail.get("following_count")),
                    "total_likes_received": self._as_int(
                        self._first_value(detail.get("total_favorited"), search_item.get("total_favorited"))
                    ),
                    "total_videos": self._as_int(
                        self._first_value(detail.get("aweme_count"), search_item.get("aweme_count"))
                    ),
                    "live_count_30": self._as_int(
                        self._first_value(detail.get("live_count_30"), search_item.get("live_count_30"))
                    ),
                    "product_count": self._as_int(
                        self._first_value(detail.get("product_count"), search_item.get("product_count"))
                    ),
                },
                "category_tags": self._collect_tags(search_item, detail),
                "info_extend": info_extend,
                "roughly_charts": basic_charts,
                "sales_records": sales_records.get("records") if isinstance(sales_records, dict) else [],
                "rank": self._endpoint_data(endpoints, "basic.rank", None),
            },
            "live": live,
            "video": video,
            "commerce": commerce,
            "fans": fans,
            "ad": ad,
            "diagnosis": {
                "category": diagnosis_category,
                "selected_category_id": self._diagnosis_category_id(diagnosis_category),
                "overview": self._endpoint_data(endpoints, "diagnosis.overview", None),
                "ability": self._endpoint_data(endpoints, "diagnosis.ability", None),
                "rank": self._endpoint_data(endpoints, "diagnosis.rank", None),
                "ai_summarize": self._endpoint_data(endpoints, "diagnosis.ai_summarize", None),
                "ai_suggestion": self._endpoint_data(endpoints, "diagnosis.ai_suggestion", None),
                "matrix": self._endpoint_data(endpoints, "diagnosis.matrix", None),
                "block_detail": self._endpoint_data(endpoints, "diagnosis.block_detail", None),
            },
        }

    def _commerce_section(
        self,
        product_count: dict[str, Any],
        product_analysis: dict[str, Any],
        business_overview: dict[str, Any],
    ) -> dict[str, Any]:
        records = product_analysis.get("records") if isinstance(product_analysis, dict) else []
        return {
            "product_count": self._as_int(
                self._first_value(
                    product_count.get("total_products"),
                    business_overview.get("total_product_count"),
                    product_analysis.get("total_product_count"),
                )
            ),
            "live_product_count": self._as_int(product_count.get("total_live_products")),
            "video_product_count": self._as_int(
                self._first_value(
                    product_count.get("total_aweme_products"),
                    product_count.get("today_aweme_products"),
                )
            ),
            "live_count": self._as_int(
                self._first_value(product_count.get("total_room_count"), product_analysis.get("total_room_count"))
            ),
            "video_count": self._as_int(
                self._first_value(product_count.get("total_aweme_count"), product_analysis.get("total_aweme_count"))
            ),
            "sales_volume": self._as_int(
                self._first_value(product_count.get("total_volume"), product_analysis.get("total_volume"))
            ),
            "sales_volume_text": self._range_text(
                product_count.get("total_volume_text"),
                product_analysis.get("total_volume_text"),
            ),
            "sales_amount": self._as_amount(
                self._first_value(product_count.get("total_amount"), product_analysis.get("total_amount"))
            ),
            "sales_amount_text": self._range_text(
                product_count.get("total_amount_text"),
                product_analysis.get("total_amount_text"),
            ),
            "category_count": self._as_int(
                self._first_value(
                    product_count.get("total_categories"),
                    business_overview.get("total_category_count"),
                    product_analysis.get("total_categories"),
                )
            ),
            "brand_count": self._as_int(
                self._first_value(
                    product_count.get("total_brands"),
                    business_overview.get("total_brand_count"),
                    product_analysis.get("total_brands"),
                )
            ),
            "shop_count": self._as_int(
                self._first_value(
                    product_count.get("total_shops"),
                    business_overview.get("shop_total_count"),
                )
            ),
            "top_category": self._first_text(
                product_count.get("v5_top_category"), product_count.get("top_category")
            ),
            "top_category_ratio": self._as_float(
                self._first_value(
                    product_count.get("v5_top_category_ratio"),
                    product_count.get("top_category_ratio"),
                )
            ),
            "top_brand": self._first_text(product_count.get("top_brand")),
            "top_brand_ratio": self._as_float(product_count.get("top_brand_ratio")),
            "product_source": business_overview.get("product_source"),
            "source_rate": self._as_float(business_overview.get("source_rate")),
            "category_distribution": product_analysis.get("category"),
            "brand_distribution": product_analysis.get("brand"),
            "shop_distribution": product_analysis.get("shop"),
            "amount_rate": product_analysis.get("amount_rate"),
            "volume_rate": product_analysis.get("volume_rate"),
            "business_charts": None,
            "product_records": records or [],
            "has_more": bool(product_analysis.get("has_more")) if isinstance(product_analysis, dict) else False,
        }

    def _fans_section(self, fans_picture: dict[str, Any]) -> dict[str, Any]:
        gender = fans_picture.get("gender") if isinstance(fans_picture, dict) else None
        return {
            "gender": gender,
            "age": fans_picture.get("age"),
            "city": fans_picture.get("city"),
            "province": fans_picture.get("province"),
            "city_level": fans_picture.get("city_level"),
            "purpose_list": fans_picture.get("purpose_list"),
            "top_consumer_group": fans_picture.get("top_consumer_group"),
            "category_level": fans_picture.get("category_level"),
            "has_feature": fans_picture.get("has_feature"),
        }

    def _build_section_status(self, endpoints: dict[str, dict[str, Any]]) -> dict[str, Any]:
        status: dict[str, Any] = {}
        for section in DETAIL_SECTIONS:
            section_endpoints = {
                key.split(".", 1)[1]: {
                    "ok": bool(value.get("ok")),
                    "path": value.get("path"),
                    "error": value.get("error"),
                    "meta": value.get("meta") or {},
                }
                for key, value in endpoints.items()
                if key.startswith(f"{section}.")
            }
            ok_count = sum(1 for value in section_endpoints.values() if value["ok"])
            total = len(section_endpoints)
            if total == 0:
                section_status = "missing"
            elif ok_count == total:
                section_status = "succeeded"
            elif ok_count > 0:
                section_status = "partial"
            else:
                section_status = "failed"
            status[section] = {
                "status": section_status,
                "ok_count": ok_count,
                "total": total,
                "endpoints": section_endpoints,
            }
        return status

    @staticmethod
    def _endpoint_data(
        endpoints: dict[str, dict[str, Any]], key: str, default: Any
    ) -> Any:
        result = endpoints.get(key)
        if not result or not result.get("ok"):
            return default
        data = result.get("data")
        return default if data is None else data

    @staticmethod
    def _omit_keys(data: dict[str, Any], keys: set[str]) -> dict[str, Any]:
        return {key: value for key, value in data.items() if key not in keys}

    @classmethod
    def _diagnosis_category_id(cls, data: Any) -> Any:
        if isinstance(data, dict):
            value = data.get("default_category_id")
            if value not in (None, ""):
                return value
        return -1

    def _map_api_data(
        self,
        search_item: dict[str, Any],
        detail: dict[str, Any],
        charts: dict[str, Any],
        videos: list[dict[str, Any]],
        sections: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        labels = self._collect_tags(search_item, detail)
        brands = self._collect_brands(charts)

        data: dict[str, Any] = {
            "nickname": self._first_text(detail.get("nickname"), search_item.get("nickname")),
            "avatar_url": self._first_text(detail.get("avatar"), search_item.get("avatar")),
            "bio": self._first_text(detail.get("signature"), search_item.get("signature")),
            "verified": self._to_bool(
                self._first_value(
                    detail.get("is_star"),
                    detail.get("is_verified"),
                    detail.get("enterprise_verify_reason"),
                )
            ),
            "verification_reason": self._first_text(
                detail.get("enterprise_verify_reason"),
                detail.get("custom_verify"),
                detail.get("verification_reason"),
            ),
            "category_tags": labels,
            "fans_count": self._as_int(
                self._first_value(detail.get("follower_count"), search_item.get("follower_count"))
            ),
            "following_count": self._as_int(detail.get("following_count")),
            "total_likes_received": self._as_int(
                self._first_value(detail.get("total_favorited"), search_item.get("total_favorited"))
            ),
            "total_videos": self._as_int(
                self._first_value(detail.get("aweme_count"), search_item.get("aweme_count"))
            ),
            "avg_video_views": self._as_int(
                self._first_value(detail.get("aweme_play_medium_30"), search_item.get("aweme_play_medium_30"))
            ),
            "avg_video_likes": self._as_int(
                self._first_value(detail.get("aweme_avg_digg_count_30"), search_item.get("aweme_avg_digg_count_30"))
            ),
            "avg_video_comments": self._as_int(detail.get("aweme_avg_comment_count_30")),
            "avg_video_shares": self._as_int(detail.get("aweme_avg_share_count_30")),
            "total_live_sessions": self._as_int(
                self._first_value(detail.get("live_count_30"), search_item.get("live_count_30"))
            ),
            "avg_live_viewers": self._as_int(
                self._first_value(detail.get("live_average_online_30"), search_item.get("live_average_online_30"))
            ),
            "peak_live_viewers": self._as_int(detail.get("live_max_online_30")),
            "avg_live_duration_minutes": self._as_int(detail.get("live_avg_duration_minute_30")),
            "total_products": self._as_int(
                self._first_value(detail.get("product_count"), search_item.get("product_count"))
            ),
            "total_gmv": self._as_amount(
                self._first_value(
                    detail.get("month_live_amount_text_cmm_ind"),
                    detail.get("live_total_amount_30"),
                    search_item.get("live_total_amount_30"),
                )
            ),
            "avg_gmv_per_live": self._as_amount(
                self._first_value(
                    detail.get("live_average_amount_30"),
                    detail.get("live_average_amount_30_v2"),
                    search_item.get("live_average_amount_30"),
                    search_item.get("live_average_amount_30_v2"),
                )
            ),
            "conversion_rate": self._as_float(
                self._first_value(detail.get("conversion_rate"), search_item.get("conversion_rate"))
            ),
            "audience_gender_male_pct": self._as_float(detail.get("fans_gender_male_rate")),
            "audience_gender_female_pct": self._as_float(detail.get("fans_gender_female_rate")),
            "audience_age_distribution": self._first_value(
                detail.get("fans_age_distribution"), detail.get("age_distribution")
            ),
            "audience_top_cities": self._first_value(
                detail.get("fans_city_distribution"), detail.get("city_distribution")
            ),
            "estimated_fee_range": self._first_text(
                detail.get("cooperation_price"),
                detail.get("star_price"),
                detail.get("estimated_fee_range"),
            ),
            "recent_brands": brands,
        }

        if sections:
            video_summary = (sections.get("video") or {}).get("summary") or {}
            commerce = sections.get("commerce") or {}
            fans = sections.get("fans") or {}

            data["avg_video_views"] = self._as_int(
                self._first_value(data.get("avg_video_views"), video_summary.get("avg_play_count"))
            )
            data["avg_video_likes"] = self._as_int(
                self._first_value(data.get("avg_video_likes"), video_summary.get("avg_digg"))
            )
            data["avg_video_comments"] = self._as_int(
                self._first_value(data.get("avg_video_comments"), video_summary.get("avg_comment"))
            )
            data["avg_video_shares"] = self._as_int(
                self._first_value(data.get("avg_video_shares"), video_summary.get("avg_share"))
            )
            data["total_products"] = self._as_int(
                self._first_value(data.get("total_products"), commerce.get("product_count"))
            )
            data["total_gmv"] = self._as_amount(
                self._first_value(
                    data.get("total_gmv"),
                    commerce.get("sales_amount"),
                    commerce.get("sales_amount_text"),
                )
            )
            data["audience_gender_male_pct"] = self._as_float(
                self._first_value(
                    data.get("audience_gender_male_pct"),
                    self._gender_rate(fans.get("gender"), "male"),
                )
            )
            data["audience_gender_female_pct"] = self._as_float(
                self._first_value(
                    data.get("audience_gender_female_pct"),
                    self._gender_rate(fans.get("gender"), "female"),
                )
            )
            data["audience_age_distribution"] = self._first_value(
                data.get("audience_age_distribution"), self._distribution_map(fans.get("age"))
            )
            data["audience_top_cities"] = self._first_value(
                data.get("audience_top_cities"),
                self._top_distribution_items(fans.get("city") or fans.get("province")),
            )
            data["recent_brands"] = self._first_value(
                data.get("recent_brands"),
                self._names_from_records(commerce.get("brand_distribution")),
            )
            data["sections"] = sections

        if videos:
            data["recent_videos"] = videos
        return data

    def _map_video(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "aweme_id": item.get("aweme_id"),
            "title": self._first_text(item.get("title"), item.get("hot_sentence")),
            "cover": item.get("aweme_cover"),
            "created_at": item.get("aweme_create_time"),
            "digg_count": self._as_int(item.get("digg_count")),
            "comment_count": self._as_int(item.get("comment_count")),
            "share_count": self._as_int(item.get("share_count") or item.get("forward_count")),
            "play_count": self._as_int(item.get("play_count")),
        }

    def _collect_tags(self, search_item: dict[str, Any], detail: dict[str, Any]) -> list[str]:
        tags: list[str] = []
        for value in (
            detail.get("label"),
            search_item.get("label"),
            detail.get("first_category_name"),
            detail.get("second_category_name"),
        ):
            self._append_unique(tags, self._clean_text(value))

        for field in ("v11_spread_category", "spread_category"):
            values = detail.get(field) or search_item.get(field)
            if isinstance(values, list):
                for item in values[:5]:
                    if isinstance(item, dict):
                        self._append_unique(tags, self._clean_text(item.get("title") or item.get("name")))

        single_tags = search_item.get("single_tags")
        if isinstance(single_tags, dict):
            for value in single_tags.values():
                self._append_tag_value(tags, value)
        return tags

    def _append_tag_value(self, tags: list[str], value: Any) -> None:
        if value is None or isinstance(value, bool):
            return
        if isinstance(value, (int, float)):
            return
        if isinstance(value, str):
            self._append_unique(tags, self._clean_text(value))
            return
        if isinstance(value, list):
            for item in value:
                self._append_tag_value(tags, item)
            return
        if isinstance(value, dict):
            for key in ("title", "name", "label", "tag_name"):
                if value.get(key):
                    self._append_unique(tags, self._clean_text(value.get(key)))
                    return
            for item in value.values():
                self._append_tag_value(tags, item)

    def _collect_brands(self, charts: dict[str, Any]) -> list[str]:
        brands: list[str] = []
        for field in ("spread_brand", "best_sale_brand", "best_amount_brand"):
            blocks = charts.get(field)
            if not isinstance(blocks, list):
                continue
            for block in blocks:
                data = block.get("data") if isinstance(block, dict) else None
                if not isinstance(data, list):
                    continue
                for item in data[:10]:
                    if isinstance(item, dict):
                        self._append_unique(
                            brands,
                            self._clean_text(item.get("brand_name") or item.get("name")),
                        )
        return brands[:20]

    def _gender_rate(self, items: Any, target: str) -> float | None:
        if not isinstance(items, list):
            return None
        target_norm = target.lower()
        for item in items:
            if not isinstance(item, dict):
                continue
            title = self._clean_text(item.get("title") or item.get("name"))
            if title and title.lower() == target_norm:
                rate = self._as_float(item.get("rate"))
                return rate * 100 if rate is not None and rate <= 1 else rate
        return None

    def _distribution_map(self, items: Any) -> dict[str, float] | None:
        if not isinstance(items, list):
            return None
        result: dict[str, float] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            title = self._clean_text(item.get("title") or item.get("name"))
            rate = self._as_float(item.get("rate"))
            if title and rate is not None:
                result[title] = rate * 100 if rate <= 1 else rate
        return result or None

    def _top_distribution_items(self, items: Any) -> list[dict[str, Any]] | None:
        if not isinstance(items, list):
            return None
        values = []
        for item in items[:10]:
            if not isinstance(item, dict):
                continue
            title = self._clean_text(item.get("title") or item.get("name"))
            if title:
                values.append(
                    {
                        "name": title,
                        "rate": self._as_float(item.get("rate")),
                        "volume": self._as_int(item.get("volume") or item.get("follower_count")),
                    }
                )
        return values or None

    def _names_from_records(self, items: Any) -> list[str] | None:
        if not isinstance(items, list):
            return None
        names: list[str] = []
        for item in items[:20]:
            if not isinstance(item, dict):
                continue
            name = self._clean_text(
                item.get("brand_name") or item.get("name") or item.get("title")
            )
            self._append_unique(names, name)
        return names or None

    def _candidate_score(self, item: dict[str, Any], lookup_key: str) -> int:
        target = self._norm_lookup(lookup_key)
        if not target:
            return 0
        score = 0
        exact_fields = ("unique_id", "short_id", "sec_uid", "author_id", "nickname")
        for field in exact_fields:
            if self._norm_lookup(item.get(field)) == target:
                score += 100
        nickname = self._norm_lookup(item.get("nickname"))
        if target and nickname and target in nickname:
            score += 30
        score += min(self._as_int(item.get("follower_count")) or 0, 10_000_000) // 100_000
        return score

    def _candidate_matches_id(self, item: dict[str, Any], lookup_key: str) -> bool:
        target = self._norm_lookup(lookup_key)
        if not target:
            return False
        for field in ("unique_id", "short_id", "sec_uid", "author_id"):
            if self._norm_lookup(item.get(field)) == target:
                return True
        return False

    def _auto_select_nickname_candidate(
        self, candidates: list[dict[str, Any]], lookup_key: str
    ) -> dict[str, Any] | None:
        if not candidates:
            return None
        target = self._norm_lookup(lookup_key)
        for candidate in candidates:
            if target and self._norm_lookup(self._canonical_id(candidate, {})) == target:
                return candidate

        first = candidates[0]
        first_score = self._candidate_score(first, lookup_key)
        second_score = self._candidate_score(candidates[1], lookup_key) if len(candidates) > 1 else 0

        if target and self._norm_lookup(first.get("nickname")) == target:
            return first
        if (
            first_score >= settings.candidate_auto_min_score
            and first_score - second_score >= settings.candidate_auto_margin
        ):
            return first
        return None

    def _format_candidate(self, item: dict[str, Any], lookup_key: str) -> dict[str, Any]:
        return {
            "candidate_id": self._clean_text(item.get("author_id")),
            "nickname": self._clean_text(item.get("nickname")),
            "avatar_url": self._clean_text(item.get("avatar")),
            "canonical_douyin_id": self._canonical_id(item, {}),
            "fans_count": self._as_int(item.get("follower_count")),
            "bio": self._clean_text(item.get("signature")),
            "category_tags": self._collect_tags(item, {}),
            "score": self._candidate_score(item, lookup_key),
        }

    def _canonical_id(self, search_item: dict[str, Any], detail: dict[str, Any]) -> str | None:
        for value in (
            detail.get("unique_id"),
            search_item.get("unique_id"),
            detail.get("short_id"),
            search_item.get("short_id"),
            detail.get("sec_uid"),
            search_item.get("sec_uid"),
            detail.get("author_id"),
            search_item.get("author_id"),
        ):
            text = self._clean_text(value)
            if text and text != "0":
                return text
        return None

    @staticmethod
    def _not_found() -> dict[str, Any]:
        return {
            "data": {},
            "completeness": 0.0,
            "canonical_douyin_id": None,
            "chanmama_author_id": None,
            "status": "not_found",
        }

    async def _ensure_logged_in(self, page: Page) -> None:
        """Browser fallback login check.

        The live login page currently has QR-code login only. If password inputs
        are absent we save a screenshot and raise captcha_required so operators
        know manual login/QR intervention is needed.
        """
        await page.goto(CHANMAMA_BASE, wait_until="domcontentloaded", timeout=30000)
        await self.random_delay(1000, 2000)

        if await self._detect_logged_in(page):
            logger.info("Already logged in")
            return

        logger.info("Not logged in, opening Chanmama login page")
        await page.goto(CHANMAMA_LOGIN, wait_until="domcontentloaded", timeout=30000)
        await self.random_delay(2000, 3000)

        has_password_input = await page.locator('input[type="password"]').count() > 0
        if not has_password_input:
            await self._handle_captcha(page, prefix="manual_login_required")
            raise RuntimeError("captcha_required: login page requires QR/app scan")

        await self._perform_login(page)
        await self.random_delay(2000, 4000)

        if not await self._detect_logged_in(page):
            if await self._detect_captcha(page):
                await self._handle_captcha(page)
                raise RuntimeError("captcha_required")
            raise RuntimeError("login_failed")

        logger.info("Login successful")

    async def _detect_logged_in(self, page: Page) -> bool:
        try:
            url = page.url.lower()
            if "login" in url or "passport" in url or "register" in url:
                return False
            count = await page.locator(
                '[class*="avatar"], [class*="user"], [class*="header-user"], '
                ".user-info, .user-center"
            ).count()
            return count > 0
        except Exception:
            return False

    async def _perform_login(self, page: Page) -> None:
        username = settings.chanmama_username
        password = settings.chanmama_password

        for tab_text in ("密码登录", "账号密码", "账户密码"):
            tab = page.get_by_text(tab_text, exact=False).first
            if await tab.count() > 0:
                await tab.click()
                await self.random_delay(500, 1000)
                break

        phone_inputs = page.locator(
            'input[placeholder*="手机"], input[placeholder*="邮箱"], '
            'input[placeholder*="账号"], input[name*="phone"], '
            'input[name*="email"], input[name*="account"], input[type="text"]'
        )
        if await phone_inputs.count() > 0:
            await phone_inputs.first.fill(username)
            await self.random_delay(300, 800)

        pwd_inputs = page.locator('input[type="password"]')
        if await pwd_inputs.count() > 0:
            await pwd_inputs.first.fill(password)
            await self.random_delay(300, 800)

        login_buttons = page.locator(
            'button:has-text("登录"), [class*="login-btn"], '
            '[class*="submit"], .login-btn, #login-btn'
        )
        if await login_buttons.count() > 0:
            await login_buttons.first.click()

        await self.random_delay(3000, 5000)
        try:
            await page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass

    async def _detect_captcha(self, page: Page) -> bool:
        captcha_indicators = page.locator(
            '[id*="captcha"], [class*="captcha"], [class*="geetest"], '
            '[class*="verify"], iframe[src*="captcha"], iframe[src*="geetest"], '
            ".nc_wrapper, #nc_1_n1z"
        )
        return await captcha_indicators.count() > 0

    async def _has_any_text(self, page: Page, texts: list[str]) -> bool:
        for text in texts:
            try:
                if await page.get_by_text(text, exact=False).count() > 0:
                    return True
            except Exception:
                continue
        return False

    async def _handle_captcha(self, page: Page, prefix: str = "captcha") -> None:
        screenshot_dir = settings.screenshot_dir
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = screenshot_dir / f"{prefix}_{timestamp}.png"
        await page.screenshot(path=str(path), full_page=True)
        logger.warning("Manual intervention screenshot saved", path=str(path))

    async def _search_influencer(
        self, page: Page, lookup_key: str
    ) -> tuple[str, str] | None:
        await page.goto(CHANMAMA_DOUYIN_HOME, wait_until="domcontentloaded", timeout=30000)
        await self.random_delay(1000, 2000)

        search_input = page.locator(
            'input[placeholder*="达人名称"], input[placeholder*="抖音号"], '
            '[class*="search"] input, .search-input, #search-input, input[class*="search"]'
        )
        if await search_input.count() == 0:
            logger.warning("Search input not found")
            return None

        await search_input.first.click()
        await self.random_delay(200, 500)
        await search_input.first.fill("")
        await self.random_delay(100, 300)
        await search_input.first.fill(lookup_key)
        await self.random_delay(500, 1000)
        await search_input.first.press("Enter")
        await self.random_delay(2000, 4000)

        try:
            await page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass

        no_result = page.locator(".empty, .no-data")
        if await no_result.count() > 0 or await self._has_any_text(page, ["未找到", "暂无", "无结果"]):
            logger.info("No results found", lookup_key=lookup_key)
            return None

        results = page.locator(
            '[class*="search-result"] a, [class*="result-item"] a, '
            '[class*="author-item"] a, [class*="creator-item"] a'
        )
        if await results.count() == 0:
            results = page.locator('[class*="result"] a, [class*="list"] a')
            if await results.count() == 0:
                logger.warning("No clickable search results")
                return None

        await results.first.click()
        await self.random_delay(2000, 4000)
        try:
            await page.wait_for_load_state("networkidle", timeout=20000)
        except Exception:
            pass

        canonical_id = await self._extract_canonical_id(page)
        author_id = await self._extract_chanmama_author_id(page)
        return canonical_id or lookup_key, author_id or canonical_id or lookup_key

    async def _extract_canonical_id(self, page: Page) -> str | None:
        url = page.url
        if "/author/" in url:
            parts = url.split("/author/")
            if len(parts) > 1:
                return parts[1].split("?")[0].split("/")[0]
        douyin_link = await self.safe_attr(page, 'a[href*="douyin.com/user/"]', "href")
        if douyin_link and "user/" in douyin_link:
            return douyin_link.split("user/", 1)[1].split("?")[0].rstrip("/")
        return None

    async def _extract_chanmama_author_id(self, page: Page) -> str | None:
        url = page.url
        if "/author/" in url:
            parts = url.split("/author/")
            if len(parts) > 1:
                return parts[1].split("?")[0].split("/")[0]
        return None

    async def _extract_data(self, page: Page) -> dict[str, Any]:
        data: dict[str, Any] = {}
        data["nickname"] = await self.safe_text(page, '[class*="name"], [class*="title"], h1')
        data["avatar_url"] = await self.safe_attr(page, '[class*="avatar"] img, img[class*="avatar"]', "src")
        data["bio"] = await self.safe_text(page, '[class*="bio"], [class*="desc"], [class*="intro"]')
        data["verified"] = await self._check_verified(page)
        data["verification_reason"] = await self.safe_text(page, '[class*="verify-reason"]')
        data["category_tags"] = await self._extract_tags(page)
        data["fans_count"] = await self._extract_metric(page, ["粉丝", "fans", "Fans"])
        data["following_count"] = await self._extract_metric(page, ["关注", "following", "Following"])
        data["total_likes_received"] = await self._extract_metric(page, ["获赞", "点赞", "likes", "Likes"])
        data["total_videos"] = await self._extract_metric(page, ["作品", "视频", "videos", "Videos"])
        data["avg_video_views"] = await self._extract_metric(page, ["平均播放", "avg views", "Avg. Views"])
        data["avg_video_likes"] = await self._extract_metric(page, ["平均点赞", "avg likes", "Avg. Likes"])
        data["avg_video_comments"] = await self._extract_metric(page, ["平均评论", "avg comments"])
        data["avg_video_shares"] = await self._extract_metric(page, ["平均分享", "avg shares"])
        data["total_live_sessions"] = await self._extract_metric(page, ["直播场次", "live sessions", "开播"])
        data["avg_live_viewers"] = await self._extract_metric(page, ["场均观看", "avg viewers"])
        data["peak_live_viewers"] = await self._extract_metric(page, ["峰值观看", "peak viewers"])
        data["avg_live_duration_minutes"] = await self._extract_metric(page, ["场均时长", "avg duration"])
        data["total_products"] = await self._extract_metric(page, ["商品数", "带货商品", "products"])
        data["total_gmv"] = await self._extract_gmv(page)
        data["avg_gmv_per_live"] = await self._extract_metric(page, ["场均销售额", "场均GMV", "avg GMV"])
        data["conversion_rate"] = await self._extract_percentage(page, ["转化率", "conversion"])
        data["audience_gender_male_pct"] = await self._extract_percentage(page, ["男性", "male"])
        data["audience_gender_female_pct"] = await self._extract_percentage(page, ["女性", "female"])
        data["audience_age_distribution"] = await self._extract_age_dist(page)
        data["audience_top_cities"] = await self._extract_cities(page)
        data["estimated_fee_range"] = await self.safe_text(page, '[class*="price"], [class*="fee"]')
        data["recent_brands"] = await self._extract_brands(page)
        return data

    async def _check_verified(self, page: Page) -> bool | None:
        try:
            verified_icon = page.locator('[class*="verify"]:not([class*="verify-reason"])')
            return await verified_icon.count() > 0
        except Exception:
            return None

    async def _extract_tags(self, page: Page) -> list[str]:
        try:
            tags = page.locator('[class*="tag"], [class*="label"], [class*="category"]')
            count = await tags.count()
            texts = []
            for i in range(min(count, 10)):
                text = await tags.nth(i).inner_text()
                if text and text.strip():
                    texts.append(text.strip())
            return texts
        except Exception:
            return []

    async def _extract_metric(self, page: Page, labels: list[str]) -> int | None:
        for label in labels:
            try:
                el = page.get_by_text(label, exact=False).first
                if await el.count() == 0:
                    continue
                parent_text = await el.locator("..").inner_text()
                num = self._parse_number(parent_text)
                if num is not None:
                    return num
            except Exception:
                continue
        return None

    async def _extract_gmv(self, page: Page) -> float | None:
        labels = ["销售额", "GMV", "成交额", "gmv"]
        for label in labels:
            try:
                el = page.get_by_text(label, exact=False).first
                if await el.count() == 0:
                    continue
                parent_text = await el.locator("..").inner_text()
                amount = self._as_amount(parent_text)
                if amount is not None:
                    return amount
            except Exception:
                continue
        return None

    async def _extract_percentage(self, page: Page, labels: list[str]) -> float | None:
        for label in labels:
            try:
                el = page.get_by_text(label, exact=False).first
                if await el.count() == 0:
                    continue
                parent_text = await el.locator("..").inner_text()
                match = re.search(r"(\d+(?:\.\d+)?)\s*%", parent_text)
                if match:
                    return float(match.group(1))
            except Exception:
                continue
        return None

    async def _extract_age_dist(self, page: Page) -> dict[str, float] | None:
        try:
            container = page.locator('[class*="age"], [class*="demographic"]')
            if await container.count() == 0:
                return None
            text = await container.first.inner_text()
            result = {}
            for line in text.split("\n"):
                match = re.search(r"(.+?)(\d+(?:\.\d+)?)\s*%", line.strip())
                if match:
                    result[match.group(1).strip()] = float(match.group(2))
            return result if result else None
        except Exception:
            return None

    async def _extract_cities(self, page: Page) -> list[str]:
        try:
            cities = page.locator('[class*="city"], [class*="region"]')
            texts = []
            for i in range(min(await cities.count(), 10)):
                text = await cities.nth(i).inner_text()
                if text and text.strip():
                    texts.append(text.strip())
            return texts
        except Exception:
            return []

    async def _extract_brands(self, page: Page) -> list[str]:
        try:
            brands = page.locator('[class*="brand"], [class*="cooperation"]')
            texts = []
            for i in range(min(await brands.count(), 20)):
                text = await brands.nth(i).inner_text()
                if text and text.strip():
                    texts.append(text.strip())
            return texts
        except Exception:
            return []

    @staticmethod
    def _calc_completeness(data: dict[str, Any]) -> float:
        present = sum(1 for field in ALL_FIELDS if data.get(field) is not None)
        return round(present / len(ALL_FIELDS) * 100, 2)

    @staticmethod
    def _append_unique(values: list[str], value: str | None) -> None:
        if value and value not in values:
            values.append(value)

    @staticmethod
    def _clean_text(value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    def _first_text(self, *values: Any) -> str | None:
        for value in values:
            text = self._clean_text(value)
            if text and text not in {"-", "--", "0"} and text not in SENTINEL_NUMBERS:
                return text
        return None

    def _range_text(self, *values: Any) -> str | None:
        text = self._first_text(*values)
        if not text:
            return None
        return (
            text.replace("~", "-")
            .replace("～", "-")
            .replace("—", "-")
            .replace("－", "-")
        )

    @staticmethod
    def _first_value(*values: Any) -> Any:
        for value in values:
            if value is None or value == "":
                continue
            if isinstance(value, (list, dict)):
                if value:
                    return value
                continue
            if value not in SENTINEL_NUMBERS:
                return value
        return None

    @staticmethod
    def _norm_lookup(value: Any) -> str:
        if value is None:
            return ""
        return re.sub(r"\s+", "", str(value).strip().lstrip("@").lower())

    @staticmethod
    def _to_bool(value: Any) -> bool | None:
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value != 0
        return bool(str(value).strip())

    @classmethod
    def _as_int(cls, value: Any) -> int | None:
        number = cls._as_float(value)
        if number is None:
            return None
        return int(number)

    @staticmethod
    def _as_float(value: Any) -> float | None:
        if value is None:
            return None
        if isinstance(value, (list, dict)):
            return None
        if value in SENTINEL_NUMBERS:
            return None
        if isinstance(value, (int, float)):
            if value == -2147483648:
                return None
            return float(value)
        text = str(value).strip().replace(",", "")
        if not text or text in {"-", "--"} or text in SENTINEL_NUMBERS:
            return None
        match = re.search(r"-?\d+(?:\.\d+)?", text)
        if not match:
            return None
        number = float(match.group(0))
        lower = text.lower()
        if "亿" in text:
            number *= 100_000_000
        elif "万" in text or "w" in lower:
            number *= 10_000
        return number

    @classmethod
    def _as_amount(cls, value: Any) -> float | None:
        return cls._as_float(value)
