"""Alembic migration test for the Round 3 revision.

Runs the real ``alembic`` CLI against a temporary SQLite database:

1. upgrade to the Round 2 revision and insert legacy Round 2 rows;
2. upgrade to Round 3 (head): every model table exists and legacy rows survive
   with safe defaults on the new columns;
3. run the real ``init_db`` bootstrap on that database: legacy rows are
   backfilled into the demo workspace, source messages are created and demo
   accounts exist;
4. downgrade back to Round 2 and re-upgrade to head without losing the rows.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROUND2_REVISION = "eea9aefef66b"
# Round 3 head includes the follow-up index/baseline-column revision f4b2a9c7d1e3.
ROUND3_REVISION = "f4b2a9c7d1e3"


def _run(args: list[str], env: dict[str, str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _tables(db_path: Path) -> set[str]:
    con = sqlite3.connect(db_path)
    try:
        return {
            row[0]
            for row in con.execute(
                "select name from sqlite_master where type='table' and name not like 'sqlite_%'"
            )
        }
    finally:
        con.close()


def _columns(db_path: Path, table: str) -> set[str]:
    con = sqlite3.connect(db_path)
    try:
        return {row[1] for row in con.execute(f"pragma table_info({table})")}
    finally:
        con.close()


def _model_tables() -> set[str]:
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    from app import models  # noqa: F401
    from app.database import Base

    return set(Base.metadata.tables.keys())


def test_alembic_upgrade_preserves_round2_data_and_bootstraps_round3(tmp_path):
    db_path = tmp_path / "migration_round3.db"
    env = dict(os.environ)
    env.update(
        {
            "DATABASE_URL": f"sqlite:///{db_path.as_posix()}",
            "SEED_DEMO_ACCOUNTS": "false",
            "LLM_PROVIDER": "none",
            "LLM_API_KEY": "",
            "LLM_BASE_URL": "",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    for key in ("OPENAI_API_KEY", "XAI_API_KEY", "GEMINI_API_KEY"):
        env[key] = ""

    upgrade_round2 = _run([sys.executable, "-m", "alembic", "upgrade", ROUND2_REVISION], env)
    assert upgrade_round2.returncode == 0, upgrade_round2.stderr
    assert "workspaces" not in _tables(db_path)

    # Legacy Round 2 data, written with only the original columns.
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "insert into requests (id, title, client_name, original_text, status, analysis_state, "
            "model_name, model_version, prompt_version, created_at, updated_at) values (?,?,?,?,?,?,?,?,?,?,?)",
            (
                "legacy-request-1", "Legacy shop request", "Asha",
                "We need an online store with product listings, shopping cart and online payments.",
                "approved", "done", "deterministic", "v1", "v1",
                "2026-12-01T10:00:00+00:00", "2026-12-01T10:05:00+00:00",
            ),
        )
        con.execute(
            "insert into analyses (id, request_id, engine, status, result_json, created_at) values (?,?,?,?,?,?)",
            ("legacy-analysis-1", "legacy-request-1", "deterministic", "complete", "{}", "2026-12-01T10:01:00+00:00"),
        )
        con.execute(
            "insert into briefs (id, request_id, analysis_id, version, sections_json, approved, updated_at) "
            "values (?,?,?,?,?,?,?)",
            (
                "legacy-brief-1", "legacy-request-1", "legacy-analysis-1", 1,
                '{"title": "Legacy brief"}', 1, "2026-12-01T10:05:00+00:00",
            ),
        )
        con.commit()
    finally:
        con.close()

    upgraded = _run([sys.executable, "-m", "alembic", "upgrade", "head"], env)
    assert upgraded.returncode == 0, upgraded.stderr
    assert ROUND3_REVISION in upgraded.stdout + upgraded.stderr or upgraded.returncode == 0

    tables = _tables(db_path)
    expected = _model_tables()
    assert expected <= tables, expected - tables
    for required in (
        "users", "user_sessions", "workspaces", "workspace_memberships", "workspace_invitations",
        "project_access", "source_messages", "scope_change_sets", "scope_change_items",
        "scope_change_decisions", "audit_events", "projects", "planning_sessions", "build_jobs",
    ):
        assert required in tables, required

    assert {"workspace_id", "created_by", "domain_override", "domain_confirmed"} <= _columns(db_path, "requests")
    assert {
        "workspace_id", "approved_by", "approved_by_user_id", "approved_at",
        "parent_version", "source", "change_set_id",
    } <= _columns(db_path, "briefs")

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        version = con.execute("select version_num from alembic_version").fetchone()[0]
        assert version == ROUND3_REVISION
        request = con.execute("select * from requests where id='legacy-request-1'").fetchone()
        assert request is not None
        assert request["title"] == "Legacy shop request"
        assert request["original_text"].startswith("We need an online store")
        assert request["workspace_id"] is None
        assert (request["domain_override"] or "") == ""
        assert not request["domain_confirmed"]
        brief = con.execute("select * from briefs where id='legacy-brief-1'").fetchone()
        assert brief is not None and brief["approved"] == 1
        assert brief["sections_json"] == '{"title": "Legacy brief"}'
        assert brief["source"] == "analysis"
        assert brief["parent_version"] is None
        assert (brief["approved_by"] or "") == ""
    finally:
        con.close()

    # Real application bootstrap on the migrated database: demo workspace,
    # backfill of the legacy request/brief, immutable initial source message.
    bootstrap_env = dict(env)
    bootstrap_env["SEED_DEMO_ACCOUNTS"] = "true"
    bootstrap = _run(
        [sys.executable, "-c", "from app.database import init_db; init_db()"],
        bootstrap_env,
        timeout=600,
    )
    assert bootstrap.returncode == 0, bootstrap.stderr[-3000:]

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        request = con.execute("select * from requests where id='legacy-request-1'").fetchone()
        assert request["workspace_id"] is not None
        assert request["created_by"] is not None
        workspace = con.execute("select * from workspaces where id=?", (request["workspace_id"],)).fetchone()
        assert workspace["name"] == "BriefReady Demo Workspace"
        brief = con.execute("select * from briefs where id='legacy-brief-1'").fetchone()
        assert brief["workspace_id"] == request["workspace_id"]
        assert brief["approved_by"]  # filled for approved legacy briefs
        assert brief["source"] == "analysis"
        assert brief["sections_json"] == '{"title": "Legacy brief"}'
        message = con.execute(
            "select * from source_messages where request_id='legacy-request-1' and kind='initial_request'"
        ).fetchone()
        assert message is not None
        assert message["body"] == request["original_text"]
        assert message["workspace_id"] == request["workspace_id"]
        demo_users = con.execute("select count(*) from users where email like '%@demo.briefready.app'").fetchone()[0]
        assert demo_users == 5
        sample = con.execute(
            "select count(*) from requests where title='Sweet Crumbs bakery e-commerce website'"
        ).fetchone()[0]
        assert sample == 1
    finally:
        con.close()

    # Downgrade to Round 2: Round 3/studio tables and added columns disappear,
    # the Round 2 rows are still there. Then upgrade again cleanly.
    downgraded = _run([sys.executable, "-m", "alembic", "downgrade", ROUND2_REVISION], env)
    assert downgraded.returncode == 0, downgraded.stderr
    tables_after = _tables(db_path)
    assert "workspaces" not in tables_after and "audit_events" not in tables_after
    assert "domain_override" not in _columns(db_path, "requests")
    assert "source" not in _columns(db_path, "briefs")
    con = sqlite3.connect(db_path)
    try:
        count = con.execute("select count(*) from requests where id='legacy-request-1'").fetchone()[0]
        assert count == 1
    finally:
        con.close()

    reupgraded = _run([sys.executable, "-m", "alembic", "upgrade", "head"], env)
    assert reupgraded.returncode == 0, reupgraded.stderr
    tables_again = _tables(db_path)
    assert _model_tables() <= tables_again
    con = sqlite3.connect(db_path)
    try:
        count = con.execute("select count(*) from requests where id='legacy-request-1'").fetchone()[0]
        assert count == 1
    finally:
        con.close()
