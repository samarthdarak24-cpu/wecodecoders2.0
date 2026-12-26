"""Round 3 master repair Phase 4: WS-010 (session TTL/CSRF), J3 (burst limit)
and J4 (true DB transaction rollback fault injection).

Every request in this module is authenticated with real cookie sessions; the
legacy owner override from ``conftest.py`` is removed for the whole module
(same pattern as ``tests/test_security_round3.py``).
"""

from __future__ import annotations

import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import event
from sqlalchemy.orm import Session as OrmSession

from app import main as main_module
from app import models
from app.api import auth_routes
from app.config import Settings, get_settings
from app.database import SessionLocal, init_db
from app.main import app
from app.services import auth
from app.services.auth import get_access_context

settings = get_settings()
PASSWORD = "StrongPass#2026x1"
TEXT = "We need an e-commerce website with product listings, shopping cart, online payments and order tracking."

init_db()


@pytest.fixture(autouse=True)
def real_authentication(legacy_owner_access_context):
    app.dependency_overrides.pop(get_access_context, None)
    auth_routes._login_hits.clear()
    main_module._hits.clear()
    auth.set_clock_for_tests(None)
    yield
    auth.set_clock_for_tests(None)
    main_module._hits.clear()
    app.dependency_overrides.pop(get_access_context, None)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@test.local"


def _h(client: TestClient, workspace_id: str | None = None) -> dict[str, str]:
    headers = {"X-CSRF-Token": client.cookies.get(settings.csrf_cookie_name) or ""}
    if workspace_id:
        headers["X-Workspace-Id"] = workspace_id
    return headers


def _register(prefix: str = "phase4", name: str = "Phase 4 User") -> tuple[TestClient, dict, str]:
    client = TestClient(app)
    email = _email(prefix)
    response = client.post("/api/auth/register", json={"email": email, "password": PASSWORD, "name": name})
    assert response.status_code == 200, response.text
    return client, response.json(), email


def _session_cookie_headers(response) -> list[str]:
    return [line for line in response.headers.get_list("set-cookie") if line.lower().startswith(f"{settings.session_cookie_name}=")]


def _cookie_max_age(response) -> int:
    lines = _session_cookie_headers(response)
    assert lines, "session Set-Cookie header missing"
    match = re.search(r"max-age=(\d+)", lines[0], re.I)
    assert match, lines[0]
    return int(match.group(1))


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


# ---------------------------------------------------------------------------
# WS-010: session TTL, injectable clock, CSRF and cookie attributes
# ---------------------------------------------------------------------------


def test_default_session_ttl_is_12_hours_and_cookie_matches(monkeypatch):
    monkeypatch.delenv("SESSION_TTL_SECONDS", raising=False)
    monkeypatch.delenv("SESSION_TTL_HOURS", raising=False)
    fresh = Settings(_env_file=None)
    assert fresh.session_ttl_hours == 12
    assert fresh.session_ttl_seconds is None
    assert fresh.effective_session_ttl_seconds == 12 * 3600

    # Make sure the live app uses the default 12h values for this test.
    monkeypatch.setattr(auth.settings, "session_ttl_seconds", None)
    monkeypatch.setattr(auth.settings, "session_ttl_hours", 12)
    assert auth.session_ttl_seconds() == 43200

    client, body, _email_address = _register("ttl-default")
    try:
        cookie_headers = _session_cookie_headers(
            type("R", (), {"headers": client.post("/api/auth/login", json={"email": _email_address, "password": PASSWORD}).headers})()
        )
        # Register response itself is not retained by TestClient, so log in to
        # capture the Set-Cookie Max-Age attribute for the default TTL.
        assert cookie_headers and "httponly" in cookie_headers[0].lower()
        assert _cookie_max_age(type("R", (), {"headers": client.post(
            "/api/auth/login", json={"email": _email_address, "password": PASSWORD}
        ).headers})()) == 43200
        session_meta = body.get("session") or {}
        created = _parse(session_meta["created_at"])
        expires = _parse(session_meta["expires_at"])
        assert expires > created
        assert (expires - created).total_seconds() == 43200
        assert session_meta["expires_at"]
    finally:
        client.close()


