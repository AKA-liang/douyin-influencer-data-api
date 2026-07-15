from sqlalchemy import Column, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB

from models.base import Base


class InfluencerDailySnapshot(Base):
    __tablename__ = "influencer_daily_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    profile_id = Column(Integer, ForeignKey("influencer_profiles.id", ondelete="CASCADE"), nullable=False)
    canonical_douyin_id = Column(String(255), nullable=False)
    snapshot_date = Column(Date, nullable=False)
    data = Column(JSONB, nullable=False)
    raw_data = Column(JSONB)
    attempt_id = Column(Integer, ForeignKey("influencer_scrape_attempts.id", ondelete="SET NULL"))
    completeness = Column(Numeric(5, 2))
    status = Column(String(30), nullable=False)
    scraped_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    query_count = Column(Integer, default=0)
    last_hit_at = Column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint(
            "canonical_douyin_id",
            "snapshot_date",
            name="uq_influencer_daily_snapshot",
        ),
        Index("ix_influencer_daily_snapshot_profile_date", "profile_id", "snapshot_date"),
    )
