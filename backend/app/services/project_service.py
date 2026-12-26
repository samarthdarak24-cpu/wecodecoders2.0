"""Canonical project helpers shared by Plan Mode, SRS, prompts and the builder."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def uid() -> str:
    return uuid.uuid4().hex


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "project").lower()).strip("-")
    return slug[:120] or "project"


def _analysis_payload(db: Session, request_id: str | None) -> dict[str, Any]:
    if not request_id:
        return {}
    analysis = (
        db.query(models.Analysis)
        .filter(models.Analysis.request_id == request_id)
        .order_by(models.Analysis.created_at.desc())
        .first()
    )
    if analysis is None:
        return {}
    try:
        payload = json.loads(analysis.result_json or "{}")
        payload.setdefault("id", analysis.id)
        payload.setdefault("created_at", analysis.created_at)
        return payload
    except ValueError:
        return {}


def ensure_project(
    db: Session,
    project_id: str | None = None,
    request_id: str | None = None,
    create_if_missing: bool = True,
) -> models.Project:
    """Resolve a project by project id or request id; create a 1:1 project lazily."""
    lookup_id = project_id or request_id
    if not lookup_id:
        raise HTTPException(status_code=404, detail="Project not found")
    project = db.query(models.Project).filter(models.Project.id == lookup_id).first()
    if project is None and request_id:
        project = db.query(models.Project).filter(models.Project.request_id == request_id).first()
    if project is not None:
        # Keep workspace ownership aligned with the parent request (Round 3).
        if getattr(project, "workspace_id", None) is None and project.request_id:
            owner_request = db.query(models.Request).filter(models.Request.id == project.request_id).first()
            if owner_request is not None and getattr(owner_request, "workspace_id", None):
                project.workspace_id = owner_request.workspace_id
        return project
    request = db.query(models.Request).filter(models.Request.id == lookup_id).first()
    if request is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if not create_if_missing:
        raise HTTPException(status_code=404, detail="Project not found")
    payload = _analysis_payload(db, request.id)
    overview = payload.get("project_overview") or {}
    project_type = "software"
    for req in payload.get("requirements") or []:
        if req.get("type") == "project_type" and req.get("statement"):
            project_type = str(req.get("statement"))[:120]
            break
    project = models.Project(
        id=request.id,
        request_id=request.id,
        name=request.title or "Untitled project",
        slug=slugify(request.title or request.id),
        description=str(overview.get("summary") or request.original_text or "")[:4000],
        project_type=project_type,
        lifecycle_status="requirements",
        workspace_id=getattr(request, "workspace_id", None),
        created_by=getattr(request, "created_by", None),
        created_at=now(),
        updated_at=now(),
    )
    db.add(project)
    try:
        db.commit()
    except IntegrityError:
        # Two parallel requests can lazily create the same 1:1 project; the
        # loser of the race reads the winner's row instead of returning 500.
        db.rollback()
        project = db.query(models.Project).filter(models.Project.id == request.id).first()
        if project is None:
            raise
        return project
    db.refresh(project)
    return project


def get_project(db: Session, project_id: str) -> models.Project:
    return ensure_project(db, project_id=project_id, create_if_missing=False)


def project_dict(project: models.Project) -> dict[str, Any]:
    return {
        "id": project.id,
        "project_id": project.id,
        "request_id": project.request_id,
        "name": project.name,
        "slug": project.slug,
        "description": project.description,
        "project_type": project.project_type,
        "lifecycle_status": project.lifecycle_status,
        "workspace_id": getattr(project, "workspace_id", None),
        "created_by": getattr(project, "created_by", None),
        "created_at": project.created_at,
        "updated_at": project.updated_at,
    }


def latest_analysis_payload(db: Session, project: models.Project) -> dict[str, Any]:
    return _analysis_payload(db, project.request_id)


def latest_baseline(db: Session, project_id: str) -> models.ProjectBaseline | None:
    return (
        db.query(models.ProjectBaseline)
        .filter(models.ProjectBaseline.project_id == project_id)
        .order_by(models.ProjectBaseline.version.desc())
        .first()
    )


def baseline_dict(baseline: models.ProjectBaseline) -> dict[str, Any]:
    try:
        snapshot = json.loads(baseline.snapshot_json or "{}")
    except ValueError:
        snapshot = {}
    return {
        "id": baseline.id,
        "baseline_id": baseline.id,
        "project_id": baseline.project_id,
        "version": baseline.version,
        "approval_state": baseline.approval_state,
        "approved_by": baseline.approved_by,
        "approved_at": baseline.approved_at,
        "created_at": baseline.created_at,
        "snapshot": snapshot,
    }


def build_snapshot(db: Session, project: models.Project) -> dict[str, Any]:
    payload = latest_analysis_payload(db, project)
    request = (
        db.query(models.Request).filter(models.Request.id == project.request_id).first()
        if project.request_id else None
    )
    session = (
        db.query(models.PlanningSession)
        .filter(models.PlanningSession.project_id == project.id)
        .order_by(models.PlanningSession.created_at.desc())
        .first()
    )
    plan_answers: list[dict[str, Any]] = []
    plan: dict[str, Any] = {}
    if session is not None:
        plan_answers = [
            {"question_id": a.question_id, "question": a.question, "answer": a.answer, "source": a.source, "created_at": a.created_at}
            for a in db.query(models.PlanAnswer)
            .filter(models.PlanAnswer.session_id == session.id)
            .order_by(models.PlanAnswer.created_at.asc())
            .all()
        ]
        try:
            plan = json.loads(session.plan_json or "{}")
        except ValueError:
            plan = {}
    requirements = []
    payload_questions = payload.get("questions") or []
    for req in payload.get("requirements") or []:
        # Preserve every human-in-the-loop / multilingual field computed by the
        # analysis (human_answer, resolution_source, actor, action, condition,
        # original_question, category, evidence, ...). Dropping them here made
        # the approved snapshot and SRS disagree with the brief and lose the
        # provenance of answered decisions.
        item = dict(req)
        item["id"] = req.get("id") or uid()
        item["statement"] = req.get("statement") or req.get("text") or ""
        item["type"] = req.get("type") or req.get("category") or "feature"
        item["category"] = req.get("category") or item["type"]
        item["status"] = req.get("status") or "unclear"
        item["conflict_flag"] = bool(req.get("conflict_flag"))
        # Explicit exclusions (including scope-change decisions such as
        # "Out of scope: ...") must survive the approved-baseline snapshot;
        # otherwise the SRS generator would treat them as confirmed scope.
        item["exclusion"] = bool(req.get("exclusion")) or str(item["type"]).lower() == "exclusion"
        item["quote"] = req.get("quote")
        item["start_char"] = req.get("start_char", -1)
        item["end_char"] = req.get("end_char", -1)
        item["evidence_status"] = req.get("evidence_status") or "needs_confirmation"
        item["semantic_support"] = req.get("semantic_support") or "supported"
        item["priority"] = req.get("priority") or "should"
        item["reason"] = req.get("reason") or ""
        item["human_answer"] = req.get("human_answer") or ""
        item["answer"] = req.get("answer") or ""
        item["resolution_source"] = req.get("resolution_source") or ""
        item["resolved_question_id"] = req.get("resolved_question_id") or ""
        item["resolution"] = req.get("resolution") or ("human_approved" if item["resolution_source"] == "question_answer" else "")
        item["resolved"] = bool(req.get("resolved")) or item["resolution_source"] == "question_answer"
        item["original_statement"] = req.get("original_statement") or ""
        item["original_question"] = req.get("original_question") or req.get("question_text") or ""
        item["question_text"] = req.get("question_text") or req.get("original_question") or ""
        item["approved_by"] = req.get("approved_by") or ""
        item["approved_at"] = req.get("approved_at") or ""
        item["evidence"] = list(req.get("evidence") or [])
        requirements.append(item)

    # Build the current answer set: each question contributes only its latest
    # human answer. PlanAnswer rows are append-only (corrections and duplicate
    # submissions leave older rows behind) and the clarification-question
    # endpoint writes the analysis payload rather than PlanAnswer. Keeping every
    # historical row made approved snapshots and SRS decisions show superseded
    # answers next to (or instead of) the corrected answer.
    from app.services.plan_mode import _is_deferred_answer as _deferred

    def _answer_key(question_id: Any, question: Any) -> str:
        qid = str(question_id or "").strip()
        if qid:
            return qid
        return "text:" + re.sub(r"\s+", " ", str(question or "")).strip().casefold()

    def _answer_time(value: Any) -> datetime:
        text = str(value or "").strip()
        if not text:
            return datetime.min.replace(tzinfo=timezone.utc)
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return datetime.min.replace(tzinfo=timezone.utc)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    payload_question_list = [q for q in payload_questions if isinstance(q, dict)]
    analysis_by_key: dict[str, dict[str, Any]] = {}
    analysis_key_by_text: dict[str, str] = {}
    for q in payload_question_list:
        key = _answer_key(q.get("id"), q.get("text"))
        analysis_by_key[key] = q
        text_key = _answer_key("", q.get("text"))
        if text_key != "text:":
            analysis_key_by_text[text_key] = key

    latest_plan: dict[str, dict[str, Any]] = {}
    for item in plan_answers:
        key = _answer_key(item.get("question_id"), item.get("question"))
        if not str(item.get("question_id") or "").strip():
            key = analysis_key_by_text.get(key, key)
        # Rows arrive in ascending created_at order, so the last row wins.
        latest_plan[key] = item

    merged_answers: dict[str, dict[str, Any]] = dict(latest_plan)
    for key, q in analysis_by_key.items():
        answered_at = str(q.get("answered_at") or "").strip()
        q_answer = str(q.get("answer") or "").strip()
        plan_item = latest_plan.get(key)
        if plan_item is not None and _answer_time(plan_item.get("created_at")) > _answer_time(answered_at):
            # A newer Plan Mode answer is authoritative: Plan Mode records
            # answers as PlanAnswer rows without rewriting the analysis payload.
            continue
        if not answered_at and not q_answer:
            # Never answered through the clarification endpoint. Keep a Plan
            # Mode answer if one exists; otherwise there is nothing to record.
            continue
        if not q_answer or _deferred(q_answer):
            # Clearing or deferring an answer supersedes any older PlanAnswer.
            merged_answers.pop(key, None)
            continue
        merged_answers[key] = {
            "question_id": q.get("id"),
            "question": q.get("text") or "",
            "answer": q_answer,
            "source": "question_answer",
            "created_at": answered_at or now(),
        }

    answers: list[dict[str, Any]] = []
    for item in merged_answers.values():
        answer_text = str(item.get("answer") or "").strip()
        if not answer_text or _deferred(answer_text):
            continue
        answers.append({
            "question_id": item.get("question_id"),
            "question": item.get("question") or "",
            "answer": answer_text,
            "source": item.get("source") or "user",
            "created_at": item.get("created_at") or now(),
        })
    brief = (
        db.query(models.Brief)
        .filter(models.Brief.request_id == project.request_id)
        .order_by(models.Brief.version.desc())
        .first()
        if project.request_id else None
    )
    brief_content: dict[str, Any] = {}
    if brief is not None:
        try:
            brief_content = json.loads(brief.sections_json or "{}")
        except ValueError:
            brief_content = {}
    return {
        "project": project_dict(project),
        "original_request": {
            "request_id": request.id if request else None,
            "original_text": request.original_text if request else "",
            "title": request.title if request else project.name,
            "client_name": request.client_name if request else "",
            "created_at": request.created_at if request else "",
        },
        "requirements": requirements,
        "findings": payload.get("findings") or [],
        "questions": payload.get("questions") or [],
        "dependencies": payload.get("dependencies") or [],
        "roles": payload.get("roles") or [],
        "project_overview": payload.get("project_overview") or {},
        "brief": brief_content,
        "answers": answers,
        "plan": plan,
        "captured_at": now(),
    }


def create_baseline(
    db: Session,
    project: models.Project,
    approved_by: str = "project owner",
    extra: dict[str, Any] | None = None,
) -> models.ProjectBaseline:
    previous = latest_baseline(db, project.id)
    version = (previous.version + 1) if previous else 1
    snapshot = build_snapshot(db, project)
    if extra:
        snapshot.update(extra)
    baseline = models.ProjectBaseline(
        id=uid(),
        project_id=project.id,
        version=version,
        snapshot_json=json.dumps(snapshot, ensure_ascii=False),
        approval_state="approved",
        approved_by=approved_by or "project owner",
        approved_at=now(),
        created_at=now(),
    )
    db.add(baseline)
    db.commit()
    db.refresh(baseline)
    return baseline
