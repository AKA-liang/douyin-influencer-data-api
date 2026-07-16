from unittest.mock import AsyncMock

import pytest

from web.chanmama.scraper import ChanmamaScraper


def _mock_auth(monkeypatch: pytest.MonkeyPatch, scraper: ChanmamaScraper) -> None:
    monkeypatch.setattr(scraper, "_get_api_token", AsyncMock(return_value="token"))
    monkeypatch.setattr(scraper, "_api_headers", lambda **_: {})


@pytest.mark.asyncio
async def test_strict_lookup_fetches_only_search_and_basic_detail(monkeypatch):
    scraper = ChanmamaScraper()
    candidate = {
        "author_id": "opaque-author-id",
        "unique_id": "exact.id",
        "nickname": "search nickname",
        "follower_count": 12,
    }
    detail = {
        "author_id": "opaque-author-id",
        "unique_id": "exact.id",
        "nickname": "detail nickname",
        "avatar": "https://example.test/avatar.png",
        "follower_count": 34,
    }
    monkeypatch.setattr(
        scraper,
        "search_candidates",
        AsyncMock(return_value=[candidate]),
    )
    _mock_auth(monkeypatch, scraper)
    detail_mock = AsyncMock(return_value=detail)
    sales_mock = AsyncMock(side_effect=AssertionError("sales endpoint must not be called"))
    monkeypatch.setattr(scraper, "_api_author_detail", detail_mock)
    monkeypatch.setattr(scraper, "_api_sales_summary_product_count", sales_mock)

    result = await scraper.execute_strict_by_id("exact.id")

    assert result["status"] == "succeeded"
    assert result["matched_input_id"] == "exact.id"
    assert result["matched_id_field"] == "unique_id"
    assert result["data"]["nickname"] == "detail nickname"
    assert result["data"]["fans_count"] == 34
    assert result["raw_data"]["identity_verification"]["is_exact_match"] is True
    detail_mock.assert_awaited_once()
    sales_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_strict_lookup_is_case_and_symbol_sensitive(monkeypatch):
    scraper = ChanmamaScraper()
    monkeypatch.setattr(
        scraper,
        "search_candidates",
        AsyncMock(
            return_value=[
                {"author_id": "one", "unique_id": "Exact.ID"},
                {"author_id": "two", "unique_id": "exact-id"},
            ]
        ),
    )
    token_mock = AsyncMock(return_value="token")
    monkeypatch.setattr(scraper, "_get_api_token", token_mock)

    result = await scraper.execute_strict_by_id("exact.id")

    assert result["status"] == "not_found"
    token_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_strict_lookup_rejects_detail_identity_mismatch(monkeypatch):
    scraper = ChanmamaScraper()
    candidate = {
        "author_id": "opaque-author-id",
        "unique_id": "exact.id",
    }
    detail = {
        "author_id": "opaque-author-id",
        "unique_id": "different.id",
    }
    monkeypatch.setattr(
        scraper,
        "search_candidates",
        AsyncMock(return_value=[candidate]),
    )
    _mock_auth(monkeypatch, scraper)
    monkeypatch.setattr(scraper, "_api_author_detail", AsyncMock(return_value=detail))

    result = await scraper.execute_strict_by_id("exact.id")

    assert result["status"] == "not_found"
    assert result["error_detail"] == "chanmama_detail_strict_id_mismatch"
    assert "matched_input_id" not in result
    verification = result["raw_data"]["identity_verification"]
    assert verification["search_candidate"]["unique_id"] == "exact.id"
    assert verification["detail"]["unique_id"] == "different.id"
    assert verification["is_exact_match"] is False


@pytest.mark.asyncio
async def test_sales_summary_uses_real_range_after_both_identity_checks(monkeypatch):
    scraper = ChanmamaScraper()
    candidate = {
        "author_id": "opaque-author-id",
        "short_id": "920635906",
        "nickname": "search nickname",
    }
    detail = {
        "author_id": "opaque-author-id",
        "unique_id": "public.handle",
        "short_id": "920635906",
        "nickname": "detail nickname",
        "follower_count": "2.4万",
    }
    _mock_auth(monkeypatch, scraper)
    search_mock = AsyncMock(return_value=[candidate])
    detail_mock = AsyncMock(return_value=detail)
    sales_mock = AsyncMock(
        return_value={
            "total_volume_text": "1000~2500",
            "total_volume_text_cmm_ind": "416.37",
        }
    )
    monkeypatch.setattr(scraper, "_api_search_candidates", search_mock)
    monkeypatch.setattr(scraper, "_api_author_detail", detail_mock)
    monkeypatch.setattr(scraper, "_api_sales_summary_product_count", sales_mock)

    result = await scraper.execute_sales_summary_by_id("920635906")

    assert result["status"] == "succeeded"
    assert result["data"]["canonical_douyin_id"] == "920635906"
    assert result["data"]["douyin_id"] == "920635906"
    assert result["data"]["nickname"] == "detail nickname"
    assert result["data"]["fans_count"] == 24000
    assert result["data"]["sales_volume_text"] == "1000-2500"
    search_mock.assert_awaited_once()
    detail_mock.assert_awaited_once()
    sales_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_sales_summary_detail_mismatch_never_requests_sales(monkeypatch):
    scraper = ChanmamaScraper()
    candidate = {
        "author_id": "opaque-author-id",
        "unique_id": "exact.id",
    }
    detail = {
        "author_id": "opaque-author-id",
        "unique_id": "different.id",
    }
    _mock_auth(monkeypatch, scraper)
    monkeypatch.setattr(
        scraper,
        "_api_search_candidates",
        AsyncMock(return_value=[candidate]),
    )
    monkeypatch.setattr(scraper, "_api_author_detail", AsyncMock(return_value=detail))
    sales_mock = AsyncMock(side_effect=AssertionError("sales endpoint must not be called"))
    monkeypatch.setattr(scraper, "_api_sales_summary_product_count", sales_mock)

    result = await scraper.execute_sales_summary_by_id("exact.id")

    assert result == scraper._sales_not_found()
    sales_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_sales_summary_candidate_match_is_case_sensitive(monkeypatch):
    scraper = ChanmamaScraper()
    _mock_auth(monkeypatch, scraper)
    monkeypatch.setattr(
        scraper,
        "_api_search_candidates",
        AsyncMock(return_value=[{"author_id": "one", "unique_id": "Exact.ID"}]),
    )
    detail_mock = AsyncMock(side_effect=AssertionError("detail must not be called"))
    sales_mock = AsyncMock(side_effect=AssertionError("sales endpoint must not be called"))
    monkeypatch.setattr(scraper, "_api_author_detail", detail_mock)
    monkeypatch.setattr(scraper, "_api_sales_summary_product_count", sales_mock)

    result = await scraper.execute_sales_summary_by_id("exact.id")

    assert result["status"] == "not_found"
    detail_mock.assert_not_awaited()
    sales_mock.assert_not_awaited()
