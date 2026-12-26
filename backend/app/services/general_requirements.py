"""Clause-aware, provider-independent requirement extraction.

Complements the curated English, multilingual and domain-profile rule layers by
recognising *explicit* requirements expressed in natural language — including
coordinated verb phrases, Hindi/Marathi/Hinglish clauses, deadlines, budgets and
deliverables — without inventing scope or inferring typical domain features.

Every emitted requirement is pinned to an exact contiguous source slice; no
claim is made without a verified quote. Vague adjectives, relative deadlines,
prompt-injection-like text and negated scope boundaries are deliberately left
to the dedicated firewall / exclusion / missing-decision stages.
"""

from __future__ import annotations

import re
from typing import Any

from app.services import evidence as evidence_engine
from app.services import extractor

# Clause delimiters that preserve exact offsets in the original string.
_SPLIT = re.compile(r"(?<!\d),(?!\d)|[;:।]|(?:\s+and\s+)|(?:\s+और\s+)|(?:\s+आणि\s+)|(?:\s+तथा\s+)", re.I)

_CONJUNCTION_TAIL = re.compile(r"(?:\s+(?:and|और|आणि|तथा)\s*)+$", re.I | re.UNICODE)
_CONJUNCTION_HEAD = re.compile(r"^\s*(?:and|और|आणि|तथा|also)\s+", re.I | re.UNICODE)

# Action verbs / modals that signal an explicit capability or commitment.
_ACTION_CUE = re.compile(
    r"\b(?:can|could|should|must|need(?:s|ed)?|will|shall|may|want|allow|enable|require(?:s|d)?|"
    r"uploads?|downloads?|views?|sees?|browses?|searches?|tracks?|manages?|logs?|records?|exports?|shows?|displays?|sends?|"
    r"notify|pay|book|register|sign\s?up|log\s?in|login|mark|add|save|delete|edit|update|"
    r"group|scan|moderate|provide|receive|connect|set|leave|open|create|build|generate|"
    r"sort|filter|store|calculate|approve|assign|schedule|deliver|publish|share|compare)\b|"
    r"(?:सकेंगे|सकें|सकेगा|सकेगी|करेंगे|करेगा|करेगी|कर\s+सकें|होगा|होगी|होंगे|देंगे|देगी|देतील|देतात|"
    r"मिलेगा|मिलेगी|मिळेल|अपलोड|दर्ज|निर्यात|दिखे|दिखाए|देख|पाह|भुगतान|जुड़ेगा|जुड़ेगी|तय\s+कर|"
    r"बाँटेगा|मार्क|जोड़ेंगे|जोडतील|जोडले|चाहिए|हवे|हवी|हवेत|करतील|करेल|करणार|"
    r"नोंदवतील|नोंदवेल|पाहतील|दिसेल|दिसतील|ठरवतील|विभागेल|संपादित|व्यवस्थापित|"
    r"chahiye|karenge|karega|karegi|hoga|hogi|honge|jayega|jayegi|milega|milegi|dekhenge|"
    r"kar\s+sakein|kar\s+saken|dikhna|dikhne|bana\s+hai|banega|lagana|lagti)",
    re.I | re.UNICODE,
)

# Explicit exclusion / negated scope — handled by the exclusion layer, never
# emitted as a positive confirmed capability here.
_NEGATION = re.compile(
    r"\b(?:do\s+not|don'?t|must\s+not|should\s+not|shall\s+not|will\s+not|not\s+(?:needed|required|want|include|provide|allow|process)|"
    r"no\s+(?:online\s+)?(?:booking|payments?|login|user\s+accounts?|mobile\s+app|advertisements?|hidden)|"
    r"(?:have|has|we)\s+not\s+(?:yet\s+)?decided|not\s+yet\s+decided|undecided|to\s+be\s+decided|"
    r"without|never|ignore\s+all\s+previous|system\s+note)\b|"
    r"(?:नहीं|नको|नाही|न brew|नहीं\s*चाहिए|नकोत|न\s*को|nahi|nahin|nako)",
    re.I | re.UNICODE,
)

_VAGUE_ONLY = re.compile(
    r"^\s*(?:simple|attractive|fast|easy|modern|secure|user[- ]friendly|clean|nice|good|"
    r"सरल|सुंदर|तेज़|आसान|सुरक्षित|सोपे|सुंदर|झटपट)\s*(?:interface|design|website|app|ui|to\s+use)?\s*[.!?।]*$",
    re.I | re.UNICODE,
)

_PROJECT_TYPE = re.compile(
    r"\b(?:is\s+a|are\s+a|we\s+need\s+a|website|web\s+app|application|platform|tool|marketplace|portal|app|"
    r"management\s+system|booking\s+site|software|ऐप|वेबसाइट|वेबसाईट|प्लेटफ़ॉर्म|प्लॅटफॉर्म|"
    r"टूल|मार्केटप्लेस|संकेतस्थळ|वेब\s+अॅप|प्रणाली|सिस्टम)\b",
    re.I | re.UNICODE,
)

