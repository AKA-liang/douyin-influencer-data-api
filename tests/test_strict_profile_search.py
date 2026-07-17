import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import httpx
import pytest

from api import main
from services import douyin_id_normalizer
from tasks import douyin_search_tasks
from tasks.douyin_search_tasks import _strict_result_matches
from web.douyin.search_scraper import DouyinProfileSearchScraper


def _verified_result(value: str, *, nickname: str = "严格账号") -> dict:
    return {
        "status": "succeeded",
        "data": {
            "douyin_id": value,
            "nickname": nickname,
            "verification": {
                "input_id": value,
                "checked_fields": {"unique_id": value},
                "is_exact_match": True,
            },
        },
    }


def test_strict_result_rejects_same_nickname_with_different_id():
    result = _verified_result("cheng2320226", nickname="同名用户")
    assert not _strict_result_matches("cheng2320225", result)


def test_strict_result_requires_case_sensitive_exact_id():
    result = _verified_result("Cheng2320225")
    assert not _strict_result_matches("cheng2320225", result)


def test_strict_result_accepts_verified_sec_uid_match():
    value = "MS4wLjABAAAA-sec-uid"
    assert _strict_result_matches(value, _verified_result(value))


def test_strict_result_rejects_unproven_success():
    result = {
        "status": "succeeded",
        "matched_input_id": "cheng2320225",
        "data": {"douyin_id": "cheng2320225", "nickname": "账号"},
    }
    assert not _strict_result_matches("cheng2320225", result)


@pytest.mark.asyncio
async def test_strict_chain_uses_douyin_after_chanmama_miss(monkeypatch):
    target = "cheng2320225"
    query_id = uuid.uuid4()
    monkeypatch.setattr(
        douyin_search_tasks,
        "update_douyin_profile_search_running",
        AsyncMock(),
    )
    monkeypatch.setattr(
        douyin_search_tasks.ChanmamaScraper,
        "execute_strict_by_id",
        AsyncMock(return_value={"status": "not_found", "data": None}),
    )
    monkeypatch.setattr(douyin_search_tasks.browser_manager, "start", AsyncMock())
    monkeypatch.setattr(douyin_search_tasks.browser_manager, "stop", AsyncMock())

    @asynccontextmanager
    async def fake_page(*_args, **_kwargs):
        yield object()

    monkeypatch.setattr(douyin_search_tasks.browser_manager, "new_page", fake_page)
    monkeypatch.setattr(
        douyin_search_tasks.DouyinProfileSearchScraper,
        "execute_strict_by_id",
        AsyncMock(return_value=_verified_result(target)),
    )
    persist_mock = AsyncMock(
        side_effect=lambda persisted_query_id, **values: {
            "query_id": str(persisted_query_id),
            **values,
        }
    )
    monkeypatch.setattr(
        douyin_search_tasks,
        "persist_douyin_profile_search_result",
        persist_mock,
    )

    result = await douyin_search_tasks._async_search_strict_profile_with_fallback(
        celery_task_id=uuid.uuid4(),
        lookup_key=target,
        alias_type="id",
        alias_value=target,
        input_value=target,
        query_id=query_id,
    )

    assert result["status"] == "succeeded"
    assert result["data"]["douyin_id"] == target
    assert result["data"]["provider"] == "douyin_search"
    assert result["resolution_path"] == "chanmama_miss_douyin_strict_id_hit"
    douyin_search_tasks.browser_manager.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_douyin_strict_search_turns_mismatched_candidates_into_not_found(monkeypatch):
    scraper = DouyinProfileSearchScraper()
    monkeypatch.setattr(
        scraper,
        "_collect_search_candidates",
        AsyncMock(
            return_value=(
                [{"unique_id": "cheng2320226", "nickname": "同名用户"}],
                {"candidate_count": 1},
            )
        ),
    )

    result = await scraper.execute_strict_by_id(object(), "cheng2320225")

    assert result["status"] == "not_found"
    assert result["error_detail"] == "douyin_search_strict_id_mismatch"
    assert result["data"] is None


