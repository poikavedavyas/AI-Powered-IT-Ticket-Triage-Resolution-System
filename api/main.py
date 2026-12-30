
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from src.audit_mttr import (
    AuditAndMttrTracker,
    VALID_FEEDBACK_LABELS,
    VALID_TICKET_STATUSES,
)
from src.auth import (
    CurrentUser,
    TokenResponse,
    create_access_token,
    create_user,
    ensure_users_table,
    get_current_user,
    get_user_by_email,
    require_roles,
    verify_password,
)
from src.classifier import TicketClassifier
from src.pg_data import load_kb_entries, load_tickets_df
from src.recommender import ResolutionRecommender
from src.retriever import RetrievalFilters, TicketRetriever


class LoginRequest(BaseModel):
    email: str
    password: str


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    full_name: str = Field(..., min_length=1, max_length=120)
    password: str = Field(..., min_length=8, max_length=256)


class TriageRecommendRequest(BaseModel):
    ticket_id: str = Field(default="INC-API-001", min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=500)
    description: str = Field(default="", max_length=5000)
    symptoms: str = Field(default="", max_length=2000)
    application: str = Field(default="All", max_length=128)
    environment: str = Field(default="All", max_length=64)
    category: str = Field(default="All", max_length=128)
    status_filter: str = Field(default="All", max_length=64)
    assignment_group: str = Field(default="All", max_length=128)
    top_k: int = Field(default=3, ge=1, le=10)
    manual_baseline_minutes: float = Field(default=45.0, ge=1.0, le=600.0)


class FeedbackRequest(BaseModel):
    event_id: str = Field(..., min_length=1, max_length=64)
    feedback_label: str
    reviewer_notes: str = Field(default="", max_length=2000)


class TicketStatusRequest(BaseModel):
    status: str = Field(..., min_length=1, max_length=64)


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_users_table()

    df = load_tickets_df()
    kb_entries = load_kb_entries()

    if df.empty or not kb_entries:
        raise RuntimeError(
            "PostgreSQL tables 'tickets' and 'kb_entries' are empty. "
            "Run `python -m src.pg_data` first."
        )

    clf = TicketClassifier()
    clf.fit(df)

    retriever = TicketRetriever(df)
    recommender = ResolutionRecommender(kb_entries=kb_entries)
    tracker = AuditAndMttrTracker(
        default_manual_baseline_minutes=45.0
    )

    pool = ThreadPoolExecutor(max_workers=4)

    app.state.clf = clf
    app.state.retriever = retriever
    app.state.recommender = recommender
    app.state.tracker = tracker
    app.state.pool = pool

    try:
        yield
    finally:
        pool.shutdown(wait=False)


app = FastAPI(
    title="IT Incident Triage & Resolution API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post(
    "/auth/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(payload: RegisterRequest) -> TokenResponse:
    email = payload.email.strip().lower()

    if get_user_by_email(email):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = create_user(
        email=email,
        full_name=payload.full_name,
        password=payload.password,
        role="analyst",
    )

    token = create_access_token(user)
    return TokenResponse(access_token=token)


@app.post("/auth/login", response_model=TokenResponse)
def login(payload: LoginRequest) -> TokenResponse:
    user = get_user_by_email(payload.email)

    if (
        not user
        or not user["is_active"]
        or not verify_password(payload.password, user["password_hash"])
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    token = create_access_token(user)
    return TokenResponse(access_token=token)


@app.get("/auth/me")
def me(
    current_user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    return current_user.model_dump()


@app.post("/triage-and-recommend")
def triage_and_recommend(
    req: TriageRecommendRequest,
    current_user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:

    ticket = {
        "ticket_id": req.ticket_id,
        "title": req.title,
        "description": req.description,
        "symptoms": req.symptoms,
        "application": req.application,
        "environment": req.environment,
    }

    filters = RetrievalFilters(
        application=req.application,
        category=req.category,
        environment=req.environment,
        status=req.status_filter,
        assignment_group=req.assignment_group,
        resolved_only=True,
    )

    pool: ThreadPoolExecutor = app.state.pool

    fut_triage = pool.submit(
        app.state.clf.predict_ticket,
        ticket,
    )

    fut_retrieval = pool.submit(
        app.state.retriever.search,
        ticket,
        req.top_k,
        filters,
        req.ticket_id,
    )

    triage = fut_triage.result()
    retrieval_out = fut_retrieval.result()

    # Store the classifier's predicted labels with the incoming ticket.
    ticket["category"] = triage.category.label
    ticket["subcategory"] = triage.subcategory.label
    ticket["priority"] = triage.priority.label

    rec = app.state.recommender.recommend(
        ticket=ticket,
        classification=triage,
        matches=retrieval_out["matches"],
        candidate_count=retrieval_out["candidate_count"],
    )

    audit_event = app.state.tracker.log_recommendation(
        ticket=ticket,
        classification=triage,
        matches=retrieval_out["matches"],
        recommendation=rec,
        analyst_id=current_user.user_id,
        manual_baseline_minutes=req.manual_baseline_minutes,
    )

    return {
        "ticket_id": ticket["ticket_id"],
        "audit_event_id": audit_event.event_id,
        "classification": (
            asdict(triage)
            if hasattr(triage, "__dataclass_fields__")
            else triage
        ),
        "matches": [
            asdict(match)
            if hasattr(match, "__dataclass_fields__")
            else match
            for match in retrieval_out["matches"]
        ],
        "candidate_count": retrieval_out["candidate_count"],
        "latency_ms": retrieval_out["latency_ms"],
        "recommendation": (
            asdict(rec)
            if hasattr(rec, "__dataclass_fields__")
            else rec
        ),
        
    }


@app.post("/feedback")
def submit_feedback(
    req: FeedbackRequest,
    current_user: CurrentUser = Depends(
        require_roles("analyst", "lead", "admin")
    ),
) -> dict[str, Any]:

    if req.feedback_label not in VALID_FEEDBACK_LABELS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Invalid feedback_label. "
                f"Expected one of {VALID_FEEDBACK_LABELS}."
            ),
        )

    try:
        updated = app.state.tracker.record_feedback(
            event_id=req.event_id,
            feedback_label=req.feedback_label,
            analyst_id=current_user.user_id,
            reviewer_notes=req.reviewer_notes,
        )

    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    return {"event": updated.to_dict()}


@app.patch("/tickets/{ticket_id}/status")
def update_ticket_status(
    ticket_id: str,
    req: TicketStatusRequest,
    current_user: CurrentUser = Depends(
        require_roles("analyst", "lead", "admin")
    ),
) -> dict[str, Any]:

    if req.status not in VALID_TICKET_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Invalid status. "
                f"Expected one of {VALID_TICKET_STATUSES}."
            ),
        )

    try:
        updated_ticket = app.state.tracker.update_ticket_status(
            ticket_id=ticket_id,
            new_status=req.status,
            analyst_id=current_user.user_id,
        )

    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return {"ticket": updated_ticket}


@app.get("/mttr")
def get_mttr_summary(
    current_user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:

    summary = app.state.tracker.compute_mttr_summary()

    return {
        "requested_by": current_user.user_id,
        "summary": asdict(summary),
    }