def test_session_ttl_env_override_is_validated_and_enforced_live(monkeypatch):
    monkeypatch.setenv("SESSION_TTL_SECONDS", "2")
    monkeypatch.delenv("SESSION_TTL_HOURS", raising=False)
    fresh = Settings(_env_file=None)
    assert fresh.session_ttl_seconds == 2
    assert fresh.effective_session_ttl_seconds == 2

    for bad in ("0", "-5", "2592001"):
        monkeypatch.setenv("SESSION_TTL_SECONDS", bad)
        with pytest.raises(ValidationError):
            Settings(_env_file=None)
    monkeypatch.setenv("SESSION_TTL_SECONDS", "2")
    monkeypatch.setenv("SESSION_TTL_HOURS", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
    monkeypatch.delenv("SESSION_TTL_HOURS")

    # Apply the env-derived short TTL to the cached runtime settings object.
    monkeypatch.setattr(auth.settings, "session_ttl_seconds", fresh.session_ttl_seconds)
    client = TestClient(app)
    email = _email("ttl-short")
    registered = client.post("/api/auth/register", json={"email": email, "password": PASSWORD, "name": "Short TTL"})
    assert registered.status_code == 200, registered.text
    assert _cookie_max_age(registered) == 2
    session_meta = registered.json()["session"]
    created = _parse(session_meta["created_at"])
    expires = _parse(session_meta["expires_at"])
    assert abs((expires - created).total_seconds() - 2) <= 0.05
    token = client.cookies.get(settings.session_cookie_name)
    assert token
    assert client.get("/api/auth/me").status_code == 200

    # Real wall-clock expiry: wait past the 2 second TTL and replay the exact
    # token (fresh client so httpx cookie-jar eviction cannot mask the result).
    time.sleep(2.6)
    replay = TestClient(app)
    replay.cookies.set(settings.session_cookie_name, token)
    try:
        expired = replay.get("/api/auth/me")
        assert expired.status_code == 401, expired.text
    finally:
        replay.close()
        client.close()


def test_injectable_clock_enforces_exact_session_expiry_boundary():
    base = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)
    with auth.override_clock(base):
        client, body, _email_address = _register("ttl-clock")
    try:
        session_meta = body["session"]
        assert _parse(session_meta["created_at"]) == base
        assert _parse(session_meta["expires_at"]) == base + timedelta(hours=12)

        with auth.override_clock(base + timedelta(hours=11, minutes=59, seconds=59)):
            assert auth.is_past(session_meta["expires_at"]) is False
            assert client.get("/api/auth/me").status_code == 200

        with auth.override_clock(base + timedelta(hours=12)):
            assert auth.is_past(session_meta["expires_at"]) is True
            rejected = client.get("/api/auth/me")
            assert rejected.status_code == 401, rejected.text

        # The token is truly expired server-side (not removable by cookie jar).
        token = client.cookies.get(settings.session_cookie_name)
        assert token
        with auth.override_clock(base + timedelta(hours=12, seconds=1)):
            replay = TestClient(app)
            replay.cookies.set(settings.session_cookie_name, token)
            try:
                assert replay.get("/api/auth/me").status_code == 401
            finally:
                replay.close()
    finally:
        client.close()

    # Default clock is real UTC time again after the context exits.
    assert abs((auth.utcnow() - datetime.now(timezone.utc)).total_seconds()) < 5


def test_revoked_session_and_forged_cookie_are_rejected():
    client, body, _email_address = _register("revoked")
    try:
        token = client.cookies.get(settings.session_cookie_name)
        assert token
        logged_out = client.post("/api/auth/logout", headers=_h(client))
        assert logged_out.status_code == 200, logged_out.text
        assert client.get("/api/auth/me").status_code == 401

        replay = TestClient(app)
        replay.cookies.set(settings.session_cookie_name, token)
        try:
            assert replay.get("/api/auth/me").status_code == 401
        finally:
            replay.close()

        for forged_value in ("forged-session-value", token + "x", uuid.uuid4().hex):
            forged = TestClient(app)
            forged.cookies.set(settings.session_cookie_name, forged_value)
            try:
                assert forged.get("/api/auth/me").status_code == 401
                assert forged.get("/api/requests").status_code == 401
            finally:
                forged.close()
    finally:
        client.close()


def test_csrf_missing_wrong_and_valid_on_cookie_writes():
    client, body, _email_address = _register("csrf")
    try:
        csrf = client.cookies.get(settings.csrf_cookie_name)
        assert csrf
        payload = {"title": "CSRF phase4 probe", "client_name": "QA", "text": "We need a simple notes website."}
        missing = client.post("/api/requests", json=payload)
        assert missing.status_code == 403, missing.text
        wrong = client.post("/api/requests", json=payload, headers={"X-CSRF-Token": "not-the-token"})
        assert wrong.status_code == 403, wrong.text

        with SessionLocal() as db:
            assert db.query(models.Request).filter(models.Request.title == payload["title"]).count() == 0

        valid = client.post("/api/requests", json=payload, headers={"X-CSRF-Token": csrf})
        assert valid.status_code == 201, valid.text
        assert valid.json()["title"] == payload["title"]
        with SessionLocal() as db:
            rows = db.query(models.Request).filter(models.Request.title == payload["title"]).all()
            assert len(rows) == 1
            assert rows[0].workspace_id == body["workspace"]["id"]
    finally:
        client.close()


