"""Round 3 master repair Phase 1: CORE-010, CORE-011, CORE-013, CORE-014."""

from __future__ import annotations

import copy
import json

from fastapi.testclient import TestClient

from app.database import init_db
from app.main import app
from app.services.brief import merge_text_3way
from app.services.pipeline import analyze
from app.services.question_rules import apply_answer_rules, match_rule
from app.services.risk import apply_radar_caps, evaluate_radar, explain_radar, score_radar
from evaluations.e2e_harness.common import MELODYLEARN, SMARTBUDGET

init_db()


def _create_and_analyze(client: TestClient, text: str, title: str = "Phase 1 probe") -> tuple[str, dict]:
    created = client.post(
        "/api/requests",
        json={"title": title, "client_name": "Asha", "text": text},
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]
    analysed = client.post(f"/api/requests/{request_id}/analyze")
    assert analysed.status_code == 200, analysed.text
    return request_id, analysed.json()


# ---------------------------------------------------------------------------
# CORE-010: deterministic, versioned Risk Radar explanation
# ---------------------------------------------------------------------------


def test_radar_explanation_is_deterministic_and_matches_numeric_scores():
    requirements = [
        {"id": "r1", "status": "confirmed", "conflict_flag": False, "evidence": [{"source": "client_brief"}]},
        {"id": "r2", "status": "unclear", "conflict_flag": False, "evidence": [{"source": "client_brief"}]},
        {"id": "r3", "status": "missing", "conflict_flag": True, "evidence": []},
    ]
    findings = [
        {"id": "f_vague", "type": "vague_term"},
        {"id": "f_conflict", "type": "conflict"},
        {"id": "f_missing", "type": "missing_decision"},
        {"id": "f_gap", "type": "acceptance_gap"},
        {"id": "f_resolved", "type": "missing_decision", "resolved": True},
    ]
    scores, explanation = evaluate_radar(requirements, findings)
    assert scores == score_radar(requirements, findings)
    assert explanation["formula_version"] == "radar-v1"
    assert explanation["generated_by"] == "deterministic"
    assert set(explanation["score_components"]) == {
        "scope_confidence", "evidence_coverage", "decision_readiness", "requirement_stability",
    }
    assert [dimension["key"] for dimension in explanation["dimensions"]] == [
        "scope_confidence", "evidence_coverage", "decision_readiness", "requirement_stability",
    ]
    # Formula transparency: every deduction is backed by counts and linked IDs.
    assert scores["scope_confidence"] == 100 - 8 - 15 - 6
    assert scores["decision_readiness"] == 100 - 6 - 8  # resolved finding excluded
    assert scores["requirement_stability"] == 100 - 20 - 5 - 10
    first = {component["label"]: component for component in explanation["score_components"]["scope_confidence"]}
    assert first["Vague-term findings"]["finding_ids"] == ["f_vague"]
    assert first["Conflict findings"]["delta"] == -15
    assert first["Unclear requirements"]["requirement_ids"] == ["r2"]
    decision = {component["label"]: component for component in explanation["score_components"]["decision_readiness"]}
    assert decision["Missing-decision findings"]["finding_ids"] == ["f_missing"]
    assert decision["Missing requirements"]["requirement_ids"] == ["r3"]
    assert explanation["inputs"]["resolved_finding_count"] == 1
    assert explanation["why"] and explanation["recommended_actions"]
    assert explanation == explain_radar(requirements, findings)
    assert json.dumps(explanation, sort_keys=True) == json.dumps(
        evaluate_radar(copy.deepcopy(requirements), copy.deepcopy(findings))[1], sort_keys=True
    )


def test_radar_explanation_records_guardrail_caps_consistently():
    scores, explanation = evaluate_radar(
        [{"id": "r1", "status": "confirmed", "conflict_flag": False, "evidence": [{"source": "client_brief"}]}],
        [],
    )
    capped, capped_expl = apply_radar_caps(
        scores, explanation, {"scope_confidence": 20, "decision_readiness": 35}, "Too underspecified."
    )
    assert capped["scope_confidence"] == 20
    dim = next(d for d in capped_expl["dimensions"] if d["key"] == "scope_confidence")
    assert dim["score"] == 20 and dim["raw_score"] == 100
    assert dim["applied_cap"]["cap"] == 20
    assert any("Capped from 100 to 20" in reason for reason in dim["why"])
    assert capped_expl["applied_caps"][0]["reason"] == "Too underspecified."


