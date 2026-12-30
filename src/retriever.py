from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import time
from typing import Any

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from src.generate_tickets import build_dataset


@dataclass
class RetrievalFilters:
    application: str | None = None
    category: str | None = None
    environment: str | None = None
    status: str | None = None
    assignment_group: str | None = None
    start_date: str | None = None  # ISO date or datetime string, e.g. "2026-10-01"
    end_date: str | None = None
    resolved_only: bool = False


@dataclass
class SimilarTicketMatch:
    ticket_id: str
    similarity_score: float
    incident_cluster_id: str
    is_duplicate_of: str | None
    application: str
    environment: str
    category: str
    subcategory: str
    priority: str
    status: str
    assignment_group: str
    kb_ref: str
    title: str
    symptoms: str
    resolution_steps: str


class TicketRetriever:
    def __init__(self, df: pd.DataFrame) -> None:
        self.df = df.reset_index(drop=True).copy()
        self.df["_created_dt"] = pd.to_datetime(self.df["created_at"], errors="coerce")
        if "created_at" in self.df.columns:
            self.df["_created_dt"] = pd.to_datetime(self.df["created_at"], errors="coerce")
        else:
            self.df["_created_dt"] = pd.NaT

        corpus = self._build_search_text(self.df)
        self.vectorizer = TfidfVectorizer(
            ngram_range=(1, 2),
            max_features=12000,
            sublinear_tf=True,
        )
        self.tfidf_matrix = self.vectorizer.fit_transform(corpus)

   
    @staticmethod
    def _build_search_text(df: pd.DataFrame) -> pd.Series:
        title = df.get("title", pd.Series("", index=df.index)).fillna("")
        description = df.get("description", pd.Series("", index=df.index)).fillna("")
        symptoms = df.get("symptoms", pd.Series("", index=df.index)).fillna("")

        return (
            title.astype(str)
            + " "
            + symptoms.astype(str)
            + " "
            + description.astype(str)
        )


    def apply_filters(self, filters: RetrievalFilters | None) -> pd.Index:
        mask = pd.Series(True, index=self.df.index)
        if filters is None:
            return self.df.index[mask]

        if filters.application and filters.application != "All":
            mask &= self.df["application"] == filters.application
        if filters.category and filters.category != "All":
            mask &= self.df["category"] == filters.category
        if filters.environment and filters.environment != "All":
            mask &= self.df["environment"] == filters.environment
        if filters.status and filters.status != "All":
            mask &= self.df["status"] == filters.status
        if filters.assignment_group and filters.assignment_group != "All":
            mask &= self.df["assignment_group"] == filters.assignment_group
        if filters.start_date:
            start_dt = pd.to_datetime(filters.start_date, errors="coerce")
            if pd.notna(start_dt):
                mask &= self.df["_created_dt"] >= start_dt
        if filters.end_date:
            end_dt = pd.to_datetime(filters.end_date, errors="coerce")
            if pd.notna(end_dt):
                mask &= self.df["_created_dt"] <= end_dt

        if filters.resolved_only:
            status_values = (
                self.df["status"]
                .fillna("")
                .astype(str)
                .str.strip()
                .str.lower()
            )

            mask &= status_values == "resolved"

        return self.df.index[mask]

    def search(
        self,
        query_ticket: dict[str, Any],
        top_k: int = 5,
        filters: RetrievalFilters | None = None,
        exclude_ticket_id: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()

        candidate_idx = self.apply_filters(filters)
        if exclude_ticket_id:
            candidate_idx = candidate_idx[self.df.loc[candidate_idx, "ticket_id"] != exclude_ticket_id]

        if len(candidate_idx) == 0:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return {
                "matches": [],
                "candidate_count": 0,
                "latency_ms": round(elapsed_ms, 2),
            }

        query_df = pd.DataFrame([query_ticket])
        query_str = self._build_search_text(query_df).iloc[0]
        query_vec = self.vectorizer.transform([query_str])

        sub_matrix = self.tfidf_matrix[candidate_idx]
        scores = cosine_similarity(query_vec, sub_matrix)[0]

        k = min(top_k, len(candidate_idx))
        top_local_positions = np.argsort(scores)[::-1][:k]

        matches: list[SimilarTicketMatch] = []
        for pos in top_local_positions:
            row_idx = candidate_idx[pos]
            row = self.df.loc[row_idx]
            dup_val = row.get("is_duplicate_of")
            dup_str = None if pd.isna(dup_val) or dup_val is None else str(dup_val)

            matches.append(
                SimilarTicketMatch(
                    ticket_id=str(row["ticket_id"]),
                    similarity_score=round(float(scores[pos]), 4),
                    incident_cluster_id=str(row["incident_cluster_id"]),
                    is_duplicate_of=dup_str,
                    application=str(row["application"]),
                    environment=str(row["environment"]),
                    category=str(row["category"]),
                    subcategory=str(row["subcategory"]),
                    priority=str(row["priority"]),
                    status=str(row["status"]),
                    assignment_group=str(row["assignment_group"]),
                    kb_ref=str(row["kb_ref"]),
                    title=str(row["title"]),
                    symptoms=str(row["symptoms"]),
                    resolution_steps=str(row["resolution_steps"]),
                )
            )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "matches": matches,
            "candidate_count": int(len(candidate_idx)),
            "latency_ms": round(elapsed_ms, 2),
        }