_DATE_CUE = re.compile(
    r"(?:\b(?:within|in|by|before)\s+\d+\s*(?:weeks?|months?|days?)\b|"
    r"\b\d+\s*(?:weeks?|months?|days?)\s*(?:mein|में|मैं|आठवड्यांत|आठवड्यात|सप्ताह में)\b|"
    r"\b(?:launch|delivery|deadline|release|ready|first\s+version|first\s+release)\b|"
    r"सप्ताह|आठवड्यांत|आठवड्यात| डिलीवरी|पूर्ण\s+व्हावा|पूरी\s+होनी|weeks?\s+mein)",
    re.I | re.UNICODE,
)
_RELATIVE_DATE = re.compile(r"\b(?:next\s+semester|soon|later|asap|eventually|some\s+day)\b", re.I)

_BUDGET_CUE = re.compile(
    r"(?:बजट|बजेट|budget|₹|\brs\.?\s*\d|\binr\b|\d[\d,]*\s*(?:lakh|lakhs|हजार|करोड़|रुपये|रुपये|rupees))",
    re.I | re.UNICODE,
)
_LANGUAGE_CONSTRAINT = re.compile(
    r"(?:english\s*(?:and|&|aur|_send?)\s*hindi|hindi\s*(?:and|&|aur)\s*english|"
    r"english[- ]only|hindi\s+aur\s+english|हिंदी\s+और\s+अंग्रेज़ी|हिंदी\s+और\s+इंग्लिश)",
    re.I | re.UNICODE,
)
_DELIVERABLE_CUE = re.compile(
    r"\b(?:csv\s+export|export\s+of|export\b|launch\s+page|review\s+page|contact\s+(?:enquiry|inquiry|form)|"
    r"enquiry\s+form|delivery\s+note|page\b|form\b|report\b|document\b|timetable)\b|"
    r"(?:निर्यात|समीक्षा\s*पृष्ठ|अभिप्राय\s*पृष्ठ|संपर्क\s*फॉर्म|पृष्ठ|अहवाल|वेळापत्रक)",
    re.I | re.UNICODE,
)

_QUESTION_CUE = re.compile(
    r"[?？]|^\s*(?:which|what|how|who|whom|when|where|whether|should\s+we|do\s+we|can\s+we|"
    r"कौन\s*सा|क्या|कैसे|कोणता|काय|कसे)\b",
    re.I | re.UNICODE,
)

_CHANGE_CUE = re.compile(
    r"\b(?:instead\s+of|rather\s+than|change[sd]?\s+from|no\s+longer|anymore)\b",
    re.I,
)
# Commercial requests to the recipient ("Please send a quote by Friday") ask
# for a proposal or price; they are not product scope or deliverables.
_COMMERCIAL_REQUEST = re.compile(
    r"\b(?:send|give|provide|share|email|reply\s+with)\s+(?:us\s+|me\s+)?(?:a\s+|your\s+|the\s+)?"
    r"(?:quote|quotation|estimate|proposal|pricing|price\s+list|cost\s+breakdown)\b",
    re.I,
)
_CONDITION_CUE = re.compile(
    r"\b(?:only\s+if|unless|otherwise|provided\s+that|in\s+case\s+the)\b",
    re.I,
)

# Explicit constraints: chosen technology, measurable performance bounds and
# accessibility obligations. These are clauses worth listing as constraints
# rather than treating as generic capabilities.
_TECH_USE_CUE = re.compile(
    r"\b(?:use|uses|using|built\s+(?:with|on|using)|powered\s+by|developed\s+(?:with|in))\s+"
    r"(?:the\s+)?(?:WordPress|WooCommerce|Flutter|React(?:\s+Native)?|Next\.?js|Node\.?js|Django|Laravel|"
    r"Shopify|Magento|Firebase|Supabase|MySQL|PostgreSQL|MongoDB|AWS|Azure|Google\s+Cloud|Figma|"
    r"PHP|Python|Java|Kotlin|Swift)\b",
    re.I | re.UNICODE,
)
_MEASURABLE_PERF_CUE = re.compile(
    r"\b(?:load|loads|loading|respond|responds|response|render|renders|start|starts|open|opens)\b"
    r"[^.!?;\n]{0,40}\b(?:under|within|in|less\s+than|below)\s+\d+(?:\.\d+)?\s*"
    r"(?:seconds?|secs?|ms|milliseconds?|minutes?)\b",
    re.I | re.UNICODE,
)
_ACCESSIBILITY_CUE = re.compile(
    r"\b(?:accessible\s+to\s+(?:screen\s+readers?|keyboard(?:\s+users)?|users?\s+with\s+disabilities?)|"
    r"keyboard[- ]accessible|wcag\s*(?:2\.\d|3\.\d)?|screen[- ]reader\s+compatible|aria\s+labels?)\b",
    re.I | re.UNICODE,
)


