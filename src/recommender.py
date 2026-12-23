from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, Callable

from src.classifier import TriageClassificationResult
from src.retriever import SimilarTicketMatch


@dataclass
class EvidenceItem:
    source_id: str
    source_type: str  # "kb" | "ticket"
    title: str
    score: float
    excerpt: str
    reason: str


@dataclass
class ResolutionRecommendation:
    ticket_id: str | None
    status: str  # "recommended" | "escalate_for_review"
    summary: str
    recommended_steps: list[str]
    evidence: list[EvidenceItem] = field(default_factory=list)
    escalation_reasons: list[str] = field(default_factory=list)
    suggested_next_action: str = ""
    auto_remediation_performed: bool = False


class ResolutionRecommender:
    def __init__(
        self,
        kb_entries: list[dict[str, Any]],
        min_match_similarity: float = 0.15,
        llm_synthesizer: Callable[[dict[str, Any], TriageClassificationResult, list[SimilarTicketMatch], list[dict[str, Any]]], str] | None = None,
    ) -> None:
        self.kb_entries = kb_entries
        self.min_match_similarity = min_match_similarity
        self.llm_synthesizer = llm_synthesizer

    @classmethod
    def from_kb_file(
        cls,
        kb_path: str | Path = "data/approved_kb.json",
        min_match_similarity: float = 0.15,
        llm_synthesizer: Callable[..., str] | None = None,
    ) -> "ResolutionRecommender":
        path = Path(kb_path)
        if not path.exists():
            raise FileNotFoundError(f"{path} not found. Run `python src/generate_tickets.py` first.")
        with path.open("r", encoding="utf-8") as f:
            entries = json.load(f)
        if not isinstance(entries, list):
            raise ValueError(f"Expected a JSON list in {path}.")
        return cls(
            kb_entries=entries,
            min_match_similarity=min_match_similarity,
            llm_synthesizer=llm_synthesizer,
        )

    @staticmethod
    def _clean_excerpt(text: str, max_len: int = 180) -> str:
        compact = " ".join(str(text or "").split())
        if len(compact) <= max_len:
            return compact
        return compact[: max_len - 3].rstrip() + "..."

    def _select_kb_entries(
        self,
        ticket: dict[str, Any],
        classification: TriageClassificationResult,
        matches: list[SimilarTicketMatch],
    ) -> list[dict[str, Any]]:
        matched_kb_ids = {m.kb_ref for m in matches if m.kb_ref and m.kb_ref != "None"}
        pred_cat = classification.category.label
        pred_sub = classification.subcategory.label
        app = str(ticket.get("application") or "")

        scored_kb: list[tuple[int, dict[str, Any]]] = []
        for entry in self.kb_entries:
            kb_id = str(entry.get("kb_id") or "")
            score = 0
            if kb_id in matched_kb_ids:
                score += 4
            if entry.get("category") == pred_cat:
                score += 2
            if entry.get("subcategory") == pred_sub:
                score += 2
            apps = entry.get("applicable_apps") or []
            if app and app in apps:
                score += 1
            if score > 0:
                scored_kb.append((score, entry))

        scored_kb.sort(key=lambda item: item[0], reverse=True)
        return [entry for _, entry in scored_kb[:2]]

    @staticmethod
    def _split_steps(raw_steps: str) -> list[str]:
        if not raw_steps:
            return []
        # Split common step delimiters like "1. ... 2. ..." or semicolons/newlines
        parts = [p.strip(" ;-\n\t") for p in raw_steps.replace(";", "\n").splitlines() if p.strip()]
        if len(parts) == 1 and " 2. " in parts[0]:
            chunks = parts[0].split(" 2. ")
            first = chunks[0].strip()
            rest = [f"2. {c.strip()}" for c in chunks[1:] if c.strip()]
            parts = [first] + rest
        return parts

    def recommend(
        self,
        ticket: dict[str, Any],
        classification: TriageClassificationResult,
        matches: list[SimilarTicketMatch],
        candidate_count: int = 0,
    ) -> ResolutionRecommendation:
        escalation_reasons: list[str] = []

        # 1. Propagate classifier uncertainty / fallback signals
        if classification.needs_human_review:
            escalation_reasons.extend(classification.fallback_reasons)

        # 2. Check retrieval evidence strength & consistency
        top_matches = matches[:3]
        if candidate_count == 0 or len(top_matches) == 0:
            escalation_reasons.append("No historical tickets matched the active metadata filters.")
        else:
            best_sim = top_matches[0].similarity_score
            if best_sim < self.min_match_similarity:
                escalation_reasons.append(
                    f"Top historical similarity ({best_sim:.2f}) is below threshold ({self.min_match_similarity:.2f})."
                )

            match_categories = {m.category for m in top_matches if m.category}
            if len(match_categories) > 1 and classification.category.label not in match_categories:
                escalation_reasons.append(
                    f"Top retrieved tickets span conflicting categories ({sorted(match_categories)}) "
                    f"and diverge from predicted category ({classification.category.label})."
                )

        selected_kb = self._select_kb_entries(ticket, classification, top_matches)

        # 3. Build evidence items (KB + similar historical tickets) with citations, excerpts & reasons
        evidence: list[EvidenceItem] = []
        steps: list[str] = []

        for kb in selected_kb:
            kb_id = str(kb.get("kb_id") or "KB-UNKNOWN")
            kb_title = str(kb.get("title") or "Approved Runbook")
            kb_res = str(kb.get("resolution_steps") or "")
            evidence.append(
                EvidenceItem(
                    source_id=kb_id,
                    source_type="kb",
                    title=kb_title,
                    score=1.0,
                    excerpt=self._clean_excerpt(kb_res),
                    reason=(
                        f"Matches triage ({classification.category.label} / {classification.subcategory.label}) "
                        f"or is referenced by similar historical tickets."
                    ),
                )
            )
            for step in self._split_steps(kb_res):
                if step not in steps:
                    steps.append(step)

        for m in top_matches:
            dup_info = f", duplicate of {m.is_duplicate_of}" if m.is_duplicate_of else ""
            evidence.append(
                EvidenceItem(
                    source_id=m.ticket_id,
                    source_type="ticket",
                    title=m.title,
                    score=m.similarity_score,
                    excerpt=self._clean_excerpt(f"Symptoms: {m.symptoms} | Resolution: {m.resolution_steps}"),
                    reason=(
                        f"Similarity {m.similarity_score:.2f} in cluster {m.incident_cluster_id}{dup_info} "
                        f"({m.application}, {m.environment}, {m.category})."
                    ),
                )
            )
            for step in self._split_steps(m.resolution_steps):
                if step not in steps:
                    steps.append(step)

        if not steps:
            steps = [
                "Verify affected service health, recent deployments, and error logs in the target environment.",
                "Escalate to the owning service team with collected symptoms and timestamps.",
            ]

        # Optional LLM synthesis hook (kept strictly grounded to retrieved evidence)
        llm_summary: str | None = None
        if self.llm_synthesizer is not None and len(evidence) > 0:
            llm_summary = self.llm_synthesizer(ticket, classification, top_matches, selected_kb)

        needs_escalation = len(escalation_reasons) > 0
        status = "escalate_for_review" if needs_escalation else "recommended"

        app = ticket.get("application", "unknown service")
        env = ticket.get("environment", "unknown env")

        if needs_escalation:
            summary = (
                llm_summary
                or f"Draft guidance gathered for {app} ({env}), but analyst review/escalation is required "
                f"before acting due to {len(escalation_reasons)} uncertainty/evidence check(s)."
            )
            next_action = (
                "Escalate to human analyst: review cited tickets/KB runbooks, confirm root cause and priority, "
                "and execute approved steps manually (no auto-remediation)."
            )
        else:
            summary = (
                llm_summary
                or f"Grounded resolution path prepared for {app} ({env}) under "
                f"{classification.category.label} / {classification.subcategory.label} ({classification.priority.label}) "
                f"using {len(evidence)} cited source(s)."
            )
            next_action = (
                "Analyst review: validate the cited steps against live telemetry/runbook preconditions "
                "and apply manually in the ITSM workflow (no auto-remediation)."
            )

        return ResolutionRecommendation(
            ticket_id=ticket.get("ticket_id"),
            status=status,
            summary=summary,
            recommended_steps=steps[:6],
            evidence=evidence,
            escalation_reasons=escalation_reasons,
            suggested_next_action=next_action,
            auto_remediation_performed=False,
        )

    @classmethod
    def from_entries(cls, entries: list[dict[str, Any]]) -> "ResolutionRecommender":
        return cls(entries)

