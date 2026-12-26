"""Round 3 Living Scope Ledger: immutable messages, baseline diff, decisions, finalize.

Core guarantees implemented here:

* Every client reply is stored as an immutable ``SourceMessage`` and is never
  overwritten.
* A reply is compared against the **latest approved brief** (the baseline). The
  baseline is never altered while reviewing a change set.
* Each difference is classified as ``added``, ``removed``, ``modified``,
  ``unchanged``, ``resolved``, ``still_unresolved`` or ``conflict`` with exact
  quotes/offsets from both sides and an evidence-based rationale/impact.
* Accepting/rejecting items is recorded with actor, timestamp, reason and
  version references. Rejected proposals stay in history.
* Finalizing creates a new immutable approved ``Brief`` version whose parent is
  the baseline version.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app import models
from app.services import audit_log, brief as brief_service, lexicon, usage_tracking
from app.services.equivalence import concept_for

DECIDABLE = {"added", "removed", "modified", "resolved", "conflict"}
INFORMATIONAL = {"unchanged", "still_unresolved"}
CATEGORY_LABELS = {
    "added": "Added",
    "removed": "Removed",
    "modified": "Modified",
    "unchanged": "Unchanged",
    "resolved": "Resolved",
    "still_unresolved": "Still unresolved",
    "conflict": "Conflict",
}
BUDGET_NOTE = "not estimated — no approved budget or rate card is recorded"
SCHEDULE_NOTE = "not estimated — no delivery baseline or schedule is recorded"


def _uid() -> str:
    return uuid.uuid4().hex


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _loads(raw: str | None, default: Any) -> Any:
    try:
        return json.loads(raw or "") if raw else default
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Immutable messages
# ---------------------------------------------------------------------------


def message_dict(msg: models.SourceMessage) -> dict[str, Any]:
    return {
        "id": msg.id,
        "request_id": msg.request_id,
        "project_id": msg.project_id,
        "sequence": msg.sequence,
        "kind": msg.kind,
        "body": msg.body,
        "author_label": msg.author_label,
        "created_by": msg.created_by,
        "created_at": msg.created_at,
        "immutable": True,
    }


def ensure_initial_message(db: Session, request: models.Request) -> models.SourceMessage:
    """Store the original request as message #1 (idempotent)."""
    existing = (
        db.query(models.SourceMessage)
        .filter(models.SourceMessage.request_id == request.id, models.SourceMessage.kind == "initial_request")
        .first()
    )
    if existing is not None:
        return existing
    project = db.query(models.Project).filter(models.Project.request_id == request.id).first()
    msg = models.SourceMessage(
        id=_uid(),
        workspace_id=request.workspace_id,
        project_id=project.id if project is not None else None,
        request_id=request.id,
        sequence=1,
        kind="initial_request",
        body=request.original_text,
        author_label=(request.client_name or "Client")[:120],
        created_by=request.created_by,
        created_at=request.created_at or _now(),
    )
    db.add(msg)
    db.flush()
    return msg


def list_messages(db: Session, request_id: str) -> list[dict[str, Any]]:
    rows = (
        db.query(models.SourceMessage)
        .filter(models.SourceMessage.request_id == request_id)
        .order_by(models.SourceMessage.sequence.asc(), models.SourceMessage.created_at.asc())
        .all()
    )
    return [message_dict(m) for m in rows]


def add_reply_message(
    db: Session, request: models.Request, body: str, author_label: str, ctx: Any
) -> models.SourceMessage:
    body = (body or "").strip()
    if not body:
        raise HTTPException(status_code=422, detail="The client reply cannot be empty")
    ensure_initial_message(db, request)
    project = db.query(models.Project).filter(models.Project.request_id == request.id).first()
    last = (
        db.query(models.SourceMessage)
        .filter(models.SourceMessage.request_id == request.id)
        .order_by(models.SourceMessage.sequence.desc())
        .first()
    )
    msg = models.SourceMessage(
        id=_uid(),
        workspace_id=request.workspace_id,
        project_id=project.id if project is not None else None,
        request_id=request.id,
        sequence=(last.sequence if last else 0) + 1,
        kind="client_reply",
        body=body,
        author_label=(author_label or "Client")[:120],
        created_by=getattr(ctx, "user_id", None),
        created_at=_now(),
    )
    db.add(msg)
    db.flush()
    return msg


# ---------------------------------------------------------------------------
# Baseline + reply analysis
# ---------------------------------------------------------------------------


def latest_approved_brief(db: Session, request_id: str) -> models.Brief | None:
    return (
        db.query(models.Brief)
        .filter(models.Brief.request_id == request_id, models.Brief.approved.is_(True))
        .order_by(models.Brief.version.desc())
        .first()
    )


def _latest_analysis(db: Session, request_id: str) -> models.Analysis | None:
    return (
        db.query(models.Analysis)
        .filter(models.Analysis.request_id == request_id)
        .order_by(models.Analysis.created_at.desc())
        .first()
    )


def _snapshot(baseline: models.Brief, analysis_payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "brief_id": baseline.id,
        "version": baseline.version,
        "approved_by": baseline.approved_by,
        "approved_at": baseline.approved_at,
        "requirements": analysis_payload.get("requirements", []),
        "questions": analysis_payload.get("questions", []),
        "radar": analysis_payload.get("radar", {}),
    }


# ---------------------------------------------------------------------------
# Removal detection
# ---------------------------------------------------------------------------

_EN_REMOVAL = re.compile(
    r"\b(?:remove|removing|drop|delete|omit|exclude|eliminate|get\s+rid\s+of|take\s+out|"
    r"no\s+longer\s+need|don'?t\s+need|do\s+not\s+need|won'?t\s+need|not\s+needed|is\s+not\s+needed|"
    r"are\s+not\s+needed|nahi\s+chahiye|nahin\s+chahiye|hata\s+do|hata\s+dein|hata\s+den|hatao|hata\s+de|nako|kadha|kadhun\s+taka)\b",
    re.I,
)
_DEV_REMOVAL = re.compile(
    r"(?:हटा\s*(?:दें|दो|दीजिए|एं|ए|ना)?|हटाओ|हटाएं|हटाना|हटवा|हटवणे|काढून\s*टाका?|काढा|काढू\s*नका|नको|"
    r"नहीं\s*चाहिए|नहीं\s*चाहिये|नहीं\s*चाहीए|की\s*जरूरत\s*नहीं|की\s*आवश्यकता\s*नहीं|गरज\s*नाही)"
)
_CLAUSE_SPLIT = re.compile(r"[.;!?\n।]+")
_TARGET_TRIM = re.compile(
    r"^(?:the|a|an|our|any|all|feature|features|for|of|that|this)\s+"
    r"|\s+(?:(?:feature|features|functionality|option|support|capability)\s+)?"
    r"(?:anymore|any\s+more|now|please|"
    r"(?:from|out\s+of|in)\s+(?:the\s+)?(?:first\s+release|first\s+version|initial\s+release|initial\s+version|"
    r"mvp|launch|scope|brief|(?:website|app|application|platform|system|product)))"
    r"|\s+(?:feature|features|functionality|option|support|capability)\s*$",
    re.I,
)
_GENERIC_REMOVE_TOKENS = {"page", "pages", "section", "feature", "features", "option", "system", "website", "app", "part", "module"}


def _clean_target(value: str) -> str:
    target = (value or "").strip(" ,:-–—")
    previous = None
    while target and target != previous:
        previous = target
        target = _TARGET_TRIM.sub("", target).strip(" ,:-–—")
    return target


def _find_removals(text: str) -> list[dict[str, Any]]:
    """Return removal intents: target phrase, target offset, clause span.

    English is VO ("remove order tracking") and Hindi/Marathi is OV
    ("ऑर्डर ट्रैकिंग हटा दें"), so the target is taken before the cue for Indic
    removal verbs and after the cue for English ones.
    """
    removals: list[dict[str, Any]] = []
    cursor = 0
    for clause_match in _CLAUSE_SPLIT.finditer(text):
        _scan_clause(text, cursor, clause_match.start(), removals)
        cursor = clause_match.end()
    if cursor < len(text):
        _scan_clause(text, cursor, len(text), removals)
    return removals


_TARGET_SPLIT = re.compile(r"\s+(?:and|&|plus|as\s+well\s+as|aur|और|आणि|तसेच)\s+", re.I)


def _record_targets(
    text: str,
    region: str,
    region_start: int,
    clause_start: int,
    clause_end: int,
    cue: str,
    removals: list[dict[str, Any]],
) -> None:
    """Record one removal per coordinated target with exact character offsets.

    "Remove guest checkout and order tracking" yields two removals. Each target
    is located in the original clause so leading words trimmed by
    ``_clean_target`` ("the", "our") never shift the offsets.
    """
    pieces: list[tuple[int, str]] = []
    cursor = 0
    for split in _TARGET_SPLIT.finditer(region):
        pieces.append((cursor, region[cursor: split.start()]))
        cursor = split.end()
    pieces.append((cursor, region[cursor:]))
    for rel_start, piece in pieces:
        target = _clean_target(piece)
        if not target:
            continue
        found = region.find(target, rel_start)
        if found < 0:
            found = region.find(target)
        if found < 0:
            continue
        t_start = region_start + found
        if text[t_start: t_start + len(target)] != target:
            continue
        removals.append(
            {
                "target": target,
                "target_start": t_start,
                "target_end": t_start + len(target),
                "clause_start": clause_start,
                "clause_end": clause_end,
                "cue": cue,
            }
        )


def _scan_clause(text: str, start: int, end: int, removals: list[dict[str, Any]]) -> None:
    clause = text[start:end]
    if not clause.strip():
        return
    dev = _DEV_REMOVAL.search(clause)
    if dev is not None:
        before = clause[: dev.start()]
        after = clause[dev.end():]
        has_dev_before = bool(re.search(r"[\u0900-\u097F]", before))
        if has_dev_before and before.strip():
            _record_targets(text, before, start, start, end, dev.group(0), removals)
        else:
            _record_targets(text, after, start + dev.end(), start, end, dev.group(0), removals)
        if removals and removals[-1]["clause_start"] == start:
            return
    en = _EN_REMOVAL.search(clause)
    if en is None:
        return
    after = clause[en.end():]
    # Hinglish/romanised Hindi is OV as well ("order tracking hata do").
    cue = en.group(0).lower()
    romanized = bool(re.search(r"(?:hata|nahi|nahin|nako|kadha)", cue))
    if romanized and _EN_REMOVAL.search(clause[en.end():]) is None:
        before = clause[: en.start()]
        if before.strip():
            _record_targets(text, before, start, start, end, en.group(0), removals)
            if removals and removals[-1]["clause_start"] == start:
                return
    _record_targets(text, after, start + en.end(), start, end, en.group(0), removals)


# ---------------------------------------------------------------------------
# Implicit change intents (replies that do not name a known feature pattern)
# ---------------------------------------------------------------------------

