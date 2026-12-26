"""Pure helpers for the question-answer lifecycle (CORE-013 / CORE-014).

Keeping these transformations outside the FastAPI route makes them easy to
unit-test and keeps the HTTP handler focused on persistence, locking and
auditing.
"""

from __future__ import annotations

import re
from typing import Any

from app.services.risk import apply_radar_caps, evaluate_radar


def _normalise(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def _tokens(value: str) -> set[str]:
    stop = {
        "the", "and", "for", "with", "that", "this", "from", "into", "must", "should",
        "which", "what", "when", "will", "are", "can", "does", "should", "supported",
        "support", "first", "release", "system", "users", "user", "their", "have",
    }
    return {w for w in re.findall(r"[a-z]{3,}", value.lower()) if w not in stop}


def resolve_missing_requirement(
    question: dict[str, Any],
    findings: list[dict[str, Any]],
    requirements: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Find the missing decision requirement linked to a question, if any."""
    linked_id = str(question.get("linked_requirement_id") or "")
    if linked_id:
        linked = next((r for r in requirements if r.get("id") == linked_id), None)
        if linked is not None and (
            linked.get("status") == "missing"
            or linked.get("resolution_source") == "question_answer"
        ):
            # A previously answered question stays linked to its requirement so
            # re-answering/correcting it updates the same record in place.
            return linked
    finding = next(
        (f for f in findings if f.get("id") and f.get("id") == question.get("finding_id")),
        None,
    )
    missing = [r for r in requirements if r.get("status") == "missing"]
    if not missing:
        return None
    if finding is not None:
        if finding.get("type") != "missing_decision" and not finding.get("issue"):
            return None
        for label in (finding.get("issue"), finding.get("title"), finding.get("clarification_question")):
            normalized = _normalise(label or "")
            if not normalized:
                continue
            exact = next((r for r in missing if _normalise(r.get("statement") or "") == normalized), None)
            if exact is not None:
                return exact
        # Requirement IDs are generated separately from finding IDs, so use a
        # deterministic token-overlap fallback when exact labels differ.
        finding_tokens = _tokens(str(finding.get("issue") or finding.get("title") or ""))
        best: tuple[float, int, dict[str, Any]] | None = None
        for index, req in enumerate(missing):
            req_tokens = _tokens(str(req.get("statement") or ""))
            if not finding_tokens or not req_tokens:
                continue
            score = len(finding_tokens & req_tokens) / len(finding_tokens | req_tokens)
            if best is None or (score, -index) > (best[0], best[1]):
                best = (score, -index, req)
        if best is not None and best[0] >= 0.5:
            return best[2]

    # Last resort for questions without a finding (for example a follow-up
    # that directly mirrors an open decision): strong overlap with the text.
    q_tokens = _tokens(str(question.get("text") or ""))
    best_q: tuple[float, int, dict[str, Any]] | None = None
    for index, req in enumerate(missing):
        req_tokens = _tokens(str(req.get("statement") or ""))
        if not q_tokens or not req_tokens:
            continue
        score = len(q_tokens & req_tokens) / len(q_tokens | req_tokens)
        if best_q is None or (score, -index) > (best_q[0], best_q[1]):
            best_q = (score, -index, req)
    if best_q is not None and best_q[0] >= 0.6:
        return best_q[2]
    return None


def _resolved_statement(requirement: dict[str, Any], question: dict[str, Any], answer: str) -> str:
    """Display label for a decision confirmed by a human answer.

    The answer itself is the approved scope; the original question is retained
    separately in ``original_statement`` / ``question_text`` for traceability.
    """
    clean = re.sub(r"\s+", " ", str(answer or "")).strip()
    if clean:
        return clean
    return str(requirement.get("statement") or question.get("text") or "").strip()


def confirm_linked_requirement(
    question: dict[str, Any],
    requirement: dict[str, Any],
    findings: list[dict[str, Any]],
    *,
    answer: str,
    timestamp: str,
    actor: str,
) -> bool:
    """Move a linked missing decision to human-approved confirmed scope.

    The client's answer replaces the placeholder/question wording in the
    requirement's displayed ``statement``; the original question stays on the
    requirement and on the question row for audit. Re-answering updates the
    same requirement in place and keeps the first original statement.
    """
    changed = False
    previous_status = requirement.get("status")
    previous_answer = requirement.get("human_answer")
    previous_statement = requirement.get("statement")
    original_statement = requirement.get("original_statement") or previous_statement or ""
    question_text = str(question.get("text") or "").strip()
    resolved = _resolved_statement(requirement, question, answer)
    previous_label = str(requirement.get("label") or "").strip()
    if previous_label and previous_label != "Missing decision":
        # Preserve whatever label the requirement originally carried (usually
        # "Missing decision") so reopening can restore it.
        requirement["original_label"] = requirement.get("original_label") or previous_label

    requirement["status"] = "confirmed"
    requirement["evidence_status"] = "human_approved"
    requirement["human_answer"] = resolved
    requirement["answer"] = resolved
    requirement["approved_by"] = actor
    requirement["approved_at"] = timestamp
    requirement["resolution_source"] = "question_answer"
    requirement["resolution"] = "human_approved"
    requirement["resolved"] = True
    requirement["resolved_question_id"] = question.get("id", "")
    requirement["original_statement"] = original_statement
    requirement["question_text"] = question_text
    requirement["original_question"] = question_text
    requirement["statement"] = resolved
    # A confirmed answer is no longer a missing decision; update the display
    # label used by the review/scope cards (kept in the baseline snapshot).
    requirement["label"] = "Confirmed decision"
    requirement["reason"] = f"Human-approved answer: {resolved}"
    if (
        previous_status != "confirmed"
        or previous_answer != resolved
        or previous_statement != resolved
        or previous_label != "Confirmed decision"
    ):
        changed = True
    question["linked_requirement_id"] = requirement.get("id", "")

    finding = next(
        (f for f in findings if f.get("id") and f.get("id") == question.get("finding_id")),
        None,
    )
    if finding is not None:
        if (
            finding.get("resolved") is not True
            or finding.get("resolution_answer") != resolved
        ):
            changed = True
        finding["resolved"] = True
        finding["resolved_at"] = timestamp
        finding["resolved_by"] = actor
        finding["resolution"] = "human_approved"
        finding["resolution_answer"] = resolved
        finding["resolved_question_id"] = question.get("id", "")
    return changed


def reopen_linked_requirement(
    requirement: dict[str, Any] | None,
    findings: list[dict[str, Any]],
    *,
    question: dict[str, Any] | None = None,
    timestamp: str = "",
    actor: str = "",
) -> bool:
    """Undo an answer-confirmation when its question is cleared/reopened.

    Only requirements that were confirmed *by a question answer* are touched;
    client-stated scope is never altered. The original missing-decision
    wording is restored so the brief and SRS ask the open question again.
    """
    if requirement is None or requirement.get("resolution_source") != "question_answer":
        return False
    changed = False
    restored = (
        requirement.get("original_statement")
        or requirement.get("question_text")
        or requirement.get("statement")
        or ""
    )
    if requirement.get("statement") != restored:
        requirement["statement"] = restored
        changed = True
    if requirement.get("status") != "missing":
        requirement["status"] = "missing"
        changed = True
    restored_label = str(requirement.get("original_label") or "Missing decision")
    if requirement.get("label") != restored_label:
        requirement["label"] = restored_label
        changed = True
    for key, value in (
        ("evidence_status", "needs_confirmation"),
        ("human_answer", ""),
        ("answer", ""),
        ("approved_by", ""),
        ("approved_at", ""),
        ("resolution_source", ""),
        ("resolution", ""),
        ("resolved", False),
        ("resolved_question_id", ""),
        ("reason", "Relevant decision not stated by the client — to be confirmed."),
    ):
        if requirement.get(key) != value:
            requirement[key] = value
            changed = True
    finding_id = (question or {}).get("finding_id") or requirement.get("resolved_question_id") or ""
    finding = next(
        (f for f in findings if finding_id and f.get("id") == finding_id),
        None,
    )
    if finding is not None and (finding.get("resolved") or finding.get("resolution")):
        finding["resolved"] = False
        finding["resolved_at"] = ""
        finding["resolved_by"] = ""
        finding["resolution"] = ""
        finding["resolution_answer"] = ""
        finding["resolved_question_id"] = ""
        if timestamp:
            finding["reopened_at"] = timestamp
        if actor:
            finding["reopened_by"] = actor
        changed = True
    return changed


def refresh_analysis_after_answer(result: dict[str, Any]) -> None:
    """Recompute counts, answer history summary, radar and explanation in place."""
    requirements = result.get("requirements") or []
    findings = result.get("findings") or []
    questions = result.get("questions") or []
    summary = result.setdefault("summary", {})
    summary.update(
        {
            "requirement_count": len(requirements),
            "confirmed_count": sum(1 for r in requirements if r.get("status") == "confirmed"),
            "unclear_count": sum(1 for r in requirements if r.get("status") == "unclear"),
            "missing_count": sum(1 for r in requirements if r.get("status") == "missing"),
            "finding_count": len(findings),
            "resolved_finding_count": sum(1 for f in findings if f.get("resolved")),
            "question_count": len(questions),
            "open_question_count": sum(
                1 for q in questions if q.get("status") == "open" and not q.get("resolved")
            ),
            "answered_question_count": sum(
                1 for q in questions if q.get("status") in {"answered", "retired"} and q.get("resolved")
            ),
            "retired_question_count": sum(1 for q in questions if q.get("status") == "retired"),
        }
    )

    radar, explanation = evaluate_radar(requirements, findings)
    previous_caps = (result.get("radar_explanation") or {}).get("applied_caps") or []
    if previous_caps:
        caps = {
            str(entry.get("dimension")): int(entry.get("cap"))
            for entry in previous_caps
            if entry.get("dimension") and entry.get("cap") is not None
        }
        reason = next(
            (str(entry.get("reason")) for entry in previous_caps if entry.get("reason")),
            "Guardrail cap re-applied after a question answer.",
        )
        radar, explanation = apply_radar_caps(radar, explanation, caps, reason)
    result["radar"] = radar
    result["radar_explanation"] = explanation
    result["lifecycle"] = {
        "answer_revision_total": sum(int(q.get("answer_revision") or 0) for q in questions),
        "retired_question_ids": [q.get("id") for q in questions if q.get("status") == "retired"],
        "follow_up_question_ids": [q.get("id") for q in questions if q.get("parent_question_id")],
    }
