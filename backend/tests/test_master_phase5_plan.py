"""Phase 5 Plan Mode semantic tests: exclusions, deferred answers, baselines."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.database import init_db
from app.main import app
from app.services.plan_mode import _is_deferred_answer

init_db()

TEXT = (
    "We want a small online store for handmade candles. Shoppers can browse products, "
    "add items to the cart and pay online. We do not want guest checkout. "
    "Shoppers must create an account before ordering. The payment gateway will be Razorpay. "
    "Delivery should be within 7 days. Launch in 30 days."
)


def _project(client: TestClient) -> str:
    created = client.post(
        "/api/requests",
        json={"title": "Candle store", "client_name": "Check", "raw_text": TEXT},
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]
    analysed = client.post(f"/api/requests/{request_id}/analyze")
    assert analysed.status_code == 200, analysed.text
    return request_id


def test_deferred_answer_detection() -> None:
    for value in ("Decide later", "decide this later", "TBD", "not yet decided", "", "unknown"):
        assert _is_deferred_answer(value) is True, value
    for value in ("Razorpay", "Yes, card and UPI", "Within 7 days"):
        assert _is_deferred_answer(value) is False, value


def test_plan_keeps_exclusions_out_of_features_and_defers_tbd_answers() -> None:
    with TestClient(app) as client:
        project_id = _project(client)
        session = client.post(f"/api/projects/{project_id}/planning-sessions", json={})
        assert session.status_code == 201, session.text
        session_id = session.json()["id"]
        questions = session.json()["open_questions"]
        assert questions, "expected open questions for this brief"

        # Answer the first question with a real decision and another with a deferral.
        first = questions[0]
        real = client.post(
            f"/api/projects/{project_id}/planning-sessions/{session_id}/answers",
            json={"question_id": first["question_id"], "question": first["text"], "answer": "Decide later"},
        )
        assert real.status_code == 201, real.text
        second = questions[1] if len(questions) > 1 else None
        if second:
            real_answer = client.post(
                f"/api/projects/{project_id}/planning-sessions/{session_id}/answers",
                json={"question_id": second["question_id"], "question": second["text"], "answer": "Team leads own this."},
            )
            assert real_answer.status_code == 201, real_answer.text

        plan_resp = client.post(f"/api/projects/{project_id}/planning-sessions/{session_id}/plan")
        assert plan_resp.status_code == 200, plan_resp.text
        body = plan_resp.json()
        plan = body["plan"]
        items = plan["items"]

        # Exclusions are explicit client decisions, never planned features.
        exclusion_text = " ".join(e["text"].lower() for e in items["exclusions"])
        assert "guest checkout" in exclusion_text, items["exclusions"]
        feature_text = " ".join(f["text"].lower() for f in items["features"])
        assert "excluded: guest checkout" not in feature_text
        assert all(not f["text"].lower().startswith("excluded:") for f in items["features"])

        # Deferred answers must not become confirmed decisions or disappear.
        decisions = [
            d for d in items["assumptions_dependencies"]
            if d["id"].startswith("DEC-") and d["status"] == "CLIENT_CONFIRMED"
        ]
        assert decisions
        assert all("decide later" not in d["text"].lower() for d in decisions)
        open_tbd = " ".join(t["text"].lower() for t in items["unresolved_tbd"])
        assert first["text"].lower()[:25] in open_tbd or "decide later" not in open_tbd

        # TBD items carry explicit TBD status; proposed structure is labelled.
        assert all(t["status"] == "TBD" for t in items["unresolved_tbd"])
        assert plan["summary"]["tbd"] > 0
        assert plan["summary"]["unresolved_tbd"] >= 1
        assert items["implementation_phases"]
        assert all(p["status"] == "TEAM_PROPOSED" for p in items["implementation_phases"])

        approved = client.post(
            f"/api/projects/{project_id}/planning-sessions/{session_id}/approve",
            json={"approved_by": "QA verifier"},
        )
        assert approved.status_code == 200, approved.text
        baseline = approved.json()["baseline"]
        assert baseline["version"] == 1
        assert baseline["snapshot"]["plan"]["items"]["exclusions"]
        assert approved.json()["status"] == "approved"
