import uuid

from sqlalchemy import Column, DateTime, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID

from models.base import Base


class DouyinProfileSearchTask(Base):
    __tablename__ = "douyin_profile_search_tasks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    input_value = Column(Text, nullable=False)
    lookup_key = Column(String(500), nullable=False)
    alias_type = Column(String(50), nullable=False)
    alias_value = Column(String(500), nullable=False)

    celery_task_id = Column(UUID(as_uuid=True))
    source = Column(
        String(30),
        nullable=False,
        default="strict_id_chain",
        server_default="strict_id_chain",
    )
    status = Column(String(30), nullable=False, default="pending")
    input_mode = Column(String(20), nullable=False, default="id")
    resolved_as = Column(String(20))
    resolution_path = Column(String(80))

    data = Column(JSONB)
    candidates = Column(JSONB)
    raw_data = Column(JSONB)
    error_code = Column(String(100))
    error_detail = Column(Text)
    duration_ms = Column(Integer)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        Index(
            "ix_douyin_profile_search_task_alias_created",
            "alias_type",
            "alias_value",
            "created_at",
        ),
        Index("ix_douyin_profile_search_task_status_created", "status", "created_at"),
    )
