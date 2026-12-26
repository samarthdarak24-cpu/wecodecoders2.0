"""SCOPE-001..010 + G4: Living Scope Ledger against a real approved SmartBudget baseline."""

from __future__ import annotations

import json
import time
import traceback
from typing import Any, Callable, Iterable

from .common import Ck, SMARTBUDGET, create_and_analyze, main_api, push

GROUP = "SCOPE"
G1_REPLY = (
    "For the first release, please add a way for two family members to share selected household expenses. "
    "Also, remove the savings goal feature from the first release. Keep monthly budgets and PDF/CSV reports. "
    "We do not need automatic bank synchronization."
)
CONTRADICTION = "Keep family expense sharing and remove family expense sharing."
MOD_REPLY = "Change the monthly budget period to weekly."
REJECT_REPLY = "Please add a customer loyalty points and rewards program."
G4_FIELDS = (
    "project_id", "baseline_id", "source_message_id", "previous_requirement_id", "new_requirement_id",
    "change_type", "old_value", "proposed_value", "evidence_quote", "evidence_start_char", "evidence_end_char",
    "review_status", "reviewer_id", "reviewed_at", "version_id", "audit_event_id",
)


def _items(cs: dict[str, Any], category: str) -> list[dict[str, Any]]:
    return [item for item in cs.get("items", []) if item.get("category") == category]


def _quote_facts(reply: str, item: dict[str, Any], baseline_text: str, ctx: dict[str, Any], reply_message_id: str, original_message_id: str) -> tuple[int, list[str]]:
    """Check every reply-side evidence quote slices exactly in the right message."""
    checked = 0
    problems: list[str] = []
    messages = ctx["scope"].get("messages", {})
    for entry in [item] + list(item.get("evidence") or []):
        quote = entry.get("proposed_quote") or entry.get("quote") or ""
        start, end = entry.get("proposed_start_char", entry.get("start_char")), entry.get("proposed_end_char", entry.get("end_char"))
        side = entry.get("side", "reply")
        if not quote or not isinstance(start, int) or start < 0 or not isinstance(end, int) or end <= start:
            continue
        if side == "baseline":
            source = messages.get(entry.get("message_id") or original_message_id, baseline_text)
        else:
            source = reply
        checked += 1
        if source[start:end] != quote:
            problems.append(f"quote {quote!r} != slice {source[start:end]!r} (start={start}, end={end}, side={side})")
    return checked, problems


