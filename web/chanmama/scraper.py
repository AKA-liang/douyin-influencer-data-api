"""Minimal Chanmama client for retained strict-ID profile and sales lookups."""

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
except ImportError:  # pragma: no cover - handled at runtime when encrypted data is returned
    AES = None


CHANMAMA_BASE = "https://www.chanmama.com"
CHANMAMA_DOUYIN_HOME = f"{CHANMAMA_BASE}/douyin/#/login"
CHANMAMA_LOGIN = f"{CHANMAMA_BASE}/login.html"
CHANMAMA_API_BASE = "https://api-service.chanmama.com"
CLIENT_HASH = "8a619f192888d54c8157895f1988c9939fc09927"
DECRYPT_KEY = b"Kj7pQr4Df8s6tXbW"
IDENTITY_FIELDS = ("unique_id", "short_id", "sec_uid", "author_id")
SENTINEL_NUMBERS = {-2147483648, "-2147483648", "-2147483648.00"}
TZ_SHANGHAI = timezone(timedelta(hours=8))


class ChanmamaScraper(BaseScraper):
    """API-only scraper for the two Chanmama capabilities kept by the service."""

    _token_lock = asyncio.Lock()

    def __init__(self) -> None:
        super().__init__(name="chanmama")

    async def execute(
        self,
        page: Page | None,
        lookup_key: str,
        **_: Any,
    ) -> dict[str, Any]:
        """Satisfy ``BaseScraper`` while keeping only strict-ID semantics."""
        return await self.execute_strict_by_id(lookup_key)

    async def execute_strict_by_id(self, lookup_key: str) -> dict[str, Any]:
        """Return basic identity data only after candidate and detail both match."""
        target = self._exact_lookup(lookup_key)
        if not target:
            return self._not_found()

        candidates = await self.search_candidates(lookup_key)
        match = self._find_exact_candidate(candidates, target)
        if not match:
            return self._not_found()

        author, _ = match
        author_id = self._clean_text(author.get("author_id") or author.get("candidate_id"))
        if not author_id:
            return self._not_found()

        token = await self._get_api_token()
        headers = self._api_headers(token=token, referer=CHANMAMA_DOUYIN_HOME)
        async with httpx.AsyncClient(
            timeout=30.0,
            headers=headers,
            follow_redirects=True,
        ) as client:
            detail = await self._api_author_detail(client, author_id)

        matched_field = self._exact_identity_field(detail, target)
        if not matched_field:
            return self._strict_detail_mismatch(target, author, detail)

        canonical_id = self._canonical_id(author, detail) or target
        data = self._basic_identity_data(author, detail, canonical_id, author_id)
        completeness = self._identity_completeness(data)
        verification = {
            "input_id": target,
            "search_candidate": self._identity_fields(author),
            "detail": self._identity_fields(detail),
            "matched_detail_field": matched_field,
            "is_exact_match": True,
        }
        return {
            "data": data,
            "raw_data": {
                "endpoints": {
                    "basic.search_item": self._local_endpoint_result(
                        "search_item", author
                    ),
                    "basic.detail_info": self._local_endpoint_result(
                        "/v1/author/detail/info", detail
                    ),
                },
                "identity_verification": verification,
            },
            "completeness": completeness,
            "canonical_douyin_id": canonical_id,
            "chanmama_author_id": author_id,
            "status": "succeeded" if data.get("nickname") else "partial",
            "matched_input_id": target,
            "matched_id_field": matched_field,
        }

    async def execute_sales_summary_by_id(self, lookup_key: str) -> dict[str, Any]:
        """Return profile basics and real 30-day sales after two exact ID checks."""
        target = self._exact_lookup(lookup_key)
        if not target:
            return self._sales_not_found()

        token = await self._get_api_token()
        headers = self._api_headers(token=token, referer=CHANMAMA_DOUYIN_HOME)
        async with httpx.AsyncClient(
            timeout=30.0,
            headers=headers,
            follow_redirects=True,
        ) as client:
            candidates = await self._api_search_candidates(client, lookup_key)
            match = self._find_exact_candidate(candidates, target)
            if not match:
                return self._sales_not_found()

            author, _ = match
            author_id = self._clean_text(
                author.get("author_id") or author.get("candidate_id")
            )
            if not author_id:
                return self._sales_not_found()

            detail = await self._api_author_detail(client, author_id)
            if not self._exact_identity_field(detail, target):
                # The sales endpoint must never be queried for an unverified identity.
                return self._sales_not_found()

            request_window = self._default_request_window()
            product_count = await self._api_sales_summary_product_count(
                client,
                author_id,
                request_window,
            )

        return {
            "status": "succeeded",
            "source": "live",
            "snapshot_date": datetime.now(TZ_SHANGHAI).date().isoformat(),
            "data": {
                "canonical_douyin_id": target,
                "douyin_id": target,
                "nickname": self._first_text(
                    detail.get("nickname"),
                    author.get("nickname"),
                ),
                "fans_count": self._as_int(
                    self._first_value(
                        detail.get("follower_count"),
                        detail.get("fans_count"),
                        author.get("follower_count"),
                        author.get("fans_count"),
                    )
                ),
                "sales_volume_text": self._range_text(
                    product_count.get("total_volume_text"),
                    product_count.get("volume_text"),
                ),
                "request_window": request_window,
            },
            "error_code": None,
            "error_detail": None,
            "input_mode": "id",
            "resolved_as": "id",
            "resolution_path": "id_hit",
        }

    async def search_candidates(self, lookup_key: str) -> list[dict[str, Any]]:
        """Search Chanmama without selecting a fuzzy or nickname candidate."""
        token = await self._get_api_token()
        headers = self._api_headers(token=token, referer=CHANMAMA_DOUYIN_HOME)
        async with httpx.AsyncClient(
            timeout=30.0,
            headers=headers,
            follow_redirects=True,
        ) as client:
            return await self._api_search_candidates(client, lookup_key)

    async def _get_api_token(self, force: bool = False) -> str:
        if not force and (cached := self._load_cached_token()):
            return cached

        async with self._token_lock:
            if not force and (cached := self._load_cached_token()):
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
            async with httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=True,
            ) as client:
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
                client.headers.update(
                    self._api_headers(token=token, referer=CHANMAMA_DOUYIN_HOME)
                )
                response = await client.request(method, url, **kwargs)
                return self._unwrap_api_response(response)
            raise

    async def _api_search_candidates(
        self,
        client: httpx.AsyncClient,
        lookup_key: str,
    ) -> list[dict[str, Any]]:
        body = await self._api_request(
            client,
            "GET",
            "/v5/home/author/search",
            params={"keyword": lookup_key, "page": 1, "page_size": 30},
        )
        data = body.get("data") or {}
        if not isinstance(data, dict):
            return []

        candidates: list[dict[str, Any]] = []
        for key in ("list", "dy_authors"):
            values = data.get(key)
            if isinstance(values, list):
                candidates.extend(item for item in values if isinstance(item, dict))
        return candidates

    async def _api_author_detail(
        self,
        client: httpx.AsyncClient,
        author_id: str,
    ) -> dict[str, Any]:
        body = await self._api_request(
            client,
            "GET",
            "/v1/author/detail/info",
            params={"author_id": author_id},
        )
        data, _ = self._normalize_api_payload(body.get("data") or {})
        return data if isinstance(data, dict) else {}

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

    def _normalize_api_payload(self, data: Any) -> tuple[Any, dict[str, Any]]:
        meta: dict[str, Any] = {"encrypted": False, "decrypted": False}
        if (
            isinstance(data, dict)
            and data.get("is_encrypt") is True
            and isinstance(data.get("data"), str)
        ):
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
    def _default_request_window() -> dict[str, str | int]:
        end = datetime.now(TZ_SHANGHAI).date() - timedelta(days=1)
        start = end - timedelta(days=max(settings.chanmama_snapshot_days, 1) - 1)
        return {
            "range_days": settings.chanmama_snapshot_days,
            "start_date": str(start),
            "end_date": str(end),
        }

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

    def _api_headers(
        self,
        token: str | None = None,
        referer: str = CHANMAMA_BASE,
    ) -> dict[str, str]:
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

    @staticmethod
    def _find_exact_candidate(
        candidates: list[dict[str, Any]],
        target: str,
    ) -> tuple[dict[str, Any], str] | None:
        for candidate in candidates:
            for field in IDENTITY_FIELDS:
                if ChanmamaScraper._exact_lookup(candidate.get(field)) == target:
                    return candidate, field
        return None

    @staticmethod
    def _exact_lookup(value: Any) -> str:
        return str(value or "").strip()

    def _exact_identity_field(self, item: dict[str, Any], target: str) -> str | None:
        return next(
            (
                field
                for field in IDENTITY_FIELDS
                if self._exact_lookup(item.get(field)) == target
            ),
            None,
        )

    def _identity_fields(self, item: dict[str, Any]) -> dict[str, str]:
        return {
            field: value
            for field in IDENTITY_FIELDS
            if (value := self._exact_lookup(item.get(field)))
        }

    def _basic_identity_data(
        self,
        search_item: dict[str, Any],
        detail: dict[str, Any],
        canonical_id: str,
        author_id: str,
    ) -> dict[str, Any]:
        return {
            "canonical_douyin_id": canonical_id,
            "douyin_id": canonical_id,
            "unique_id": self._first_text(
                detail.get("unique_id"),
                search_item.get("unique_id"),
            ),
            "short_id": self._first_text(
                detail.get("short_id"),
                search_item.get("short_id"),
            ),
            "sec_uid": self._first_text(
                detail.get("sec_uid"),
                search_item.get("sec_uid"),
            ),
            "nickname": self._first_text(
                detail.get("nickname"),
                search_item.get("nickname"),
            ),
            "avatar_url": self._first_text(
                detail.get("avatar"),
                detail.get("avatar_url"),
                search_item.get("avatar"),
                search_item.get("avatar_url"),
            ),
            "bio": self._first_text(
                detail.get("signature"),
                detail.get("bio"),
                search_item.get("signature"),
                search_item.get("bio"),
            ),
            "fans_count": self._as_int(
                self._first_value(
                    detail.get("follower_count"),
                    detail.get("fans_count"),
                    search_item.get("follower_count"),
                    search_item.get("fans_count"),
                )
            ),
            "chanmama_author_id": author_id,
        }

    def _canonical_id(
        self,
        search_item: dict[str, Any],
        detail: dict[str, Any],
    ) -> str | None:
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

    def _strict_detail_mismatch(
        self,
        target: str,
        author: dict[str, Any],
        detail: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            **self._not_found(),
            "error_code": "not_found",
            "error_detail": "chanmama_detail_strict_id_mismatch",
            "raw_data": {
                "identity_verification": {
                    "input_id": target,
                    "search_candidate": self._identity_fields(author),
                    "detail": self._identity_fields(detail),
                    "is_exact_match": False,
                }
            },
        }

    @staticmethod
    def _not_found() -> dict[str, Any]:
        return {
            "data": {},
            "completeness": 0.0,
            "canonical_douyin_id": None,
            "chanmama_author_id": None,
            "status": "not_found",
        }

    @staticmethod
    def _sales_not_found() -> dict[str, Any]:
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
        text = re.sub(
            r"Authorization[:=]\s*[^,\s]+",
            "Authorization:<redacted>",
            text,
        )
        return text[:300]

    @staticmethod
    def _identity_completeness(data: dict[str, Any]) -> float:
        fields = ("nickname", "avatar_url", "fans_count")
        present = sum(data.get(field) is not None for field in fields)
        return round(present / len(fields) * 100, 2)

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
        return re.sub(r"\s*(?:~|～|〜|至|—|–)\s*", "-", text)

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

    @classmethod
    def _as_int(cls, value: Any) -> int | None:
        number = cls._as_float(value)
        return int(number) if number is not None else None

    @staticmethod
    def _as_float(value: Any) -> float | None:
        if value is None or isinstance(value, (list, dict)):
            return None
        if value in SENTINEL_NUMBERS:
            return None
        if isinstance(value, (int, float)):
            return None if value == -2147483648 else float(value)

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
