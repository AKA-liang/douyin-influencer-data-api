import uuid

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID

from models.base import Base


class InfluencerQueryTask(Base):
    __tablename__ = "influencer_query_tasks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    input_value = Column(Text, nullable=False)
    lookup_key = Column(String(500), nullable=False)
    alias_type = Column(String(50), nullable=False)
    alias_value = Column(String(500), nullable=False)

    deduped_to_query_id = Column(
        UUID(as_uuid=True), ForeignKey("influencer_query_tasks.id", ondelete="SET NULL")
    )

    celery_task_id = Column(UUID(as_uuid=True))
    source = Column(String(20), nullable=False)
    status = Column(String(30), nullable=False)
    input_mode = Column(String(20), nullable=False, default="resolve")
    resolved_as = Column(String(20))
    resolution_path = Column(String(50))
    candidates = Column(JSONB)
    selected_candidate_id = Column(String(255))
    selection_mode = Column(String(30))
    canonical_douyin_id = Column(String(255))
    profile_id = Column(Integer, ForeignKey("influencer_profiles.id", ondelete="SET NULL"))
    snapshot_id = Column(Integer, ForeignKey("influencer_daily_snapshots.id", ondelete="SET NULL"))
    lookup_result_id = Column(
        Integer, ForeignKey("influencer_daily_lookup_results.id", ondelete="SET NULL")
    )
    error_code = Column(String(100))
    error_detail = Column(Text)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_influencer_query_task_canonical_created", "canonical_douyin_id", "created_at"),
        Index("ix_influencer_query_task_alias_created", "alias_type", "alias_value", "created_at"),
        Index("ix_influencer_query_task_created", "created_at"),
    )