_ADD_CUE = re.compile(
    r"^\s*(?:(?:for|in)\s+(?:the\s+)?(?:first\s+release|initial\s+release|first\s+version|mvp)\s*,?\s*)?"
    r"(?:please\s+|also\s+|and\s+|then\s+)*(?:add|include|introduce)\b\s*(?P<target>.+)$",
    re.I,
)
_ADD_NEED = re.compile(
    r"^\s*(?:we\s+(?:also\s+)?(?:need|want|would\s+like)|also\s+need)\b\s*(?P<target>.+)$", re.I
)
_ADD_LEAD = re.compile(
    r"^(?:(?:a|an|the|some|new|additional)\s+)?(?:way|ability|option|feature)\s+(?:for|to)\s+"
    r"|^(?:a|an|the|some|new|additional)\s+",
    re.I,
)
_ADD_TAIL = re.compile(
    r"\s+(?:feature|features|functionality|to\s+the\s+(?:app|website|platform|system)|"
    r"in\s+the\s+(?:app|website|platform|system)|in\s+the\s+first\s+release|for\s+the\s+first\s+release)$",
    re.I,
)
_CHANGE_FROM_TO = re.compile(
    r"\b(?:change|switch|update|convert|move)\s+(?P<subject>.+?)\s+from\s+(?P<old>.+?)\s+to\s+(?P<new>.+?)\s*$",
    re.I,
)
_CHANGE_TO = re.compile(
    r"\b(?:change|switch|update|convert|move|set)\s+(?P<subject>.+?)\s+to\s+(?P<new>.+?)\s*$",
    re.I,
)
_CHANGE_INSTEAD = re.compile(
    r"^(?P<subject>.+?)\s+(?:should|must|will|needs?\s+to)\s+(?:be|become|change\s+to)\s+"
    r"(?P<new>.+?)\s+instead\s+of\s+(?P<old>.+?)\s*$",
    re.I,
)
_PERIOD_WORDS = {"daily", "weekly", "monthly", "yearly", "annual", "annually", "quarterly"}
_KEEP_CUE = re.compile(
    r"\b(?:keep|retain|retaining|still\s+need|still\s+want|must\s+stay|should\s+stay|should\s+remain|"
    r"must\s+remain|do\s+not\s+remove|don'?t\s+remove)\b",
    re.I,
)


