from sqlalchemy import Column, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB

from models.base import Base


class InfluencerScrapeAttempt(Base):
    __tablename__ = "influencer_scrape_attempts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    profile_id = Column(Integer, ForeignKey("influencer_profiles.id", ondelete="SET NULL"))
    canonical_douyin_id = Column(String(255))
    alias_type = Column(String(50))
    alias_value = Column(String(500))
    input_value = Column(Text)
    snapshot_date = Column(Date)
    status = Column(String(30), nullable=False)
    completeness = Column(Numeric(5, 2))
    data = Column(JSONB)
    raw_data = Column(JSONB)
    error_code = Column(String(100))
    error_detail = Column(Text)
    duration_ms = Column(Integer)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        Index("ix_influencer_scrape_attempt_canonical_date", "canonical_douyin_id", "snapshot_date"),
        Index("ix_influencer_scrape_attempt_alias_date", "alias_type", "alias_value", "snapshot_date"),
    )