@pytest.mark.asyncio
async def test_douyin_strict_search_can_select_later_exact_candidate(monkeypatch):
    scraper = DouyinProfileSearchScraper()
    monkeypatch.setattr(
        scraper,
        "_collect_search_candidates",
        AsyncMock(
            return_value=(
                [
                    {"unique_id": "wrong-id", "nickname": "同名用户"},
                    {"unique_id": "cheng2320225", "nickname": "正确用户"},
                ],
                {"candidate_count": 2},
            )
        ),
    )

    result = await scraper.execute_strict_by_id(object(), "cheng2320225")

    assert result["status"] == "succeeded"
    assert result["data"]["douyin_id"] == "cheng2320225"
    assert result["data"]["nickname"] == "正确用户"
    assert result["data"]["verification"]["is_exact_match"] is True


@pytest.mark.parametrize(
    ("raw", "lookup_key", "alias_type"),
    [
        ("cheng2320225", "cheng2320225", "id"),
        ("96438431", "96438431", "short_id"),
        ("MS4wLjABAAAA-sec_uid", "MS4wLjABAAAA-sec_uid", "sec_uid"),
        (
            "https://www.douyin.com/user/MS4wLjABAAAA-profile?modal_id=1",
            "MS4wLjABAAAA-profile",
            "sec_uid",
        ),
    ],
)
def test_id_normalizer_preserves_exact_identifier(raw, lookup_key, alias_type):
    original, normalized, normalized_type, alias_value = douyin_id_normalizer.normalize_for_id(raw)
    assert original == raw
    assert normalized == lookup_key
    assert normalized_type == alias_type
    assert alias_value == lookup_key


def test_id_normalizer_resolves_short_link_inside_share_text(monkeypatch):
    monkeypatch.setattr(
        douyin_id_normalizer,
        "_resolve_short_link",
        lambda url: "MS4wLjABAAAA-resolved",
    )
    result = douyin_id_normalizer.normalize_for_id(
        "复制打开抖音 https://v.douyin.com/AbCdE1/ 查看主页"
    )
    assert result[1:] == (
        "MS4wLjABAAAA-resolved",
        "short_link",
        "MS4wLjABAAAA-resolved",
    )


def test_openapi_contains_only_retained_business_routes():
    paths = main.app.openapi()["paths"]
    business_paths = {path for path in paths if path.startswith("/api/")}
    assert business_paths == {
        "/api/v1/strict-profile-search/by-id",
        "/api/v1/strict-profile-search/{query_id}",
        "/api/v1/influencer-sales-summary/by-id",
    }
    assert "/health" in paths
    assert "/health/douyin-browser" in paths


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/influencer-queries"),
        ("POST", "/api/v1/influencer-queries/by-id"),
        ("POST", "/api/v1/influencer-queries/by-nickname"),
        ("POST", "/api/v1/influencer-queries/resolve"),
        ("GET", "/api/v1/influencer-queries/00000000-0000-0000-0000-000000000000"),
        ("POST", "/api/v1/douyin-profile-search/by-id"),
        ("GET", "/api/v1/douyin-profile-search/00000000-0000-0000-0000-000000000000"),
        ("GET", "/api/v1/influencers/cheng2320225/latest"),
    ],
)
async def test_removed_routes_return_404(method, path):
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.request(method, path, json={"douyin_id": "cheng2320225"})
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_sales_summary_maps_upstream_failure(monkeypatch):
    monkeypatch.setattr(
        main.ChanmamaScraper,
        "execute_sales_summary_by_id",
        AsyncMock(side_effect=RuntimeError("captcha_required: verification needed")),
    )

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/influencer-sales-summary/by-id",
            json={"douyin_id": "920635906"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "status": "failed",
        "source": "live",
        "snapshot_date": None,
        "data": None,
        "error_code": "captcha_required",
        "error_detail": "captcha_required: verification needed",
        "input_mode": "id",
        "resolved_as": None,
        "resolution_path": "failed",
    }