# ---------------------------------------------------------------------------
# J3: analysis burst rate limit configuration + middleware behavior
# ---------------------------------------------------------------------------


def test_analysis_rate_limit_default_and_env_validation(monkeypatch):
    monkeypatch.delenv("ANALYSIS_RATE_LIMIT_PER_MINUTE", raising=False)
    fresh = Settings(_env_file=None)
    assert fresh.analysis_rate_limit_per_minute == 100

    monkeypatch.setenv("ANALYSIS_RATE_LIMIT_PER_MINUTE", "3")
    assert Settings(_env_file=None).analysis_rate_limit_per_minute == 3

    for bad in ("0", "-1", "100001", "abc"):
        monkeypatch.setenv("ANALYSIS_RATE_LIMIT_PER_MINUTE", bad)
        with pytest.raises(ValidationError):
            Settings(_env_file=None)


def test_analysis_burst_limit_returns_429_after_threshold(monkeypatch):
    # Resolve through get_settings() rather than the module-level import-time
    # object: earlier tests (the opt-in live Ollama smoke) may clear the
    # settings cache, and the middleware reads get_settings() per request.
    live_settings = get_settings()
    monkeypatch.setattr(live_settings, "analysis_rate_limit_per_minute", 3)
    main_module._hits.clear()
    client, _body, _email_address = _register("burst")
    try:
        payload = {"title": "Burst probe", "client_name": "QA", "text": "We need a simple notes website."}
        statuses = []
        for _ in range(4):
            response = client.post("/api/analyze", json=payload, headers=_h(client))
            statuses.append(response.status_code)
            last_text = response.text
        assert statuses == [200, 200, 200, 429], statuses
        assert "rate limit" in last_text.lower()
        # Blocked request did not grow the window beyond the threshold.
        assert all(len(window) <= 3 for window in main_module._hits.values())
    finally:
        main_module._hits.clear()
        client.close()


# ---------------------------------------------------------------------------
# J4: true database transaction rollback fault injection
# ---------------------------------------------------------------------------


def test_true_db_rollback_fault_injection_leaves_no_partial_rows():
    client = TestClient(app, raise_server_exceptions=False)
    try:
        email = _email("rollback")
        registered = client.post("/api/auth/register", json={"email": email, "password": PASSWORD, "name": "Rollback User"})
        assert registered.status_code == 200, registered.text

        title = f"Rollback probe {uuid.uuid4().hex[:10]}"
        text = f"Rollback probe text {uuid.uuid4().hex}. We need a simple notes website."
        payload = {"title": title, "client_name": "QA", "text": text}

        def _counts() -> dict[str, int]:
            with SessionLocal() as db:
                return {
                    "requests": db.query(models.Request).count(),
                    "source_messages": db.query(models.SourceMessage).count(),
                    "audits": db.query(models.Audit).count(),
                    "audit_events": db.query(models.AuditEvent).count(),
                }

        before = _counts()
        state = {"armed": True, "fired": 0, "flushes": 0}

        def _after_flush(session, flush_context):  # noqa: ANN001
            state["flushes"] += 1

        def _before_commit(session):  # noqa: ANN001
            if state["armed"]:
                state["armed"] = False
                state["fired"] += 1
                # Rows for the request, initial source message and audit events
                # have already been flushed inside the transaction at this
                # point; failing before COMMIT forces a real rollback.
                raise RuntimeError("injected database commit failure (rollback test)")

        event.listen(OrmSession, "after_flush", _after_flush)
        event.listen(OrmSession, "before_commit", _before_commit)
        try:
            failed = client.post("/api/requests", json=payload, headers=_h(client))
        finally:
            event.remove(OrmSession, "after_flush", _after_flush)
            event.remove(OrmSession, "before_commit", _before_commit)

        assert failed.status_code == 500, (failed.status_code, failed.text[:300])
        assert state["fired"] == 1
        assert state["flushes"] >= 1, "fault must fire after rows were flushed in the transaction"

        after = _counts()
        assert after == before, {"before": before, "after": after}
        with SessionLocal() as db:
            assert db.query(models.Request).filter(models.Request.title == title).count() == 0
            assert db.query(models.SourceMessage).filter(models.SourceMessage.body == text).count() == 0

        # The session/connection is still usable and a normal write succeeds.
        assert client.get("/api/auth/me").status_code == 200
        ok_title = f"Recovered probe {uuid.uuid4().hex[:10]}"
        recovered_text = f"Recovered text {uuid.uuid4().hex}. We need a simple notes website."
        recovered = client.post(
            "/api/requests",
            json={"title": ok_title, "client_name": "QA", "text": recovered_text},
            headers=_h(client),
        )
        assert recovered.status_code == 201, recovered.text
        new_id = recovered.json()["id"]
        assert client.get(f"/api/requests/{new_id}").status_code == 200
        final = _counts()
        assert final["requests"] == before["requests"] + 1
        assert final["source_messages"] == before["source_messages"] + 1
        assert final["audit_events"] > before["audit_events"]
        with SessionLocal() as db:
            row = db.query(models.Request).filter(models.Request.id == new_id).first()
            assert row is not None and row.title == ok_title
            assert db.query(models.SourceMessage).filter(models.SourceMessage.request_id == new_id).count() == 1
    finally:
        client.close()


