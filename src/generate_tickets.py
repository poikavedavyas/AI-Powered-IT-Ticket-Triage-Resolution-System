import json
import os
from datetime import datetime, timedelta
from pathlib import Path
import numpy as np
import pandas as pd


def build_dataset(num_records: int = 850, seed: int = 42) -> tuple[pd.DataFrame, list[dict]]:
    rng = np.random.default_rng(seed)

    # 1. Defined taxonomy & metadata options (FR-01, FR-07)
    taxonomy = {
        "Access & Identity": [
            "SSO / SAML Login Failure",
            "MFA Token / Push Lockout",
            "Role / Permission Provisioning",
            "Service Account Expiry",
        ],
        "Application Failure": [
            "HTTP 502 / 504 Gateway Timeout",
            "Unhandled Exception / Crash Loop",
            "Job Queue / Batch Stuck",
            "UI Rendering / Session Drop",
        ],
        "Configuration & Network": [
            "DNS / Ingress Routing Mismatch",
            "TLS Certificate Expiration",
            "Firewall / Port Block",
            "Environment Variable / Config Drift",
        ],
        "Database & Storage": [
            "Connection Pool Exhaustion",
            "Slow Query / Lock Contention",
            "Replication Lag / Failover",
            "Disk / Volume Capacity Alert",
        ],
    }

    categories = list(taxonomy.keys())
    category_weights = np.array([0.26, 0.30, 0.22, 0.22])

    priorities = ["P1 - Critical", "P2 - High", "P3 - Medium", "P4 - Low"]
    applications = [
        "BillingPortal",
        "OrderEngine",
        "AuthGateway",
        "InventorySync",
        "ReportingHub",
        "CustomerCRM",
    ]
    environments = ["prod", "staging", "uat"]
    statuses = ["Resolved", "In Progress", "Escalated", "Closed"]
    assignment_groups = [
        "IAM & Access Ops",
        "Core App Support",
        "Cloud & Network Infra",
        "Database Reliability",
    ]

    category_to_group = {
        "Access & Identity": "IAM & Access Ops",
        "Application Failure": "Core App Support",
        "Configuration & Network": "Cloud & Network Infra",
        "Database & Storage": "Database Reliability",
    }

    # 2. Incident archetypes (enables realistic duplicate/similar clusters + KB traceability)
    archetypes = [
        {
            "cluster_id": "CL-101",
            "category": "Access & Identity",
            "subcategory": "SSO / SAML Login Failure",
            "priority": "P2 - High",
            "title_tmpl": "SAML assertion signature mismatch on {app} ({env})",
            "desc_tmpl": "Users logging into {app} in {env} receive an invalid SAML response after identity provider key rotation.",
            "symptom_tmpl": "Error SAML_SIG_04; redirect loop on /sso/callback; elevated 401/403 responses.",
            "resolution": "Rotate SP metadata XML with the latest IdP signing certificate in {app} ({env}) and clear stale session cookies.",
            "kb_ref": "KB-ACCESS-014",
            "base_manual_min": 65,
            "base_assist_min": 22,
        },
        {
            "cluster_id": "CL-102",
            "category": "Access & Identity",
            "subcategory": "MFA Token / Push Lockout",
            "priority": "P3 - Medium",
            "title_tmpl": "MFA push prompts delayed or failing for {app} users ({env})",
            "desc_tmpl": "Employees accessing {app} on {env} report missing MFA prompts or clock-skew token rejections.",
            "symptom_tmpl": "OTP validation timeout; NTP drift > 90s on auth node; repeated login retries.",
            "resolution": "Resync NTP time service on affected auth nodes, verify push gateway status, and trigger temporary backup code reset for locked users.",
            "kb_ref": "KB-ACCESS-021",
            "base_manual_min": 45,
            "base_assist_min": 15,
        },
        {
            "cluster_id": "CL-103",
            "category": "Application Failure",
            "subcategory": "HTTP 502 / 504 Gateway Timeout",
            "priority": "P1 - Critical",
            "title_tmpl": "Upstream 504 gateway timeouts on {app} API ({env})",
            "desc_tmpl": "Checkout and API requests to {app} in {env} time out after 30s during peak traffic bursts.",
            "symptom_tmpl": "HTTP 504 at ingress; upstream keepalive reset; p99 latency > 12s.",
            "resolution": "Align ingress proxy read timeout above backend worker timeout, scale {app} replicas in {env}, and inspect slow downstream dependency calls.",
            "kb_ref": "KB-APP-108",
            "base_manual_min": 90,
            "base_assist_min": 30,
        },
        {
            "cluster_id": "CL-104",
            "category": "Application Failure",
            "subcategory": "Job Queue / Batch Stuck",
            "priority": "P2 - High",
            "title_tmpl": "Background worker queue backlog growing in {app} ({env})",
            "desc_tmpl": "Asynchronous processing jobs for {app} ({env}) remain queued with zero consumer progress for 20+ minutes.",
            "symptom_tmpl": "Queue depth > 15,000 messages; consumer heartbeat missed; retry dead-letter count rising.",
            "resolution": "Restart stalled worker consumers on {app} ({env}), inspect poison messages in dead-letter queue, and verify broker connection health.",
            "kb_ref": "KB-APP-119",
            "base_manual_min": 70,
            "base_assist_min": 24,
        },
        {
            "cluster_id": "CL-105",
            "category": "Configuration & Network",
            "subcategory": "TLS Certificate Expiration",
            "priority": "P1 - Critical",
            "title_tmpl": "TLS handshake failure on {app} endpoint ({env})",
            "desc_tmpl": "Clients connecting to {app} in {env} encounter SSL/TLS certificate validation errors.",
            "symptom_tmpl": "SSL_ERROR_EXPIRED_CERT or chain incomplete; curl/TLS handshake exits with code 60.",
            "resolution": "Renew and deploy the leaf + intermediate CA bundle to the {app} load balancer in {env} and verify expiry date via openssl s_client.",
            "kb_ref": "KB-NET-204",
            "base_manual_min": 55,
            "base_assist_min": 16,
        },
        {
            "cluster_id": "CL-106",
            "category": "Configuration & Network",
            "subcategory": "DNS / Ingress Routing Mismatch",
            "priority": "P2 - High",
            "title_tmpl": "Intermittent NXDOMAIN or wrong target route for {app} ({env})",
            "desc_tmpl": "Requests for {app} subdomain in {env} intermittently resolve to outdated IP or fail DNS lookup.",
            "symptom_tmpl": "SERVFAIL/NXDOMAIN on internal resolver; mismatched A/CNAME record; stale edge cache.",
            "resolution": "Update authoritative DNS record for {app} ({env}), check TTL propagation, and purge stale edge/resolver cache entries.",
            "kb_ref": "KB-NET-212",
            "base_manual_min": 60,
            "base_assist_min": 20,
        },
        {
            "cluster_id": "CL-107",
            "category": "Database & Storage",
            "subcategory": "Connection Pool Exhaustion",
            "priority": "P1 - Critical",
            "title_tmpl": "Database connection pool exhausted for {app} ({env})",
            "desc_tmpl": "{app} instances in {env} fail with 'too many clients' or pool acquisition timeouts under load.",
            "symptom_tmpl": "Hikari/DB pool wait > 5s; active connections near max_connections; HTTP 500 on read/write.",
            "resolution": "Terminate idle-in-transaction sessions, tune max pool size and idle timeout for {app} ({env}), and check for unclosed DB connections.",
            "kb_ref": "KB-DB-305",
            "base_manual_min": 75,
            "base_assist_min": 25,
        },
        {
            "cluster_id": "CL-108",
            "category": "Database & Storage",
            "subcategory": "Disk / Volume Capacity Alert",
            "priority": "P2 - High",
            "title_tmpl": "Storage volume above 90% usage on {app} host ({env})",
            "desc_tmpl": "Data or log partition supporting {app} in {env} crossed 90% capacity threshold.",
            "symptom_tmpl": "Filesystem usage > 90%; write stalls or log rotation failures; inode/space warning alert.",
            "resolution": "Archive/rotate oversized logs on {app} ({env}), expand persistent volume capacity, and verify free space and write health.",
            "kb_ref": "KB-DB-318",
            "base_manual_min": 50,
            "base_assist_min": 18,
        },
    ]

    start_date = datetime(2026, 9, 1, 8, 0, 0)
    records = []
    cluster_first_ticket: dict[str, str] = {}

    for i in range(1, num_records + 1):
        ticket_id = f"INC-{100000 + i}"
        arch = archetypes[int(rng.integers(0, len(archetypes)))]

        # 85% follow archetype's natural category/subcategory; 15% add realistic variation
        if rng.random() < 0.85:
            category = arch["category"]
            subcategory = arch["subcategory"]
        else:
            category = str(rng.choice(categories, p=category_weights))
            subcategory = str(rng.choice(taxonomy[category]))

        priority = arch["priority"] if rng.random() < 0.80 else str(rng.choice(priorities))
        app = str(rng.choice(applications))
        env = str(rng.choice(environments, p=[0.65, 0.20, 0.15]))
        status = str(rng.choice(statuses, p=[0.68, 0.12, 0.08, 0.12]))
        group = category_to_group[category]

        title = arch["title_tmpl"].format(app=app, env=env)
        description = arch["desc_tmpl"].format(app=app, env=env)
        symptoms = arch["symptom_tmpl"]
        resolution = arch["resolution"].format(app=app, env=env)

        # Mark subsequent tickets in the same cluster + app + env as potential duplicates
        cluster_key = f"{arch['cluster_id']}:{app}:{env}"
        if cluster_key in cluster_first_ticket and rng.random() < 0.55:
            is_duplicate_of = cluster_first_ticket[cluster_key]
        else:
            is_duplicate_of = None
            cluster_first_ticket.setdefault(cluster_key, ticket_id)

        # Timestamps & MTTR simulation (FR-09)
        created_dt = start_date + timedelta(minutes=int(rng.integers(0, 120 * 24 * 60)))
        rec_delay_min = float(np.clip(rng.normal(4.0, 2.0), 0.5, 15.0))
        recommended_dt = created_dt + timedelta(minutes=rec_delay_min)

        manual_min = max(10.0, float(rng.normal(arch["base_manual_min"], 14.0)))
        assist_min = max(5.0, float(rng.normal(arch["base_assist_min"], 7.0)))

        if status in ("Resolved", "Closed"):
            resolved_dt = created_dt + timedelta(minutes=assist_min)
            resolved_at_str = resolved_dt.isoformat()
        else:
            resolved_at_str = None

        records.append(
            {
                "ticket_id": ticket_id,
                "created_at": created_dt.isoformat(),
                "recommended_at": recommended_dt.isoformat(),
                "resolved_at": resolved_at_str,
                "application": app,
                "environment": env,
                "category": category,
                "subcategory": subcategory,
                "priority": priority,
                "status": status,
                "assignment_group": group,
                "title": title,
                "description": description,
                "symptoms": symptoms,
                "resolution_steps": resolution,
                "kb_ref": arch["kb_ref"],
                "incident_cluster_id": arch["cluster_id"],
                "is_duplicate_of": is_duplicate_of,
                "manual_baseline_minutes": round(manual_min, 1),
                "assistant_assisted_minutes": round(assist_min, 1),
                "is_synthetic": True,
                "label_source": "synthetic_archetype_generator_v1",
            }
        )

    df = pd.DataFrame(records)

    # 3. Build matching approved knowledge base entries (FR-03, FR-04)
    kb_docs = [
        {
            "kb_id": a["kb_ref"],
            "title": a["subcategory"],
            "category": a["category"],
            "symptoms_summary": a["symptom_tmpl"],
            "approved_resolution_template": a["resolution"],
            "source_type": "approved_runbook_synthetic",
        }
        for a in archetypes
    ]
    return df, kb_docs


