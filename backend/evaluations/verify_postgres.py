"""End-to-end API verification against a real PostgreSQL database.

Run with DATABASE_URL pointing at PostgreSQL, for example:
    DATABASE_URL=postgresql+psycopg://postgres:@127.0.0.1:54411/postgres \
        LLM_PROVIDER=none NLI_ENABLED=false python evaluations/verify_postgres.py

The script:
1. asserts SQLAlchemy is connected to PostgreSQL and reports the server version;
2. registers a throwaway account through the real Round 3 auth API (cookie +
   CSRF), then runs the request -> analyze -> findings -> brief -> export ->
   approve -> usage workflow through FastAPI's TestClient;
3. reads the persisted rows back directly through SQLAlchemy.

It never prints the throwaway password or session tokens in the report.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.main import app  # noqa: E402
from app.database import SessionLocal, engine  # noqa: E402
from app import models  # noqa: E402

TEXT = (
    "Build a modern e-commerce website quickly, with product listings and online payment. "
    "Delivery in 15 days. Later we agreed delivery in 30 days."
)
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "results" / "postgres_verification.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="Where to write the JSON report (default: evaluations/results/postgres_verification.json).",
    )
    args = parser.parse_args()

    assert engine.dialect.name == "postgresql", engine.dialect.name
    settings = get_settings()
    with engine.connect() as connection:
        server_version = connection.execute(text("select version()")).scalar_one()

    report: dict[str, object] = {
        "dialect": engine.dialect.name,
        "server": list(engine.dialect.server_version_info or ()),
        "server_version": server_version,
    }

    client = TestClient(app)
    with client:
        health = client.get("/api/health")
        assert health.status_code == 200, health.text
        report["health"] = health.status_code

        # Round 3: every business endpoint requires an authenticated workspace
        # member; register a throwaway owner so the run is repeatable.
        email = f"postgres-verify-{uuid.uuid4().hex[:10]}@example.test"
        registered = client.post(
            "/api/auth/register",
            json={"email": email, "password": "VerifyPass#2026", "name": "Postgres Verify"},
        )
        assert registered.status_code == 200, registered.text
        auth_body = registered.json()
        csrf = auth_body.get("csrf_token") or client.cookies.get(settings.csrf_cookie_name)
        assert csrf, "registration did not return a CSRF token"
        headers = {"X-CSRF-Token": csrf}
        report["auth_register"] = registered.status_code
        report["role"] = auth_body.get("role")
        workspace_id = (auth_body.get("workspace") or {}).get("id")
        report["workspace_id"] = workspace_id
        me = client.get("/api/auth/me")
        assert me.status_code == 200, me.text
        report["auth_me"] = me.status_code

        created = client.post(
            "/api/requests",
            headers=headers,
            json={"title": "Postgres verification", "client_name": "Acme", "raw_text": TEXT},
        )
        assert created.status_code == 201, created.text
        rid = created.json()["id"]
        analysed = client.post(f"/api/requests/{rid}/analyze", headers=headers)
        assert analysed.status_code == 200, analysed.text
        result = analysed.json()
        report["requirements"] = len(result.get("requirements", []))
        report["findings"] = len(result.get("findings", []))
        report["engine"] = result.get("engine")
        report["prompt_version"] = result.get("prompt_version")

        findings = client.get(f"/api/requests/{rid}/findings")
        report["findings_endpoint"] = findings.status_code
        brief = client.get(f"/api/requests/{rid}/brief")
        report["brief_endpoint"] = brief.status_code
        exported = client.get(f"/api/requests/{rid}/export?format=md")
        report["export_md"] = exported.status_code
        approved = client.post(f"/api/requests/{rid}/approve", headers=headers)
        report["approved"] = approved.json().get("approved") if approved.status_code == 200 else approved.status_code
        usage = client.get(f"/api/requests/{rid}/usage")
        report["usage_endpoint"] = usage.status_code
        summary = client.get("/api/usage/summary")
        report["usage_summary_endpoint"] = summary.status_code
        report["usage_summary"] = summary.json() if summary.status_code == 200 else summary.text

        for key in ("findings_endpoint", "brief_endpoint", "export_md", "usage_endpoint", "usage_summary_endpoint"):
            assert report[key] == 200, f"{key} returned {report[key]}"
        assert report["approved"] is True, report["approved"]

    with SessionLocal() as db:
        request_query = db.query(models.Request)
        if workspace_id:
            request_query = request_query.filter(models.Request.workspace_id == workspace_id)
        report["db_requests"] = request_query.count()
        report["db_requirements"] = db.query(models.Requirement).count()
        report["db_findings"] = db.query(models.Finding).count()
        report["db_briefs"] = db.query(models.Brief).count()
        # Round 3 tables written during registration / request creation.
        report["db_users"] = db.query(models.User).count()
        report["db_workspaces"] = db.query(models.Workspace).count()
        report["db_source_messages"] = db.query(models.SourceMessage).count()
        report["db_audit_events"] = db.query(models.AuditEvent).count()
        assert report["db_requests"] >= 1
        assert report["db_workspaces"] >= 1
        assert report["db_audit_events"] >= 1

    report["ok"] = True
    text_report = json.dumps(report, indent=2, default=str)
    print(text_report)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text_report, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
