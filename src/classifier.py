from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, classification_report
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline


@dataclass
class PredictionDetail:
    label: str
    confidence: float
    margin: float
    top_candidates: list[dict[str, Any]]


@dataclass
class TriageClassificationResult:
    category: PredictionDetail
    subcategory: PredictionDetail
    priority: PredictionDetail
    needs_human_review: bool
    fallback_reasons: list[str]
    recommended_action: str


class TicketClassifier:
    def __init__(
        self,
        min_category_conf: float = 0.55,
        min_subcategory_conf: float = 0.45,
        min_priority_conf: float = 0.45,
        min_margin: float = 0.12,
    ) -> None:
        self.min_category_conf = min_category_conf
        self.min_subcategory_conf = min_subcategory_conf
        self.min_priority_conf = min_priority_conf
        self.min_margin = min_margin

        self.category_model: Pipeline | None = None
        self.subcategory_model: Pipeline | None = None
        self.priority_model: Pipeline | None = None
        self.is_fitted = False

    @staticmethod
    def _build_text(df: pd.DataFrame) -> pd.Series:
        title = df.get("title", pd.Series("", index=df.index)).fillna("")
        desc = df.get("description", pd.Series("", index=df.index)).fillna("")
        symptoms = df.get("symptoms", pd.Series("", index=df.index)).fillna("")
        app = df.get("application", pd.Series("", index=df.index)).fillna("")
        env = df.get("environment", pd.Series("", index=df.index)).fillna("")
        return (
            "App: "
            + app.astype(str)
            + " | Env: "
            + env.astype(str)
            + " | Title: "
            + title.astype(str)
            + " | Symptoms: "
            + symptoms.astype(str)
            + " | Description: "
            + desc.astype(str)
        )

    @staticmethod
    def _make_pipeline() -> Pipeline:
        return Pipeline(
            [
                (
                    "tfidf",
                    TfidfVectorizer(
                        ngram_range=(1, 2),
                        max_features=8000,
                        sublinear_tf=True,
                    ),
                ),
                (
                    "clf",
                    LogisticRegression(
                        max_iter=1000,
                        class_weight="balanced",
                    ),
                ),
            ]
        )

    def fit(self, df: pd.DataFrame, test_size: float = 0.2, random_state: int = 42) -> dict[str, Any]:
        texts = self._build_text(df)

        # Stratified split on category to keep class balance across train and eval sets
        train_idx, val_idx = train_test_split(
            df.index,
            test_size=test_size,
            random_state=random_state,
            stratify=df["category"],
        )

        x_train, x_val = texts.loc[train_idx], texts.loc[val_idx]
        metrics: dict[str, Any] = {"val_size": len(val_idx), "targets": {}}

        pipelines = {
            "category": ("category_model", df.loc[train_idx, "category"], df.loc[val_idx, "category"]),
            "subcategory": (
                "subcategory_model",
                df.loc[train_idx, "subcategory"],
                df.loc[val_idx, "subcategory"],
            ),
            "priority": ("priority_model", df.loc[train_idx, "priority"], df.loc[val_idx, "priority"]),
        }

        for target_name, (attr_name, y_train, y_val) in pipelines.items():
            pipe = self._make_pipeline()
            pipe.fit(x_train, y_train)
            setattr(self, attr_name, pipe)

            preds = pipe.predict(x_val)
            acc = float(accuracy_score(y_val, preds))
            metrics["targets"][target_name] = {
                "accuracy": round(acc, 4),
                "report": classification_report(y_val, preds, output_dict=True, zero_division=0),
            }

        self.is_fitted = True
        return metrics

    @staticmethod
    def _predict_single_target(pipe: Pipeline, text: str, top_k: int = 3) -> PredictionDetail:
        probs = pipe.predict_proba([text])[0]
        classes = pipe.classes_
        order = np.argsort(probs)[::-1]

        top_candidates = [
            {"label": str(classes[idx]), "score": round(float(probs[idx]), 4)}
            for idx in order[:top_k]
        ]
        best_label = top_candidates[0]["label"]
        best_score = top_candidates[0]["score"]
        second_score = top_candidates[1]["score"] if len(top_candidates) > 1 else 0.0
        margin = round(best_score - second_score, 4)

        return PredictionDetail(
            label=best_label,
            confidence=best_score,
            margin=margin,
            top_candidates=top_candidates,
        )

    def predict_ticket(self, ticket: dict[str, Any]) -> TriageClassificationResult:
        if not self.is_fitted or not (self.category_model and self.subcategory_model and self.priority_model):
            raise RuntimeError("TicketClassifier must be fitted before calling predict_ticket().")

        row_df = pd.DataFrame([ticket])
        text = self._build_text(row_df).iloc[0]

        cat_detail = self._predict_single_target(self.category_model, text)
        sub_detail = self._predict_single_target(self.subcategory_model, text)
        pri_detail = self._predict_single_target(self.priority_model, text)

        reasons: list[str] = []
        raw_text = f"{ticket.get('title', '')} {ticket.get('description', '')} {ticket.get('symptoms', '')}".strip()

        if len(raw_text) < 20:
            reasons.append("Ticket text is very short or missing symptom details.")
        if cat_detail.confidence < self.min_category_conf:
            reasons.append(
                f"Category confidence ({cat_detail.confidence:.2f}) is below threshold ({self.min_category_conf:.2f})."
            )
        if cat_detail.margin < self.min_margin:
            reasons.append(
                f"Top-1 vs Top-2 category margin ({cat_detail.margin:.2f}) is narrow; classes may be ambiguous."
            )
        if sub_detail.confidence < self.min_subcategory_conf:
            reasons.append(
                f"Subcategory confidence ({sub_detail.confidence:.2f}) is below threshold ({self.min_subcategory_conf:.2f})."
            )
        if pri_detail.confidence < self.min_priority_conf:
            reasons.append(
                f"Priority confidence ({pri_detail.confidence:.2f}) is below threshold ({self.min_priority_conf:.2f})."
            )

        needs_human_review = len(reasons) > 0
        if needs_human_review:
            recommended_action = (
                "Flag for analyst review / escalation: request clarifying symptoms or verify "
                "affected service & severity before acting."
            )
        else:
            recommended_action = (
                f"Proceed with suggested triage ({cat_detail.label} / {sub_detail.label}, {pri_detail.label}) "
                "and verify against similar historical tickets."
            )

        return TriageClassificationResult(
            category=cat_detail,
            subcategory=sub_detail,
            priority=pri_detail,
            needs_human_review=needs_human_review,
            fallback_reasons=reasons,
            recommended_action=recommended_action,
        )