def main() -> None:
    from src.classifier import TicketClassifier
    from src.retriever import RetrievalFilters, TicketRetriever
    import pandas as pd

    data_path = Path("data/it_tickets_850.csv")
    kb_path = Path("data/approved_kb.json")
    if not data_path.exists() or not kb_path.exists():
        raise FileNotFoundError("Missing dataset or KB file. Run `python src/generate_tickets.py` first.")

    df = pd.read_csv(data_path)
    clf = TicketClassifier()
    clf.fit(df)
    retriever = TicketRetriever(df)
    recommender = ResolutionRecommender.from_kb_file(kb_path)

    sample_ticket = {
        "ticket_id": "INC-DEMO-001",
        "title": "Upstream 504 gateway timeouts on OrderEngine API (prod)",
        "description": "OrderEngine requests in prod time out after 30s during peak load.",
        "symptoms": "HTTP 504 at ingress; upstream keepalive reset; p99 latency > 12s.",
        "application": "OrderEngine",
        "environment": "prod",
    }

    triage = clf.predict_ticket(sample_ticket)
    retrieval_out = retriever.search(
        sample_ticket,
        top_k=3,
        filters=RetrievalFilters(application="OrderEngine", environment="prod"),
    )
    rec = recommender.recommend(
        ticket=sample_ticket,
        classification=triage,
        matches=retrieval_out["matches"],
        candidate_count=retrieval_out["candidate_count"],
    )

    print(f"Status: {rec.status} | Auto-remediation performed: {rec.auto_remediation_performed}")
    print(f"Summary: {rec.summary}")
    if rec.escalation_reasons:
        print("Escalation / Uncertainty reasons:")
        for r in rec.escalation_reasons:
            print(f"  - {r}")
    print("Recommended steps:")
    for idx, step in enumerate(rec.recommended_steps, start=1):
        print(f"  {idx}. {step}")
    print("Evidence items:")
    for ev in rec.evidence:
        print(f"  - [{ev.source_type.upper()} {ev.source_id}] (score={ev.score}) {ev.title}")
        print(f"    Excerpt: {ev.excerpt}")
        print(f"    Reason: {ev.reason}")


if __name__ == "__main__":
    main()