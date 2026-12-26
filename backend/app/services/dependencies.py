"""Requirement-ID-based dependency graph construction.

The legacy static project-category map (``ecommerce -> page list`` and
friends) could not be traced back to the client's actual requirements. The
graph now contains only edges whose *source* and *target* both resolve to a
requirement record from the same analysis. Every edge carries:

* ``from_requirement_id`` / ``to_requirement_id``: real requirement IDs;
* ``provenance``: why the relationship exists (client statement, deterministic
  workflow rule or domain profile);
* ``evidence``: exact client-brief quotes supporting the edge;
* ``reason`` / ``explanation``: a human-readable rationale.

The legacy text fields ``from_requirement``, ``to_decision``, ``requirement``
and ``depends_on`` are kept as aliases of the linked requirement statements
for UI and API backward compatibility.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from app.services.evidence import make_evidence

_WORD_RE = re.compile(r"[a-z]{3,}")
_LABEL_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "must", "should",
    "which", "what", "when", "will", "are", "can", "required", "first", "release",
}


def _text(requirement: dict[str, Any]) -> str:
    return str(requirement.get("statement") or requirement.get("text") or "").strip()


def _source_text(requirement: dict[str, Any]) -> str:
    return " ".join(
        part for part in (
            _text(requirement),
            str(requirement.get("quote") or ""),
            str(requirement.get("category") or ""),
        ) if part
    )


def _first(
    requirements: list[dict[str, Any]],
    pattern: str,
    *,
    prefer_status: tuple[str, ...] = (),
    exclude_ids: set[str] | None = None,
) -> dict[str, Any] | None:
    regex = re.compile(pattern, re.I)
    matches = [
        req for req in requirements
        if (not exclude_ids or req.get("id") not in exclude_ids)
        and regex.search(_source_text(req))
    ]
    if not matches:
        return None
    for status in prefer_status:
        for req in matches:
            if req.get("status") == status:
                return req
    return matches[0]


def _evidence_for_relation(
    raw_text: str,
    segments: list[dict[str, Any]],
    pattern: str | None,
) -> list[dict[str, Any]]:
    if not pattern:
        return []
    regex = re.compile(pattern, re.I)
    for segment in segments:
        match = regex.search(segment.get("text") or "")
        if not match:
            continue
        quote = match.group(0).strip()
        if not quote:
            continue
        evidence = make_evidence(raw_text, segment, quote)
        if evidence.get("source") == "client_brief":
            return [evidence]
    return []


def _merge_evidence(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int, str]] = set()
    for group in groups:
        for evidence in group or []:
            if not isinstance(evidence, dict):
                continue
            key = (
                str(evidence.get("segment_id") or ""),
                int(evidence.get("start") if isinstance(evidence.get("start"), int) else -1),
                int(evidence.get("end") if isinstance(evidence.get("end"), int) else -1),
                str(evidence.get("quote") or ""),
            )
            if key in seen or not key[3]:
                continue
            seen.add(key)
            merged.append(evidence)
    return merged[:6]


def _edge_id(rule_id: str, from_id: str, to_id: str) -> str:
    digest = hashlib.sha1(f"{rule_id}|{from_id}|{to_id}".encode("utf-8")).hexdigest()[:10]
    return f"dep_{rule_id[:10]}_{digest}"[:36]


def _make_edge(
    *,
    rule_id: str,
    source: dict[str, Any],
    target: dict[str, Any],
    explanation: str,
    provenance: str,
    kind: str = "inferred",
    relation_evidence: list[dict[str, Any]] | None = None,
    ask_question: bool = False,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from_id = str(source.get("id") or "")
    to_id = str(target.get("id") or "")
    source_text = _text(source)
    target_text = _text(target)
    evidence = _merge_evidence(
        relation_evidence or [],
        list(source.get("evidence") or []),
        list(target.get("evidence") or []),
    )
    edge: dict[str, Any] = {
        "id": _edge_id(rule_id, from_id, to_id),
        "rule_id": rule_id,
        "from_requirement_id": from_id,
        "to_requirement_id": to_id,
        "from_requirement": source_text,
        "to_decision": target_text,
        "requirement": source_text,
        "depends_on": target_text,
        "explanation": explanation,
        "reason": explanation,
        "provenance": provenance,
        "evidence": evidence,
        "kind": kind,
        "ask_question": ask_question,
    }
    if extra:
        edge.update(extra)
    return edge


def _resolve_label(label: str, requirements: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Resolve a domain-profile label to the closest requirement record."""
    target_words = {
        w for w in _WORD_RE.findall((label or "").lower()) if w not in _LABEL_STOPWORDS
    }
    if not target_words:
        return None
    best: tuple[float, int, dict[str, Any]] | None = None
    lowered = (label or "").strip().lower()
    for index, req in enumerate(requirements):
        haystack = _source_text(req).lower()
        if lowered and lowered in haystack:
            score = 1.0
        else:
            words = set(_WORD_RE.findall(haystack))
            shared = target_words & words
            if not shared:
                continue
            score = len(shared) / len(target_words | words)
        if best is None or (score, -index) > (best[0], best[1]):
            best = (score, -index, req)
    if best is not None and best[0] >= 0.28:
        return best[2]
    return None