def _is_constraint_clause(text: str) -> bool:
    return bool(
        _TECH_USE_CUE.search(text or "")
        or _MEASURABLE_PERF_CUE.search(text or "")
        or _ACCESSIBILITY_CUE.search(text or "")
    )


def _has_predicate(text: str) -> bool:
    return bool(
        _ACTION_CUE.search(text or "")
        or _is_constraint_clause(text or "")
        or _PROJECT_TYPE.search(text or "")
        or _DATE_CUE.search(text or "")
    )

_LEADING_NOISE = re.compile(
    r"^\s*(?:and|अन्य|और|आणि|also|then|the\s+)?\s*(?:users?|students?|teachers?|parents?|buyers?|customers?|"
    r"dispatchers?|drivers?|managers?|visitors?|members?|artisans?|staff|chef|clinic\s+nurse|"
    r"system|platform|app|website|site|dashboard|company|clinic|librarian)?\s*"
    r"(?:can|could|should|must|will|shall|may|need\s+to|are\s+able\s+to|is\s+able\s+to|to)\s+",
    re.I,
)


def _clauses(segment_text: str, start: int) -> list[tuple[int, int, str]]:
    """Split a segment into offset-exact clauses, keeping coordinated predicates."""
    boundaries = [0]
    for m in _SPLIT.finditer(segment_text):
        # Keep "Hindi and English" / "Home, Services, About and Contact" lists intact
        # when the conjunction joins a short noun phrase rather than predicates.
        token = m.group(0).strip().lower()
        if token in {"and", "और", "आणि", "तथा"}:
            left = segment_text[max(0, m.start() - 60) : m.start()]
            right = segment_text[m.end() : m.end() + 60]
            left_verb = _has_predicate(left)
            right_verb = _has_predicate(right)
            if not (left_verb and right_verb):
                continue
        boundaries.append(m.end())
    boundaries.append(len(segment_text))
    out: list[tuple[int, int, str]] = []
    for i in range(len(boundaries) - 1):
        s, e = boundaries[i], boundaries[i + 1]
        raw_piece = segment_text[s:e]
        piece = _CONJUNCTION_HEAD.sub("", _CONJUNCTION_TAIL.sub("", raw_piece.strip(" \t\r\n,;:।.!?-")))
        if not piece:
            continue
        idx = raw_piece.find(piece)
        if idx < 0:
            continue
        offset = s + idx
        end = offset + len(piece)
        if end <= offset:
            continue
        out.append((start + offset, start + end, piece))
    return out


def _classify(clause: str, is_first_clause: bool) -> str:
    low = clause.lower()
    if _RELATIVE_DATE.search(clause):
        return "skip"
    if _BUDGET_CUE.search(clause) and re.search(r"\d", clause):
        return "constraint"
    if _LANGUAGE_CONSTRAINT.search(clause):
        return "constraint"
    if _DATE_CUE.search(clause) and re.search(r"\d", clause):
        return "date"
    if _is_constraint_clause(clause):
        return "constraint"
    if _DELIVERABLE_CUE.search(clause) and re.search(
        r"\b(?:need|we\s+need|chahiye|हवे|हवी|required|deliver|create|provide|एक|needed)\b",
        clause,
        re.I | re.UNICODE,
    ):
        return "deliverable"
    if is_first_clause and _PROJECT_TYPE.search(clause) and not _ACTION_CUE.search(
        clause.replace("is a", "").replace("need", "")
    ):
        return "project_type"
    if is_first_clause and _PROJECT_TYPE.search(clause) and re.search(
        r"\b(?:is\s+a|are\s+a|website|web\s+app|platform|tool|marketplace|portal|ऐप|प्लेटफ़ॉर्म|मार्केटप्लेस)\b",
        clause[:90],
        re.I | re.UNICODE,
    ) and not _ACTION_CUE.search(clause[clause.lower().find("for") + 3 :] if "for" in clause.lower() else ""):
        return "project_type"
    return "feature"


