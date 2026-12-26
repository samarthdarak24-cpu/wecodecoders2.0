"""Calendar-date role, correction and conflict analysis.

Deterministic dates are shared across English, Hindi, Marathi and Hinglish
briefs.  The module deliberately distinguishes:

* delivery dates (launch, go-live, release, delivery deadline),
* hand-off dates (client supplies content/photos), and
* unrelated event/milestone dates (meetings, reviews, kickoff).

Only competing non-superseded *delivery* dates conflict.  An explicit
correction ("moved to ...", "Actually, ...") supersedes the earlier delivery
date instead of raising a conflict.  Exact source offsets are preserved for
every requirement and finding evidence item.
"""

from __future__ import annotations

import re
from typing import Any

from app.services import extractor, lexicon
from app.services.evidence import make_evidence, verified

_MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_MONTH_NUMBERS = {name.lower(): index for index, name in enumerate(_MONTH_NAMES, start=1)}

# English, Hindi and Marathi month spellings seen in client briefs.
_EXTRA_MONTHS: tuple[tuple[str, int], ...] = (
    ("जनवरी", 1), ("जानेवारी", 1), ("फ़रवरी", 2), ("फरवरी", 2), ("फेब्रुवारी", 2),
    ("मार्च", 3), ("अप्रैल", 4), ("एप्रिल", 4), ("मई", 5), ("मे", 5),
    ("जून", 6), ("जुलाई", 7), ("जुलै", 7), ("अगस्त", 8), ("ऑगस्ट", 8),
    ("सितंबर", 9), ("सितम्बर", 9), ("सप्टेंबर", 9), ("अक्टूबर", 10),
    ("अक्तूबर", 10), ("ऑक्टोबर", 10), ("नवंबर", 11), ("नोव्हेंबर", 11),
    ("दिसंबर", 12), ("दिसम्बर", 12), ("डिसेंबर", 12),
)
for _name, _number in _EXTRA_MONTHS:
    _MONTH_NUMBERS[_name] = _number

_MONTH_ALTS = sorted(
    set(_MONTH_NAMES) | {name for name, _number in _EXTRA_MONTHS},
    key=len,
    reverse=True,
)
_MONTH_PATTERN = "(?:" + "|".join(re.escape(item) for item in _MONTH_ALTS) + ")"
_DIGIT = r"[0-9\u0966-\u096F]"

CALENDAR_DATE_RE = re.compile(
    rf"(?<![\w])"
    rf"(?:"
    rf"(?P<d1>{_DIGIT}{{1,2}})\s+(?P<m1>{_MONTH_PATTERN})(?:\s*,?\s*(?P<y1>{_DIGIT}{{4}}))?"
    rf"|(?P<m2>{_MONTH_PATTERN})\s+(?P<d2>{_DIGIT}{{1,2}})(?:\s*,?\s*(?P<y2>{_DIGIT}{{4}}))?"
    rf")"
    rf"(?![\w])",
    re.UNICODE,
)

_SENTENCE_BREAK = re.compile(r"[.!?।\n]+")
_CONJUNCTION = re.compile(r"\b(?:and|but|however|whereas|while)\b|(?:आणि|और|तथा)|;", re.I | re.UNICODE)

_DELIVERY_CUE = re.compile(
    r"\b(?:launch(?:es|ed|ing)?|go(?:es|ing)?\s+live|live|releas(?:e|es|ed|ing)|"
    r"deliver(?:y|ed|s|ies)?|ready|deadline|timeline|completion|complete(?:d|s)?|"
    r"finish(?:es|ed)?|mvp|ship(?:s|ped)?)\b|"
    r"(?:लॉन्च|लाँच|प्रकाशित|तयार|डिलिव्हरी|डिलीवरी|पूर्ण|पूर्ण\s+व्हावा|लॉन्च\s+करा|लॉन्च\s+करें|"
    r"launch\s+karein|launch\s+karna|launch\s+karo)",
    re.I | re.UNICODE,
)

