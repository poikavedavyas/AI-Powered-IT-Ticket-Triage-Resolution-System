import pandas as pd

from src.retriever import TicketRetriever, RetrievalFilters


def sample_data():
    return pd.DataFrame([
        {
            "ticket_id": "INC-001",
            "title": "OrderEngine API timeout",
            "description": "API requests timing out",
            "symptoms": "HTTP 504 gateway timeout",
            "application": "OrderEngine",
            "environment": "prod",
            "category": "Performance",
            "subcategory": "API Timeout",
            "priority": "P1",
            "status": "Resolved",
            "assignment_group": "Platform",
            "incident_cluster_id": "CL-001",
            "is_duplicate_of": None,
            "kb_ref": "KB-001",
            "resolution_steps": "Restarted upstream service",
            "created_at": "2026-10-01",
        },
        {
            "ticket_id": "INC-002",
            "title": "Database connection failure",
            "description": "Database connection unavailable",
            "symptoms": "Connection refused",
            "application": "Billing",
            "environment": "prod",
            "category": "Database",
            "subcategory": "Connection Failure",
            "priority": "P2",
            "status": "Resolved",
            "assignment_group": "Database",
            "incident_cluster_id": "CL-002",
            "is_duplicate_of": None,
            "kb_ref": "KB-002",
            "resolution_steps": "Restored database connectivity",
            "created_at": "2026-10-05",
        },
        {
            "ticket_id": "INC-003",
            "title": "OrderEngine API timeout",
            "description": "API requests timing out",
            "symptoms": "HTTP 504 gateway timeout",
            "application": "OrderEngine",
            "environment": "prod",
            "category": "Performance",
            "subcategory": "API Timeout",
            "priority": "P1",
            "status": "Closed",
            "assignment_group": "Platform",
            "incident_cluster_id": "CL-003",
            "is_duplicate_of": None,
            "kb_ref": "KB-003",
            "resolution_steps": "Old resolution",
            "created_at": "2026-10-07",
        },
        {
            "ticket_id": "INC-004",
            "title": "OrderEngine API latency",
            "description": "Slow API response",
            "symptoms": "High response time",
            "application": "OrderEngine",
            "environment": "test",
            "category": "Performance",
            "subcategory": "Latency",
            "priority": "P2",
            "status": "In Progress",
            "assignment_group": "Platform",
            "incident_cluster_id": "CL-004",
            "is_duplicate_of": None,
            "kb_ref": "KB-004",
            "resolution_steps": "Investigation ongoing",
            "created_at": "2026-10-09",
        },
    ])


def query_ticket():
    return {
        "title": "OrderEngine API timeout",
        "description": "API requests timing out",
        "symptoms": "HTTP 504 gateway timeout",
        "application": "OrderEngine",
        "environment": "prod",
    }


def test_retriever_returns_similar_tickets():
    retriever = TicketRetriever(sample_data())

    result = retriever.search(query_ticket(), top_k=2)

    assert len(result["matches"]) == 2
    assert result["candidate_count"] == 4
    assert result["matches"][0].ticket_id == "INC-003"
    assert 0 <= result["matches"][0].similarity_score <= 1


def test_resolved_only_excludes_other_statuses():
    retriever = TicketRetriever(sample_data())

    result = retriever.search(
        query_ticket(),
        filters=RetrievalFilters(resolved_only=True),
    )

    returned_ids = [m.ticket_id for m in result["matches"]]

    assert result["candidate_count"] == 2
    assert "INC-003" not in returned_ids
    assert "INC-004" not in returned_ids
    assert all(m.status.strip().lower() == "resolved"
               for m in result["matches"])


def test_application_filter():
    retriever = TicketRetriever(sample_data())

    result = retriever.search(
        query_ticket(),
        filters=RetrievalFilters(application="Billing"),
    )

    assert result["candidate_count"] == 1
    assert result["matches"][0].ticket_id == "INC-002"


def test_environment_filter():
    retriever = TicketRetriever(sample_data())

    result = retriever.search(
        query_ticket(),
        filters=RetrievalFilters(environment="test"),
    )

    assert result["candidate_count"] == 1
    assert result["matches"][0].ticket_id == "INC-004"


def test_exclude_current_ticket():
    retriever = TicketRetriever(sample_data())

    result = retriever.search(
        query_ticket(),
        exclude_ticket_id="INC-001",
    )

    returned_ids = [m.ticket_id for m in result["matches"]]

    assert "INC-001" not in returned_ids
    assert result["candidate_count"] == 3


def test_top_k_limit():
    retriever = TicketRetriever(sample_data())

    result = retriever.search(query_ticket(), top_k=1)

    assert len(result["matches"]) == 1


def test_empty_candidates_return_empty_result():
    retriever = TicketRetriever(sample_data())

    result = retriever.search(
        query_ticket(),
        filters=RetrievalFilters(application="NonExistingApp"),
    )

    assert result["matches"] == []
    assert result["candidate_count"] == 0
    assert result["latency_ms"] >= 0


def test_date_filtering():
    retriever = TicketRetriever(sample_data())

    result = retriever.search(
        query_ticket(),
        filters=RetrievalFilters(
            start_date="2026-10-05",
            end_date="2026-10-07",
        ),
    )

    assert result["candidate_count"] == 2
    returned_ids = [m.ticket_id for m in result["matches"]]

    assert set(returned_ids) == {"INC-002", "INC-003"}