def test_analysis_api_exposes_radar_explanation_linked_to_analysis_ids():
    with TestClient(app) as client:
        _, analysis = _create_and_analyze(client, SMARTBUDGET, "Radar API probe")
        assert analysis["radar_explanation"]["formula_version"] == "radar-v1"
        dims = {dim["key"]: dim for dim in analysis["radar_explanation"]["dimensions"]}
        assert dims["scope_confidence"]["score"] == analysis["radar"]["scope_confidence"]
        assert dims["decision_readiness"]["score"] == analysis["radar"]["decision_readiness"]
        missing_ids = {r["id"] for r in analysis["requirements"] if r["status"] == "missing"}
        missing_finding_ids = {f["id"] for f in analysis["findings"] if f["type"] == "missing_decision"}
        decision = {c["label"]: c for c in dims["decision_readiness"]["components"]}
        assert set(decision["Missing requirements"]["requirement_ids"]) <= missing_ids
        assert set(decision["Missing-decision findings"]["finding_ids"]) <= missing_finding_ids
        assert analysis["radar_explanation"]["recommended_actions"]


# ---------------------------------------------------------------------------
# CORE-011: requirement-ID-based dependency edges with provenance/evidence/reason
# ---------------------------------------------------------------------------


def test_order_confirmation_stock_update_dependency_is_requirement_id_based():
    text = (
        "For an e-commerce store: Customers place orders; sellers manage stock; "
        "the system updates stock when an order is confirmed."
    )
    result = analyze(text, "Dependency probe", "Probe Client")
    requirement_ids = {r["id"] for r in result["requirements"]}
    deps = result["dependencies"]
    assert deps, "expected at least the order-confirmation -> stock-update edge"
    for dep in deps:
        assert dep["from_requirement_id"] in requirement_ids
        assert dep["to_requirement_id"] in requirement_ids
        assert dep["from_requirement_id"] != dep["to_requirement_id"]
        assert dep["provenance"]
        assert dep["reason"] and dep["explanation"]
        assert dep["evidence"], "edge must carry client evidence"
        assert dep["from_requirement"] == next(
            r["statement"] for r in result["requirements"] if r["id"] == dep["from_requirement_id"]
        )
        assert dep["to_decision"] == next(
            r["statement"] for r in result["requirements"] if r["id"] == dep["to_requirement_id"]
        )
    stock_edge = next(
        d for d in deps
        if "order" in d["from_requirement"].lower()
        and ("stock" in d["to_decision"].lower() or "inventory" in d["to_decision"].lower())
    )
    assert stock_edge["kind"] == "explicit"
    assert stock_edge["provenance"] == "explicit_client_statement"
    assert "order is confirmed" in stock_edge["reason"].lower()
    assert any("order is confirmed" in e["quote"].lower() for e in stock_edge["evidence"])
    assert not any(
        d["from_requirement"] == "ecommerce" or "which pages should" in d["to_decision"].lower()
        for d in deps
    )


def test_every_analysis_dependency_edge_is_id_anchored():
    for text in (
        SMARTBUDGET,
        MELODYLEARN,
        "Create an online store with products, cart, checkout, product search, user login and an admin dashboard.",
    ):
        result = analyze(text, "Dependency contract probe")
        requirement_ids = {r["id"] for r in result["requirements"]}
        for dep in result["dependencies"]:
            assert dep["from_requirement_id"] in requirement_ids
            assert dep["to_requirement_id"] in requirement_ids
            assert dep["provenance"] and dep["reason"] and dep["evidence"]


# ---------------------------------------------------------------------------
# CORE-013: deterministic conditional follow-ups, retirement, idempotency, history
# ---------------------------------------------------------------------------


