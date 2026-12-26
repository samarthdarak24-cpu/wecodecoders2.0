"""Regression tests for defects found by the live Round 3 E2E harness.

Covers deadline conflicts with mixed units, generic-website missing decisions,
explicitly submitted additive proposals, removed-item reply evidence/aliases,
and Plan Mode target users derived from the original request.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.services.pipeline import analyze
from tests.test_docx_scenarios import SMARTBUDGET


@pytest.fixture()
def client() -> TestClient:
    from app.database import init_db
    from app.main import app

    init_db()
    with TestClient(app) as test_client:
        yield test_client


def _create_approved(client: TestClient, text: str = SMARTBUDGET, title: str = "SmartBudget") -> str:
    created = client.post("/api/requests", json={"text": text, "title": title, "client_name": "Asha"})
    assert created.status_code == 201, created.text
    rid = created.json()["id"]
    analyzed = client.post(f"/api/requests/{rid}/analyze")
    assert analyzed.status_code == 200, analyzed.text
    approved = client.post(f"/api/requests/{rid}/approve")
    assert approved.status_code == 200, approved.text
    return rid


def test_conflicting_deadline_days_and_from_today_detected():
    text = "We need the first release in 15 days. The agreed launch date is 30 days from today."
    result = analyze(text, "Conflict regression", "Probe Client")
    conflicts = [f for f in result.get("findings", []) if f.get("type") == "conflict"]
    assert conflicts, "15 days vs 30 days from today must raise a conflict"
    quotes = " ".join(e.get("quote", "") for f in conflicts for e in f.get("evidence", []))
    assert "15 days" in quotes and "30 days" in quotes
    dates = [
        r for r in result.get("requirements", [])
        if r.get("type") == "date" and ("15 days" in (r.get("quote") or "") or "30 days" in (r.get("quote") or ""))
    ]
    assert len(dates) >= 2
    assert all(r.get("status") != "confirmed" and r.get("conflict_flag") for r in dates)
    for req in result.get("requirements", []):
        for evidence in req.get("evidence") or []:
            if isinstance(evidence, dict) and evidence.get("quote") and isinstance(evidence.get("start"), int) and evidence["start"] >= 0:
                assert text[evidence["start"]:evidence["end"]] == evidence["quote"]


def test_generic_website_reports_relevant_missing_decisions():
    result = analyze("Build a modern website quickly with product listings.", "Generic website", "Probe Client")
    unclear = [r for r in result.get("requirements", []) if r.get("status") == "unclear" and not r.get("exclusion")]
    missing = [r for r in result.get("requirements", []) if r.get("status") == "missing" and not r.get("exclusion")]
    assert {r.get("quote") for r in unclear} >= {"modern", "quickly"}
    missing_text = " ".join((r.get("statement") or "").lower() for r in missing)
    assert "page" in missing_text and "deadline" in missing_text
    assert not any(term in missing_text for term in ("currency", "guitar", "parcel", "invoice", "refund"))
    assert all((r.get("reason") or r.get("why_it_matters") or "").strip() for r in missing)


def test_explicitly_submitted_additive_text_is_recorded_as_proposed(client: TestClient):
    rid = _create_approved(
        client,
        "Build a web app for a small consulting firm. Clients submit project requests and upload documents. "
        "Consultants review requests, add notes and update status. Administrators assign work and export monthly reports.",
        "Consulting portal",
    )
    before = client.get(f"/api/requests/{rid}/brief").json()
    submitted = client.post(f"/api/requests/{rid}/proposed-changes", json={"text": "Add AI song generation"})
    assert submitted.status_code == 201, submitted.text
    change = submitted.json()
    assert change["status"] == "proposed"
    assert change["source_text"] == "Add AI song generation"
    after = client.get(f"/api/requests/{rid}/brief").json()
    assert after["sections"] == before["sections"]
    assert "ai song" not in str(after["sections"]).lower()


def test_scope_removed_item_carries_reply_quote_and_g4_aliases(client: TestClient):
    rid = _create_approved(client)
    reply = "Please add family expense sharing and remove savings goals. The budget period should be weekly instead of monthly."
    response = client.post(f"/api/requests/{rid}/replies", json={"text": reply, "author_label": "Asha (client)"})
    assert response.status_code == 201, response.text
    change_set = response.json()
    message_id = change_set["source_reply"]["id"]
    for item in change_set["items"]:
        assert item["project_id"] == change_set["project_id"]
        assert item["baseline_id"] == change_set["baseline_brief_id"]
        assert item["source_message_id"] == message_id
        assert "new_requirement_id" in item
    removed = next(i for i in change_set["items"] if i["category"] == "removed")
    assert removed["proposed_quote"]
    start, end = removed["proposed_start_char"], removed["proposed_end_char"]
    assert reply[start:end] == removed["proposed_quote"]
    assert removed["evidence_quote"] == removed["proposed_quote"]
    assert removed["new_requirement_id"] == ""
    reply_evidence = next(e for e in removed["evidence"] if e.get("side") == "reply")
    assert reply[reply_evidence["start_char"]:reply_evidence["end_char"]] == reply_evidence["quote"]

    added = next(i for i in change_set["items"] if i["category"] == "added")
    assert added["new_requirement_id"] == ""
    pending = [item["id"] for item in change_set["items"] if item.get("decision") == "pending"]
    decided = client.post(
        f"/api/scope-changes/{change_set['id']}/decide",
        json={"item_ids": pending, "decision": "accept", "reason": "Confirmed."},
    )
    assert decided.status_code == 200, decided.text
    finalized = client.post(f"/api/scope-changes/{change_set['id']}/finalize", json={"reason": "Confirmed."})
    assert finalized.status_code == 200, finalized.text
    final_added = next(i for i in finalized.json()["items"] if i["id"] == added["id"])
    assert final_added["new_requirement_id"]
    final_removed = next(i for i in finalized.json()["items"] if i["id"] == removed["id"])
    assert final_removed["new_requirement_id"] == ""


def test_provider_test_rate_limit_covers_slow_first_call(client: TestClient, monkeypatch):
    import time

    from app.api import studio_routes
    from app.services import provider_service

    studio_routes._TEST_HITS.clear()
    calls: list[str] = []

    def slow_test(db, provider: str, mode: str = "health") -> dict:
        calls.append(provider)
        time.sleep(0.25)
        return {"provider": provider, "ok": False, "mode": mode, "error": "stub", "text": "", "latency_ms": 250}

    monkeypatch.setattr(provider_service, "test_provider", slow_test)
    try:
        first = client.post("/api/ai/providers/openai/test", json={"mode": "health"})
        second = client.post("/api/ai/providers/openai/test", json={"mode": "health"})
    finally:
        studio_routes._TEST_HITS.clear()
    assert first.status_code == 200, first.text
    assert second.status_code == 429, second.text
    assert calls == ["openai"]


def test_plan_target_users_derived_from_original_request(client: TestClient):
    rid = _create_approved(client)
    session = client.post(f"/api/projects/{rid}/planning-sessions", json={})
    assert session.status_code == 201, session.text
    sid = session.json()["id"]
    plan = client.post(f"/api/projects/{rid}/planning-sessions/{sid}/plan")
    assert plan.status_code == 200, plan.text
    target_users = plan.json()["plan"]["items"]["target_users"]
    assert any("salaried" in (u.get("text") or "").lower() and u.get("status") == "CLIENT_CONFIRMED" for u in target_users)
    assert not any(u.get("id") == "USER-TBD" for u in target_users)
