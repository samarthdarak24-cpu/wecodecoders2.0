"""Status engine: confirmed / unclear / missing, with a separate conflict flag.

Conflict is never a fourth status. Both quotes are preserved and the item is
left unresolved for human review.
"""

import re
from typing import Any

from app.services.evidence import verified
from app.services.rules import UNCERTAINTY_CUES, VAGUE_TERMS

_SENTENCE_BREAK = re.compile(r"[.!?\n]+")


def _sentence_around(text: str, start: int, end: int) -> str:
    clamped_start = max(0, min(start, len(text)))
    clamped_end = max(clamped_start, min(end, len(text)))
    left = 0
    for match in _SENTENCE_BREAK.finditer(text, 0, clamped_start):
        left = match.end()
    match = _SENTENCE_BREAK.search(text, clamped_end)
    right = match.start() if match else len(text)
    return text[left:right]


def _uncertain(req: dict[str, Any], segments_by_id: dict[str, dict[str, Any]]) -> bool:
    """True when the requirement sits in a sentence with tentative wording.

    "We also need an online booking feature maybe" quotes only "booking", so
    the check runs on the containing sentence and not only on the quote.
    """
    if UNCERTAINTY_CUES.search(f"{req.get('statement', '')} {req.get('quote') or ''}"):
        return True
    for evidence in req.get("evidence") or []:
        if not isinstance(evidence, dict):
            continue
        segment = segments_by_id.get(str(evidence.get("segment_id") or ""))
        if not segment:
            continue
        text = str(segment.get("text") or "")
        seg_start = segment.get("start")
        start, end = evidence.get("start"), evidence.get("end")
        if isinstance(start, int) and isinstance(end, int) and isinstance(seg_start, int):
            sentence = _sentence_around(text, start - seg_start, end - seg_start)
        else:
            sentence = text
        if UNCERTAINTY_CUES.search(sentence):
            return True
    return False


def _evidence_range(evidence: dict[str, Any]) -> tuple[int, int] | None:
    start, end = evidence.get("start"), evidence.get("end")
    if isinstance(start, int) and isinstance(end, int) and 0 <= start < end:
        return start, end
    return None


def _ranges_overlap(first: tuple[int, int] | None, second: tuple[int, int] | None) -> bool:
    if first is None or second is None:
        return True
    return first[0] < second[1] and second[0] < first[1]


def apply_statuses(
    requirements: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    segments: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    segments_by_id = {
        str(segment.get("id")): segment for segment in (segments or []) if isinstance(segment, dict)
    }
    by_segment: dict[str, list[tuple[tuple[int, int] | None, str]]] = {}
    for finding in findings:
        # Scope-level missing decisions are not tied to a specific requirement;
        # linking them by anchor segment would spam every requirement with the
        # same unrelated clarification chips.
        if finding.get("type") == "missing_decision":
            continue
        for evidence in finding.get("evidence", []):
            by_segment.setdefault(evidence.get("segment_id", ""), []).append(
                (_evidence_range(evidence), finding["id"])
            )

    for req in requirements:
        linked: set[str] = set()
        for evidence in req.get("evidence", []):
            req_range = _evidence_range(evidence)
            for finding_range, finding_id in by_segment.get(evidence.get("segment_id", ""), []):
                # Link by overlapping character span, not merely by segment:
                # a sentence can contain both sides of a conflict and an
                # unrelated positive requirement ("must support login ... not
                # log in and should only view attendance").
                if _ranges_overlap(req_range, finding_range):
                    linked.add(finding_id)
        req["finding_ids"] = sorted(linked)

        linked_findings = [f for f in findings if f["id"] in linked]
        conflicts = [f for f in linked_findings if f["type"] == "conflict"]
        if req.get("nli_contradiction"):
            conflicts = conflicts or [{"id": "nli_contradiction", "type": "conflict"}]
        req["conflict_flag"] = bool(conflicts)

        has_quote = bool(req.get("quote"))
        quote_ok = bool(req.get("evidence")) and all(verified(e) for e in req["evidence"])
        support = req.get("semantic_support", "supported")
        wording = f"{req.get('statement', '')} {req.get('quote') or ''}".lower()
        vague = any(re.search(rf"\b{re.escape(term)}\b", wording) for term in VAGUE_TERMS)

        if not has_quote or req.get("status") == "missing":
            req["status"] = "missing"
            req["reason"] = "Relevant decision not stated by the client — to be confirmed."
        elif conflicts:
            req["status"] = "unclear"
            req["reason"] = "Two statements disagree; both quotes preserved, left unresolved."
        elif _uncertain(req, segments_by_id):
            req["status"] = "unclear"
            req["reason"] = "Client used tentative wording — confirm before treating this as scope."
        elif vague:
            req["status"] = "unclear"
            req["reason"] = "Subjective or unmeasurable wording — clarification required."
        elif not quote_ok or support in {"weak", "unsupported"}:
            req["status"] = "unclear"
            req["reason"] = "Quote not verified or semantic support is weak — flagged for human review."
        elif req.get("status") == "unclear":
            default_reason = "Explicitly stated and the quote exists in the source."
            if not req.get("reason") or req.get("reason") == default_reason:
                req["reason"] = "Subjective or unmeasurable wording - clarification required."
        else:
            req["status"] = "confirmed"
            req["reason"] = "Explicitly stated and the quote exists in the source."
    return requirements