# ---------------------------------------------------------------------------
# Retention documentation presence
# ---------------------------------------------------------------------------


def test_launch_configs_enforce_single_worker_and_document_process_local_locks():
    """Analysis/brief locks and rate limiters are process-local by design.

    Every supported launch path pins one worker, and the security doc states
    the limitation instead of claiming distributed coordination.
    """
    repo = Path(__file__).resolve().parents[2]
    render = (repo / "render.yaml").read_text(encoding="utf-8")
    assert "--workers 1" in render
    assert "process-local" in render and "SINGLE instances" in render

    entrypoint = (repo / "backend" / "docker-entrypoint.sh").read_text(encoding="utf-8")
    assert "--workers 1" in entrypoint
    assert "process-local" in entrypoint and "SINGLE WORKER ONLY" in entrypoint

    dockerfile = (repo / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert "WEB_CONCURRENCY=1" in dockerfile

    compose = (repo / "docker-compose.yml").read_text(encoding="utf-8")
    assert "process-local" in compose

    security_doc = (repo / "docs" / "SECURITY_AND_RETENTION.md").read_text(encoding="utf-8").lower()
    for needle in (
        "single-worker",
        "process-local",
        "not shared across",
        "all supported launch configs",
        "multi-worker",
    ):
        assert needle in security_doc, needle


def test_parallel_analyze_requests_return_one_analysis_row_without_duplicates():
    """The per-request analysis lock serialises concurrent POST /analyze calls."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    client, _body, _email_value = _register("analyze-lock")
    try:
        created = client.post(
            "/api/requests",
            json={"title": "Concurrent analysis", "client_name": "QA", "text": TEXT},
            headers=_h(client),
        )
        assert created.status_code == 201, created.text
        request_id = created.json()["id"]
        session_cookie = client.cookies.get(settings.session_cookie_name)
        csrf_cookie = client.cookies.get(settings.csrf_cookie_name)
        assert session_cookie and csrf_cookie
        barrier = threading.Barrier(2)

        def _analyze(_index: int) -> tuple[int, dict]:
            worker = TestClient(app)
            try:
                worker.cookies.set(settings.session_cookie_name, session_cookie)
                worker.cookies.set(settings.csrf_cookie_name, csrf_cookie)
                barrier.wait(timeout=10)
                response = worker.post(
                    f"/api/requests/{request_id}/analyze",
                    headers={"X-CSRF-Token": csrf_cookie},
                )
                return response.status_code, response.json()
            finally:
                worker.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_analyze, (1, 2)))

        assert [code for code, _payload in results] == [200, 200], results
        analysis_ids = {payload["id"] for _code, payload in results}
        assert len(analysis_ids) == 1, analysis_ids
        with SessionLocal() as db:
            rows = db.query(models.Analysis).filter(models.Analysis.request_id == request_id).all()
            assert len(rows) == 1
    finally:
        client.close()


def test_security_and_retention_doc_documents_ttl_and_deletion_gaps():
    doc = Path(__file__).resolve().parents[2] / "docs" / "SECURITY_AND_RETENTION.md"
    assert doc.exists(), doc
    text = doc.read_text(encoding="utf-8").lower()
    for needle in ("retention", "session_ttl_seconds", "deletion", "analysis_rate_limit_per_minute", "rollback"):
        assert needle in text, needle
