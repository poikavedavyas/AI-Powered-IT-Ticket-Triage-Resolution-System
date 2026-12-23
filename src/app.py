from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from src.audit_mttr import AuditAndMttrTracker, VALID_FEEDBACK_LABELS
from src.classifier import TicketClassifier
from src.recommender import ResolutionRecommender
from src.retriever import RetrievalFilters, TicketRetriever


@st.cache_resource
def load_pipeline_components() -> tuple[pd.DataFrame, TicketClassifier, TicketRetriever, ResolutionRecommender]:
    data_path = Path("data/it_tickets_850.csv")
    kb_path = Path("data/approved_kb.json")
    if not data_path.exists() or not kb_path.exists():
        raise FileNotFoundError("Missing data/it_tickets_850.csv or data/approved_kb.json. Run `python src/generate_tickets.py` first.")

    df = pd.read_csv(data_path)
    clf = TicketClassifier()
    clf.fit(df)
    retriever = TicketRetriever(df)
    recommender = ResolutionRecommender.from_kb_file(kb_path)
    return df, clf, retriever, recommender


def run_parallel_triage_and_retrieval(
    ticket: dict[str, Any],
    filters: RetrievalFilters,
    top_k: int,
    clf: TicketClassifier,
    retriever: TicketRetriever,
) -> tuple[Any, dict[str, Any]]:
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_triage = pool.submit(clf.predict_ticket, ticket)
        fut_retrieval = pool.submit(retriever.search, ticket, top_k, filters, ticket.get("ticket_id"))
        return fut_triage.result(), fut_retrieval.result()