def _questions(result: dict) -> list[dict]:
    return result["questions"]


def test_live_class_yes_creates_deterministic_followups_and_is_idempotent():
    result = analyze(MELODYLEARN, "Conditional unit probe", "Asha")
    questions = result["questions"]
    target = next(q for q in questions if "live class" in q["text"].lower())
    assert match_rule(target["text"]).rule_id == "live_classes_mode"
    yes = apply_answer_rules(questions, target["id"], "Yes", timestamp="2026-12-25T10:00:00+00:00", actor="Asha")
    assert yes["changed"] is True and yes["classification"] == "yes"
    assert len(yes["follow_up_ids"]) == 3
    follow_ups = [q for q in questions if q["id"] in yes["follow_up_ids"]]
    assert len(follow_ups) == 3
    joined = " ".join(q["text"].lower() for q in follow_ups)
    for term in ("schedul", "availability", "deliver"):
        assert term in joined
    for child in follow_ups:
        assert child["parent_question_id"] == target["id"]
        assert child["lineage"]["triggered_by_question_id"] == target["id"]
        assert child["lineage"]["branch"] == "yes"
        assert child["status"] == "open"
    assert target["status"] == "answered" and target["resolved"] is True
    assert target["follow_up_state"] == "follow_ups_created"
    assert target["answer_revision"] == 1 and len(target["answer_history"]) == 1
    assert target["follow_up_ids"] == yes["follow_up_ids"]

    count = len(questions)
    again = apply_answer_rules(questions, target["id"], "  yes  ", timestamp="2026-12-25T10:01:00+00:00", actor="Asha")
    assert again["changed"] is False and again["outcome"] == "unchanged"
    assert len(questions) == count
    assert len(target["answer_history"]) == 1
    assert target["answer_revision"] == 1


def test_live_class_no_retires_with_reason_and_reanswer_reconciles_branch():
    result = analyze(MELODYLEARN, "Conditional no probe", "Asha")
    questions = result["questions"]
    target = next(q for q in questions if "live class" in q["text"].lower())
    no = apply_answer_rules(questions, target["id"], "No", timestamp="2026-12-25T10:00:00+00:00", actor="Asha")
    assert no["changed"] is True and no["classification"] == "no"
    assert no["follow_up_ids"] == []
    assert target["status"] == "retired" and target["resolved"] is True
    assert target["follow_up_state"] == "retired"
    assert "no" in target["retired_reason"].lower() and "retired" in target["retired_reason"].lower()
    assert target["retired_at"] == "2026-12-25T10:00:00+00:00"
    assert not [q for q in questions if q["parent_question_id"] == target["id"]]

    # Re-answering YES reopens the conditional branch with the same deterministic IDs.
    yes = apply_answer_rules(questions, target["id"], "Yes", timestamp="2026-12-25T10:02:00+00:00", actor="Asha")
    assert yes["changed"] is True and yes["classification"] == "yes"
    assert len(yes["follow_up_ids"]) == 3
    assert target["status"] == "answered" and target["retired_reason"] == ""
    assert target["answer_revision"] == 2 and len(target["answer_history"]) == 2
    children = [q for q in questions if q["parent_question_id"] == target["id"]]
    assert len(children) == 3 and all(child["status"] == "open" for child in children)

    # Re-answering NO retires the unanswered follow-ups with lineage.
    no_again = apply_answer_rules(questions, target["id"], "No live classes", timestamp="2026-12-25T10:03:00+00:00", actor="Asha")
    assert no_again["classification"] == "no"
    assert set(no_again["retired_ids"]) == set(yes["follow_up_ids"])
    for child in children:
        assert child["status"] == "retired"
        assert child["follow_up_state"] == "parent_retired"
        assert target["id"] in child["retired_reason"]
    assert target["answer_revision"] == 3 and len(target["answer_history"]) == 3
    history_outcomes = [entry["outcome"] for entry in target["answer_history"]]
    assert history_outcomes == ["retired", "follow_ups_created", "retired"]


