from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.session import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="analyst")
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    audit_events: Mapped[list[AuditEventRecord]] = relationship(back_populates="user")
    feedback_events: Mapped[list[FeedbackEventRecord]] = relationship(back_populates="user")


class TicketRecord(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        Index("ix_tickets_app_env_status", "application", "environment", "status"),
        Index("ix_tickets_category_created", "category", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    symptoms: Mapped[str] = mapped_column(Text, nullable=False, default="")
    application: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    environment: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    category: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    subcategory: Mapped[str | None] = mapped_column(String(128), nullable=True)
    priority: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="open", index=True)
    assignment_group: Mapped[str] = mapped_column(String(128), nullable=False, default="unassigned", index=True)
    incident_cluster_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_duplicate_of: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolution_steps: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, index=True)

    audit_events: Mapped[list[AuditEventRecord]] = relationship(back_populates="ticket")


class KbEntryRecord(Base):
    __tablename__ = "kb_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kb_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    application: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    environment: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    category: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    subcategory: Mapped[str | None] = mapped_column(String(128), nullable=True)
    resolution_steps: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )


class AuditEventRecord(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    ticket_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("tickets.ticket_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    predicted_category: Mapped[str] = mapped_column(String(128), nullable=False)
    predicted_subcategory: Mapped[str] = mapped_column(String(128), nullable=False)
    predicted_priority: Mapped[str] = mapped_column(String(64), nullable=False)
    category_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    category_margin: Mapped[float] = mapped_column(Float, nullable=False)
    needs_human_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    recommendation_status: Mapped[str] = mapped_column(String(64), nullable=False)
    auto_remediation_performed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    top_match_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    cited_source_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    escalation_reasons: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    manual_baseline_minutes: Mapped[float] = mapped_column(Float, nullable=False, default=45.0)
    assisted_resolution_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, index=True)

    ticket: Mapped[TicketRecord] = relationship(back_populates="audit_events")
    user: Mapped[User | None] = relationship(back_populates="audit_events")
    feedback_events: Mapped[list[FeedbackEventRecord]] = relationship(
        back_populates="audit_event",
        cascade="all, delete-orphan",
    )


class FeedbackEventRecord(Base):
    __tablename__ = "feedback_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("audit_events.event_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    feedback_label: Mapped[str] = mapped_column(String(32), nullable=False)
    reviewer_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    assisted_resolution_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    audit_event: Mapped[AuditEventRecord] = relationship(back_populates="feedback_events")
    user: Mapped[User | None] = relationship(back_populates="feedback_events")