def _clause_spans(text: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    cursor = 0
    matches = list(_CLAUSE_SPLIT.finditer(text)) + [None]
    for match in matches:
        end = match.start() if match is not None else len(text)
        raw = text[cursor:end]
        stripped = raw.strip()
        if stripped:
            lead = len(raw) - len(raw.lstrip())
            start = cursor + lead
            spans.append((start, start + len(stripped), text[start : start + len(stripped)]))
        if match is not None:
            cursor = match.end()
    return spans


def _overlaps(start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    return any(start < other_end and end > other_start for other_start, other_end in spans)


def _trim_span(text: str, start: int, end: int) -> tuple[int, int, str]:
    while start < end and text[start] in " \t\r\n,;:-–—":
        start += 1
    while end > start and text[end - 1] in " \t\r\n,;:-–—.!?":
        end -= 1
    return start, end, text[start:end]


def _find_keep_mention(
    text: str,
    target: str,
    removal_start: int,
    clause_start: int = 0,
    clause_end: int | None = None,
) -> dict[str, Any] | None:
    """Return a retention quote for *target* when the same clause also keeps it.

    Only the clause that contains the removal is inspected: "Keep monthly
    budgets. Remove savings goals." is two intents, not a contradiction.
    """
    if not target:
        return None
    end = len(text) if clause_end is None else clause_end
    region = text[clause_start:end]
    pattern = re.compile(
        rf"(?:keep|retain|retaining|still\s+need|still\s+want|must\s+stay|should\s+stay|"
        rf"should\s+remain|must\s+remain|continue|don'?t\s+remove)\b[^.;!?\n]*?{re.escape(target)}",
        re.I,
    )
    for match in pattern.finditer(region):
        abs_start = clause_start + match.start()
        abs_end = clause_start + match.end()
        if abs_start <= removal_start < abs_end:
            continue
        start, finish, quote = _trim_span(text, abs_start, abs_end)
        if quote:
            return {
                "side": "reply",
                "quote": quote,
                "start_char": start,
                "end_char": finish,
                "statement": f"Retention requested: {target}",
            }
    return None


def _keep_clauses(text: str) -> list[tuple[int, int, str]]:
    return [(start, end, clause) for start, end, clause in _clause_spans(text) if _KEEP_CUE.search(clause)]


def _match_keep_clause_baseline(
    reply_req: dict[str, Any], reply_text: str, candidates: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """A requirement extracted from an explicit "Keep X" clause belongs to X."""
    start = reply_req.get("start_char", -1)
    if not isinstance(start, int) or start < 0:
        return None
    if not any(c_start <= start < c_end for c_start, c_end, _clause in _keep_clauses(reply_text)):
        return None
    reply_tokens = _req_tokens(reply_req)
    best: tuple[float, int, dict[str, Any]] | None = None
    for base in candidates:
        base_tokens = _req_tokens(base)
        shared = reply_tokens & base_tokens
        if not shared:
            continue
        score = len(shared) / max(1, len(reply_tokens))
        if score < 0.5:
            continue
        candidate = (score, len(shared), base)
        if best is None or candidate[:2] > best[:2]:
            best = candidate
    return best[2] if best else None


def _keep_evidence_for_baseline(reply_text: str, base: dict[str, Any]) -> dict[str, Any] | None:
    """Find an exact "Keep ..." quote in the reply that names a baseline item."""
    base_tokens = _req_tokens(base) - {"application", "platform", "system", "feature", "features"}
    if not base_tokens:
        return None
    for c_start, c_end, clause in _keep_clauses(reply_text):
        clause_tokens = set(lexicon.tokens(clause))
        shared = base_tokens & clause_tokens
        if len(shared) / max(1, len(base_tokens)) < 0.6:
            continue
        return {
            "side": "reply",
            "quote": clause,
            "start_char": c_start,
            "end_char": c_end,
            "statement": f"Retention requested: {base.get('statement', '')}",
        }
    return None


def _implicit_added_items(
    reply_text: str,
    reply_reqs: list[dict[str, Any]],
    baseline_scope: list[dict[str, Any]],
    removals: list[dict[str, Any]],
    modified_spans: list[tuple[int, int]],
    used_baseline_ids: set[str],
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Add-intent clauses that the generic extractor did not recognize.

    Replies such as "Please add family expense sharing." contain a clear,
    evidence-backed change even when the feature name is not in the extractor
    lexicon. Only clauses with an explicit add cue qualify, the exact reply
    phrase is preserved with offsets, and items already covered by extracted
    requirements or the approved baseline are skipped.
    """
    extracted_spans = [
        (int(r.get("start_char", -1)), int(r.get("end_char", -1)))
        for r in reply_reqs
        if r.get("type") != "project_type"
        and isinstance(r.get("start_char"), int)
        and r.get("start_char", -1) >= 0
    ]
    covered_tokens: set[str] = set()
    for req in reply_reqs:
        if req.get("type") == "project_type":
            continue
        covered_tokens |= _req_tokens(req)
    removal_tokens = [set(lexicon.tokens(r["target"])) for r in removals]
    results: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for clause_start, clause_end, clause in _clause_spans(reply_text):
        if _overlaps(clause_start, clause_end, modified_spans):
            continue
        if _overlaps(clause_start, clause_end, extracted_spans):
            continue
        match = _ADD_CUE.match(clause) or _ADD_NEED.match(clause)
        if match is None:
            continue
        raw_target = match.group("target").strip(" .,;:!?")
        # "Please add X and remove Y": the added target ends before the removal clause.
        split_removal = re.search(
            r"\s+(?:and\s+|,\s*)?(?:remove|drop|delete|omit|exclude|no\s+longer\s+need|don'?t\s+need)\b",
            raw_target,
            re.I,
        )
        if split_removal is not None:
            raw_target = raw_target[: split_removal.start()].strip(" .,;:!?")
        base_offset = clause_start + match.start("target")
        # Trim leading determiners while keeping the original character offsets.
        lead_trim = 0
        while True:
            lead = _ADD_LEAD.match(raw_target)
            if not lead:
                break
            lead_trim += lead.end()
            raw_target = raw_target[lead.end():]
        tail = _ADD_TAIL.search(raw_target)
        if tail:
            raw_target = raw_target[: tail.start()]
        raw_target = raw_target.strip(" .,;:!?")
        if not raw_target:
            continue
        cursor = 0
        for split in list(_TARGET_SPLIT.finditer(raw_target)) + [None]:
            piece_raw = raw_target[cursor : split.start()] if split else raw_target[cursor:]
            piece_abs = base_offset + lead_trim + cursor
            cursor = split.end() if split else len(raw_target)
            piece = piece_raw.strip(" .,;:!?")
            if not piece:
                continue
            lead_piece = len(piece_raw) - len(piece_raw.lstrip())
            start = piece_abs + lead_piece
            end = start + len(piece)
            if reply_text[start:end] != piece:
                found = reply_text.find(piece, max(0, start - 2))
                if found < 0:
                    continue
                start, end = found, found + len(piece)
            tokens = set(lexicon.tokens(piece))
            if not tokens or tokens <= covered_tokens:
                continue
            if any(rt and len(tokens & rt) / len(tokens) >= 0.8 for rt in removal_tokens):
                continue
            if any(tokens <= _req_tokens(base) for base in baseline_scope):
                continue
            best_overlap = 0.0
            for base in baseline_scope:
                base_tokens = _req_tokens(base)
                if base_tokens:
                    best_overlap = max(best_overlap, len(tokens & base_tokens) / len(tokens))
            if best_overlap >= 0.7:
                continue
            statement = piece[0].upper() + piece[1:]
            # "two family members to share selected household expenses" is a
            # capability statement, not a noun phrase: keep it readable.
            who = re.match(
                r"^(?P<who>(?:two|three|several|multiple|family|team|group)?\s*[a-z][a-z \-]{1,48}?)\s+to\s+(?P<verb>[a-z].+)$",
                piece,
            )
            if who is not None and 1 <= len(who.group("who").split()) <= 4:
                statement = f"{who.group('who')[0].upper() + who.group('who')[1:]} can {who.group('verb')}"
            proposed = {
                "id": f"req_{uuid.uuid4().hex[:10]}",
                "statement": statement,
                "type": "feature",
                "category": "scope_change",
                "status": "confirmed",
                "quote": piece,
                "start_char": start,
                "end_char": end,
                "confidence": 0.82,
                "evidence_status": "evidence_backed",
                "semantic_support": "supported",
                "reason": "Stated in the client reply as a new requested capability.",
            }
            item = _base_item("added", "scope")
            _fill_proposed(item, proposed)
            item["evidence"] = _evidence_pair(None, proposed)
            item["rationale"], item["confidence"] = _category_rationale_confidence("added", None, proposed)
            item["impact"] = _impact("added", "scope", None, proposed)
            results.append((item, proposed))
    return results


def _implicit_modified_items(
    reply_text: str,
    reply_reqs: list[dict[str, Any]],
    baseline_scope: list[dict[str, Any]],
    removals: list[dict[str, Any]],
    used_baseline_ids: set[str],
) -> list[tuple[dict[str, Any], dict[str, Any], tuple[int, int]]]:
    """Value changes ("monthly to weekly", "weekly instead of monthly") that
    the analyzer did not turn into a requirement of their own."""
    removal_spans = [(r["clause_start"], r["clause_end"]) for r in removals]
    extracted_spans = [
        (int(r.get("start_char", -1)), int(r.get("end_char", -1)))
        for r in reply_reqs
        if r.get("type") != "project_type"
        and isinstance(r.get("start_char"), int)
        and r.get("start_char", -1) >= 0
    ]
    results: list[tuple[dict[str, Any], dict[str, Any], tuple[int, int]]] = []
    for clause_start, clause_end, clause in _clause_spans(reply_text):
        if _overlaps(clause_start, clause_end, removal_spans):
            continue
        if _overlaps(clause_start, clause_end, extracted_spans):
            continue
        change = _CHANGE_FROM_TO.search(clause)
        if change is not None:
            subject = change.group("subject")
            old_value = change.group("old").strip(" ,.;:!?")
            new_value = change.group("new").strip(" ,.;:!?")
        else:
            change = _CHANGE_INSTEAD.search(clause) or _CHANGE_TO.search(clause)
            if change is None:
                continue
            subject = change.group("subject")
            new_value = change.group("new").strip(" ,.;:!?")
            old_value = (change.groupdict().get("old") or "").strip(" ,.;:!?")
        new_value = re.sub(r"^(?:a|an|the)\s+", "", new_value, flags=re.I).strip()
        if not new_value:
            continue
        subject_tokens = set(lexicon.tokens(subject)) - _PERIOD_WORDS
        if not subject_tokens:
            continue
        best: tuple[float, int, dict[str, Any]] | None = None
        for base in baseline_scope:
            if base.get("id") in used_baseline_ids:
                continue
            base_tokens = _req_tokens(base)
            overlap = subject_tokens & base_tokens
            if not overlap:
                continue
            score = len(overlap) / max(1, len(subject_tokens))
            if score < 0.4:
                continue
            candidate = (score, len(overlap), base)
            if best is None or candidate[:2] > best[:2]:
                best = candidate
        if best is None:
            continue
        base = best[2]
        base_statement = base.get("statement") or ""
        old_word = old_value
        if not old_word:
            old_word = next(
                (word for word in re.findall(r"[a-z]+", subject.lower()) if word in _PERIOD_WORDS),
                "",
            )
        if not old_word:
            old_word = next(
                (word for word in re.findall(r"[a-z]+", base_statement.lower()) if word in _PERIOD_WORDS),
                "",
            )
        proposed_statement = base_statement
        if old_word and re.search(rf"\b{re.escape(old_word)}\b", base_statement, re.I):
            replacement = new_value
            period_new = next(
                (word for word in re.findall(r"[a-z]+", new_value.lower()) if word in _PERIOD_WORDS),
                "",
            )
            if old_word.lower() in _PERIOD_WORDS and period_new:
                replacement = period_new
            proposed_statement = re.sub(
                rf"\b{re.escape(old_word)}\b", replacement, base_statement, count=1, flags=re.I
            )
        elif old_word:
            proposed_statement = f"{base_statement} → {new_value}"
        else:
            proposed_statement = f"{base_statement} → {new_value}"
        quote_start, quote_end = _trim_span(
            reply_text, clause_start + change.start(), clause_start + change.end()
        )[:2]
        quote_start, quote_end, quote = _trim_span(reply_text, quote_start, quote_end)
        if not quote:
            continue
        proposed = {
            "id": f"req_{uuid.uuid4().hex[:10]}",
            "statement": proposed_statement,
            "type": base.get("type") or "feature",
            "category": base.get("category") or "scope_change",
            "status": "confirmed",
            "quote": quote,
            "start_char": quote_start,
            "end_char": quote_end,
            "confidence": 0.85,
            "evidence_status": "evidence_backed",
            "semantic_support": "supported",
            "reason": f"The reply changes the approved value “{old_word or 'value'}” to “{new_value}”.",
        }
        item = _base_item("modified", "scope")
        _fill_baseline(item, base)
        _fill_proposed(item, proposed)
        item["evidence"] = _evidence_pair(base, proposed)
        item["rationale"], item["confidence"] = _category_rationale_confidence("modified", base, proposed)
        item["impact"] = _impact("modified", "scope", base, proposed)
        item["impact"]["changed_value_kinds"] = ["period" if (old_word.lower() in _PERIOD_WORDS or new_value.lower() in _PERIOD_WORDS) else "value"]
        item["impact"]["previous_value"] = old_word
        item["impact"]["proposed_value"] = new_value
        used_baseline_ids.add(base.get("id", ""))
        results.append((item, proposed, (clause_start, clause_end)))
    return results


# ---------------------------------------------------------------------------
# Value signatures (explicit values only — never invented)
# ---------------------------------------------------------------------------


def _durations(text: str) -> list[str]:
    canonical = lexicon.canonicalize(text).lower()
    values: list[str] = []
    for number, unit in re.findall(r"(\d+)\s*(day|week|month)s?\b", canonical):
        multiplier = {"day": 1, "week": 7, "month": 30}[unit]
        values.append(f"{int(number) * multiplier} days")
    return sorted(set(values))


def _money(text: str) -> list[str]:
    canonical = lexicon.normalize_digits(text).lower()
    found = re.findall(
        r"(?:₹|rs\.?|inr|\$|€|£)\s*\d[\d,]*(?:\.\d+)?\s*(?:lakhs?|crores?|k|thousand)?|"
        r"\b\d[\d,]*(?:\.\d+)?\s*(?:lakhs?|crores?|k|thousand)\b",
        canonical,
    )
    return sorted({re.sub(r"\s+", " ", item.strip()) for item in found})


def _providers(text: str) -> list[str]:
    canonical = lexicon.canonicalize(text).lower()
    found = []
    for name in ("razorpay", "stripe", "paypal", "phonepe", "paytm", "payu", "cashfree", "instamojo"):
        if re.search(rf"\b{name}\b", canonical):
            found.append(name)
    return sorted(set(found))


def _page_counts(text: str) -> list[str]:
    canonical = lexicon.canonicalize(text).lower()
    return sorted(set(re.findall(r"\b(\d+)\s+pages?\b", canonical)))


_MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)
_MONTH_NUMBERS = {name: index for index, name in enumerate(_MONTHS, start=1)}


def _dates(text: str) -> list[str]:
    """Normalized calendar dates (month/day, with year when stated).

    Both "15 June" and "June 15, 2027" normalize to the same value; a missing
    year is kept distinct only by month/day so an explicit launch-date change
    such as "15 June" -> "1 July" is a real modified value.
    """
    canonical = lexicon.canonicalize(lexicon.normalize_digits(text or "")).lower()
    values: set[str] = set()
    month_re = "|".join(_MONTHS)
    for match in re.finditer(rf"\b(\d{{1,2}})\s+({month_re})(?:\s+(\d{{4}}))?\b", canonical):
        day = int(match.group(1))
        month = _MONTH_NUMBERS[match.group(2)]
        if 1 <= day <= 31:
            year = match.group(3)
            values.add(f"{year}-{month:02d}-{day:02d}" if year else f"{month:02d}-{day:02d}")
    for match in re.finditer(rf"\b({month_re})\s+(\d{{1,2}})(?:,?\s+(\d{{4}}))?\b", canonical):
        day = int(match.group(2))
        month = _MONTH_NUMBERS[match.group(1)]
        if 1 <= day <= 31:
            year = match.group(3)
            values.add(f"{year}-{month:02d}-{day:02d}" if year else f"{month:02d}-{day:02d}")
    for match in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", canonical):
        year, month, day = map(int, match.groups())
        if 1 <= month <= 12 and 1 <= day <= 31:
            values.add(f"{year:04d}-{month:02d}-{day:02d}")
    return sorted(values)


def _signatures(text: str, category: str = "", req_type: str = "") -> dict[str, list[str]]:
    return {
        "durations": _durations(text),
        "money": _money(text),
        "providers": _providers(text),
        "page_counts": _page_counts(text),
        "dates": _dates(text),
    }


def _signature_diff(base: dict[str, list[str]], reply: dict[str, list[str]]) -> list[str]:
    changes: list[str] = []
    for key in ("durations", "money", "providers", "page_counts", "dates"):
        if base[key] != reply[key]:
            changes.append(key)
    return changes


# ---------------------------------------------------------------------------
# Diff / classification
# ---------------------------------------------------------------------------


def _is_generic_concept(concept: str) -> bool:
    return ":" in concept


def _req_tokens(req: dict[str, Any]) -> set[str]:
    text = f"{req.get('statement', '')} {req.get('quote') or ''}"
    return set(lexicon.tokens(text))


def _overlap(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _missing_topic_tokens(req: dict[str, Any]) -> set[str]:
    text = req.get("statement", "") or ""
    tokens = set(lexicon.tokens(text)) - {
        "which", "what", "who", "should", "used", "use", "required", "need", "needed", "must",
        "will", "would", "have", "does", "there", "their", "this", "that", "with",
        "first", "release", "initial", "version", "mvp", "later", "option", "options", "feature", "features",
    }
    return tokens


def _evidence_pair(baseline_req: dict[str, Any] | None, reply_req: dict[str, Any] | None) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    if baseline_req is not None:
        evidence.append(
            {
                "side": "baseline",
                "quote": baseline_req.get("quote"),
                "start_char": baseline_req.get("start_char", -1),
                "end_char": baseline_req.get("end_char", -1),
                "statement": baseline_req.get("statement"),
                "requirement_id": baseline_req.get("id"),
                # Requirements accepted from an earlier reply keep offsets into
                # that reply, so identify the source message explicitly.
                "message_id": baseline_req.get("source_message_id") or "",
            }
        )
    if reply_req is not None:
        evidence.append(
            {
                "side": "reply",
                "quote": reply_req.get("quote"),
                "start_char": reply_req.get("start_char", -1),
                "end_char": reply_req.get("end_char", -1),
                "statement": reply_req.get("statement"),
                "requirement_id": reply_req.get("id"),
            }
        )
    return evidence


def _impact(category: str, area: str, baseline_req: dict[str, Any] | None, reply_req: dict[str, Any] | None) -> dict[str, Any]:
    """Evidence-based impact only. No budget or timeline is ever invented."""
    impact: dict[str, Any] = {
        "classified_as": category,
        "area": area,
        "budget_impact": BUDGET_NOTE,
        "schedule_impact": SCHEDULE_NOTE,
        "basis": "Computed from the approved baseline requirement and the client's reply only.",
    }
    if category == "added":
        impact["scope_effect"] = "adds new requirement to the approved scope"
        impact["requirement_type"] = (reply_req or {}).get("type", "")
        impact["category"] = (reply_req or {}).get("category", "")
    elif category == "removed":
        impact["scope_effect"] = "removes an approved requirement from scope"
        impact["requirement_type"] = (baseline_req or {}).get("type", "")
        impact["category"] = (baseline_req or {}).get("category", "")
    elif category == "modified":
        impact["scope_effect"] = "changes an approved requirement"
        impact["requirement_type"] = (reply_req or baseline_req or {}).get("type", "")
        impact["category"] = (reply_req or baseline_req or {}).get("category", "")
    elif category == "resolved":
        impact["scope_effect"] = "answers an open decision recorded in the approved baseline"
        impact["requirement_type"] = (reply_req or {}).get("type", "")
        impact["category"] = (reply_req or {}).get("category", "")
    elif category == "still_unresolved":
        impact["scope_effect"] = "open decision remains unresolved; no scope change"
    elif category == "conflict":
        impact["scope_effect"] = "reply conflicts with the approved baseline or asks to remove something not in the baseline"
    else:
        impact["scope_effect"] = "no change to the approved baseline"
    reply_durations = _durations((reply_req or {}).get("quote") or (reply_req or {}).get("statement") or "")
    if reply_durations:
        impact["schedule_impact"] = (
            "no baseline delivery date is recorded to compare against; the reply states "
            + ", ".join(reply_durations[:3])
        )
    reply_money = _money((reply_req or {}).get("quote") or (reply_req or {}).get("statement") or "")
    if reply_money:
        impact["budget_impact"] = (
            "no approved budget is recorded to compare against; the reply states " + ", ".join(reply_money[:3])
        )
    return impact


def _base_item(category: str, area: str) -> dict[str, Any]:
    return {
        "id": "",
        "category": category,
        "area": area,
        "baseline_requirement_id": "",
        "baseline_statement": "",
        "baseline_status": "",
        "baseline_type": "",
        "baseline_quote": "",
        "baseline_start_char": -1,
        "baseline_end_char": -1,
        "proposed_statement": "",
        "proposed_type": "",
        "proposed_status": "",
        "proposed_quote": "",
        "proposed_start_char": -1,
        "proposed_end_char": -1,
        "rationale": "",
        "impact": {},
        "evidence": [],
        "confidence": 0.0,
        "decision": "pending",
        "baseline": None,
        "proposed": None,
    }


def _fill_baseline(item: dict[str, Any], req: dict[str, Any]) -> None:
    item["baseline_requirement_id"] = req.get("id", "")
    item["baseline_statement"] = req.get("statement", "")
    item["baseline_status"] = req.get("status", "")
    item["baseline_type"] = req.get("type", "")
    item["baseline_quote"] = req.get("quote") or ""
    item["baseline_start_char"] = req.get("start_char", -1)
    item["baseline_end_char"] = req.get("end_char", -1)
    item["baseline"] = req


def _fill_proposed(item: dict[str, Any], req: dict[str, Any]) -> None:
    item["proposed_statement"] = req.get("statement", "")
    item["proposed_type"] = req.get("type", "")
    item["proposed_status"] = req.get("status", "")
    item["proposed_quote"] = req.get("quote") or ""
    item["proposed_start_char"] = req.get("start_char", -1)
    item["proposed_end_char"] = req.get("end_char", -1)
    item["proposed"] = req


def _match_baseline_scope(reply_req: dict[str, Any], candidates: list[dict[str, Any]]) -> dict[str, Any] | None:
    concept = concept_for(reply_req)
    reply_tokens = _req_tokens(reply_req)
    best: tuple[float, dict[str, Any]] | None = None
    for base in candidates:
        base_concept = concept_for(base)
        base_tokens = _req_tokens(base)
        score = 0.0
        if not _is_generic_concept(concept) and concept == base_concept:
            score = 1.0
        elif not _is_generic_concept(base_concept) and concept == base_concept:
            score = 1.0
        elif concept == base_concept and not _is_generic_concept(concept):
            score = 1.0
        else:
            jaccard = _overlap(reply_tokens, base_tokens)
            if jaccard >= 0.5:
                score = 0.5 + jaccard / 2
            elif reply_req.get("category") and reply_req.get("category") == base.get("category"):
                containment = len(reply_tokens & base_tokens) / max(1, len(reply_tokens))
                if containment >= 0.75:
                    score = 0.45 + containment / 4
        if score > 0 and (best is None or score > best[0]):
            best = (score, base)
    return best[1] if best else None


def _match_open_decision(reply_req: dict[str, Any], missing: list[dict[str, Any]]) -> dict[str, Any] | None:
    concept = concept_for(reply_req)
    reply_tokens = _req_tokens(reply_req)
    reply_topic = set(lexicon.tokens(reply_req.get("statement", "")))
    for base in missing:
        base_concept = concept_for(base)
        if not _is_generic_concept(concept) and concept == base_concept:
            return base
        topic = _missing_topic_tokens(base)
        if reply_topic and topic:
            intersection = reply_topic & topic
            if len(reply_topic & topic) / max(1, len(reply_topic)) >= 0.6 and len(intersection) >= 2:
                return base
            if concept.split(":")[-1] and set(concept.split(":")[-1].split("_")) & topic and len(intersection) >= 2:
                return base
    return None


def _topic_mentioned(base: dict[str, Any], reply_text: str, reply_reqs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Find evidence that the reply touched an open decision's topic."""
    topic = _missing_topic_tokens(base)
    if not topic:
        return None
    for req in reply_reqs:
        # A missing decision generated by the analyzer for the reply has no
        # quote and does not "mention" the baseline open decision at all.
        if req.get("status") not in {"confirmed", "unclear"}:
            continue
        if not (req.get("quote") or "").strip():
            continue
        tokens = _req_tokens(req)
        if len(topic & tokens) / max(1, len(topic)) >= 0.5:
            return req
    canonical = lexicon.canonicalize(reply_text).lower()
    hit = 0
    for token in topic:
        if len(token) > 2 and re.search(rf"\b{re.escape(token)}\w*", canonical):
            hit += 1
    if hit and hit / len(topic) >= 0.5:
        # Quote the exact reply segment that mentions the most topic tokens
        # (not merely the first segment sharing one incidental word).
        best_segment = ""
        best_hits = 0
        change_command = re.compile(
            r"\b(?:move|change|shift|update|set)\s+(?:the\s+)?(?:launch|delivery|release|go[- ]live|deadline|timeline|target)\b"
            r"[^.!?;\n]{0,40}\bto\b",
            re.I,
        )
        for segment in re.split(r"(?<=[.!?।\n])\s+", reply_text):
            # A directive that already changed/removed/kept a different item
            # ("Move launch to 1 July") is not a mention of an open decision.
            if _EN_REMOVAL.search(segment) or _DEV_REMOVAL.search(segment) or _KEEP_CUE.search(segment) or change_command.search(segment):
                continue
            seg_tokens = set(lexicon.tokens(segment))
            seg_canonical = lexicon.canonicalize(segment).lower()
            seg_hits = sum(
                1
                for token in topic
                if len(token) > 2
                and (token in seg_tokens or re.search(rf"\b{re.escape(token)}\w*", seg_canonical))
            )
            if seg_hits > best_hits:
                best_segment = segment.strip()
                best_hits = seg_hits
        if best_segment:
            start = reply_text.find(best_segment)
            return {
                "statement": "",
                "quote": best_segment,
                "start_char": start,
                "end_char": start + len(best_segment),
                "id": "",
            }
    return None


_TENTATIVE_CUE = re.compile(
    r"\b(?:we|i)\s+(?:may|might|could)\s+(?:also\s+|possibly\s+)?"
    r"(?:consider|add|include|want|need|explore|look\s+into|support|introduce|offer|have)\b"
    r"|\b(?:maybe|perhaps|possibly|tentatively|nice[- ]to[- ]have|nice\s+to\s+have|optional(?:ly)?)\b"
    r"|\bwould\s+be\s+(?:nice|good|cool)\s+to\s+have\b"
    r"|\b(?:consider|explore|think\s+about)\b[^.!?;\n]{0,80}\b(?:later|eventually|future|phase\s*2|"
    r"next\s+(?:phase|release|version)|post[- ]launch|down\s+the\s+(?:road|line))\b",
    re.I,
)


def _tentative_clauses(reply_text: str, removals: list[dict[str, Any]] | None = None) -> list[tuple[int, int, str]]:
    """Clauses that merely float a future/optional idea ("We may consider ... later")."""
    removal_spans = [(r["clause_start"], r["clause_end"]) for r in (removals or [])]
    found: list[tuple[int, int, str]] = []
    for start, end, clause in _clause_spans(reply_text):
        if _overlaps(start, end, removal_spans):
            continue
        if _EN_REMOVAL.search(clause) or _DEV_REMOVAL.search(clause) or _KEEP_CUE.search(clause):
            continue
        if not _TENTATIVE_CUE.search(clause):
            continue
        # A hard commitment in the same clause is not tentative.
        if re.search(r"\b(?:must|shall|will\s+definitely|required\s+now|approved|confirmed|commit(?:ted)?)\b", clause, re.I):
            continue
        quote = reply_text[start:end]
        if quote.strip():
            found.append((start, end, quote))
    return found


def _inside_removal(req: dict[str, Any], removals: list[dict[str, Any]]) -> bool:
    start = req.get("start_char", -1)
    end = req.get("end_char", -1)
    if start is None or start < 0 or end is None or end < 0:
        return False
    return any(start < r["clause_end"] and end > r["clause_start"] for r in removals)


def _category_rationale_confidence(category: str, baseline_req: dict[str, Any] | None, reply_req: dict[str, Any] | None, extra: str = "") -> tuple[str, float]:
    base_statement = (baseline_req or {}).get("statement", "")
    prop_statement = (reply_req or {}).get("statement", "")
    if category == "added":
        return (extra or f"Stated in the client reply as “{prop_statement}” and not present in the approved baseline."), (reply_req or {}).get("confidence", 0.85) or 0.85
    if category == "removed":
        return (extra or f"The client reply removes an item that is in the approved baseline (“{base_statement}”)."), 0.9
    if category == "modified":
        return (extra or f"The reply changes the approved item “{base_statement}” to “{prop_statement}”."), 0.88
    if category == "unchanged":
        return (extra or "No change requested in the reply; the approved baseline item is retained."), 0.92
    if category == "resolved":
        return (extra or f"The reply answers the open decision “{base_statement}” with “{prop_statement}”."), 0.87
    if category == "still_unresolved":
        return (extra or "The reply mentions this open decision but does not give a concrete answer."), 0.6
    if category == "conflict":
        return (extra or "The reply conflicts with the approved baseline."), 0.7
    return extra or "", 0.6


def diff_against_baseline(
    baseline_payload: dict[str, Any], reply_payload: dict[str, Any], reply_text: str
) -> list[dict[str, Any]]:
    """Classify reply analysis against the approved baseline requirements."""
    baseline_reqs = baseline_payload.get("requirements", []) or []
    reply_reqs = reply_payload.get("requirements", []) or []

    removals = _find_removals(reply_text)
    baseline_scope = [
        r for r in baseline_reqs
        if r.get("status") in {"confirmed", "unclear"} and r.get("type") != "project_type"
        and not _is_copied_project_type_noise(r)
    ]
    baseline_missing = [r for r in baseline_reqs if r.get("status") == "missing"]

    items: list[dict[str, Any]] = []
    used_reply_ids: set[str] = set()
    used_baseline_ids: set[str] = set()
    removal_matched_ids: set[str] = set()
    resolved_missing_ids: set[str] = set()

    # 1. Removals -----------------------------------------------------------
    for removal in removals:
        pseudo = {"statement": removal["target"], "quote": removal["target"]}
        concept = concept_for(pseudo)
        target_tokens = set(lexicon.tokens(removal["target"])) - _GENERIC_REMOVE_TOKENS
        matches: list[tuple[float, dict[str, Any]]] = []
        for base in baseline_scope:
            if base.get("id") in removal_matched_ids:
                continue
            base_concept = concept_for(base)
            base_tokens = _req_tokens(base)
            score = 0.0
            if not _is_generic_concept(concept) and concept == base_concept:
                score = 1.0
            elif target_tokens and target_tokens <= base_tokens:
                score = 0.9
            elif target_tokens and base_tokens and len(target_tokens & base_tokens) / len(target_tokens) >= 0.6:
                score = 0.8
            if score > 0:
                matches.append((score, base))
        if matches:
            matches.sort(key=lambda pair: -pair[0])
            base = matches[0][1]
            removal_matched_ids.add(base.get("id", ""))
            used_baseline_ids.add(base.get("id", ""))
            keep_evidence = _find_keep_mention(
                reply_text, removal["target"], removal["target_start"], removal["clause_start"], removal["clause_end"]
            )
            if keep_evidence is not None:
                # "Keep X and remove X": contradiction, not a removal. Both
                # quotations are preserved and nothing is resolved automatically.
                item = _base_item("conflict", "scope")
                _fill_baseline(item, base)
                item["proposed_statement"] = (
                    f"Conflicting instructions for “{removal['target']}”: keep and remove in the same reply"
                )
                item["proposed_quote"] = removal["target"]
                item["proposed_start_char"] = removal["target_start"]
                item["proposed_end_char"] = removal["target_end"]
                item["proposed_status"] = "unclear"
                item["evidence"] = _evidence_pair(base, None) + [
                    keep_evidence,
                    {
                        "side": "reply",
                        "quote": removal["target"],
                        "start_char": removal["target_start"],
                        "end_char": removal["target_end"],
                        "statement": f"Removal requested: {removal['target']}",
                        "removal_cue": removal["cue"],
                    },
                ]
                item["rationale"] = (
                    f"The reply both keeps and asks to remove “{removal['target']}”, which contradicts itself. "
                    "The conflict is recorded for human review and no scope change is applied automatically."
                )
                item["confidence"] = 0.7
                item["decision"] = "not_required"
                item["impact"] = _impact("conflict", "scope", base, None)
                item["impact"]["scope_effect"] = "unresolved — the reply keeps and removes the same approved item"
                items.append(item)
                continue
            item = _base_item("removed", "scope")
            _fill_baseline(item, base)
            # The removal intent quote is the target phrase from the reply; keep
            # it on the proposed side as well so G4 evidence fields point at the
            # reply instead of falling back to the baseline quotation.
            item["proposed_statement"] = f"Removed from scope: {base.get('statement', '')}".strip()
            item["proposed_type"] = base.get("type", "")
            item["proposed_status"] = "removed"
            item["proposed_quote"] = removal["target"]
            item["proposed_start_char"] = removal["target_start"]
            item["proposed_end_char"] = removal["target_end"]
            item["evidence"] = _evidence_pair(base, None) + [
                {
                    "side": "reply",
                    "quote": removal["target"],
                    "start_char": removal["target_start"],
                    "end_char": removal["target_end"],
                    "statement": f"Removal requested: {removal['target']}",
                    "removal_cue": removal["cue"],
                }
            ]
            item["rationale"], item["confidence"] = _category_rationale_confidence(
                "removed", base, None,
                f"The reply ({removal['cue']!r}) removes “{removal['target']}” from the approved scope; baseline item: “{base.get('statement')}”.",
            )
            item["impact"] = _impact("removed", "scope", base, None)
            item["impact"]["removal_quote"] = removal["target"]
            items.append(item)
        else:
            keep_evidence = _find_keep_mention(
                reply_text, removal["target"], removal["target_start"], removal["clause_start"], removal["clause_end"]
            )
            # "We do not need automatic bank synchronization": the target is not an
            # approved feature but an open decision the reply explicitly resolves as
            # out of scope. Record it as a resolved decision, not a conflict.
            open_target = None
            target_tokens = set(lexicon.tokens(removal["target"]))
            best_open: tuple[int, dict[str, Any]] | None = None
            for missing in baseline_missing:
                topic = _missing_topic_tokens(missing)
                shared = target_tokens & topic
                if len(shared) >= 2 or (topic and len(shared) / max(1, len(topic)) >= 0.6):
                    if best_open is None or len(shared) > best_open[0]:
                        best_open = (len(shared), missing)
            if best_open is not None and keep_evidence is None:
                open_target = best_open[1]
            if open_target is not None:
                resolved_missing_ids.add(open_target.get("id", ""))
                used_baseline_ids.add(open_target.get("id", ""))
                item = _base_item("resolved", "decision")
                _fill_baseline(item, open_target)
                statement = removal["target"]
                statement = statement[0].upper() + statement[1:]
                proposed = {
                    "id": f"req_{uuid.uuid4().hex[:10]}",
                    "statement": f"Out of scope: {statement}",
                    "type": "feature",
                    "category": open_target.get("category") or "scope_change",
                    "status": "confirmed",
                    "exclusion": True,
                    "quote": removal["target"],
                    "start_char": removal["target_start"],
                    "end_char": removal["target_end"],
                    "confidence": 0.86,
                    "evidence_status": "evidence_backed",
                    "semantic_support": "supported",
                    "reason": "The client reply explicitly says this open decision is not needed for the release.",
                }
                _fill_proposed(item, proposed)
                item["evidence"] = _evidence_pair(open_target, proposed)
                item["rationale"] = (
                    f"The reply answers the open decision “{open_target.get('statement')}” with an explicit exclusion "
                    f"(“{removal['cue']} {removal['target']}”); it is recorded as out of scope once accepted."
                )
                item["confidence"] = 0.86
                item["impact"] = _impact("resolved", "decision", open_target, proposed)
                item["impact"]["answered_decision"] = open_target.get("statement", "")
                item["impact"]["resolution"] = "out_of_scope"
                items.append(item)
                continue
            item = _base_item("conflict", "scope")
            item["proposed_statement"] = f"Requested removal: {removal['target']}"
            item["proposed_quote"] = removal["target"]
            item["proposed_start_char"] = removal["target_start"]
            item["proposed_end_char"] = removal["target_end"]
            item["proposed_status"] = "not_in_baseline"
            item["evidence"] = [
                entry
                for entry in (
                    keep_evidence,
                    {
                        "side": "reply",
                        "quote": removal["target"],
                        "start_char": removal["target_start"],
                        "end_char": removal["target_end"],
                        "statement": f"Removal requested: {removal['target']}",
                        "removal_cue": removal["cue"],
                    },
                )
                if entry is not None
            ]
            item["rationale"] = (
                f"The reply asks to remove “{removal['target']}”, but no matching item exists in the approved baseline. "
                "No scope change is possible; confirm with the client."
                if keep_evidence is None
                else f"The reply both retains and asks to remove “{removal['target']}”, which conflicts with itself. "
                "The contradiction is left unresolved for the client to confirm."
            )
            item["confidence"] = 0.7
            item["decision"] = "not_required"
            item["impact"] = _impact("conflict", "scope", None, None)
            item["impact"]["scope_effect"] = "none — the requested removal target is not in the approved baseline"
            items.append(item)

    # 2. Reply requirements (confirmed/unclear, outside removal clauses) ------
    tentative_clauses = _tentative_clauses(reply_text, removals)
    tentative_spans = [(start, end) for start, end, _quote in tentative_clauses]
    candidate_scope = [b for b in baseline_scope if b.get("id") not in removal_matched_ids]
    seen_reply_keys: set[tuple[str, str, str]] = set()
    for reply_req in reply_reqs:
        if reply_req.get("type") == "project_type":
            continue
        if reply_req.get("status") not in {"confirmed", "unclear"}:
            continue
        if reply_req.get("id") in used_reply_ids:
            continue
        if _inside_removal(reply_req, removals):
            used_reply_ids.add(reply_req.get("id", ""))
            continue
        req_start = reply_req.get("start_char", -1)
        req_end = reply_req.get("end_char", -1)
        if isinstance(req_start, int) and isinstance(req_end, int) and _overlaps(req_start, req_end, tentative_spans):
            # A tentative proposal is never silently promoted to confirmed
            # scope; it is emitted once as still_unresolved below.
            used_reply_ids.add(reply_req.get("id", ""))
            continue
        reply_concept = concept_for(reply_req)
        reply_sig = _signatures(
            f"{reply_req.get('statement', '')} {reply_req.get('quote') or ''}",
            reply_req.get("category", ""),
            reply_req.get("type", ""),
        )
        dedupe_key = (reply_concept, json.dumps(reply_sig, sort_keys=True), " ".join(sorted(_req_tokens(reply_req))))
        if dedupe_key in seen_reply_keys:
            used_reply_ids.add(reply_req.get("id", ""))
            continue
        seen_reply_keys.add(dedupe_key)
        used_reply_ids.add(reply_req.get("id", ""))

        base = _match_baseline_scope(reply_req, [b for b in candidate_scope if b.get("id") not in used_baseline_ids])
        keep_clause_match = False
        if base is None:
            base = _match_keep_clause_baseline(
                reply_req, reply_text, [b for b in candidate_scope if b.get("id") not in used_baseline_ids]
            )
            keep_clause_match = base is not None
        if base is not None:
            used_baseline_ids.add(base.get("id", ""))
            base_text = f"{base.get('statement', '')} {base.get('quote') or ''}"
            base_sig = _signatures(base_text, base.get("category", ""), base.get("type", ""))
            changed_keys = _signature_diff(base_sig, reply_sig)
            base_tokens = _req_tokens(base)
            reply_tokens = _req_tokens(reply_req)
            added_tokens = {
                token for token in (reply_tokens - base_tokens)
                if not token.isdigit() and token not in lexicon.GENERIC_VALUE_WORDS and len(token) > 2
            }
            # If the reply is only an open-question echo (no new value tokens), it is unchanged.
            conflict_flag = bool(reply_req.get("conflict_flag")) or bool(base.get("conflict_flag"))
            if changed_keys:
                category = "modified"
                extra = (
                    f"The reply changes the explicit {', '.join(k.replace('_', ' ') for k in changed_keys)} value(s): "
                    f"approved “{base.get('statement')}” → proposed “{reply_req.get('statement')}”."
                )
            elif keep_clause_match and not changed_keys:
                # The extractor only picked up a generic restatement ("reports")
                # inside an explicit "Keep ..." clause; the approved item stands.
                category = "unchanged"
                extra = f"The reply explicitly keeps “{base.get('statement')}” in an unchanged clause."
            elif conflict_flag:
                category = "conflict"
                extra = (
                    f"The reply touches “{base.get('statement')}” with conflicting or unresolved wording: “{reply_req.get('quote')}”."
                )
            elif added_tokens and reply_concept not in {"timeline", "budget"}:
                category = "modified"
                extra = (
                    f"The reply extends the approved item “{base.get('statement')}” with additional detail "
                    f"({', '.join(sorted(added_tokens)[:5])}) in “{reply_req.get('statement')}”."
                )
            elif reply_concept in {"timeline", "budget"} and base_sig != reply_sig:
                category = "modified"
                extra = f"The reply states a new {reply_concept} value: “{reply_req.get('statement')}”."
            else:
                category = "unchanged"
                extra = f"The reply restates “{base.get('statement')}” without adding or changing any value."
            item = _base_item(category, "scope")
            _fill_baseline(item, base)
            _fill_proposed(item, reply_req)
            item["evidence"] = _evidence_pair(base, reply_req)
            item["rationale"], item["confidence"] = _category_rationale_confidence(category, base, reply_req, extra)
            item["impact"] = _impact(category, "scope", base, reply_req)
            if category == "unchanged":
                item["decision"] = "not_required"
            if category in {"modified", "conflict"}:
                item["impact"]["baseline_value_signatures"] = {k: v for k, v in base_sig.items() if v}
                item["impact"]["proposed_value_signatures"] = {k: v for k, v in reply_sig.items() if v}
                item["impact"]["changed_value_kinds"] = changed_keys
            items.append(item)
            continue

        # Maybe the reply answers an open decision recorded in the baseline.
        open_base = _match_open_decision(reply_req, [m for m in baseline_missing if m.get("id") not in resolved_missing_ids])
        concrete = bool(_signatures(f"{reply_req.get('statement', '')} {reply_req.get('quote') or ''}") != {"durations": [], "money": [], "providers": [], "page_counts": [], "dates": []}) or bool(
            {t for t in _req_tokens(reply_req) - _missing_topic_tokens(open_base or {}) if not t.isdigit() and t not in lexicon.GENERIC_VALUE_WORDS and len(t) > 2}
        )
        if open_base is not None and reply_req.get("status") == "confirmed" and concrete:
            resolved_missing_ids.add(open_base.get("id", ""))
            used_baseline_ids.add(open_base.get("id", ""))
            item = _base_item("resolved", "decision")
            _fill_baseline(item, open_base)
            _fill_proposed(item, reply_req)
            item["evidence"] = _evidence_pair(open_base, reply_req)
            item["rationale"], item["confidence"] = _category_rationale_confidence("resolved", open_base, reply_req)
            item["impact"] = _impact("resolved", "decision", open_base, reply_req)
            item["impact"]["answered_decision"] = open_base.get("statement", "")
            items.append(item)
            continue

        item = _base_item("added", "scope")
        _fill_proposed(item, reply_req)
        item["evidence"] = _evidence_pair(None, reply_req)
        item["rationale"], item["confidence"] = _category_rationale_confidence("added", None, reply_req)
        item["impact"] = _impact("added", "scope", None, reply_req)
        items.append(item)

    # 2c. Tentative proposals stay unresolved, with their exact source quote.
    seen_tentative: set[str] = set()
    for clause_start, clause_end, clause_quote in tentative_clauses:
        key = re.sub(r"\s+", " ", clause_quote).strip().lower()
        if key in seen_tentative:
            continue
        seen_tentative.add(key)
        proposed = {
            "id": f"req_{uuid.uuid4().hex[:10]}",
            "statement": f"Tentative proposal: {clause_quote}",
            "type": "decision",
            "category": "scope_change",
            "status": "unclear",
            "tentative": True,
            "quote": clause_quote,
            "start_char": clause_start,
            "end_char": clause_end,
            "confidence": 0.7,
            "evidence_status": "needs_confirmation",
            "semantic_support": "unclear",
            "reason": "Raised only as a tentative/optional idea; not a confirmed commitment.",
        }
        item = _base_item("still_unresolved", "decision")
        _fill_proposed(item, proposed)
        item["evidence"] = _evidence_pair(None, proposed)
        item["rationale"] = (
            f"The reply raises a tentative proposal (“{clause_quote}”); it is recorded as still "
            "unresolved rather than confirmed scope until the client explicitly commits to it."
        )
        item["confidence"] = 0.7
        item["decision"] = "not_required"
        item["impact"] = _impact("still_unresolved", "decision", None, None)
        item["impact"]["scope_effect"] = "none — tentative proposal only; no confirmed scope change"
        item["impact"]["tentative"] = True
        items.append(item)

    # 2b. Reply clauses with explicit change intent the extractor did not
    #     turn into requirements ("change the budget period ... to weekly",
    #     "please add family expense sharing").
    modified_spans: list[tuple[int, int]] = []
    for item, _proposed, span in _implicit_modified_items(
        reply_text, reply_reqs, candidate_scope, removals, used_baseline_ids
    ):
        items.append(item)
        modified_spans.append(span)
    for item, _proposed in _implicit_added_items(
        reply_text,
        reply_reqs,
        baseline_scope,
        removals,
        modified_spans,
        used_baseline_ids,
    ):
        items.append(item)
        # Adding a sharing capability raises natural follow-up decisions that
        # the reply has not specified (who may share, visibility, consent).
        if re.search(r"\bshar(?:e|ed|ing)\b", item.get("proposed_quote") or "", re.I) and re.search(
            r"\b(?:household|family|expense|budget|account|member)s?\b", item.get("proposed_quote") or "", re.I
        ):
            note = _base_item("still_unresolved", "decision")
            note["baseline_statement"] = "Sharing permissions and visibility rules"
            note["proposed_statement"] = (
                "Which members can share expenses, their permissions, visibility and consent rules"
            )
            note["proposed_quote"] = item.get("proposed_quote") or ""
            note["proposed_start_char"] = item.get("proposed_start_char", -1)
            note["proposed_end_char"] = item.get("proposed_end_char", -1)
            note["proposed_status"] = "unclear"
            note["evidence"] = [
                {
                    "side": "reply",
                    "quote": note["proposed_quote"],
                    "start_char": note["proposed_start_char"],
                    "end_char": note["proposed_end_char"],
                    "statement": "The reply requests sharing but does not define sharing rules.",
                }
            ]
            note["rationale"] = (
                "The reply asks for shared household expenses but does not say which family members, what they may "
                "see, or how consent works. The sharing rules remain an open decision for the client."
            )
            note["confidence"] = 0.7
            note["decision"] = "not_required"
            note["impact"] = _impact("still_unresolved", "decision", None, None)
            note["impact"]["scope_effect"] = "none — informational open decision raised by the new sharing feature"
            items.append(note)

    # 3. Open decisions from the baseline that remain unresolved -------------
    removal_target_tokens = [set(lexicon.tokens(r["target"])) for r in removals]
    non_tentative_reply_reqs = [
        req for req in reply_reqs
        if not (
            isinstance(req.get("start_char"), int)
            and isinstance(req.get("end_char"), int)
            and req.get("start_char", -1) >= 0
            and req.get("end_char", -1) > req.get("start_char", -1)
            and _overlaps(req.get("start_char", -1), req.get("end_char", -1), tentative_spans)
        )
    ]
    for missing in baseline_missing:
        if missing.get("id") in resolved_missing_ids:
            continue
        missing_topic = _missing_topic_tokens(missing)
        if any(
            rt and missing_topic and len(rt & missing_topic) / max(1, len(missing_topic)) >= 0.5
            for rt in removal_target_tokens
        ):
            # The item is being removed/resolved above; do not also flag it open.
            continue
        mention = _topic_mentioned(missing, reply_text, non_tentative_reply_reqs)
        if mention is None or not (mention.get("quote") or "").strip():
            continue
        item = _base_item("still_unresolved", "decision")
        _fill_baseline(item, missing)
        if mention.get("id"):
            item["proposed_statement"] = mention.get("statement", "")
            item["proposed_type"] = mention.get("type", "")
            item["proposed_status"] = mention.get("status", "")
        else:
            item["proposed_statement"] = missing.get("statement", "")
            item["proposed_status"] = "unclear"
        item["proposed_quote"] = mention.get("quote") or ""
        item["proposed_start_char"] = mention.get("start_char", -1)
        item["proposed_end_char"] = mention.get("end_char", -1)
        item["proposed"] = mention if mention.get("id") else None
        item["evidence"] = _evidence_pair(missing, mention if mention.get("id") else None) + (
            [] if mention.get("id") or not mention.get("quote") else [
                {
                    "side": "reply",
                    "quote": mention.get("quote"),
                    "start_char": mention.get("start_char", -1),
                    "end_char": mention.get("end_char", -1),
                    "statement": "Reply mentions the topic without a concrete answer",
                }
            ]
        )
        item["rationale"], item["confidence"] = _category_rationale_confidence(
            "still_unresolved", missing, None,
            f"The reply mentions this topic but the open decision “{missing.get('statement')}” is still not answered with a concrete value.",
        )
        item["impact"] = _impact("still_unresolved", "decision", missing, None)
        item["decision"] = "not_required"
        items.append(item)

    # 4. Untouched baseline scope stays unchanged ---------------------------
    for base in baseline_scope:
        if base.get("id") in removal_matched_ids or base.get("id") in used_baseline_ids:
            continue
        item = _base_item("unchanged", "scope")
        _fill_baseline(item, base)
        keep_evidence = _keep_evidence_for_baseline(reply_text, base)
        item["evidence"] = _evidence_pair(base, None) + ([keep_evidence] if keep_evidence else [])
        if keep_evidence:
            item["rationale"] = (
                f"The reply explicitly keeps this approved item (“{keep_evidence['quote']}”); it is retained unchanged."
            )
            item["confidence"] = 0.93
        else:
            item["rationale"] = "Not mentioned as a change in the reply; the approved baseline item is retained unchanged."
            item["confidence"] = 0.9
        item["decision"] = "not_required"
        item["impact"] = _impact("unchanged", "scope", base, None)
        items.append(item)

    for index, item in enumerate(items):
        item["id"] = _uid()
        item["order_index"] = index
    return items


def _is_copied_project_type_noise(req: dict[str, Any]) -> bool:
    return False


# ---------------------------------------------------------------------------
# Change set creation + serialization
# ---------------------------------------------------------------------------


_CHANGE_TYPE_ALIASES = {
    "added": "ADDED",
    "removed": "REMOVED",
    "modified": "MODIFIED",
    "unchanged": "UNCHANGED",
    "resolved": "RESOLVED",
    "conflict": "CONFLICT",
    "still_unresolved": "UNRESOLVED",
}
_REVIEW_STATUS_ALIASES = {
    "pending": "PENDING",
    "accepted": "APPROVED",
    "rejected": "REJECTED",
    "not_required": "NOT_REQUIRED",
}


def item_dict(item: models.ScopeChangeItem) -> dict[str, Any]:
    evidence_quote = item.proposed_quote or item.baseline_quote or ""
    evidence_start = item.proposed_start_char if item.proposed_quote else item.baseline_start_char
    evidence_end = item.proposed_end_char if item.proposed_quote else item.baseline_end_char
    # The new requirement ID exists only once an accepted item has been
    # finalized into a new brief version; before that it stays empty.
    proposed_meta = _loads(item.proposed_json, {})
    new_requirement_id = ""
    if item.decision == "accepted" and item.category in {"added", "modified", "resolved"}:
        new_requirement_id = str(proposed_meta.get("result_requirement_id") or "")
    return {
        "id": item.id,
        "change_set_id": item.change_set_id,
        "order_index": item.order_index,
        "category": item.category,
        "category_label": CATEGORY_LABELS.get(item.category, item.category),
        "area": item.area,
        "decidable": item.category in DECIDABLE,
        "decision": item.decision,
        # Round 3 scope-ledger record aliases (brief section G4).
        "change_type": _CHANGE_TYPE_ALIASES.get(item.category, item.category.upper()),
        "previous_requirement_id": item.baseline_requirement_id,
        "new_requirement_id": new_requirement_id,
        "old_value": item.baseline_statement,
        "proposed_value": item.proposed_statement,
        "evidence_quote": evidence_quote,
        "evidence_start_char": evidence_start,
        "evidence_end_char": evidence_end,
        "review_status": _REVIEW_STATUS_ALIASES.get(item.decision, item.decision.upper()),
        "reviewer_id": item.decided_by,
        "reviewed_at": item.decided_at,
        "baseline_requirement_id": item.baseline_requirement_id,
        "baseline_statement": item.baseline_statement,
        "baseline_status": item.baseline_status,
        "baseline_type": item.baseline_type,
        "baseline_quote": item.baseline_quote,
        "baseline_start_char": item.baseline_start_char,
        "baseline_end_char": item.baseline_end_char,
        "proposed_statement": item.proposed_statement,
        "proposed_type": item.proposed_type,
        "proposed_status": item.proposed_status,
        "proposed_quote": item.proposed_quote,
        "proposed_start_char": item.proposed_start_char,
        "proposed_end_char": item.proposed_end_char,
        "rationale": item.rationale,
        "impact": _loads(item.impact_json, {}),
        "evidence": _loads(item.evidence_json, []),
        "confidence": item.confidence,
        "decided_by": item.decided_by,
        "decided_at": item.decided_at,
        "decision_reason": item.decision_reason,
        "resulting_version": item.resulting_version,
    }


def change_set_dict(db: Session, change_set: models.ScopeChangeSet, include_items: bool = True) -> dict[str, Any]:
    items = (
        db.query(models.ScopeChangeItem)
        .filter(models.ScopeChangeItem.change_set_id == change_set.id)
        .order_by(models.ScopeChangeItem.order_index.asc())
        .all()
    )
    counts: dict[str, int] = {}
    decision_counts: dict[str, int] = {}
    for item in items:
        counts[item.category] = counts.get(item.category, 0) + 1
        decision_counts[item.decision] = decision_counts.get(item.decision, 0) + 1
    reply = db.query(models.SourceMessage).filter(models.SourceMessage.id == change_set.source_reply_id).first()
    data: dict[str, Any] = {
        "id": change_set.id,
        "request_id": change_set.request_id,
        "project_id": change_set.project_id,
        "baseline_id": change_set.baseline_brief_id,
        "source_message_id": change_set.source_reply_id,
        "status": change_set.status,
        "baseline_brief_id": change_set.baseline_brief_id,
        "baseline_version": change_set.baseline_version,
        "source_reply_id": change_set.source_reply_id,
        "source_reply": message_dict(reply) if reply is not None else None,
        "summary": _loads(change_set.summary_json, {}),
        "engine": change_set.engine,
        "created_by": change_set.created_by,
        "created_at": change_set.created_at,
        "updated_at": change_set.updated_at,
        "decided_by": change_set.decided_by,
        "decided_at": change_set.decided_at,
        "decision_reason": change_set.decision_reason,
        "result_brief_id": change_set.result_brief_id,
        "result_version": change_set.result_version,
        "version_id": change_set.result_brief_id,
        "parent_version": change_set.parent_version,
        "counts_by_category": counts,
        "counts_by_decision": decision_counts,
        "pending_decisions": sum(1 for item in items if item.decision == "pending"),
        "accepted_count": sum(1 for item in items if item.decision == "accepted"),
        "rejected_count": sum(1 for item in items if item.decision == "rejected"),
    }
    if include_items:
        payload_items: list[dict[str, Any]] = []
        for item in items:
            payload = item_dict(item)
            payload["project_id"] = change_set.project_id
            payload["baseline_id"] = change_set.baseline_brief_id
            payload["source_message_id"] = change_set.source_reply_id
            audit = (
                db.query(models.AuditEvent)
                .filter(models.AuditEvent.target_id == item.id)
                .order_by(models.AuditEvent.created_at.desc())
                .first()
            )
            payload["audit_event_id"] = audit.id if audit is not None else None
            payload["version_id"] = change_set.result_brief_id if item.decision == "accepted" else None
            payload_items.append(payload)
        data["items"] = payload_items
    return data


def _prepare_proposed_for_storage(req: dict[str, Any]) -> dict[str, Any]:
    """Keep the full reply requirement so finalize can copy it into the new baseline."""
    copy = json.loads(json.dumps(req, ensure_ascii=False))
    copy.setdefault("text", copy.get("statement", ""))
    copy.setdefault("label", copy.get("statement", ""))
    copy.setdefault("finding_ids", [])
    copy.setdefault("priority", "must")
    copy.setdefault("evidence_status", "evidence_backed" if copy.get("quote_found", True) else "needs_confirmation")
    copy.setdefault("semantic_support", "supported")
    copy.setdefault("reason", "Stated in the client reply with a verified quote.")
    copy.setdefault("conflict_flag", False)
    copy.setdefault("confidence", 0.85)
    copy.setdefault("evidence", [])
    return copy


def create_change_set(
    db: Session, request: models.Request, reply_text: str, author_label: str, ctx: Any
) -> models.ScopeChangeSet:
    from app.services.pipeline import analyze

    baseline = latest_approved_brief(db, request.id)
    if baseline is None:
        raise HTTPException(
            status_code=409,
            detail="Approve a brief before analysing client replies against it. The latest approved brief is the baseline.",
        )
    analysis = _latest_analysis(db, request.id)
    if analysis is None:
        raise HTTPException(status_code=409, detail="Run analysis before recording client replies.")
    baseline_payload = _loads(analysis.result_json, {})
    snapshot = _snapshot(baseline, baseline_payload)

    reply = add_reply_message(db, request, reply_text, author_label, ctx)
    usage_tracking.set_context(request_id=request.id, analysis_id=f"scope-{reply.id}")
    try:
        reply_payload = analyze(reply.body, request.title, request.client_name, db=db)
    finally:
        usage_tracking.clear_context()
    items = diff_against_baseline(snapshot, reply_payload, reply.body)

    project_id = reply.project_id
    if not project_id:
        from app.services import project_service

        project = project_service.ensure_project(db, request_id=request.id, create_if_missing=True)
        project_id = project.id
        reply.project_id = project_id

    change_set = models.ScopeChangeSet(
        id=_uid(),
        workspace_id=request.workspace_id or getattr(ctx, "workspace_id", ""),
        project_id=project_id,
        request_id=request.id,
        source_reply_id=reply.id,
        baseline_brief_id=baseline.id,
        baseline_version=baseline.version,
        baseline_snapshot_json=json.dumps(snapshot, ensure_ascii=False),
        status="proposed",
        summary_json=json.dumps(
            {
                "reply_excerpt": reply.body[:240],
                "reply_language": reply_payload.get("language", {}),
                "reply_requirement_count": len(reply_payload.get("requirements", [])),
            },
            ensure_ascii=False,
        ),
        analysis_json=json.dumps(reply_payload, ensure_ascii=False),
        engine=reply_payload.get("engine", "deterministic"),
        created_by=getattr(ctx, "user_id", None),
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(change_set)
    db.flush()
    for item in items:
        db.add(
            models.ScopeChangeItem(
                id=item["id"],
                workspace_id=change_set.workspace_id,
                change_set_id=change_set.id,
                order_index=item["order_index"],
                category=item["category"],
                area=item["area"],
                baseline_requirement_id=item["baseline_requirement_id"],
                baseline_statement=item["baseline_statement"],
                baseline_status=item["baseline_status"],
                baseline_type=item["baseline_type"],
                baseline_quote=item["baseline_quote"],
                baseline_start_char=item["baseline_start_char"],
                baseline_end_char=item["baseline_end_char"],
                proposed_statement=item["proposed_statement"],
                proposed_type=item["proposed_type"],
                proposed_status=item["proposed_status"],
                proposed_quote=item["proposed_quote"],
                proposed_start_char=item["proposed_start_char"],
                proposed_end_char=item["proposed_end_char"],
                rationale=item["rationale"],
                impact_json=json.dumps(item["impact"], ensure_ascii=False),
                evidence_json=json.dumps(item["evidence"], ensure_ascii=False),
                confidence=item["confidence"],
                decision=item["decision"],
                baseline_json=json.dumps(_prepare_proposed_for_storage(item["baseline"]) if item.get("baseline") else {}, ensure_ascii=False),
                proposed_json=json.dumps(_prepare_proposed_for_storage(item["proposed"]) if item.get("proposed") else {}, ensure_ascii=False),
            )
        )
    audit_log.record(
        db,
        workspace_id=change_set.workspace_id,
        project_id=project_id,
        action="scope_change_created",
        actor_user_id=getattr(ctx, "user_id", None),
        actor_label=getattr(ctx, "actor_label", "system"),
        target_type="scope_change_set",
        target_id=change_set.id,
        detail={
            "request_id": request.id,
            "reply_message_id": reply.id,
            "baseline_brief_id": baseline.id,
            "baseline_version": baseline.version,
            "counts": {c: sum(1 for i in items if i["category"] == c) for c in CATEGORY_LABELS if any(i["category"] == c for i in items)},
        },
        commit=False,
    )
    db.commit()
    db.refresh(change_set)
    return change_set


# ---------------------------------------------------------------------------
# Decisions + finalize / reject
# ---------------------------------------------------------------------------


def _change_set(db: Session, change_set_id: str) -> models.ScopeChangeSet:
    change_set = db.query(models.ScopeChangeSet).filter(models.ScopeChangeSet.id == change_set_id).first()
    if change_set is None:
        raise HTTPException(status_code=404, detail="Change set not found")
    return change_set


def _audit_decision(db: Session, change_set: models.ScopeChangeSet, item: models.ScopeChangeItem, decision: str, reason: str, ctx: Any, version: int | None = None) -> None:
    db.add(
        models.ScopeChangeDecision(
            id=_uid(),
            workspace_id=change_set.workspace_id,
            project_id=change_set.project_id,
            change_set_id=change_set.id,
            item_id=item.id,
            reviewer_id=getattr(ctx, "user_id", None),
            reviewer_label=getattr(ctx, "actor_label", "system"),
            decision=decision,
            reason=reason,
            resulting_version_id=None,
            created_at=_now(),
        )
    )
    audit_log.record(
        db,
        workspace_id=change_set.workspace_id,
        project_id=change_set.project_id,
        action="scope_change_item_decided",
        actor_user_id=getattr(ctx, "user_id", None),
        actor_label=getattr(ctx, "actor_label", "system"),
        target_type="scope_change_item",
        target_id=item.id,
        detail={
            "change_set_id": change_set.id,
            "category": item.category,
            "decision": decision,
            "reason": reason,
            "baseline_version": change_set.baseline_version,
            "baseline_requirement_id": item.baseline_requirement_id,
            "resulting_version": version,
        },
        commit=False,
    )


def decide_item(
    db: Session,
    change_set_id: str,
    item_id: str,
    decision: str,
    reason: str,
    ctx: Any,
    commit: bool = True,
) -> models.ScopeChangeItem:
    change_set = _change_set(db, change_set_id)
    if change_set.status not in {"proposed", "reviewing"}:
        raise HTTPException(status_code=409, detail=f"Change set is already {change_set.status} and cannot be edited")
    item = (
        db.query(models.ScopeChangeItem)
        .filter(models.ScopeChangeItem.id == item_id, models.ScopeChangeItem.change_set_id == change_set_id)
        .first()
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Change item not found")
    decision = (decision or "").strip().lower()
    decision = {"accept": "accepted", "accepted": "accepted", "reject": "rejected", "rejected": "rejected"}.get(decision, decision)
    if decision not in {"accepted", "rejected", "pending"}:
        raise HTTPException(status_code=422, detail="Decision must be accept or reject")
    if item.decision == "not_required" or item.category not in DECIDABLE:
        raise HTTPException(
            status_code=409,
            detail=f"Items classified as {item.category} are informational and cannot be accepted or rejected.",
        )
    reason = (reason or "").strip()
    if decision == "rejected" and not reason:
        raise HTTPException(status_code=422, detail="A reason is required when rejecting a proposed change")
    if decision == "accepted" and not reason:
        reason = "Accepted after comparing the reply with the approved baseline."
    item.decision = decision
    item.decided_by = getattr(ctx, "actor_label", None)
    item.decided_at = _now()
    item.decision_reason = reason
    change_set.updated_at = _now()
    if change_set.status == "proposed":
        change_set.status = "reviewing"
    _audit_decision(db, change_set, item, decision, reason, ctx)
    if commit:
        db.commit()
        db.refresh(item)
    return item


def decide_bulk(db: Session, change_set_id: str, decisions: list[dict[str, Any]], default_reason: str, ctx: Any) -> models.ScopeChangeSet:
    change_set = _change_set(db, change_set_id)
    if not decisions:
        raise HTTPException(status_code=422, detail="No item decisions were supplied")
    for entry in decisions:
        decide_item(
            db,
            change_set_id,
            str(entry.get("item_id", "")),
            str(entry.get("decision", "")),
            str(entry.get("reason", "") or default_reason),
            ctx,
            commit=False,
        )
    db.commit()
    db.refresh(change_set)
    return change_set


def reject_change_set(db: Session, change_set_id: str, reason: str, ctx: Any) -> models.ScopeChangeSet:
    change_set = _change_set(db, change_set_id)
    if change_set.status not in {"proposed", "reviewing"}:
        raise HTTPException(status_code=409, detail=f"Change set is already {change_set.status}")
    change_set.status = "rejected"
    change_set.decided_by = getattr(ctx, "user_id", None)
    change_set.decided_at = _now()
    change_set.decision_reason = (reason or "").strip() or "Rejected by reviewer"
    change_set.updated_at = _now()
    audit_log.record(
        db,
        workspace_id=change_set.workspace_id,
        project_id=change_set.project_id,
        action="scope_change_rejected",
        actor_user_id=getattr(ctx, "user_id", None),
        actor_label=getattr(ctx, "actor_label", "system"),
        target_type="scope_change_set",
        target_id=change_set.id,
        detail={"reason": change_set.decision_reason, "baseline_brief_id": change_set.baseline_brief_id, "baseline_version": change_set.baseline_version},
        commit=False,
    )
    db.commit()
    db.refresh(change_set)
    return change_set


def _question_rows(requirements: list[dict[str, Any]], baseline_payload: dict[str, Any]) -> list[dict[str, Any]]:
    open_reqs = [r for r in requirements if r.get("status") in {"missing", "unclear"}]
    if not open_reqs:
        return []
    existing = baseline_payload.get("questions") or []
    rows: list[dict[str, Any]] = []
    for index, req in enumerate(open_reqs):
        related_finding = (req.get("finding_ids") or [""])[0]
        matched = next((q for q in existing if q.get("finding_id") and q.get("finding_id") == related_finding), None)
        priority_num = 1 if req.get("status") == "missing" else 2
        rows.append(
            {
                "id": f"q_scope_{_uid()[:10]}",
                "finding_id": related_finding,
                "text": (matched or {}).get("text") or f"Please confirm: {req.get('statement')}?",
                "priority": "High" if priority_num == 1 else "Medium",
                "priority_num": priority_num,
                "resolved": False,
                "answer": "",
                "evidence": req.get("evidence", []),
            }
        )
    return rows


def _upsert_analysis_requirements(db: Session, analysis: models.Analysis, request_id: str, requirements: list[dict[str, Any]]) -> None:
    payload = _loads(analysis.result_json, {})
    payload["requirements"] = requirements
    confirmed = sum(1 for r in requirements if r.get("status") == "confirmed")
    summary = payload.get("summary") or {}
    summary.update(
        {
            "requirement_count": len(requirements),
            "confirmed_count": confirmed,
            "unclear_count": sum(1 for r in requirements if r.get("status") == "unclear"),
            "missing_count": sum(1 for r in requirements if r.get("status") == "missing"),
        }
    )
    summary["headline"] = (
        f"{len(requirements)} requirements extracted from {len(payload.get('segments', []))} source segments. "
        f"{confirmed} evidence-confirmed, {len(payload.get('findings', []))} findings raised."
    )
    payload["summary"] = summary
    analysis.result_json = json.dumps(payload, ensure_ascii=False)

    db.query(models.Requirement).filter(models.Requirement.request_id == request_id).delete(synchronize_session=False)
    db.flush()
    for req in requirements:
        evidence = req.get("evidence") or []
        db.add(
            models.Requirement(
                id=req["id"],
                request_id=request_id,
                segment_id=evidence[0].get("segment_id", "") if evidence else "",
                statement=req.get("statement", ""),
                type=req.get("type", "feature"),
                quote=req.get("quote"),
                start_char=req.get("start_char", -1),
                end_char=req.get("end_char", -1),
                quote_found=req.get("quote_found", False),
                semantic_support=req.get("semantic_support", "supported"),
                status=req.get("status", "confirmed"),
                conflict_flag=req.get("conflict_flag", False),
                evidence_status=req.get("evidence_status", "needs_confirmation"),
                reason=req.get("reason", ""),
                llm_confidence=req.get("confidence", 0.0),
            )
        )


def finalize_change_set(db: Session, change_set_id: str, reason: str, ctx: Any) -> models.ScopeChangeSet:
    change_set = _change_set(db, change_set_id)
    if change_set.status not in {"proposed", "reviewing"}:
        raise HTTPException(status_code=409, detail=f"Change set is already {change_set.status}")
    baseline = latest_approved_brief(db, change_set.request_id)
    if baseline is None or baseline.id != change_set.baseline_brief_id:
        raise HTTPException(
            status_code=409,
            detail="The approved baseline changed after this change set was created. Create a new reply against the latest baseline.",
        )
    items = (
        db.query(models.ScopeChangeItem)
        .filter(models.ScopeChangeItem.change_set_id == change_set.id)
        .order_by(models.ScopeChangeItem.order_index.asc())
        .all()
    )
    pending = [i for i in items if i.decision == "pending"]
    if pending:
        raise HTTPException(status_code=409, detail=f"{len(pending)} item(s) still need an accept/reject decision before finalizing")
    accepted = [i for i in items if i.decision == "accepted"]
    if not accepted:
        raise HTTPException(status_code=409, detail="At least one proposed item must be accepted to create a new approved version")

    request = db.query(models.Request).filter(models.Request.id == change_set.request_id).first()
    analysis = _latest_analysis(db, change_set.request_id)
    if request is None or analysis is None:
        raise HTTPException(status_code=409, detail="Request analysis is no longer available")
    payload = _loads(analysis.result_json, {})
    baseline_snapshot = _loads(change_set.baseline_snapshot_json, {})
    baseline_reqs = baseline_snapshot.get("requirements") or payload.get("requirements") or []

    by_baseline: dict[str, models.ScopeChangeItem] = {}
    for item in items:
        if item.baseline_requirement_id and item.decision == "accepted":
            by_baseline[item.baseline_requirement_id] = item

    def _stamp_result_requirement(item: models.ScopeChangeItem, proposed: dict[str, Any]) -> None:
        """Record the requirement ID that an accepted item creates at finalize."""
        if not proposed.get("id"):
            proposed["id"] = f"req_{uuid.uuid4().hex[:10]}"
        item.proposed_json = json.dumps(
            {**proposed, "result_requirement_id": proposed["id"]}, ensure_ascii=False
        )

    new_reqs: list[dict[str, Any]] = []
    consumed: set[str] = set()
    for req in baseline_reqs:
        req_id = req.get("id")
        item = by_baseline.get(req_id) if req_id else None
        if item is not None and item.decision == "accepted":
            consumed.add(item.id)
            if item.category == "removed":
                continue
            proposed = _loads(item.proposed_json, {})
            if item.category in {"modified", "resolved", "conflict"} and proposed.get("id"):
                proposed = _prepare_proposed_for_storage(proposed)
                proposed["supersedes"] = req_id
                proposed["source_message_id"] = change_set.source_reply_id
                if item.category == "resolved":
                    proposed["status"] = "confirmed"
                    proposed["evidence_status"] = "evidence_backed" if proposed.get("quote_found", True) else proposed.get("evidence_status", "evidence_backed")
                proposed["reason"] = f"Accepted from client reply (change set {change_set.id}) against approved brief v{change_set.baseline_version}."
                _stamp_result_requirement(item, proposed)
                new_reqs.append(proposed)
                continue
        new_reqs.append(req)

    # Accepted added items have no baseline requirement to replace.
    for item in accepted:
        if item.id in consumed or item.baseline_requirement_id:
            continue
        if item.category != "added":
            continue
        proposed = _loads(item.proposed_json, {})
        if not proposed.get("id"):
            continue
        proposed = _prepare_proposed_for_storage(proposed)
        proposed["statement"] = item.proposed_statement or proposed.get("statement", "")
        proposed["text"] = proposed["statement"]
        proposed["source_message_id"] = change_set.source_reply_id
        proposed["reason"] = f"Accepted from client reply (change set {change_set.id}) against approved brief v{change_set.baseline_version}."
        proposed["added_by_change_set"] = change_set.id
        _stamp_result_requirement(item, proposed)
        new_reqs.append(proposed)
        consumed.add(item.id)

    def _preserve(req: dict[str, Any]) -> dict[str, Any]:
        return req

    # Remove duplicates by id (keep last accepted replacement first occurrence).
    deduped: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for req in new_reqs:
        rid = req.get("id")
        if rid and rid in seen_ids:
            continue
        if rid:
            seen_ids.add(rid)
        deduped.append(req)
    new_reqs = deduped

    questions = _question_rows(new_reqs, payload)
    radar = payload.get("radar") or {"scope_confidence": 0, "evidence_coverage": 0, "decision_readiness": 0, "requirement_stability": 0}
    content = brief_service.compose_brief(
        request.title, request.client_name, new_reqs, questions, radar
    )
    # Preserve human-edited prose sections from the approved baseline. A section
    # is treated as manually edited only when the baseline's saved value differs
    # from what compose_brief would generate for that same baseline; requirement
    # derived lists are always regenerated so accepted changes take effect.
    baseline_content = _loads(baseline.sections_json, {})
    baseline_questions = _question_rows(baseline_reqs, payload)
    auto_baseline = brief_service.compose_brief(
        request.title, request.client_name, baseline_reqs, baseline_questions, radar
    )
    for key in ("project_summary", "approval_note", "risk_summary", "assumptions"):
        saved = baseline_content.get(key)
        if saved and saved != auto_baseline.get(key):
            content[key] = saved
    if content["project_summary"] != auto_baseline.get("project_summary"):
        content["overview"] = content["project_summary"]
    existing_versions = [row.version for row in db.query(models.Brief).filter(models.Brief.request_id == request.id).all()]
    next_version = (max(existing_versions) if existing_versions else 0) + 1
    now = _now()
    brief = models.Brief(
        id=_uid(),
        request_id=request.id,
        analysis_id=baseline.analysis_id or analysis.id,
        version=next_version,
        sections_json=json.dumps(content, ensure_ascii=False),
        approved=True,
        updated_at=now,
        workspace_id=change_set.workspace_id,
        approved_by=getattr(ctx, "actor_label", "") or "",
        approved_by_user_id=getattr(ctx, "user_id", None),
        approved_at=now,
        parent_version=baseline.version,
        source="scope_change",
        change_set_id=change_set.id,
    )
    db.add(brief)
    db.flush()

    _upsert_analysis_requirements(db, analysis, request.id, new_reqs)
    payload = _loads(analysis.result_json, {})
    payload["questions"] = questions
    payload["brief"] = content
    analysis.result_json = json.dumps(payload, ensure_ascii=False)
    request.status = "approved"
    request.updated_at = now

    change_set.status = "approved"
    change_set.decided_by = getattr(ctx, "user_id", None)
    change_set.decided_at = now
    change_set.decision_reason = (reason or "").strip() or "Finalized with accepted item decisions."
    change_set.result_brief_id = brief.id
    change_set.result_version = next_version
    change_set.parent_version = baseline.version
    change_set.updated_at = now

    for item in items:
        if item.decision == "accepted":
            item.resulting_version = next_version
    db.query(models.ScopeChangeDecision).filter(
        models.ScopeChangeDecision.change_set_id == change_set.id,
        models.ScopeChangeDecision.decision == "accepted",
    ).update({models.ScopeChangeDecision.resulting_version_id: brief.id}, synchronize_session=False)

    # Any other pending change set built on the old baseline can no longer be applied.
    others = (
        db.query(models.ScopeChangeSet)
        .filter(
            models.ScopeChangeSet.request_id == request.id,
            models.ScopeChangeSet.id != change_set.id,
            models.ScopeChangeSet.status.in_(["proposed", "reviewing"]),
        )
        .all()
    )
    for other in others:
        if other.baseline_version < next_version:
            other.status = "superseded"
            other.updated_at = now
            other.decision_reason = f"Superseded by approved brief v{next_version} (change set {change_set.id})."

    from app.api.routes import _audit  # local import avoids a circular import at module load

    _audit(
        db,
        request.id,
        "scope_change_finalized",
        {
            "change_set_id": change_set.id,
            "baseline_version": baseline.version,
            "new_version": next_version,
            "accepted_item_ids": [i.id for i in accepted],
            "rejected_item_ids": [i.id for i in items if i.decision == "rejected"],
            "result_brief_id": brief.id,
        },
        ctx=ctx,
    )
    audit_log.record(
        db,
        workspace_id=change_set.workspace_id,
        project_id=change_set.project_id,
        action="scope_change_finalized",
        actor_user_id=getattr(ctx, "user_id", None),
        actor_label=getattr(ctx, "actor_label", "system"),
        target_type="brief",
        target_id=brief.id,
        detail={
            "change_set_id": change_set.id,
            "reason": change_set.decision_reason,
            "baseline_brief_id": baseline.id,
            "baseline_version": baseline.version,
            "new_version": next_version,
            "accepted_item_ids": [i.id for i in accepted],
            "rejected_item_ids": [i.id for i in items if i.decision == "rejected"],
        },
        commit=False,
    )
    db.commit()
    db.refresh(change_set)
    return change_set
