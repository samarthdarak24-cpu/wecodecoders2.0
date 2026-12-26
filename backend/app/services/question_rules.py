"""Deterministic question lifecycle rules.

Questions are not a flat, static list. A small explicit rule registry maps a
question's wording to deterministic answer handling:

* YES/NO/other classification with no LLM involvement;
* conditional follow-up questions created with deterministic IDs (so repeated
  submissions never duplicate them);
* retirement of a question and its un-answered follow-ups with a traceable
  reason when the client answers NO;
* an append-only answer history and lineage metadata for audit.

The registry is intentionally data-driven so additional conditional topics can
be added without changing the API route or the frontend.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class FollowUpSpec:
    suffix: str
    text: str
    category: str
    priority_num: int = 2
    reason: str = ""


@dataclass(frozen=True)
class QuestionRule:
    rule_id: str
    match: re.Pattern[str]
    yes_patterns: tuple[str, ...] = ()
    no_patterns: tuple[str, ...] = ()
    follow_ups: tuple[FollowUpSpec, ...] = ()
    yes_follow_ups: tuple[FollowUpSpec, ...] = ()
    no_follow_ups: tuple[FollowUpSpec, ...] = ()
    yes_state: str = "follow_ups_created"
    no_state: str = "retired"
    retirement_reason: str = ""
    yes_note: str = ""
    no_note: str = ""

    def classify(self, answer: str) -> str:
        normalized = _normalize(answer)
        if not normalized:
            return "empty"
        # NO is checked first because phrases such as "No live classes" or
        # "No, recorded lessons only" contain the topic's YES words too.
        for pattern in self.no_patterns:
            if re.search(pattern, normalized, re.I):
                return "no"
        for pattern in self.yes_patterns:
            if re.search(pattern, normalized, re.I):
                return "yes"
        return "other"

    def branch_follow_ups(self, branch: str) -> tuple[FollowUpSpec, ...]:
        if branch == "yes":
            return self.yes_follow_ups or self.follow_ups
        if branch == "no":
            return self.no_follow_ups
        return ()


_LIVE_CLASS_YES = (
    FollowUpSpec(
        suffix="schedule",
        text="How should live class sessions be scheduled (one-off sessions, a weekly timetable, or calendar booking)?",
        category="live_classes",
        priority_num=2,
        reason="The first release includes live classes; scheduling rules define the booking workflow.",
    ),
    FollowUpSpec(
        suffix="teacher",
        text="How will teacher availability and time zones be managed for live classes?",
        category="live_classes",
        priority_num=2,
        reason="Live sessions depend on when teachers are available.",
    ),
    FollowUpSpec(
        suffix="delivery",
        text="How should live classes be delivered and accessed (embedded video, an external meeting link, or recordings)?",
        category="live_classes",
        priority_num=2,
        reason="Delivery method determines the integration and access controls for live classes.",
    ),
)

_OFFLINE_YES = (
    FollowUpSpec(
        suffix="storage",
        text="Where should downloaded lessons be stored on the device, and should downloads expire or be revocable?",
        category="offline_downloads",
        priority_num=3,
        reason="Offline downloads require a storage and expiry policy.",
    ),
    FollowUpSpec(
        suffix="sync",
        text="How should offline progress synchronise when the student reconnects?",
        category="offline_downloads",
        priority_num=3,
        reason="Offline learning creates progress that must reconcile with the server.",
    ),
)

_GUEST_YES = (
    FollowUpSpec(
        suffix="tracking",
        text="How should guest customers track an order or recover it on another device?",
        category="guest_checkout",
        priority_num=2,
        reason="Guest checkout needs an order lookup or account-linking rule.",
    ),
    FollowUpSpec(
        suffix="convert",
        text="Should guest customers be able to create an account after placing an order?",
        category="guest_checkout",
        priority_num=3,
        reason="Account conversion after a guest order must be decided.",
    ),
)

_BANK_SYNC_YES = (
    FollowUpSpec(
        suffix="provider",
        text="Which bank-data aggregation provider or direct bank API will supply synchronized transactions?",
        category="bank_sync",
        priority_num=2,
        reason="Bank synchronization requires a concrete integration source.",
    ),
    FollowUpSpec(
        suffix="consent",
        text="How will customer consent, re-authentication and failed bank connections be handled?",
        category="bank_sync",
        priority_num=2,
        reason="Bank synchronization needs a consent and failure-handling policy.",
    ),
)

RULES: tuple[QuestionRule, ...] = (
    QuestionRule(
        rule_id="live_classes_mode",
        match=re.compile(r"\blive\s+(?:online\s+)?class(?:es)?\b", re.I),
        yes_patterns=(
            r"^\s*(?:yes|y|yeah|yep|true|supported?|include[ds]?|both)\b",
            r"\b(?:support|include|allow|offer|need|want)\b[^.]{0,40}\blive\s+class",
            r"\blive\s+class(?:es)?\s+(?:are|is|will\s+be)\s+(?:included|supported|required|available)\b",
        ),
        no_patterns=(
            r"^\s*(?:no|n|nope|false)\b",
            r"\bno\s+live\s+class",
            r"\b(?:do\s+not|don't|does\s+not|doesn't|will\s+not|won't)\s+(?:support|include|offer|need|want)\b[^.]{0,40}\blive\s+class",
            r"\bwithout\s+live\s+class",
            r"\brecorded\s+lessons?\s+only\b",
            r"\bnot\s+(?:support|include|offer)\w*\b[^.]{0,40}\blive\s+class",
        ),
        follow_ups=_LIVE_CLASS_YES,
        retirement_reason=(
            "Client answered NO to live classes. Live classes are excluded from this release, so "
            "scheduling, teacher-availability and delivery follow-ups are retired."
        ),
        yes_note="Live classes were confirmed; deterministic scheduling, teacher-availability and delivery follow-ups were added.",
        no_note="Live classes were declined; the question and its conditional follow-ups are retired.",
    ),
    QuestionRule(
        rule_id="offline_downloads_mode",
        match=re.compile(r"\boffline\b|\bdownload\s+lessons?\b", re.I),
        yes_patterns=(
            r"^\s*(?:yes|y|yeah|yep|true|supported?|include[ds]?)\b",
            r"\b(?:offline|download(?:s|ing)?)\b[^.]{0,30}\b(?:supported|required|allowed|enabled|available)\b",
            r"\ballow\b[^.]{0,30}\b(?:offline|downloads?)\b",
        ),
        no_patterns=(
            r"^\s*(?:no|n|nope|false)\b",
            r"\bno\s+(?:offline|downloads?)\b",
            r"\b(?:do\s+not|don't|does\s+not|doesn't|will\s+not|won't)\s+(?:support|include|allow|need|want)\b[^.]{0,40}\b(?:offline|downloads?)\b",
            r"\bstreaming\s+only\b",
            r"\bwithout\s+(?:offline|downloads?)\b",
        ),
        follow_ups=_OFFLINE_YES,
        retirement_reason=(
            "Client answered NO to offline downloads. Offline storage and synchronisation follow-ups are retired."
        ),
        yes_note="Offline downloads were confirmed; storage and synchronisation follow-ups were added.",
        no_note="Offline downloads were declined; the question and its conditional follow-ups are retired.",
    ),
    QuestionRule(
        rule_id="guest_checkout_mode",
        match=re.compile(r"\bguest\s+checkout\b|without\s+creating\s+an\s+account", re.I),
        yes_patterns=(
            r"^\s*(?:yes|y|yeah|yep|true|allow|allowed|supported?)\b",
            r"\bguest\s+checkout\b[^.]{0,30}\b(?:allowed|supported|required|enabled)\b",
        ),
        no_patterns=(
            r"^\s*(?:no|n|nope|false)\b",
            r"\bno\s+guest\s+checkout\b",
            r"\baccount\s+required\b",
            r"\b(?:must|should|need\s+to|required\s+to)\s+(?:create\s+an?\s+)?(?:account|register|sign\s?up)\b",
            r"\b(?:do\s+not|don't|not)\s+(?:allow|want|support)\b[^.]{0,30}\bguest\b",
        ),
        follow_ups=_GUEST_YES,
        retirement_reason=(
            "Client answered NO to guest checkout. Guest order lookup and account-conversion follow-ups are retired."
        ),
        yes_note="Guest checkout was confirmed; order lookup and account-conversion follow-ups were added.",
        no_note="Guest checkout was declined; the question and its conditional follow-ups are retired.",
    ),
    QuestionRule(
        rule_id="bank_synchronization_mode",
        match=re.compile(r"\bbank\s+synchroni[sz]|\bentered\s+manually\b|\bstatement\s+import\b", re.I),
        yes_patterns=(
            r"^\s*(?:yes|y|yeah|yep|true|synchroni[sz]e[ds]?|import(?:ed)?)\b",
            r"\b(?:synchroni[sz]e|connect|integrate|import)\w*\b[^.]{0,40}\bbank\b",
            r"\bbank\s+(?:sync|synchroni[sz]ation|connection|integration)\b[^.]{0,30}\b(?:required|supported|enabled|yes)\b",
        ),
        no_patterns=(
            r"^\s*(?:no|n|nope|false)\b",
            r"\bno\s+bank\s+(?:sync|synchroni[sz]ation|connection|integration)\b",
            r"\bmanual(?:ly)?\s+(?:entry|input|only|first\s+release)\b",
            r"\b(?:do\s+not|don't|does\s+not|doesn't|will\s+not|won't)\s+(?:support|include|need|want)\b[^.]{0,40}\bbank\b",
            r"\bwithout\s+bank\s+(?:sync|synchroni[sz]ation|connection|integration)\b",
            r"\bno\s+bank\s+sync\b",
        ),
        follow_ups=_BANK_SYNC_YES,
        retirement_reason=(
            "Client chose manual entry/import without bank synchronisation. Bank-provider and consent follow-ups are retired."
        ),
        yes_note="Bank synchronisation was confirmed; provider and consent follow-ups were added.",
        no_note="Bank synchronisation was declined; the question and its conditional follow-ups are retired.",
    ),
)


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def match_rule(question_text: str) -> QuestionRule | None:
    for rule in RULES:
        if rule.match.search(question_text or ""):
            return rule
    return None


def follow_up_id(parent_question_id: str, rule_id: str, suffix: str) -> str:
    """Deterministic ID that fits the 36-character database column."""
    digest = hashlib.sha1(f"{parent_question_id}|{rule_id}|{suffix}".encode("utf-8")).hexdigest()[:10]
    return f"q_fu_{digest}"[:36]


def _retire_question(question: dict[str, Any], reason: str, timestamp: str) -> bool:
    if question.get("status") == "retired" and question.get("retired_reason") == reason:
        return False
    question["status"] = "retired"
    question["resolved"] = True
    question["follow_up_state"] = "retired"
    question["retired_reason"] = reason
    question["retired_at"] = timestamp
    question["updated_at"] = timestamp
    return True


def apply_answer_rules(
    questions: list[dict[str, Any]],
    question_id: str,
    answer: str,
    *,
    timestamp: str,
    actor: str = "You",
) -> dict[str, Any] | None:
    """Apply deterministic lifecycle rules to the target question in place.

    Returns ``None`` when the question does not exist. The returned outcome
    records whether anything changed (idempotent re-answering), the answer
    classification, any follow-up IDs created/re-activated, any IDs retired,
    and whether a linked missing decision can now be confirmed.
    """
    question = next((q for q in questions if q.get("id") == question_id), None)
    if question is None:
        return None

    normalized = _normalize(answer)
    previous_answer = str(question.get("answer") or "")
    previous_branch = str(question.get("answer_branch") or "")
    already_settled = question.get("status") in {"answered", "retired"} and bool(question.get("resolved"))

    if normalized.casefold() == previous_answer.strip().casefold() and already_settled:
        return {
            "question": question,
            "changed": False,
            "outcome": "unchanged",
            "classification": previous_branch or "other",
            "normalized_answer": normalized,
            "follow_up_ids": list(question.get("follow_up_ids") or []),
            "retired_ids": [],
            "retired_reason": str(question.get("retired_reason") or ""),
            "brief_changed": False,
        }

    rule = match_rule(str(question.get("text") or ""))
    classification = rule.classify(normalized) if rule else "other"
    if not normalized:
        # Clearing an answer reopens the question and retires any open
        # conditional follow-ups created by its previous answer.
        classification = "other"
    history = question.setdefault("answer_history", [])
    revision = int(question.get("answer_revision") or 0) + 1
    created: list[str] = []
    reactivated: list[str] = []
    retired: list[str] = []
    retired_reason = ""

    question["answer"] = normalized
    question["normalized_answer"] = normalized
    question["answer_branch"] = classification if rule else ""
    question["rule_id"] = rule.rule_id if rule else "generic"
    question["answer_revision"] = revision
    question["answered_at"] = timestamp
    question["answered_by"] = actor
    question["updated_at"] = timestamp

    if not normalized:
        question["status"] = "open"
        question["resolved"] = False
        question["follow_up_state"] = "none"
        question["retired_reason"] = ""
        outcome = "reopened"
    elif rule is not None and classification == "no" and rule.retirement_reason:
        question["resolved"] = True
        retired_reason = rule.retirement_reason
        _retire_question(question, retired_reason, timestamp)
        outcome = "retired"
    elif rule is not None and classification in {"yes", "no"}:
        question["status"] = "answered"
        question["resolved"] = True
        question["retired_reason"] = ""
        question["retired_at"] = ""
        question["follow_up_state"] = rule.yes_state if classification == "yes" else rule.no_state
        outcome = "follow_ups_created" if rule.branch_follow_ups(classification) else "answered"
    else:
        question["status"] = "answered"
        question["resolved"] = True
        question["retired_reason"] = ""
        question["retired_at"] = ""
        question["follow_up_state"] = "answered"
        outcome = "answered"

    # Determine the follow-ups that should exist for this branch.
    desired_specs = rule.branch_follow_ups(classification) if rule and normalized and classification in {"yes", "no"} else ()
    desired_ids: list[str] = []
    by_id = {q.get("id"): q for q in questions}
    for spec in desired_specs:
        child_id = follow_up_id(question_id, rule.rule_id if rule else "generic", spec.suffix)
        desired_ids.append(child_id)
        child = by_id.get(child_id)
        if child is None:
            child = {
                "id": child_id,
                "text": spec.text,
                "priority": {1: "blocking", 2: "planning", 3: "refinement"}.get(spec.priority_num, "planning"),
                "priority_num": spec.priority_num,
                "category": spec.category,
                "finding_id": "",
                "evidence": list(question.get("evidence") or []),
                "status": "open",
                "resolved": False,
                "answer": "",
                "normalized_answer": "",
                "rule_id": f"{rule.rule_id if rule else 'generic'}:{spec.suffix}",
                "parent_question_id": question_id,
                "lineage": {
                    "triggered_by_question_id": question_id,
                    "triggered_by_answer": normalized,
                    "branch": classification,
                    "rule_id": rule.rule_id if rule else "",
                    "reason": spec.reason,
                    "created_at": timestamp,
                },
                "follow_up_state": "open",
                "retired_reason": "",
                "retired_at": "",
                "follow_up_ids": [],
                "answer_history": [],
                "answer_revision": 0,
                "linked_requirement_id": "",
                "answered_at": "",
                "answered_by": "",
            }
            questions.append(child)
            by_id[child_id] = child
            created.append(child_id)
        else:
            # Reactivate an un-answered follow-up that was retired by a prior
            # NO branch. Answered follow-ups keep their recorded answer.
            if child.get("status") == "retired" and not child.get("answer"):
                child["status"] = "open"
                child["resolved"] = False
                child["follow_up_state"] = "open"
                child["retired_reason"] = ""
                child["retired_at"] = ""
                child["updated_at"] = timestamp
                lineage = child.setdefault("lineage", {})
                lineage["reactivated_at"] = timestamp
                reactivated.append(child_id)
            elif child.get("status") == "open":
                child.get("lineage", {})["triggered_by_answer"] = normalized

    # Retire un-answered follow-ups that belonged to a previous branch and are
    # no longer desired (for example YES follow-ups after re-answering NO).
    previous_follow_ids = list(question.get("follow_up_ids") or [])
    for child_id in previous_follow_ids:
        if child_id in desired_ids:
            continue
        child = by_id.get(child_id)
        if child is None:
            continue
        if not child.get("answer") and child.get("status") != "retired":
            reason = (
                f"Parent question {question_id} was re-answered ({classification}); this conditional "
                "follow-up is no longer applicable."
            )
            if _retire_question(child, reason, timestamp):
                child["follow_up_state"] = "parent_retired"
                retired.append(child_id)
        elif child.get("status") == "open":
            reason = (
                f"Parent question {question_id} was re-answered ({classification}); this conditional "
                "follow-up is no longer applicable."
            )
            if _retire_question(child, reason, timestamp):
                child["follow_up_state"] = "parent_retired"
                retired.append(child_id)

    question["follow_up_ids"] = desired_ids

    # If a follow-up itself is answered NO by a rule that retires follow-ups,
    # nothing further is required. Keep history append-only.
    history.append(
        {
            "revision": revision,
            "answer": normalized,
            "previous_answer": previous_answer,
            "answered_at": timestamp,
            "answered_by": actor,
            "rule_id": rule.rule_id if rule else "generic",
            "classification": classification,
            "outcome": outcome,
            "follow_up_ids": desired_ids,
            "retired_reason": retired_reason,
        }
    )

    return {
        "question": question,
        "changed": True,
        "outcome": outcome,
        "classification": classification,
        "normalized_answer": normalized,
        "follow_up_ids": desired_ids,
        "created_ids": created,
        "reactivated_ids": reactivated,
        "retired_ids": retired,
        "retired_reason": retired_reason,
        "rule_id": rule.rule_id if rule else "generic",
        "brief_changed": bool(created or reactivated or retired or desired_ids),
    }


__all__ = ["QuestionRule", "FollowUpSpec", "RULES", "match_rule", "follow_up_id", "apply_answer_rules"]
