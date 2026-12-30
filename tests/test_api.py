from dataclasses import dataclass
from fastapi.testclient import TestClient

from api.main import app
from src.auth import CurrentUser, get_current_user


@dataclass
class FakeSummary:
    total_events: int = 1
    reviewed_events: int = 0
    escalated_events: int = 1
    feedback_counts: dict = None
    total_resolved_tickets: int = 565
    measured_tickets: int = 1
    unmeasured_resolved_tickets: int = 564
    avg_resolution_minutes: float = 1.64

    def __post_init__(self):
        if self.feedback_counts is None:
            self.feedback_counts = {
                "Useful": 0,
                "Incorrect": 0,
                "Unresolved": 0,
            }


class FakeTracker:
    def compute_mttr_summary(self):
        return FakeSummary()


def test_health_endpoint():
    client = TestClient(app)
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_protected_endpoint_rejects_unauthenticated_user():
    client = TestClient(app)
    response = client.get("/auth/me")

    assert response.status_code in (401, 403)


def test_authenticated_user_can_access_me():
    user = CurrentUser(
        user_id="test_user",
        email="test@example.com",
        full_name="Test User",
        role="analyst",
    )

    app.dependency_overrides[get_current_user] = lambda: user

    try:
        client = TestClient(app)
        response = client.get("/auth/me")

        assert response.status_code == 200
        assert response.json()["user_id"] == "test_user"
    finally:
        app.dependency_overrides.clear()


def test_invalid_feedback_label_returns_400():
    user = CurrentUser(
        user_id="test_user",
        email="test@example.com",
        full_name="Test User",
        role="analyst",
    )

    app.dependency_overrides[get_current_user] = lambda: user

    try:
        client = TestClient(app)
        response = client.post(
            "/feedback",
            json={
                "event_id": "TEST-EVENT",
                "feedback_label": "InvalidLabel",
            },
        )

        assert response.status_code == 400
    finally:
        app.dependency_overrides.clear()


def test_invalid_ticket_status_returns_400():
    user = CurrentUser(
        user_id="test_user",
        email="test@example.com",
        full_name="Test User",
        role="analyst",
    )

    app.dependency_overrides[get_current_user] = lambda: user

    try:
        client = TestClient(app)
        response = client.patch(
            "/tickets/TEST-TICKET/status",
            json={"status": "InvalidStatus"},
        )

        assert response.status_code == 400
    finally:
        app.dependency_overrides.clear()


def test_mttr_endpoint_returns_summary(monkeypatch):
    user = CurrentUser(
        user_id="test_user",
        email="test@example.com",
        full_name="Test User",
        role="analyst",
    )

    app.dependency_overrides[get_current_user] = lambda: user
    monkeypatch.setattr(app.state, "tracker", FakeTracker(), raising=False)

    try:
        client = TestClient(app)
        response = client.get("/mttr")

        assert response.status_code == 200
        assert response.json()["requested_by"] == "test_user"
        assert response.json()["summary"]["measured_tickets"] == 1
        assert response.json()["summary"]["avg_resolution_minutes"] == 1.64
    finally:
        app.dependency_overrides.clear()
