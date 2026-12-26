"""Scope-ledger regression for the DOCX Round 3 SmartBudget replies (G4 / SCOPE-001..010).

Exercises the real HTTP API: approved SmartBudget baseline, a reply that adds a
previously unknown feature, removes a baseline item and changes a value, a
contradictory keep/remove reply, decision/finalize and immutable history.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.main import app
from tests.test_docx_scenarios import SMARTBUDGET


def _create_approved(client: TestClient) -> tuple[str, dict]:
    created = client.post(
        "/api/requests",
        json={"title": "SmartBudget", "client_name": "Asha", "text": SMARTBUDGET},
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]
    analyzed = client.post(f"/api/requests/{request_id}/analyze")
    assert analyzed.status_code == 200, analyzed.text
    approved = client.post(f"/api/requests/{request_id}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["version"] == 1
    return request_id, approved.json()


def _by_category(change_set: dict, category: str) -> list[dict]:
    return [item for item in change_set["items"] if item["category"] == category]


def test_smartbudget_reply_adds_removes_modifies_and_records_g4_fields():
    with TestClient(app) as client:
        request_id, _baseline = _create_approved(client)
        v1_before = client.get(f"/api/requests/{request_id}/brief/versions/1")
        assert v1_before.status_code == 200

        reply = (
            "Please add family expense sharing and remove savings goals. "
            "The budget period should be weekly instead of monthly."
        )
        response = client.post(
            f"/api/requests/{request_id}/replies",
            json={"text": reply, "author_label": "Asha (client)"},
        )
        assert response.status_code == 201, response.text
        change_set = response.json()
        assert change_set["status"] == "proposed"
        assert change_set["baseline_id"] == change_set["baseline_brief_id"]
        assert change_set["source_message_id"] == change_set["source_reply"]["id"]
        assert change_set["source_reply"]["body"] == reply
        assert change_set["project_id"]

        added = _by_category(change_set, "added")
        assert len(added) == 1, added
        family = added[0]
        assert family["change_type"] == "ADDED"
        assert family["proposed_value"] == "Family expense sharing"
        assert family["proposed_quote"] == "family expense sharing"
        assert reply[family["proposed_start_char"]:family["proposed_end_char"]] == "family expense sharing"
        assert family["evidence_quote"] == "family expense sharing"
        assert family["review_status"] == "PENDING" and family["decision"] == "pending"

        removed = _by_category(change_set, "removed")
        assert len(removed) == 1, removed
        assert removed[0]["change_type"] == "REMOVED"
        assert "savings goals" in removed[0]["old_value"].lower()
        sides = {entry["side"] for entry in removed[0]["evidence"]}
        assert sides == {"baseline", "reply"}
        reply_evidence = next(e for e in removed[0]["evidence"] if e["side"] == "reply")
        assert reply[reply_evidence["start_char"]:reply_evidence["end_char"]] == reply_evidence["quote"]

        modified = _by_category(change_set, "modified")
        assert len(modified) == 1, modified
        assert modified[0]["change_type"] == "MODIFIED"
        assert modified[0]["old_value"] == "Set monthly budgets"
        assert modified[0]["proposed_value"] == "Set weekly budgets"
        assert reply[modified[0]["proposed_start_char"]:modified[0]["proposed_end_char"]] == modified[0]["proposed_quote"]

        # Baseline item is still present in the approved v1 brief before finalize.
        v1_text = json.dumps(client.get(f"/api/requests/{request_id}/brief/versions/1").json()["content"])
        assert "savings goals" in v1_text.lower() and "monthly" in v1_text.lower()
        assert "family expense sharing" not in v1_text.lower()

        # Approve all decidable pending items and finalize -> immutable v2.
        pending = [item["id"] for item in change_set["items"] if item["decision"] == "pending"]
        accepted = client.post(
            f"/api/scope-changes/{change_set['id']}/decide",
            json={"item_ids": pending, "decision": "accept", "reason": "Confirmed by SmartBudget client reply."},
        )
        assert accepted.status_code == 200, accepted.text
        decided = accepted.json()
        decided_added = _by_category(decided, "added")[0]
        assert decided_added["review_status"] == "APPROVED"
        assert decided_added["reviewer_id"] and decided_added["reviewed_at"]

        finalized = client.post(
            f"/api/scope-changes/{change_set['id']}/finalize",
            json={"reason": "Client reply confirmed."},
        )
        assert finalized.status_code == 200, finalized.text
        result = finalized.json()
        assert result["status"] == "approved"
        assert result["result_version"] == 2
        assert result["result_brief"]["version"] == 2
        assert result["items"]
        for item in result["items"]:
            assert item["review_status"] in {"APPROVED", "REJECTED", "NOT_REQUIRED"}
            if item["decision"] == "accepted":
                assert item["version_id"] == result["result_brief_id"]
                assert item["audit_event_id"]

        v2_text = json.dumps(client.get(f"/api/requests/{request_id}/brief").json()["content"], ensure_ascii=False)
        assert "family expense sharing" in v2_text.lower()
        assert "weekly budgets" in v2_text.lower()
        assert "savings goals" not in v2_text.lower()
        # v1 stays readable and unchanged after v2 approval.
        v1_after = json.dumps(client.get(f"/api/requests/{request_id}/brief/versions/1").json()["content"])
        assert v1_after == v1_text

        # SCOPE-005: keep and remove the same feature -> conflict, both quotes,
        # no automatic resolution.
        contradiction = "Keep family expense sharing and remove family expense sharing."
        conflict_response = client.post(
            f"/api/requests/{request_id}/replies",
            json={"text": contradiction, "author_label": "Asha (client)"},
        )
        assert conflict_response.status_code == 201, conflict_response.text
        conflict_set = conflict_response.json()
        conflicts = _by_category(conflict_set, "conflict")
        assert len(conflicts) == 1, conflicts
        conflict = conflicts[0]
        assert conflict["change_type"] == "CONFLICT"
        assert conflict["decision"] == "not_required"
        quotes = [entry["quote"] for entry in conflict["evidence"]]
        assert any("Keep family expense sharing" in q for q in quotes), quotes
        assert any(q == "family expense sharing" for q in quotes), quotes
        first_reply_id = change_set["source_reply"]["id"]
        for entry in conflict["evidence"]:
            if entry["side"] == "reply":
                source = contradiction
            elif entry.get("message_id") == first_reply_id:
                source = reply
            else:
                assert not entry.get("message_id"), entry
                source = SMARTBUDGET
            assert source[entry["start_char"]:entry["end_char"]] == entry["quote"], entry
        # Conflict/reject path: rejecting the proposal keeps v2 approved and history intact.
        rejected = client.post(
            f"/api/scope-changes/{conflict_set['id']}/reject",
            json={"reason": "Contradictory request; ask the client to clarify."},
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["status"] == "rejected"
        assert client.get(f"/api/requests/{request_id}/brief").json()["version"] == 2
        changes = client.get(f"/api/requests/{request_id}/scope-changes").json()
        assert {row["status"] for row in changes} == {"approved", "rejected"}
        ledger = client.get(f"/api/requests/{request_id}/scope-ledger")
        assert ledger.status_code == 200
