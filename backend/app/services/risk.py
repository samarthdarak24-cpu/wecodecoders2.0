"""Risk radar scoring across four dimensions (0-100).

Higher values mean better project health. The score must reflect what the
analysis actually knows: vague/conflicting wording, decisions the client has
not supplied (stored as missing requirements, not only findings), unresolved
dependencies and evidence coverage. An empty analysis must never look
perfect.

``radar-v1`` is also the machine-readable explanation contract: every score
is returned with its deterministic components, the counts and IDs behind each
deduction, plain-language reasons, and recommended actions. The four numeric
scores are unchanged for backward compatibility.
"""

from __future__ import annotations

from typing import Any

FORMULA_VERSION = "radar-v1"

DIMENSION_META: dict[str, dict[str, str]] = {
    "scope_confidence": {
        "label": "Scope confidence",
        "formula": "100 - (vague_term findings * 8) - (conflict findings * 15) - (unclear requirements * 6)",
        "hint": "How clearly the scope is stated. Drops for vague wording, unclear items and conflicts.",
    },
    "evidence_coverage": {
        "label": "Evidence coverage",
        "formula": "int(grounded requirements / all requirements * 100), or 0 when there are no requirements",
        "hint": "Share of requirements backed by an exact quote from the client's text.",
    },
    "decision_readiness": {
        "label": "Decision readiness",
        "formula": "100 - (missing_decision findings * 6) - (dependency findings * 5) - (missing requirements * 8)",
        "hint": "How many needed decisions are already answered. Drops for missing decisions and unresolved dependencies.",
    },
    "requirement_stability": {
        "label": "Requirement stability",
        "formula": "100 - (conflict findings * 20) - (acceptance_gap findings * 5) - (requirements flagged conflicting * 10)",
        "hint": "How likely the scope is to change. Drops for conflicting statements and missing acceptance criteria.",
    },
}

_ORDER = (
    "scope_confidence",
    "evidence_coverage",
    "decision_readiness",
    "requirement_stability",
)


def _ids(values: list[dict[str, Any]], limit: int = 12) -> list[str]:
    return [str(value.get("id")) for value in values if value.get("id")][:limit]


def _clamp(value: int) -> int:
    return max(0, min(100, int(value)))


def _component(
    label: str,
    count: int,
    weight: int,
    *,
    finding_ids: list[str] | None = None,
    requirement_ids: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "label": label,
        "count": int(count),
        "weight": int(weight),
        "delta": int(count) * int(weight),
        "finding_ids": finding_ids or [],
        "requirement_ids": requirement_ids or [],
    }


