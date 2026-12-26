"""Brief composer: evidence-linked brief with a confirmed-only checklist."""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any

from app.services.assumption_firewall import may_enter_scope

APPROVAL_NOTE = "This is a draft. The user and client must confirm open decisions before the scope is final."


def _summarize_scope(client_name: str, confirmed: list[dict[str, Any]]) -> str:
    """Compose a summary only from statements that passed the assumption firewall.

    There is no project-type-specific summary: every word in the summary comes
    from a requirement the client stated and the validator verified.
    """
    if not confirmed:
        return "No confirmed scope yet. The brief contains only open decisions and clarifications."

    owner = client_name.strip() if client_name and client_name.strip() else "the brief"
    statements: list[str] = []
    seen: set[str] = set()
    for req in confirmed:
        text = str(req.get("statement", "")).strip().rstrip(".")
        key = text.lower()
        if not text or key in seen:
            continue
        seen.add(key)
        statements.append(text)

    if not statements:
        return f"No confirmed scope for {owner} yet. The brief contains only open decisions and clarifications."

    shown = statements[:5]
    summary = f"Confirmed scope in {owner}: " + "; ".join(shown)
    if len(statements) > len(shown):
        summary += f"; and {len(statements) - len(shown)} more confirmed items"
    return summary + "."


def compose_brief(
    title: str,
    client_name: str,
    requirements: list[dict[str, Any]],
    questions: list[dict[str, Any]],
    radar: dict[str, int],
) -> dict[str, Any]:
    confirmed = [r for r in requirements if may_enter_scope(r)]
    open_items = [r for r in requirements if r["status"] in {"unclear", "missing"}]
    excluded = [r for r in requirements if r.get("exclusion")]
    # Clarifications and acceptance criteria are "open" items: once a question
    # is answered or retired (for example when a re-answer retires conditional
    # follow-ups), it must leave the draft brief's open-question lists.
    open_questions = [
        q for q in questions if not q.get("resolved") and q.get("status", "open") == "open"
    ]

    def quote_of(req: dict[str, Any]) -> str:
        return f" “{req['quote']}”" if req.get("quote") else ""

    summary = _summarize_scope(client_name, confirmed)

    scope_lines = [f"- {r['statement']}{quote_of(r)}" for r in confirmed] or ["- No confirmed scope yet."]
    open_lines = [f"- {r['statement']} — To be confirmed" for r in open_items] or ["- None."]
    # The checklist lists things to deliver (product, pages, features) and
    # decisions the client explicitly confirmed by answering a question. Dates,
    # budgets, constraints, roles and responsibilities stay in their own brief
    # sections instead of being duplicated as checkboxes.
    deliverable_items = [
        r
        for r in confirmed
        if r.get("type") in {"feature", "deliverable", "project_type"}
        or r.get("category") in {"feature", "deliverable", "project_type"}
        or r.get("resolution_source") == "question_answer"
    ]
    checklist = [f"- [ ] {r['statement']}" for r in deliverable_items] or ["- [ ] No confirmed deliverables yet."]
    responsibilities = [
        f"- {r['statement']}"
        for r in requirements
        if r.get("category") in {"responsibility", "roles"}
    ] or ["- No responsibilities stated by the client."]

    question_lines = [f"- [{q['priority']}] {q['text']}" for q in open_questions] or ["- None."]

    content = {
        "title": f"{title} — Scope Brief",
        "project_summary": summary,
        "confirmed_scope": "\n".join(scope_lines),
        "open_decisions": "\n".join(open_lines),
        "deliverables_checklist": "\n".join(checklist),
        "responsibilities": "\n".join(responsibilities),
        "clarification_questions": "\n".join(question_lines),
        "approval_note": APPROVAL_NOTE,
        # Backward-compatible aliases used by the existing UI.
        "overview": summary,
        "goals": "\n".join(scope_lines),
        "scope": "\n".join(scope_lines),
        "out_of_scope": (
            "\n".join(f"- {r['statement']}{quote_of(r)}" for r in excluded)
            if excluded
            else "- Not stated in the client brief."
        ),
        "acceptance": "\n".join(f"- {q['text']}" for q in open_questions if int(q.get("priority_num") or 2) <= 2),
        "open_questions": "\n".join(f"- [ ] {q['text']}" for q in open_questions),
        "assumptions": APPROVAL_NOTE,
        "risk_summary": (
            f"Scope confidence {radar.get('scope_confidence', 0)}/100 · Evidence coverage "
            f"{radar.get('evidence_coverage', 0)}/100 · Decision readiness {radar.get('decision_readiness', 0)}/100"
        ),
    }
    return content