def build_requirement_dependencies(
    requirements: list[dict[str, Any]],
    raw_text: str,
    segments: list[dict[str, Any]],
    domain_edges: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build deterministic, requirement-ID-anchored dependency edges."""
    lower = (raw_text or "").lower()
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(edge: dict[str, Any] | None) -> None:
        if not edge:
            return
        from_id, to_id = edge.get("from_requirement_id"), edge.get("to_requirement_id")
        if not from_id or not to_id or from_id == to_id:
            return
        key = (from_id, to_id)
        if key in seen:
            return
        seen.add(key)
        edges.append(edge)

    # 1. Order confirmation -> stock update / inventory adjustment.
    relation_pattern = (
        r"(?:updates?|adjusts?|deducts?|reserves?|reduces?|changes?)\s+[^.]{0,40}"
        r"(?:stock|inventory)[^.]{0,80}(?:when|after|once|upon|on)\b[^.]{0,50}"
        r"\border\b[^.]{0,30}\b(?:is\s+|gets?\s+|has been\s+)?confirm(?:ed|s|ation)?\b"
        r"|\border\b[^.]{0,30}\b(?:is\s+|gets?\s+|has been\s+)?confirm(?:ed|s|ation)?\b[^.]{0,80}"
        r"(?:updates?|adjusts?|deducts?|reserves?|reduces?)\s+[^.]{0,40}(?:stock|inventory)"
    )
    if re.search(relation_pattern, lower, re.I):
        source = _first(requirements, r"\border(?:s)?\b|\bplace\s+orders?\b|\bcheckout\b|\bpurchase\b")
        target = _first(
            requirements,
            r"\b(?:stock|inventory)\b",
            prefer_status=("missing",),
            exclude_ids={source.get("id")} if source else None,
        )
        if source and target:
            relation_evidence = _evidence_for_relation(raw_text, segments, relation_pattern)
            add(_make_edge(
                rule_id="order_stock_update",
                source=source,
                target=target,
                explanation=(
                    "The client states that stock is updated when an order is confirmed, so order "
                    "confirmation must trigger the stock update/inventory adjustment."
                ),
                provenance="explicit_client_statement",
                kind="explicit",
                relation_evidence=relation_evidence,
                extra={"relation_quote": next((e.get("quote") for e in relation_evidence if e.get("quote")), "")},
            ))

    # 2. Attendance capture -> attendance calculation / visibility.
    if re.search(r"\battendance\b", lower) and re.search(r"\b(?:upload|record|mark|take)\b[^.]{0,40}\battendance\b", lower):
        source = _first(requirements, r"\b(?:upload|record|mark|take)s?\b[^.]{0,30}\battendance\b")
        target = _first(
            requirements,
            r"\b(?:view|see|calculate|report|percentage)\b[^.]{0,40}\battendance\b|\battendance\b[^.]{0,30}\b(?:calculation|report|percentage)\b",
            exclude_ids={source.get("id")} if source else None,
        )
        if source and target:
            add(_make_edge(
                rule_id="attendance_capture",
                source=source,
                target=target,
                explanation="Stored class attendance is the input for attendance percentages, reports and visibility.",
                provenance="deterministic_workflow_rule",
            ))

    # 3. Attendance threshold -> notification channel / delivery.
    if re.search(
        r"\b(?:below|under|less\s+than|threshold)\b[^.]{0,30}\d+\s*(?:%|percent)"
        r"|\d+\s*(?:%|percent)[^.]{0,30}\b(?:below|threshold|attendance)\b",
        lower,
    ) and "notification" in lower:
        source = _first(requirements, r"notification[^.]{0,60}(?:attendance|below|threshold)|\b(?:below|threshold)\b[^.]{0,40}notification")
        target = _first(
            requirements,
            r"notification\s+channel|which\s+notification|delivery\s+channel",
            prefer_status=("missing",),
            exclude_ids={source.get("id")} if source else None,
        )
        if source and target:
            add(_make_edge(
                rule_id="attendance_alert_channel",
                source=source,
                target=target,
                explanation="The attendance alert can only fire once the attendance threshold and notification channel are agreed.",
                provenance="deterministic_workflow_rule",
            ))

    # 4. Parent visibility -> verified parent-child account linking.
    if re.search(r"\bparents?\b", lower) and re.search(r"\b(?:children|child)\b", lower):
        source = _first(requirements, r"\bparents?\b[^.]{0,80}\b(?:view|see|attendance|results?|children)\b")
        target = _first(
            requirements,
            r"\bparents?\b[^.]{0,50}\b(?:linked|linking|link|account)\b|\bparent[- ]child\b",
            prefer_status=("missing",),
            exclude_ids={source.get("id")} if source else None,
        )
        if source and target:
            add(_make_edge(
                rule_id="parent_child_linking",
                source=source,
                target=target,
                explanation="A parent may only see the records of children linked to their account.",
                provenance="deterministic_workflow_rule",
            ))

    # 5. Role-based access -> authenticated accounts.
    role_requirements = [
        r for r in requirements
        if re.search(r"\b(?:student|teacher|parent|admin|administrator|customer|seller|dispatcher|driver|manager)\b", _text(r), re.I)
    ]
    if (
        len({_text(r).lower() for r in role_requirements}) >= 3
        or re.search(r"\b(?:only|permission|permissions|restrict(?:ed)?|role-based)\b", lower)
    ) and re.search(r"\b(?:login|log\s?in|register|account|sign[- ]?up)\b", lower):
        source = _first(requirements, r"\badmin(?:istrator)?s?\b[^.]{0,60}\b(?:manage|dashboard|roles?|permissions?)\b")
        target = _first(
            requirements,
            r"\b(?:login|log\s?in|register|registration|sign[- ]?up|user registration)\b",
            exclude_ids={source.get("id")} if source else None,
        )
        if source and target:
            add(_make_edge(
                rule_id="role_access_auth",
                source=source,
                target=target,
                explanation="Administrator and role-restricted actions depend on verified login and role assignment.",
                provenance="deterministic_workflow_rule",
            ))

    # 6. Property listing pages <- client-provided content.
    if re.search(r"\bproperty\s+(?:images?|videos?|descriptions?|content)\b", lower) and re.search(r"\blisting\s+pages?\b", lower):
        listing = _first(requirements, r"\blisting\s+pages?\b")
        content_reqs = [
            req for req in requirements
            if req is not listing
            and req.get("status") == "confirmed"
            and re.search(
                r"\bclient\b[^.]{0,60}\b(?:provides?|supplies?|delivers?)\b[^.]{0,80}\b(?:images?|videos?|descriptions?|content|photos?)\b",
                _text(req),
                re.I,
            )
        ]
        for content in content_reqs:
            if listing:
                add(_make_edge(
                    rule_id="listing_client_content",
                    source=listing,
                    target=content,
                    explanation="Listing pages cannot be published until the client supplies the agreed property content.",
                    provenance="explicit_client_statement",
                    kind="explicit",
                    relation_evidence=_evidence_for_relation(
                        raw_text, segments,
                        r"[^.]{0,30}\bclient\b[^.]{0,80}\b(?:provide|supply|deliver)\b[^.]{0,100}(?:images?|videos?|descriptions?|content|photos?)[^.]{0,20}",
                    ),
                ))

    # 7. Marketing review gate before publication.
    if re.search(r"\bmarketing\s+team\b[^.]{0,60}\breview\b", lower) and re.search(r"\bpublication\b", lower):
        source = _first(requirements, r"\blisting\s+pages?\b|\bpublication\b|\bdescriptions?\b[^.]{0,40}\bpublished\b")
        target = _first(
            requirements,
            r"\bmarketing\s+team\b[^.]{0,80}\breview\b",
            exclude_ids={source.get("id")} if source else None,
        )
        if source and target:
            add(_make_edge(
                rule_id="listing_marketing_review",
                source=source,
                target=target,
                explanation="Property descriptions must pass marketing-team review before publication.",
                provenance="explicit_client_statement",
                kind="explicit",
                relation_evidence=_evidence_for_relation(
                    raw_text, segments,
                    r"[^.]{0,30}\bmarketing\s+team\b[^.]{0,100}\breview\b[^.]{0,80}\bpublication\b[^.]{0,10}",
                ),
            ))

    # 8. Online payments -> payment provider / payment methods decision.
    is_banking = bool(re.search(r"\b(?:banking|bank\s+transfers?)\b", lower))
    if not is_banking and re.search(
        r"\bpayments?\b|\bpay\s+online\b|\bpurchase\b|\bcheckout\b|\bbuy\b|\bplace\s+orders?\b|\border\s+placement\b",
        lower,
    ):
        source = _first(
            requirements,
            r"\b(?:pay\s+online|online\s+payments?|payment|checkout|purchase|place\s+orders?|order\s+placement)\b",
            prefer_status=("confirmed",),
        )
        target = _first(
            requirements,
            r"\bpayment\s+(?:provider|methods?|gateway|integration)\b|\bwhich\s+payment\b",
            prefer_status=("missing",),
            exclude_ids={source.get("id")} if source else None,
        )
        if source and target:
            add(_make_edge(
                rule_id="payment_provider",
                source=source,
                target=target,
                explanation="Payment integration cannot start until the payment provider/methods and credentials are chosen.",
                provenance="deterministic_workflow_rule",
            ))

    # 9. Banking transfers -> payment networks and limits.
    if is_banking and re.search(r"\bpayment\s+networks?\b|\bbank(?:ing)?\b", lower):
        source = _first(requirements, r"\b(?:instant|transfer|transfers)\b")
        target = _first(
            requirements,
            r"\bpayment\s+networks?\b",
            prefer_status=("missing", "unclear"),
            exclude_ids={source.get("id")} if source else None,
        )
        if source and target:
            add(_make_edge(
                rule_id="banking_payment_networks",
                source=source,
                target=target,
                explanation="Transfer behaviour and limits depend on the selected payment networks.",
                provenance="deterministic_workflow_rule",
            ))

    # 10. Admin dashboard -> admin roles and permissions.
    if re.search(r"\badmin\s+(?:dashboard|panel|portal)\b", lower):
        source = _first(requirements, r"\badmin(?:istrator)?\s+(?:dashboard|panel|portal)\b")
        target = _first(
            requirements,
            r"\badmin(?:istrator)?\s+(?:roles?|permissions?)\b|\broles?\s+and\s+permissions?\b",
            prefer_status=("missing", "unclear"),
            exclude_ids={source.get("id")} if source else None,
        )
        if source and target:
            add(_make_edge(
                rule_id="admin_dashboard_permissions",
                source=source,
                target=target,
                explanation="Dashboard actions depend on which administrator roles and permissions are required.",
                provenance="deterministic_workflow_rule",
            ))

    # 11. Profile-defined dependencies, resolved to real requirement IDs.
    for profile_edge in domain_edges or []:
        if not isinstance(profile_edge, dict):
            continue
        source = _resolve_label(str(profile_edge.get("from_requirement") or ""), requirements)
        target = _resolve_label(str(profile_edge.get("to_decision") or ""), requirements)
        if not source or not target or source is target:
            continue
        add(_make_edge(
            rule_id="domain_profile",
            source=source,
            target=target,
            explanation=str(profile_edge.get("explanation") or "Domain profile prerequisite dependency."),
            provenance="domain_profile_rule",
            kind=str(profile_edge.get("kind") or "inferred"),
        ))

    return edges


# Backward-compatible name for any external scripts; it now requires
# requirements instead of the retired static category map.
__all__ = ["build_requirement_dependencies"]
