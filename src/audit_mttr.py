
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import uuid
from typing import Any

from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from db.models import (
    AuditEventRecord,
    FeedbackEventRecord,
    TicketRecord,
    User,
)
from db.session import SessionLocal


VALID_FEEDBACK_LABELS = ("Useful", "Incorrect", "Unresolved")

VALID_TICKET_STATUSES = (
    "open",
    "In Progress",
    "Escalated",
    "Resolved",
    "Closed",
)


@dataclass
class AuditEvent:
    event_id: str
    recorded_at: str
    ticket_id: str
    application: str
    environment: str
    predicted_category: str
    predicted_subcategory: str
    predicted_priority: str
    category_confidence: float
    category_margin: float
    needs_human_review: bool
    recommendation_status: str
    auto_remediation_performed: bool
    top_match_ids: list[str]
    cited_source_ids: list[str]
    escalation_reasons: list[str]
    feedback_label: str | None = None
    analyst_id: str | None = None
    reviewer_notes: str = ""
    manual_baseline_minutes: float = 45.0
    assisted_resolution_minutes: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MttrSummary:
    total_events: int
    reviewed_events: int
    escalated_events: int
    feedback_counts: dict[str, int] = field(default_factory=dict)
    total_resolved_tickets: int = 0
    measured_tickets: int = 0
    unmeasured_resolved_tickets: int = 0
    avg_resolution_minutes: float = 0.0


