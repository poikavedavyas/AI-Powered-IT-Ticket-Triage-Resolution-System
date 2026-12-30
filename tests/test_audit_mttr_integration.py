
import os
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from db.models import User
from db.session import Base
from src.audit_mttr import AuditAndMttrTracker


@pytest.fixture
def test_db(monkeypatch):
    database_url = os.getenv("TEST_DATABASE_URL")

    if not database_url:
        pytest.fail("TEST_DATABASE_URL is not configured.")

    parsed_url = make_url(database_url)

    # Safety guard: never run these tests against another database.
    if (
        parsed_url.database != "it_ticket_assistant_test"
        or parsed_url.host != "localhost"
        or parsed_url.port != 5433
    ):
        pytest.fail("Refusing to use a non-test database.")

    engine = create_engine(database_url, pool_pre_ping=True)

    Base.metadata.create_all(engine)

    TestSessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    monkeypatch.setattr(
        "src.audit_mttr.SessionLocal",
        TestSessionLocal,
    )

    yield TestSessionLocal

    engine.dispose()


def test_complete_ticket_audit_feedback_and_mttr_workflow(test_db):
    tracker = AuditAndMttrTracker()

    unique_id = uuid.uuid4().hex[:12]

    user_id = f"test-user-{unique_id}"
    ticket_id = f"IT-INT-{unique_id}"

    # 1. Create a test analyst in PostgreSQL.
    with test_db() as db:
        user = User(
            user_id=user_id,
            email=f"{unique_id}@example.com",
            full_name="Integration Test Analyst",
            role="analyst",
            password_hash="test-password-hash",
            is_active=True,
        )
        db.add(user)
        db.commit()

    # 2. Prepare classification and recommendation results.
    classification = SimpleNamespace(
        category=SimpleNamespace(
            label="Software",
            confidence=0.95,
            margin=0.30,
        ),
        subcategory=SimpleNamespace(label="Login"),
        priority=SimpleNamespace(label="High"),
        needs_human_review=False,
    )

    recommendation = SimpleNamespace(
        status="recommended",
        auto_remediation_performed=False,
        evidence=[
            SimpleNamespace(source_id="KB-TEST-001")
        ],
        escalation_reasons=[],
    )

    ticket = {
        "ticket_id": ticket_id,
        "title": "Integration test login failure",
        "description": "Unable to log in",
        "symptoms": "Login page returns an error",
        "application": "TestPortal",
        "environment": "Testing",
        "category": "Software",
        "subcategory": "Login",
        "priority": "High",
        "status": "open",
    }

    # 3. Log recommendation and create ticket/audit records.
    event = tracker.log_recommendation(
        ticket=ticket,
        classification=classification,
        matches=[
            SimpleNamespace(ticket_id="HIST-TEST-001")
        ],
        recommendation=recommendation,
        analyst_id=user_id,
    )

    assert event.ticket_id == ticket_id
    assert event.recommendation_status == "recommended"
    assert event.manual_baseline_minutes == 45.0

    # 4. Record analyst feedback.
    feedback_event = tracker.record_feedback(
        event_id=event.event_id,
        feedback_label="Useful",
        analyst_id=user_id,
        reviewer_notes="Recommendation was useful.",
    )

    assert feedback_event.feedback_label == "Useful"
    assert feedback_event.reviewer_notes == "Recommendation was useful."

    # 5. Resolve the ticket.
    status_result = tracker.update_ticket_status(
        ticket_id=ticket_id,
        new_status="Resolved",
        analyst_id=user_id,
    )

    assert status_result["status"] == "Resolved"
    assert status_result["resolved_at"] is not None
    assert status_result["resolved_by"] == user_id

    # 6. Verify the persisted database records.
    with test_db() as db:
        from db.models import AuditEventRecord, TicketRecord

        saved_ticket = db.get(TicketRecord, ticket_id)
        saved_event = db.get(AuditEventRecord, event.event_id)

        assert saved_ticket is not None
        assert saved_ticket.status == "Resolved"
        assert saved_ticket.resolved_at is not None
        assert saved_ticket.resolved_by == user_id

        assert saved_event is not None
        assert saved_event.feedback_label == "Useful"

    # 7. Calculate MTTR from actual PostgreSQL records.
    summary = tracker.compute_mttr_summary()

    assert summary.total_events >= 1
    assert summary.reviewed_events >= 1
    assert summary.feedback_counts["Useful"] >= 1
    assert summary.total_resolved_tickets >= 1
    assert summary.measured_tickets >= 1
    assert summary.avg_resolution_minutes >= 0