def evaluate_radar(
    requirements: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    *,
    formula_version: str = FORMULA_VERSION,
) -> tuple[dict[str, int], dict[str, Any]]:
    """Return ``(numeric_scores, radar_explanation)`` deterministically.

    Findings marked ``resolved`` (for example a missing-decision finding whose
    question was answered by a human) are excluded from the deduction counts.
    The returned structure contains no timestamps or random values, so equal
    inputs always produce byte-identical explanations.
    """
    active_findings = [f for f in findings if not f.get("resolved")]
    resolved_findings = [f for f in findings if f.get("resolved")]

    by_type: dict[str, list[dict[str, Any]]] = {}
    for finding in active_findings:
        by_type.setdefault(str(finding.get("type") or ""), []).append(finding)

    status_groups: dict[str, list[dict[str, Any]]] = {}
    for requirement in requirements:
        status = str(requirement.get("status") or "").lower()
        status_groups.setdefault(status, []).append(requirement)
    missing_reqs = status_groups.get("missing", [])
    unclear_reqs = status_groups.get("unclear", [])
    conflicting_reqs = [r for r in requirements if r.get("conflict_flag")]

    total = len(requirements)
    grounded_reqs = [
        r
        for r in requirements
        if r.get("evidence") and all(e.get("source") == "client_brief" for e in r["evidence"])
    ]
    ungrounded_reqs = [r for r in requirements if r not in grounded_reqs]
    # No requirements means nothing is covered - not 100%.
    evidence_coverage = int(len(grounded_reqs) / total * 100) if total else 0

    vague = by_type.get("vague_term", [])
    conflict = by_type.get("conflict", [])
    missing_decisions = by_type.get("missing_decision", [])
    dependency_findings = by_type.get("dependency", [])
    acceptance_gaps = by_type.get("acceptance_gap", [])

    raw_scores = {
        "scope_confidence": 100 - len(vague) * 8 - len(conflict) * 15 - len(unclear_reqs) * 6,
        "evidence_coverage": evidence_coverage,
        "decision_readiness": 100 - len(missing_decisions) * 6 - len(dependency_findings) * 5 - len(missing_reqs) * 8,
        "requirement_stability": 100 - len(conflict) * 20 - len(acceptance_gaps) * 5 - len(conflicting_reqs) * 10,
    }
    empty_cap_applied = False
    if not requirements:
        # Nothing was extracted: high confidence would be misleading.
        for key in ("scope_confidence", "decision_readiness", "requirement_stability"):
            if raw_scores[key] > 30:
                raw_scores[key] = 30
                empty_cap_applied = True

    scores = {key: _clamp(raw_scores[key]) for key in _ORDER}

    components: dict[str, list[dict[str, Any]]] = {
        "scope_confidence": [
            _component("Vague-term findings", len(vague), -8, finding_ids=_ids(vague)),
            _component("Conflict findings", len(conflict), -15, finding_ids=_ids(conflict)),
            _component("Unclear requirements", len(unclear_reqs), -6, requirement_ids=_ids(unclear_reqs)),
        ],
        "evidence_coverage": [
            _component("Grounded requirements (client_brief evidence)", len(grounded_reqs), 0, requirement_ids=_ids(grounded_reqs)),
            _component("Requirements without verified client evidence", len(ungrounded_reqs), 0, requirement_ids=_ids(ungrounded_reqs)),
        ],
        "decision_readiness": [
            _component("Missing-decision findings", len(missing_decisions), -6, finding_ids=_ids(missing_decisions)),
            _component("Dependency findings", len(dependency_findings), -5, finding_ids=_ids(dependency_findings)),
            _component("Missing requirements", len(missing_reqs), -8, requirement_ids=_ids(missing_reqs)),
        ],
        "requirement_stability": [
            _component("Conflict findings", len(conflict), -20, finding_ids=_ids(conflict)),
            _component("Acceptance-gap findings", len(acceptance_gaps), -5, finding_ids=_ids(acceptance_gaps)),
            _component("Requirements flagged conflicting", len(conflicting_reqs), -10, requirement_ids=_ids(conflicting_reqs)),
        ],
    }

    why: dict[str, list[str]] = {
        "scope_confidence": [
            f"Base 100 - {len(vague)} vague-term finding(s) x 8 - {len(conflict)} conflict finding(s) x 15 "
            f"- {len(unclear_reqs)} unclear requirement(s) x 6 = {scores['scope_confidence']}."
        ],
        "evidence_coverage": [
            f"{len(grounded_reqs)} of {total} requirement(s) have verified client-brief evidence "
            f"-> {scores['evidence_coverage']}."
        ],
        "decision_readiness": [
            f"Base 100 - {len(missing_decisions)} missing-decision finding(s) x 6 "
            f"- {len(dependency_findings)} dependency finding(s) x 5 - {len(missing_reqs)} missing requirement(s) x 8 "
            f"= {scores['decision_readiness']}."
        ],
        "requirement_stability": [
            f"Base 100 - {len(conflict)} conflict finding(s) x 20 - {len(acceptance_gaps)} acceptance-gap finding(s) x 5 "
            f"- {len(conflicting_reqs)} conflicting requirement(s) x 10 = {scores['requirement_stability']}."
        ],
    }

    dimensions: list[dict[str, Any]] = []
    for key in _ORDER:
        meta = DIMENSION_META[key]
        detail: dict[str, Any] = {
            "key": key,
            "label": meta["label"],
            "score": scores[key],
            "formula": meta["formula"],
            "hint": meta["hint"],
            "components": components[key],
            "why": why[key],
        }
        if key == "scope_confidence" and not vague and not conflict and not unclear_reqs:
            detail["why"].append("No vague wording, conflicts or unclear requirements were found.")
        if key == "evidence_coverage" and ungrounded_reqs:
            ids = _ids(ungrounded_reqs, 6)
            detail["why"].append(
                "Requirements without verified client evidence: " + ", ".join(ids)
                + (" (first 6 shown)." if len(ungrounded_reqs) > len(ids) else ".")
            )
        if key == "evidence_coverage" and not total:
            detail["why"].append("No requirements were extracted, so evidence coverage is 0 rather than 100.")
        if key == "decision_readiness" and (missing_decisions or dependency_findings or missing_reqs):
            linked: list[str] = []
            linked += _ids(missing_decisions, 4)
            linked += [rid for rid in _ids(missing_reqs, 4) if rid not in linked]
            if linked:
                detail["why"].append("Open decision IDs behind this score: " + ", ".join(linked) + ".")
        if key == "requirement_stability" and not conflict and not acceptance_gaps and not conflicting_reqs:
            detail["why"].append("No conflict or acceptance-gap findings were found.")
        if not requirements and empty_cap_applied and key in {"scope_confidence", "decision_readiness", "requirement_stability"}:
            detail["raw_score"] = _clamp(raw_scores[key])
            detail["applied_cap"] = {
                "cap": 30,
                "reason": "No requirements were extracted; radar-v1 caps this dimension at 30.",
            }
            detail["why"].append("Capped at 30 because the analysis extracted no requirements.")
        if resolved_findings:
            detail["resolved_finding_count"] = len(resolved_findings)
        dimensions.append(detail)

    actions: list[str] = []
    if vague:
        actions.append(
            "Clarify vague wording: answer or tighten the " + str(len(vague)) + " vague-term finding(s) "
            "(" + ", ".join(_ids(vague, 4)) + ")."
        )
    if conflict:
        actions.append(
            "Resolve the conflicting statements before approval: " + ", ".join(_ids(conflict, 4)) + "."
        )
    if unclear_reqs:
        actions.append(
            "Confirm measurable definitions for the " + str(len(unclear_reqs)) + " unclear requirement(s) "
            "(" + ", ".join(_ids(unclear_reqs, 4)) + ")."
        )
    if missing_reqs or missing_decisions:
        actions.append(
            "Answer the " + str(len(missing_reqs)) + " missing decision(s) so they can move from open decisions "
            "to human-approved scope."
        )
    if dependency_findings:
        actions.append(
            "Resolve prerequisite dependencies: " + ", ".join(_ids(dependency_findings, 4)) + "."
        )
    if acceptance_gaps:
        actions.append(
            "Replace subjective acceptance wording with a measurable test target "
            "(" + ", ".join(_ids(acceptance_gaps, 4)) + ")."
        )
    if total and evidence_coverage < 100:
        actions.append("Attach exact client-brief quotes to requirements without verified evidence.")
    if not total:
        actions.append("Capture the client's concrete requirements before relying on this radar.")
    if not actions:
        actions.append("No blocking risk drivers were detected; keep evidence links current as scope changes.")

    explanation: dict[str, Any] = {
        "formula_version": formula_version,
        "generated_by": "deterministic",
        "dimensions": dimensions,
        "why": [reason for key in _ORDER for reason in why[key]],
        "recommended_actions": actions,
        "score_components": components,
        "inputs": {
            "requirement_count": total,
            "status_counts": {key: len(value) for key, value in sorted(status_groups.items())},
            "finding_count": len(active_findings),
            "resolved_finding_count": len(resolved_findings),
            "finding_counts": {key: len(value) for key, value in sorted(by_type.items())},
            "grounded_requirement_count": len(grounded_reqs),
            "ungrounded_requirement_count": len(ungrounded_reqs),
            "conflicting_requirement_count": len(conflicting_reqs),
        },
        "applied_caps": [],
    }
    return scores, explanation