class AuditAndMttrTracker:

    def __init__(
        self,
        log_path: str | None = None,
        default_manual_baseline_minutes: float = 45.0,
    ) -> None:
        # log_path is retained temporarily for compatibility.
        # Audit records are stored in PostgreSQL.
        self.default_manual_baseline_minutes = float(
            default_manual_baseline_minutes
        )

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _get_user_id(db, analyst_id: str | None) -> str | None:
        if not analyst_id:
            return None

        user = db.execute(
            select(User).where(User.user_id == analyst_id)
        ).scalar_one_or_none()

        return user.user_id if user else None

    @staticmethod
    def _latest_feedback(event: AuditEventRecord):
        if not event.feedback_events:
            return None

        return max(
            event.feedback_events,
            key=lambda feedback: (feedback.created_at, feedback.id),
        )

    @classmethod
    def _to_audit_event(cls, record: AuditEventRecord) -> AuditEvent:
        feedback = cls._latest_feedback(record)

        return AuditEvent(
            event_id=record.event_id,
            recorded_at=record.recorded_at.isoformat(),
            ticket_id=record.ticket_id,
            application=record.application,
            environment=record.environment,
            predicted_category=record.predicted_category,
            predicted_subcategory=record.predicted_subcategory,
            predicted_priority=record.predicted_priority,
            category_confidence=record.category_confidence,
            category_margin=record.category_margin,
            needs_human_review=record.needs_human_review,
            recommendation_status=record.recommendation_status,
            auto_remediation_performed=record.auto_remediation_performed,
            top_match_ids=record.top_match_ids or [],
            cited_source_ids=record.cited_source_ids or [],
            escalation_reasons=record.escalation_reasons or [],
            feedback_label=(
                feedback.feedback_label if feedback else record.feedback_label
            ),
            analyst_id=(
                feedback.user_id if feedback else record.analyst_id
            ),
            reviewer_notes=(
                feedback.reviewer_notes if feedback else record.reviewer_notes
            ),
            manual_baseline_minutes=record.manual_baseline_minutes,
            # Legacy field retained for response compatibility.
            # It is no longer calculated or used for MTTR.
            assisted_resolution_minutes=None,
        )

    def load_events(self) -> list[AuditEvent]:
        with SessionLocal() as db:
            records = db.execute(
                select(AuditEventRecord)
                .options(
                    selectinload(AuditEventRecord.ticket),
                    selectinload(AuditEventRecord.feedback_events),
                )
                .order_by(AuditEventRecord.recorded_at)
            ).scalars().all()

            return [
                self._to_audit_event(record)
                for record in records
            ]

    def log_recommendation(
        self,
        ticket: dict[str, Any],
        classification: Any,
        matches: list[Any],
        recommendation: Any,
        analyst_id: str | None = None,
        manual_baseline_minutes: float | None = None,
    ) -> AuditEvent:

        ticket_id = str(ticket.get("ticket_id") or "").strip()

        if not ticket_id:
            raise ValueError("A valid ticket_id is required.")

        with SessionLocal() as db:
            try:
                ticket_record = db.execute(
                    select(TicketRecord).where(
                        TicketRecord.ticket_id == ticket_id
                    )
                ).scalar_one_or_none()

                if ticket_record is None:
                    ticket_record = TicketRecord(
                        ticket_id=ticket_id,
                        title=str(ticket.get("title") or "Untitled ticket"),
                        description=str(ticket.get("description") or ""),
                        symptoms=str(ticket.get("symptoms") or ""),
                        application=str(ticket.get("application") or "Unknown"),
                        environment=str(ticket.get("environment") or "Unknown"),
                        category=str(ticket.get("category") or "General"),
                        subcategory=str(ticket.get("subcategory") or "General"),
                        priority=str(ticket.get("priority") or "Medium"),
                        status=str(ticket.get("status") or "open"),
                        assignment_group=str(
                            ticket.get("assignment_group") or "unassigned"
                        ),
                        resolution_steps=str(ticket.get("resolution_steps") or ""),
                        kb_ref=ticket.get("kb_ref"),
                    )
                    db.add(ticket_record)
                    db.flush()

                event_id = f"AUD-{uuid.uuid4().hex.upper()}"

                record = AuditEventRecord(
                    event_id=event_id,
                    ticket_id=ticket_id,
                    application=str(ticket.get("application") or "Unknown"),
                    environment=str(ticket.get("environment") or "Unknown"),
                    analyst_id=analyst_id,
                    feedback_label=None,
                    reviewer_notes="",
                    predicted_category=str(classification.category.label),
                    predicted_subcategory=str(classification.subcategory.label),
                    predicted_priority=str(classification.priority.label),
                    category_confidence=float(classification.category.confidence),
                    category_margin=float(classification.category.margin),
                    needs_human_review=bool(classification.needs_human_review),
                    recommendation_status=str(recommendation.status),
                    auto_remediation_performed=bool(
                        recommendation.auto_remediation_performed
                    ),
                    top_match_ids=[
                        str(getattr(match, "ticket_id", ""))
                        for match in matches
                    ],
                    cited_source_ids=[
                        str(getattr(evidence, "source_id", ""))
                        for evidence in getattr(recommendation, "evidence", [])
                    ],
                    escalation_reasons=list(
                        getattr(recommendation, "escalation_reasons", [])
                    ),
                    manual_baseline_minutes=(
                        float(manual_baseline_minutes)
                        if manual_baseline_minutes is not None
                        else self.default_manual_baseline_minutes
                    ),
                    recorded_at=self._now(),
                )

                db.add(record)
                db.commit()
                db.refresh(record)
                db.refresh(record, attribute_names=["ticket"])

                return self._to_audit_event(record)

            except Exception:
                db.rollback()
                raise

    def record_feedback(
        self,
        event_id: str,
        feedback_label: str,
        analyst_id: str = "analyst_1",
        reviewer_notes: str = "",
    ) -> AuditEvent:

        if feedback_label not in VALID_FEEDBACK_LABELS:
            raise ValueError(
                f"Invalid feedback_label '{feedback_label}'. "
                f"Expected one of {VALID_FEEDBACK_LABELS}."
            )

        with SessionLocal() as db:
            try:
                record = db.execute(
                    select(AuditEventRecord)
                    .where(AuditEventRecord.event_id == event_id)
                    .options(
                        selectinload(AuditEventRecord.ticket),
                        selectinload(AuditEventRecord.feedback_events),
                    )
                ).scalar_one_or_none()

                if record is None:
                    raise KeyError(
                        f"Audit event '{event_id}' not found."
                    )

                user_id = self._get_user_id(db, analyst_id)

                feedback = FeedbackEventRecord(
                    event_id=event_id,
                    user_id=user_id,
                    feedback_label=feedback_label,
                    reviewer_notes=reviewer_notes.strip(),
                    # No simulated resolution duration.
                    assisted_resolution_minutes=None,
                    created_at=self._now(),
                )

                db.add(feedback)

                # Keep the audit summary fields synchronized
                # with the latest submitted feedback.
                record.feedback_label = feedback_label
                record.reviewer_notes = reviewer_notes.strip()

                db.commit()
                db.refresh(record)

                return self._to_audit_event(record)

            except Exception:
                db.rollback()
                raise

    def update_ticket_status(
        self,
        ticket_id: str,
        new_status: str,
        analyst_id: str,
    ) -> dict[str, Any]:

        if new_status not in VALID_TICKET_STATUSES:
            raise ValueError(
                f"Invalid status '{new_status}'. "
                f"Expected one of {VALID_TICKET_STATUSES}."
            )

        with SessionLocal() as db:
            try:
                ticket = db.execute(
                    select(TicketRecord).where(
                        TicketRecord.ticket_id == ticket_id
                    )
                ).scalar_one_or_none()

                if ticket is None:
                    raise KeyError(
                        f"Ticket '{ticket_id}' not found."
                    )

                user_id = self._get_user_id(db, analyst_id)

                if user_id is None:
                    raise ValueError(
                        "The authenticated user does not exist."
                    )

                previous_status = ticket.status

                ticket.status = new_status

                if new_status == "Resolved":
                    # Set the timestamp only when the ticket
                    # first enters Resolved.
                    if previous_status != "Resolved" or ticket.resolved_at is None:
                        ticket.resolved_at = self._now()
                        ticket.resolved_by = user_id

                else:
                    # Reopening or moving out of Resolved
                    # clears the current resolution information.
                    if previous_status == "Resolved":
                        ticket.resolved_at = None
                        ticket.resolved_by = None

                db.commit()
                db.refresh(ticket)

                return {
                    "ticket_id": ticket.ticket_id,
                    "previous_status": previous_status,
                    "status": ticket.status,
                    "created_at": (
                        ticket.created_at.isoformat()
                        if ticket.created_at else None
                    ),
                    "resolved_at": (
                        ticket.resolved_at.isoformat()
                        if ticket.resolved_at else None
                    ),
                    "resolved_by": ticket.resolved_by,
                }

            except Exception:
                db.rollback()
                raise

    def compute_mttr_summary(self) -> MttrSummary:

        events = self.load_events()

        feedback_counts = {
            label: 0 for label in VALID_FEEDBACK_LABELS
        }

        for event in events:
            if event.feedback_label in feedback_counts:
                feedback_counts[event.feedback_label] += 1

        reviewed = [
            event for event in events
            if event.feedback_label is not None
        ]

        escalated = [
            event for event in events
            if event.recommendation_status == "escalate_for_review"
        ]

        with SessionLocal() as db:
            total_resolved = db.execute(
                select(func.count())
                .select_from(TicketRecord)
                .where(TicketRecord.status == "Resolved")
            ).scalar_one()

            resolved_tickets = db.execute(
                select(TicketRecord).where(
                    TicketRecord.status == "Resolved",
                    TicketRecord.created_at.is_not(None),
                    TicketRecord.resolved_at.is_not(None),
                )
            ).scalars().all()

            durations = []

            for ticket in resolved_tickets:
                duration = (
                    ticket.resolved_at - ticket.created_at
                ).total_seconds() / 60.0

                # Ignore invalid or negative durations.
                if duration >= 0:
                    durations.append(duration)

        measured_count = len(durations)

        average_resolution = (
            sum(durations) / measured_count
            if measured_count else 0.0
        )

        return MttrSummary(
            total_events=len(events),
            reviewed_events=len(reviewed),
            escalated_events=len(escalated),
            feedback_counts=feedback_counts,
            total_resolved_tickets=total_resolved,
            measured_tickets=measured_count,
            unmeasured_resolved_tickets=(
                total_resolved - measured_count
            ),
            avg_resolution_minutes=round(average_resolution, 2),
        )
