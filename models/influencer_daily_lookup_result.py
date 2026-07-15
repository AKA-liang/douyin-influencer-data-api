from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

from models.base import Base


class InfluencerDailyLookupResult(Base):
    __tablename__ = "influencer_daily_lookup_results"

    id = Column(Integer, primary_key=True, autoincrement=True)
    alias_type = Column(String(50), nullable=False)
    alias_value = Column(String(500), nullable=False)
    snapshot_date = Column(Date, nullable=False)
    result = Column(String(30), nullable=False)
    profile_id = Column(Integer, ForeignKey("influencer_profiles.id", ondelete="SET NULL"))
    canonical_douyin_id = Column(String(255))
    snapshot_id = Column(Integer, ForeignKey("influencer_daily_snapshots.id", ondelete="SET NULL"))
    resolved_as = Column(String(20))
    resolution_path = Column(String(50))
    candidates = Column(JSONB)
    query_count = Column(Integer, default=0)
    last_hit_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "alias_type",
            "alias_value",
            "snapshot_date",
            name="uq_influencer_daily_lookup_result",
        ),
        Index("ix_influencer_daily_lookup_result_canonical", "canonical_douyin_id"),
    )