# ---------------------------------------------------------------------------
# CORE-013 + CORE-014 through the real HTTP API
# ---------------------------------------------------------------------------


def test_api_yes_followups_retirement_idempotency_and_audit():
    with TestClient(app) as client:
        rid, analysis = _create_and_analyze(client, MELODYLEARN, "API conditional probe")
        target = next(q for q in analysis["questions"] if "live class" in q["text"].lower())
        before_ids = {q["id"] for q in analysis["questions"]}
        before_brief = client.get(f"/api/requests/{rid}/brief").json()

        yes = client.patch(f"/api/requests/{rid}/questions/{target['id']}", json={"answer": "Yes"})
        assert yes.status_code == 200, yes.text
        yes_body = yes.json()
        assert yes_body["answer"] == "Yes"
        assert yes_body["follow_up_state"] == "follow_ups_created"
        assert len(yes_body["follow_up_ids"]) == 3
        assert len(yes_body["answer_history"]) == 1

        fresh = client.get(f"/api/requests/{rid}/analysis").json()
        new_questions = [q for q in fresh["questions"] if q["id"] not in before_ids]
        assert len(new_questions) == 3
        joined = " ".join(q["text"].lower() for q in new_questions)
        for term in ("schedul", "availability", "deliver"):
            assert term in joined
        assert all(q["parent_question_id"] == target["id"] for q in new_questions)
        assert fresh["summary"]["question_count"] == len(fresh["questions"])
        after_brief = client.get(f"/api/requests/{rid}/brief").json()
        assert after_brief["version"] == before_brief["version"] + 1
        assert after_brief["source"] == "question_answers" and after_brief["approved"] is False
        assert after_brief["parent_version"] == before_brief["version"]

        # Idempotent duplicate submission creates no extra follow-ups, history or version.
        repeat = client.patch(f"/api/requests/{rid}/questions/{target['id']}", json={"answer": "Yes"})
        assert repeat.status_code == 200
        assert repeat.json()["answer_revision"] == 1
        assert len(repeat.json()["answer_history"]) == 1
        assert len(client.get(f"/api/requests/{rid}/analysis").json()["questions"]) == len(fresh["questions"])
        assert client.get(f"/api/requests/{rid}/brief").json()["version"] == after_brief["version"]

        # Re-answer NO: parent and unanswered follow-ups retire with reasons.
        no = client.patch(f"/api/requests/{rid}/questions/{target['id']}", json={"answer": "No live classes"})
        assert no.status_code == 200, no.text
        no_body = no.json()
        assert no_body["status"] == "retired"
        assert no_body["follow_up_state"] == "retired"
        assert no_body["retired_reason"]
        assert no_body["answer_revision"] == 2
        assert [entry["outcome"] for entry in no_body["answer_history"]] == ["follow_ups_created", "retired"]
        after_no = client.get(f"/api/requests/{rid}/analysis").json()["questions"]
        children = [q for q in after_no if q["parent_question_id"] == target["id"]]
        assert children and all(q["status"] == "retired" and q["follow_up_state"] == "parent_retired" for q in children)

        audits = client.get(f"/api/requests/{rid}/audit").json()
        actions = [event["action"] for event in audits]
        assert "question_answered" in actions
        assert "conditional_followups_created" in actions
        assert "question_retired" in actions
        answered_event = next(e for e in reversed(audits) if e["action"] == "question_answered")
        detail = answered_event.get("detail") or {}
        if isinstance(detail, str):
            detail = json.loads(detail)
        assert detail["question_id"] == target["id"]
        assert detail["answer_revision"] == 2
        retired_event = next(e for e in reversed(audits) if e["action"] == "question_retired")
        retired_detail = retired_event.get("detail") or {}
        if isinstance(retired_detail, str):
            retired_detail = json.loads(retired_detail)
        assert target["id"] in retired_detail["question_ids"]
        assert retired_detail["reason"]