def main() -> None:
    st.set_page_config(page_title="IT Incident Triage & Resolution Assistant", layout="wide")
    st.title("IT Incident Triage & Resolution Assistant (MVP — Phase 5)")

    df, clf, retriever, recommender = load_pipeline_components()
    tracker = AuditAndMttrTracker(log_path="data/audit_log.jsonl", default_manual_baseline_minutes=45.0)

    # Sidebar: Metadata filters & benchmark/baseline controls
    st.sidebar.header("Metadata Filters & Controls")
    apps = ["All"] + sorted(df["application"].dropna().unique().tolist())
    envs = ["All"] + sorted(df["environment"].dropna().unique().tolist())
    cats = ["All"] + sorted(df["category"].dropna().unique().tolist())
    statuses = ["All"] + sorted(df["status"].dropna().unique().tolist())
    groups = ["All"] + sorted(df["assignment_group"].dropna().unique().tolist())

    sel_app = st.sidebar.selectbox("Application", apps, index=apps.index("OrderEngine") if "OrderEngine" in apps else 0)
    sel_env = st.sidebar.selectbox("Environment", envs, index=envs.index("prod") if "prod" in envs else 0)
    sel_cat = st.sidebar.selectbox("Category", cats, index=0)
    sel_status = st.sidebar.selectbox("Status", statuses, index=0)
    sel_group = st.sidebar.selectbox("Assignment Group", groups, index=0)
    start_date_str = st.sidebar.text_input("Start Date (YYYY-MM-DD, optional)", value="")
    end_date_str = st.sidebar.text_input("End Date (YYYY-MM-DD, optional)", value="")
    top_k = st.sidebar.slider("Top-K Similar Tickets", min_value=1, max_value=10, value=3)
    manual_baseline = st.sidebar.number_input("Manual Baseline MTTR (min)", min_value=5.0, max_value=480.0, value=45.0, step=5.0)

    # Ticket input form
    st.subheader("1. Incoming Incident Ticket")
    col_a, col_b, col_c = st.columns(3)
    with col_a:
        ticket_id = st.text_input("Ticket ID", value="INC-DEMO-001")
    with col_b:
        ticket_app = st.text_input("Ticket Application", value="OrderEngine" if sel_app == "All" else sel_app)
    with col_c:
        ticket_env = st.text_input("Ticket Environment", value="prod" if sel_env == "All" else sel_env)

    title = st.text_input("Title", value="Upstream 504 gateway timeouts on OrderEngine API (prod)")
    symptoms = st.text_input("Symptoms", value="HTTP 504 at ingress; upstream keepalive reset; p99 latency > 12s.")
    description = st.text_area("Description", value="OrderEngine requests in prod time out after 30s during peak load.", height=80)

    if st.button("Run Triage, Retrieval & Recommendation", type="primary"):
        ticket_payload = {
            "ticket_id": ticket_id.strip() or "INC-NEW",
            "title": title.strip(),
            "symptoms": symptoms.strip(),
            "description": description.strip(),
            "application": ticket_app.strip(),
            "environment": ticket_env.strip(),
        }
        active_filters = RetrievalFilters(
            application=sel_app,
            category=sel_cat,
            environment=sel_env,
            status=sel_status,
            assignment_group=sel_group,
            start_date=start_date_str.strip() or None,
            end_date=end_date_str.strip() or None,
        )

        triage, retrieval_out = run_parallel_triage_and_retrieval(
            ticket=ticket_payload,
            filters=active_filters,
            top_k=top_k,
            clf=clf,
            retriever=retriever,
        )
        rec = recommender.recommend(
            ticket=ticket_payload,
            classification=triage,
            matches=retrieval_out["matches"],
            candidate_count=retrieval_out["candidate_count"],
        )
        audit_ev = tracker.log_recommendation(
            ticket=ticket_payload,
            classification=triage,
            matches=retrieval_out["matches"],
            recommendation=rec,
            analyst_id="streamlit_analyst",
            manual_baseline_minutes=manual_baseline,
        )

        st.session_state["last_run"] = {
            "ticket": ticket_payload,
            "triage": triage,
            "retrieval": retrieval_out,
            "rec": rec,
            "audit_event_id": audit_ev.event_id,
        }

    if "last_run" in st.session_state:
        last = st.session_state["last_run"]
        triage = last["triage"]
        retrieval_out = last["retrieval"]
        rec = last["rec"]
        audit_event_id = last["audit_event_id"]

        st.divider()
        st.subheader("2. Triage Classification & Similar Tickets")
        c1, c2 = st.columns(2)

        with c1:
            st.markdown("**Classifier Predictions**")
            st.write(f"- **Category:** `{triage.category.label}` (conf: `{triage.category.confidence:.2f}`, margin: `{triage.category.margin:.2f}`)")
            st.write(f"- **Subcategory:** `{triage.subcategory.label}` (conf: `{triage.subcategory.confidence:.2f}`, margin: `{triage.subcategory.margin:.2f}`)")
            st.write(f"- **Priority:** `{triage.priority.label}` (conf: `{triage.priority.confidence:.2f}`, margin: `{triage.priority.margin:.2f}`)")
            st.write(f"- **Needs Human Review:** `{triage.needs_human_review}`")
            if triage.fallback_reasons:
                for reason in triage.fallback_reasons:
                    st.warning(reason)

        with c2:
            st.markdown(f"**Similar Historical Tickets** (searched `{retrieval_out['candidate_count']}` candidates in `{retrieval_out['latency_ms']} ms`)")
            if not retrieval_out["matches"]:
                st.info("No matching historical tickets under current filters.")
            for m in retrieval_out["matches"]:
                dup_tag = f" | dup of `{m.is_duplicate_of}`" if m.is_duplicate_of else ""
                st.write(f"- **`{m.ticket_id}`** (score `{m.similarity_score:.4f}`, cluster `{m.incident_cluster_id}`{dup_tag}): {m.title}")

        st.divider()
        st.subheader("3. Evidence-Backed Resolution Recommendation")
        st.write(f"**Status:** `{rec.status}` | **Auto-Remediation Performed:** `{rec.auto_remediation_performed}` | **Audit ID:** `{audit_event_id}`")
        st.write(rec.summary)
        if rec.escalation_reasons:
            st.error("Escalation / Uncertainty Reasons: " + " ; ".join(rec.escalation_reasons))
        st.info(f"Suggested Next Action: {rec.suggested_next_action}")

        st.markdown("**Recommended Steps**")
        for idx, step in enumerate(rec.recommended_steps, start=1):
            st.write(f"{idx}. {step}")

        st.markdown("**Cited Evidence**")
        for ev in rec.evidence:
            with st.expander(f"[{ev.source_type.upper()} {ev.source_id}] (score={ev.score}) — {ev.title}"):
                st.write(f"**Excerpt:** {ev.excerpt}")
                st.write(f"**Reason:** {ev.reason}")

        st.divider()
        st.subheader("4. Analyst Feedback & Resolution Time")
        with st.form("feedback_form"):
            fb_label = st.selectbox("Feedback Decision", list(VALID_FEEDBACK_LABELS), index=0)
            analyst_name = st.text_input("Analyst ID", value="analyst_1")
            assisted_mins = st.number_input("Assisted Resolution Time (minutes)", min_value=1.0, max_value=480.0, value=18.0, step=1.0)
            notes = st.text_input("Reviewer Notes", value="")
            submitted = st.form_submit_button("Save Feedback & Update Audit Trail")
            if submitted:
                tracker.record_feedback(
                    event_id=audit_event_id,
                    feedback_label=fb_label,
                    analyst_id=analyst_name.strip() or "analyst_1",
                    reviewer_notes=notes,
                    assisted_resolution_minutes=assisted_mins,
                )
                st.success(f"Saved feedback `{fb_label}` for audit event `{audit_event_id}`.")

    st.divider()
    st.subheader("5. MTTR Metrics & Recent Audit Trail")
    summary = tracker.compute_mttr_summary()
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Total Logged Runs", summary.total_events)
    m2.metric("Avg Manual Baseline", f"{summary.avg_manual_baseline_minutes:.1f} min")
    m3.metric("Avg Assisted MTTR", f"{summary.avg_assisted_minutes:.1f} min")
    m4.metric("MTTR Reduction", f"{summary.mttr_reduction_pct:.1f}%", delta=f"-{summary.avg_time_saved_minutes:.1f} min")

    st.write("Feedback Breakdown:", summary.feedback_counts)
    events = tracker.load_events()
    if events:
        recent_df = pd.DataFrame([e.to_dict() for e in reversed(events[-15:])])
        st.dataframe(recent_df, use_container_width=True)


if __name__ == "__main__":
    main()