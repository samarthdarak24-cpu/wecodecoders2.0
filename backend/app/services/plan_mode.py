"""Interactive Plan Mode: persistent questions, answers, plan and immutable baseline."""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app import models
from app.services import project_service as ps


def _session(db: Session, session_id: str) -> models.PlanningSession:
    row = db.query(models.PlanningSession).filter(models.PlanningSession.id == session_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Planning session not found")
    return row


def _messages(db: Session, session_id: str) -> list[dict[str, Any]]:
    rows = (
        db.query(models.PlanMessage)
        .filter(models.PlanMessage.session_id == session_id)
        .order_by(models.PlanMessage.created_at.asc(), models.PlanMessage.id.asc())
        .all()
    )
    return [
        {"id": m.id, "role": m.role, "kind": m.kind, "content": m.content,
         "question_id": m.question_id, "created_at": m.created_at}
        for m in rows
    ]


def _answers(db: Session, session_id: str) -> list[dict[str, Any]]:
    rows = (
        db.query(models.PlanAnswer)
        .filter(models.PlanAnswer.session_id == session_id)
        .order_by(models.PlanAnswer.created_at.asc(), models.PlanAnswer.id.asc())
        .all()
    )
    return [
        {"id": a.id, "question_id": a.question_id, "question": a.question, "answer": a.answer,
         "source": a.source, "created_at": a.created_at}
        for a in rows
    ]


_DEFERRED_ANSWERS = {
    "decide later", "decide this later", "tbd", "tbc", "to be decided", "to be confirmed",
    "not decided", "not yet decided", "undecided", "pending", "pending decision",
    "needs decision", "open", "later", "not sure", "unknown",
}


def _is_deferred_answer(answer: str) -> bool:
    """True when an answer explicitly defers a decision instead of making one."""
    normalized = re.sub(r"[^a-z0-9 ]+", " ", (answer or "").lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if not normalized:
        return True
    if normalized in _DEFERRED_ANSWERS:
        return True
    return bool(re.match(r"^(?:decide(?:d)?|confirm(?:ed)?|answer)\s+(?:it\s+)?later\b", normalized))


def _is_exclusion(req: dict[str, Any]) -> bool:
    """Detect an explicitly excluded requirement even if the snapshot dropped its flag."""
    if req.get("exclusion"):
        return True
    if str(req.get("type") or "").strip().lower() == "exclusion":
        return True
    statement = str(req.get("statement") or req.get("text") or "").strip()
    return statement.lower().startswith("excluded:")


def _plan(db: Session, session: models.PlanningSession) -> dict[str, Any]:
    try:
        value = json.loads(session.plan_json or "{}")
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def _open_questions(db: Session, session: models.PlanningSession) -> list[dict[str, Any]]:
    answers = [
        a for a in _answers(db, session.id)
        if not _is_deferred_answer(str(a.get("answer") or ""))
    ]
    answered_ids = {str(a.get("question_id")) for a in answers if a.get("question_id")}
    answered_texts = {str(a.get("question") or "").strip().lower() for a in answers if a.get("question")}
    rows = (
        db.query(models.PlanMessage)
        .filter(models.PlanMessage.session_id == session.id, models.PlanMessage.kind == "question")
        .order_by(models.PlanMessage.created_at.asc(), models.PlanMessage.id.asc())
        .all()
    )
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        qid = str(row.question_id or row.id)
        text = (row.content or "").strip()
        if not text or qid in seen or qid in answered_ids or text.lower() in answered_texts:
            continue
        seen.add(qid)
        result.append({"id": qid, "question_id": qid, "text": text, "priority": "planning", "category": "scope", "options": _options_for(text)})
    return result


def _session_dict(db: Session, session: models.PlanningSession) -> dict[str, Any]:
    baseline = None
    if session.baseline_id:
        row = db.query(models.ProjectBaseline).filter(models.ProjectBaseline.id == session.baseline_id).first()
        baseline = ps.baseline_dict(row) if row else None
    return {
        "id": session.id,
        "session_id": session.id,
        "project_id": session.project_id,
        "status": session.status,
        "plan_version": session.plan_version,
        "plan": _plan(db, session),
        "baseline_id": session.baseline_id,
        "baseline": baseline,
        "messages": _messages(db, session.id),
        "answers": _answers(db, session.id),
        "open_questions": _open_questions(db, session),
        "created_at": session.created_at,
        "updated_at": session.updated_at,
    }


def list_sessions(db: Session, project_id: str) -> list[dict[str, Any]]:
    ps.ensure_project(db, project_id=project_id, create_if_missing=False)
    rows = (
        db.query(models.PlanningSession)
        .filter(models.PlanningSession.project_id == project_id)
        .order_by(models.PlanningSession.created_at.desc())
        .all()
    )
    return [_session_dict(db, row) for row in rows]


def _initial_questions(payload: dict[str, Any]) -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for q in payload.get("questions") or []:
        if q.get("resolved"):
            continue
        qid = str(q.get("id") or "")
        text = str(q.get("text") or "").strip()
        if not text or qid in seen:
            continue
        seen.add(qid)
        questions.append({"id": qid, "text": text, "priority": q.get("priority") or "planning", "category": q.get("category") or "scope", "options": _options_for(text)})
    if not questions:
        for f in payload.get("findings") or []:
            text = str(f.get("clarification_question") or "").strip()
            fid = str(f.get("id") or "")
            if not text or fid in seen:
                continue
            seen.add(fid)
            questions.append({"id": fid, "text": text, "priority": f.get("severity") or "planning", "category": f.get("dimension") or "ambiguity"})
    if not questions:
        questions.append({
            "id": "plan-objective",
            "text": "What is the primary outcome this project must deliver, and who is it for?",
            "priority": "must",
            "category": "scope",
        })
    order = {"must": 0, "high": 1, "planning": 2, "medium": 3, "low": 4}
    questions.sort(key=lambda q: order.get(str(q.get("priority")), 2))
    return questions[:5]


_OPTION_RULES: list[tuple[tuple[str, ...], list[str]]] = [
    # "What should the admin be able to manage?" is an open scope question,
    # never a yes/no question. Offer concrete management-scope choices.
    (("admin", "manage"), ["Manage products and content", "Manage products, orders and customer records", "Manage everything including users and settings", "Decide later"]),
    (("refund", "failed-payment"), ["Standard refund within 7 days", "No refunds", "Decide later"]),
    (("pages", "include at launch"), ["Home, product listing, product detail, cart, checkout", "Add login/account pages", "Add an admin panel", "Decide later"]),
    (("delivery", "shipping"), ["Flat-rate shipping", "Free shipping", "Weight/location based", "Decide later"]),
    (("product names", "content"), ["Store owner/admin provides content", "Developer writes sample content", "Decide later"]),
    (("user classes", "personas", "roles"), ["Customer only", "Customer + admin", "Customer, admin + staff", "Decide later"]),
    (("browsers", "devices", "hosting"), ["Desktop web (Chrome/Edge/Firefox)", "Desktop + mobile responsive", "Decide later"]),
    (("security", "access control"), ["Login + role-based access", "No login for MVP", "Decide later"]),
    (("performance", "latency"), ["Fast demo scale (< 100 users)", "Production scale (specify)", "Decide later"]),
    (("business rules", "approval policies"), ["Admin approves all changes", "No approval workflow", "Decide later"]),
]


def _options_for(text: str) -> list[str]:
    """Suggested answers so users can click instead of writing long descriptions."""
    lower = (text or "").lower()
    # Currency / payment-method choices are about what customers can pay with,
    # not vendor selection; a combined "provider or methods" question gets
    # method choices while a provider-only question still gets provider names.
    if re.search(
        r"\b(?:currenc(?:y|ies)|payment\s+methods?|payment\s+provider\s+or\s+methods?|"
        r"methods?\s+(?:should|must|will|can)\s+(?:be\s+)?(?:supported|accepted|used)|"
        r"how\s+(?:will|should)\s+(?:customers?|users?)\s+pay)\b",
        lower,
    ):
        return [
            "INR with UPI and cards",
            "INR and USD with UPI, cards and netbanking",
            "Multiple currencies with wallets",
            "Decide later",
        ]
    if re.search(r"\bpayment\s+(?:provider|gateway)\b|\bwhich\s+payment\s+provider\b", lower):
        return ["Razorpay", "Stripe", "PayPal", "Cash on delivery", "Decide later"]
    if re.search(
        r"\b(?:modern|design|visual|style|brand|reference|guideline|attractive|"
        r"beautiful|professional|premium|theme|look\s+and\s+feel)\b",
        lower,
    ):
        return [
            "Reference sites or moodboard",
            "Brand/style guidelines",
            "Clean, minimal visual style",
            "Decide later",
        ]
    if re.search(r"\b(?:quickly|speed|launch\s+date|deadline|timeline|fast|latency|performance)\b", lower):
        return [
            "Set a launch date/deadline",
            "Define a measurable speed target",
            "Both a date and speed target",
            "Decide later",
        ]
    for keywords, options in _OPTION_RULES:
        if any(keyword in lower for keyword in keywords):
            return options
    return ["Yes", "No", "Decide later"]


_FOLLOW_UP_RULES: list[dict[str, tuple[str, ...] | str]] = [
    {
        "topic": ("payment", "checkout", "razorpay", "stripe", "paypal", "upi", "refund"),
        "positive": ("payment", "pay", "checkout", "razorpay", "stripe", "paypal", "upi"),
        "negative": ("no payment", "no online payment", "not required", "cash on delivery", "offline"),
        "question": "Which payment provider and payment methods should be used?",
    },
    {
        "topic": ("login", "role", "account", "auth"),
        "positive": ("login", "account", "auth", "sign up", "register", "roles"),
        "negative": ("no login", "no auth", "not required"),
        "question": "Which user roles need login, and what can each role access?",
    },
    {
        "topic": ("admin",),
        "positive": ("admin", "administrator", "back office"),
        "negative": ("no admin",),
        "question": "What should the admin be able to manage?",
    },
    {
        "topic": ("shipping", "delivery"),
        "positive": ("shipping", "delivery", "courier"),
        "negative": ("no shipping", "digital only", "no delivery"),
        "question": "How should shipping charges and delivery estimates be calculated?",
    },
    {
        "topic": ("image", "upload", "photo"),
        "positive": ("image", "photo", "upload", "file"),
        "negative": ("no image", "no upload"),
        "question": "Where should uploaded files or images be stored?",
    },
]


def _apply_follow_ups(
    db: Session, session: models.PlanningSession, answer_text: str, answered_id: str | None,
    answer_id: str | None = None,
) -> list[str]:
    """Conditional follow-ups: open the next question for a topic, or retire it.

    A positive answer (e.g. mentions admin) adds that topic's follow-up when it
    has not been asked. A negative answer (e.g. "no online payment") closes the
    remaining questions for that topic instead of asking about something the
    client already declined. Retired questions are recorded as answers with
    source ``follow_up_rule`` so nothing is silently dropped.
    """
    if _is_deferred_answer(answer_text):
        return []
    lower = answer_text.lower()
    open_questions = _open_questions(db, session)
    known_texts = [str(item.get("text") or "").lower() for item in open_questions]
    known_texts += [
        str(row.get("question") or "").lower()
        for row in _answers(db, session.id)
        if str(row.get("id") or "") != str(answer_id or "")
    ]
    added: list[str] = []
    for rule in _FOLLOW_UP_RULES:
        topic = rule["topic"]
        positive = rule["positive"]
        if not isinstance(topic, tuple) or not isinstance(positive, tuple):
            continue
        if not any(word in lower for word in positive):
            continue
        negative = rule["negative"]
        declined = isinstance(negative, tuple) and any(phrase in lower for phrase in negative)
        remaining = [
            item for item in open_questions
            if any(word in str(item.get("text") or "").lower() for word in topic)
            and str(item.get("question_id") or item.get("id")) != str(answered_id or "")
        ]
        if declined:
            for item in remaining:
                db.add(models.PlanAnswer(
                    id=ps.uid(), session_id=session.id,
                    question_id=str(item.get("question_id") or item.get("id")),
                    question=str(item.get("text") or ""),
                    answer=f"Not applicable - the client answered: {answer_text[:300]}",
                    source="follow_up_rule", created_at=ps.now(),
                ))
            continue
        if any(any(word in text for word in topic) for text in known_texts):
            continue
        db.add(models.PlanMessage(
            id=ps.uid(), session_id=session.id, role="assistant", kind="question",
            content=str(rule["question"]), question_id=ps.uid(), created_at=ps.now(),
        ))
        added.append(str(rule["question"]))
    return added


def create_session(db: Session, project_id: str, request_id: str | None = None) -> dict[str, Any]:
    project = ps.ensure_project(db, project_id=project_id, request_id=request_id)
    payload = ps.latest_analysis_payload(db, project)
    session = models.PlanningSession(
        id=ps.uid(), project_id=project.id, status="active", plan_version=0,
        plan_json="{}", created_at=ps.now(), updated_at=ps.now(),
    )
    db.add(session)
    db.flush()
    questions = _initial_questions(payload)
    db.add(models.PlanMessage(
        id=ps.uid(), session_id=session.id, role="assistant", kind="message",
        content="Let's turn the request into an approved plan. Answer the highest-impact open questions first; every answer is saved with its source.",
        created_at=ps.now(),
    ))
    for q in questions:
        db.add(models.PlanMessage(
            id=ps.uid(), session_id=session.id, role="assistant", kind="question",
            content=q["text"], question_id=q["id"], created_at=ps.now(),
        ))
    db.commit()
    db.refresh(session)
    return _session_dict(db, session)


def get_session(db: Session, project_id: str, session_id: str) -> dict[str, Any]:
    ps.ensure_project(db, project_id=project_id, create_if_missing=False)
    session = _session(db, session_id)
    if session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Planning session not found for this project")
    return _session_dict(db, session)


def add_message(db: Session, project_id: str, session_id: str, content: str, role: str = "user", kind: str = "message") -> dict[str, Any]:
    ps.ensure_project(db, project_id=project_id, create_if_missing=False)
    session = _session(db, session_id)
    if session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Planning session not found for this project")
    content = (content or "").strip()
    if not content:
        raise HTTPException(status_code=422, detail="Message content is required")
    message = models.PlanMessage(
        id=ps.uid(), session_id=session.id, role=role, kind=kind,
        content=content, created_at=ps.now(),
    )
    db.add(message)
    session.updated_at = ps.now()
    db.commit()
    db.refresh(message)
    return {"id": message.id, "role": message.role, "kind": message.kind, "content": message.content, "question_id": None, "created_at": message.created_at}


def add_answer(
    db: Session, project_id: str, session_id: str, question_id: str | None,
    question: str, answer: str, source: str = "user",
) -> dict[str, Any]:
    ps.ensure_project(db, project_id=project_id, create_if_missing=False)
    session = _session(db, session_id)
    if session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Planning session not found for this project")
    answer = (answer or "").strip()
    if not answer:
        raise HTTPException(status_code=422, detail="Answer is required")
    question = (question or "").strip()
    if not question and question_id:
        message = (
            db.query(models.PlanMessage)
            .filter(models.PlanMessage.session_id == session.id, models.PlanMessage.question_id == question_id)
            .order_by(models.PlanMessage.created_at.desc())
            .first()
        )
        question = message.content if message else ""
    deferred = _is_deferred_answer(answer)
    row = models.PlanAnswer(
        id=ps.uid(), session_id=session.id, question_id=question_id or None,
        question=question, answer=answer, source=source or "user", created_at=ps.now(),
    )
    db.add(row)
    db.add(models.PlanMessage(
        id=ps.uid(), session_id=session.id, role="user", kind="answer",
        content=answer, question_id=question_id or None, created_at=ps.now(),
    ))
    # Keep the requirement-analysis Question row in sync when it exists.
    if question_id and not deferred:
        db_question = db.query(models.Question).filter(models.Question.id == question_id).first()
        if db_question is not None:
            db_question.answer = answer
            db_question.resolved = True
    session.updated_at = ps.now()
    _apply_follow_ups(db, session, answer, question_id, answer_id=row.id)
    db.commit()
    db.refresh(row)
    return {"id": row.id, "question_id": row.question_id, "question": row.question, "answer": row.answer, "source": row.source, "created_at": row.created_at}


def _item(item_id: str, text: str, status: str, source_ids: list[str] | None = None) -> dict[str, Any]:
    return {"id": item_id, "text": text, "status": status, "source_requirement_ids": source_ids or []}


def _status_for(req: dict[str, Any]) -> str:
    return "CLIENT_CONFIRMED" if req.get("status") == "confirmed" and not req.get("conflict_flag") else "TBD"


def build_plan(db: Session, project: models.Project) -> dict[str, Any]:
    snapshot = ps.build_snapshot(db, project)
    reqs = snapshot.get("requirements") or []
    findings = snapshot.get("findings") or []
    answers = snapshot.get("answers") or []
    answers_by_q = {str(a.get("question_id")): a.get("answer") for a in answers if a.get("question_id")}
    overview = snapshot.get("project_overview") or {}
    plan: dict[str, Any] = {
        "version": 0,
        "generated_at": ps.now(),
        "project": snapshot.get("project"),
        "source": {
            "original_request": snapshot.get("original_request"),
            "requirements_snapshot": len(reqs),
            "answers_recorded": len(answers),
        },
        "items": {},
        "answers": answers,
        "summary": {},
    }
    items: dict[str, list[dict[str, Any]]] = {
        "problem_objective": [], "target_users": [], "roles_permissions": [],
        "core_journeys": [], "features": [], "exclusions": [],
        "functional_requirements": [], "nonfunctional_requirements": [],
        "ui_pages": [], "data_entities": [], "external_integrations": [],
        "technical_constraints": [], "assumptions_dependencies": [], "risks": [],
        "acceptance_criteria": [], "unresolved_tbd": [], "implementation_phases": [],
    }
    description = str((snapshot.get("project") or {}).get("description") or "").strip()
    if description:
        items["problem_objective"].append(_item("OBJ-001", description, "CLIENT_CONFIRMED"))
    else:
        items["problem_objective"].append(_item("OBJ-001", "Primary problem and objective need confirmation from the client.", "TBD"))

    # A resolved question/finding is no longer an open decision. Track that
    # before building requirements so one unresolved decision cannot leak into
    # the baseline plan as several TBD entries (requirement + question + finding).
    snapshot_questions = snapshot.get("questions") or []
    snapshot_findings = snapshot.get("findings") or []
    answered_ids = {
        str(a.get("question_id")) for a in answers
        if a.get("question_id") and a.get("answer") and not _is_deferred_answer(str(a.get("answer")))
    }

    def _plan_question_answered(q: dict[str, Any]) -> bool:
        qid = str(q.get("id") or "")
        raw = str(q.get("answer") or "").strip()
        if raw and _is_deferred_answer(raw):
            # "Decide later"/TBD answers keep the decision open.
            return False
        if qid and qid in answered_ids:
            return True
        if raw:
            return True
        if q.get("resolved"):
            return True
        return str(q.get("status") or "").strip().lower() in {"resolved", "answered", "closed", "retired"}

    closed_question_finding_ids = {
        str(q.get("finding_id") or "")
        for q in snapshot_questions
        if q.get("finding_id") and _plan_question_answered(q)
    }

    def _plan_finding_open(finding: dict[str, Any]) -> bool:
        if finding.get("resolved") is True or str(finding.get("resolution") or "").strip():
            return False
        if str(finding.get("status") or "").strip().lower() in {"resolved", "dismissed", "closed"}:
            return False
        fid = str(finding.get("id") or "")
        return not (fid and fid in closed_question_finding_ids)

    def _plan_finding_text(finding: dict[str, Any]) -> str:
        text = str(finding.get("clarification_question") or "").strip()
        if text:
            return text
        ftype = str(finding.get("type") or "finding").strip().lower()
        if ftype in {"conflict", "ambiguity", "missing_decision", "vague_term", "acceptance_gap"}:
            return str(finding.get("issue") or finding.get("title") or "").strip()
        return ""

    open_plan_questions = [
        (idx, q) for idx, q in enumerate(snapshot_questions, 1)
        if not _plan_question_answered(q) and str(q.get("text") or "").strip()
    ]
    open_plan_findings = [
        (idx, f) for idx, f in enumerate(snapshot_findings, 1)
        if _plan_finding_open(f) and _plan_finding_text(f)
    ]
    question_text_by_finding: dict[str, str] = {}
    for _idx, q in open_plan_questions:
        fid = str(q.get("finding_id") or "")
        text = str(q.get("text") or "").strip()
        if fid and text and fid not in question_text_by_finding:
            question_text_by_finding[fid] = text
    finding_text_by_id: dict[str, str] = {}
    for _idx, f in open_plan_findings:
        fid = str(f.get("id") or "")
        text = _plan_finding_text(f)
        if fid and text and fid not in finding_text_by_id:
            finding_text_by_id[fid] = text
    preferred_text_by_finding = {**finding_text_by_id, **question_text_by_finding}
    emitted_finding_ids: set[str] = set()
    tbd_by_norm: dict[str, str] = {}

    def _tbd_norm(text: str) -> str:
        value = re.sub(r"^\s*confirm\s*:\s*", "", text or "", flags=re.I)
        return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()

    def add_unresolved(item_id: str, text: str, source_ids: list[str] | None = None) -> str:
        clean = str(text or "").strip()
        if not clean:
            return ""
        norm = _tbd_norm(clean)
        if norm and norm in tbd_by_norm:
            return tbd_by_norm[norm]
        items["unresolved_tbd"].append(_item(item_id, clean, "TBD", source_ids))
        if norm:
            tbd_by_norm[norm] = item_id
        return item_id

    roles = snapshot.get("roles") or []
    for idx, role in enumerate(roles, 1):
        text = role.get("name") if isinstance(role, dict) else str(role)
        if text:
            items["target_users"].append(_item(f"USER-{idx:03d}", str(text), "CLIENT_CONFIRMED" if isinstance(role, dict) and role.get("quote") else "TEAM_PROPOSED"))
    for idx, req in enumerate(reqs, 1):
        statement = str(req.get("statement") or "").strip()
        if not statement:
            continue
        rid = str(req.get("id") or f"REQ-{idx}")
        rtype = str(req.get("type") or "feature")
        status = _status_for(req)
        if _is_exclusion(req):
            # Exclusions are explicit client decisions, not features to build.
            excluded = re.sub(r"^excluded:\s*", "", statement, flags=re.I).strip() or statement
            items["exclusions"].append(
                _item(f"EXC-{idx:03d}", excluded, "CLIENT_CONFIRMED", [rid])
            )
            continue
        entry = _item(f"PLAN-REQ-{idx:03d}", statement, status, [rid])
        if re.search(r"\btarget\s+(?:audience|users?|customers?)\b|\bpersonas?\b", statement, re.I):
            items["target_users"].append(entry)
        if rtype == "project_type":
            items["problem_objective"].append(entry)
        elif rtype == "decision":
            # Unanswered/missing decisions stay open TBDs (listed below);
            # they are never assumed as confirmed plan scope.
            if status != "TBD":
                items["assumptions_dependencies"].append(entry)
        elif rtype == "feature":
            items["features"].append(entry)
            items["functional_requirements"].append(entry)
        elif rtype == "constraint":
            items["technical_constraints"].append(entry)
            items["nonfunctional_requirements"].append(entry)
        elif rtype == "date":
            items["technical_constraints"].append(entry)
        elif rtype == "responsibility":
            items["roles_permissions"].append(entry)
            items["assumptions_dependencies"].append(entry)
        elif rtype == "acceptance_criterion":
            items["acceptance_criteria"].append(entry)
        else:
            items["features"].append(entry)
        if status == "TBD":
            linked_fids = [
                str(fid) for fid in (req.get("finding_ids") or [])
                if str(fid) in preferred_text_by_finding
            ]
            if linked_fids:
                add_unresolved(
                    f"TBD-{idx:03d}",
                    f"Confirm: {preferred_text_by_finding[linked_fids[0]]}",
                    [rid],
                )
                emitted_finding_ids.update(linked_fids)
            else:
                add_unresolved(f"TBD-{idx:03d}", f"Confirm: {statement}", [rid])
    # Answered questions become confirmed decisions; deferred answers
    # ("Decide later", "TBD") do not resolve anything.
    for idx, answer in enumerate(answers, 1):
        q = str(answer.get("question") or "Open question").strip()
        a = str(answer.get("answer") or "").strip()
        if a and not _is_deferred_answer(a):
            items["assumptions_dependencies"].append(
                _item(f"DEC-{idx:03d}", f"{q} -> {a}", "CLIENT_CONFIRMED")
            )
    # Unanswered questions remain TBD.
    for idx, q in open_plan_questions:
        fid = str(q.get("finding_id") or "")
        if fid and fid in emitted_finding_ids:
            continue
        add_unresolved(f"TBD-Q-{idx:03d}", str(q.get("text") or "").strip())
        if fid:
            emitted_finding_ids.add(fid)
    # Risks and open findings come from unresolved analysis findings only.
    for idx, f in open_plan_findings:
        fid = str(f.get("id") or "")
        text = str(f.get("issue") or f.get("title") or "").strip()
        if text:
            items["risks"].append(_item(f"RISK-{idx:03d}", text, "TBD" if f.get("type") == "ambiguity" else "TEAM_PROPOSED"))
        if fid and fid in emitted_finding_ids:
            continue
        fq = _plan_finding_text(f)
        if fq:
            add_unresolved(f"TBD-F-{idx:03d}", fq)
            if fid:
                emitted_finding_ids.add(fid)
    # Team-proposed implementation structure derived from real features.
    feature_texts = [f["text"] for f in items["features"]]
    for idx, text in enumerate(feature_texts[:10], 1):
        items["ui_pages"].append(_item(f"PAGE-{idx:03d}", f"Screen for: {text}", "TEAM_PROPOSED"))
        items["core_journeys"].append(_item(f"JOURNEY-{idx:03d}", f"User completes: {text}", "TEAM_PROPOSED"))
    items["data_entities"].append(_item("ENT-001", "Project records and user-created items required by the confirmed features.", "TEAM_PROPOSED"))
    items["implementation_phases"] = [
        _item("PHASE-1", "Approve baseline and resolve blocking TBD decisions.", "TEAM_PROPOSED"),
        _item("PHASE-2", "Implement confirmed core features and data model.", "TEAM_PROPOSED"),
        _item("PHASE-3", "Integrate, test against acceptance criteria, and fix defects.", "TEAM_PROPOSED"),
        _item("PHASE-4", "Package, document, and review deployment readiness.", "TEAM_PROPOSED"),
    ]
    if not items["target_users"]:
        items["target_users"].append(_item("USER-TBD", "Target users/personas are not yet confirmed.", "TBD"))
    if not items["acceptance_criteria"]:
        items["acceptance_criteria"].append(_item("AC-TBD", "Acceptance criteria are not yet confirmed for the core features.", "TBD"))
    plan["items"] = items
    plan["summary"] = {
        "confirmed": sum(1 for group in items.values() for i in group if i["status"] == "CLIENT_CONFIRMED"),
        "proposed": sum(1 for group in items.values() for i in group if i["status"] == "TEAM_PROPOSED"),
        "tbd": sum(1 for group in items.values() for i in group if i["status"] == "TBD"),
        "unresolved_tbd": len(items["unresolved_tbd"]),
    }
    return plan


def generate_plan(db: Session, project_id: str, session_id: str) -> dict[str, Any]:
    project = ps.ensure_project(db, project_id=project_id, create_if_missing=False)
    session = _session(db, session_id)
    if session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Planning session not found for this project")
    plan = build_plan(db, project)
    session.plan_version = (session.plan_version or 0) + 1
    plan["version"] = session.plan_version
    session.plan_json = json.dumps(plan, ensure_ascii=False)
    session.updated_at = ps.now()
    db.add(models.PlanMessage(
        id=ps.uid(), session_id=session.id, role="assistant", kind="plan",
        content=f"Plan v{session.plan_version} generated. Review each item; approve to create an immutable baseline.",
        created_at=ps.now(),
    ))
    db.commit()
    db.refresh(session)
    return _session_dict(db, session)


def approve_session(db: Session, project_id: str, session_id: str, approved_by: str = "project owner") -> dict[str, Any]:
    project = ps.ensure_project(db, project_id=project_id, create_if_missing=False)
    session = _session(db, session_id)
    if session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Planning session not found for this project")
    plan = _plan(db, session)
    if not plan or not plan.get("items"):
        raise HTTPException(status_code=409, detail="Generate a plan before approving the baseline")
    baseline = ps.create_baseline(
        db, project, approved_by=approved_by,
        extra={"approved_plan": plan, "planning_session_id": session.id},
    )
    session.baseline_id = baseline.id
    session.status = "approved"
    session.updated_at = ps.now()
    project.lifecycle_status = "approved"
    project.updated_at = ps.now()
    db.add(models.PlanMessage(
        id=ps.uid(), session_id=session.id, role="assistant", kind="baseline",
        content=f"Baseline v{baseline.version} approved and frozen. Later changes must be reviewed as proposed changes.",
        created_at=ps.now(),
    ))
    if project.request_id:
        db.add(models.Audit(
            id=ps.uid(), request_id=project.request_id, action="baseline_approved",
            actor=approved_by or "project owner",
            detail_json=json.dumps({"baseline_id": baseline.id, "version": baseline.version, "session_id": session.id}),
            created_at=ps.now(),
        ))
    db.commit()
    db.refresh(session)
    result = _session_dict(db, session)
    result["baseline"] = ps.baseline_dict(baseline)
    return result