def run_scale_benchmark(query_ticket: dict[str, Any], sizes: list[int] | None = None) -> None:
    if sizes is None:
        sizes = [850, 10000, 50000]

    print("\nScaling Latency Benchmark (TF-IDF + Metadata Pre-Filter):")
    for n in sizes:
        t_build_start = time.perf_counter()
        bench_df, _ = build_dataset(num_records=n, seed=42)
        retriever = TicketRetriever(bench_df)
        build_s = time.perf_counter() - t_build_start

        res_all = retriever.search(query_ticket, top_k=5)
        res_filtered = retriever.search(
            query_ticket,
            top_k=5,
            filters=RetrievalFilters(
                application=query_ticket.get("application"),
                environment=query_ticket.get("environment"),
            ),
        )
        print(
            f"  - N={n:<6} | index_build={build_s:.2f}s | "
            f"all_search={res_all['latency_ms']} ms (cands={res_all['candidate_count']}) | "
            f"filtered_search={res_filtered['latency_ms']} ms (cands={res_filtered['candidate_count']})"
        )


def main() -> None:
    data_path = Path("data/it_tickets_850.csv")
    if not data_path.exists():
        raise FileNotFoundError(f"{data_path} not found. Run `python src/generate_tickets.py` first.")

    df = pd.read_csv(data_path)
    retriever = TicketRetriever(df)

    sample_query = {
        "title": "Upstream 504 gateway timeouts on OrderEngine API (prod)",
        "description": "OrderEngine requests in prod time out after 30s during peak load.",
        "symptoms": "HTTP 504 at ingress; upstream keepalive reset; p99 latency > 12s.",
        "application": "OrderEngine",
        "environment": "prod",
    }

    result = retriever.search(
        sample_query,
        top_k=5,
        filters=RetrievalFilters(application="OrderEngine", environment="prod"),
    )
    print(f"Retrieved {len(result['matches'])} matches out of {result['candidate_count']} filtered tickets in {result['latency_ms']} ms:")
    for rank, m in enumerate(result["matches"], start=1):
        dup_note = f" [dup of {m.is_duplicate_of}]" if m.is_duplicate_of else ""
        print(f"  {rank}. {m.ticket_id} (score={m.similarity_score}, cluster={m.incident_cluster_id}{dup_note}) — {m.title}")

    run_scale_benchmark(sample_query, sizes=[850, 10000, 50000])


if __name__ == "__main__":
    main()