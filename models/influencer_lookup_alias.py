from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, func

from models.base import Base


class InfluencerLookupAlias(Base):
    __tablename__ = "influencer_lookup_aliases"

    id = Column(Integer, primary_key=True, autoincrement=True)
    alias_type = Column(String(50), nullable=False)
    alias_value = Column(String(500), nullable=False)
    canonical_douyin_id = Column(String(255), nullable=False)
    profile_id = Column(Integer, ForeignKey("influencer_profiles.id", ondelete="CASCADE"), nullable=False)
    last_seen_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("alias_type", "alias_value", name="uq_influencer_lookup_alias"),
        Index("ix_influencer_lookup_alias_canonical", "canonical_douyin_id"),
    )
