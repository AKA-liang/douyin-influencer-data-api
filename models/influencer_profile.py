from sqlalchemy import BigInteger, Boolean, Column, Date, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB

from models.base import Base, TimestampMixin


class InfluencerProfile(Base, TimestampMixin):
    __tablename__ = "influencer_profiles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    canonical_douyin_id = Column(String(255), unique=True, nullable=False, index=True)
    chanmama_author_id = Column(String(255), index=True)

    nickname = Column(String(255))
    avatar_url = Column(Text)
    bio = Column(Text)
    verified = Column(Boolean)
    verification_reason = Column(String(255))
    category_tags = Column(JSONB, default=list)

    fans_count = Column(BigInteger)
    following_count = Column(BigInteger)
    total_likes_received = Column(BigInteger)
    total_videos = Column(BigInteger)

    avg_video_views = Column(BigInteger)
    avg_video_likes = Column(BigInteger)
    avg_video_comments = Column(BigInteger)
    avg_video_shares = Column(BigInteger)

    total_live_sessions = Column(Integer)
    avg_live_viewers = Column(Integer)
    peak_live_viewers = Column(Integer)
    avg_live_duration_minutes = Column(Integer)

    total_products = Column(Integer)
    total_gmv = Column(Numeric(18, 2))
    avg_gmv_per_live = Column(Numeric(18, 2))
    conversion_rate = Column(Numeric(5, 2))

    audience_gender_male_pct = Column(Numeric(5, 2))
    audience_gender_female_pct = Column(Numeric(5, 2))
    audience_age_distribution = Column(JSONB)
    audience_top_cities = Column(JSONB)

    estimated_fee_range = Column(String(100))
    recent_brands = Column(JSONB)

    snapshot_id = Column(Integer, index=True)
    snapshot_date = Column(Date)
    completeness = Column(Numeric(5, 2))