def main() -> None:
    data_path = Path("data/it_tickets_850.csv")
    if not data_path.exists():
        raise FileNotFoundError(
            f"{data_path} not found. Run `python src/generate_tickets.py` first."
        )

    df = pd.read_csv(data_path)
    clf = TicketClassifier()
    metrics = clf.fit(df)

    print("Phase 2 Validation Accuracies:")
    for target, info in metrics["targets"].items():
        print(f"  - {target}: {info['accuracy']:.2%}")

    # Test 1: Clear ticket
    clear_ticket = {
        "title": "Database connection pool exhausted for OrderEngine (prod)",
        "description": "OrderEngine instances in prod fail with too many clients under peak load.",
        "symptoms": "DB pool wait > 5s; active connections near max_connections; HTTP 500.",
        "application": "OrderEngine",
        "environment": "prod",
    }
    res_clear = clf.predict_ticket(clear_ticket)
    print("\nSample 1 (Clear ticket):")
    print("  Predicted:", res_clear.category.label, "|", res_clear.subcategory.label, "|", res_clear.priority.label)
    print("  Category conf / margin:", res_clear.category.confidence, "/", res_clear.category.margin)
    print("  Needs human review:", res_clear.needs_human_review)

    # Test 2: Vague / low-information ticket triggering fallback
    vague_ticket = {
        "title": "Something weird happening",
        "description": "Users said it failed.",
        "symptoms": "",
        "application": "BillingPortal",
        "environment": "prod",
    }
    res_vague = clf.predict_ticket(vague_ticket)
    print("\nSample 2 (Ambiguous/vague ticket):")
    print("  Predicted:", res_vague.category.label, "|", res_vague.subcategory.label, "|", res_vague.priority.label)
    print("  Needs human review:", res_vague.needs_human_review)
    print("  Reasons:", res_vague.fallback_reasons)
    print("  Action:", res_vague.recommended_action)


if __name__ == "__main__":
    main()