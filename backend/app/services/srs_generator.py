"""SRS document generation, validation, editing, approval and PDF export.

The generator is deterministic and baseline-driven.  It never invents measured
targets: missing information becomes a synchronized TBD item instead.
"""

from __future__ import annotations

import io
import json
import re
from typing import Any
from xml.sax.saxutils import escape

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app import models
from app.services import project_service as ps

REQUIRED_SECTIONS = [
    ("cover", "Cover Page"),
    ("toc", "Table of Contents"),
    ("revision_history", "Revision History"),
    ("1.1", "1.1 Purpose"),
    ("1.2", "1.2 Document Conventions"),
    ("1.3", "1.3 Intended Audience and Reading Suggestions"),
    ("1.4", "1.4 Product Scope"),
    ("1.5", "1.5 References"),
    ("2.1", "2.1 Product Perspective"),
    ("2.2", "2.2 Product Functions"),
    ("2.3", "2.3 User Classes and Characteristics"),
    ("2.4", "2.4 Operating Environment"),
    ("2.5", "2.5 Design and Implementation Constraints"),
    ("2.6", "2.6 User Documentation"),
    ("2.7", "2.7 Assumptions and Dependencies"),
    ("3.1", "3.1 User Interfaces"),
    ("3.2", "3.2 Hardware Interfaces"),
    ("3.3", "3.3 Software Interfaces"),
    ("3.4", "3.4 Communications Interfaces"),
    ("4", "4. System Features"),
    ("5.1", "5.1 Performance Requirements"),
    ("5.2", "5.2 Safety Requirements"),
    ("5.3", "5.3 Security Requirements"),
    ("5.4", "5.4 Software Quality Attributes"),
    ("5.5", "5.5 Business Rules"),
    ("6", "6. Other Requirements"),
    ("Appendix A", "Appendix A: Glossary"),
    ("Appendix B", "Appendix B: Analysis Models"),
    ("Appendix C", "Appendix C: To Be Determined List"),
]

SECTION_KEYWORDS = {
    "AUTH": ("login", "sign in", "sign up", "register", "account", "password", "authentication", "authorization"),
    "PAY": ("payment", "checkout", "cart", "billing", "invoice", "refund", "order"),
    "MEDIA": ("upload", "video", "image", "photo", "file", "attachment", "media", "audio"),
    "SEARCH": ("search", "filter", "sort", "browse", "catalog", "catalogue", "listing"),
    "NOTIF": ("notification", "alert", "email", "sms", "reminder", "push"),
    "REPORT": ("report", "dashboard", "analytics", "chart", "export", "statistics"),
    "ADMIN": ("admin", "manage", "management", "approve", "role", "permission"),
    "DATA": ("profile", "record", "data", "database", "history", "tracking", "progress"),
}

# Semantic validation patterns. These guard the SRS contract beyond structural
# completeness: an FR must be confirmed in-scope behaviour, actionable, backed by
# an exact quote, and free of invented providers, compliance claims, thresholds
# or privileged roles that the client never stated.
_EXCLUSION_TEXT_RE = re.compile(r"^\s*(?:excluded|out\s+of\s+scope|not\s+in\s+scope|exclusion)\b", re.I)
_VAGUE_FR_RE = re.compile(
    r"^(?:the\s+)?(?:app|application|system|site|website|product|platform)?\s*"
    r"(?:must|should)?\s*(?:be\s+)?"
    r"(?:fast|easy(?:\s+to\s+use)?|simple|modern|user[- ]friendly|scalable|secure|"
    r"responsive|intuitive|nice|good|better(?:\s+ux)?)[.!]?$",
    re.I,
)
_VAGUE_ACCEPTANCE_RE = re.compile(
    r"^(?:tbd|to\s+be\s+determined|n/?a|none|unknown|fast|easy(?:\s+to\s+use)?|simple|"
    r"modern|user[- ]friendly|good|nice|works?|working|ok(?:ay)?)[.!]?$",
    re.I,
)
_TBD_REF_RE = re.compile(r"\bTBD-\d+\b")
_THRESHOLD_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:%|ms|s|sec(?:onds?)?|min(?:utes?)?|hours?|days?|weeks?|"
    r"months?|users?|records?|requests?|rps|gb|mb|tb|transactions?)\b",
    re.I,
)
_PRIVILEGED_ROLE_RE = re.compile(r"\b(?:super\s*admin|superadmin|superuser|root\s+user)\b", re.I)
_UNSTATED_VENDOR_TERMS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (term, re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", re.I))
    for term in (
        "stripe", "razorpay", "paypal", "phonepe", "paytm", "braintree", "square",
        "aws", "azure", "gcp", "react", "angular", "vue", "node.js", "nodejs",
        "django", "flask", "postgres", "postgresql", "mysql", "mongodb", "redis",
        "docker", "kubernetes",
    )
)
_UNSTATED_COMPLIANCE_TERMS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (term, re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", re.I))
    for term in (
        "pci-dss", "pci dss", "gdpr", "hipaa", "iso 27001", "soc 2", "oauth", "jwt",
        "end-to-end encryption", "bank-grade security", "military-grade encryption",
    )
)


def _evidence_quotes(fr: dict[str, Any]) -> list[str]:
    quotes: list[str] = []
    for item in fr.get("evidence") or []:
        if isinstance(item, dict):
            quote = _text(item.get("quote"))
        else:
            quote = _text(item)
        if quote:
            quotes.append(quote)
    return quotes


def _is_human_approved_fr(fr: dict[str, Any]) -> bool:
    """True when a confirmed FR is grounded in a human-approved answer.

    Such a requirement intentionally has no source quote: the original request
    contained only a missing decision. Its approval provenance (answer, actor,
    timestamp, question) is kept separately and must not be replaced by a
    fabricated quotation.
    """
    if _text(fr.get("resolution_source")) != "question_answer":
        return False
    if str(fr.get("status") or "").upper() != "CONFIRMED":
        return False
    if _text(fr.get("human_answer")):
        return True
    return any(
        isinstance(item, dict) and _text(item.get("type")) == "human_approval" and _text(item.get("answer"))
        for item in (fr.get("evidence") or [])
    )


def _approval_evidence_text(fr: dict[str, Any]) -> str:
    if not _is_human_approved_fr(fr):
        return ""
    parts: list[str] = []
    for key in ("human_answer", "answer", "original_question", "question_text"):
        value = _text(fr.get(key))
        if value and value not in parts:
            parts.append(value)
    for item in fr.get("evidence") or []:
        if isinstance(item, dict) and _text(item.get("type")) == "human_approval":
            for key in ("answer", "question"):
                value = _text(item.get(key))
                if value and value not in parts:
                    parts.append(value)
    return " ".join(parts)


def _first_evidence_display(fr: dict[str, Any]) -> str:
    for item in fr.get("evidence") or []:
        if isinstance(item, dict):
            quote = _text(item.get("quote"))
            if quote:
                return quote
            if _text(item.get("type")) == "human_approval":
                answer = _text(item.get("answer")) or _text(fr.get("human_answer"))
                actor = _text(item.get("approved_by")) or _text(fr.get("approved_by"))
                if answer:
                    return f"Human-approved answer: {answer}" + (f" (by {actor})" if actor else "")
    if _is_human_approved_fr(fr):
        return f"Human-approved answer: {_text(fr.get('human_answer'))}"
    return "No exact quote stored"


def _is_excluded_fr(fr: dict[str, Any], exclusion_labels: set[str]) -> bool:
    if _is_exclusion(fr) or fr.get("out_of_scope") is True:
        return True
    if _text(fr.get("scope")).lower() in {"out_of_scope", "out-of-scope", "excluded", "not_applicable"}:
        return True
    statement = _text(fr.get("statement"))
    if _EXCLUSION_TEXT_RE.match(statement):
        return True
    label = _strip_excluded_prefix(statement).lower()
    return bool(label and label in exclusion_labels)


