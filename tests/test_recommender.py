from types import SimpleNamespace

from src.recommender import ResolutionRecommender
from src.retriever import SimilarTicketMatch


def make_classification(needs_review=False):
    return SimpleNamespace(
        category=SimpleNamespace(label="Performance"),
        subcategory=SimpleNamespace(label="API Timeout"),
        priority=SimpleNamespace(label="P1"),
        needs_human_review=needs_review,
        fallback_reasons=["Low classification confidence"] if needs_review else [],
    )


def make_match(
    ticket_id="INC-001",
    similarity=0.85,
    category="Performance",
    kb_ref="KB-001",
    resolution="1. Check service health; 2. Restart upstream service",
):
    return SimilarTicketMatch(
        ticket_id=ticket_id,
        similarity_score=similarity,
        incident_cluster_id="CL-001",
        is_duplicate_of=None,
        application="OrderEngine",
        environment="prod",
        category=category,
        subcategory="API Timeout",
        priority="P1",
        status="Resolved",
        assignment_group="Platform",
        kb_ref=kb_ref,
        title="OrderEngine API timeout",
        symptoms="HTTP 504 gateway timeout",
        resolution_steps=resolution,
    )


def make_recommender():
    kb = [
        {
            "kb_id": "KB-001",
            "title": "API Timeout Runbook",
            "category": "Performance",
            "subcategory": "API Timeout",
            "applicable_apps": ["OrderEngine"],
            "resolution_steps": "1. Check service health; 2. Restart upstream service",
        },
        {
            "kb_id": "KB-002",
            "title": "Database Runbook",
            "category": "Database",
            "subcategory": "Connection Failure",
            "applicable_apps": ["Billing"],
            "resolution_steps": "Check database connectivity",
        },
    ]

    return ResolutionRecommender(kb_entries=kb)


def make_ticket():
    return {
        "ticket_id": "INC-NEW-001",
        "application": "OrderEngine",
        "environment": "prod",
    }


def test_recommendation_with_strong_evidence():
    recommender = make_recommender()

    result = recommender.recommend(
        ticket=make_ticket(),
        classification=make_classification(),
        matches=[make_match()],
        candidate_count=1,
    )

    assert result.status == "recommended"
    assert len(result.evidence) >= 1
    assert len(result.recommended_steps) > 0
    assert result.auto_remediation_performed is False


def test_escalates_when_no_historical_matches():
    recommender = make_recommender()

    result = recommender.recommend(
        ticket=make_ticket(),
        classification=make_classification(),
        matches=[],
        candidate_count=0,
    )

    assert result.status == "escalate_for_review"
    assert len(result.escalation_reasons) > 0


def test_escalates_when_similarity_is_below_threshold():
    recommender = make_recommender()

    result = recommender.recommend(
        ticket=make_ticket(),
        classification=make_classification(),
        matches=[make_match(similarity=0.05)],
        candidate_count=1,
    )

    assert result.status == "escalate_for_review"
    assert any("below threshold" in reason
               for reason in result.escalation_reasons)


def test_escalates_when_classifier_needs_review():
    recommender = make_recommender()

    result = recommender.recommend(
        ticket=make_ticket(),
        classification=make_classification(needs_review=True),
        matches=[make_match()],
        candidate_count=1,
    )

    assert result.status == "escalate_for_review"
    assert "Low classification confidence" in result.escalation_reasons


def test_resolution_steps_are_combined_without_duplicates():
    recommender = make_recommender()

    result = recommender.recommend(
        ticket=make_ticket(),
        classification=make_classification(),
        matches=[make_match()],
        candidate_count=1,
    )

    assert len(result.recommended_steps) == len(set(result.recommended_steps))
    assert len(result.recommended_steps) > 0


def test_no_auto_remediation_is_performed():
    recommender = make_recommender()

    result = recommender.recommend(
        ticket=make_ticket(),
        classification=make_classification(),
        matches=[make_match()],
        candidate_count=1,
    )

    assert result.auto_remediation_performed is False


def test_llm_synthesizer_is_used_when_available():
    recommender = ResolutionRecommender(
        kb_entries=[],
        llm_synthesizer=lambda ticket, classification, matches, kb:
            "Evidence-based custom summary",
    )

    result = recommender.recommend(
        ticket=make_ticket(),
        classification=make_classification(),
        matches=[make_match()],
        candidate_count=1,
    )

    assert result.summary == "Evidence-based custom summary"


def test_recommendation_is_limited_to_six_steps():
    long_resolution = "\n".join(
        [f"Step {i}" for i in range(1, 10)]
    )

    recommender = ResolutionRecommender(kb_entries=[])

    result = recommender.recommend(
        ticket=make_ticket(),
        classification=make_classification(),
        matches=[
            make_match(
                resolution=long_resolution,
                kb_ref="None",
            )
        ],
        candidate_count=1,
    )

    assert len(result.recommended_steps) <= 6
