"""Pydantic request/response schemas for the influencer query API."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


class InfluencerQueryRequest(BaseModel):
    douyin_id: str = Field(..., description="Douyin ID, nickname, short link, or profile URL")


class CandidateData(BaseModel):
    candidate_id: Optional[str] = None
    nickname: Optional[str] = None
    avatar_url: Optional[str] = None
    canonical_douyin_id: Optional[str] = None
    fans_count: Optional[int] = None
    bio: Optional[str] = None
    category_tags: Optional[list[str]] = None
    score: Optional[int] = None


class DouyinProfileCandidateData(CandidateData):
    profile_url: Optional[str] = None
    unique_id: Optional[str] = None
    short_id: Optional[str] = None
    sec_uid: Optional[str] = None


class InfluencerQueryResponse(BaseModel):
    query_id: str
    status: str
    source: str
    snapshot_date: Optional[str] = None
    data: Optional[dict[str, Any]] = None
    candidates: Optional[list[CandidateData]] = None
    completeness: Optional[float] = None
    error_code: Optional[str] = None
    error_detail: Optional[str] = None
    resolution_path: Optional[str] = None
    input_mode: Optional[str] = None
    resolved_as: Optional[str] = None


class InfluencerSalesSummaryResponse(BaseModel):
    status: str
    source: str
    snapshot_date: Optional[str] = None
    data: Optional[dict[str, Any]] = None
    error_code: Optional[str] = None
    error_detail: Optional[str] = None
    input_mode: Optional[str] = None
    resolved_as: Optional[str] = None
    resolution_path: Optional[str] = None


class DouyinProfileSearchResponse(BaseModel):
    query_id: str
    status: str
    source: str
    data: Optional[dict[str, Any]] = None
    candidates: Optional[list[DouyinProfileCandidateData]] = None
    error_code: Optional[str] = None
    error_detail: Optional[str] = None
    input_mode: Optional[str] = None
    resolved_as: Optional[str] = None
    resolution_path: Optional[str] = None


class ConfirmCandidateRequest(BaseModel):
    candidate_id: str = Field(..., description="candidate_id returned by needs_confirmation")


class LatestProfileResponse(BaseModel):
    canonical_douyin_id: str
    data: Optional[dict[str, Any]] = None
    snapshot_date: Optional[str] = None
    is_today: bool = False
    stale_days: Optional[int] = None
    completeness: Optional[float] = None


class HealthResponse(BaseModel):
    status: str
    browser: str
    database: str
    redis: str
    chanmama_auth: Optional[str] = None
