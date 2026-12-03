from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.mysql import BIGINT, MEDIUMTEXT, TINYINT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class PolicyStatus(StrEnum):
    DISCOVERED = "DISCOVERED"
    AI_PROCESSING = "AI_PROCESSING"
    AI_FAILED = "AI_FAILED"
    PENDING_REVIEW = "PENDING_REVIEW"
    PUBLISHED = "PUBLISHED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


class ContentType(StrEnum):
    TEXT = "TEXT"
    IMAGE = "IMAGE"
    ATTACHMENT = "ATTACHMENT"


class PolicySource(Base):
    __tablename__ = "policy_sources"

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    source_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    list_selector: Mapped[str] = mapped_column(String(255), nullable=False)
    title_selector: Mapped[str | None] = mapped_column(String(255), nullable=True)
    date_selector: Mapped[str | None] = mapped_column(String(255), nullable=True)
    category_hint: Mapped[str] = mapped_column(String(32), default="employment", nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Policy(Base):
    __tablename__ = "policies"
    __table_args__ = (
        Index("idx_policies_dedup", "dedup_key"),
        Index("idx_policies_status_pub", "status", "published_at"),
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True), ForeignKey("policy_sources.id"), nullable=False
    )
    url_hash: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    dedup_key: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    original_url: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(
        String(20), default=ContentType.TEXT.value, nullable=False
    )
    media_urls: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    raw_content: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default=PolicyStatus.DISCOVERED.value, nullable=False
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    interpretations: Mapped[list[PolicyAIInterpretation]] = relationship(
        back_populates="policy", cascade="all, delete-orphan"
    )


class PolicyAIInterpretation(Base):
    __tablename__ = "policy_ai_interpretations"
    __table_args__ = (
        Index("idx_interp_policy_active", "policy_id", "is_active"),
        Index("idx_interp_cat_edu", "category", "min_education_rank"),
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    policy_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True), ForeignKey("policies.id", ondelete="CASCADE"), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), default="v1", nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    one_line_summary: Mapped[str] = mapped_column(Text, nullable=False)
    benefits: Mapped[str] = mapped_column(Text, nullable=False)
    hard_requirements: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    apply_process: Mapped[str] = mapped_column(Text, nullable=False)
    precautions: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    min_education_rank: Mapped[int | None] = mapped_column(TINYINT(unsigned=True), nullable=True)
    max_graduation_years: Mapped[int | None] = mapped_column(TINYINT(unsigned=True), nullable=True)
    allowed_statuses: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    min_ss_months: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=0, nullable=False)
    req_hukou: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    req_no_housing: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    max_age: Mapped[int | None] = mapped_column(TINYINT(unsigned=True), nullable=True)
    confidence_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    policy: Mapped[Policy] = relationship(back_populates="interpretations")


class PolicyAuditLog(Base):
    __tablename__ = "policy_audit_logs"
    __table_args__ = (Index("idx_audit_policy_time", "policy_id", "created_at"),)

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    policy_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True), ForeignKey("policies.id", ondelete="CASCADE"), nullable=False
    )
    reviewer: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[str] = mapped_column(String(24), nullable=False)
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )


class EmailSubscription(Base):
    __tablename__ = "email_subscriptions"

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    categories: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    unsubscribe_token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )


class EmailDispatchLog(Base):
    __tablename__ = "email_dispatch_logs"
    __table_args__ = (
        UniqueConstraint("policy_id", "subscription_id", name="uq_dispatch_policy_sub"),
        Index("idx_dispatch_status_retry", "status", "next_retry_at"),
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    policy_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True), ForeignKey("policies.id", ondelete="CASCADE"), nullable=False
    )
    subscription_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("email_subscriptions.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(20), default="PENDING", nullable=False)
    attempts: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )


class CollectorRun(Base):
    __tablename__ = "collector_runs"
    __table_args__ = (Index("idx_runs_source_time", "source_id", "started_at"),)

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True), ForeignKey("policy_sources.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    fetched_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    new_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    vlm_triggered_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )


def model_to_dict(obj: Base) -> dict[str, Any]:
    return {col.name: getattr(obj, col.name) for col in obj.__table__.columns}
