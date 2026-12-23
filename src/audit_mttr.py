from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any


VALID_FEEDBACK_LABELS = ("Useful", "Incorrect", "Unresolved")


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
    avg_manual_baseline_minutes: float = 0.0
    avg_assisted_minutes: float = 0.0
    avg_time_saved_minutes: float = 0.0
    mttr_reduction_pct: float = 0.0


class AuditAndMttrTracker:
    def __init__(
        self,
        log_path: str | Path = "data/audit_log.jsonl",
        default_manual_baseline_minutes: float = 45.0,
    ) -> None:
        self.log_path = Path(log_path)
        self.default_manual_baseline_minutes = float(default_manual_baseline_minutes)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.log_path.exists():
            self.log_path.touch()

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    def load_events(self) -> list[AuditEvent]:
        events: list[AuditEvent] = []
        if not self.log_path.exists():
            return events
        with self.log_path.open("r", encoding="utf-8") as f:
            for line in f:
                raw = line.strip()
                if not raw:
                    continue
                payload = json.loads(raw)
                events.append(AuditEvent(**payload))
        return events

    def _write_events(self, events: list[AuditEvent]) -> None:
        with self.log_path.open("w", encoding="utf-8") as f:
            for ev in events:
                f.write(json.dumps(ev.to_dict(), ensure_ascii=False) + "\n")

    def log_recommendation(
        self,
        ticket: dict[str, Any],
        classification: Any,
        matches: list[Any],
        recommendation: Any,
        analyst_id: str | None = None,
        manual_baseline_minutes: float | None = None,
    ) -> AuditEvent:
        existing = self.load_events()
        seq = len(existing) + 1
        event = AuditEvent(
            event_id=f"AUD-{seq:05d}",
            recorded_at=self._now_iso(),
            ticket_id=str(ticket.get("ticket_id") or f"TKT-{seq:05d}"),
            application=str(ticket.get("application") or "Unknown"),
            environment=str(ticket.get("environment") or "Unknown"),
            predicted_category=str(classification.category.label),
            predicted_subcategory=str(classification.subcategory.label),
            predicted_priority=str(classification.priority.label),
            category_confidence=float(classification.category.confidence),
            category_margin=float(classification.category.margin),
            needs_human_review=bool(classification.needs_human_review),
            recommendation_status=str(recommendation.status),
            auto_remediation_performed=bool(recommendation.auto_remediation_performed),
            top_match_ids=[str(getattr(m, "ticket_id", "")) for m in matches],
            cited_source_ids=[str(getattr(ev, "source_id", "")) for ev in getattr(recommendation, "evidence", [])],
            escalation_reasons=list(getattr(recommendation, "escalation_reasons", [])),
            analyst_id=analyst_id,
            manual_baseline_minutes=(
                float(manual_baseline_minutes)
                if manual_baseline_minutes is not None
                else self.default_manual_baseline_minutes
            ),
        )
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
        return event

    def record_feedback(
        self,
        event_id: str,
        feedback_label: str,
        analyst_id: str = "analyst_1",
        reviewer_notes: str = "",
        assisted_resolution_minutes: float | None = None,
    ) -> AuditEvent:
        if feedback_label not in VALID_FEEDBACK_LABELS:
            raise ValueError(
                f"Invalid feedback_label '{feedback_label}'. Expected one of {VALID_FEEDBACK_LABELS}."
            )

        events = self.load_events()
        updated_event: AuditEvent | None = None
        for ev in events:
            if ev.event_id == event_id:
                ev.feedback_label = feedback_label
                ev.analyst_id = analyst_id
                ev.reviewer_notes = reviewer_notes.strip()
                if assisted_resolution_minutes is not None:
                    ev.assisted_resolution_minutes = float(assisted_resolution_minutes)
                elif ev.assisted_resolution_minutes is None:
                    # Sensible default simulated resolution time when analyst confirms usefulness
                    ev.assisted_resolution_minutes = (
                        round(ev.manual_baseline_minutes * 0.45, 2)
                        if feedback_label == "Useful"
                        else round(ev.manual_baseline_minutes * 0.85, 2)
                    )
                updated_event = ev
                break

        if updated_event is None:
            raise KeyError(f"Audit event '{event_id}' not found in {self.log_path}.")

        self._write_events(events)
        return updated_event

    def compute_mttr_summary(self) -> MttrSummary:
        events = self.load_events()
        feedback_counts = {label: 0 for label in VALID_FEEDBACK_LABELS}
        for ev in events:
            if ev.feedback_label in feedback_counts:
                feedback_counts[ev.feedback_label] += 1

        reviewed = [ev for ev in events if ev.feedback_label is not None]
        escalated = [ev for ev in events if ev.recommendation_status == "escalate_for_review"]

        if not events:
            return MttrSummary(
                total_events=0,
                reviewed_events=0,
                escalated_events=0,
                feedback_counts=feedback_counts,
            )

        avg_baseline = sum(ev.manual_baseline_minutes for ev in events) / len(events)
        timed_events = [
            ev.assisted_resolution_minutes
            for ev in events
            if ev.assisted_resolution_minutes is not None
        ]
        avg_assisted = (sum(timed_events) / len(timed_events)) if timed_events else avg_baseline
        avg_saved = avg_baseline - avg_assisted
        reduction_pct = ((avg_saved / avg_baseline) * 100.0) if avg_baseline > 0 else 0.0

        return MttrSummary(
            total_events=len(events),
            reviewed_events=len(reviewed),
            escalated_events=len(escalated),
            feedback_counts=feedback_counts,
            avg_manual_baseline_minutes=round(avg_baseline, 2),
            avg_assisted_minutes=round(avg_assisted, 2),
            avg_time_saved_minutes=round(avg_saved, 2),
            mttr_reduction_pct=round(reduction_pct, 2),
        )


