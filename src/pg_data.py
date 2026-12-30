
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pandas as pd
import psycopg
from psycopg.rows import dict_row


DEFAULT_PG_DSN = "postgresql://postgres:postgres@localhost:5432/it_ticket_assistant"


def get_dsn(dsn: str | None = None) -> str:
    return dsn or os.getenv("DATABASE_URL", DEFAULT_PG_DSN)


def _clean_str(value: Any, default: str = "") -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return default
    return str(value)


def _clean_opt_str(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    return text if text else None


def seed_tickets_from_csv(
    csv_path: str | Path = "data/it_tickets_850.csv",
    dsn: str | None = None,
) -> int:
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"Ticket CSV not found: {path}")

    df = pd.read_csv(path)
    rows: list[dict[str, Any]] = []

    for idx, rec in enumerate(df.to_dict(orient="records"), start=1):
        ticket_id = _clean_str(rec.get("ticket_id"), f"TKT-{idx:05d}")
        rows.append(
            {
                "ticket_id": ticket_id,
                "title": _clean_str(rec.get("title"), "Untitled Incident"),
                "description": _clean_str(rec.get("description"), ""),
                "symptoms": _clean_str(rec.get("symptoms"), ""),
                "application": _clean_str(rec.get("application"), "Unknown"),
                "environment": _clean_str(rec.get("environment"), "Unknown"),
                "category": _clean_str(rec.get("category"), "General"),
                "subcategory": _clean_str(rec.get("subcategory"), "General"),
                "priority": _clean_str(rec.get("priority"), "Medium"),
                "status": _clean_str(rec.get("status"), "open"),
                "assignment_group": _clean_str(
                    rec.get("assignment_group"), "unassigned"
                ),
                "incident_cluster_id": _clean_opt_str(
                    rec.get("incident_cluster_id")
                ),
                "is_duplicate_of": _clean_opt_str(rec.get("is_duplicate_of")),
                "resolution_steps": _clean_str(rec.get("resolution_steps"), ""),
                "kb_ref": _clean_opt_str(rec.get("kb_ref")),
            }
        )

    sql = """
    INSERT INTO tickets (
        ticket_id, title, description, symptoms, application, environment,
        category, subcategory, priority, status, assignment_group,
        incident_cluster_id, is_duplicate_of, resolution_steps, kb_ref
    ) VALUES (
        %(ticket_id)s, %(title)s, %(description)s, %(symptoms)s,
        %(application)s, %(environment)s, %(category)s, %(subcategory)s,
        %(priority)s, %(status)s, %(assignment_group)s,
        %(incident_cluster_id)s, %(is_duplicate_of)s,
        %(resolution_steps)s, %(kb_ref)s
    )
    ON CONFLICT (ticket_id) DO UPDATE SET
        title = EXCLUDED.title,
        description = EXCLUDED.description,
        symptoms = EXCLUDED.symptoms,
        application = EXCLUDED.application,
        environment = EXCLUDED.environment,
        category = EXCLUDED.category,
        subcategory = EXCLUDED.subcategory,
        priority = EXCLUDED.priority,
        status = EXCLUDED.status,
        assignment_group = EXCLUDED.assignment_group,
        incident_cluster_id = EXCLUDED.incident_cluster_id,
        is_duplicate_of = EXCLUDED.is_duplicate_of,
        resolution_steps = EXCLUDED.resolution_steps,
        kb_ref = EXCLUDED.kb_ref
    """

    with psycopg.connect(get_dsn(dsn)) as conn:
        with conn.cursor() as cur:
            cur.executemany(sql, rows)
        conn.commit()

    return len(rows)


def seed_kb_from_json(
    kb_path: str | Path = "data/approved_kb.json",
    dsn: str | None = None,
) -> int:
    path = Path(kb_path)
    if not path.exists():
        raise FileNotFoundError(f"KB JSON not found: {path}")

    raw_data = json.loads(path.read_text(encoding="utf-8"))
    entries = raw_data.get("entries", raw_data) if isinstance(raw_data, dict) else raw_data

    if not isinstance(entries, list):
        raise ValueError(
            "Expected approved_kb.json to be a list or contain an 'entries' list."
        )

    rows: list[dict[str, Any]] = []

    for idx, item in enumerate(entries, start=1):
        steps_val = item.get("resolution_steps", "")

        if isinstance(steps_val, list):
            steps_text = "\n".join(
                str(s).strip() for s in steps_val if str(s).strip()
            )
        else:
            steps_text = str(steps_val or "")

        rows.append(
            {
                "kb_id": str(
                    item.get("kb_id") or item.get("id") or f"KB-{idx:03d}"
                ),
                "title": str(item.get("title") or "Untitled Runbook"),
                "application": _clean_opt_str(item.get("application")),
                "environment": _clean_opt_str(item.get("environment")),
                "category": _clean_opt_str(item.get("category")),
                "subcategory": _clean_opt_str(item.get("subcategory")),
                "resolution_steps": steps_text,
            }
        )

    sql = """
    INSERT INTO kb_entries (
        kb_id, title, application, environment, category,
        subcategory, resolution_steps, updated_at
    ) VALUES (
        %(kb_id)s, %(title)s, %(application)s, %(environment)s,
        %(category)s, %(subcategory)s, %(resolution_steps)s,
        CURRENT_TIMESTAMP
    )
    ON CONFLICT (kb_id) DO UPDATE SET
        title = EXCLUDED.title,
        application = EXCLUDED.application,
        environment = EXCLUDED.environment,
        category = EXCLUDED.category,
        subcategory = EXCLUDED.subcategory,
        resolution_steps = EXCLUDED.resolution_steps,
        updated_at = CURRENT_TIMESTAMP
    """

    with psycopg.connect(get_dsn(dsn)) as conn:
        with conn.cursor() as cur:
            cur.executemany(sql, rows)
        conn.commit()

    return len(rows)


def load_tickets_df(dsn: str | None = None) -> pd.DataFrame:
    with psycopg.connect(get_dsn(dsn), row_factory=dict_row) as conn:
        rows = conn.execute(
            "SELECT * FROM tickets ORDER BY ticket_id ASC"
        ).fetchall()

    return pd.DataFrame(rows)


def load_kb_entries(dsn: str | None = None) -> list[dict[str, Any]]:
    with psycopg.connect(get_dsn(dsn), row_factory=dict_row) as conn:
        rows = conn.execute(
            "SELECT * FROM kb_entries ORDER BY kb_id ASC"
        ).fetchall()

    return [dict(r) for r in rows]


if __name__ == "__main__":
    t_count = seed_tickets_from_csv()
    kb_count = seed_kb_from_json()
    print(f"Seeded {t_count} tickets and {kb_count} KB entries into PostgreSQL.")