def explain_radar(
    requirements: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    *,
    formula_version: str = FORMULA_VERSION,
) -> dict[str, Any]:
    """Return only the deterministic, versioned explanation object."""
    return evaluate_radar(requirements, findings, formula_version=formula_version)[1]


def apply_radar_caps(
    radar: dict[str, Any],
    explanation: dict[str, Any],
    caps: dict[str, int],
    reason: str,
) -> tuple[dict[str, int], dict[str, Any]]:
    """Apply explicit guardrail caps and record them in the explanation.

    Used for under-specified requests (for example "an app for my business").
    The numeric result is capped in the same way as the legacy pipeline, while
    the explanation records the raw score, the cap and the reason.
    """
    result = {key: int(radar.get(key, 0)) for key in _ORDER}
    updated = {
        **explanation,
        "dimensions": [dict(dim) for dim in explanation.get("dimensions", [])],
        "applied_caps": list(explanation.get("applied_caps", [])),
        "why": list(explanation.get("why", [])),
        "recommended_actions": list(explanation.get("recommended_actions", [])),
    }
    dims_by_key = {dim.get("key"): dim for dim in updated["dimensions"]}
    for key, cap in caps.items():
        if key not in result:
            continue
        raw_value = result[key]
        if raw_value <= int(cap):
            continue
        result[key] = int(cap)
        detail = dims_by_key.get(key)
        if detail is not None:
            detail["raw_score"] = raw_value
            detail["applied_cap"] = {"cap": int(cap), "reason": reason}
            detail.setdefault("why", []).append(
                f"Capped from {raw_value} to {int(cap)}: {reason}"
            )
            detail["score"] = int(cap)
        cap_entry = {"dimension": key, "raw_score": raw_value, "cap": int(cap), "reason": reason}
        updated["applied_caps"].append(cap_entry)
        updated["why"].append(
            f"{DIMENSION_META[key]['label']} capped from {raw_value} to {int(cap)}: {reason}"
        )
        updated["recommended_actions"].append(
            f"Replace the under-specified request with concrete scope to raise {DIMENSION_META[key]['label']} above {int(cap)}."
        )
    return result, updated


def score_radar(
    requirements: list[dict[str, Any]], findings: list[dict[str, Any]]
) -> dict[str, int]:
    """Backward-compatible numeric API. Use :func:`evaluate_radar` for reasoning."""
    return evaluate_radar(requirements, findings)[0]
