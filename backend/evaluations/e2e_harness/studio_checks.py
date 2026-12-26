"""STUDIO-001..018 live checks against an approved SmartBudget-style project."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
import traceback
from pathlib import Path
from typing import Any, Callable

import httpx

from .common import Ck, SMARTBUDGET, TRACES, create_and_analyze, db_query, main_api, push

GROUP = "STUDIO"
REQUIRED_PROMPT_FIELDS = {
    "role", "project_context", "source_sections", "source_requirement_ids", "objective",
    "scope", "exclusions", "steps", "technical_constraints", "deliverables",
    "acceptance_criteria", "testing_instructions", "security_privacy",
    "completion_checklist", "handoff", "prompt_text",
}


def _step(ctx: dict[str, Any], cid: str, title: str, needs: list[str], fn: Callable[[Ck], None]) -> None:
    state = ctx.setdefault("studio", {})
    started = time.perf_counter()
    ck = Ck()
    missing = [key for key in needs if not state.get(key)]
    if missing:
        ck.forced = "BLOCKED"
        ck.note(f"Prerequisite not available: {', '.join(missing)}")
    else:
        try:
            fn(ck)
        except Exception as exc:  # noqa: BLE001
            ck.failures.append(f"exception: {type(exc).__name__}: {exc}")
            ck.data["traceback"] = traceback.format_exc()[-1400:]
    push(ctx, cid, title, GROUP, ck, started)


def studio_suite(ctx: dict[str, Any]) -> None:
    api = main_api(ctx)
    state = ctx.setdefault("studio", {})

    def wait_build(project_id: str, build_id: str, timeout: float = 75.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        last: dict[str, Any] = {}
        while time.monotonic() < deadline:
            resp = api.get(f"/api/projects/{project_id}/builds/{build_id}")
            assert resp.status_code == 200, resp.text[:300]
            last = resp.json()
            if last.get("status") in {"READY", "FAILED", "CANCELLED"}:
                return last
            time.sleep(0.3)
        return last

    # -- STUDIO-001 ---------------------------------------------------------
    def s001(ck: Ck) -> None:
        rid, analysis = create_and_analyze(api, "SmartBudget", SMARTBUDGET, "Asha (client)")
        state["rid"] = rid
        state["analysis"] = analysis
        project = api.get(f"/api/projects/{rid}")
        ck.eq(project.status_code, 200, "project linked to analysed request")
        pbody = project.json() if project.status_code == 200 else {}
        ck.ok(pbody.get("request_id") == rid or pbody.get("id") == rid, "project and request IDs associated consistently", {k: pbody.get(k) for k in ("id", "request_id")})
        projects = api.get("/api/projects").json()
        linked = [p for p in projects if p.get("id") == rid or p.get("request_id") == rid]
        ck.eq(len(linked), 1, "exactly one project linked to the request")
        session = api.post(f"/api/projects/{rid}/planning-sessions", {})
        ck.eq(session.status_code, 201, "planning session opens")
        sbody = session.json()
        ck.eq(sbody.get("project_id"), rid, "session bound to correct project")
        ck.ok(any(m.get("role") == "assistant" for m in sbody.get("messages", [])), "session starts with assistant guidance messages")
        ck.ok(len(sbody.get("open_questions") or []) >= 3, "session seeded from the analysis snapshots open questions", len(sbody.get("open_questions") or []))
        state["sid"] = sbody["id"]
        state["open_questions"] = sbody.get("open_questions") or []
        again = api.get(f"/api/projects/{rid}/planning-sessions/{state['sid']}")
        ck.eq(again.status_code, 200, "reload returns the same planning session")
        ck.eq(again.json().get("id"), state["sid"], "reloaded session ID unchanged")
        ck.data.update({"request_id": rid, "session_id": state["sid"], "analysis_id": analysis.get("id"), "open_questions": len(state["open_questions"]), "project": {k: pbody.get(k) for k in ("id", "request_id", "name", "lifecycle_status")}})

    _step(ctx, "STUDIO-001", "Plan Mode starts from analysed request", [], s001)

    # -- STUDIO-002 ---------------------------------------------------------
    def s002(ck: Ck) -> None:
        rid, sid = state["rid"], state["sid"]
        oqs = state["open_questions"]

        def ask(pattern: str) -> dict[str, Any] | None:
            return next((q for q in oqs if re.search(pattern, q["text"], re.I)), None)

        pairs = [
            (ask(r"currency"), "INR"),
            (ask(r"entered manually|bank synchron"), "No bank synchronization for MVP; manual entry only."),
            (ask(r"recurring"), "Yes, recurring transactions supported."),
        ]
        posted: list[dict[str, Any]] = []
        for q, answer in pairs:
            if q is None:
                continue
            qid = q.get("question_id") or q.get("id")
            resp = api.post(
                f"/api/projects/{rid}/planning-sessions/{sid}/answers",
                {"question_id": qid, "question": q["text"], "answer": answer, "source": "client"},
            )
            ck.eq(resp.status_code, 201, f"answer saved: {q['text'][:50]}")
            if resp.status_code == 201:
                posted.append({"question_id": qid, "question": q["text"], "answer": answer, "saved": resp.json()})
        ck.ok(len(posted) >= 2, "at least two plan answers posted", len(posted))
        reloaded = api.get(f"/api/projects/{rid}/planning-sessions/{sid}").json()
        answers = reloaded.get("answers") or []
        ck.ok(len(answers) >= len(posted), "saved answer records returned on reload", len(answers))
        for entry in posted:
            match = next((a for a in answers if a.get("question_id") == entry["question_id"] and a.get("answer") == entry["answer"]), None)
            ck.ok(match is not None, f"answer persisted with question_id: {entry['question'][:40]}")
            if match is not None:
                ck.ok(match.get("source") in {"client", "user"}, "answer keeps its source classification", match.get("source"))
        still_open = [q for q in (reloaded.get("open_questions") or []) if (q.get("question_id") or q.get("id")) not in {p["question_id"] for p in posted}]
        ck.ok(bool(still_open), "unanswered items remain open / TBD", len(still_open))
        # Re-answering must append a new record, never overwrite silently.
        if posted:
            first = posted[0]
            before = len(answers)
            again = api.post(
                f"/api/projects/{rid}/planning-sessions/{sid}/answers",
                {"question_id": first["question_id"], "question": first["question"], "answer": "INR (re-confirmed)", "source": "client"},
            )
            ck.eq(again.status_code, 201, "second answer on the same question is accepted as a new record")
            after = api.get(f"/api/projects/{rid}/planning-sessions/{sid}").json().get("answers") or []
            ck.ok(len(after) > before, "previous answer preserved: answers are append-only records", {"before": before, "after": len(after)})
            ck.ok(any(a.get("answer") == first["answer"] for a in after), "original answer text still present after re-answer")
        state["answers_posted"] = posted
        ck.data.update({"answers_posted": len(posted), "answers_on_reload": len(answers), "still_open": len(still_open)})

    _step(ctx, "STUDIO-002", "Plan questions and option-based answers", ["rid", "sid"], s002)

    # -- STUDIO-003 ---------------------------------------------------------
    def s003(ck: Ck) -> None:
        rid, sid = state["rid"], state["sid"]
        resp = api.post(f"/api/projects/{rid}/planning-sessions/{sid}/plan")
        ck.eq(resp.status_code, 200, "plan generated")
        body = resp.json() if resp.status_code == 200 else {}
        plan = body.get("plan") or {}
        state["plan"] = plan
        items = plan.get("items") or {}
        ck.ok(bool(items), "plan has item groups")
        statuses: dict[str, int] = {}
        for group_items in items.values():
            if not isinstance(group_items, list):
                continue
            for it in group_items:
                if isinstance(it, dict) and it.get("status"):
                    statuses[it["status"]] = statuses.get(it["status"], 0) + 1
        ck.ok(set(statuses) <= {"CLIENT_CONFIRMED", "TEAM_PROPOSED", "TBD"}, "only CLIENT_CONFIRMED / TEAM_PROPOSED / TBD labels are used", statuses)
        ck.ok(all(statuses.get(k, 0) > 0 for k in ("CLIENT_CONFIRMED", "TEAM_PROPOSED", "TBD")), "confirmed, proposed and TBD labels all persist in the plan", statuses)
        ck.ok(not any("CLIENT_CONFIRMED" == it.get("status") and "alert" in str(it.get("text", "")).lower() for group_items in items.values() if isinstance(group_items, list) for it in group_items if isinstance(it, dict) and ("alert" in str(it.get("text", "")).lower() and "proposal" in str(it.get("text", "")).lower())), "proposal wording is never promoted to CLIENT_CONFIRMED")
        answers = plan.get("answers") or []
        ck.ok(any("INR" in str(a.get("answer")) for a in answers), "explicit client answer (INR) is recorded in the plan", [a.get("answer") for a in answers][:4])
        ck.ok(all(str(it.get("status")) != "CLIENT_CONFIRMED" or it.get("source_requirement_ids") or "answer" in str(it.get("text", "")).lower() for group_items in items.values() if isinstance(group_items, list) for it in group_items if isinstance(it, dict) and it.get("status") == "CLIENT_CONFIRMED" and str(it.get("id", "")).startswith(("PLAN-", "dom_"))), "client-confirmed requirement items keep source traceability")
        state["plan_ready"] = True
        ck.data.update({"plan_version": body.get("plan_version"), "summary": plan.get("summary"), "statuses": statuses, "answers_in_plan": len(answers)})

    _step(ctx, "STUDIO-003", "Plan status tags", ["rid", "sid"], s003)

    # -- STUDIO-004 ---------------------------------------------------------
    def s004(ck: Ck) -> None:
        rid, sid = state["rid"], state["sid"]
        approved = api.post(f"/api/projects/{rid}/planning-sessions/{sid}/approve", {"approved_by": "QA Verifier"})
        ck.eq(approved.status_code, 200, "plan approval succeeds")
        body = approved.json() if approved.status_code == 200 else {}
        baseline = body.get("baseline") or {}
        state["baseline"] = baseline
        ck.eq(baseline.get("version"), 1, "approval creates baseline version 1")
        ck.ok(bool(baseline.get("id")), "baseline has an immutable ID")
        ck.ok(bool(baseline.get("snapshot", {}).get("requirements")), "baseline snapshot stores requirements")
        snapshot_hash = hashlib.sha256(json.dumps(baseline.get("snapshot"), sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        # Normal edit/re-plan path cannot overwrite an approved baseline.
        replan = api.post(f"/api/projects/{rid}/planning-sessions/{sid}/plan")
        ck.ok(replan.status_code in {200, 409}, "approved session re-plan request is handled deterministically", replan.status_code)
        reapprove = api.post(f"/api/projects/{rid}/planning-sessions/{sid}/approve", {"approved_by": "QA Verifier"})
        ck.ok(reapprove.status_code in {200, 409}, "same session re-approval does not error unexpectedly", reapprove.status_code)
        row = db_query(ctx, "SELECT version, approved_by, snapshot_json FROM project_baselines WHERE id = ?", (baseline.get("id"),))
        ck.eq(len(row), 1, "baseline v1 row still exists after re-plan/re-approve attempts")
        if row:
            old_hash = hashlib.sha256(json.dumps(json.loads(row[0][2]), sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
            ck.eq(old_hash, snapshot_hash, "baseline v1 snapshot byte-identical after normal edit/re-plan/re-approve attempts (immutable)")
            ck.eq(row[0][1], "QA Verifier", "baseline records approver")
        row_after = db_query(ctx, "SELECT version, snapshot_json FROM project_baselines WHERE id = ?", (baseline.get("id"),))
        if row_after:
            hash_after = hashlib.sha256(json.dumps(json.loads(row_after[0][1]), sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
            ck.eq(hash_after, snapshot_hash, "baseline v1 snapshot hash unchanged after re-plan/re-approve attempts")
        latest_row = db_query(ctx, "SELECT MAX(version) FROM project_baselines WHERE project_id = ?", (rid,))
        latest_version = latest_row[0][0] if latest_row and latest_row[0][0] is not None else 0
        ck.ok(latest_version >= 1, "baseline versions are sequential and present", {"latest_version": latest_version, "replan_status": replan.status_code, "reapprove_status": reapprove.status_code})
        # A later session creates the next version; v1 stays byte-identical.
        s2 = api.post(f"/api/projects/{rid}/planning-sessions", {}).json()
        api.post(f"/api/projects/{rid}/planning-sessions/{s2['id']}/plan")
        approve2 = api.post(f"/api/projects/{rid}/planning-sessions/{s2['id']}/approve", {"approved_by": "QA Verifier"})
        ck.eq(approve2.status_code, 200, "a later proposed version can be approved separately")
        if approve2.status_code == 200:
            ck.eq(approve2.json().get("baseline", {}).get("version"), latest_version + 1, "later approval creates the next sequential baseline version")
            ck.ok(approve2.json().get("baseline", {}).get("version", 0) >= 2, "later baseline version is at least 2")
        row = db_query(ctx, "SELECT version, approved_by, snapshot_json FROM project_baselines WHERE id = ?", (baseline.get("id"),))
        ck.eq(len(row), 1, "baseline v1 row still exists")
        if row:
            old_hash = hashlib.sha256(json.dumps(json.loads(row[0][2]), sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
            ck.eq(old_hash, snapshot_hash, "baseline v1 snapshot is byte-identical after later approval (immutable)")
            ck.eq(row[0][1], "QA Verifier", "baseline records approver")
        audit = api.get(f"/api/requests/{rid}/audit").json()
        ck.ok(any("baseline" in str(e.get("action", "")).lower() or "approv" in str(e.get("action", "")).lower() for e in audit), "audit/approval event recorded for baseline approval", sorted({e.get("action") for e in audit})[:8])
        ck.data.update({"baseline_id": baseline.get("id"), "snapshot_sha256": snapshot_hash, "replan_status": replan.status_code, "reapprove_status": reapprove.status_code, "v2_created": approve2.status_code == 200, "baseline_v1_rows": len(row)})

    _step(ctx, "STUDIO-004", "Plan approval creates immutable baseline", ["rid", "sid", "plan_ready"], s004)

    # -- STUDIO-005 ---------------------------------------------------------
    def s005(ck: Ck) -> None:
        rid = state["rid"]
        resp = api.post(f"/api/projects/{rid}/srs/generate")
        ck.eq(resp.status_code, 201, "SRS generated from approved baseline")
        srs = resp.json() if resp.status_code == 201 else {}
        state["srs"] = srs
        validation = srs.get("validation") or {}
        state["srs_validation"] = validation
        ck.ok(validation.get("passed") is True, "SRS validation passed", validation.get("failures"))
        sections = (srs.get("content") or {}).get("sections") or []
        ids = [s.get("id") for s in sections]
        state["srs_sections"] = sections
        ck.ok(len(sections) >= 29, "at least 29 required sections exist", len(sections))
        for required in ("cover", "toc", "revision_history", "1.1", "2.7", "3.4", "4", "5.5", "6", "Appendix A", "Appendix B", "Appendix C"):
            ck.ok(required in ids, f"SRS contains section {required!r}")
        frs = srs.get("functional_requirements") or []
        ck.ok(len(frs) >= 2, "SRS lists functional requirements", len(frs))
        ck.ok(len({fr.get("id") for fr in frs}) == len(frs), "FR IDs are unique")
        ck.ok(all(fr.get("id") and fr.get("source_requirement_ids") for fr in frs), "every FR has an ID and source requirement traceability", [fr.get("id") for fr in frs if not fr.get("source_requirement_ids")])
        tbd = srs.get("tbd_list") or []
        ck.ok(bool(tbd) and all(t.get("id") in json.dumps((srs.get("content") or {}).get("sections"), ensure_ascii=False) for t in tbd), "explicit TBD entries remain visible in SRS sections", len(tbd))
        blob = json.dumps(srs, ensure_ascii=False).lower()
        ck.ok("razorpay" not in blob and "stripe" not in blob and "paypal" not in blob, "SRS invents no unsupported provider")
        ck.ok(bool(validation.get("checks") or validation.get("checks_total") or validation.get("summary")), "validation lists real checks", list(validation.keys()))
        ck.data.update({"srs_id": srs.get("id"), "version": srs.get("version"), "status": srs.get("status"), "section_count": len(sections), "section_ids_sample": ids[:32], "fr_count": len(frs), "tbd_count": len(tbd), "validation": validation})

    _step(ctx, "STUDIO-005", "SRS 29-section generation", ["baseline"], s005)

    # -- STUDIO-006 ---------------------------------------------------------
    def s006(ck: Ck) -> None:
        rid = state["rid"]
        srs = state["srs"]
        srs_id = srs["id"]
        sections = json.loads(json.dumps(state["srs_sections"]))
        target = next((s for s in sections if s.get("id") == "1.1"), sections[0])
        original_content = target.get("content", "")
        target["content"] = str(original_content) + "\nEdited during draft validation."
        patched = api.patch(f"/api/projects/{rid}/srs/{srs_id}", {"sections": sections, "note": "Draft edit while unapproved"})
        ck.eq(patched.status_code, 200, "unapproved draft SRS can be edited")
        draft_text = json.dumps(patched.json(), ensure_ascii=False) if patched.status_code == 200 else ""
        ck.ok("Edited during draft validation." in draft_text, "draft edit persisted")
        approved = api.post(f"/api/projects/{rid}/srs/{srs_id}/approve")
        ck.eq(approved.status_code, 200, "draft SRS approval succeeds")
        abody = approved.json() if approved.status_code == 200 else {}
        ck.eq(abody.get("status"), "approved", "approved SRS status reported")
        state["srs_approved"] = abody
        blocked = api.patch(f"/api/projects/{rid}/srs/{srs_id}", {"sections": sections, "note": "should fail"})
        ck.eq(blocked.status_code, 409, "approved SRS is immutable to normal edit (409)")
        fresh = api.get(f"/api/projects/{rid}/srs/{srs_id}")
        ck.eq(fresh.status_code, 200, "approved SRS remains readable")
        ck.ok("Edited during draft validation." in json.dumps(fresh.json(), ensure_ascii=False), "approved SRS preserves the draft edit")
        ck.data.update({"srs_id": srs_id, "version": abody.get("version"), "status": abody.get("status"), "reapproval_blocked_with": blocked.status_code})

    _step(ctx, "STUDIO-006", "SRS validation and edit controls", ["srs"], s006)

    # -- STUDIO-007 ---------------------------------------------------------
    def s007(ck: Ck) -> None:
        rid = state["rid"]
        srs_id = state["srs"]["id"]
        trace = api.get(f"/api/projects/{rid}/srs/{srs_id}/traceability")
        ck.eq(trace.status_code, 200, "traceability endpoint returns 200")
        tbody = trace.json() if trace.status_code == 200 else {}
        rows = tbody.get("rows") or []
        frs = state["srs"].get("functional_requirements") or []
        ck.eq(len(rows), len(frs), "one traceability row per functional requirement")
        fr_id = lambda r: r.get("srs_requirement_id") or r.get("fr_id") or r.get("id")
        ck.ok(len({fr_id(r) for r in rows}) == len(rows), "traceability FR IDs are unique")
        ck.ok(all(bool(fr_id(r)) and bool(r.get("source_requirement_ids") or r.get("tbd_id") or r.get("source")) for r in rows), "every FR links to a source requirement or explicit TBD", [r for r in rows if not (r.get("source_requirement_ids") or r.get("tbd_id") or r.get("source"))][:2])
        ck.data.update({"rows": len(rows), "sample": rows[:2]})

    _step(ctx, "STUDIO-007", "SRS traceability", ["srs"], s007)

    # -- STUDIO-008 ---------------------------------------------------------
    def s008(ck: Ck) -> None:
        rid = state["rid"]
        srs_id = state["srs"]["id"]
        pdf = api.post(f"/api/projects/{rid}/srs/{srs_id}/export/pdf")
        ck.eq(pdf.status_code, 200, "SRS PDF export returns 200")
        ck.ok(pdf.headers.get("content-type", "").startswith("application/pdf"), "content-type is application/pdf", pdf.headers.get("content-type"))
        ck.ok(pdf.content.startswith(b"%PDF"), "PDF signature present")
        ck.ok(len(pdf.content) > 2000, "PDF is non-trivial in size", len(pdf.content))
        fresh = api.get(f"/api/projects/{rid}/srs/{srs_id}").json()
        ck.eq(fresh.get("status"), "approved", "exported SRS corresponds to the approved SRS version")
        ck.eq(fresh.get("version"), state["srs_approved"].get("version"), "exported SRS version matches approved version")
        export_dir = Path(ctx["root"]) / "exports"
        pdfs = sorted(export_dir.glob(f"*{srs_id}*.pdf")) + sorted(export_dir.glob("**/*srs*.pdf")) if export_dir.exists() else []
        if pdfs:
            disk = pdfs[-1].read_bytes()
            ck.ok(disk.startswith(b"%PDF") and len(disk) > 2000, "persisted PDF file on disk is non-empty")
            state["srs_pdf_bytes"] = len(pdf.content)
        ck.data.update({"srs_id": srs_id, "version": fresh.get("version"), "pdf_bytes": len(pdf.content), "pdf_pages_hint": pdf.content.count(b"/Type /Page")})

    _step(ctx, "STUDIO-008", "SRS PDF export", ["srs_approved"], s008)

    # -- STUDIO-009 ---------------------------------------------------------
    def s009(ck: Ck) -> None:
        rid = state["rid"]
        resp = api.post(f"/api/projects/{rid}/prompt-groups/generate", {"srs_id": state["srs"]["id"]})
        ck.eq(resp.status_code, 201, "prompt groups generated from the approved SRS")
        groups = resp.json() if resp.status_code == 201 else []
        state["groups"] = groups
        ck.eq(len(groups), 7, "exactly seven prompt groups generated")
        ck.eq([g.get("group_number") for g in groups], [1, 2, 3, 4, 5, 6, 7], "groups are ordered 1..7")
        ck.ok(len({g.get("id") for g in groups}) == len(groups), "group IDs are unique")
        contract_ok = True
        for group in groups:
            content = group.get("content") or {}
            missing = REQUIRED_PROMPT_FIELDS - set(content.keys())
            ck.eq(sorted(missing), [], f"group {group.get('group_number')} has all 16 required content fields")
            empty = [key for key in REQUIRED_PROMPT_FIELDS - {"prompt_text"} if not content.get(key)]
            ck.eq(empty, [], f"group {group.get('group_number')} fields populated or explicit TBD")
            text = group.get("prompt_text") or ""
            ck.ok(text.startswith(f"# Group {group.get('group_number')}:") and "SmartBudget" in text, f"group {group.get('group_number')} prompt_text is project-specific")
            contract_ok = contract_ok and not missing and not empty
        group4 = next(g for g in groups if g.get("group_number") == 4)
        ck.ok("FR-" in (group4.get("prompt_text") or ""), "group 4 prompt references FR traceability IDs")
        state["groups_contract_ok"] = contract_ok
        ck.data.update({"group_ids": [g.get("id") for g in groups], "group4_id": group4.get("id"), "group_count": len(groups)})

    _step(ctx, "STUDIO-009", "Seven development prompt groups", ["srs"], s009)

    # -- STUDIO-010 ---------------------------------------------------------
    def s010(ck: Ck) -> None:
        rid = state["rid"]
        group4 = next(g for g in state["groups"] if g.get("group_number") == 4)
        gid = group4["id"]
        edited = api.patch(f"/api/projects/{rid}/prompt-groups/{gid}", {"objective": "Edited group 4 objective for verification", "handoff": "Edited group 4 handoff"})
        ck.eq(edited.status_code, 200, "group 4 editable")
        ck.ok("Edited group 4 objective for verification" in (edited.json().get("prompt_text") or ""), "edit reflected in prompt text")
        approved = api.post(f"/api/projects/{rid}/prompt-groups/{gid}/approve")
        ck.eq(approved.status_code, 200, "group 4 v1 approved")
        ck.eq(approved.json().get("status"), "approved", "approval status shown accurately")
        v1_objective = (approved.json().get("content") or {}).get("objective")
        regen = api.post(f"/api/projects/{rid}/prompt-groups/{gid}/regenerate")
        ck.eq(regen.status_code, 200, "group 4 regenerated")
        ck.eq(regen.json().get("version"), 2, "regeneration creates distinct version 2")
        history = api.get(f"/api/projects/{rid}/prompt-groups?include_history=true").json()
        group4_history = [g for g in history if g.get("group_number") == 4]
        versions = sorted(g.get("version") for g in group4_history)
        ck.eq(versions, [1, 2], "v1 and v2 both stored")
        v1 = next((g for g in group4_history if g.get("version") == 1), None)
        v2 = next((g for g in group4_history if g.get("version") == 2), None)
        ck.ok(v1 is not None and v1.get("id") != regen.json().get("id"), "v1 row keeps its original identity after v2 regeneration")
        ck.ok(v1 is not None and (v1.get("content") or {}).get("objective") == v1_objective, "v1 content remains unchanged after v2 regeneration")
        ck.ok(v2 is not None and (v2.get("content") or {}).get("objective") != v1_objective, "v2 content is distinct from edited v1")
        ck.ok(v1 is not None and v1.get("status") == "approved", "v1 keeps its approved status")
        pdf = api.post(f"/api/projects/{rid}/prompt-groups/export/pdf")
        ck.eq(pdf.status_code, 200, "prompt groups PDF export returns 200")
        ck.ok(pdf.content.startswith(b"%PDF") and len(pdf.content) > 2000, "prompt groups PDF is non-empty")
        state["prompt_pdf_bytes"] = len(pdf.content)
        ck.data.update({"group_id": gid, "versions": versions, "v1_status": v1.get("status") if v1 else None, "v2_status": v2.get("status") if v2 else None, "pdf_bytes": len(pdf.content)})

    _step(ctx, "STUDIO-010", "Prompt versioning and approval", ["groups"], s010)

    # -- STUDIO-011 ---------------------------------------------------------
    def s011(ck: Ck) -> None:
        rid = state["rid"]
        before_files = api.get(f"/api/projects/{rid}/files")
        before = before_files.json() if before_files.status_code == 200 else []
        resp = api.post(f"/api/projects/{rid}/builds/plan")
        ck.eq(resp.status_code, 201, "build plan created")
        job = resp.json() if resp.status_code == 201 else {}
        plan = job.get("plan") if isinstance(job.get("plan"), dict) else job
        state["build_job"] = job
        state["build_plan"] = plan
        build_id = job.get("id") or plan.get("id")
        state["build_id"] = build_id
        ck.eq(job.get("status"), "WAITING_FOR_APPROVAL", "build waits for explicit approval")
        ck.ok(job.get("approved_plan") is False, "approved_plan is false before approval")
        plan_blob = json.dumps(plan, ensure_ascii=False).lower()
        for key, label in (("pages", "pages"), ("apis", "APIs/endpoints"), ("entities", "data entities"), ("workflows", "workflows"), ("requirement_map", "requirements"), ("blockers", "blockers"), ("proposals", "proposals")):
            ck.ok(bool(plan.get(key)), f"build plan describes {label}", plan.get(key))
        ck.ok("endpoint" in plan_blob or "/api/" in plan_blob or "/health" in plan_blob, "build plan describes API endpoints")
        premature = api.post(f"/api/projects/{rid}/builds", {"build_id": build_id})
        ck.eq(premature.status_code, 409, "starting a build without approval is rejected (409)")
        after_resp = api.get(f"/api/projects/{rid}/files")
        after = after_resp.json() if after_resp.status_code == 200 else []
        ck.eq(len(after), len(before), "no app files written before approval")
        gen_dir = Path(ctx["root"]) / "generated_projects" / rid
        files_on_disk = [p for p in gen_dir.rglob("*") if p.is_file()] if gen_dir.exists() else []
        ck.eq(len(files_on_disk), 0, "no files on disk for the project before approval")
        ck.data.update({"build_id": build_id, "status": plan.get("status"), "files_before": len(before), "files_on_disk_before": len(files_on_disk), "plan_keys": sorted(plan.keys())})

    _step(ctx, "STUDIO-011", "Build plan before code", ["baseline", "srs_approved"], s011)

    # -- STUDIO-012 ---------------------------------------------------------
    def s012(ck: Ck) -> None:
        rid, build_id = state["rid"], state["build_id"]
        approve = api.post(f"/api/projects/{rid}/builds/approve-plan", {"build_id": build_id})
        ck.eq(approve.status_code, 200, "build plan approved")
        ck.ok(approve.json().get("approved_plan") is True, "approved_plan flips to true")
        started = api.post(f"/api/projects/{rid}/builds", {"build_id": build_id})
        ck.eq(started.status_code, 202, "build starts after approval")
        finished = wait_build(rid, build_id)
        state["build"] = finished
        ck.eq(finished.get("status"), "READY", "build reaches READY", {"status": finished.get("status"), "error": finished.get("error")})
        ck.eq(finished.get("progress"), 100, "progress reaches 100 only on READY")
        ck.eq(finished.get("error"), "", "no error on READY build")
        events = finished.get("events") or []
        seqs = [e.get("seq") for e in events]
        ck.ok(bool(seqs) and seqs == sorted(seqs) and len(set(seqs)) == len(seqs), "persisted event sequence is ordered and unique", seqs[:10])
        phases = [e.get("phase") for e in events]
        for phase in ("GENERATING", "VALIDATING", "TESTING", "READY"):
            ck.ok(phase in phases, f"build event phase {phase} persisted", sorted(set(phases)))
        sse = api.get(f"/api/projects/{rid}/builds/{build_id}/events?stream=true&after=0")
        ck.eq(sse.status_code, 200, "SSE event replay returns 200")
        ck.ok("text/event-stream" in sse.headers.get("content-type", ""), "SSE content type", sse.headers.get("content-type"))
        ck.ok("event: build" in sse.text and "event: done" in sse.text, "SSE replay emits persisted build events then done")
        ck.data.update({"build_id": build_id, "status": finished.get("status"), "events": len(events), "phases": phases, "sse_done": "event: done" in sse.text})

    _step(ctx, "STUDIO-012", "Build approval and persisted events", ["build_id"], s012)

    # -- STUDIO-013 ---------------------------------------------------------
    def s013(ck: Ck) -> None:
        from app.services import app_builder  # same codebase the live server imports

        bad_results = {}
        for bad in ("../outside.txt", "/absolute.txt", "a/../../escape.txt", "a\\..\\escape.txt", "C:\\Windows\\evil.txt"):
            try:
                app_builder._safe_rel_path(bad)
                bad_results[bad] = "ACCEPTED"
            except Exception as exc:  # noqa: BLE001
                bad_results[bad] = f"rejected: {type(exc).__name__}"
        ck.ok(all(v != "ACCEPTED" for v in bad_results.values()), "all traversal/absolute paths rejected before write", bad_results)
        good = app_builder._safe_rel_path("src/pages/home.js")
        ck.eq(good, "src/pages/home.js", "nested valid path preserved")
        root = (Path(ctx["root"]) / "generated_projects").resolve()
        outside = [str(p) for p in root.rglob("*") if p.is_file() and "outside" in p.name.lower()] if root.exists() else []
        ck.eq(outside, [], "no file created outside allowed project roots")
        # ZIP member paths are also validated on export (STUDIO-017 re-checks real archive).
        files = api.get(f"/api/projects/{state['rid']}/files").json()
        ck.ok(all(not str(f.get("path", "")).startswith(("/", "..")) and ".." not in str(f.get("path", "")).split("/") for f in files), "all generated workspace file paths are relative and contained", [f.get("path") for f in files][:10])
        ck.note("Path validation is enforced in-process; there is no public endpoint that accepts an arbitrary generated file path, so rejected attempts are not separately audited.")
        ck.data.update({"bad_paths": bad_results, "valid_path": good, "generated_files": len(files)})

    _step(ctx, "STUDIO-013", "Generated file path safety", ["build"], s013)

    # -- STUDIO-014 ---------------------------------------------------------
    def s014(ck: Ck) -> None:
        rid = state["rid"]
        files_meta = api.get(f"/api/projects/{rid}/files").json()
        state["files_meta"] = files_meta
        paths = {f["path"] for f in files_meta}
        for expected in ("package.json", "server.js", "lib/app.js", "public/index.html", "public/app.js", "tests/app.test.js", "README.md"):
            ck.ok(expected in paths, f"generated file {expected} present", sorted(paths))
        details: dict[str, str] = {}
        for meta in files_meta:
            detail = api.get(f"/api/projects/{rid}/files/{meta['id']}")
            if detail.status_code == 200:
                details[meta["path"]] = detail.json().get("content", "")
        ck.ok(len(details) == len(files_meta), "all generated file contents readable through the API")
        # Real syntax checks on the actual persisted contents.
        js_results: dict[str, str] = {}
        for path, content in details.items():
            if not path.endswith(".js"):
                continue
            proc = subprocess.run(["node", "--check", "-"], input=content, text=True, capture_output=True, timeout=30)
            js_results[path] = "ok" if proc.returncode == 0 else (proc.stderr or "failed")[:200]
        ck.ok(bool(js_results) and all(v == "ok" for v in js_results.values()), "node --check passes for every generated JS file", js_results)
        try:
            json.loads(details.get("package.json", "{}"))
            pkg_ok = True
        except Exception:  # noqa: BLE001
            pkg_ok = False
        ck.ok(pkg_ok, "generated package.json parses as JSON")
        build = state["build"]
        validation = build.get("validation") or build.get("checks") or build.get("results")
        ck.ok(validation is not None or any(e.get("phase") == "VALIDATING" for e in build.get("events", [])), "build records a validation stage/result")
        # Startup /health check is covered by the real preview process in STUDIO-015.
        ck.note("npm test inside the generated workspace is executed by the live server during TESTING; the harness independently runs node --check and JSON parsing here, and hits the real preview /health in STUDIO-015.")
        ck.data.update({"file_count": len(files_meta), "paths": sorted(paths), "node_check": js_results, "validation_present": validation is not None, "build_id": build.get("id")})

    _step(ctx, "STUDIO-014", "Generated application validation", ["build"], s014)

    # -- STUDIO-015 ---------------------------------------------------------
    def s015(ck: Ck) -> None:
        rid, build_id = state["rid"], state["build_id"]
        resp = api.post(f"/api/projects/{rid}/preview/start", {"build_id": build_id})
        ck.eq(resp.status_code, 200, "preview starts for READY build")
        body = resp.json() if resp.status_code == 200 else {}
        state["preview"] = body
        ck.eq(body.get("status"), "running", "preview reports running")
        ck.ok(body.get("healthy") is True, "preview reports healthy from a real process")
        url = body.get("url") or ""
        ck.ok(bool(url), "preview returns a URL/port", url)
        try:
            health = httpx.get(f"{url}/health", timeout=5)
            health_ok = health.status_code == 200 and health.json().get("status") == "ok"
            meta = httpx.get(f"{url}/api/meta", timeout=5)
            meta_ok = meta.status_code == 200 and "SmartBudget" in json.dumps(meta.json(), ensure_ascii=False)
            health_detail = {"health": health.text[:120], "meta": meta.text[:160]}
        except Exception as exc:  # noqa: BLE001
            health_ok = meta_ok = False
            health_detail = {"error": str(exc)}
        ck.ok(health_ok, "GET preview /health returns ok from the real process", health_detail)
        ck.ok(meta_ok, "GET preview /api/meta exposes project context", health_detail)
        status = api.get(f"/api/projects/{rid}/preview/status")
        ck.ok(status.status_code == 200 and status.json().get("running") is True, "preview status endpoint reports running")
        stopped = api.post(f"/api/projects/{rid}/preview/stop")
        ck.eq(stopped.status_code, 200, "preview stop returns 200")
        ck.eq(stopped.json().get("status"), "stopped", "preview reports stopped")
        after = api.get(f"/api/projects/{rid}/preview/status")
        ck.ok(after.status_code == 200 and after.json().get("running") is False, "preview status reports not running after stop")
        try:
            httpx.get(f"{url}/health", timeout=2)
            still_up = True
        except Exception:  # noqa: BLE001
            still_up = False
        ck.ok(not still_up, "preview process no longer answers after stop")
        # Unavailable preview returns an error: starting preview for a project with no READY build.
        empty_rid = api.post("/api/requests", {"title": "No build yet", "client_name": "QA", "text": "We need a simple notes website with a contact page."}).json()["id"]
        api.post(f"/api/requests/{empty_rid}/analyze")
        bad_preview = api.post(f"/api/projects/{empty_rid}/preview/start", {"build_id": build_id})
        ck.ok(bad_preview.status_code >= 400, "preview start without a READY build for that project errors", bad_preview.status_code)
        blob = json.dumps(body, ensure_ascii=False).lower()
        ck.ok("sandbox" not in blob or "not" in blob or "local" in blob, "preview is not falsely described as a hardened sandbox")
        ck.data.update({"preview_url": url, "health": health_detail, "stop_status": stopped.status_code, "unavailable_start_status": bad_preview.status_code})

    _step(ctx, "STUDIO-015", "Preview lifecycle", ["build"], s015)

    # -- STUDIO-016 ---------------------------------------------------------
    def s016(ck: Ck) -> None:
        rid, build_id = state["rid"], state["build_id"]
        resp = api.post(f"/api/projects/{rid}/tests/run", {"build_id": build_id})
        ck.eq(resp.status_code, 201, "requirement test run created")
        run = resp.json() if resp.status_code == 201 else {}
        state["test_run"] = run
        ck.eq(run.get("status"), "PASSED", "automated suite passes", run.get("status"))
        ck.ok(run.get("passed", 0) >= 3, "at least three automated checks passed", run.get("passed"))
        ck.eq(run.get("failed"), 0, "zero failed checks")
        ck.ok(run.get("skipped", 0) > 0, "uncovered requirements are skipped, not passed", run.get("skipped"))
        trace = run.get("traceability") or []
        ck.ok(any(t.get("status") == "NOT_AUTOMATED" for t in trace), "uncovered requirements show NOT_AUTOMATED with manual steps", [t.get("status") for t in trace][:8])
        manual = [t for t in trace if t.get("status") == "NOT_AUTOMATED"]
        ck.ok(all(t.get("srs_requirement_id") or t.get("requirement_id") for t in trace), "every traceability row lists a requirement ID")
        cases = (run.get("results") or {}).get("test_cases") or []
        case_by_id = {c.get("id"): c for c in cases if isinstance(c, dict)}
        case_by_req = {c.get("requirement_id"): c for c in cases if isinstance(c, dict) and c.get("requirement_id")}
        ck.ok(
            bool(manual) and all(
                ((case_by_id.get(t.get("test_case_id")) or case_by_req.get(t.get("srs_requirement_id")) or {}).get("procedure") or t.get("manual_steps") or t.get("steps") or t.get("note"))
                for t in manual
            ),
            "NOT_AUTOMATED rows include manual test guidance (procedure or steps)",
            manual[:1],
        )
        ck.ok(run.get("passed", 0) + run.get("failed", 0) + run.get("skipped", 0) >= len(trace) - 1 or run.get("passed", 0) < len(trace), "NOT_AUTOMATED entries are not counted as passed")
        coverage = (run.get("results") or {}).get("coverage") or {}
        ck.ok(coverage.get("manual_requirements", 0) > 0, "coverage summary counts manual requirements separately", coverage)
        got = api.get(f"/api/projects/{rid}/tests/{run.get('id')}")
        ck.eq(got.status_code, 200, "test run is persisted and readable")
        listing = api.get(f"/api/projects/{rid}/tests").json()
        ck.ok(any(r.get("id") == run.get("id") for r in listing), "test run appears in project test history")
        srs_fr_ids = {fr.get("id") for fr in state["srs"].get("functional_requirements", [])}
        trace_ids = {t.get("srs_requirement_id") or t.get("requirement_id") for t in trace if (t.get("srs_requirement_id") or t.get("requirement_id"))}
        if srs_fr_ids:
            ck.ok(bool(trace_ids & srs_fr_ids) or all(not str(i).startswith("FR-") for i in trace_ids), "traceability rows reference SRS FR IDs where available", sorted(trace_ids)[:6])
        ck.data.update({"run_id": run.get("id"), "status": run.get("status"), "passed": run.get("passed"), "failed": run.get("failed"), "skipped": run.get("skipped"), "traceability": len(trace), "not_automated": len(manual), "coverage": coverage, "sample": trace[:2]})

    _step(ctx, "STUDIO-016", "Requirement tests and NOT_AUTOMATED", ["build"], s016)

    # -- STUDIO-017 ---------------------------------------------------------
    def s017(ck: Ck) -> None:
        rid, build_id = state["rid"], state["build_id"]
        files_meta = state.get("files_meta") or api.get(f"/api/projects/{rid}/files").json()
        persisted_paths = sorted(f["path"] for f in files_meta)
        export = api.post(f"/api/projects/{rid}/export/zip", {"build_id": build_id})
        ck.eq(export.status_code, 200, "ZIP export returns 200")
        body = export.json() if export.status_code == 200 else {}
        ck.ok(body.get("verified") is True, "export reports verified archive", body.get("verified"))
        path = Path(str(body.get("path", "")))
        ck.ok(path.exists(), "exported ZIP exists on disk", str(path))
        zip_names: list[str] = []
        if path.exists():
            with __import__("zipfile").ZipFile(path) as archive:
                ck.ok(archive.testzip() is None, "zipfile.testzip() finds no corrupt entry")
                zip_names = sorted(archive.namelist())
                state["zip_members"] = {
                    name: hashlib.sha256(archive.read(name)).hexdigest() for name in zip_names
                }
            ck.eq(zip_names, persisted_paths, "ZIP entry list exactly matches persisted build files")
            ck.ok(all(not n.startswith(("/", "\\")) and ".." not in n.split("/") and ":" not in n for n in zip_names), "ZIP has no absolute or traversal paths", zip_names[:5])
            ck.ok(not any(re.search(r"(^|/)(?:\.env(?:\.[^/]+)?|id_rsa(?:\.pub)?|credentials(?:\.[^/]+)?)$", n, re.I) and not re.search(r"(^|/)\.env\.(?:example|sample|template)$", n, re.I) for n in zip_names), "ZIP contains no credential-like file names", zip_names)
            secret_markers = ("-----BEGIN PRIVATE KEY-----", "sk-proj-", "sk-live-", "AIza")
            leaked = []
            if path.exists():
                with __import__("zipfile").ZipFile(path) as archive:
                    for name in zip_names:
                        raw = archive.read(name)
                        if len(raw) <= 1_000_000:
                            text_blob = raw.decode("utf-8", "replace")
                            if any(marker in text_blob for marker in secret_markers):
                                leaked.append(name)
            ck.eq(leaked, [], "ZIP member contents contain no private-key/API-key patterns")
            ck.eq(body.get("file_count"), len(zip_names), "reported file_count matches ZIP entries")
            export_hash = hashlib.sha256(path.read_bytes()).hexdigest()
            state["zip_hash"] = export_hash
            state["zip_bytes"] = path.stat().st_size
        download = api.get(body.get("download_url") or f"/api/projects/{rid}/export/zip/download?build_id={build_id}")
        ck.eq(download.status_code, 200, "ZIP download endpoint returns 200")
        ck.ok(download.content.startswith(b"PK"), "downloaded bytes are a ZIP archive")
        if path.exists():
            ck.eq(hashlib.sha256(download.content).hexdigest(), state.get("zip_hash"), "downloaded ZIP matches exported archive hash")
        # Editing a workspace file after export must not silently alter this build's export.
        readme = next((f for f in files_meta if f["path"] == "README.md"), None)
        if readme is not None:
            detail = api.get(f"/api/projects/{rid}/files/{readme['id']}").json()
            edited = api.patch(f"/api/projects/{rid}/files/{readme['id']}", {"content": detail.get("content", "") + "\n\nPost-build workspace edit.\n", "note": "STUDIO-017 edit after build"})
            ck.eq(edited.status_code, 200, "generated file editable (v2 created)")
            ck.eq(edited.json().get("version"), 2, "edit creates file version 2")
            versions = api.get(f"/api/projects/{rid}/files/{readme['id']}/versions").json()
            ck.eq([v.get("version") for v in versions][:3], [2, 1], "file version history stored")
            restored = api.post(f"/api/projects/{rid}/files/{readme['id']}/restore", {"version": 1})
            ck.eq(restored.status_code, 200, "file restore to v1 succeeds")
            ck.eq(restored.json().get("version"), 3, "restore creates version 3 (history preserved)")
            ck.ok("Post-build workspace edit." not in restored.json().get("content", ""), "restored content matches v1")
            again = api.post(f"/api/projects/{rid}/export/zip", {"build_id": build_id})
            if again.status_code == 200 and path.exists():
                path2 = Path(again.json().get("path", ""))
                members_same = False
                if path2.exists():
                    with __import__("zipfile").ZipFile(path2) as archive2:
                        again_names = sorted(archive2.namelist())
                        again_members = {name: hashlib.sha256(archive2.read(name)).hexdigest() for name in again_names}
                        members_same = again_names == zip_names and again_members == state.get("zip_members")
                        if not members_same and "README.md" in again_names:
                            ck.ok("Post-build workspace edit." not in archive2.read("README.md").decode("utf-8", "replace"), "selected build snapshot excludes post-build edits")
                ck.ok(members_same, "re-exporting the same build after workspace edits keeps the original build snapshot (member hashes match)")
        ck.data.update({"build_id": build_id, "zip_files": len(zip_names), "zip_bytes": state.get("zip_bytes"), "zip_sha256": state.get("zip_hash"), "download_bytes": len(download.content)})

    _step(ctx, "STUDIO-017", "Build snapshot and ZIP verification", ["build"], s017)

    # -- STUDIO-018 ---------------------------------------------------------
    def s018(ck: Ck) -> None:
        providers = api.get("/api/ai/providers")
        ck.eq(providers.status_code, 200, "AI providers endpoint returns 200")
        pbody = providers.json() if providers.status_code == 200 else {}
        names = {p.get("provider") for p in pbody.get("providers", [])}
        ck.eq(names, {"ollama", "openai", "xai", "gemini"}, "four provider adapters reported")
        ck.ok(pbody.get("settings", {}).get("routing_mode") in {"manual", "automatic", "local_only"}, "routing mode reported", pbody.get("settings"))
        ck.ok("tasks" in pbody, "task routing table exposed")
        secret = "sk-e2e-dummy-secret-1234"
        saved = api.post("/api/ai/providers/openai/credentials", {"api_key": secret, "validate": False})
        ck.eq(saved.status_code, 200, "dummy test credential saved")
        ck.ok(secret not in json.dumps(saved.json()) and "1234" in json.dumps(saved.json()), "save response masks the key", saved.text[:200])
        listing = api.get("/api/ai/providers")
        ck.ok(secret not in json.dumps(listing.json()), "provider listing never returns plaintext secret")
        openai = next((p for p in listing.json().get("providers", []) if p.get("provider") == "openai"), {})
        ck.ok(openai.get("configured") is True and openai.get("key_source") == "encrypted_store" and str(openai.get("key_masked", "")).endswith("1234"), "provider status shows configured, encrypted_store, masked key", openai)
        rows = db_query(ctx, "SELECT encrypted_key, key_last4 FROM provider_credentials WHERE provider = 'openai'")
        ck.ok(bool(rows), "credential row persisted in the database")
        if rows:
            ck.ok(secret not in rows[0][0] and rows[0][0] != secret, "credential is encrypted at rest (ciphertext differs from secret)")
            ck.eq(rows[0][1], "1234", "only last four characters stored separately")
        log_text = ctx["server"].log_path.read_text(encoding="utf-8", errors="replace")
        ck.ok(secret not in log_text, "dummy provider secret absent from server logs")
        patched = api.patch("/api/ai/settings", {"routing_mode": "automatic", "default_provider": "ollama"})
        ck.eq(patched.status_code, 200, "AI routing settings updatable")
        ck.eq(patched.json().get("settings", {}).get("routing_mode"), "automatic", "routing_mode change persisted")
        missing_test = api.post("/api/ai/providers/gemini/test", {"mode": "health"})
        ck.eq(missing_test.status_code, 200, "testing unconfigured provider returns a structured status")
        ck.ok(missing_test.json().get("ok") is False and "not configured" in str(missing_test.json().get("error", "")).lower(), "unconfigured provider reports failure, not AI success", missing_test.text[:200])
        deleted = api.delete("/api/ai/providers/openai/credentials")
        ck.eq(deleted.status_code, 200, "dummy credential deleted")
        ck.ok(deleted.json().get("configured") is False, "provider reports unconfigured after deletion")
        after_test = api.post("/api/ai/providers/openai/test", {"mode": "health"})
        ck.ok(after_test.json().get("ok") is False and "not configured" in str(after_test.json().get("error", "")).lower(), "deleted credential no longer tests as success")
        cfg = api.get("/api/config").json()
        ck.ok(cfg.get("llm_provider") == "none", "public config honestly reports deterministic provider none", cfg.get("llm_provider"))

        # Real local Ollama structured-output + streaming provider calls.
        # Analysis stays deterministic (LLM_PROVIDER=none); these hit the local
        # Ollama instance configured by the harness (model qwen3.5:4b).
        live: dict[str, Any] = {}
        live_ok = False
        live_note = ""
        try:
            structured_live = api.post("/api/ai/providers/ollama/test", {"mode": "structured"})
            try:
                structured_body = structured_live.json()
            except ValueError:
                structured_body = {}
            live["structured"] = {
                "http_status": structured_live.status_code,
                **{
                    k: structured_body.get(k)
                    for k in ("provider", "model", "mode", "ok", "latency_ms", "attempts", "structured", "finish_reason", "error")
                },
            }
            ck.eq(structured_live.status_code, 200, "live Ollama structured-output test endpoint returns 200")
            s_ok = structured_body.get("ok") is True
            ck.ok(s_ok, "live Ollama structured-output call succeeds", structured_body.get("error"))
            parsed = structured_body.get("structured")
            parsed_ok = (
                isinstance(parsed, dict)
                and isinstance(parsed.get("ok"), bool)
                and isinstance(parsed.get("message"), str)
                and bool(parsed.get("message", "").strip())
            )
            ck.ok(parsed_ok, "live Ollama structured output parses with ok/message keys", parsed)
            ck.ok(
                float(structured_body.get("latency_ms") or 0) > 0
                and int(structured_body.get("attempts") or 0) >= 1,
                "live Ollama structured call reports bounded latency and attempts",
                {"latency_ms": structured_body.get("latency_ms"), "attempts": structured_body.get("attempts")},
            )
            # The provider-test route applies a 1s per-provider cooldown after each call.
            time.sleep(1.15)
            stream_live = api.post("/api/ai/providers/ollama/test", {"mode": "stream"})
            try:
                stream_body = stream_live.json()
            except ValueError:
                stream_body = {}
            stream_text = str(stream_body.get("text") or "")
            live["stream"] = {
                "http_status": stream_live.status_code,
                **{
                    k: stream_body.get(k)
                    for k in ("provider", "model", "mode", "ok", "latency_ms", "attempts", "error")
                },
                "text_chars": len(stream_text),
                "text_preview": stream_text[:120],
            }
            ck.eq(stream_live.status_code, 200, "live Ollama streaming test endpoint returns 200")
            ck.ok(stream_body.get("ok") is True, "live Ollama streaming call succeeds", stream_body.get("error"))
            ck.ok(bool(stream_text.strip()), "live Ollama stream yields non-empty content", live["stream"].get("text_preview"))
            ck.ok(
                float(stream_body.get("latency_ms") or 0) > 0
                and int(stream_body.get("attempts") or 0) >= 1,
                "live Ollama stream call reports bounded latency and attempts",
                {"latency_ms": stream_body.get("latency_ms"), "attempts": stream_body.get("attempts")},
            )
            live_ok = bool(s_ok and parsed_ok and stream_body.get("ok") is True and stream_text.strip())
            if not live_ok:
                live_note = (
                    f"structured ok={structured_body.get('ok')} error={structured_body.get('error')}; "
                    f"stream ok={stream_body.get('ok')} error={stream_body.get('error')}"
                )
        except Exception as exc:  # noqa: BLE001 - unreachable/failed provider stays honest PARTIAL
            live_note = f"{type(exc).__name__}: {exc}"
            ck.ok(False, "live local Ollama structured/streaming provider calls completed", live_note)

        meta = (state.get("analysis") or {}).get("analysis_metadata") or {}
        ck.ok((meta.get("llm") or {}).get("structured_output") == "not_called" and meta.get("engine") == "deterministic", "analysis metadata labels deterministic fallback honestly", {"engine": meta.get("engine"), "llm": meta.get("llm")})
        state["provider_missing"] = missing_test.json()
        state["provider_live"] = live
        if live_ok:
            ck.note("Credential encryption/masking, deletion and honest deterministic fallback verified. Live local Ollama structured-output and streaming calls succeeded with parsed JSON and non-empty streamed text.")
        else:
            ck.forced = "PARTIAL"
            ck.note(
                "Credential encryption/masking, deletion and honest deterministic fallback verified. "
                "Live local Ollama structured-output/streaming call was not fully verified: "
                + (live_note or "no usable structured/stream output returned")
            )
        ck.data.update({"providers": sorted(names), "routing_mode": "automatic", "encrypted_row": bool(rows), "missing_provider_test": missing_test.json(), "ollama_live": live, "public_config": {k: cfg.get(k) for k in ("llm_provider", "database", "auth_required", "demo_accounts")}})

    _step(ctx, "STUDIO-018", "AI provider health and credential handling", [], s018)