def test_api_answer_confirms_linked_missing_decision_and_recomposes_brief():
    with TestClient(app) as client:
        rid, analysis = _create_and_analyze(client, SMARTBUDGET, "API brief recompose probe")
        before_brief = client.get(f"/api/requests/{rid}/brief").json()
        target = next(q for q in analysis["questions"] if "currency" in q["text"].lower())
        requirement = next(
            r for r in analysis["requirements"]
            if r["status"] == "missing" and "currency" in r["statement"].lower()
        )
        assert requirement["statement"] not in before_brief["content"]["deliverables_checklist"]
        before_radar = analysis["radar"]

        response = client.patch(
            f"/api/requests/{rid}/questions/{target['id']}",
            json={"answer": "INR (Indian Rupee)"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["linked_requirement_id"] == requirement["id"]
        assert body["status"] == "answered" and body["resolved"] is True
        assert len(body["answer_history"]) == 1

        fresh = client.get(f"/api/requests/{rid}/analysis").json()
        updated_req = next(r for r in fresh["requirements"] if r["id"] == requirement["id"])
        assert updated_req["status"] == "confirmed"
        assert updated_req["evidence_status"] == "human_approved"
        assert updated_req["human_answer"] == "INR (Indian Rupee)"
        assert updated_req["resolution_source"] == "question_answer"
        linked_finding = next(f for f in fresh["findings"] if f["id"] == target["finding_id"])
        assert linked_finding["resolved"] is True
        assert linked_finding["resolution"] == "human_approved"
        assert fresh["summary"]["missing_count"] == analysis["summary"]["missing_count"] - 1
        assert fresh["summary"]["confirmed_count"] == analysis["summary"]["confirmed_count"] + 1
        assert fresh["summary"]["resolved_finding_count"] >= 1
        # SMARTBUDGET starts from a clamped decision_readiness of 0 (many open
        # decisions), so one answer cannot lift the clamped number above 0.
        # The explanation must still prove the resolved finding was excluded:
        # inputs and per-component counts both shrink by exactly one, and the
        # open-decision explanation references the remaining IDs only.
        inputs = fresh["radar_explanation"]["inputs"]
        before_inputs = analysis["radar_explanation"]["inputs"]
        assert inputs["resolved_finding_count"] == before_inputs["resolved_finding_count"] + 1
        assert inputs["finding_counts"].get("missing_decision", 0) == before_inputs["finding_counts"].get("missing_decision", 0) - 1
        assert inputs["status_counts"].get("missing", 0) == before_inputs["status_counts"].get("missing", 0) - 1
        assert inputs["status_counts"].get("confirmed", 0) == before_inputs["status_counts"].get("confirmed", 0) + 1
        explained = next(d for d in fresh["radar_explanation"]["dimensions"] if d["key"] == "decision_readiness")
        assert explained["score"] == fresh["radar"]["decision_readiness"]
        comp = {c["label"]: c for c in explained["components"]}
        assert target["finding_id"] not in comp["Missing-decision findings"]["finding_ids"]
        assert requirement["id"] not in comp["Missing requirements"]["requirement_ids"]
        before_comp = {
            c["label"]: c
            for c in next(
                d for d in analysis["radar_explanation"]["dimensions"] if d["key"] == "decision_readiness"
            )["components"]
        }
        assert before_comp["Missing-decision findings"]["count"] == comp["Missing-decision findings"]["count"] + 1
        assert before_comp["Missing requirements"]["count"] == comp["Missing requirements"]["count"] + 1
        assert explained.get("resolved_finding_count", 0) >= 1

        after_brief = client.get(f"/api/requests/{rid}/brief").json()
        assert after_brief["version"] == before_brief["version"] + 1
        assert after_brief["parent_version"] == before_brief["version"]
        assert after_brief["source"] == "question_answers"
        assert after_brief["approved"] is False
        content = after_brief["content"]
        # The human-approved answer is the confirmed scope item; the original
        # question wording stays on the requirement as provenance.
        assert updated_req["statement"] == "INR (Indian Rupee)"
        assert updated_req["original_statement"] == requirement["statement"]
        assert updated_req["original_question"] == target["text"]
        assert updated_req["statement"] in content["confirmed_scope"]
        assert updated_req["statement"] in content["deliverables_checklist"]
        assert requirement["statement"] not in content["open_decisions"]
        assert requirement["statement"] not in content["confirmed_scope"]
        # The answer is attached to the requirement, not fabricated into summary.
        assert "INR" not in content["project_summary"]

        # The linked requirement row in SQLite is updated too.
        requirement_update = client.patch(f"/api/requirements/{requirement['id']}", json={})
        assert requirement_update.status_code == 200
        assert requirement_update.json()["status"] == "confirmed"
        assert requirement_update.json()["evidence_status"] == "human_approved"

        audits = client.get(f"/api/requests/{rid}/audit").json()
        actions = [event["action"] for event in audits]
        assert "brief_recomposed_from_answers" in actions
        assert "missing_decision_confirmed_by_answer" in actions


def test_manual_brief_edits_survive_answer_recomposition_and_approved_baseline_is_immutable():
    with TestClient(app) as client:
        rid, analysis = _create_and_analyze(client, SMARTBUDGET, "API manual merge probe")
        initial = client.get(f"/api/requests/{rid}/brief").json()
        manual = dict(initial["content"])
        manual["approval_note"] = manual.get("approval_note", "") + "\nManual reviewer note: keep this exact line."
        manual["project_summary"] = "Manually curated executive summary."
        saved = client.patch(
            f"/api/requests/{rid}/brief",
            json={"content": manual, "base_version": initial["version"]},
        )
        assert saved.status_code == 200, saved.text
        manual_version = saved.json()["version"]

        target = next(q for q in analysis["questions"] if "currency" in q["text"].lower())
        answered = client.patch(
            f"/api/requests/{rid}/questions/{target['id']}",
            json={"answer": "INR"},
        )
        assert answered.status_code == 200, answered.text
        recomposed = client.get(f"/api/requests/{rid}/brief").json()
        assert recomposed["version"] == manual_version + 1
        assert recomposed["parent_version"] == manual_version
        assert recomposed["approved"] is False
        assert "Manual reviewer note: keep this exact line." in recomposed["content"]["approval_note"]
        assert recomposed["content"]["project_summary"] == "Manually curated executive summary."
        # Auto-generated sections still reflect the new answer.
        assert "- INR" in recomposed["content"]["confirmed_scope"]
        assert "- [ ] INR" in recomposed["content"]["deliverables_checklist"]
        assert "Currency and locale for the first release" not in recomposed["content"]["confirmed_scope"]

        # Earlier manual version is untouched.
        old_manual = client.get(f"/api/requests/{rid}/brief/versions/{manual_version}").json()
        assert "Manual reviewer note" in old_manual["content"]["approval_note"]
        assert "- INR" not in old_manual["content"]["confirmed_scope"]

        # Approve the current version, then answer another question.
        approved = client.post(f"/api/requests/{rid}/approve")
        assert approved.status_code == 200, approved.text
        approved_before = approved.json()
        assert approved_before["approved"] is True
        second = next(q for q in analysis["questions"] if "recurring" in q["text"].lower())
        second_answer = client.patch(
            f"/api/requests/{rid}/questions/{second['id']}",
            json={"answer": "Recurring transactions are supported"},
        )
        assert second_answer.status_code == 200, second_answer.text
        latest = client.get(f"/api/requests/{rid}/brief").json()
        assert latest["version"] == approved_before["version"] + 1
        assert latest["approved"] is False, "answers must create an unapproved child draft"
        assert latest["parent_version"] == approved_before["version"]
        assert latest["source"] == "question_answers"
        assert "Manual reviewer note: keep this exact line." in latest["content"]["approval_note"]
        # Approved baseline row is immutable: still approved, still no recurring-answer change.
        baseline_after = client.get(
            f"/api/requests/{rid}/brief/versions/{approved_before['version']}"
        ).json()
        assert baseline_after["approved"] is True
        assert baseline_after["content"] == approved_before["content"]
        assert "Recurring transactions are supported" not in baseline_after["content"]["confirmed_scope"]
        assert "Recurring transactions are supported" in latest["content"]["confirmed_scope"]
        assert "Support for recurring income and expenses" not in latest["content"]["open_decisions"]


def test_merge_text_3way_preserves_non_overlapping_manual_and_auto_edits():
    base = "- a\n- b\n- c"
    ours = "- a\n- b\n- c\n- manual"
    theirs = "- a\n- b changed\n- c"
    merged = merge_text_3way(base, ours, theirs)
    assert "- manual" in merged
    assert "- b changed" in merged
    assert "- b\n" not in merged + "\n"
    # Same-line conflict prefers the human edit.
    assert merge_text_3way("original", "manual edit", "auto update") == "manual edit"


def test_analysis_brief_uses_the_final_repaired_lists_and_answers_leave_no_stale_open_lines():
    """The saved brief must be auto-composed from the same final lists the API returns.

    The quality-repair pass can drop irrelevant missing decisions after the
    first brief composition. If the saved brief keeps those stale lines, the
    three-way merge on the first answer treats them as manual edits and keeps
    them forever. This test pins the exact baseline equality and follows
    several answers to make sure no stale or duplicate open-decision lines are
    ever re-admitted.
    """
    from app.services.brief import compose_brief

    with TestClient(app) as client:
        rid, analysis = _create_and_analyze(client, SMARTBUDGET, "Brief baseline consistency probe")
        brief = client.get(f"/api/requests/{rid}/brief").json()["content"]

        def _expected(fresh: dict) -> dict:
            return compose_brief(
                "Brief baseline consistency probe",
                "Asha",
                fresh["requirements"],
                fresh["questions"],
                fresh["radar"],
            )

        expected = _expected(analysis)
        for key in (
            "project_summary", "confirmed_scope", "open_decisions", "deliverables_checklist",
            "responsibilities", "clarification_questions", "approval_note", "risk_summary",
        ):
            assert brief[key] == expected[key], key
        # A missing decision dropped by repair must not survive in open_decisions.
        final_missing = {r["statement"] for r in analysis["requirements"] if r["status"] == "missing"}
        open_lines = [line for line in brief["open_decisions"].splitlines() if line.strip()]
        assert len(open_lines) == len(set(open_lines)), "open_decisions must not contain duplicate lines"
        # Every open line that names a decision must correspond to a still-open requirement.
        unclear_or_missing = {r["statement"] for r in analysis["requirements"] if r["status"] in {"unclear", "missing"}}
        for line in open_lines:
            body = line[2:].rsplit(" — To be confirmed", 1)[0]
            assert body in unclear_or_missing or any(body.startswith(stmt) for stmt in unclear_or_missing), line

        for needle in ("currency", "recurring", "account and profile"):
            fresh = client.get(f"/api/requests/{rid}/analysis").json()
            target = next(q for q in fresh["questions"] if needle in q["text"].lower())
            answered = client.patch(
                f"/api/requests/{rid}/questions/{target['id']}", json={"answer": "Confirmed by client"}
            )
            assert answered.status_code == 200, answered.text
            fresh = client.get(f"/api/requests/{rid}/analysis").json()
            saved = client.get(f"/api/requests/{rid}/brief").json()["content"]
            auto = _expected(fresh)
            for key in ("open_decisions", "confirmed_scope", "deliverables_checklist", "clarification_questions"):
                assert saved[key] == auto[key], f"{needle}: {key} drifted from the auto-composed brief"
            lines = [line for line in saved["open_decisions"].splitlines() if line.strip()]
            assert len(lines) == len(set(lines)), f"{needle}: duplicate open-decision lines after merge"
            confirmed = {r["statement"] for r in fresh["requirements"] if r["status"] == "confirmed"}
            for line in lines:
                body = line[2:].rsplit(" — To be confirmed", 1)[0]
                assert body not in confirmed, f"{needle}: confirmed requirement still in open_decisions"
            for req in fresh["requirements"]:
                if req.get("resolution_source") == "question_answer":
                    assert f"- {req['statement']}" not in saved["open_decisions"]
                    assert req["statement"] in saved["confirmed_scope"]
