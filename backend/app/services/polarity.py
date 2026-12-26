"""Negation scope → explicit exclusions.

A requirement whose matched quote sits in a negated clause
("We do not want guest checkout", "फीस ऑनलाइन भुगतान नहीं चाहिए") must not be
reported as confirmed scope. Instead of silently dropping it, the requirement is
preserved as an explicit exclusion item:

* ``statement`` becomes ``Excluded: <label>`` (so briefs and the scope ledger
  can show it under out-of-scope / detect when a later reply reverses it),
* ``type`` becomes ``exclusion`` and ``exclusion`` is ``True``,
* the original quote and character offsets are untouched.

The negation check is deliberately narrow: a cue must be in the same clause and
within a short distance of the quote, so an unrelated "not" elsewhere in the
sentence does not flip a positive requirement.
"""

from __future__ import annotations

import re
from typing import Any

_CLAUSE_BREAK = re.compile(
    r"[.!?।;\n]+|,\s*(?=(?:and|but|or|while|whereas|however|लेकिन|पर|पण|आणि|और|तसेच|किंवा)\b)"
    r"|\b(?:and|but)\s+(?=(?:should|must|can|could|will|would|may|might|shall|needs?\s+to|is|are|has|have)\b)",
    re.I,
)
_NEGATION = re.compile(
    r"(?:\b(?:do|does|did|will|would|should|must|can|could|is|are|was|were|has|have|had)\s+not\b"
    r"|\b(?:don't|doesn't|didn't|won't|wouldn't|shouldn't|mustn't|can't|cannot|isn't|aren't|wasn't|weren't|haven't|hasn't)\b"
    r"|\bno\s+(?:need|longer|want|requirement|plan|intention)\b"
    r"|\bno\b(?!\s+(?:problem|issue|doubt|minimum|more\s+than|less\s+than|fewer\s+than))"
    r"|\bnever\b|\bwithout\b|\bnot\b(?!\s+only\b)|\bnone\b|\bnor\b"
    r"|नहीं|नही|नको|नका|नकी|नकोस|मत\b|बिना|विना|(?:^|\s)न(?:[\s,.]|$)"
    r"|\b(?:nahi|nahin|nako|naka|bina)\b)",
    re.I,
)
# A cue before the quote may sit up to this many characters earlier; a cue after
# the quote (Hindi/Marathi SOV word order) must be closer.
_BEFORE_WINDOW = 56
_AFTER_WINDOW = 28


def _clause_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    clause_start, clause_end = 0, len(text)
    for match in _CLAUSE_BREAK.finditer(text):
        if match.end() <= start:
            clause_start = match.end()
        elif match.start() >= end - 1:
            clause_end = match.start()
            break
    return clause_start, clause_end


_UNCERTAINTY = re.compile(
    r"\b(?:not\s+yet|yet\s+to|not\s+(?:decided|selected|chosen|picked|confirmed|finali[sz]ed|settled|fixed|"
    r"determined|sure|clear|known)|haven'?t\s+(?:decided|selected|chosen|confirmed|finali[sz]ed)|"
    r"have\s+not\s+(?:decided|selected|chosen|confirmed|finali[sz]ed)|"
    r"to\s+be\s+(?:decided|confirmed|finali[sz]ed)|tbd|still\s+(?:deciding|undecided))\b"
    r"|अभी\s*(?:तय\s*)?नहीं|तय\s*नहीं|निर्णय\s*नहीं|तय\s*नही|निश्चित\s*नाही|ठरले\s*नाही|ठरलेले\s*नाही|"
    r"\b(?:decide|tay)\s+nahi\b",
    re.I,
)


def is_negated(raw_text: str, requirement: dict[str, Any]) -> bool:
    """True when the requirement's quote sits inside a negated clause span."""
    quote = requirement.get("quote") or ""
    if not quote:
        return False
    if requirement.get("type") == "project_type":
        # A project type is never turned into an exclusion.
        return False
    start, end = requirement.get("start_char"), requirement.get("end_char")
    valid_offsets = (
        isinstance(start, int) and isinstance(end, int)
        and 0 <= start < end <= len(raw_text)
        and raw_text[start:end] == quote
    )
    if not valid_offsets:
        index = raw_text.find(quote)
        if index < 0:
            return False
        start, end = index, index + len(quote)
    clause_start, clause_end = _clause_bounds(raw_text, start, end)
    clause = raw_text[clause_start:clause_end]
    if _UNCERTAINTY.search(clause):
        # "We have not yet selected the payment provider" is an open decision,
        # not a rejection of the capability.
        return False
    q_start = start - clause_start
    q_end = end - clause_start
    for match in _NEGATION.finditer(clause):
        if match.end() <= q_start:
            if q_start - match.end() <= _BEFORE_WINDOW:
                return True
        elif match.start() >= q_end:
            if match.start() - q_end <= _AFTER_WINDOW:
                return True
        else:
            # The cue itself is inside the quoted phrase.
            return True
    return False


def _core_label(statement: str) -> str:
    core = (statement or "").strip()
    while True:
        stripped = re.sub(r"\s*\([^()]*\)\s*$", "", core).strip()
        if not stripped or stripped == core:
            break
        core = stripped
    return core or "Requirement"


def apply_exclusions(requirements: list[dict[str, Any]], raw_text: str) -> list[dict[str, Any]]:
    """Convert negated confirmed requirements into explicit exclusion items."""
    for requirement in requirements:
        if requirement.get("status") != "confirmed" or requirement.get("exclusion"):
            continue
        statement = requirement.get("statement") or ""
        if statement.lower().startswith("excluded:"):
            requirement["exclusion"] = True
            continue
        if not is_negated(raw_text, requirement):
            continue
        requirement["exclusion"] = True
        requirement["polarity"] = "excluded"
        requirement["original_type"] = requirement.get("type")
        requirement["type"] = "exclusion"
        requirement["statement"] = f"Excluded: {_core_label(statement)}"
        requirement["reason"] = "Explicitly excluded (negated) in the client message."
    return requirements