def _line_changes(base: list[str], side: list[str], side_name: str) -> list[dict[str, Any]]:
    matcher = SequenceMatcher(None, base, side, autojunk=False)
    changes: list[dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        changes.append(
            {
                "side": side_name,
                "tag": tag,
                "i1": i1,
                "i2": i2,
                "repl": list(side[j1:j2]),
            }
        )
    return changes


def _touches_region(region: dict[str, Any], change: dict[str, Any]) -> bool:
    a1, a2 = region["start"], region["end"]
    b1, b2 = change["i1"], change["i2"]
    if b1 == b2:
        # An insertion belongs to a region whose base span contains or touches
        # its position (including both endpoints).
        return a1 <= b1 <= a2
    if a1 == a2:
        return b1 <= a1 <= b2
    return b1 < a2 and a1 < b2


def _render_region(side: str, base: list[str], region: dict[str, Any]) -> list[str]:
    start, end = region["start"], region["end"]
    assigned = sorted(
        (change for change in region["changes"] if change["side"] == side),
        key=lambda change: (change["i1"], change["i2"]),
    )
    out: list[str] = []
    cursor = start
    for change in assigned:
        i1, i2 = change["i1"], change["i2"]
        if i1 > cursor:
            out.extend(base[cursor:i1])
        if change["tag"] == "insert":
            out.extend(change["repl"])
        else:
            out.extend(change["repl"])
            cursor = max(cursor, i2)
    if cursor < end:
        out.extend(base[cursor:end])
    return out


def merge_text_3way(base: str, ours: str, theirs: str) -> str:
    """Three-way line merge: apply auto updates while preserving manual edits.

    ``base`` is the old auto-composed value, ``theirs`` the new auto-composed
    value and ``ours`` the latest saved brief value (which may contain manual
    edits). Regions changed only by the auto-composer are updated; regions
    changed only by a human keep the human edit; when both changed the same
    lines the human edit wins. Non-overlapping line changes from both sides
    are combined.
    """
    if ours == theirs or theirs == base:
        return ours
    if ours == base:
        return theirs
    base_lines = base.splitlines()
    ours_lines = ours.splitlines()
    theirs_lines = theirs.splitlines()
    changes = _line_changes(base_lines, ours_lines, "ours") + _line_changes(base_lines, theirs_lines, "theirs")
    changes.sort(key=lambda change: (change["i1"], change["i2"], 0 if change["tag"] == "insert" else 1))
    regions: list[dict[str, Any]] = []
    for change in changes:
        if regions and _touches_region(regions[-1], change):
            region = regions[-1]
            region["end"] = max(region["end"], change["i2"])
            region["changes"].append(change)
        else:
            regions.append(
                {
                    "start": change["i1"],
                    "end": change["i2"],
                    "changes": [change],
                }
            )
    out: list[str] = []
    cursor = 0
    for region in regions:
        start, end = region["start"], region["end"]
        if start > cursor:
            out.extend(base_lines[cursor:start])
        base_region = base_lines[start:end]
        ours_region = _render_region("ours", base_lines, region)
        theirs_region = _render_region("theirs", base_lines, region)
        if ours_region == base_region:
            out.extend(theirs_region)
        elif theirs_region == base_region:
            out.extend(ours_region)
        elif ours_region == theirs_region:
            out.extend(ours_region)
        elif not base_region:
            # Both sides inserted different lines at the same position. Keep
            # the manual lines first, then the new auto-composed lines.
            out.extend(ours_region)
            out.extend(line for line in theirs_region if line not in ours_region)
        else:
            # Both changed the same existing region: preserve the human edit.
            out.extend(ours_region)
        cursor = max(cursor, end)
    if cursor < len(base_lines):
        out.extend(base_lines[cursor:])
    return "\n".join(out)


def merge_brief_3way(
    base: dict[str, Any],
    ours: dict[str, Any],
    theirs: dict[str, Any],
) -> dict[str, Any]:
    """Merge auto-composed brief content with the latest saved brief content."""
    merged: dict[str, Any] = {}
    keys: list[str] = []
    for source in (base, ours, theirs):
        for key in source.keys():
            if key not in keys:
                keys.append(key)
    for key in keys:
        in_base, in_ours, in_theirs = key in base, key in ours, key in theirs
        base_value = str(base.get(key, "")) if in_base else ""
        ours_value = str(ours.get(key, "")) if in_ours else ""
        theirs_value = str(theirs.get(key, "")) if in_theirs else ""
        if not in_base:
            if in_ours and in_theirs:
                value = merge_text_3way("", ours_value, theirs_value)
            elif in_ours:
                value = ours_value
            else:
                value = theirs_value
        elif not in_ours:
            # A manual deletion of an existing key is preserved unless the
            # auto-composer is the only side that still has content.
            value = "" if theirs_value == base_value else theirs_value
        elif not in_theirs:
            value = ours_value
        else:
            value = merge_text_3way(base_value, ours_value, theirs_value)
        if in_ours or in_theirs or value:
            merged[key] = value
    return merged


SECTION_LABELS = [
    ("project_summary", "Project summary"),
    ("confirmed_scope", "Confirmed scope"),
    ("open_decisions", "Open decisions"),
    ("deliverables_checklist", "Deliverables checklist"),
    ("responsibilities", "Responsibilities"),
    ("clarification_questions", "Clarification questions"),
    ("approval_note", "Approval note"),
    ("risk_summary", "Risk summary"),
]


def brief_to_markdown(content: dict[str, Any]) -> str:
    lines = [f"# {content.get('title', 'Scope Brief')}", ""]
    for key, label in SECTION_LABELS:
        lines += [f"## {label}", str(content.get(key, "")), ""]
    return "\n".join(lines)