def main() -> None:
    out_dir = Path("data")
    out_dir.mkdir(parents=True, exist_ok=True)

    df, kb_docs = build_dataset(num_records=850, seed=42)

    csv_path = out_dir / "it_tickets_850.csv"
    jsonl_path = out_dir / "it_tickets_850.jsonl"
    kb_path = out_dir / "approved_kb.json"

    df.to_csv(csv_path, index=False)
    df.to_json(jsonl_path, orient="records", lines=True)
    with open(kb_path, "w", encoding="utf-8") as f:
        json.dump(kb_docs, f, indent=2)

    resolved_df = df[df["status"].isin(["Resolved", "Closed"])]
    print(f"Generated {len(df)} tickets -> {csv_path} & {jsonl_path}")
    print(f"Generated {len(kb_docs)} KB articles -> {kb_path}")
    print("\nCategory distribution:")
    print(df["category"].value_counts())
    print("\nPriority distribution:")
    print(df["priority"].value_counts())
    print(
        f"\nSample MTTR (Resolved/Closed, n={len(resolved_df)}): "
        f"Manual Baseline = {resolved_df['manual_baseline_minutes'].mean():.1f} min | "
        f"With Assistant = {resolved_df['assistant_assisted_minutes'].mean():.1f} min"
    )


if __name__ == "__main__":
    main()