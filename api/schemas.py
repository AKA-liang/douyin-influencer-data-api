"""Schemas for the retained strict-ID and lightweight-sales APIs."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class InfluencerQueryRequest(BaseModel):
    douyin_id: str = Field(
        ...,
        min_length=1,
        description="Douyin ID, numeric short ID, sec_uid, profile URL, or short link",
    )


class DouyinProfileCandidateData(BaseModel):
    candidate_id: str | None = None
    nickname: str | None = None
    avatar_url: str | None = None
    canonical_douyin_id: str | None = None
    fans_count: int | None = None
    bio: str | None = None
    category_tags: list[str] | None = None
    score: int | None = None
    profile_url: str | None = None
    unique_id: str | None = None
    short_id: str | None = None
    sec_uid: str | None = None


class DouyinProfileSearchResponse(BaseModel):
    query_id: str
    status: str
    source: str
    data: dict[str, Any] | None = None
    candidates: list[DouyinProfileCandidateData] | None = None
    error_code: str | None = None
    error_detail: str | None = None
    input_mode: str | None = None
    resolved_as: str | None = None
    resolution_path: str | None = None


class InfluencerSalesSummaryResponse(BaseModel):
    status: str
    source: str
    snapshot_date: str | None = None
    data: dict[str, Any] | None = None
    error_code: str | None = None
    error_detail: str | None = None
    input_mode: str | None = None
    resolved_as: str | None = None
    resolution_path: str | None = None


class HealthResponse(BaseModel):
    status: str
    browser: str
    database: str
    redis: str
    chanmama_auth: str | None = None