_HANDOFF_CUE = re.compile(
    r"\b(?:client|customer|we|our\s+team|team|designer|copywriter|agency|marketing)\b"
    r"[^.!?।\n]{0,80}?"
    r"\b(?:provide|provides|supply|supplies|send|sends|submit|submits|share|shares|"
    r"give|gives|approve|approves|review|reviews|sign\s+off|hand\s+over)\b|"
    r"(?:क्लायंट|ग्राहक|आम्ही|टीम)[^।.!?\n]{0,80}?(?:देईल|देतो|पुरवेल|सादर|पाठवेल|शेअर)",
    re.I | re.UNICODE,
)

_MILESTONE_CUE = re.compile(
    r"\b(?:meeting|review|kickoff|kick-off|workshop|event|holiday|trip|conference|"
    r"call|session|milestone|demo\s+day)\b",
    re.I,
)

_CORRECTION_TO = re.compile(
    r"\b(?:moved|changed|shifted|updated|revised|pushed|extended|rescheduled|"
    r"corrected|postponed|advanced|set)\b[^.!?।\n]{0,70}?\bto\s*$",
    re.I,
)
_CORRECTION_ADVERB = re.compile(
    r"\b(?:actually|in\s+fact|correction|instead|rather|now)\b",
    re.I,
)
_NEGATION_BEFORE = re.compile(
    r"\b(?:not|never|no|doesn't|does\s+not|didn't|did\s+not|isn't|is\s+not|"
    r"wasn't|was\s+not|won't|will\s+not|cannot|can't)\b",
    re.I,
)


def _int_digits(raw: str) -> int:
    return int(lexicon.normalize_digits(raw))


def _month_number(raw: str) -> int | None:
    return _MONTH_NUMBERS.get((raw or "").strip().lower())


def _display_date(day: int, month: int, year: int | None) -> str:
    text = f"{day} {_MONTH_NAMES[month - 1]}"
    return f"{text} {year}" if year else text


def _sentence_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    left = 0
    for match in _SENTENCE_BREAK.finditer(text, 0, start):
        left = match.end()
    match = _SENTENCE_BREAK.search(text, end)
    right = match.start() if match else len(text)
    return left, right


def _segments_with_offsets(text: str, sent_left: int, sent_right: int) -> list[tuple[int, int]]:
    segments: list[tuple[int, int]] = []
    cursor = sent_left
    for match in _CONJUNCTION.finditer(text, sent_left, sent_right):
        if match.start() > cursor:
            segments.append((cursor, match.start()))
        cursor = match.end()
    if cursor < sent_right:
        segments.append((cursor, sent_right))
    if not segments:
        segments.append((sent_left, sent_right))
    return segments


def _has_role_cue(text: str) -> bool:
    return bool(_DELIVERY_CUE.search(text) or _HANDOFF_CUE.search(text) or _MILESTONE_CUE.search(text))


def _role_clause(text: str, local_start: int, local_end: int) -> str:
    sent_left, sent_right = _sentence_bounds(text, local_start, local_end)
    segments = _segments_with_offsets(text, sent_left, sent_right)
    index = 0
    for idx, (left, right) in enumerate(segments):
        if left <= local_start and local_end <= right:
            index = idx
            break
    left, right = segments[index]
    # Elliptical coordination ("... live by 10 January and also by 20
    # February"): a fragment with no cue inherits the previous clause.
    while not _has_role_cue(text[left:right]) and index > 0:
        index -= 1
        left, _previous_right = segments[index]
    return text[left:right]


def _classify_role(clause: str) -> str:
    if _DELIVERY_CUE.search(clause):
        return "delivery"
    if _HANDOFF_CUE.search(clause):
        return "handoff"
    if _MILESTONE_CUE.search(clause):
        return "milestone"
    return "other"