def scope_suite(ctx: dict[str, Any]) -> None:
    api = main_api(ctx)
    state = ctx.setdefault("scope", {})
    messages = state.setdefault("messages", {})

    def record(cid: str, title: str, started: float, ck: Ck) -> None:
        push(ctx, cid, title, GROUP, ck, started)

    def guard(ck: Ck, fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            ck.failures.append(f"exception: {type(exc).__name__}: {exc}")
            ck.data["traceback"] = traceback.format_exc()[-1400:]

    # ------------------------------------------------------------------ setup
    rid, analysis = create_and_analyze(api, "SmartBudget (scope ledger)", SMARTBUDGET, "Asha (client)")
    state["rid"] = rid
    approve = api.post(f"/api/requests/{rid}/approve")
    v1 = api.get(f"/api/requests/{rid}/brief").json()
    messages["initial"] = SMARTBUDGET
    state["v1_content"] = v1["content"]
    state["v1_version"] = v1["version"]
    baseline_version = v1["version"]
    baseline_id = None

    # ------------------------------------------------------------- SCOPE-001
    started = time.perf_counter()
    ck = Ck()

    def s001() -> None:
        ck.eq(approve.status_code, 200, "SmartBudget baseline approved before scope replies")
        ck.eq(baseline_version, 1, "approved baseline version is 1")
        resp = api.post(f"/api/requests/{rid}/replies", {"text": G1_REPLY, "author_label": "Asha (client)"})
        ck.eq(resp.status_code, 201, "client reply accepted")
        cs = resp.json() if resp.status_code == 201 else {}
        state["cs1"] = cs
        src = cs.get("source_reply") or {}
        messages[src.get("id", "")] = G1_REPLY
        messages["initial"] = SMARTBUDGET
        state["baseline_id"] = cs.get("baseline_brief_id")
        state["source_message_id"] = src.get("id")
        ck.eq(cs.get("status"), "proposed", "change set starts as proposed")
        ck.eq(cs.get("project_id"), rid, "change set linked to the correct project")
        ck.eq(cs.get("baseline_id"), cs.get("baseline_brief_id"), "baseline_id alias identifies the approved baseline")
        ck.eq(cs.get("source_message_id"), src.get("id"), "source_message_id identifies the exact client reply")
        ck.eq(src.get("body"), G1_REPLY, "reply stored unchanged")
        ck.ok(bool(src.get("created_at")), "reply carries a timestamp", src.get("created_at"))
        reopened = api.get(f"/api/scope-changes/{cs.get('id')}")
        ck.eq(reopened.status_code, 200, "change set can be reopened by ID")
        if reopened.status_code == 200:
            ck.eq(reopened.json().get("source_message_id"), src.get("id"), "reopened change set keeps reply identity")
        listed = api.get(f"/api/requests/{rid}/messages").json()
        bodies = [m.get("body") for m in listed.get("messages", [])]
        ck.ok(G1_REPLY in bodies, "reply appears in project message history")
        ck.ok(SMARTBUDGET in bodies, "original request message retained in message history")
        v1_now = api.get(f"/api/requests/{rid}/brief").json()
        ck.eq(v1_now.get("version"), 1, "latest approved brief is still v1")
        ck.eq(v1_now.get("content"), state["v1_content"], "old baseline content unchanged by the reply")
        ck.data.update({"request_id": rid, "change_set_id": cs.get("id"), "source_message_id": src.get("id"), "baseline_id": cs.get("baseline_brief_id"), "message_count": len(listed.get("messages", []))})

    guard(ck, s001)
    record("SCOPE-001", "New client reply intake", started, ck)

    # ------------------------------------------------------------- SCOPE-002
    started = time.perf_counter()
    ck = Ck()

    def s002() -> None:
        cs = state.get("cs1") or {}
        added = _items(cs, "added")
        ck.ok(len(added) == 1, "exactly one added item proposed (family sharing)", [(i.get("proposed_statement"), i.get("proposed_quote")) for i in added])
        if not added:
            return
        item = added[0]
        ck.eq(item.get("change_type"), "ADDED", "change_type alias is ADDED")
        ck.eq(item.get("category"), "added", "category is added")
        ck.eq(item.get("decision"), "pending", "added item awaits human decision")
        ck.eq(item.get("review_status"), "PENDING", "review_status alias is PENDING")
        stmt = (item.get("proposed_statement") or "").lower()
        quote = (item.get("proposed_quote") or "").lower()
        ck.ok("share" in stmt and ("household" in stmt or "family" in stmt) and "expense" in stmt, "proposed statement describes family/household expense sharing", item.get("proposed_statement"))
        ck.ok("family" in quote and "share" in quote and "household expenses" in quote, "added item links to the exact reply phrase", item.get("proposed_quote"))
        ck.eq(item.get("proposed_value"), item.get("proposed_statement"), "proposed_value mirrors proposed statement")
        ck.eq(item.get("evidence_quote"), item.get("proposed_quote"), "evidence_quote mirrors the exact reply phrase")
        checked, problems = _quote_facts(G1_REPLY, item, SMARTBUDGET, ctx, state.get("source_message_id", ""), "initial")
        ck.ok(checked >= 1 and not problems, "added evidence offsets slice the reply exactly", problems)
        sl = item.get("proposed_start_char")
        ck.eq(sl >= 0, True, "added evidence offset start recorded")
        if isinstance(sl, int) and sl >= 0:
            ck.eq(G1_REPLY[sl:item.get("proposed_end_char")], item.get("proposed_quote"), "reply[start:end] equals the added evidence quote")
        invented = ("joint bank account", "credit card", "loan", "investment", "cryptocurrency", "upi")
        all_added_text = json.dumps(added, ensure_ascii=False).lower()
        ck.ok(not any(term in (item.get("proposed_statement") or "").lower() for term in invented), "no unrelated family account functions invented in the added proposal")
        ck.ok("family expense sharing" not in (item.get("baseline_requirement_id") or ""), "added item is not attached to a baseline requirement")
        ck.data.update({"added": {"id": item.get("id"), "statement": item.get("proposed_statement"), "quote": item.get("proposed_quote"), "start_char": sl, "end_char": item.get("proposed_end_char"), "review_status": item.get("review_status")}, "evidence_checked": checked})

    guard(ck, s002)
    record("SCOPE-002", "Added requirement", started, ck)

    # ------------------------------------------------------------- SCOPE-003
    started = time.perf_counter()
    ck = Ck()

    def s003() -> None:
        cs = state.get("cs1") or {}
        removed = _items(cs, "removed")
        ck.ok(len(removed) == 1, "exactly one removal proposed (savings goals)", [(i.get("baseline_statement"), i.get("proposed_quote")) for i in removed])
        if removed:
            item = removed[0]
            ck.eq(item.get("change_type"), "REMOVED", "change_type alias is REMOVED")
            ck.eq(item.get("decision"), "pending", "removal awaits human decision")
            ck.ok("savings" in (item.get("baseline_statement") or "").lower(), "removal targets the approved savings-goal item", item.get("baseline_statement"))
            ck.ok("savings goal" in (item.get("proposed_quote") or "").lower() or "savings goals" in (item.get("proposed_quote") or "").lower(), "removal quote names the savings goal feature", item.get("proposed_quote"))
            ck.ok("savings goal" in (item.get("old_value") or "").lower() or "Track savings goals" == item.get("old_value"), "old_value preserves the approved state", item.get("old_value"))
            sides = {e.get("side") for e in item.get("evidence") or []}
            ck.eq(sides, {"baseline", "reply"}, "evidence keeps both baseline and reply sides")
            checked, problems = _quote_facts(G1_REPLY, item, SMARTBUDGET, ctx, state.get("source_message_id", ""), "initial")
            ck.ok(checked >= 2 and not problems, "removal evidence offsets slice their messages exactly", problems)
            ck.data["removed"] = {"baseline_statement": item.get("baseline_statement"), "baseline_requirement_id": item.get("baseline_requirement_id"), "quote": item.get("proposed_quote"), "start_char": item.get("proposed_start_char"), "end_char": item.get("proposed_end_char")}
        v1_now = api.get(f"/api/requests/{rid}/brief/versions/1").json()
        ck.ok("savings goals" in json.dumps(v1_now.get("content"), ensure_ascii=False).lower(), "approved v1 still contains savings goals")
        latest = api.get(f"/api/requests/{rid}/brief").json()
        ck.eq(latest.get("version"), 1, "proposed removal is not applied before approval")
        ck.ok("savings goals" in json.dumps(latest.get("content"), ensure_ascii=False).lower(), "current approved brief still contains savings goals pending decision")

    guard(ck, s003)
    record("SCOPE-003", "Removed requirement", started, ck)

    # ------------------------------------------------------------- SCOPE-006
    started = time.perf_counter()
    ck = Ck()

    def s006() -> None:
        cs = api.get(f"/api/scope-changes/{state['cs1']['id']}").json()
        cats = cs.get("counts_by_category") or {}
        for category, label in (("added", "Added"), ("removed", "Removed"), ("unchanged", "Unchanged"), ("resolved", "Resolved"), ("still_unresolved", "Unresolved")):
            ck.ok(cats.get(category, 0) > 0, f"comparison contains {label} items", cats)
        ck.ok(cats.get("unchanged", 0) >= 10, "unchanged baseline items are listed for full-brief comparison", cats.get("unchanged"))
        items = cs.get("items", [])
        ck.ok(all(item.get("order_index") == idx for idx, item in enumerate(items)), "items carry deterministic order_index for side-by-side display")
        baseline_ids = {i.get("baseline_requirement_id") for i in items if i.get("baseline_requirement_id")}
        ck.ok(len(baseline_ids) >= 10, "diff is requirement-aware (items keyed by baseline requirement IDs)", len(baseline_ids))
        unchanged = [i for i in items if i.get("category") == "unchanged"]
        kept_with_quote = [i for i in unchanged if any(e.get("side") == "reply" for e in i.get("evidence") or [])]
        ck.ok(len(kept_with_quote) >= 2, "explicit 'Keep ...' items (monthly budgets, PDF/CSV reports) are marked unchanged with reply evidence", [i.get("baseline_statement") for i in kept_with_quote])
        for target in ("Set monthly budgets", "Export financial reports"):
            match = next((i for i in kept_with_quote if (i.get("baseline_statement") or "") == target), None)
            ck.ok(match is not None, f"'{target}' classified unchanged from explicit keep instruction", [(i.get("baseline_statement")) for i in kept_with_quote])
            if match:
                checked, problems = _quote_facts(G1_REPLY, match, SMARTBUDGET, ctx, state.get("source_message_id", ""), "initial")
                ck.ok(not problems, f"'{target}' unchanged evidence offsets exact", problems)
        resolved = _items(cs, "resolved")
        ck.ok(bool(resolved) and any("automatic bank synchronization" in (i.get("proposed_value") or "").lower() for i in resolved), "automatic bank synchronization resolved as out of scope", [(i.get("old_value"), i.get("proposed_value")) for i in resolved])
        unresolved = _items(cs, "still_unresolved")
        ck.ok(any("shar" in ((i.get("proposed_value") or "") + (i.get("proposed_statement") or "")).lower() for i in unresolved), "sharing permissions / visibility remain flagged as open", [(i.get("proposed_statement")) for i in unresolved])
        v1 = api.get(f"/api/requests/{rid}/brief/versions/1").json()
        ledger = api.get(f"/api/requests/{rid}/scope-ledger")
        ck.eq(ledger.status_code, 200, "scope-ledger endpoint readable for the requirement-aware view")
        ledger_text = json.dumps(ledger.json(), ensure_ascii=False).lower()
        ck.ok("savings" in ledger_text or "monthly budgets" in ledger_text, "ledger includes baseline requirement records")
        ck.data.update({"counts_by_category": cats, "items": len(items), "kept_with_reply_quote": [i.get("baseline_statement") for i in kept_with_quote], "resolved": [i.get("proposed_value") for i in resolved], "still_unresolved": [i.get("proposed_statement") for i in unresolved], "v1_content_keys": len(v1.get("content", {}))})

    guard(ck, s006)
    record("SCOPE-006", "Side-by-side full brief comparison", started, ck)

    # ------------------------------------------------------------- SCOPE-005
    started = time.perf_counter()
    ck = Ck()

    def s005() -> None:
        resp = api.post(f"/api/requests/{rid}/replies", {"text": CONTRADICTION, "author_label": "Asha (client)"})
        ck.eq(resp.status_code, 201, "contradictory reply accepted for analysis")
        cs = resp.json()
        src = cs.get("source_reply") or {}
        messages[src.get("id", "")] = CONTRADICTION
        conflicts = _items(cs, "conflict")
        ck.eq(len(conflicts), 1, "exactly one conflict detected", [(i.get("category"), i.get("proposed_statement")) for i in cs.get("items", []) if i.get("category") not in {"unchanged"}])
        if conflicts:
            item = conflicts[0]
            ck.eq(item.get("change_type"), "CONFLICT", "change_type alias is CONFLICT")
            ck.eq(item.get("decision"), "not_required", "conflict decision remains unresolved (not auto-accepted/rejected)")
            quotes = [e.get("quote") or "" for e in item.get("evidence") or [] if e.get("side") == "reply"]
            ck.ok(any("keep family expense sharing" in q.lower() for q in quotes), "keep quotation displayed", quotes)
            ck.ok(any("remove family expense sharing" in q.lower() or q.lower() == "family expense sharing" for q in quotes), "remove quotation displayed", quotes)
            for entry in item.get("evidence") or []:
                if entry.get("side") == "reply" and entry.get("start_char", -1) >= 0:
                    ck.eq(CONTRADICTION[entry["start_char"]:entry["end_char"]], entry.get("quote"), "conflict quote offsets slice the contradiction reply exactly")
            ck.ok("conflict" in (item.get("rationale") or "").lower() or "contradict" in (item.get("rationale") or "").lower(), "rationale explains the contradiction", item.get("rationale"))
            ck.data["conflict"] = {"decision": item.get("decision"), "quotes": quotes, "rationale": item.get("rationale")}
        state["cs_conflict"] = cs
        rejected = api.post(f"/api/scope-changes/{cs['id']}/reject", {"reason": "Contradictory reply; ask the client to clarify."})
        ck.eq(rejected.status_code, 200, "contradictory change set can be rejected as a whole")
        ck.eq(rejected.json().get("status") if rejected.status_code == 200 else None, "rejected", "change set marked rejected")
        latest = api.get(f"/api/requests/{rid}/brief").json()
        ck.eq(latest.get("version"), 1, "rejection leaves approved baseline at v1")
        ck.ok("keep family expense sharing" not in json.dumps(latest.get("content"), ensure_ascii=False).lower(), "contradiction never enters approved scope")
        ck.data.update({"change_set_id": cs.get("id"), "reject_status": rejected.status_code})

    guard(ck, s005)
    record("SCOPE-005", "Contradictory reply", started, ck)

    # ------------------------------------------------------------- SCOPE-008
    started = time.perf_counter()
    ck = Ck()

    def s008() -> None:
        resp = api.post(f"/api/requests/{rid}/replies", {"text": REJECT_REPLY, "author_label": "Asha (client)"})
        ck.eq(resp.status_code, 201, "feature-proposal reply accepted")
        cs = resp.json()
        src = cs.get("source_reply") or {}
        messages[src.get("id", "")] = REJECT_REPLY
        added = _items(cs, "added")
        ck.ok(bool(added), "new feature proposal is classified added", [(i.get("category"), i.get("proposed_statement")) for i in cs.get("items", []) if i.get("category") != "unchanged"])
        if not added:
            return
        item = added[0]
        ck.eq(item.get("decision"), "pending", "proposal starts pending")
        decided = api.post(f"/api/scope-changes/{cs['id']}/items/{item['id']}/decision", {"decision": "reject", "reason": "Loyalty points are out of scope for MVP."})
        ck.eq(decided.status_code, 200, "single item rejection accepted")
        body = decided.json() if decided.status_code == 200 else {}
        after = next((i for i in body.get("items", []) if i.get("id") == item.get("id")), {})
        ck.eq(after.get("decision"), "rejected", "item decision recorded as rejected")
        ck.eq(after.get("review_status"), "REJECTED", "review_status alias is REJECTED")
        ck.ok(bool(after.get("reviewer_id")) and bool(after.get("reviewed_at")), "reviewer and timestamp recorded", {"reviewer_id": after.get("reviewer_id"), "reviewed_at": after.get("reviewed_at")})
        ck.ok(bool(after.get("audit_event_id")), "rejection linked to audit event", after.get("audit_event_id"))
        ck.eq(after.get("version_id"), None, "rejected item is not linked to a new approved version")
        rejected = api.post(f"/api/scope-changes/{cs['id']}/reject", {"reason": "Rejected proposal retained in history."})
        ck.eq(rejected.status_code, 200, "change set with only rejected item can be closed as rejected")
        stored = api.get(f"/api/scope-changes/{cs['id']}")
        ck.eq(stored.status_code, 200, "rejected change set remains readable in history")
        if stored.status_code == 200:
            kept = next((i for i in stored.json().get("items", []) if i.get("id") == item.get("id")), None)
            ck.ok(kept is not None and kept.get("decision") == "rejected", "rejected change item is retained, not deleted")
            ck.ok("loyalty" in json.dumps(stored.json(), ensure_ascii=False).lower(), "rejected feature text remains in history for audit")
        latest = api.get(f"/api/requests/{rid}/brief").json()
        ck.ok("loyalty" not in json.dumps(latest.get("content"), ensure_ascii=False).lower(), "rejected feature excluded from approved scope")
        changes = api.get(f"/api/requests/{rid}/scope-changes").json()
        ck.ok(any(c.get("id") == cs["id"] and c.get("status") == "rejected" for c in changes), "rejected change set listed in project history")
        ck.data.update({"change_set_id": cs.get("id"), "item_id": item.get("id"), "proposed": item.get("proposed_statement"), "decision": after.get("decision"), "review_status": after.get("review_status"), "reviewer_id": after.get("reviewer_id"), "reviewed_at": after.get("reviewed_at"), "audit_event_id": after.get("audit_event_id")})

    guard(ck, s008)
    record("SCOPE-008", "Reject one change", started, ck)

    # ------------------------------------------------------------- SCOPE-007
    started = time.perf_counter()
    ck = Ck()

    def s007() -> None:
        cs = state["cs1"]
        added = _items(cs, "added")[0]
        decided = api.post(
            f"/api/scope-changes/{cs['id']}/items/{added['id']}/decision",
            {"decision": "accept", "reason": "Family expense sharing approved for the first release."},
        )
        ck.eq(decided.status_code, 200, "single-item approval of family expense sharing succeeds")
        body = decided.json() if decided.status_code == 200 else {}
        item = next((i for i in body.get("items", []) if i.get("id") == added["id"]), {})
        ck.eq(item.get("decision"), "accepted", "added item accepted")
        ck.eq(item.get("review_status"), "APPROVED", "review_status alias is APPROVED")
        ck.ok(bool(item.get("reviewer_id")), "reviewer recorded on approval", item.get("reviewer_id"))
        ck.ok(bool(item.get("reviewed_at")), "review timestamp recorded on approval", item.get("reviewed_at"))
        others = [i for i in body.get("items", []) if i.get("id") != added["id"] and i.get("decidable")]
        ck.ok(bool(others) and all(i.get("decision") == "pending" for i in others), "other proposed changes remain pending after approving one", [(i.get("category"), i.get("decision")) for i in others])
        latest = api.get(f"/api/requests/{rid}/brief").json()
        ck.eq(latest.get("version"), 1, "no new approved version exists before finalize")
        ck.ok("family members" not in json.dumps(latest.get("content"), ensure_ascii=False).lower() and "family expense sharing" not in json.dumps(latest.get("content"), ensure_ascii=False).lower(), "baseline version unchanged while other items pending")
        state["approved_added_id"] = added["id"]
        state["pending_others"] = [i["id"] for i in others]
        ck.data.update({"change_set_id": cs["id"], "item_id": added["id"], "review_status": item.get("review_status"), "reviewer_id": item.get("reviewer_id"), "reviewed_at": item.get("reviewed_at"), "other_pending": len(others), "latest_version": latest.get("version")})

    guard(ck, s007)
    record("SCOPE-007", "Approve one change", started, ck)

    # ------------------------------------------------------------- SCOPE-009
    started = time.perf_counter()
    ck = Ck()

    def s009() -> None:
        cs = state["cs1"]
        pending = state.get("pending_others") or []
        ck.ok(len(pending) >= 1, "pending changes exist for bulk decision", len(pending))
        bulk = api.post(
            f"/api/scope-changes/{cs['id']}/decide",
            {"item_ids": pending, "decision": "accept", "reason": "Remaining reply changes confirmed against the approved baseline."},
        )
        ck.eq(bulk.status_code, 200, "bulk decision accepted")
        body = bulk.json() if bulk.status_code == 200 else {}
        decided_ids = {i.get("id") for i in body.get("items", []) if i.get("decision") == "accepted"}
        ck.ok(set(pending) <= decided_ids, "only the selected pending items were accepted", {"selected": pending, "accepted": sorted(decided_ids)})
        ck.eq(body.get("accepted_count"), 1 + len(pending), "accepted_count summary lists all accepted items")
        ck.eq(body.get("pending_decisions"), 0, "no pending decidable items remain")
        ck.ok(bool(body.get("counts_by_decision")), "decision summary counts by decision returned", body.get("counts_by_decision"))
        not_selected = [i for i in body.get("items", []) if i.get("decidable") and i.get("id") not in set(pending) | {state.get("approved_added_id")}]
        ck.ok(all(i.get("decision") == "pending" for i in not_selected), "unselected decidable items (if any) stay pending")
        latest = api.get(f"/api/requests/{rid}/brief").json()
        ck.eq(latest.get("version"), 1, "accepting decisions still waits for explicit finalize")
        ck.data.update({"selected": len(pending), "accepted_count": body.get("accepted_count"), "counts_by_decision": body.get("counts_by_decision")})

    guard(ck, s009)
    record("SCOPE-009", "Bulk decision", started, ck)

    # ------------------------------------------------------- finalize -> v2
    started = time.perf_counter()
    ck = Ck()

    def finalize_v2() -> None:
        cs = state["cs1"]
        fin = api.post(f"/api/scope-changes/{cs['id']}/finalize", {"reason": "Client reply confirmed and reviewed."})
        ck.eq(fin.status_code, 200, "change set finalize succeeds after all decisions")
        body = fin.json() if fin.status_code == 200 else {}
        ck.eq(body.get("status"), "approved", "change set status is approved (finalized)")
        ck.eq(body.get("result_version"), 2, "finalize creates approved version 2")
        result_brief = body.get("result_brief") or {}
        ck.eq(result_brief.get("version"), 2, "result_brief snapshot is version 2")
        ck.ok(result_brief.get("approved") is True, "result_brief is approved")
        for item in body.get("items", []):
            if item.get("decision") == "accepted":
                ck.ok(bool(item.get("audit_event_id")), f"accepted item {item.get('category')} linked to audit event", item.get("audit_event_id"))
                ck.eq(item.get("version_id"), body.get("result_brief_id"), f"accepted item {item.get('category')} linked to new version")
                ck.ok(bool(item.get("reviewer_id")) and bool(item.get("reviewed_at")), f"accepted item {item.get('category')} keeps reviewer/timestamp")
            ck.ok(item.get("review_status") in {"APPROVED", "REJECTED", "NOT_REQUIRED"}, f"item {item.get('category')} has a final review_status alias", item.get("review_status"))
        latest = api.get(f"/api/requests/{rid}/brief").json()
        ck.eq(latest.get("version"), 2, "latest approved brief is v2")
        v2_text = json.dumps(latest.get("content"), ensure_ascii=False)
        low = v2_text.lower()
        ck.ok("family members" in low and "household expenses" in low, "v2 confirmed scope contains approved family sharing change", low[:200])
        ck.ok("savings goals" not in low, "v2 excludes removed savings goals")
        ck.ok("weekly" not in low, "unapproved weekly modification (from a later reply) is not in v2")
        ck.ok("automatic bank synchronization" in low, "v2 records automatic bank sync as out of scope")
        confirmed_scope = (latest.get("content") or {}).get("confirmed_scope", "").lower()
        ck.ok("family members can share selected household expenses" in confirmed_scope, "added feature appears in confirmed scope")
        ck.ok("savings goals" not in confirmed_scope, "removed feature absent from confirmed scope")
        ck.ok("automatic bank synchronization" not in confirmed_scope, "out-of-scope decision does not enter confirmed scope")
        ck.ok("set monthly budgets" in confirmed_scope, "kept monthly budgets remain in confirmed scope")
        ck.ok("export financial reports" in confirmed_scope, "kept financial reports remain in confirmed scope")
        state["v2_content"] = latest["content"]
        state["v2_version"] = 2
        state["finalize_body"] = body
        ck.data.update({"change_set_id": cs["id"], "result_version": body.get("result_version"), "result_brief_id": body.get("result_brief_id"), "result_brief_version": result_brief.get("version"), "audit_event_ids": [i.get("audit_event_id") for i in body.get("items", []) if i.get("decision") == "accepted"], "review_statuses": sorted({i.get("review_status") for i in body.get("items", [])})})

    guard(ck, finalize_v2)
    record("G4", "Required scope-change record fields and finalize lineage", started, ck)

    # ------------------------------------------------------------- SCOPE-004
    started = time.perf_counter()
    ck = Ck()

    def s004() -> None:
        resp = api.post(f"/api/requests/{rid}/replies", {"text": MOD_REPLY, "author_label": "Asha (client)"})
        ck.eq(resp.status_code, 201, "modification reply accepted against approved v2")
        cs = resp.json()
        src = cs.get("source_reply") or {}
        messages[src.get("id", "")] = MOD_REPLY
        state["cs_mod"] = cs
        modified = _items(cs, "modified")
        ck.ok(len(modified) >= 1, "reply classified as a modification", [(i.get("category"), i.get("proposed_statement")) for i in cs.get("items", []) if i.get("category") != "unchanged"])
        if not modified:
            return
        item = modified[0]
        ck.eq(item.get("change_type"), "MODIFIED", "change_type alias is MODIFIED")
        ck.ok("monthly" in (item.get("old_value") or "").lower(), "old_value shows the approved monthly period", item.get("old_value"))
        ck.ok("weekly" in (item.get("proposed_value") or "").lower(), "proposed_value shows the new weekly period", item.get("proposed_value"))
        ck.ok("set" in (item.get("old_value") or "").lower() and "budget" in (item.get("proposed_value") or "").lower(), "both versions name the approved budget item", {"old": item.get("old_value"), "new": item.get("proposed_value")})
        ck.ok(item.get("proposed_quote") and "weekly" in item.get("proposed_quote").lower(), "modification links the weekly quote", item.get("proposed_quote"))
        sl = item.get("proposed_start_char")
        if isinstance(sl, int) and sl >= 0:
            ck.eq(MOD_REPLY[sl:item.get("proposed_end_char")], item.get("proposed_quote"), "modification quote offsets slice the reply exactly")
        ck.ok("changed_value_kinds" in (item.get("impact") or {}), "impact records which value kind changed", item.get("impact"))
        state["mod_item_id"] = item["id"]
        ck.data.update({"change_set_id": cs["id"], "baseline_statement": item.get("baseline_statement"), "old_value": item.get("old_value"), "proposed_value": item.get("proposed_value"), "quote": item.get("proposed_quote")})

    guard(ck, s004)
    record("SCOPE-004", "Modified requirement", started, ck)

    # --------------------------------------------- approve + finalize -> v3
    started = time.perf_counter()
    ck = Ck()

    def finalize_v3() -> None:
        cs = state.get("cs_mod") or {}
        if not cs or not state.get("mod_item_id"):
            ck.forced = "BLOCKED"
            ck.note("Modification change set was not created.")
            return
        pending = [i["id"] for i in cs.get("items", []) if i.get("decision") == "pending"]
        decided = api.post(f"/api/scope-changes/{cs['id']}/decide", {"item_ids": pending, "decision": "accept", "reason": "Weekly budget period confirmed."})
        ck.eq(decided.status_code, 200, "modification accepted")
        fin = api.post(f"/api/scope-changes/{cs['id']}/finalize", {"reason": "Approved weekly budget period."})
        ck.eq(fin.status_code, 200, "modification change set finalized")
        body = fin.json() if fin.status_code == 200 else {}
        ck.eq(body.get("result_version"), 3, "finalize creates approved version 3")
        latest = api.get(f"/api/requests/{rid}/brief").json()
        ck.eq(latest.get("version"), 3, "latest approved brief is v3")
        confirmed = (latest.get("content") or {}).get("confirmed_scope", "").lower()
        ck.ok("set weekly budgets" in confirmed, "v3 confirmed scope shows weekly budgets", confirmed[:240])
        ck.ok("set monthly budgets" not in confirmed, "old monthly budget item is replaced in v3")
        ck.ok("family members can share selected household expenses" in confirmed, "v2 approved addition survives into v3")
        ck.ok("savings goals" not in confirmed, "v2 approved removal survives into v3")
        state["v3_content"] = latest["content"]

    guard(ck, finalize_v3)
    if ck.forced != "BLOCKED":
        record("SCOPE-009B" if False else "SCOPE-004B", "Modification approved and finalized into v3", started, ck)

    # ------------------------------------------------------------- SCOPE-010
    started = time.perf_counter()
    ck = Ck()

    def s010() -> None:
        versions = api.get(f"/api/requests/{rid}/brief/versions")
        ck.eq(versions.status_code, 200, "brief version history readable")
        vlist = versions.json() if versions.status_code == 200 else []
        listed_versions = [v.get("version") for v in vlist]
        ck.ok(sorted(v for v in listed_versions if isinstance(v, int)) == [1, 2, 3], "versions 3, 2 and 1 all retained", listed_versions)
        ck.ok(listed_versions in ([1, 2, 3], [3, 2, 1]), "version history is ordered", listed_versions)
        ck.ok(all(v.get("approved") is True for v in vlist if v.get("version") in (1, 2, 3)), "every retained version remains marked approved")
        v1_now = api.get(f"/api/requests/{rid}/brief/versions/1")
        ck.eq(v1_now.status_code, 200, "historical v1 readable after v2 and v3 approvals")
        v1_content = v1_now.json().get("content") if v1_now.status_code == 200 else None
        ck.eq(v1_content, state["v1_content"], "historical v1 content is byte-for-byte the original approved snapshot")
        v1_text = json.dumps(v1_content, ensure_ascii=False).lower()
        ck.ok("savings goals" in v1_text and "set monthly budgets" in v1_text, "v1 still contains its original savings goals and monthly budgets")
        ck.ok("family members can share" not in v1_text, "v1 does not contain later approved additions")
        v2_now = api.get(f"/api/requests/{rid}/brief/versions/2")
        ck.eq(v2_now.status_code, 200, "historical v2 readable after v3 approval")
        v2_content = v2_now.json().get("content") if v2_now.status_code == 200 else None
        ck.eq(v2_content, state.get("v2_content"), "historical v2 content is unchanged by v3 approval")
        current = api.get(f"/api/requests/{rid}/brief").json()
        ck.eq(current.get("version"), 3, "current brief is v3 while history stays reproducible")
        missing = api.get(f"/api/requests/{rid}/brief/versions/99")
        ck.eq(missing.status_code, 404, "non-existent history version returns 404")
        ck.data.update({"versions": [v.get("version") for v in vlist][:5], "current_version": current.get("version"), "v1_sha_like_len": len(json.dumps(v1_content or {}, sort_keys=True)), "v2_sha_like_len": len(json.dumps(v2_content or {}, sort_keys=True))})

    guard(ck, s010)
    record("SCOPE-010", "Historical restore/inspection", started, ck)