def _semantic_findings(frs: list[dict[str, Any]], content: dict[str, Any], tbd_ids: set[str]) -> dict[str, list[str]]:
    """Return human-readable semantic violations grouped by check name."""
    exclusion_labels: set[str] = set()
    for exc in content.get("exclusions") or []:
        if isinstance(exc, dict):
            raw = _text(exc.get("text")) or _text(exc.get("statement"))
        else:
            raw = _text(exc)
        label = _strip_excluded_prefix(raw).lower()
        if label:
            exclusion_labels.add(label)

    excluded_unresolved: list[str] = []
    not_actionable: list[str] = []
    unsupported: list[str] = []
    weak_acceptance: list[str] = []
    invented: list[str] = []

    for fr in frs:
        fr_id = _text(fr.get("id")) or "FR-UNIDENTIFIED"
        status = _text(fr.get("status")).upper()
        statement = _text(fr.get("statement"))
        quotes = _evidence_quotes(fr)
        approval_text = _approval_evidence_text(fr)
        evidence_text = " ".join(quotes + ([approval_text] if approval_text else []))

        if status != "CONFIRMED" or _is_excluded_fr(fr, exclusion_labels):
            excluded_unresolved.append(f"{fr_id} (status={status or 'missing'}, exclusion={_is_excluded_fr(fr, exclusion_labels)})")

        expected = _text(fr.get("expected_behavior"))
        if not statement or not re.search(r"\bshall\b", expected, flags=re.I) or _VAGUE_FR_RE.match(statement):
            not_actionable.append(fr_id)

        # A human-approved answer is valid grounding without a source quote.
        # Any other FR must carry an exact source quote.
        if not quotes and not _is_human_approved_fr(fr):
            unsupported.append(fr_id)

        acceptance = _text(fr.get("acceptance_criteria"))
        refs = _TBD_REF_RE.findall(acceptance)
        if refs:
            if any(ref not in tbd_ids for ref in refs):
                weak_acceptance.append(f"{fr_id} (unknown {', '.join(r for r in refs if r not in tbd_ids)})")
        elif not acceptance or len(acceptance) < 4 or _VAGUE_ACCEPTANCE_RE.match(acceptance):
            weak_acceptance.append(f"{fr_id} (not testable: {acceptance or 'empty'})")

        # Thresholds written into an FR must be traceable to that FR's exact
        # source quote; otherwise the SRS would be inventing a measured target.
        fr_text = " ".join([statement, expected, acceptance])
        for token in _THRESHOLD_RE.findall(fr_text):
            if token.lower() not in evidence_text.lower():
                invented.append(f"{fr_id} threshold '{token}'")
        for match in _PRIVILEGED_ROLE_RE.finditer(" ".join([statement, expected, acceptance])):
            if match.group(0).lower() not in evidence_text.lower():
                invented.append(f"{fr_id} role '{match.group(0)}'")

    evidence_parts = [
        part
        for fr in frs
        for part in (_evidence_quotes(fr) + ([_approval_evidence_text(fr)] if _approval_evidence_text(fr) else []))
    ]
    evidence_blob = " ".join(part.lower() for part in evidence_parts if part)
    # Scan only what the SRS asserts as functional requirements; open TBD
    # questions may legitimately mention candidate vendors or technologies.
    full_blob = json.dumps(
        [
            {
                key: fr.get(key)
                for key in (
                    "statement", "feature", "title", "description",
                    "expected_behavior", "acceptance_criteria",
                )
            }
            for fr in frs
        ],
        ensure_ascii=False,
    )
    for term, pattern in _UNSTATED_VENDOR_TERMS + _UNSTATED_COMPLIANCE_TERMS:
        if pattern.search(full_blob) and not pattern.search(evidence_blob):
            invented.append(f"unstated term '{term}'")

    return {
        "confirmed_in_scope": excluded_unresolved,
        "actionable": not_actionable,
        "evidence_supported": unsupported,
        "acceptance_testable_or_tbd": weak_acceptance,
        "invented_facts": invented,
    }


def _now() -> str:
    return ps.now()


def _deferred_answer(answer: Any) -> bool:
    """Same deferral rule as Plan Mode: 'Decide later' is not a decision."""
    from app.services.plan_mode import _is_deferred_answer

    return _is_deferred_answer(str(answer or ""))


def _category(statement: str) -> str:
    lower = statement.lower()
    for cat, words in SECTION_KEYWORDS.items():
        if any(word in lower for word in words):
            return cat
    return "GEN"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _actor_from(statement: str) -> str | None:
    lower = statement.lower()
    for actor in ("customer", "admin", "administrator", "teacher", "student", "driver", "restaurant", "client", "manager", "user", "member", "patient", "farmer"):
        if actor in lower:
            return actor.capitalize()
    return None


def _is_exclusion(req: dict[str, Any]) -> bool:
    if req.get("exclusion"):
        return True
    if str(req.get("type") or "").strip().lower() == "exclusion":
        return True
    # Scope-change resolutions are stored as type=feature with an explicit
    # "Out of scope:" statement prefix; older baselines may predate the
    # preserved exclusion flag, so recognise the same prefixes the semantic
    # validator rejects.
    return bool(_EXCLUSION_TEXT_RE.match(_text(req.get("statement"))))


def _is_confirmed(req: dict[str, Any]) -> bool:
    return req.get("status") == "confirmed" and not req.get("conflict_flag") and not _is_exclusion(req)


def _question_text(value: Any) -> str:
    text = _text(value)
    return re.sub(r"^(?:confirm|clarify|tbd)\s*:\s*", "", text, flags=re.I).strip()


