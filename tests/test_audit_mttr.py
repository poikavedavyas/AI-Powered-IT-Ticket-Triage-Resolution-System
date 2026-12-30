from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from src.audit_mttr import (
    AuditAndMttrTracker,
    VALID_FEEDBACK_LABELS,
    VALID_TICKET_STATUSES,
)


def make_event(
    feedback_label=None,
    recommendation_status="recommended",
):
    return SimpleNamespace(
        feedback_label=feedback_label,
        recommendation_status=recommendation_status,
    )


def make_ticket(created_at, resolved_at, status="Resolved"):
    return SimpleNamespace(
        created_at=created_at,
        resolved_at=resolved_at,
        status=status,
    )


def test_valid_feedback_labels():
    assert VALID_FEEDBACK_LABELS == (
        "Useful",
        "Incorrect",
        "Unresolved",
    )


def test_valid_ticket_statuses():
    assert "Resolved" in VALID_TICKET_STATUSES
    assert "Closed" in VALID_TICKET_STATUSES
    assert "In Progress" in VALID_TICKET_STATUSES


def test_invalid_feedback_label_rejected():
    tracker = AuditAndMttrTracker()

    with pytest.raises(ValueError):
        tracker.record_feedback(
            event_id="TEST-EVENT",
            feedback_label="Invalid",
        )


def test_invalid_ticket_status_rejected():
    tracker = AuditAndMttrTracker()

    with pytest.raises(ValueError):
        tracker.update_ticket_status(
            ticket_id="TEST-TICKET",
            new_status="Invalid",
            analyst_id="test-user",
        )


def test_manual_baseline_defaults_to_45_minutes():
    tracker = AuditAndMttrTracker()

    assert tracker.default_manual_baseline_minutes == 45.0


def test_feedback_counts_and_escalation_summary():
    tracker = AuditAndMttrTracker()

    events = [
        make_event("Useful", "recommended"),
        make_event("Incorrect", "escalate_for_review"),
        make_event("Useful", "escalate_for_review"),
        make_event(None, "recommended"),
    ]

    tracker.load_events = lambda: events

    session = MagicMock()
    session.execute.side_effect = [
        SimpleNamespace(scalar_one=lambda: 3),
        SimpleNamespace(
            scalars=lambda: SimpleNamespace(
                all=lambda: [
                    make_ticket(
                        datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc),
                        datetime(2026, 12, 30, 10, 30, tzinfo=timezone.utc),
                    ),
                    make_ticket(
                        datetime(2026, 12, 30, 11, 0, tzinfo=timezone.utc),
                        datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc),
                    ),
                ]
            )
        ),
    ]

    with patch("src.audit_mttr.SessionLocal") as mock_session:
        mock_session.return_value.__enter__.return_value = session

        result = tracker.compute_mttr_summary()

    assert result.total_events == 4
    assert result.reviewed_events == 3
    assert result.escalated_events == 2
    assert result.feedback_counts["Useful"] == 2
    assert result.feedback_counts["Incorrect"] == 1
    assert result.feedback_counts["Unresolved"] == 0
    assert result.total_resolved_tickets == 3
    assert result.measured_tickets == 2
    assert result.unmeasured_resolved_tickets == 1
    assert result.avg_resolution_minutes == 45.0


def test_negative_resolution_duration_is_excluded():
    tracker = AuditAndMttrTracker()
    tracker.load_events = lambda: []

    now = datetime.now(timezone.utc)

    session = MagicMock()
    session.execute.side_effect = [
        SimpleNamespace(scalar_one=lambda: 2),
        SimpleNamespace(
            scalars=lambda: SimpleNamespace(
                all=lambda: [
                    make_ticket(now, now - timedelta(minutes=10)),
                    make_ticket(
                        now,
                        now + timedelta(minutes=20),
                    ),
                ]
            )
        ),
    ]

    with patch("src.audit_mttr.SessionLocal") as mock_session:
        mock_session.return_value.__enter__.return_value = session

        result = tracker.compute_mttr_summary()

    assert result.measured_tickets == 1
    assert result.unmeasured_resolved_tickets == 1
    assert result.avg_resolution_minutes == 20.0


def test_no_measured_tickets_returns_zero_average():
    tracker = AuditAndMttrTracker()
    tracker.load_events = lambda: []

    session = MagicMock()
    session.execute.side_effect = [
        SimpleNamespace(scalar_one=lambda: 5),
        SimpleNamespace(
            scalars=lambda: SimpleNamespace(
                all=lambda: []
            )
        ),
    ]

    with patch("src.audit_mttr.SessionLocal") as mock_session:
        mock_session.return_value.__enter__.return_value = session

        result = tracker.compute_mttr_summary()

    assert result.total_resolved_tickets == 5
    assert result.measured_tickets == 0
    assert result.unmeasured_resolved_tickets == 5
    assert result.avg_resolution_minutes == 0.0