def main() -> None:
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path as SysPath
    import pandas as pd

    from src.classifier import TicketClassifier
    from src.recommender import ResolutionRecommender
    from src.retriever import RetrievalFilters, TicketRetriever

    data_path = SysPath("data/it_tickets_850.csv")
    kb_path = SysPath("data/approved_kb.json")
    if not data_path.exists() or not kb_path.exists():
        raise FileNotFoundError("Missing dataset or KB file. Run `python src/generate_tickets.py` first.")

    df = pd.read_csv(data_path)
    clf = TicketClassifier()
    clf.fit(df)
    retriever = TicketRetriever(df)
    recommender = ResolutionRecommender.from_kb_file(kb_path)
    tracker = AuditAndMttrTracker(log_path="data/audit_log.jsonl", default_manual_baseline_minutes=45.0)

    sample_ticket = {
        "ticket_id": "INC-DEMO-001",
        "title": "Upstream 504 gateway timeouts on OrderEngine API (prod)",
        "description": "OrderEngine requests in prod time out after 30s during peak load.",
        "symptoms": "HTTP 504 at ingress; upstream keepalive reset; p99 latency > 12s.",
        "application": "OrderEngine",
        "environment": "prod",
    }
    filters = RetrievalFilters(application="OrderEngine", environment="prod")

    # Parallel classification + retrieval execution
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_triage = pool.submit(clf.predict_ticket, sample_ticket)
        fut_retrieval = pool.submit(retriever.search, sample_ticket, 3, filters, None)
        triage = fut_triage.result()
        retrieval_out = fut_retrieval.result()

    rec = recommender.recommend(
        ticket=sample_ticket,
        classification=triage,
        matches=retrieval_out["matches"],
        candidate_count=retrieval_out["candidate_count"],
    )

    logged = tracker.log_recommendation(
        ticket=sample_ticket,
        classification=triage,
        matches=retrieval_out["matches"],
        recommendation=rec,
        analyst_id="analyst_demo",
        manual_baseline_minutes=45.0,
    )
    updated = tracker.record_feedback(
        event_id=logged.event_id,
        feedback_label="Useful",
        analyst_id="analyst_demo",
        reviewer_notes="Step 1 matched ingress keepalive timeout; verified before applying.",
        assisted_resolution_minutes=18.0,
    )
    summary = tracker.compute_mttr_summary()

    print(f"Logged & updated event: {updated.event_id} | Feedback: {updated.feedback_label}")
    print(
        f"MTTR Summary: total={summary.total_events}, reviewed={summary.reviewed_events}, "
        f"escalated={summary.escalated_events}, baseline={summary.avg_manual_baseline_minutes}m, "
        f"assisted={summary.avg_assisted_minutes}m, saved={summary.avg_time_saved_minutes}m "
        f"({summary.mttr_reduction_pct}% reduction)"
    )


if __name__ == "__main__":
    main()