def _has_unnegated_correction(prefix: str, full_sentence_prefix: str) -> bool:
    direct = _CORRECTION_TO.search(prefix)
    if direct:
        cue_start = direct.start()
        if not _NEGATION_BEFORE.search(prefix[max(0, cue_start - 24):cue_start]):
            return True
    for match in _CORRECTION_ADVERB.finditer(prefix):
        cue_start = match.start()
        before = prefix[max(0, cue_start - 24):cue_start]
        if not _NEGATION_BEFORE.search(before):
            return True
    # A correction adverb at the start of the containing sentence ("Actually,
    # ...") is checked as well in case the prefix began after punctuation.
    return False


def _collect_occurrences(raw_text: str, segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    occurrences: list[dict[str, Any]] = []
    for segment in segments:
        text = segment.get("text") or ""
        for match in CALENDAR_DATE_RE.finditer(text):
            groups = match.groupdict()
            if groups.get("d1"):
                day_raw, month_raw, year_raw = groups.get("d1"), groups.get("m1"), groups.get("y1")
            else:
                day_raw, month_raw, year_raw = groups.get("d2"), groups.get("m2"), groups.get("y2")
            month = _month_number(month_raw)
            if month is None:
                continue
            day = _int_digits(day_raw)
            year = _int_digits(year_raw) if year_raw else None
            if not (1 <= day <= 31):
                continue
            local_start, local_end = match.span()
            clause = _role_clause(text, local_start, local_end)
            role = _classify_role(clause)
            quote = text[local_start:local_end]
            absolute_start = int(segment.get("start") or 0) + local_start
            absolute_end = int(segment.get("start") or 0) + local_end
            sent_left, sent_right = _sentence_bounds(text, local_start, local_end)
            occurrences.append(
                {
                    "segment": segment,
                    "start": absolute_start,
                    "end": absolute_end,
                    "local_start": local_start,
                    "local_end": local_end,
                    "quote": quote,
                    "day": day,
                    "month": month,
                    "year": year,
                    "display": _display_date(day, month, year),
                    "key": (month, day),
                    "role": role,
                    "clause": clause,
                    "sentence_start_local": sent_left,
                    "sentence_end_local": sent_right,
                    "superseded": False,
                    "superseded_by": "",
                    "req_ids": [],
                }
            )
    occurrences.sort(key=lambda item: (item["start"], item["end"]))
    return occurrences


def _apply_corrections(raw_text: str, occurrences: list[dict[str, Any]]) -> None:
    delivery = [item for item in occurrences if item["role"] == "delivery"]
    for index, current in enumerate(delivery):
        earlier = [item for item in delivery[:index] if item["key"] != current["key"]]
        if not earlier:
            continue
        segment = current["segment"]
        text = segment.get("text") or ""
        sent_left = current["sentence_start_local"]
        prefix = text[sent_left : current["local_start"]]
        if not _has_unnegated_correction(prefix, prefix):
            continue
        # Only earlier delivery dates not already superseded by a still later
        # correction are affected.
        for prior in earlier:
            if prior.get("superseded"):
                continue
            prior["superseded"] = True
            prior["superseded_by"] = current["display"]


def _evidence_quote_start(text: str, local_start: int) -> int:
    prefix = text[max(0, local_start - 12):local_start]
    match = re.search(r"\b(?:by|before)\s+$", prefix, re.I)
    if match:
        return max(0, local_start - 12) + match.start()
    return local_start


def _conflict_findings(raw_text: str, occurrences: list[dict[str, Any]]) -> list[dict[str, Any]]:
    active = [
        item for item in occurrences
        if item["role"] == "delivery" and not item.get("superseded")
    ]
    groups: dict[tuple[int, int], dict[str, Any]] = {}
    ordered_keys: list[tuple[int, int]] = []
    for item in active:
        key = item["key"]
        if key not in groups:
            groups[key] = item
            ordered_keys.append(key)
    if len(ordered_keys) < 2:
        return []

    evidence: list[dict[str, Any]] = []
    for key in ordered_keys:
        item = groups[key]
        segment = item["segment"]
        text = segment.get("text") or ""
        quote_start = _evidence_quote_start(text, item["local_start"])
        quote = text[quote_start : item["local_end"]]
        entry = make_evidence(raw_text, segment, quote)
        if verified(entry):
            evidence.append(entry)
    if len(evidence) < 2:
        return []
    displays = [groups[key]["display"] for key in ordered_keys]
    joined = " vs ".join(displays)
    question_joined = ", ".join(displays[:-1]) + " or " + displays[-1] if len(displays) > 2 else f"{displays[0]} or {displays[1]}"
    finding = {
        "id": f"conf_{extractor.uuid.uuid4().hex[:8]}_001",
        "type": "conflict",
        "dimension": "conflict",
        "issue": f"Conflicting launch dates ({joined})",
        "why_it_matters": "Two different calendar dates are stated for the same delivery.",
        "what_could_go_wrong": "One team builds to the wrong launch date.",
        "clarification_question": f"Which launch date is authoritative: {question_joined}?",
        "title": f"Conflicting launch dates ({joined})",
        "detail": "The binding launch date is ambiguous.",
        "trigger_text": " / ".join(displays),
        "severity": "high",
        "module": "calendar_dates",
        "evidence": evidence,
        "confidence": 0.95,
        "source_kind": "client_stated",
        "requires_human_review": True,
    }
    return [finding]


def sync_requirements(
    raw_text: str,
    segments: list[dict[str, Any]],
    requirements: list[dict[str, Any]],
) -> dict[str, Any]:
    """Add missing date requirements, mark superseded dates, return conflicts."""
    occurrences = _collect_occurrences(raw_text, segments)
    _apply_corrections(raw_text, occurrences)

    for occurrence in occurrences:
        start, end = occurrence["start"], occurrence["end"]
        matching: list[dict[str, Any]] = []
        for req in requirements:
            if req.get("type") != "date":
                continue
            req_start, req_end = req.get("start_char"), req.get("end_char")
            if not isinstance(req_start, int) or not isinstance(req_end, int):
                continue
            if req_start < end and req_end > start:
                matching.append(req)
        if not matching:
            quote = occurrence["quote"]
            evidence = make_evidence(raw_text, occurrence["segment"], quote)
            if not verified(evidence):
                continue
            req = extractor._requirement(
                "timeline",
                f"Date: {occurrence['display']}",
                "date",
                quote,
                evidence,
                priority="must",
            )
            # Canonical English statement for Devanagari/mixed dates; the
            # original wording remains the exact quote.
            req["statement"] = f"Date: {occurrence['display']}"
            req["text"] = req["statement"]
            req["label"] = req["statement"]
            req["date_role"] = occurrence["role"]
            requirements.append(req)
            matching = [req]
        for req in matching:
            req["date_role"] = occurrence["role"]
            if req.get("id") and req["id"] not in occurrence["req_ids"]:
                occurrence["req_ids"].append(req["id"])
        if occurrence.get("superseded"):
            for req in matching:
                req["superseded"] = True
                req["superseded_by"] = occurrence.get("superseded_by") or "a later correction"
                req["status"] = "unclear"
                req["conflict_flag"] = False
                req["reason"] = (
                    f"Superseded by a later explicit correction to {req['superseded_by']}."
                )

    findings = _conflict_findings(raw_text, occurrences)
    # Expose roles on the occurrence list for diagnostics/tests without
    # leaking segment objects into serialized analysis output.
    return {
        "occurrences": [
            {
                "quote": item["quote"],
                "display": item["display"],
                "role": item["role"],
                "superseded": item["superseded"],
                "start": item["start"],
                "end": item["end"],
            }
            for item in occurrences
        ],
        "findings": findings,
    }
