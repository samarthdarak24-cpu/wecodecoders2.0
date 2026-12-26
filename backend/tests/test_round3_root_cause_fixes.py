"""Root-cause regression tests for the Round 3 repair.

Each test exercises the real deterministic analysis/API path. They are grouped
by defect class: answered-decision integrity, calendar dates, Scope Ledger,
clarification-question quality, multilingual extraction and SRS consistency.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import models
from app.database import SessionLocal, init_db
from app.main import app
from app.services.pipeline import analyze
from app.services.plan_mode import _options_for

init_db()

FIXTURE_F_BASELINE = (
    "Build an online store with a product catalogue, guest checkout and online payments. "
    "Launch on 15 June. The client supplies product descriptions."
)
FIXTURE_F_REPLY = (
    "Move launch to 1 July. Remove guest checkout. We need customer reviews. "
    "The payment provider will be Razorpay. We may consider a loyalty programme later. "
    "Keep the product catalogue."
)

DATE_CONFLICT_CASES = [
    "Make the interface simple and modern. Launch on 15 March. The website must go live on 30 March.",
    (
        "The first message says the website must launch on 15 March. A later message says it must "
        "launch on 30 March, but does not say that the earlier date is cancelled."
    ),
    "The website must launch on 15 March. Later: it must launch on 30 March.",
]

FIXTURE_A = (
    "Build a modern e-commerce website quickly, with product listings and online payment."
)
FIXTURE_B = (
    "Build a school portal for students, teachers, parents and admins. "
    "Teachers mark attendance and upload results for their classes. "
    "Students view attendance and results. "
    "Admins manage courses and user records. "
    "Send parents an alert when a student's attendance falls below 75%. "
    "Do not show phone numbers or public profiles. Launch on 15 March."
)
FIXTURE_C = (
    "शाळेसाठी पोर्टल बनवा. शिक्षक उपस्थिती नोंदवतात आणि विद्यार्थी निकाल पाहतात. "
    "पालकांना सूचना पाठवा जेव्हा विद्यार्थ्याची उपस्थिती ७५% पेक्षा कमी असेल. "
    "सार्वजनिक फोन नंबर दाखवू नका. १५ मार्च रोजी लॉन्च करा."
)
FIXTURE_D = (
    "स्कूल के लिए पोर्टल बनाइए जिसमें शिक्षक उपस्थिति दर्ज कर सकें और विद्यार्थी परिणाम देख सकें। "
    "अभिभावकों को सूचना भेजें जब विद्यार्थी की उपस्थिति 75% से कम हो। "
    "सार्वजनिक फ़ोन नंबर और सार्वजनिक प्रोफ़ाइल शामिल न करें। 15 मार्च को लॉन्च करें।"
)
FIXTURE_E = (
    "School portal banaiye. Teachers attendance mark karein aur students results dekhein. "
    "Admin courses manage kare. Parents ko alert bhejein jab attendance 75% se kam ho. "
    "Phone numbers public nahi chahiye but public profile nahi chahiye. "
    "15 March ko launch karein."
)


def _create_and_analyze(client: TestClient, text: str, title: str = "Round3 probe") -> tuple[str, dict]:
    created = client.post(
        "/api/requests",
        json={"title": title, "client_name": "Asha", "text": text},
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]
    analysed = client.post(f"/api/requests/{request_id}/analyze")
    assert analysed.status_code == 200, analysed.text
    return request_id, analysed.json()


def _approve_baseline(client: TestClient, project_id: str) -> dict:
    approved = client.post(f"/api/requests/{project_id}/approve")
    assert approved.status_code == 200, approved.text
    return approved.json()


# ---------------------------------------------------------------------------
# P0: human-approved answers flow through requirement, brief, snapshot, SRS
# ---------------------------------------------------------------------------


def test_answered_questions_flow_as_human_approved_scope_through_brief_snapshot_and_srs():
    page_answer = "Home, Menu, Contact and Order pages"
    currency_answer = "INR only, with UPI and cards"
    with TestClient(app) as client:
        rid, analysis = _create_and_analyze(client, FIXTURE_A, "Answer integrity probe")
        page_q = next(q for q in analysis["questions"] if "pages" in q["text"].lower())
        currency_q = next(q for q in analysis["questions"] if "currencies" in q["text"].lower())
        page_req = next(
            r for r in analysis["requirements"]
            if r["status"] == "missing" and "pages" in r["statement"].lower()
        )
        currency_req = next(
            r for r in analysis["requirements"]
            if r["status"] == "missing" and "currencies" in r["statement"].lower()
        )
        initial_brief = client.get(f"/api/requests/{rid}/brief").json()
        initial_version = initial_brief["version"]

        answered = client.patch(
            f"/api/requests/{rid}/questions/{page_q['id']}",
            json={"answer": page_answer},
        )
        assert answered.status_code == 200, answered.text
        assert answered.json()["linked_requirement_id"] == page_req["id"]
        assert answered.json()["status"] == "answered" and answered.json()["resolved"] is True
        assert answered.json()["answer_history"][-1]["answer"] == page_answer

        answered_currency = client.patch(
            f"/api/requests/{rid}/questions/{currency_q['id']}",
            json={"answer": currency_answer},
        )
        assert answered_currency.status_code == 200, answered_currency.text
        assert answered_currency.json()["linked_requirement_id"] == currency_req["id"]

        fresh = client.get(f"/api/requests/{rid}/analysis").json()
        updated = next(r for r in fresh["requirements"] if r["id"] == page_req["id"])
        assert updated["status"] == "confirmed"
        assert updated["statement"] == page_answer
        assert updated["human_answer"] == page_answer
        assert updated["answer"] == page_answer
        assert updated["original_statement"] == page_req["statement"]
        assert updated["original_question"] == page_q["text"]
        assert updated["question_text"] == page_q["text"]
        assert updated["resolution_source"] == "question_answer"
        assert updated["resolution"] == "human_approved"
        assert updated["resolved"] is True
        assert updated["resolved_question_id"] == page_q["id"]
        assert updated["evidence_status"] == "human_approved"
        assert updated["approved_by"] and updated["approved_at"]
        linked_finding = next(f for f in fresh["findings"] if f["id"] == page_q["finding_id"])
        assert linked_finding["resolved"] is True
        assert linked_finding["resolution"] == "human_approved"
        assert linked_finding["resolution_answer"] == page_answer
        assert linked_finding["resolved_question_id"] == page_q["id"]
        assert fresh["summary"]["missing_count"] == analysis["summary"]["missing_count"] - 2
        assert fresh["summary"]["confirmed_count"] == analysis["summary"]["confirmed_count"] + 2

        # Answered questions leave open lists; the DB Requirement row is updated.
        open_question_ids = {
            q["id"] for q in fresh["questions"]
            if q.get("status") == "open" and not q.get("resolved")
        }
        assert page_q["id"] not in open_question_ids
        assert currency_q["id"] not in open_question_ids
        with SessionLocal() as db:
            row = db.query(models.Requirement).filter(models.Requirement.id == page_req["id"]).first()
            assert row is not None
            assert row.statement == page_answer
            assert row.status == "confirmed"
            assert row.evidence_status == "human_approved"
            qrow = db.query(models.Question).filter(models.Question.id == page_q["id"]).first()
            assert qrow is not None and qrow.resolved is True and qrow.answer == page_answer

        # Brief shows the answer, not the old question title, and the checklist,
        # confirmed scope and open lists all agree.
        brief = client.get(f"/api/requests/{rid}/brief").json()
        assert brief["version"] > initial_version
        assert brief["approved"] is False
        content = brief["content"]
        assert f"- {page_answer}" in content["confirmed_scope"]
        assert f"- {currency_answer}" in content["confirmed_scope"]
        assert f"- [ ] {page_answer}" in content["deliverables_checklist"]
        assert f"- [ ] {currency_answer}" in content["deliverables_checklist"]
        assert f"- {page_req['statement']} — To be confirmed" not in content["open_decisions"]
        assert f"- {page_q['text']} — To be confirmed" not in content["open_decisions"]
        assert page_q["text"] not in content["clarification_questions"]
        assert page_answer in content["project_summary"] or page_answer in content["confirmed_scope"]

        # Idempotent duplicate answer creates no history, brief version or audit.
        before_repeat = client.get(f"/api/requests/{rid}/brief").json()
        repeat = client.patch(
            f"/api/requests/{rid}/questions/{page_q['id']}",
            json={"answer": page_answer},
        )
        assert repeat.status_code == 200, repeat.text
        assert repeat.json()["answer_revision"] == answered.json()["answer_revision"]
        assert len(repeat.json()["answer_history"]) == 1
        assert client.get(f"/api/requests/{rid}/brief").json()["version"] == before_repeat["version"]

        # Re-answering updates the same requirement in place and keeps the
        # original question wording on the requirement for traceability.
        corrected_answer = "Home, Menu, Contact, Order and Account pages"
        corrected = client.patch(
            f"/api/requests/{rid}/questions/{page_q['id']}",
            json={"answer": corrected_answer},
        )
        assert corrected.status_code == 200, corrected.text
        assert corrected.json()["answer_revision"] == 2
        assert [h["answer"] for h in corrected.json()["answer_history"]] == [page_answer, corrected_answer]
        fresh2 = client.get(f"/api/requests/{rid}/analysis").json()
        reanswered = next(r for r in fresh2["requirements"] if r["id"] == page_req["id"])
        assert reanswered["statement"] == corrected_answer
        assert reanswered["human_answer"] == corrected_answer
        assert reanswered["original_statement"] == page_req["statement"]
        assert reanswered["original_question"] == page_q["text"]
        assert reanswered["resolved_question_id"] == page_q["id"]
        assert reanswered["approved_by"] == updated["approved_by"]
        assert reanswered["label"] == "Confirmed decision"
        corrected_brief = client.get(f"/api/requests/{rid}/brief").json()["content"]
        assert f"- {corrected_answer}" in corrected_brief["confirmed_scope"]
        assert f"- [ ] {corrected_answer}" in corrected_brief["deliverables_checklist"]
        assert page_answer not in corrected_brief["confirmed_scope"]

        # Approve the baseline, then inspect the immutable snapshot and generate
        # and approve the SRS from it.
        approved = _approve_baseline(client, rid)
        baseline = approved["baseline"]
        assert baseline["version"] == 1
        snapshot = baseline["snapshot"]
        snap_req = next(r for r in snapshot["requirements"] if r["id"] == page_req["id"])
        assert snap_req["statement"] == corrected_answer
        assert snap_req["human_answer"] == corrected_answer
        assert snap_req["resolution_source"] == "question_answer"
        assert snap_req["resolution"] == "human_approved"
        assert snap_req["original_statement"] == page_req["statement"]
        assert snap_req["original_question"] == page_q["text"]
        assert snap_req["resolved_question_id"] == page_q["id"]
        assert snap_req["approved_by"] == updated["approved_by"]
        assert snap_req["approved_at"]
        assert snap_req["evidence_status"] == "human_approved"
        snap_answers = snapshot["answers"]
        assert any(
            a.get("question_id") == page_q["id"] and a.get("answer") == corrected_answer
            for a in snap_answers
        )
        snap_finding = next(f for f in snapshot["findings"] if f["id"] == page_q["finding_id"])
        assert snap_finding["resolved"] is True
        assert snap_finding["resolution"] == "human_approved"
        assert snap_finding["resolution_answer"] == corrected_answer

        generated = client.post(f"/api/projects/{rid}/srs/generate")
        assert generated.status_code == 201, generated.text
        srs = generated.json()
        srs_content = srs["content"]
        fr = next(
            f for f in srs_content["functional_requirements"]
            if f["statement"] == corrected_answer
        )
        assert fr["status"] == "CONFIRMED"
        assert fr["approval_state"] == "APPROVED_BASELINE"
        assert fr["human_answer"] == corrected_answer
        assert fr["resolution_source"] == "question_answer"
        assert fr["resolved_question_id"] == page_q["id"]
        assert fr["original_question"] == page_q["text"]
        assert fr["approved_by"] == updated["approved_by"]
        approval_evidence = next(
            ev for ev in fr["evidence"] if ev.get("type") == "human_approval"
        )
        assert approval_evidence["answer"] == corrected_answer
        assert approval_evidence["question_id"] == page_q["id"]
        assert approval_evidence["question"] == page_q["text"]
        assert "quote" not in approval_evidence  # never fabricate a source quote
        tbd_questions = [t["question"] for t in srs_content["tbd_list"]]
        assert not any(page_q["text"].rstrip("?") in q for q in tbd_questions)
        assert not any("currencies and payment methods" in q.lower() for q in tbd_questions)
        assert not any("which pages should" in q.lower() for q in tbd_questions)
        # No duplicate unresolved decisions: TBD questions are unique.
        normalized_tbds = [q.lower().strip() for q in tbd_questions]
        assert len(normalized_tbds) == len(set(normalized_tbds))
        srs_blob = json.dumps(srs_content, ensure_ascii=False)
        assert corrected_answer in srs_blob
        assert page_q["text"] in srs_blob  # retained separately as provenance
        assert srs_content["validation"]["passed"] is True, srs_content["validation"]
        checks = {c["name"]: c for c in srs_content["validation"]["checks"]}
        assert checks["functional_requirements_evidence_supported"]["passed"] is True
        assert checks["functional_requirements_confirmed_in_scope"]["passed"] is True

        approved_srs = client.post(f"/api/projects/{rid}/srs/{srs['id']}/approve")
        assert approved_srs.status_code == 200, approved_srs.text
        assert approved_srs.json()["status"] == "approved"

        actions = [event["action"] for event in client.get(f"/api/requests/{rid}/audit").json()]
        assert "missing_decision_confirmed_by_answer" in actions
        assert "brief_recomposed_from_answers" in actions
        assert "srs_generated" in actions and "srs_approved" in actions


def test_guided_answer_correction_supersedes_plan_answer_in_snapshot_and_srs():
    """The guided UI saves first answers through Plan Mode and corrections
    through the question endpoint. A corrected answer must replace the older
    PlanAnswer in the planning session, approved snapshot and SRS decisions."""
    with TestClient(app) as client:
        rid, analysis = _create_and_analyze(client, FIXTURE_A, "Guided answer sync probe")
        page_q = next(q for q in analysis["questions"] if "pages" in q["text"].lower())
        page_req = next(
            r for r in analysis["requirements"]
            if r["status"] == "missing" and "pages" in r["statement"].lower()
        )
        session_resp = client.post(f"/api/projects/{rid}/planning-sessions", json={})
        assert session_resp.status_code in (200, 201), session_resp.text
        session_id = session_resp.json()["id"]
        initial_answer = "Home, Menu, Contact and Order pages"
        corrected_answer = "Home, Menu, Contact, Order and Account pages"

        first = client.patch(
            f"/api/requests/{rid}/questions/{page_q['id']}",
            json={"answer": initial_answer},
        )
        assert first.status_code == 200, first.text
        posted = client.post(
            f"/api/projects/{rid}/planning-sessions/{session_id}/answers",
            json={"question_id": page_q["id"], "question": page_q["text"], "answer": initial_answer},
        )
        assert posted.status_code == 201, posted.text

        # Correction through the question endpoint without posting another
        # PlanAnswer, exactly as the guided Step 3 review flow behaves.
        correction = client.patch(
            f"/api/requests/{rid}/questions/{page_q['id']}",
            json={"answer": corrected_answer},
        )
        assert correction.status_code == 200, correction.text

        session = client.get(f"/api/projects/{rid}/planning-sessions/{session_id}")
        assert session.status_code == 200, session.text
        plan_answers = [a for a in session.json()["answers"] if a["question_id"] == page_q["id"]]
        assert plan_answers and plan_answers[-1]["answer"] == corrected_answer, plan_answers

        approved = _approve_baseline(client, rid)
        snapshot = approved["baseline"]["snapshot"]
        snap_answers = [a for a in snapshot["answers"] if a.get("question_id") == page_q["id"]]
        assert [a["answer"] for a in snap_answers] == [corrected_answer], snap_answers
        snap_req = next(r for r in snapshot["requirements"] if r["id"] == page_req["id"])
        assert snap_req["label"] == "Confirmed decision"
        assert snap_req["statement"] == corrected_answer

        generated = client.post(f"/api/projects/{rid}/srs/generate")
        assert generated.status_code == 201, generated.text
        content = generated.json()["content"]
        page_decisions = [
            d["text"] for d in content["decisions"]
            if page_q["text"].rstrip("?") in d["text"]
        ]
        assert page_decisions == [f"{page_q['text']} -> {corrected_answer}"], page_decisions
        assert initial_answer not in json.dumps(content["decisions"])
        assert not any(page_q["text"].rstrip("?") in t["question"] for t in content["tbd_list"])


def test_repeated_plan_mode_answers_keep_only_latest_in_snapshot_and_srs_decisions():
    with TestClient(app) as client:
        rid, analysis = _create_and_analyze(client, FIXTURE_A, "Plan answer history probe")
        page_q = next(q for q in analysis["questions"] if "pages" in q["text"].lower())
        session_resp = client.post(f"/api/projects/{rid}/planning-sessions", json={})
        assert session_resp.status_code in (200, 201), session_resp.text
        session_id = session_resp.json()["id"]
        old_answer = "Home, Menu, Contact and Order pages"
        new_answer = "Home, Menu, Contact, Order, Account and Support pages"
        for value in (old_answer, new_answer):
            response = client.post(
                f"/api/projects/{rid}/planning-sessions/{session_id}/answers",
                json={"question_id": page_q["id"], "question": page_q["text"], "answer": value},
            )
            assert response.status_code == 201, response.text

        approved = _approve_baseline(client, rid)
        snapshot = approved["baseline"]["snapshot"]
        snap_answers = [a for a in snapshot["answers"] if a.get("question_id") == page_q["id"]]
        assert [a["answer"] for a in snap_answers] == [new_answer], snap_answers

        generated = client.post(f"/api/projects/{rid}/srs/generate")
        assert generated.status_code == 201, generated.text
        decisions_blob = json.dumps(generated.json()["content"]["decisions"])
        assert new_answer in decisions_blob
        assert old_answer not in decisions_blob


def test_deferring_after_plan_answer_does_not_leave_stale_decision():
    with TestClient(app) as client:
        rid, analysis = _create_and_analyze(client, FIXTURE_A, "Plan answer deferral probe")
        page_q = next(q for q in analysis["questions"] if "pages" in q["text"].lower())
        session_resp = client.post(f"/api/projects/{rid}/planning-sessions", json={})
        assert session_resp.status_code in (200, 201), session_resp.text
        session_id = session_resp.json()["id"]
        stale_answer = "Home, Menu, Contact and Order pages"
        posted = client.post(
            f"/api/projects/{rid}/planning-sessions/{session_id}/answers",
            json={"question_id": page_q["id"], "question": page_q["text"], "answer": stale_answer},
        )
        assert posted.status_code == 201, posted.text
        deferred = client.patch(
            f"/api/requests/{rid}/questions/{page_q['id']}",
            json={"answer": "Decide later"},
        )
        assert deferred.status_code == 200, deferred.text

        approved = _approve_baseline(client, rid)
        snapshot = approved["baseline"]["snapshot"]
        assert not any(
            a.get("question_id") == page_q["id"] and stale_answer in str(a.get("answer"))
            for a in snapshot["answers"]
        )
        generated = client.post(f"/api/projects/{rid}/srs/generate")
        assert generated.status_code == 201, generated.text
        content = generated.json()["content"]
        assert stale_answer not in json.dumps(content["decisions"])
        assert any(page_q["text"].rstrip("?") in t["question"] for t in content["tbd_list"])
        deferred_req = next(
            r for r in snapshot["requirements"]
            if page_q["text"].rstrip("?") in str(r.get("original_question") or r.get("original_statement") or r.get("statement"))
        )
        assert deferred_req.get("label") == "Missing decision", deferred_req


def test_clearing_or_deferring_an_answer_reopens_the_linked_requirement_and_srs_decision():
    with TestClient(app) as client:
        rid, analysis = _create_and_analyze(client, FIXTURE_A, "Answer reopen probe")
        page_q = next(q for q in analysis["questions"] if "pages" in q["text"].lower())
        page_req = next(
            r for r in analysis["requirements"]
            if r["status"] == "missing" and "pages" in r["statement"].lower()
        )
        original_statement = page_req["statement"]
        first = client.patch(
            f"/api/requests/{rid}/questions/{page_q['id']}",
            json={"answer": "Home, Menu, Contact pages"},
        )
        assert first.status_code == 200, first.text
        confirmed_analysis = client.get(f"/api/requests/{rid}/analysis").json()
        confirmed_req = next(r for r in confirmed_analysis["requirements"] if r["id"] == page_req["id"])
        assert confirmed_req["label"] == "Confirmed decision"

        # Clearing the answer reopens the question and restores the original
        # open decision instead of leaving stale confirmed scope behind.
        cleared = client.patch(f"/api/requests/{rid}/questions/{page_q['id']}", json={"answer": ""})
        assert cleared.status_code == 200, cleared.text
        cleared_body = cleared.json()
        assert cleared_body["status"] == "open" and cleared_body["resolved"] is False
        assert cleared_body["answer"] == ""
        fresh = client.get(f"/api/requests/{rid}/analysis").json()
        reopened = next(r for r in fresh["requirements"] if r["id"] == page_req["id"])
        assert reopened["status"] == "missing"
        assert reopened["label"] == "Missing decision"
        assert reopened["statement"] == original_statement
        assert reopened["human_answer"] == ""
        assert reopened["resolution_source"] == ""
        assert reopened["resolved"] is False
        reopened_finding = next(f for f in fresh["findings"] if f["id"] == page_q["finding_id"])
        assert reopened_finding["resolved"] is False
        brief = client.get(f"/api/requests/{rid}/brief").json()["content"]
        assert f"- {original_statement} — To be confirmed" in brief["open_decisions"]
        assert "Home, Menu, Contact pages" not in brief["confirmed_scope"]
        assert "Home, Menu, Contact pages" not in brief["deliverables_checklist"]
        assert page_q["text"] in brief["clarification_questions"]

        # "Decide later" is a deferred answer, never a confirmation.
        deferred = client.patch(
            f"/api/requests/{rid}/questions/{page_q['id']}",
            json={"answer": "Decide later"},
        )
        assert deferred.status_code == 200, deferred.text
        fresh_deferred = client.get(f"/api/requests/{rid}/analysis").json()
        still_missing = next(r for r in fresh_deferred["requirements"] if r["id"] == page_req["id"])
        assert still_missing["status"] == "missing"
        assert still_missing["statement"] == original_statement
        assert still_missing["human_answer"] == ""
        assert still_missing["resolution_source"] == ""
        brief_deferred = client.get(f"/api/requests/{rid}/brief").json()["content"]
        assert f"- {original_statement} — To be confirmed" in brief_deferred["open_decisions"]
        assert "Decide later" not in brief_deferred["confirmed_scope"]

        # Approve and confirm the deferred decision stays an open SRS TBD (from
        # the baseline's open decision), while no answer is promoted.
        _approve_baseline(client, rid)
        srs = client.post(f"/api/projects/{rid}/srs/generate")
        assert srs.status_code == 201, srs.text
        content = srs.json()["content"]
        tbd_questions = [t["question"] for t in content["tbd_list"]]
        assert any(original_statement.rstrip("?") in q for q in tbd_questions)
        assert not any(fr["statement"] == "Decide later" for fr in content["functional_requirements"])
        assert "Decide later" not in json.dumps(content["decisions"])


# ---------------------------------------------------------------------------
# P1: calendar dates in Scope Ledger + tentative proposals + evidence
# ---------------------------------------------------------------------------


def _assert_exact_span(source: str, quote: str, start: object, end: object, context: str) -> None:
    assert quote, f"{context}: empty quote"
    assert isinstance(start, int) and isinstance(end, int), (context, start, end)
    assert 0 <= start < end <= len(source), (context, quote, start, end)
    assert source[start:end] == quote, (context, quote, source[start:end])


def _assert_scope_item_evidence(item: dict, baseline_text: str, reply_text: str) -> None:
    category = item["category"]
    baseline_quote = item.get("baseline_quote") or ""
    proposed_quote = item.get("proposed_quote") or ""
    if baseline_quote:
        _assert_exact_span(
            baseline_text, baseline_quote,
            item.get("baseline_start_char"), item.get("baseline_end_char"),
            f"{category} baseline quote",
        )
    elif category in {"removed", "modified", "unchanged"}:
        raise AssertionError(f"{category} item missing baseline quote: {item}")
    if proposed_quote:
        _assert_exact_span(
            reply_text, proposed_quote,
            item.get("proposed_start_char"), item.get("proposed_end_char"),
            f"{category} proposed quote",
        )
    elif category in {"added", "modified", "resolved", "still_unresolved"}:
        raise AssertionError(f"{category} item missing proposed quote: {item}")
    if category == "conflict":
        assert baseline_quote or proposed_quote, f"conflict item has no quote: {item}"

    evidence = item.get("evidence") or []
    assert evidence, f"{category} item has no evidence: {item}"
    reply_evidence = [e for e in evidence if e.get("side") == "reply" and (e.get("quote") or "")]
    baseline_evidence = [e for e in evidence if e.get("side") == "baseline" and (e.get("quote") or "")]
    if category in {"added", "modified", "resolved", "still_unresolved", "removed"}:
        assert reply_evidence, f"{category} item missing reply evidence: {item}"
    if category in {"removed", "modified", "unchanged", "conflict"}:
        assert baseline_evidence, f"{category} item missing baseline evidence: {item}"
    for entry in evidence:
        quote = entry.get("quote") or ""
        if not quote:
            continue
        side = entry.get("side")
        source = reply_text if side == "reply" else baseline_text
        _assert_exact_span(
            source, quote, entry.get("start_char"), entry.get("end_char"),
            f"{category} {side} evidence",
        )


def test_scope_ledger_tracks_calendar_date_change_and_tentative_clause():
    with TestClient(app) as client:
        rid, _analysis = _create_and_analyze(client, FIXTURE_F_BASELINE, "Scope date/tentative probe")
        _approve_baseline(client, rid)
        response = client.post(
            f"/api/requests/{rid}/replies",
            json={"text": FIXTURE_F_REPLY, "author_label": "Asha (client)"},
        )
        assert response.status_code == 201, response.text
        change_set = response.json()
        items = change_set["items"]
        summary = [(i["category"], i.get("baseline_statement"), i.get("proposed_statement")) for i in items]
        for item in items:
            _assert_scope_item_evidence(item, FIXTURE_F_BASELINE, FIXTURE_F_REPLY)

        # "Move launch to 1 July" changes the approved 15 June launch date.
        modified = [i for i in items if i["category"] == "modified"]
        assert len(modified) == 1, summary
        date_item = modified[0]
        assert "15 June" in (date_item.get("baseline_quote") or "")
        assert "1 July" in (date_item.get("proposed_quote") or "")
        assert "15 June" in (date_item.get("baseline_statement") or "")
        assert "1 July" in (date_item.get("proposed_statement") or "")
        assert date_item["change_type"] == "MODIFIED"
        assert "dates" in (date_item.get("impact", {}).get("changed_value_kinds") or [])
        assert date_item["decision"] == "pending"
        assert date_item["proposed_start_char"] == FIXTURE_F_REPLY.index("1 July")

        # The tentative loyalty proposal is unresolved, never confirmed scope.
        unresolved = [i for i in items if i["category"] == "still_unresolved"]
        assert len(unresolved) == 1, summary
        tentative = unresolved[0]
        assert "loyalty programme" in (tentative.get("proposed_quote") or "").lower()
        assert "loyalty programme" in (tentative.get("proposed_statement") or "").lower()
        assert tentative["proposed_quote"] == "We may consider a loyalty programme later"
        assert FIXTURE_F_REPLY[
            tentative["proposed_start_char"] : tentative["proposed_end_char"]
        ] == tentative["proposed_quote"]
        assert tentative["decision"] == "not_required"
        assert "tentative" in tentative["rationale"].lower() or "proposal" in tentative["rationale"].lower()
        assert tentative["impact"]["scope_effect"].lower().startswith("none")

        # No false quote-less still_unresolved items from domain-default missing
        # decisions, and the tentative clause is not an added scope item.
        assert all(i["category"] != "still_unresolved" or (i.get("proposed_quote") or "").strip() for i in items)
        added = [i for i in items if i["category"] == "added"]
        assert len(added) == 1, summary
        assert "customer reviews" in (added[0].get("proposed_quote") or "").lower()
        assert not any("loyalty" in str(i.get("proposed_statement") or "").lower() for i in added)
        resolved = [i for i in items if i["category"] == "resolved"]
        assert len(resolved) == 1 and "razorpay" in (resolved[0].get("proposed_statement") or "").lower()
        removed = [i for i in items if i["category"] == "removed"]
        assert len(removed) == 1 and "guest checkout" in (removed[0].get("baseline_statement") or "").lower()


# ---------------------------------------------------------------------------
# P0/P1: calendar date conflicts, corrections and unrelated event dates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", DATE_CONFLICT_CASES)
def test_calendar_launch_date_conflicts_are_flagged_and_asked(text: str):
    result = analyze(text, "Date conflict probe", "Asha")
    conflicts = [f for f in result["findings"] if f.get("type") == "conflict"]
    assert conflicts, [(f.get("type"), f.get("title")) for f in result["findings"]]
    conflict_quotes = [e.get("quote") or "" for f in conflicts for e in f.get("evidence", [])]
    joined_quotes = " ".join(conflict_quotes)
    assert "15 March" in joined_quotes and "30 March" in joined_quotes, conflict_quotes
    for conflict in conflicts:
        for entry in conflict.get("evidence", []):
            quote = entry.get("quote") or ""
            if quote:
                _assert_exact_span(text, quote, entry.get("start"), entry.get("end"), "conflict evidence")

    date_reqs = [
        r for r in result["requirements"]
        if r.get("type") == "date" and "March" in (r.get("quote") or "")
    ]
    assert len(date_reqs) >= 2, [(r.get("statement"), r.get("quote")) for r in result["requirements"]]
    assert all(r.get("conflict_flag") and r.get("status") != "confirmed" for r in date_reqs), date_reqs
    for req in date_reqs:
        _assert_exact_span(text, req["quote"], req.get("start_char"), req.get("end_char"), "date requirement")

    questions = result.get("questions", [])
    texts = [q.get("text", "") for q in questions]
    assert len(texts) == len(set(texts)), f"duplicate conflict questions: {texts}"
    joined_questions = " ".join(texts).lower()
    assert "15 march" in joined_questions and "30 march" in joined_questions, texts


@pytest.mark.parametrize(
    "text",
    [
        "The website must launch on 15 March. The launch date was moved to 30 March.",
        "The website must launch on 15 March. Actually, the website must launch on 30 March.",
    ],
)
def test_explicit_calendar_date_correction_supersedes_the_earlier_date(text: str):
    result = analyze(text, "Date correction probe", "Asha")
    assert not [f for f in result.get("findings", []) if f.get("type") == "conflict"], result["findings"]

    date_reqs = [r for r in result["requirements"] if r.get("type") == "date" and "March" in (r.get("quote") or "")]
    assert len(date_reqs) >= 2, [(r.get("statement"), r.get("quote"), r.get("status")) for r in date_reqs]
    confirmed_dates = [r for r in date_reqs if r.get("status") == "confirmed"]
    assert len(confirmed_dates) == 1, [(r.get("statement"), r.get("quote"), r.get("status")) for r in date_reqs]
    assert "30 March" in (confirmed_dates[0].get("quote") or "")
    old_dates = [r for r in date_reqs if "15 March" in (r.get("quote") or "")]
    assert old_dates and all(r.get("status") != "confirmed" and not r.get("conflict_flag") for r in old_dates)
    assert all(r.get("superseded") is True for r in old_dates), old_dates
    assert "15 March" not in result["brief"]["confirmed_scope"]
    assert "30 March" in result["brief"]["confirmed_scope"]
    assert not any("authoritative" in q.get("text", "").lower() for q in result.get("questions", []))


def test_unrelated_event_and_handoff_dates_do_not_conflict_with_launch():
    text = (
        "The client will provide photos by 15 March. "
        "The team review meeting is on 20 March. "
        "The website must launch on 30 March."
    )
    result = analyze(text, "Event dates probe", "Asha")
    assert not [f for f in result.get("findings", []) if f.get("type") == "conflict"], result["findings"]
    date_reqs = [r for r in result["requirements"] if r.get("type") == "date"]
    quotes = {r.get("quote") for r in date_reqs}
    assert {"15 March", "20 March", "30 March"} <= quotes, quotes
    assert all(r.get("status") == "confirmed" and not r.get("conflict_flag") for r in date_reqs), date_reqs
    for req in date_reqs:
        _assert_exact_span(text, req["quote"], req.get("start_char"), req.get("end_char"), "event date")
    assert not any(
        q.get("text", "").lower().find("authoritative") >= 0 for q in result.get("questions", [])
    )

    single = analyze("Launch on 15 March.", "Single date probe", "Asha")
    single_dates = [r for r in single["requirements"] if r.get("type") == "date"]
    assert len(single_dates) == 1 and single_dates[0]["status"] == "confirmed"
    assert single_dates[0]["quote"] == "15 March"
    assert not [f for f in single.get("findings", []) if f.get("type") == "conflict"]


# ---------------------------------------------------------------------------
# P1: question dedupe collision + relevant answer options
# ---------------------------------------------------------------------------


def test_quickly_question_survives_launch_tag_collision_and_options_are_relevant():
    result = analyze(FIXTURE_A, "Question quality probe", "Asha")
    questions = result.get("questions", [])
    texts = [q.get("text", "") for q in questions]
    lowered = [t.lower() for t in texts]
    assert len(texts) == len(set(texts)), f"duplicate questions: {texts}"
    # The "quickly" question asks for a launch date/speed target and must not
    # be folded into the pages-at-launch question by a launch keyword.
    assert any("quickly" in t and ("launch" in t or "speed" in t) for t in lowered), texts
    assert any("pages" in t for t in lowered), texts
    assert len({q.get("finding_id") for q in questions if q.get("finding_id")}) == len(
        [q for q in questions if q.get("finding_id")]
    )
    assert any(r.get("status") == "unclear" and r.get("quote") == "quickly" for r in result["requirements"])

    currency_options = _options_for("Which currencies and payment methods must be supported?")
    currency_joined = " ".join(currency_options).lower()
    assert any(term in currency_joined for term in ("inr", "usd", "upi", "card", "netbanking"))
    assert not any(provider in currency_joined for provider in ("razorpay", "stripe", "paypal"))
    method_options = _options_for("Which payment provider or methods should be supported?")
    method_joined = " ".join(method_options).lower()
    assert not any(provider in method_joined for provider in ("razorpay", "stripe", "paypal"))
    assert any(term in method_joined for term in ("inr", "usd", "upi", "card", "netbanking", "wallet"))
    # A provider-only question may still offer provider choices.
    assert "Razorpay" in _options_for("Which payment provider should be used?")

    design_options = _options_for("What does modern mean? Any reference sites or brand guidelines?")
    design_joined = " ".join(design_options).lower()
    assert any(term in design_joined for term in ("reference", "brand", "style", "guideline", "visual"))
    assert design_options != ["Yes", "No", "Decide later"]
    quickly_options = _options_for(
        "Does “quickly” mean a launch date or a speed target, and what exact value applies?"
    )
    quickly_joined = " ".join(quickly_options).lower()
    assert ("launch date" in quickly_joined or "deadline" in quickly_joined) and "speed" in quickly_joined


# ---------------------------------------------------------------------------
# P1: multilingual actor pairing, exclusions, conditions, Unicode offsets
# ---------------------------------------------------------------------------


def _actor_pairs(result: dict) -> set[tuple[object, object, object]]:
    return {
        (r.get("actor"), r.get("action"), r.get("object"))
        for r in result.get("requirements", [])
        if r.get("actor") and r.get("action")
    }


def _assert_all_offsets_exact(text: str, result: dict) -> int:
    checked = 0
    for req in result.get("requirements", []):
        quote = req.get("quote") or ""
        if not quote:
            assert req.get("status") == "missing", req
            continue
        _assert_exact_span(text, quote, req.get("start_char"), req.get("end_char"), "requirement quote")
        checked += 1
        for entry in req.get("evidence") or []:
            if entry.get("quote") and isinstance(entry.get("start"), int):
                _assert_exact_span(text, entry["quote"], entry["start"], entry["end"], "requirement evidence")
    for finding in result.get("findings", []):
        for entry in finding.get("evidence") or []:
            if entry.get("quote") and isinstance(entry.get("start"), int):
                _assert_exact_span(text, entry["quote"], entry["start"], entry["end"], "finding evidence")
    assert checked > 0
    return checked


def _condition_requirement(result: dict, needle: str, thresholds: tuple[str, ...]) -> dict:
    matches = [
        r for r in result.get("requirements", [])
        if r.get("condition")
        and needle in r["condition"]
        and any(threshold in r["condition"] for threshold in thresholds)
    ]
    assert matches, [
        (r.get("statement"), r.get("condition"), r.get("quote")) for r in result.get("requirements", [])
    ]
    return matches[0]


def _assert_public_privacy_exclusion(text: str, result: dict, *, profile: bool) -> dict:
    exclusions = [
        r for r in result.get("requirements", [])
        if r.get("exclusion") is True and "phone" in (r.get("statement") or "").lower()
    ]
    assert exclusions, [(r.get("statement"), r.get("quote"), r.get("exclusion")) for r in result.get("requirements", [])]
    req = exclusions[0]
    if profile:
        assert "profile" in (req.get("statement") or "").lower(), req.get("statement")
    assert req.get("status") == "confirmed"
    assert text[req["start_char"] : req["end_char"]] == req["quote"]
    raw_slice = text[req["start_char"] : req["end_char"]].lower()
    assert "phone" in raw_slice or "फोन" in raw_slice or "फ़ोन" in raw_slice
    if profile:
        assert "profile" in (req.get("quote") or "").lower() or "प्रोफ़ाइल" in (req.get("quote") or "") or "प्रोफाइल" in (req.get("quote") or "")
    positive_confirmed = [
        r for r in result.get("requirements", [])
        if r.get("status") == "confirmed" and not r.get("exclusion")
    ]
    assert not any(
        "phone" in (r.get("statement") or "").lower() or "profile" in (r.get("statement") or "").lower()
        for r in positive_confirmed
    ), [r.get("statement") for r in positive_confirmed]
    assert "phone" in result["brief"]["out_of_scope"].lower()
    if profile:
        assert "profile" in result["brief"]["out_of_scope"].lower()
    assert "phone" not in result["brief"]["confirmed_scope"].lower()
    if profile:
        assert "profile" not in result["brief"]["confirmed_scope"].lower()
    return req


def test_english_admin_manages_user_records_without_polluted_user_duty():
    result = analyze(FIXTURE_B, "Admin user records", "Asha")
    _assert_all_offsets_exact(FIXTURE_B, result)
    pairs = _actor_pairs(result)
    assert ("Admin", "manage", "courses") in pairs, pairs
    assert ("Admin", "manage", "user records") in pairs, pairs
    statements = [r.get("statement") for r in result["requirements"] if r.get("status") == "confirmed"]
    assert "Admin manages user records" in statements, statements
    assert not any("User records" == s for s in statements)
    assert not any(r.get("actor") == "User" and r.get("action") == "mark" for r in result["requirements"])


def test_marathi_actor_pairing_condition_and_public_phone_exclusion():
    result = analyze(FIXTURE_C, "Marathi school", "Asha")
    assert result["language"]["code"] == "mr"
    _assert_all_offsets_exact(FIXTURE_C, result)
    pairs = _actor_pairs(result)
    assert ("Teacher", "mark", "attendance") in pairs, pairs
    assert ("Student", "view", "results") in pairs, pairs
    for wrong in (
        ("Teacher", "mark", "courses"),
        ("Student", "mark", "attendance"),
        ("Student", "mark", "courses"),
        ("Teacher", "view", "courses"),
    ):
        assert wrong not in pairs, (wrong, pairs)
    conditional = _condition_requirement(result, "उपस्थिती", ("७५", "75"))
    assert conditional["quote"] in FIXTURE_C
    _assert_public_privacy_exclusion(FIXTURE_C, result, profile=False)


def test_hindi_actor_pairing_condition_and_public_phone_profile_exclusion():
    result = analyze(FIXTURE_D, "Hindi school", "Asha")
    assert result["language"]["code"] == "hi"
    _assert_all_offsets_exact(FIXTURE_D, result)
    pairs = _actor_pairs(result)
    assert ("Teacher", "mark", "attendance") in pairs, pairs
    assert ("Student", "view", "results") in pairs, pairs
    conditional = _condition_requirement(result, "उपस्थिति", ("७५", "75"))
    assert conditional["quote"] in FIXTURE_D
    _assert_public_privacy_exclusion(FIXTURE_D, result, profile=True)


def test_hinglish_actor_pairing_condition_and_public_phone_profile_exclusion():
    result = analyze(FIXTURE_E, "Hinglish school", "Asha")
    assert result["language"]["code"] == "mixed"
    _assert_all_offsets_exact(FIXTURE_E, result)
    pairs = _actor_pairs(result)
    assert ("Teacher", "mark", "attendance") in pairs, pairs
    assert ("Student", "view", "results") in pairs, pairs
    assert ("Admin", "manage", "courses") in pairs, pairs
    assert not any(action == "manage" and obj == "profile" for _a, action, obj in pairs), pairs
    assert not any("admin manages profile" in (r.get("statement") or "").lower() for r in result["requirements"])
    conditional = _condition_requirement(result, "attendance", ("75", "७५"))
    assert conditional["quote"] in FIXTURE_E
    _assert_public_privacy_exclusion(FIXTURE_E, result, profile=True)


def test_marathi_relative_clause_does_not_inherit_the_previous_actor_action():
    text = (
        "शाळेसाठी पोर्टल बनवा. शिक्षक उपस्थिती नोंदवतात आणि विद्यार्थ्यांना अभ्यासक्रम पाहता यावा. "
        "पालकांना सूचना पाठवा जेव्हा विद्यार्थ्याची उपस्थिती ७५% पेक्षा कमी असेल. "
        "सार्वजनिक फोन नंबर दाखवू नका. 🙂"
    )
    result = analyze(text, "Marathi relative clause", "Asha")
    checked = _assert_all_offsets_exact(text, result)
    assert checked >= 4
    pairs = _actor_pairs(result)
    assert ("Teacher", "mark", "attendance") in pairs, pairs
    assert ("Student", "view", "courses") in pairs, pairs
    assert ("Teacher", "mark", "courses") not in pairs, pairs
    assert ("Student", "mark", "attendance") not in pairs, pairs
    duty = next(r for r in result["requirements"] if (r.get("actor"), r.get("action"), r.get("object")) == ("Student", "view", "courses"))
    assert duty["quote"] == "विद्यार्थ्यांना अभ्यासक्रम पाहता यावा"
    assert text[duty["start_char"] : duty["end_char"]] == duty["quote"]
    _condition_requirement(result, "उपस्थिती", ("७५", "75"))
    _assert_public_privacy_exclusion(text, result, profile=False)
    assert "🙂" in text


def test_generated_test_runner_decodes_utf8_output_on_windows(tmp_path):
    """Node's test reporter prints UTF-8 glyphs; captured test output must not be mojibaked."""
    import sys

    from app.services import app_builder

    code = "import sys; sys.stdout.buffer.write('\\u2714 5 tests passed\\n'.encode('utf-8'))"
    result = app_builder._run_command([sys.executable, "-c", code], tmp_path, 30)
    assert result["ok"] is True, result
    assert "\u2714 5 tests passed" in result["stdout"], result["stdout"]
    assert "\u00e2\u0153" not in result["stdout"], result["stdout"]
