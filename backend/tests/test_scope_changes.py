"""Round 3 Improvement 1 — Advanced Living Scope Ledger (end-to-end API tests).

These tests exercise the real HTTP API (with the legacy owner access context
from ``conftest.py``) against an isolated SQLite database.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app import models
from app.database import SessionLocal
from app.main import app

SHOP_BRIEF = (
    "We need an e-commerce website with product listings, shopping cart, online payments and order tracking. "
    "Customers can log in and register. Guest checkout is available. Delivery within 20 days. Budget is Rs 50,000. "
    "Which payment provider should be used?"
)
SHOP_REPLY = (
    "Please add a customer review page and a wishlist. Remove order tracking. "
    "The payment provider will be Razorpay. Delivery should be in 30 days. "
    "Refund rules are still to be decided."
)
HINDI_REPLY = "ऑर्डर ट्रैकिंग हटा दें। कस्टमर रिव्यू पेज जोड़ें। पेमेंट प्रोवाइडर Razorpay होगा। डिलीवरी 30 दिन में होगी।"
RESTAURANT_BRIEF = (
    "We need a restaurant website with an online menu and online ordering. "
    "Customers should be able to place orders and pay online. We have not yet selected the payment provider. "
    "Delivery should be within 10 days."
)


def _create_approved_request(client: TestClient, brief: str = SHOP_BRIEF, title: str = "Shop") -> tuple[str, dict]:
    created = client.post("/api/requests", json={"title": title, "client_name": "Asha", "text": brief})
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]
    analyzed = client.post(f"/api/requests/{request_id}/analyze")
    assert analyzed.status_code == 200, analyzed.text
    approved = client.post(f"/api/requests/{request_id}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["version"] == 1
    return request_id, approved.json()


def _items_by_category(change_set: dict, category: str) -> list[dict]:
    return [item for item in change_set["items"] if item["category"] == category]


def _items_by_statement(change_set: dict, fragment: str) -> list[dict]:
    needle = fragment.lower()
    return [
        item
        for item in change_set["items"]
        if needle in (item["baseline_statement"] or "").lower()
        or needle in (item["proposed_statement"] or "").lower()
    ]


def _brief_text(client: TestClient, request_id: str, version: int | None = None) -> str:
    if version is None:
        response = client.get(f"/api/requests/{request_id}/brief")
    else:
        response = client.get(f"/api/requests/{request_id}/brief/versions/{version}")
    assert response.status_code == 200, response.text
    return json.dumps(response.json()["content"], ensure_ascii=False)


def test_reply_creates_classified_change_set_and_baseline_is_immutable():
    with TestClient(app) as client:
        request_id, baseline = _create_approved_request(client)
        before_text = _brief_text(client, request_id)

        response = client.post(f"/api/requests/{request_id}/replies", json={"text": SHOP_REPLY, "author_label": "Asha (client)"})
        assert response.status_code == 201, response.text
        change_set = response.json()
        assert change_set["status"] == "proposed"
        assert change_set["baseline_version"] == 1
        assert change_set["parent_version"] in (None, "")
        assert change_set["source_reply"]["body"] == SHOP_REPLY
        assert change_set["source_reply"]["kind"] == "client_reply"
        assert change_set["source_reply"]["sequence"] == 2

        # Classification covers the seven ledger states present in this reply.
        assert change_set["counts_by_category"]["removed"] == 1
        assert change_set["counts_by_category"]["modified"] == 1
        assert change_set["counts_by_category"]["added"] == 2
        assert change_set["counts_by_category"]["resolved"] == 1
        assert change_set["counts_by_category"]["still_unresolved"] >= 1
        assert any(
            "refund rules are still to be decided" in item["proposed_quote"].lower()
            for item in _items_by_category(change_set, "still_unresolved")
        )
        assert len(_items_by_category(change_set, "unchanged")) >= 4

        removed = _items_by_category(change_set, "removed")[0]
        assert "order tracking" in removed["baseline_statement"].lower()
        assert removed["decision"] == "pending"
        assert removed["area"] == "scope"
        # Evidence carries both the baseline quote and the reply's removal target.
        sides = {entry["side"] for entry in removed["evidence"]}
        assert sides == {"baseline", "reply"}
        reply_evidence = next(entry for entry in removed["evidence"] if entry["side"] == "reply")
        assert SHOP_REPLY[reply_evidence["start_char"]:reply_evidence["end_char"]] == reply_evidence["quote"]

        modified = _items_by_category(change_set, "modified")[0]
        assert "20 days" in modified["baseline_statement"]
        assert "30 days" in modified["proposed_statement"]
        assert SHOP_REPLY[modified["proposed_start_char"]:modified["proposed_end_char"]] == modified["proposed_quote"]
        assert "schedule_impact" in modified["impact"] and "not estimated" not in modified["impact"]["schedule_impact"]
        assert "not estimated" in modified["impact"]["budget_impact"]

        added_text = " ".join(item["proposed_statement"] for item in _items_by_category(change_set, "added")).lower()
        assert "customer reviews" in added_text
        assert "wishlist" in added_text
        # The brief's open "Which payment provider should be used?" question is
        # resolved by the reply rather than double-counted as a new feature.
        resolved = _items_by_category(change_set, "resolved")
        assert len(resolved) == 1
        assert "payment provider" in resolved[0]["baseline_statement"].lower()
        assert "razorpay" in resolved[0]["proposed_statement"].lower()
        assert resolved[0]["decision"] == "pending"
        unresolved = _items_by_category(change_set, "still_unresolved")
        assert any("refund" in item["proposed_quote"].lower() for item in unresolved)
        for item in _items_by_category(change_set, "added"):
            assert item["decision"] == "pending"
            assert item["proposed_quote"] in SHOP_REPLY
            assert SHOP_REPLY[item["proposed_start_char"]:item["proposed_end_char"]] == item["proposed_quote"]
            assert item["rationale"]
            assert item["confidence"] > 0
            assert item["evidence"][0]["side"] == "reply"

        # Informational items can never be accepted or rejected.
        for item in _items_by_category(change_set, "unchanged") + _items_by_category(change_set, "still_unresolved"):
            assert item["decidable"] is False
            assert item["decision"] == "not_required"

        # The approved baseline was NOT altered by analysing the reply.
        assert _brief_text(client, request_id) == before_text
        versions = client.get(f"/api/requests/{request_id}/brief/versions").json()
        assert [row["version"] for row in versions] == [1]
        assert versions[0]["approved"] is True
        db = SessionLocal()
        try:
                briefs = db.query(models.Brief).filter(models.Brief.request_id == request_id).all()
                assert len(briefs) == 1
                assert briefs[0].version == 1
                assert json.loads(briefs[0].sections_json)
                # Analysis requirements for the request still describe baseline v1.
                rows = db.query(models.Requirement).filter(models.Requirement.request_id == request_id).all()
                assert any("order tracking" in (row.statement or "").lower() or "order tracking" in (row.quote or "").lower() for row in rows)
                assert not any("customer review" in (row.statement or "").lower() for row in rows)
        finally:
            db.close()


def test_messages_are_immutable_and_initial_message_is_stored():
    with TestClient(app) as client:
        request_id, _baseline = _create_approved_request(client)
        messages = client.get(f"/api/requests/{request_id}/messages").json()["messages"]
        assert len(messages) == 1
        assert messages[0]["kind"] == "initial_request"
        assert messages[0]["body"] == SHOP_BRIEF
        assert messages[0]["sequence"] == 1
        assert messages[0]["immutable"] is True

        first = client.post(f"/api/requests/{request_id}/replies", json={"text": SHOP_REPLY})
        assert first.status_code == 201
        second = client.post(f"/api/requests/{request_id}/replies", json={"text": "Also add a blog section."})
        assert second.status_code == 201
        assert second.json()["source_reply"]["sequence"] == 3

        messages = client.get(f"/api/requests/{request_id}/messages").json()["messages"]
        assert [m["sequence"] for m in messages] == [1, 2, 3]
        assert messages[1]["body"] == SHOP_REPLY
        assert messages[1]["id"] == first.json()["source_reply"]["id"]

        # There is no update or delete route for stored messages.
        message_id = messages[1]["id"]
        assert client.patch(f"/api/requests/{request_id}/messages/{message_id}", json={"body": "edited"}).status_code in (404, 405)
        assert client.delete(f"/api/requests/{request_id}/messages/{message_id}").status_code in (404, 405)
        # The request text itself is untouched.
        assert client.get(f"/api/requests/{request_id}").json()["original_text"] == SHOP_BRIEF


def test_decisions_reject_requires_reason_and_info_items_locked():
    with TestClient(app) as client:
        request_id, _baseline = _create_approved_request(client)
        change_set = client.post(f"/api/requests/{request_id}/replies", json={"text": SHOP_REPLY}).json()
        cs_id = change_set["id"]
        added = _items_by_category(change_set, "added")
        customer_reviews = _items_by_statement(change_set, "customer review")[0]
        wishlist = _items_by_statement(change_set, "wishlist")[0]
        info_item = _items_by_category(change_set, "unchanged")[0]

        # Rejecting without a reason is refused and leaves the item pending.
        missing_reason = client.post(
            f"/api/scope-changes/{cs_id}/items/{wishlist['id']}/decision",
            json={"decision": "reject", "reason": "   "},
        )
        assert missing_reason.status_code == 422
        assert "reason" in missing_reason.json()["detail"].lower()

        # Informational classification cannot be decided.
        locked = client.post(
            f"/api/scope-changes/{cs_id}/items/{info_item['id']}/decision",
            json={"decision": "accept", "reason": "trying"},
        )
        assert locked.status_code == 409

        # Unknown decision value is refused.
        bad = client.post(
            f"/api/scope-changes/{cs_id}/items/{customer_reviews['id']}/decision",
            json={"decision": "maybe", "reason": "?"},
        )
        assert bad.status_code == 422

        accepted = client.post(
            f"/api/scope-changes/{cs_id}/items/{customer_reviews['id']}/decision",
            json={"decision": "accept", "reason": "Client explicitly asked for a review page."},
        )
        assert accepted.status_code == 200, accepted.text
        state = accepted.json()
        decided_review = _items_by_statement(state, "customer review")[0]
        assert decided_review["decision"] == "accepted"
        assert decided_review["decision_reason"] == "Client explicitly asked for a review page."
        assert decided_review["decided_at"]
        assert decided_review["decided_by"]
        assert state["status"] == "reviewing"

        rejected = client.post(
            f"/api/scope-changes/{cs_id}/items/{wishlist['id']}/decision",
            json={"decision": "reject", "reason": "Wishlist is out of budget for phase 1."},
        )
        assert rejected.status_code == 200, rejected.text
        decided_wishlist = _items_by_statement(rejected.json(), "wishlist")[0]
        assert decided_wishlist["decision"] == "rejected"
        assert decided_wishlist["decision_reason"] == "Wishlist is out of budget for phase 1."

        # Bulk reject without a reason is refused.
        removed = _items_by_category(state, "removed")[0]
        bulk_bad = client.post(
            f"/api/scope-changes/{cs_id}/decide",
            json={"item_ids": [removed["id"]], "decision": "reject", "reason": ""},
        )
        assert bulk_bad.status_code == 422

        # Bulk accept of the remaining decidable items records a default reason.
        pending_ids = [item["id"] for item in rejected.json()["items"] if item["decision"] == "pending"]
        assert pending_ids
        bulk = client.post(
            f"/api/scope-changes/{cs_id}/decide",
            json={"item_ids": pending_ids, "decision": "accept", "reason": ""},
        )
        assert bulk.status_code == 200, bulk.text
        final_state = bulk.json()
        assert final_state["pending_decisions"] == 0
        assert final_state["accepted_count"] >= 1
        assert final_state["rejected_count"] == 1
        for item in final_state["items"]:
            if item["id"] in pending_ids:
                assert item["decision"] == "accepted"
                assert item["decision_reason"]

        # Every decision is in history with actor, timestamp, decision and reason.
        db = SessionLocal()
        try:
            rows = db.query(models.ScopeChangeDecision).filter(models.ScopeChangeDecision.change_set_id == cs_id).all()
            assert len(rows) == len(pending_ids) + 2  # two single decisions + bulk
            assert all(row.reviewer_label and row.created_at and row.decision and row.reason for row in rows)
            rejected_rows = [row for row in rows if row.decision == "rejected"]
            assert len(rejected_rows) == 1
            assert rejected_rows[0].item_id == wishlist["id"]
        finally:
            db.close()


def test_finalize_creates_new_approved_brief_version_and_rejected_stays_in_history():
    with TestClient(app) as client:
        request_id, baseline = _create_approved_request(client)
        before_text = _brief_text(client, request_id)
        change_set = client.post(f"/api/requests/{request_id}/replies", json={"text": SHOP_REPLY}).json()
        cs_id = change_set["id"]

        customer_reviews = _items_by_statement(change_set, "customer review")[0]
        wishlist = _items_by_statement(change_set, "wishlist")[0]
        removed = _items_by_category(change_set, "removed")[0]
        modified = _items_by_category(change_set, "modified")[0]
        provider = _items_by_statement(change_set, "razorpay")[0]

        for item, decision, reason in [
            (customer_reviews, "accept", "New page requested by client."),
            (wishlist, "reject", "Deferred: not needed for launch."),
            (removed, "accept", "Order tracking removed from scope."),
            (modified, "accept", "Timeline moved to 30 days."),
            (provider, "accept", "Razorpay selected by client."),
        ]:
            response = client.post(
                f"/api/scope-changes/{cs_id}/items/{item['id']}/decision",
                json={"decision": decision, "reason": reason},
            )
            assert response.status_code == 200, response.text

        finalized = client.post(
            f"/api/scope-changes/{cs_id}/finalize",
            json={"reason": "Client reply reviewed and accepted by the team."},
        )
        assert finalized.status_code == 200, finalized.text
        data = finalized.json()
        assert data["status"] == "approved"
        assert data["baseline_version"] == 1
        assert data["parent_version"] == 1
        assert data["result_version"] == 2
        result_brief = data["result_brief"]
        assert result_brief["version"] == 2
        assert result_brief["approved"] is True
        assert result_brief["parent_version"] == 1
        assert result_brief["source"] == "scope_change"
        assert result_brief["change_set_id"] == cs_id
        assert result_brief["id"] != baseline["id"]

        # New version reflects accepted items only; rejected wishlist is excluded.
        v2_text = _brief_text(client, request_id, version=2).lower()
        assert "customer reviews" in v2_text
        assert "wishlist" not in v2_text
        assert "order tracking" not in v2_text
        assert "30 days" in v2_text
        assert "razorpay" in v2_text

        # Old version stays immutable and approved.
        assert _brief_text(client, request_id, version=1) == before_text
        versions = client.get(f"/api/requests/{request_id}/brief/versions").json()
        assert [(v["version"], v["approved"], v["parent_version"], v["source"]) for v in versions] == [
            (1, True, None, "analysis"),
            (2, True, 1, "scope_change"),
        ]
        db = SessionLocal()
        try:
                old = db.query(models.Brief).filter(models.Brief.request_id == request_id, models.Brief.version == 1).first()
                new = db.query(models.Brief).filter(models.Brief.request_id == request_id, models.Brief.version == 2).first()
                old_json = json.loads(old.sections_json)
                new_json = json.loads(new.sections_json)
                assert "order tracking" in json.dumps(old_json, ensure_ascii=False).lower()
                assert "wishlist" not in json.dumps(old_json, ensure_ascii=False).lower()
                assert "wishlist" not in json.dumps(new_json, ensure_ascii=False).lower()
                assert new.approved_by and new.approved_at
                # Latest analysis requirements now match v2.
                analysis = (
                    db.query(models.Analysis)
                    .filter(models.Analysis.request_id == request_id)
                    .order_by(models.Analysis.created_at.desc())
                    .first()
                )
                payload = json.loads(analysis.result_json)
                statements = " ".join(r.get("statement", "") for r in payload["requirements"]).lower()
                assert "customer reviews" in statements
                assert "wishlist" not in statements
                assert "order tracking" not in statements
                assert "30 days" in statements
                rows = db.query(models.Requirement).filter(models.Requirement.request_id == request_id).all()
                row_text = " ".join(f"{row.statement} {row.quote}" for row in rows).lower()
                assert "customer reviews" in row_text
                assert "wishlist" not in row_text
                assert "order tracking" not in row_text
                # Rejected proposal remains in history with its reason.
                rejected_item = (
                    db.query(models.ScopeChangeItem)
                    .filter(models.ScopeChangeItem.id == wishlist["id"])
                    .first()
                )
                assert rejected_item.decision == "rejected"
                assert rejected_item.decision_reason == "Deferred: not needed for launch."
                assert json.loads(rejected_item.proposed_json)["statement"].lower().startswith("wishlist")
                # Audit entries: change set created, item decisions and finalize with version refs.
                events = (
                    db.query(models.AuditEvent)
                    .filter(models.AuditEvent.workspace_id == "test-workspace")
                    .all()
                )
                actions = [event.action for event in events]
                assert "scope_change_created" in actions
                assert "scope_change_item_decided" in actions
                assert "scope_change_finalized" in actions
                finalized_event = [event for event in events if event.action == "scope_change_finalized"][-1]
                detail = json.loads(finalized_event.detail_json)
                assert detail["baseline_version"] == 1
                assert detail["new_version"] == 2
                assert customer_reviews["id"] in detail["accepted_item_ids"]
                assert wishlist["id"] in detail["rejected_item_ids"]
                assert finalized_event.actor_user_id == "test-owner"
                assert finalized_event.actor_label
                assert finalized_event.created_at
                decided_event = [event for event in events if event.action == "scope_change_item_decided"][-1]
                decided_detail = json.loads(decided_event.detail_json)
                assert decided_detail["decision"] in {"accepted", "rejected"}
                assert decided_detail["reason"]
                assert decided_detail["baseline_version"] == 1
        finally:
            db.close()

        # The request's legacy per-request audit trail also records the finalize.
        audit = client.get(f"/api/requests/{request_id}/audit").json()
        assert any(entry["action"] == "scope_change_finalized" for entry in audit)

        # A further reply is now compared against version 2, not version 1.
        follow_up = client.post(
            f"/api/requests/{request_id}/replies",
            json={"text": "Please add a blog section. Remove the wishlist."},
        )
        assert follow_up.status_code == 201, follow_up.text
        assert follow_up.json()["baseline_version"] == 2
        # "Remove the wishlist" is not in the approved baseline anymore -> conflict, informational.
        conflicts = _items_by_category(follow_up.json(), "conflict")
        assert len(conflicts) == 1
        assert "wishlist" in conflicts[0]["proposed_statement"].lower()
        assert conflicts[0]["decision"] == "not_required"
        assert conflicts[0]["rationale"]


def test_finalize_requires_decisions_and_at_least_one_acceptance():
    with TestClient(app) as client:
        request_id, _baseline = _create_approved_request(client)
        before_text = _brief_text(client, request_id)
        change_set = client.post(f"/api/requests/{request_id}/replies", json={"text": SHOP_REPLY}).json()
        cs_id = change_set["id"]

        # Pending items block finalize.
        pending = client.post(f"/api/scope-changes/{cs_id}/finalize", json={"reason": "try"})
        assert pending.status_code == 409
        assert "accept/reject" in pending.json()["detail"]

        # Reject every decidable item -> nothing accepted -> finalize refused.
        for item in change_set["items"]:
            if item["decidable"]:
                response = client.post(
                    f"/api/scope-changes/{cs_id}/items/{item['id']}/decision",
                    json={"decision": "reject", "reason": "Not taking any change from this reply."},
                )
                assert response.status_code == 200, response.text
        refused = client.post(f"/api/scope-changes/{cs_id}/finalize", json={"reason": "try"})
        assert refused.status_code == 409
        assert "At least one" in refused.json()["detail"]

        # Baseline is untouched and only one approved version exists.
        assert _brief_text(client, request_id) == before_text
        versions = client.get(f"/api/requests/{request_id}/brief/versions").json()
        assert [row["version"] for row in versions] == [1]


def test_reject_whole_change_set_keeps_baseline_and_history():
    with TestClient(app) as client:
        request_id, _baseline = _create_approved_request(client)
        before_text = _brief_text(client, request_id)
        change_set = client.post(f"/api/requests/{request_id}/replies", json={"text": SHOP_REPLY}).json()
        cs_id = change_set["id"]

        rejected = client.post(f"/api/scope-changes/{cs_id}/reject", json={"reason": "Client will confirm in next call."})
        assert rejected.status_code == 200, rejected.text
        data = rejected.json()
        assert data["status"] == "rejected"
        assert data["decision_reason"] == "Client will confirm in next call."
        assert data["decided_at"]
        # Proposal items stay in history.
        assert len(data["items"]) == len(change_set["items"])
        assert data["source_reply"]["body"] == SHOP_REPLY

        # Deciding or finalizing a rejected change set is refused.
        decidable = next(item for item in data["items"] if item["decidable"])
        late = client.post(
            f"/api/scope-changes/{cs_id}/items/{decidable['id']}/decision",
            json={"decision": "accept", "reason": "too late"},
        )
        assert late.status_code == 409
        finalize = client.post(f"/api/scope-changes/{cs_id}/finalize", json={"reason": "too late"})
        assert finalize.status_code == 409
        reject_again = client.post(f"/api/scope-changes/{cs_id}/reject", json={"reason": "again"})
        assert reject_again.status_code == 409

        # Baseline unchanged; rejected change set still listed in history.
        assert _brief_text(client, request_id) == before_text
        listed = client.get(f"/api/requests/{request_id}/scope-changes").json()
        assert [row["id"] for row in listed] == [cs_id]
        assert listed[0]["status"] == "rejected"
        fetched = client.get(f"/api/scope-changes/{cs_id}").json()
        assert fetched["status"] == "rejected"
        assert fetched["rejected_count"] == 0  # item-level decisions were never made

        db = SessionLocal()
        try:
            event = (
                db.query(models.AuditEvent)
                .filter(models.AuditEvent.action == "scope_change_rejected", models.AuditEvent.target_id == cs_id)
                .first()
            )
            assert event is not None
            assert json.loads(event.detail_json)["reason"] == "Client will confirm in next call."
        finally:
            db.close()


def test_hindi_reply_matches_english_baseline_and_quotes_are_exact():
    with TestClient(app) as client:
        request_id, _baseline = _create_approved_request(client)
        response = client.post(f"/api/requests/{request_id}/replies", json={"text": HINDI_REPLY})
        assert response.status_code == 201, response.text
        change_set = response.json()

        assert change_set["source_reply"]["body"] == HINDI_REPLY
        assert change_set["summary"]["reply_language"]["code"] == "hi"
        assert change_set["summary"]["reply_language"]["primary"] == "hi"

        # Same classification as the equivalent English reply (minus the wishlist).
        assert change_set["counts_by_category"]["removed"] == 1
        assert change_set["counts_by_category"]["added"] == 1
        assert change_set["counts_by_category"]["resolved"] == 1
        assert change_set["counts_by_category"]["modified"] == 1

        removed = _items_by_category(change_set, "removed")[0]
        assert "order tracking" in removed["baseline_statement"].lower()
        reply_evidence = next(entry for entry in removed["evidence"] if entry["side"] == "reply")
        assert reply_evidence["quote"] == "ऑर्डर ट्रैकिंग"
        assert HINDI_REPLY[reply_evidence["start_char"]:reply_evidence["end_char"]] == reply_evidence["quote"]
        baseline_evidence = next(entry for entry in removed["evidence"] if entry["side"] == "baseline")
        assert SHOP_BRIEF[baseline_evidence["start_char"]:baseline_evidence["end_char"]] == baseline_evidence["quote"]

        added = _items_by_category(change_set, "added")
        reviews = _items_by_statement(change_set, "customer review")[0]
        provider = _items_by_statement(change_set, "razorpay")[0]
        assert reviews["proposed_quote"] == "कस्टमर रिव्यू पेज"
        assert HINDI_REPLY[reviews["proposed_start_char"]:reviews["proposed_end_char"]] == reviews["proposed_quote"]
        assert provider["proposed_quote"] == "पेमेंट प्रोवाइडर Razorpay होगा"
        assert HINDI_REPLY[provider["proposed_start_char"]:provider["proposed_end_char"]] == provider["proposed_quote"]

        modified = _items_by_category(change_set, "modified")[0]
        assert "30 days" in modified["proposed_statement"]
        assert modified["proposed_quote"] == "डिलीवरी 30 दिन में होगी"
        assert HINDI_REPLY[modified["proposed_start_char"]:modified["proposed_end_char"]] == modified["proposed_quote"]
        # Original Hindi sentence is preserved in the ledger (no translation overwrites evidence).
        assert modified["evidence"][1]["quote"] == modified["proposed_quote"]
        assert "30 days" not in modified["evidence"][1]["quote"]

        # Accept everything decidable and finalize -> v2.
        pending = [item["id"] for item in change_set["items"] if item["decision"] == "pending"]
        bulk = client.post(
            f"/api/scope-changes/{change_set['id']}/decide",
            json={"item_ids": pending, "decision": "accept", "reason": "Hindi reply reviewed."},
        )
        assert bulk.status_code == 200, bulk.text
        finalized = client.post(f"/api/scope-changes/{change_set['id']}/finalize", json={"reason": "Hindi reply accepted."})
        assert finalized.status_code == 200, finalized.text
        assert finalized.json()["result_version"] == 2
        v2_text = _brief_text(client, request_id, version=2).lower()
        assert "customer reviews" in v2_text
        assert "order tracking" not in v2_text
        assert "30 days" in v2_text
        assert "razorpay" in v2_text


def test_resolved_classification_for_answered_open_decision():
    with TestClient(app) as client:
        request_id, _baseline = _create_approved_request(client, brief=RESTAURANT_BRIEF, title="Restaurant")
        baseline = client.get(f"/api/requests/{request_id}/analysis").json()
        assert any(
            req["status"] == "missing" and "payment provider" in req["statement"].lower()
            for req in baseline["requirements"]
        )

        reply = "The payment provider will be Razorpay. Also add a contact page."
        change_set = client.post(f"/api/requests/{request_id}/replies", json={"text": reply}).json()
        resolved = _items_by_category(change_set, "resolved")
        assert len(resolved) == 1
        item = resolved[0]
        assert item["area"] == "decision"
        assert "payment provider" in item["baseline_statement"].lower()
        assert item["baseline_status"] == "missing"
        assert "razorpay" in item["proposed_statement"].lower()
        assert item["proposed_quote"] == "payment provider will be Razorpay"
        assert reply[item["proposed_start_char"]:item["proposed_end_char"]] == item["proposed_quote"]
        assert item["decidable"] is True
        assert item["decision"] == "pending"
        assert item["impact"]["answered_decision"] == item["baseline_statement"]

        added = _items_by_category(change_set, "added")
        assert any("contact page" in added_item["proposed_statement"].lower() for added_item in added)

        # Accept the resolved item and finalize -> the new brief records the provider and no longer asks.
        for pending in [entry for entry in change_set["items"] if entry["decision"] == "pending"]:
            decision = "accept" if pending["id"] in {item["id"], *(a["id"] for a in added)} else "reject"
            reason = "Confirmed by reply." if decision == "accept" else "Out of scope for this reply."
            result = client.post(
                f"/api/scope-changes/{change_set['id']}/items/{pending['id']}/decision",
                json={"decision": decision, "reason": reason},
            )
            assert result.status_code == 200, result.text
        finalized = client.post(f"/api/scope-changes/{change_set['id']}/finalize", json={"reason": "Reply accepted."})
        assert finalized.status_code == 200, finalized.text
        v2_text = _brief_text(client, request_id, version=2)
        assert "Payment provider: Razorpay" in v2_text
        assert "Which payment provider" not in v2_text
        assert "Contact page" in v2_text


def test_finalize_preserves_manual_brief_edits_from_baseline():
    """Human-edited prose sections must survive a scope-change finalization."""
    with TestClient(app) as client:
        request_id, _baseline = _create_approved_request(client)
        brief = client.get(f"/api/requests/{request_id}/brief").json()
        edited = dict(brief["content"])
        edited["project_summary"] = "HUMAN EDIT: Reviewed procurement constraints before launch."
        saved = client.patch(f"/api/requests/{request_id}/brief", json={"content": edited})
        assert saved.status_code == 200, saved.text
        assert saved.json()["version"] == 2
        approved_edit = client.post(f"/api/requests/{request_id}/approve")
        assert approved_edit.status_code == 200, approved_edit.text
        v1_summary = client.get(f"/api/requests/{request_id}/brief/versions/1").json()["content"]["project_summary"]
        assert "HUMAN EDIT" not in v1_summary

        reply = client.post(
            f"/api/requests/{request_id}/replies",
            json={"text": "Please add a customer review page.", "author_label": "Asha (client)"},
        )
        assert reply.status_code == 201, reply.text
        change_set = reply.json()
        added = _items_by_category(change_set, "added")[0]
        decided = client.post(
            f"/api/scope-changes/{change_set['id']}/items/{added['id']}/decision",
            json={"decision": "accept", "reason": "New page requested."},
        )
        assert decided.status_code == 200, decided.text
        finalized = client.post(f"/api/scope-changes/{change_set['id']}/finalize", json={"reason": "Accepted."})
        assert finalized.status_code == 200, finalized.text
        result_brief = finalized.json()["result_brief"]
        assert result_brief["version"] == 3
        v3 = client.get(f"/api/requests/{request_id}/brief/versions/3").json()
        assert v3["content"]["project_summary"] == edited["project_summary"]
        assert "customer review" in _brief_text(client, request_id, version=3).lower()
        assert client.get(f"/api/requests/{request_id}/brief/versions/2").json()["content"]["project_summary"] == edited["project_summary"]


def test_multiple_pending_change_sets_superseded_after_finalize():
    with TestClient(app) as client:
        request_id, _baseline = _create_approved_request(client)
        first = client.post(f"/api/requests/{request_id}/replies", json={"text": SHOP_REPLY}).json()
        second = client.post(f"/api/requests/{request_id}/replies", json={"text": "Please add a customer review page."}).json()
        assert first["baseline_version"] == second["baseline_version"] == 1

        # Finalize the first change set: accept everything decidable.
        pending = [item["id"] for item in first["items"] if item["decision"] == "pending"]
        accepted = client.post(
            f"/api/scope-changes/{first['id']}/decide",
            json={"item_ids": pending, "decision": "accept", "reason": "Accepted."},
        )
        assert accepted.status_code == 200, accepted.text
        finalized = client.post(f"/api/scope-changes/{first['id']}/finalize", json={"reason": "Finalize first."})
        assert finalized.status_code == 200, finalized.text

        # The other change set was built on baseline v1 and can no longer be applied.
        stale = client.get(f"/api/scope-changes/{second['id']}").json()
        assert stale["status"] == "superseded"
        assert "Superseded" in (stale["decision_reason"] or "")
        late = client.post(f"/api/scope-changes/{second['id']}/finalize", json={"reason": "try"})
        assert late.status_code == 409


def test_reply_requires_approved_baseline():
    with TestClient(app) as client:
        created = client.post("/api/requests", json={"title": "Unapproved", "client_name": "Asha", "text": SHOP_BRIEF})
        request_id = created.json()["id"]
        no_analysis = client.post(f"/api/requests/{request_id}/replies", json={"text": SHOP_REPLY})
        assert no_analysis.status_code == 409
        assert "approve" in no_analysis.json()["detail"].lower()

        client.post(f"/api/requests/{request_id}/analyze")
        not_approved = client.post(f"/api/requests/{request_id}/replies", json={"text": SHOP_REPLY})
        assert not_approved.status_code == 409
        assert "baseline" in not_approved.json()["detail"].lower()
        # No reply message was stored for a refused request.
        messages = client.get(f"/api/requests/{request_id}/messages").json()["messages"]
        assert [message["kind"] for message in messages] == ["initial_request"]


def test_project_profile_domain_confirmation_is_recorded_and_used():
    with TestClient(app) as client:
        created = client.post(
            "/api/requests",
            json={
                "title": "Kirana store",
                "client_name": "Asha",
                "text": "We need a website for our neighborhood kirana shop. Customers can log in, browse products and pay online.",
            },
        )
        request_id = created.json()["id"]
        client.post(f"/api/requests/{request_id}/analyze")
        confirmed = client.patch(
            f"/api/requests/{request_id}/project-profile",
            json={"domain_override": "ecommerce", "domain_confirmed": True, "reanalyze": True},
        )
        assert confirmed.status_code == 200, confirmed.text
        data = confirmed.json()
        assert data["domain_override"] == "ecommerce"
        assert data["domain_confirmed"] is True
        analysis = data["analysis"]
        assert analysis["project_profile"]["domain_override"] == "ecommerce"
        assert analysis["project_profile"]["domain_confirmed"] is True
        assert any(domain["key"] == "ecommerce" for domain in analysis["project_profile"]["domains"])
        assert analysis["project_profile"]["domains"][0]["signals"] == []

        invalid = client.patch(
            f"/api/requests/{request_id}/project-profile",
            json={"domain_override": "not-a-real-domain", "domain_confirmed": True},
        )
        assert invalid.status_code == 422