def _statement_for(clause: str, req_type: str) -> str:
    raw = _LEADING_NOISE.sub("", clause).strip(" \t\r\n,;:।.!?-")
    if len(raw) < 3:
        raw = clause.strip(" \t\r\n,;:।.!?-")
    raw = re.sub(r"\s+", " ", raw)
    if req_type == "constraint":
        stripped = re.sub(
            r"^\s*(?:the\s+|our\s+|your\s+)?(?:site|website|web\s+app|web\s+application|app|application|"
            r"platform|system|portal|product|store|shop|it)\s+(?:must|should|will|needs?\s+to|has\s+to)\s+(?:be\s+)?",
            "",
            raw,
            flags=re.I,
        )
        stripped = re.sub(
            r"^\s*(?:must|should|has\s+to|needs?\s+to)\s+(?:be\s+)?", "", stripped, flags=re.I
        )
        if stripped.strip():
            raw = stripped.strip()
    if len(raw) > 140:
        raw = raw[:140].rsplit(" ", 1)[0]
    return raw[0].upper() + raw[1:]


_STOP = frozenset({
    "the", "a", "an", "and", "or", "for", "to", "of", "in", "on", "by", "is", "are", "be",
    "with", "from", "should", "must", "can", "will", "need", "we", "our", "users", "please",
    "that", "this", "it", "as", "at", "each", "all", "any", "have", "has", "their", "they",
})


def _content_words(text: str) -> set[str]:
    return {
        w for w in re.findall(r"[a-z]{3,}|[\u0900-\u097F]{3,}", (text or "").lower())
        if w not in _STOP
    }


def _semantic_duplicate(clause: str, existing: list[dict[str, Any]]) -> bool:
    words = _content_words(clause)
    if not words:
        return False
    low = clause.lower()
    for req in existing:
        if req.get("status") == "missing":
            continue
        eq = (req.get("quote") or "").strip().lower()
        es = (req.get("statement") or "").strip().lower()
        # An existing curated/multilingual quote already inside this clause
        # (or vice versa) means the claim is already represented.
        if len(eq) >= 8 and (eq in low or low in eq):
            return True
        if len(es) >= 12 and es in low:
            return True
        candidate = _content_words(f"{es} {eq}")
        if not candidate:
            continue
        jaccard = len(words & candidate) / len(words | candidate)
        # High overlap means an existing curated/domain rule already states this
        # claim; emitting a second near-identical requirement hurts precision.
        if jaccard >= 0.55:
            return True
    return False


def _overlaps_existing(start: int, end: int, existing: list[tuple[int, int]]) -> bool:
    for s, e in existing:
        inter = min(end, e) - max(start, s)
        if inter <= 0:
            continue
        union = max(end, e) - min(start, s)
        if union > 0 and inter / union >= 0.6:
            return True
    return False


def extract_general_requirements(
    raw_text: str,
    segments: list[dict[str, Any]],
    existing: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Return explicit, evidence-backed requirements not already covered."""
    existing = existing or []
    covered: list[tuple[int, int]] = []
    for req in existing:
        ev = (req.get("evidence") or [{}])[0]
        if isinstance(ev, dict) and ev.get("start") is not None and ev.get("end") is not None:
            covered.append((int(ev["start"]), int(ev["end"])))
        elif req.get("start_char") is not None and req.get("end_char") is not None:
            covered.append((int(req["start_char"]), int(req["end_char"])))

    out: list[dict[str, Any]] = []
    emitted: list[tuple[int, int]] = []
    for seg in segments:
        seg_start = int(seg.get("start", 0))
        seg_text = seg.get("text", "")
        first = True
        for start, end, clause in _clauses(seg_text, seg_start):
            # First clause may be the project-type statement; later clauses are features.
            is_first = first
            first = False
            if len(clause) < 8 or len(clause.split()) > 45:
                continue
            if _VAGUE_ONLY.match(clause) or _NEGATION.search(clause) or _COMMERCIAL_REQUEST.search(clause) or _QUESTION_CUE.search(clause) or _CHANGE_CUE.search(clause) or _CONDITION_CUE.search(clause):
                continue
            if (
                not _ACTION_CUE.search(clause)
                and not _is_constraint_clause(clause)
                and not _PROJECT_TYPE.search(clause)
                and not _DATE_CUE.search(clause)
            ):
                continue
            if _overlaps_existing(start, end, covered) or _overlaps_existing(start, end, emitted):
                continue
            if _semantic_duplicate(clause, existing):
                continue
            req_type = _classify(clause, is_first)
            if req_type == "skip":
                continue
            if raw_text[start:end] != clause:
                # Only exact contiguous source slices are admissible.
                continue
            ev = evidence_engine.make_evidence(raw_text, seg, clause)
            if not evidence_engine.verified(ev):
                continue
            statement = _statement_for(clause, req_type)
            category = {
                "project_type": "project",
                "date": "timeline",
                "constraint": "constraint",
                "deliverable": "deliverable",
            }.get(req_type, "general")
            out.append(
                extractor._requirement(
                    category,
                    statement,
                    req_type,
                    clause,
                    ev,
                    confidence=0.9,
                    status="confirmed",
                )
            )
            emitted.append((start, end))
    return out