def _norm_question(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def _strip_excluded_prefix(statement: str) -> str:
    text = _text(statement)
    return re.sub(r"^(?:excluded|out\s+of\s+scope|not\s+in\s+scope|exclusion)\s*:\s*", "", text, flags=re.I).strip() or text


def _tbd_section_for(req_type: str) -> str:
    if req_type in {"feature", "deliverable", "project_type", "acceptance_criterion"}:
        return "4"
    if req_type == "constraint":
        return "2.5"
    if req_type in {"decision", "missing_decision"}:
        return "2.7"
    if req_type == "responsibility":
        return "2.3"
    if req_type == "date":
        return "2.5"
    return "6"


_LINK_KEYS = (
    "source_requirement_ids", "requirement_ids", "requirement_id", "source_ids", "source_id",
    "linked_requirement_ids", "related_requirement_id", "parent_requirement_id",
    "target_requirement_id", "applies_to", "refers_to", "for_requirement", "requirement",
)


def _linked_ids(req: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    for key in _LINK_KEYS:
        value = req.get(key)
        if isinstance(value, str) and value.strip():
            found.add(value.strip())
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str) and item.strip():
                    found.add(item.strip())
                elif isinstance(item, dict) and _text(item.get("id")):
                    found.add(_text(item.get("id")))
    return found


def _find_acceptance(req: dict[str, Any], all_reqs: list[dict[str, Any]]) -> str | None:
    rid = _text(req.get("id"))
    if not rid:
        return None
    for other in all_reqs:
        if str(other.get("type") or "") != "acceptance_criterion":
            continue
        if not _is_confirmed(other):
            continue
        statement = _text(other.get("statement"))
        if not statement:
            continue
        if rid in _linked_ids(other):
            return statement
        if re.search(rf"(?<![A-Za-z0-9_-]){re.escape(rid)}(?![A-Za-z0-9_-])", statement):
            return statement
    return None


def build_srs_content(
    project: models.Project,
    baseline: models.ProjectBaseline,
    version: int,
    provider: str = "deterministic",
    model: str = "deterministic-v1",
) -> dict[str, Any]:
    try:
        snapshot = json.loads(baseline.snapshot_json or "{}")
    except ValueError:
        snapshot = {}
    if not isinstance(snapshot, dict):
        snapshot = {}
    reqs: list[dict[str, Any]] = [r for r in (snapshot.get("requirements") or []) if isinstance(r, dict)]
    findings: list[dict[str, Any]] = [f for f in (snapshot.get("findings") or []) if isinstance(f, dict)]
    answers: list[dict[str, Any]] = [a for a in (snapshot.get("answers") or []) if isinstance(a, dict)]
    questions: list[dict[str, Any]] = [q for q in (snapshot.get("questions") or []) if isinstance(q, dict)]
    raw_plan = snapshot.get("plan")
    plan: dict[str, Any] = raw_plan if isinstance(raw_plan, dict) else {}
    raw_plan_items = plan.get("items")
    plan_items: dict[str, Any] = raw_plan_items if isinstance(raw_plan_items, dict) else {}
    raw_original = snapshot.get("original_request")
    original: dict[str, Any] = raw_original if isinstance(raw_original, dict) else {}
    raw_project = snapshot.get("project")
    project_info: dict[str, Any] = raw_project if isinstance(raw_project, dict) else {}
    project_name = _text(project_info.get("name") or project.name or "Untitled project")
    # Date-level stamp (not a wall-clock timestamp) keeps repeat generation from
    # the same baseline byte-for-byte deterministic; precise timing lives on the
    # persisted SrsDocument row (created_at/updated_at).
    today = _now()[:10]

    tbd_items: list[dict[str, Any]] = []
    tbd_index: dict[str, str] = {}
    tbd_norm_index: dict[str, str] = {}
    open_tbd_ids: list[str] = []

    def _remember_open(tbd_id: str) -> None:
        if tbd_id and tbd_id not in open_tbd_ids:
            open_tbd_ids.append(tbd_id)

    def add_tbd(question: str, section: str, source: str = "baseline", category: str = "missing_information", track_open: bool = False) -> str:
        q = _question_text(question)
        if not q:
            return ""
        key = f"{q.lower()}||{section}"
        if key in tbd_index:
            tbd_id = tbd_index[key]
            if track_open:
                _remember_open(tbd_id)
            return tbd_id
        norm = _norm_question(q)
        if norm and norm in tbd_norm_index:
            tbd_id = tbd_norm_index[norm]
            tbd_index[key] = tbd_id
            if track_open:
                _remember_open(tbd_id)
            return tbd_id
        if norm:
            for existing_norm, existing_id in tbd_norm_index.items():
                if len(norm) >= 30 and len(existing_norm) >= 30 and (norm in existing_norm or existing_norm in norm):
                    tbd_index[key] = existing_id
                    if track_open:
                        _remember_open(existing_id)
                    return existing_id
        tbd_id = f"TBD-{len(tbd_items) + 1:03d}"
        tbd_index[key] = tbd_id
        if norm:
            tbd_norm_index[norm] = tbd_id
        tbd_items.append({
            "id": tbd_id, "question": q, "section": section,
            "source": source, "category": category, "status": "OPEN",
            "impact": "Requires client or owner confirmation before it becomes scope.",
        })
        if track_open:
            _remember_open(tbd_id)
        return tbd_id

    # Explicit exclusions are approved out-of-scope decisions. They are kept
    # separate from confirmed scope and never become functional requirements.
    exclusions_list: list[dict[str, Any]] = []
    seen_exclusions: set[str] = set()

    def add_exclusion(raw_text: Any, source_ids: list[Any] | None = None, evidence: list[dict[str, Any]] | None = None, origin: str = "baseline") -> None:
        raw = _text(raw_text)
        if not raw:
            return
        label = _strip_excluded_prefix(raw)
        norm = label.lower()
        if norm in seen_exclusions:
            return
        seen_exclusions.add(norm)
        exclusions_list.append({
            "text": label,
            "statement": raw if raw.lower().startswith("excluded:") else f"Excluded: {label}",
            "status": "NOT_APPLICABLE",
            "out_of_scope": True,
            "source_requirement_ids": [str(i) for i in (source_ids or []) if _text(i)],
            "evidence": evidence or [],
            "origin": origin,
        })

    def collect_exclusions(entries: Any, origin: str) -> None:
        for entry in entries or []:
            if isinstance(entry, dict):
                add_exclusion(
                    entry.get("text") or entry.get("statement") or entry.get("question"),
                    entry.get("source_requirement_ids") or entry.get("source_ids") or [],
                    entry.get("evidence") or [],
                    origin,
                )
            elif _text(entry):
                add_exclusion(entry, [], [], origin)

    # Partition requirements: only confirmed, non-excluded requirements form
    # committed scope. Everything unresolved stays TBD with a reference.
    feature_types = {"feature", "deliverable", "project_type"}
    nfr_types = {"constraint", "acceptance_criterion", "nonfunctional", "non_functional", "nfr"}
    non_feature_types = nfr_types | {"date", "responsibility", "decision", "missing_decision"}
    confirmed_features: list[dict[str, Any]] = []
    unconfirmed_features: list[dict[str, Any]] = []
    confirmed_constraints: list[dict[str, Any]] = []
    unconfirmed_constraints: list[dict[str, Any]] = []
    req_tbd_map: dict[int, str] = {}

    # Open questions, ambiguity findings and plan TBDs are missing decisions,
    # never confirmed scope. Answers recorded by a human settle the question
    # and its linked finding; those items must never reappear as open TBDs.
    # Histories are append-only, so only the latest answer per question counts:
    # an earlier concrete answer must not win over a later correction or
    # deferral.
    latest_answers_by_key: dict[str, dict[str, Any]] = {}
    for answer in answers:
        if not isinstance(answer, dict):
            continue
        qid = _text(answer.get("question_id"))
        key = qid or _text(answer.get("question")).casefold()
        if key:
            latest_answers_by_key[key] = answer
    answered_qids = {
        str(a.get("question_id")) for a in latest_answers_by_key.values()
        if a.get("answer") and a.get("question_id") and not _deferred_answer(a.get("answer"))
    }

    def _question_is_answered(q: dict[str, Any]) -> bool:
        qid = str(q.get("id") or "")
        if qid and qid in answered_qids:
            return True
        q_answer = _text(q.get("answer"))
        if q_answer and not _deferred_answer(q_answer):
            return True
        if _deferred_answer(q_answer):
            return False
        if q.get("resolved"):
            return True
        return str(q.get("status") or "").strip().lower() in {"resolved", "answered", "closed"}

    open_questions = [
        q for q in questions
        if not _question_is_answered(q) and _question_text(q.get("text") or q.get("question"))
    ]
    answered_finding_ids = {
        str(q.get("finding_id") or "")
        for q in questions
        if q.get("finding_id") and _question_is_answered(q)
    }

    def _finding_tbd_text(finding: dict[str, Any]) -> str:
        fq = _question_text(finding.get("clarification_question"))
        if fq:
            return fq
        ftype = str(finding.get("type") or "finding").strip().lower()
        if ftype in {"conflict", "ambiguity", "missing_decision", "vague_term", "acceptance_gap"}:
            return _question_text(finding.get("issue") or finding.get("title"))
        return ""

    def _finding_is_open(finding: dict[str, Any]) -> bool:
        if finding.get("resolved") is True or _text(finding.get("resolution")):
            return False
        if str(finding.get("status") or "").strip().lower() in {"resolved", "dismissed", "closed"}:
            return False
        fid = str(finding.get("id") or "")
        return not (fid and fid in answered_finding_ids)

    open_findings = [
        finding for finding in findings
        if _finding_is_open(finding) and _finding_tbd_text(finding)
    ]
    question_text_by_finding: dict[str, str] = {}
    for q in open_questions:
        fid = str(q.get("finding_id") or "")
        text = _question_text(q.get("text") or q.get("question"))
        if fid and text and fid not in question_text_by_finding:
            question_text_by_finding[fid] = text
    finding_text_by_id: dict[str, str] = {}
    for finding in open_findings:
        fid = str(finding.get("id") or "")
        text = _finding_tbd_text(finding)
        if fid and text and fid not in finding_text_by_id:
            finding_text_by_id[fid] = text
    preferred_text_by_finding = {**finding_text_by_id, **question_text_by_finding}
    emitted_finding_ids: set[str] = set()

    for req in reqs:
        statement = _text(req.get("statement"))
        if not statement:
            continue
        evidence = []
        if req.get("quote"):
            evidence.append({"quote": req.get("quote"), "start_char": req.get("start_char", -1), "end_char": req.get("end_char", -1)})
        rtype = str(req.get("type") or "feature").strip().lower()
        rid = _text(req.get("id"))
        if _is_exclusion(req):
            add_exclusion(statement, [rid] if rid else [], evidence, origin="requirement")
            continue
        # A confirmed decision answered by a human is committed in-scope
        # behaviour even though its baseline type was "decision"; without this
        # the approved answer would vanish from product scope and Section 4.
        human_approved = (
            _text(req.get("resolution_source")) == "question_answer"
            and str(req.get("status") or "").strip().lower() == "confirmed"
        )
        is_feature_like = rtype in feature_types or rtype not in non_feature_types or human_approved
        if _is_confirmed(req):
            if is_feature_like:
                confirmed_features.append(req)
            elif rtype == "constraint":
                confirmed_constraints.append(req)
            continue
        if req.get("conflict_flag"):
            category = "conflict"
            question = f"Resolve conflicting statements for requirement: {statement}"
        elif rtype in {"decision", "missing_decision"} or req.get("status") == "missing":
            category = "missing_decision"
            question = statement
        else:
            category = "unconfirmed_requirement"
            question = statement
        # One unresolved decision shared by a requirement, an open question and
        # its finding must produce one TBD, preferring the actionable question.
        linked_open_fids = [
            str(fid) for fid in (req.get("finding_ids") or [])
            if str(fid) in preferred_text_by_finding
        ]
        if linked_open_fids:
            text = preferred_text_by_finding[linked_open_fids[0]]
            source = "question" if linked_open_fids[0] in question_text_by_finding else "finding"
            tbd_id = add_tbd(
                text, _tbd_section_for(rtype), source=source,
                category=category, track_open=True,
            )
            emitted_finding_ids.update(linked_open_fids)
        else:
            tbd_id = add_tbd(
                question, _tbd_section_for(rtype), source="requirement",
                category=category, track_open=True,
            )
        req_tbd_map[id(req)] = tbd_id
        if is_feature_like:
            unconfirmed_features.append(req)
        elif rtype == "constraint":
            unconfirmed_constraints.append(req)

    collect_exclusions(snapshot.get("exclusions"), "baseline")
    collect_exclusions(plan_items.get("exclusions"), "approved_plan")

    for q in open_questions:
        qid = str(q.get("id") or "")
        fid = str(q.get("finding_id") or "")
        if fid and fid in emitted_finding_ids:
            continue
        text = _question_text(q.get("text") or q.get("question"))
        if text:
            tbd_id = add_tbd(text, "2.7", source="question", category="open_question", track_open=True)
            if fid:
                emitted_finding_ids.add(fid)
    for finding in open_findings:
        fid = str(finding.get("id") or "")
        if fid and fid in emitted_finding_ids:
            continue
        ftype = str(finding.get("type") or "finding").strip().lower()
        text = _finding_tbd_text(finding)
        if text:
            add_tbd(text, "2.7", source="finding", category=ftype, track_open=True)
            if fid:
                emitted_finding_ids.add(fid)
    for item in plan_items.get("unresolved_tbd") or []:
        if isinstance(item, dict):
            text = _question_text(item.get("text") or item.get("question"))
            if text:
                add_tbd(text, "2.7", source="approved_plan", category="unresolved_tbd", track_open=True)
        elif _text(item):
            add_tbd(item, "2.7", source="approved_plan", category="unresolved_tbd", track_open=True)

    # Client-confirmed answers are decisions. Dependencies/assumptions are
    # PROPOSED until the owner confirms them; the two lists are kept separate.
    decisions: list[dict[str, Any]] = []
    assumptions: list[dict[str, Any]] = []
    seen_decision: set[str] = set()
    seen_assumption: set[str] = set()

    def add_decision(text: str, source: str) -> None:
        norm = text.lower()
        if text and norm not in seen_decision:
            seen_decision.add(norm)
            decisions.append({"text": text, "status": "CLIENT_CONFIRMED", "source": source})

    def add_assumption(text: str, source: str) -> None:
        norm = text.lower()
        if text and norm not in seen_assumption:
            seen_assumption.add(norm)
            assumptions.append({"text": text, "status": "PROPOSED", "source": source})

    # A human-approved requirement is the final authority for its question,
    # even if an older snapshot still contains a superseded answer row.
    requirement_answers: dict[str, tuple[str, str]] = {}
    for req in reqs:
        if not isinstance(req, dict):
            continue
        qid = _text(req.get("resolved_question_id"))
        human_answer = _text(req.get("human_answer") or req.get("answer"))
        if (
            qid
            and human_answer
            and _text(req.get("resolution_source")) == "question_answer"
            and str(req.get("status") or "").strip().lower() == "confirmed"
            and not _deferred_answer(human_answer)
        ):
            requirement_answers[qid] = (
                _text(req.get("original_question") or req.get("question_text") or req.get("original_statement")),
                human_answer,
            )

    current_answer_by_question: dict[str, str] = {}
    for key, raw_answer in latest_answers_by_key.items():
        answer_item = dict(raw_answer)
        qid = _text(answer_item.get("question_id"))
        if qid and qid in requirement_answers:
            question, human_answer = requirement_answers[qid]
            if question:
                answer_item["question"] = question
            answer_item["answer"] = human_answer
        q, a = _text(answer_item.get("question")), _text(answer_item.get("answer"))
        if a and not _deferred_answer(a):
            add_decision(f"{q} -> {a}" if q else a, "client_answer")
            if q:
                current_answer_by_question[q.casefold()] = a
    for dep in snapshot.get("dependencies") or []:
        if isinstance(dep, dict):
            dep_text = _text(dep.get("explanation") or dep.get("to_decision") or dep.get("from_requirement"))
        else:
            dep_text = _text(dep)
        if dep_text:
            add_assumption(dep_text, "dependency_analysis")
    for item in plan_items.get("assumptions_dependencies") or []:
        if not isinstance(item, dict):
            continue
        item_text = _question_text(item.get("text") or item.get("statement") or "")
        if not item_text:
            continue
        item_status = str(item.get("status") or "PROPOSED").strip().upper()
        item_id = str(item.get("id") or "")
        if item_status == "CLIENT_CONFIRMED":
            # Only plan-level decisions (DEC-*) belong in the decisions list;
            # PLAN-REQ-* entries are requirement echoes already handled above.
            if item_id.startswith("DEC-") or not item.get("source_requirement_ids"):
                question_part, sep, answer_part = item_text.partition("->")
                if sep:
                    current = current_answer_by_question.get(question_part.strip().casefold())
                    if current is not None and current.casefold() != answer_part.strip().casefold():
                        # Stale plan decision superseded by a later approved answer.
                        continue
                if not _deferred_answer(answer_part):
                    add_decision(item_text, "approved_plan")
        elif item_status == "TBD":
            add_tbd(item_text, "2.7", source="approved_plan", category="unresolved_tbd", track_open=True)
        else:
            add_assumption(item_text, "approved_plan")

    sections: list[dict[str, Any]] = []

    def add_section(sid: str, number: str, title: str, status: str, blocks: list[dict[str, Any]]) -> None:
        sections.append({"id": sid, "number": number, "title": title, "status": status, "blocks": blocks})

    # Cover and front matter -------------------------------------------------
    add_section("cover", "", "Cover Page", "CONFIRMED", [
        {"type": "paragraph", "text": f"Software Requirements Specification for {project_name}", "status": "CONFIRMED"},
        {"type": "table", "headers": ["Field", "Value"], "rows": [
            ["Document", "Software Requirements Specification (SRS)"],
            ["Project", project_name],
            ["Version", f"{version}.0"],
            ["Date", today],
            ["Source baseline", f"v{baseline.version} (approved {baseline.approved_at})"],
            ["Approved by", baseline.approved_by],
            ["Status", "DRAFT"],
        ]},
    ])
    add_section("toc", "", "Table of Contents", "CONFIRMED", [
        {"type": "table", "headers": ["Section", "Title"], "rows": []},
    ])
    add_section("revision_history", "", "Revision History", "CONFIRMED", [
        {"type": "table", "headers": ["Name", "Date", "Reason For Changes", "Version"], "rows": [
            [baseline.approved_by, today, f"Generated from approved baseline v{baseline.version}", f"{version}.0"],
        ]},
    ])

    # 1 Introduction ---------------------------------------------------------
    add_section("1.1", "1.1", "1.1 Purpose", "CONFIRMED", [
        {"type": "paragraph", "text": f"This document specifies the requirements for {project_name}. It is derived only from the approved project baseline v{baseline.version} and the original client request.", "status": "CONFIRMED"},
    ])
    add_section("1.2", "1.2", "1.2 Document Conventions", "CONFIRMED", [
        {"type": "paragraph", "text": "Requirement statements use 'shall' for mandatory behaviour. Every item carries a status: CLIENT_CONFIRMED (stated by the client), CONFIRMED (validated against an exact source quote), PROPOSED (team/AI recommendation awaiting approval), TBD (unresolved, tracked in Appendix C) or NOT_APPLICABLE. Functional requirements use stable IDs of the form FR-<CATEGORY>-<NNN>; TBD items use TBD-NNN and are cross-referenced from the section that needs them. Priorities are High, Medium or Low and are inherited by sub-items unless stated otherwise.", "status": "CONFIRMED"},
    ])
    add_section("1.3", "1.3", "1.3 Intended Audience and Reading Suggestions", "CONFIRMED", [
        {"type": "paragraph", "text": "This SRS is written for project owners and business stakeholders (Sections 1 and 2), developers and architects (Sections 3 and 4), testers and QA engineers (Section 4 and Appendix B), and operations/security reviewers (Section 5). Readers new to the project should read Section 1, then Section 2, then the feature requirements in Section 4. Appendix C lists every unresolved item and should be checked before implementation planning.", "status": "CONFIRMED"},
    ])
    scope_items = [{"text": _text(r.get("statement")), "status": "CONFIRMED"} for r in confirmed_features]
    scope_blocks: list[dict[str, Any]] = []
    if scope_items:
        scope_blocks.append({"type": "list", "items": scope_items})
    else:
        scope_tid = add_tbd("What is the confirmed product scope?", "1.4")
        scope_blocks.append({"type": "paragraph", "text": f"No product scope is confirmed in the approved baseline ({scope_tid}).", "status": "TBD"})
    if exclusions_list:
        scope_blocks.append({"type": "list", "items": [
            {
                "text": f"Out of scope (client exclusion): {e['statement']}"
                + (f" [source: {', '.join(e['source_requirement_ids'])}]" if e["source_requirement_ids"] else ""),
                "status": "NOT_APPLICABLE",
            }
            for e in exclusions_list
        ]})
    add_section("1.4", "1.4", "1.4 Product Scope", "CONFIRMED" if scope_items else "TBD", scope_blocks)
    add_section("1.5", "1.5", "1.5 References", "CONFIRMED", [
        {"type": "table", "headers": ["Reference", "Description"], "rows": [
            [f"Baseline v{baseline.version}", f"Approved project baseline ({baseline.id})"],
            ["Original request", f"Request {original.get('request_id') or project.request_id or 'n/a'} — immutable source text"],
        ]},
    ])

    # 2 Overall description --------------------------------------------------
    project_type_reqs = [r for r in confirmed_features if str(r.get("type") or "").strip().lower() == "project_type"]
    if project_type_reqs:
        type_text = _text(project_type_reqs[0].get("statement"))
        add_section("2.1", "2.1", "2.1 Product Perspective", "CONFIRMED", [
            {"type": "paragraph", "text": f"{project_name} is a {type_text} project, as confirmed in approved baseline v{baseline.version}.", "status": "CONFIRMED"},
        ])
    else:
        perspective_tid = add_tbd("What type of product or system is being built?", "2.1")
        add_section("2.1", "2.1", "2.1 Product Perspective", "TBD", [
            {"type": "paragraph", "text": f"The product category and perspective are not confirmed ({perspective_tid}).", "status": "TBD"},
        ])
    product_blocks: list[dict[str, Any]] = []
    if confirmed_features:
        product_blocks.append({"type": "list", "items": [
            {"text": _text(r.get("statement")), "status": "CONFIRMED"} for r in confirmed_features
        ]})
    else:
        functions_tid = add_tbd("Which product functions are in scope?", "2.2")
        product_blocks.append({"type": "paragraph", "text": f"No product functions are confirmed ({functions_tid}).", "status": "TBD"})
    if unconfirmed_features:
        product_blocks.append({"type": "list", "items": [
            {"text": f"{req_tbd_map.get(id(r), 'TBD')}: {_text(r.get('statement'))} (unconfirmed; not in confirmed scope)", "status": "TBD"}
            for r in unconfirmed_features
        ]})
    add_section("2.2", "2.2", "2.2 Product Functions", "CONFIRMED" if confirmed_features and not unconfirmed_features else "TBD", product_blocks)
    roles = snapshot.get("roles") or []
    role_rows = []
    for idx, role in enumerate(roles, 1):
        if isinstance(role, dict):
            role_name = _text(role.get("name")) or f"Role {idx}"
            role_desc = _text(role.get("description") or role.get("responsibility"))
            role_confirmed = bool(role.get("quote")) or str(role.get("status") or "").strip().lower() in {"confirmed", "client_confirmed"}
            if role_confirmed:
                role_rows.append([role_name, role_desc or "Confirmed in client brief", "CLIENT_CONFIRMED"])
            else:
                role_rows.append([role_name, role_desc or "Mentioned in baseline; awaiting confirmation", "PROPOSED"])
        elif _text(role):
            role_rows.append([_text(role), "Mentioned in baseline; awaiting confirmation", "PROPOSED"])
    if not role_rows:
        tid = add_tbd("Which user classes/personas must the system support?", "2.3")
        role_rows.append(["TBD", f"User classes are not confirmed ({tid}).", "TBD"])
    roles_section_status = (
        "PROPOSED" if any(row[2] == "PROPOSED" for row in role_rows)
        else ("CONFIRMED" if any(row[2] == "CLIENT_CONFIRMED" for row in role_rows) else "TBD")
    )
    add_section("2.3", "2.3", "2.3 User Classes and Characteristics", roles_section_status, [
        {"type": "table", "headers": ["User class", "Characteristics", "Status"], "rows": role_rows},
    ])
    add_section("2.4", "2.4", "2.4 Operating Environment", "TBD", [
        {"type": "paragraph", "text": f"Operating environment is not confirmed in the baseline ({add_tbd('Which browsers, devices, operating systems and hosting environments must be supported?', '2.4')}).", "status": "TBD"},
    ])
    constraint_items = [{"text": _text(r.get("statement")), "status": "CONFIRMED"} for r in confirmed_constraints]
    if not constraint_items:
        constraint_tid = add_tbd("What technical or business constraints apply?", "2.5")
        constraint_items.append({"text": f"No technical constraints are confirmed ({constraint_tid}).", "status": "TBD"})
    for req in unconfirmed_constraints:
        constraint_items.append({
            "text": f"{_text(req.get('statement'))} (unconfirmed; {req_tbd_map.get(id(req), 'TBD')})",
            "status": "TBD",
        })
    add_section("2.5", "2.5", "2.5 Design and Implementation Constraints", "CONFIRMED" if confirmed_constraints and not unconfirmed_constraints else "TBD", [
        {"type": "list", "items": constraint_items},
    ])
    add_section("2.6", "2.6", "2.6 User Documentation", "TBD", [
        {"type": "paragraph", "text": f"User documentation deliverables are not confirmed ({add_tbd('What user documentation and training materials are required?', '2.6')}).", "status": "TBD"},
    ])
    assumption_blocks: list[dict[str, Any]] = []
    if decisions:
        assumption_blocks.append({"type": "paragraph", "text": "Client-confirmed decisions (recorded answers from the approved baseline):", "status": "CLIENT_CONFIRMED"})
        assumption_blocks.append({"type": "list", "items": [
            {"text": d["text"], "status": "CLIENT_CONFIRMED"} for d in decisions
        ]})
    if assumptions:
        assumption_blocks.append({"type": "paragraph", "text": "Assumptions and dependencies proposed by analysis or the team (PROPOSED; awaiting owner confirmation, not confirmed scope):", "status": "PROPOSED"})
        assumption_blocks.append({"type": "list", "items": [
            {"text": a["text"], "status": "PROPOSED"} for a in assumptions
        ]})
    open_items = [t for t in tbd_items if t["id"] in open_tbd_ids]
    if open_items:
        assumption_blocks.append({"type": "paragraph", "text": "Open or missing decisions (TBD; not confirmed scope):", "status": "TBD"})
        assumption_blocks.append({"type": "list", "items": [
            {"text": f"{t['id']}: {t['question']}", "status": "TBD"} for t in open_items
        ]})
    if not assumption_blocks:
        assumption_tid = add_tbd("What assumptions and external dependencies does the project rely on?", "2.7")
        assumption_blocks.append({"type": "paragraph", "text": f"No assumptions or dependencies are confirmed ({assumption_tid}).", "status": "TBD"})
    assumptions_section_status = (
        "TBD" if open_items else ("PROPOSED" if assumptions else ("CONFIRMED" if decisions else "TBD"))
    )
    add_section("2.7", "2.7", "2.7 Assumptions and Dependencies", assumptions_section_status, assumption_blocks)

    # 3 External interfaces --------------------------------------------------
    add_section("3.1", "3.1", "3.1 User Interfaces", "PROPOSED", [
        {"type": "paragraph", "text": "User-interface pages are derived from confirmed features and remain proposed until approved by the owner.", "status": "PROPOSED"},
        {"type": "list", "items": [
            {"text": f"Screen for: {_text(r.get('statement'))}", "status": "PROPOSED"} for r in confirmed_features[:12]
        ] or [{"text": "No UI requirements are confirmed.", "status": "TBD"}]},
    ])
    add_section("3.2", "3.2", "3.2 Hardware Interfaces", "TBD", [
        {"type": "paragraph", "text": f"No hardware interfaces are confirmed ({add_tbd('Are any hardware devices or sensors required?', '3.2')}).", "status": "TBD"},
    ])
    add_section("3.3", "3.3", "3.3 Software Interfaces", "TBD", [
        {"type": "paragraph", "text": f"External software integrations are not confirmed ({add_tbd('Which external services or software systems must be integrated?', '3.3')}).", "status": "TBD"},
    ])
    add_section("3.4", "3.4", "3.4 Communications Interfaces", "TBD", [
        {"type": "paragraph", "text": f"Communication protocols, APIs and notification channels are not confirmed ({add_tbd('Which communication interfaces, protocols or notification channels are required?', '3.4')}).", "status": "TBD"},
    ])

    # 4 System features and functional requirements -------------------------
    functional_requirements: list[dict[str, Any]] = []
    feature_blocks: list[dict[str, Any]] = []
    counters: dict[str, int] = {}
    acceptance_reqs = [r for r in reqs if str(r.get("type") or "") == "acceptance_criterion"]
    for idx, req in enumerate(confirmed_features, 1):
        statement = _text(req.get("statement"))
        if not statement:
            continue
        category = _category(statement)
        counters[category] = counters.get(category, 0) + 1
        fr_id = f"FR-{category}-{counters[category]:03d}"
        status = "CONFIRMED"
        actor = _actor_from(statement)
        actor_value = actor or f"TBD ({add_tbd(f'Who is the primary actor for: {statement}?', f'4.{idx}')})"
        acceptance = _find_acceptance(req, acceptance_reqs)
        acceptance_value = acceptance or f"TBD ({add_tbd(f'What measurable acceptance criteria apply to: {statement}?', f'4.{idx}')})"
        trigger_value = f"User or system initiates: {statement}"
        input_value = f"Inputs required to perform: {statement}"
        output_value = f"Expected observable result of: {statement}"
        pre_value = "None confirmed"
        post_value = f"Requirement '{statement}' is satisfied and evidenced"
        human_approved = _text(req.get("resolution_source")) == "question_answer"
        approval_answer = _text(req.get("human_answer") or req.get("answer") or statement) if human_approved else ""
        approval_question = _text(
            req.get("original_question") or req.get("question_text") or req.get("original_statement")
        ) if human_approved else ""
        evidence = []
        if req.get("quote"):
            evidence.append({"quote": req.get("quote"), "start_char": req.get("start_char", -1), "end_char": req.get("end_char", -1)})
        if human_approved:
            # The original request contained a missing decision, not a quotable
            # statement. Record the human approval itself as the grounding so
            # the SRS never fabricates a source quote.
            evidence.append({
                "type": "human_approval",
                "answer": approval_answer,
                "approved_by": _text(req.get("approved_by")),
                "approved_at": _text(req.get("approved_at")),
                "question_id": _text(req.get("resolved_question_id")),
                "question": approval_question,
                "resolution_source": "question_answer",
            })
        fr = {
            "id": fr_id,
            "statement": statement,
            "feature": statement,
            "title": statement,
            "description": statement,
            "priority": req.get("priority") or "should",
            "actor": actor_value,
            "trigger": trigger_value,
            "input": input_value,
            "output": output_value,
            "preconditions": pre_value,
            "postconditions": post_value,
            "expected_behavior": f"The system shall support: {statement.rstrip('. ')}.",
            "acceptance_criteria": acceptance_value,
            "status": status,
            "approval_state": "APPROVED_BASELINE",
            "source_requirement_ids": [str(req.get("id") or f"REQ-{idx}")],
            "evidence": evidence,
            "section": f"4.{idx}",
            "resolution_source": _text(req.get("resolution_source")),
            "human_answer": approval_answer,
            "evidence_status": _text(req.get("evidence_status")),
            "approved_by": _text(req.get("approved_by")),
            "approved_at": _text(req.get("approved_at")),
            "resolved_question_id": _text(req.get("resolved_question_id")),
            "original_question": approval_question,
            "original_statement": _text(req.get("original_statement")),
        }
        functional_requirements.append(fr)
        description_rows = [
            ["Description", statement],
            ["Priority", fr["priority"]],
            ["Status", status],
            ["Source requirement", ", ".join(fr["source_requirement_ids"])],
        ]
        if human_approved:
            description_rows.append(["Human-approved answer", approval_answer])
            if approval_question:
                description_rows.append(["Original question", approval_question])
            if fr["approved_by"] or fr["approved_at"]:
                description_rows.append([
                    "Approved by",
                    " · ".join(part for part in (fr["approved_by"], fr["approved_at"]) if part),
                ])
        feature_blocks.append({
            "type": "subsection",
            "number": f"4.{idx}",
            "title": statement,
            "status": status,
            "blocks": [
                {"type": "table", "caption": "Description and Priority", "headers": ["Attribute", "Value"], "rows": description_rows},
                {"type": "table", "caption": "Stimulus/Response Sequences", "headers": ["Stimulus / Response", "Value"], "rows": [
                    ["Actor", actor_value],
                    ["Trigger", trigger_value],
                    ["Input", input_value],
                    ["Output", output_value],
                    ["Preconditions", pre_value],
                    ["Postconditions", post_value],
                ]},
                {"type": "table", "caption": "Functional Requirements", "headers": ["Functional requirement", "Specification"], "rows": [
                    [fr_id, fr["expected_behavior"]],
                    ["Acceptance criteria", acceptance_value],
                    ["Approval state", fr["approval_state"]],
                    ["Evidence", _first_evidence_display(fr)],
                ]},
            ],
        })
    if not feature_blocks:
        tid = add_tbd("Which system features and functional requirements are in scope?", "4")
        feature_blocks.append({"type": "paragraph", "text": f"No system features are confirmed in the baseline ({tid}).", "status": "TBD"})
    if unconfirmed_features:
        feature_blocks.append({
            "type": "list",
            "items": [
                {"text": f"{req_tbd_map.get(id(r), 'TBD')}: {_text(r.get('statement'))} (unconfirmed requirement; not in confirmed scope)", "status": "TBD"}
                for r in unconfirmed_features
            ],
        })
    add_section("4", "4", "4. System Features", "CONFIRMED" if functional_requirements and not unconfirmed_features else "TBD", feature_blocks)

    # 5 Nonfunctional requirements ------------------------------------------
    nfr_candidates = [
        r for r in reqs
        if str(r.get("type") or "").strip().lower() in nfr_types
        and not _is_exclusion(r)
        and _text(r.get("statement"))
    ]

    def nfr_block(label: str, keywords: tuple[str, ...], sid: str, tbd_question: str) -> list[dict[str, Any]]:
        matched = []
        seen_statements: set[str] = set()
        for req in nfr_candidates:
            raw_statement = _text(req.get("statement"))
            statement = raw_statement.lower()
            if statement in seen_statements or not any(k in statement for k in keywords):
                continue
            seen_statements.add(statement)
            confirmed = _is_confirmed(req)
            matched.append({
                "text": f"{raw_statement} ({'CONFIRMED' if confirmed else 'TBD'})",
                "status": "CONFIRMED" if confirmed else "TBD",
            })
        if not matched:
            tid = add_tbd(tbd_question, sid)
            matched.append({"text": f"No measured {label} target is confirmed ({tid}).", "status": "TBD"})
        return matched

    nfr_perf = nfr_block("performance", ("fast", "performance", "speed", "latency", "load", "scalable", "responsive", "second", "millisecond", "throughput", "uptime", "response time"), "5.1", "What measurable performance targets (latency, throughput, load) are required?")
    nfr_safety = nfr_block("safety", ("safe", "safety", "privacy", "compliance", "backup", "recovery", "availability"), "5.2", "What safety, privacy, backup and recovery requirements apply?")
    nfr_security = nfr_block("security", ("secure", "security", "encrypt", "authentication", "authorization", "role", "access"), "5.3", "What measurable security requirements and access controls are required?")
    nfr_quality = nfr_block("quality", ("quality", "reliable", "maintainable", "accessible", "usability", "easy", "compatible"), "5.4", "What measurable software quality attributes are required?")
    nfr_business = nfr_block("business rules", ("business rule", "policy", "approval", "approve", "only", "must not", "shall not", "cannot", "prohibited"), "5.5", "Which business rules and approval policies must the system enforce?")
    def nfr_status(items: list[dict[str, Any]]) -> str:
        return "CONFIRMED" if items and all(i["status"] == "CONFIRMED" for i in items) else "TBD"

    add_section("5.1", "5.1", "5.1 Performance Requirements", nfr_status(nfr_perf), [{"type": "list", "items": nfr_perf}])
    add_section("5.2", "5.2", "5.2 Safety Requirements", nfr_status(nfr_safety), [{"type": "list", "items": nfr_safety}])
    add_section("5.3", "5.3", "5.3 Security Requirements", nfr_status(nfr_security), [{"type": "list", "items": nfr_security}])
    add_section("5.4", "5.4", "5.4 Software Quality Attributes", nfr_status(nfr_quality), [{"type": "list", "items": nfr_quality}])
    add_section("5.5", "5.5", "5.5 Business Rules", nfr_status(nfr_business), [{"type": "list", "items": nfr_business}])

    # 6 Other requirements ---------------------------------------------------
    add_section("6", "6", "6. Other Requirements", "TBD", [
        {"type": "paragraph", "text": f"No additional requirements beyond the baseline are confirmed ({add_tbd('Are there any additional legal, regulatory, localization or operational requirements?', '6')}).", "status": "TBD"},
    ])

    # Appendices -------------------------------------------------------------
    glossary_terms = [
        ["SRS", "Software Requirements Specification (this document)"],
        ["FR", "Functional Requirement, identified as FR-<CATEGORY>-<NNN>"],
        ["Baseline", f"Immutable approved project snapshot v{baseline.version}"],
        ["Functional requirement", "A testable behaviour the system shall provide"],
        ["TBD", "Unresolved item tracked in Appendix C"],
        ["Proposed", "Team/AI recommendation awaiting owner approval"],
    ]
    for role in roles:
        name = role.get("name") if isinstance(role, dict) else role
        if _text(name):
            glossary_terms.append([_text(name), "User role mentioned in the client brief"])
    add_section("Appendix A", "Appendix A", "Appendix A: Glossary", "CONFIRMED", [
        {"type": "table", "headers": ["Term", "Definition"], "rows": glossary_terms},
    ])
    trace_rows = [
        [fr["id"], ", ".join(fr["source_requirement_ids"]), fr["status"], fr["section"], _first_evidence_display(fr)]
        for fr in functional_requirements
    ]
    add_section("Appendix B", "Appendix B", "Appendix B: Analysis Models", "CONFIRMED" if trace_rows else "TBD", [
        {"type": "paragraph", "text": "Requirement-to-SRS traceability table. Diagrams are omitted unless an approved architecture model exists.", "status": "PROPOSED"},
        {"type": "table", "headers": ["SRS ID", "Source requirement", "Status", "Section", "Evidence"], "rows": trace_rows or [["—", "—", "TBD", "—", "No functional requirements confirmed"]]},
    ])
    tbd_rows = [[t["id"], t["question"], t["section"], t["status"]] for t in tbd_items]
    add_section("Appendix C", "Appendix C", "Appendix C: To Be Determined List", "TBD" if tbd_rows else "CONFIRMED", [
        {"type": "table", "headers": ["TBD ID", "Question / unresolved item", "Section", "Status"], "rows": tbd_rows or [["—", "No TBD items recorded", "—", "—"]]},
    ])

    # Fill the TOC only after every section exists so it lists the full document.
    toc_section = next((s for s in sections if s.get("id") == "toc"), None)
    if toc_section is not None:
        toc_section["blocks"] = [{
            "type": "table",
            "headers": ["Section", "Title"],
            "rows": [[s["number"] or "—", s["title"]] for s in sections],
        }]

    content: dict[str, Any] = {
        "meta": {
            "project_id": project.id,
            "project_name": project_name,
            "baseline_id": baseline.id,
            "baseline_version": baseline.version,
            "version": version,
            "date": today,
            "status": "draft",
            "provider": provider,
            "model": model,
            "approved_by": baseline.approved_by,
            "generated_at": today,
        },
        "sections": sections,
        "functional_requirements": functional_requirements,
        "tbd_list": tbd_items,
        "exclusions": exclusions_list,
        "decisions": decisions,
        "assumptions": assumptions,
        "traceability": [
            {
                "srs_requirement_id": fr["id"],
                "source_requirement_ids": fr["source_requirement_ids"],
                "section": fr["section"],
                "evidence": fr["evidence"],
                "prompt_group": None,
                "test_case_id": f"TC-{fr['id']}",
                "status": "TRACED_TO_SOURCE",
            }
            for fr in functional_requirements
        ],
        "revisions": [{"version": version, "date": today, "description": f"Generated from baseline v{baseline.version}", "author": "BriefReady"}],
    }
    content["validation"] = validate_srs_content(content)
    return content


def validate_srs_content(content: dict[str, Any]) -> dict[str, Any]:
    sections = content.get("sections") or []
    section_ids = {str(s.get("id")) for s in sections}
    checks: list[dict[str, Any]] = []

    def check(name: str, passed: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    missing = [sid for sid, _title in REQUIRED_SECTIONS if sid not in section_ids]
    check("all_template_sections_present", not missing, f"missing: {', '.join(missing)}" if missing else "all required sections present")

    frs = content.get("functional_requirements") or []
    ids = [str(fr.get("id")) for fr in frs]
    check("functional_requirement_ids_unique", len(ids) == len(set(ids)), f"{len(ids)} requirements, {len(set(ids))} unique")
    check("functional_requirements_have_source", all(fr.get("source_requirement_ids") for fr in frs), "every FR links to a source requirement")
    check("functional_requirements_have_acceptance", all(fr.get("acceptance_criteria") for fr in frs), "every FR has acceptance criteria or a TBD reference")

    tbd_list = content.get("tbd_list") or []
    tbd_ids = {str(t.get("id")) for t in tbd_list}
    text_blob = json.dumps(content.get("sections") or [], ensure_ascii=False)
    referenced = {tid for tid in tbd_ids if tid in text_blob}
    appendix_c = next((s for s in sections if str(s.get("id")) == "Appendix C"), None)
    appendix_text = json.dumps(appendix_c or {}, ensure_ascii=False)
    appendix_ids = {tid for tid in tbd_ids if tid in appendix_text}
    check("every_tbd_cross_referenced_in_appendix_c", tbd_ids == appendix_ids, f"{len(tbd_ids)} TBDs, {len(appendix_ids)} in Appendix C")
    check("tbd_references_in_body", bool(referenced) or not tbd_ids, f"{len(referenced)} TBD ids referenced in body")

    placeholders = re.findall(r"<Project>|<TBD>|\[insert[^\]]*\]|TODO", text_blob, flags=re.I)
    check("no_accidental_placeholders", not placeholders, f"found: {sorted(set(placeholders))}" if placeholders else "no placeholder tokens")

    empty_tables = []
    for s in sections:
        for block in s.get("blocks") or []:
            if block.get("type") == "table" and not block.get("rows"):
                empty_tables.append(f"{s.get('id')}:{block.get('headers')}")
            for sub in block.get("blocks") or []:
                if sub.get("type") == "table" and not sub.get("rows"):
                    empty_tables.append(f"{s.get('id')}:{sub.get('headers')}")
    check("no_empty_tables", not empty_tables, f"empty: {empty_tables}" if empty_tables else "all tables contain rows")
    trace_rows = [t for t in (content.get("traceability") or []) if isinstance(t, dict)]
    trace_ids = [str(t.get("srs_requirement_id")) for t in trace_rows]
    trace_ok = len(trace_ids) == len(frs) and set(trace_ids) == set(ids) and len(trace_ids) == len(set(trace_ids))
    check("unique_traceability_ids", trace_ok, "traceability rows match FRs")

    # Semantic contract checks (beyond structural completeness).
    semantic = _semantic_findings(frs, content, tbd_ids)
    check(
        "functional_requirements_confirmed_in_scope",
        not semantic["confirmed_in_scope"],
        "; ".join(semantic["confirmed_in_scope"]) or "every FR is CONFIRMED and not an exclusion or unresolved item",
    )
    check(
        "functional_requirements_actionable",
        not semantic["actionable"],
        "; ".join(semantic["actionable"]) or "every FR has non-vague behaviour with a 'shall' requirement",
    )
    check(
        "functional_requirements_evidence_supported",
        not semantic["evidence_supported"],
        "; ".join(semantic["evidence_supported"]) or "every FR carries at least one exact source quote",
    )
    check(
        "acceptance_criteria_testable_or_linked_tbd",
        not semantic["acceptance_testable_or_tbd"],
        "; ".join(semantic["acceptance_testable_or_tbd"]) or "every FR has a concrete acceptance criterion or a known TBD reference",
    )
    check(
        "no_invented_vendors_thresholds_roles_or_compliance",
        not semantic["invented_facts"],
        "; ".join(semantic["invented_facts"]) or "FR text adds no provider, technology, threshold, privileged role or compliance claim absent from the evidence quotes",
    )

    passed = sum(1 for c in checks if c["passed"])
    return {
        "passed": passed == len(checks),
        "checks_total": len(checks),
        "checks_passed": passed,
        "checks": checks,
        "tbd_count": len(tbd_ids),
        "functional_requirement_count": len(frs),
        "semantic": {key: value for key, value in semantic.items()},
        "note": (
            "Structural and semantic checks can pass while TBD items remain unresolved; "
            "TBDs are not confirmed scope. Semantic checks verify FR grounding, actionability, "
            "testable criteria and absence of unstated suppliers, thresholds, privileged roles or compliance claims."
        ),
    }


def _srs_dict(row: models.SrsDocument) -> dict[str, Any]:
    try:
        content = json.loads(row.content_json or "{}")
    except ValueError:
        content = {}
    return {
        "id": row.id,
        "srs_id": row.id,
        "project_id": row.project_id,
        "baseline_id": row.baseline_id,
        "version": row.version,
        "status": row.status,
        "content": content,
        "validation": content.get("validation") or {},
        "tbd_list": content.get("tbd_list") or [],
        "traceability": content.get("traceability") or [],
        "functional_requirements": content.get("functional_requirements") or [],
        "provider": row.provider,
        "model": row.model,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "approved_at": row.approved_at,
    }


def list_srs(db: Session, project_id: str) -> list[dict[str, Any]]:
    ps.ensure_project(db, project_id=project_id, create_if_missing=False)
    rows = (
        db.query(models.SrsDocument)
        .filter(models.SrsDocument.project_id == project_id)
        .order_by(models.SrsDocument.version.desc())
        .all()
    )
    return [_srs_dict(r) for r in rows]


def get_srs(db: Session, project_id: str, srs_id: str) -> models.SrsDocument:
    ps.ensure_project(db, project_id=project_id, create_if_missing=False)
    row = db.query(models.SrsDocument).filter(models.SrsDocument.id == srs_id).first()
    if row is None or row.project_id != project_id:
        raise HTTPException(status_code=404, detail="SRS document not found")
    return row


def generate_srs(db: Session, project_id: str, provider: str = "deterministic", model: str = "deterministic-v1") -> dict[str, Any]:
    project = ps.ensure_project(db, project_id=project_id, create_if_missing=False)
    baseline = ps.latest_baseline(db, project.id)
    if baseline is None:
        raise HTTPException(status_code=409, detail="Approve a project baseline in Plan Mode before generating an SRS")
    latest = (
        db.query(models.SrsDocument)
        .filter(models.SrsDocument.project_id == project.id)
        .order_by(models.SrsDocument.version.desc())
        .first()
    )
    version = (latest.version + 1) if latest else 1
    content = build_srs_content(project, baseline, version, provider=provider, model=model)
    row = models.SrsDocument(
        id=ps.uid(), project_id=project.id, baseline_id=baseline.id, version=version,
        status="draft", content_json=json.dumps(content, ensure_ascii=False),
        provider=provider, model=model, created_at=_now(), updated_at=_now(),
    )
    db.add(row)
    if project.request_id:
        db.add(models.Audit(
            id=ps.uid(), request_id=project.request_id, action="srs_generated", actor="BriefReady",
            detail_json=json.dumps({"srs_id": row.id, "version": version, "baseline_id": baseline.id}),
            created_at=_now(),
        ))
    db.commit()
    db.refresh(row)
    return _srs_dict(row)


def update_srs(db: Session, project_id: str, srs_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    row = get_srs(db, project_id, srs_id)
    if row.status == "approved" and not patch.get("allow_approved_edit"):
        raise HTTPException(status_code=409, detail="Approved SRS is immutable. Generate a new version to make changes.")
    try:
        content = json.loads(row.content_json or "{}")
    except ValueError:
        content = {}
    changed = False
    for key in ("sections", "functional_requirements", "tbd_list", "traceability", "meta", "revisions"):
        if key in patch and patch[key] is not None:
            content[key] = patch[key]
            changed = True
    if not changed:
        raise HTTPException(status_code=422, detail="No editable SRS content supplied")
    content.setdefault("revisions", []).append({
        "version": row.version, "date": _now()[:10],
        "description": patch.get("note") or "Manual edit saved", "author": patch.get("author") or "project owner",
    })
    content["validation"] = validate_srs_content(content)
    row.content_json = json.dumps(content, ensure_ascii=False)
    row.updated_at = _now()
    db.commit()
    db.refresh(row)
    return _srs_dict(row)


def approve_srs(db: Session, project_id: str, srs_id: str) -> dict[str, Any]:
    row = get_srs(db, project_id, srs_id)
    if row.status == "approved":
        return _srs_dict(row)
    content = json.loads(row.content_json or "{}")
    validation = validate_srs_content(content)
    if not validation.get("passed"):
        raise HTTPException(status_code=409, detail={"message": "SRS validation failed", "validation": validation})
    row.status = "approved"
    row.approved_at = _now()
    row.updated_at = _now()
    content.setdefault("meta", {})["status"] = "approved"
    content["validation"] = validation
    row.content_json = json.dumps(content, ensure_ascii=False)
    if row.project_id:
        project = ps.get_project(db, row.project_id)
        if project.request_id:
            db.add(models.Audit(
                id=ps.uid(), request_id=project.request_id, action="srs_approved", actor="project owner",
                detail_json=json.dumps({"srs_id": row.id, "version": row.version}),
                created_at=_now(),
            ))
    db.commit()
    db.refresh(row)
    return _srs_dict(row)


def traceability(db: Session, project_id: str, srs_id: str) -> dict[str, Any]:
    row = get_srs(db, project_id, srs_id)
    content = json.loads(row.content_json or "{}")
    groups = db.query(models.PromptGroup).filter(models.PromptGroup.srs_id == srs_id).all()
    prompt_by_group = {g.group_number: g for g in groups}
    rows = []
    for item in content.get("traceability") or []:
        entry = dict(item)
        # Only surface a prompt group when the traceability row explicitly
        # records one. FRs are shared across prompt groups 4-7, so defaulting
        # an unset value to Group 1 would misstate the mapping.
        group_number = entry.get("prompt_group")
        group = prompt_by_group.get(group_number) if isinstance(group_number, int) else None
        entry["prompt_group"] = group.group_number if group else None
        entry["prompt_group_id"] = group.id if group else None
        rows.append(entry)
    return {
        "project_id": project_id,
        "srs_id": srs_id,
        "baseline_id": row.baseline_id,
        "rows": rows,
        "tbd_list": content.get("tbd_list") or [],
    }


def _styles():
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib import colors

    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("BRTitle", parent=base["Title"], fontSize=22, leading=27, textColor=colors.HexColor("#1e1b4b"), spaceAfter=10),
        "h1": ParagraphStyle("BRH1", parent=base["Heading1"], fontSize=15, leading=19, textColor=colors.HexColor("#312e81"), spaceBefore=12, spaceAfter=6),
        "h2": ParagraphStyle("BRH2", parent=base["Heading2"], fontSize=12, leading=15, textColor=colors.HexColor("#3730a3"), spaceBefore=9, spaceAfter=4),
        "h3": ParagraphStyle("BRH3", parent=base["Heading3"], fontSize=10, leading=13, textColor=colors.HexColor("#4338ca"), spaceBefore=7, spaceAfter=3),
        "body": ParagraphStyle("BRBody", parent=base["BodyText"], fontName="Times-Roman", fontSize=9.5, leading=12.5, spaceAfter=4),
        "small": ParagraphStyle("BRSmall", parent=base["BodyText"], fontSize=7.5, leading=9.5),
        "cell": ParagraphStyle("BRCell", parent=base["BodyText"], fontName="Times-Roman", fontSize=8, leading=10),
        "cellhead": ParagraphStyle("BRCellHead", parent=base["BodyText"], fontName="Times-Bold", fontSize=8, leading=10, textColor=colors.white),
        "cover_title_right": ParagraphStyle("BRCoverTitleRight", parent=base["Title"], fontName="Helvetica-Bold", fontSize=22, leading=28, alignment=2, textColor=colors.black, spaceAfter=6),
        "cover_for_right": ParagraphStyle("BRCoverForRight", parent=base["BodyText"], fontName="Helvetica", fontSize=12, leading=16, alignment=2, spaceAfter=6),
        "cover_project_right": ParagraphStyle("BRCoverProjectRight", parent=base["BodyText"], fontName="Helvetica-Bold", fontSize=22, leading=28, alignment=2),
        "cover_meta_right": ParagraphStyle("BRCoverMetaRight", parent=base["BodyText"], fontName="Helvetica", fontSize=10, leading=26, alignment=2),
        "toc0": ParagraphStyle("BRToc0", parent=base["BodyText"], fontName="Times-Bold", fontSize=9.5, leading=10.5),
        "toc1": ParagraphStyle("BRToc1", parent=base["BodyText"], fontName="Times-Roman", fontSize=9, leading=10, leftIndent=16),
    }


def _roman(number: int) -> str:
    values = ((10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"))
    result = ""
    for value, symbol in values:
        while number >= value:
            result += symbol
            number -= value
    return result


def render_srs_pdf(content: dict[str, Any]) -> bytes:
    """Render the SRS as a PDF that follows the IEEE ``srs_template`` structure.

    Cover page, table of contents with real page numbers, revision history,
    hierarchical section headings and a running page header.
    """
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        BaseDocTemplate, Frame, PageTemplate, PageBreak, Paragraph, Spacer,
        Table, TableStyle,
    )
    from reportlab.platypus.tableofcontents import TableOfContents

    styles = _styles()
    meta = content.get("meta") or {}
    project_name = str(meta.get("project_name") or "Project")
    buffer = io.BytesIO()
    page_w, page_h = A4

    class SrsDoc(BaseDocTemplate):
        """Doc template that feeds displaced page numbers to the TOC."""

        _body_start_guess: int | None = None

        def beforeDocument(self):  # noqa: N802 - ReportLab API
            # multiBuild re-lays out the document; the previous pass's front
            # matter length drives this pass's running header, then the body
            # start is recomputed.
            self.body_start_page = self._body_start_guess
            self._first_body_page = None

        def afterFlowable(self, flowable):  # noqa: N802 - ReportLab API
            entry = getattr(flowable, "_toc_entry", None)
            if not entry:
                return
            if self._first_body_page is None:
                self._first_body_page = self.page
                self._body_start_guess = self.page
            base = self.body_start_page or self._first_body_page or self.page
            # Front matter (TOC, revision history) uses roman numerals, so
            # the body restarts at page 1 like the IEEE template.
            self.notify("TOCEntry", (entry[0], entry[1], self.page - base + 1))

    doc = SrsDoc(
        buffer, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
        topMargin=24 * mm, bottomMargin=18 * mm,
        title=f"Software Requirements Specification for {project_name}",
        author="BriefReady",
    )
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="body")

    def display_page(page_no: int) -> str:
        guess = doc._body_start_guess
        if guess and page_no >= guess:
            return str(page_no - guess + 1)
        return _roman(page_no) if page_no > 1 else ""

    def on_page(canvas, doc):  # noqa: A002 - ReportLab API
        canvas.saveState()
        if doc.page == 1:
            # Cover page: only the rule above the title, like the template.
            canvas.setLineWidth(1.2)
            canvas.setStrokeColor(colors.black)
            canvas.line(doc.leftMargin, page_h - 28 * mm, page_w - doc.rightMargin, page_h - 28 * mm)
        else:
            canvas.setFont("Times-Italic", 8)
            canvas.setFillColor(colors.HexColor("#334155"))
            canvas.drawString(doc.leftMargin, page_h - 13 * mm, f"Software Requirements Specification for {project_name}")
            canvas.drawRightString(page_w - doc.rightMargin, page_h - 13 * mm, f"Page {display_page(doc.page)}")
        canvas.restoreState()

    doc.addPageTemplates([PageTemplate(id="main", frames=[frame], onPage=on_page)])

    story: list[Any] = []

    def heading(text: str, style: str, level: int | None = None) -> None:
        paragraph = Paragraph(escape(text), styles[style])
        if level is not None:
            paragraph._toc_entry = (level, text)  # consumed by SrsDoc.afterFlowable
        story.append(paragraph)

    def render_table(block: dict[str, Any]) -> Any:
        headers = [str(h) for h in block.get("headers") or []]
        rows = [[str(cell) for cell in row] for row in block.get("rows") or []]
        if not headers:
            return None
        data = [[Paragraph(escape(h), styles["cellhead"]) for h in headers]]
        for row in rows:
            data.append([Paragraph(escape(cell), styles["cell"]) for cell in row])
        ncols = len(headers)
        avail = A4[0] - 40 * mm
        if ncols == 2:
            widths = [avail * 0.32, avail * 0.68]
        elif ncols == 3:
            widths = [avail * 0.24, avail * 0.52, avail * 0.24]
        elif ncols == 4:
            widths = [avail * 0.18, avail * 0.37, avail * 0.18, avail * 0.27]
        elif ncols == 5:
            widths = [avail * 0.17, avail * 0.23, avail * 0.14, avail * 0.12, avail * 0.34]
        else:
            widths = [avail / max(1, ncols)] * ncols
        table = Table(data, colWidths=widths, repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#312e81")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        return table

    def render_blocks(blocks: list[dict[str, Any]]) -> None:
        for block in blocks or []:
            btype = block.get("type")
            if btype == "paragraph":
                story.append(Paragraph(escape(str(block.get("text") or "")), styles["body"]))
            elif btype == "list":
                for item in block.get("items") or []:
                    text = item.get("text") if isinstance(item, dict) else str(item)
                    status = item.get("status") if isinstance(item, dict) else ""
                    suffix = f" [{status}]" if status else ""
                    story.append(Paragraph(escape(f"• {text}{suffix}"), styles["body"]))
            elif btype == "table":
                table = render_table(block)
                if table is not None:
                    story.append(table)
                    story.append(Spacer(1, 2.5 * mm))
            elif btype == "subsection":
                number = str(block.get("number") or "")
                story.append(Paragraph(escape(f"{number} {block.get('title', '')}".strip()), styles["h2"]))
                sub = 0
                for inner in block.get("blocks") or []:
                    if inner.get("type") == "table" and inner.get("caption"):
                        sub += 1
                        story.append(Paragraph(escape(f"{number}.{sub} {inner['caption']}"), styles["h3"]))
                    render_blocks([inner])

    # ---- Cover page (IEEE template layout, right-aligned block) -----------
    story.append(Spacer(1, 38 * mm))
    heading("Software Requirements Specification", "cover_title_right")
    heading("for", "cover_for_right")
    heading(project_name, "cover_project_right")
    story.append(Spacer(1, 22 * mm))
    doc_version = meta.get("version") or 1
    doc_status = str(meta.get("status") or "draft").strip().lower()
    heading(f"Version {doc_version}.0 {doc_status}", "cover_meta_right")
    heading(f"Prepared by {meta.get('approved_by') or 'project owner'}", "cover_meta_right")
    heading(str(meta.get("date") or ""), "cover_meta_right")
    story.append(PageBreak())

    # ---- Table of contents + revision history (front matter, page ii) -----
    def leader_row(title: str, page_label: str) -> Table:
        from reportlab.pdfbase.pdfmetrics import stringWidth

        font, size = "Times-Bold", 9.5
        label_width = 28
        column = doc.width - label_width
        dot_width = stringWidth(". ", font, size) or 1
        dots = max(0, int((column - stringWidth(title, font, size) - 4) / dot_width))
        table = Table(
            [[Paragraph(escape(title + " " + ". " * dots), styles["toc0"]), Paragraph(escape(page_label), styles["toc0"])]],
            colWidths=[column, label_width],
        )
        table.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ]))
        return table

    revision_section = next((s for s in content.get("sections") or [] if s.get("id") == "revision_history"), None)
    heading("Table of Contents", "h1")
    story.append(leader_row("Table of Contents", "ii"))
    story.append(leader_row("Revision History", "ii"))
    toc = TableOfContents()
    toc.levelStyles = [styles["toc0"], styles["toc1"]]
    toc.dotsMinLevel = 0
    toc.tableStyle = TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ])
    story.append(toc)
    story.append(Spacer(1, 6 * mm))
    heading("Revision History", "h1")
    if revision_section is not None:
        render_blocks(revision_section.get("blocks") or [])
    story.append(PageBreak())

    # ---- Sections ---------------------------------------------------------
    parent_titles = {
        "1": "1. Introduction",
        "2": "2. Overall Description",
        "3": "3. External Interface Requirements",
        "4": "4. System Features",
        "5": "5. Other Nonfunctional Requirements",
        "6": "6. Other Requirements",
    }
    seen_parents: set[str] = set()
    for section in content.get("sections") or []:
        sid = str(section.get("id") or "")
        title = str(section.get("title") or "")
        if sid in {"cover", "toc", "revision_history"}:
            continue
        parent = sid.split(".")[0] if "." in sid and sid.split(".")[0].isdigit() else ""
        if parent and parent in parent_titles:
            if parent not in seen_parents:
                seen_parents.add(parent)
                heading(parent_titles[parent], "h1", 0)
            heading(title, "h2", 1)
        else:
            heading(title, "h1", 0)
        render_blocks(section.get("blocks") or [])

    doc.multiBuild(story)
    return buffer.getvalue()
