import json
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app import models, schemas
from app.config import get_settings
from app.database import get_db
from app.services.ask import answer as answer_about_request
from app.services.brief import brief_to_markdown, compose_brief, merge_brief_3way
from app.services.intent import proposed_change_from_text
from app.services.question_rules import apply_answer_rules
from app.services.question_lifecycle import (
    confirm_linked_requirement,
    refresh_analysis_after_answer,
    reopen_linked_requirement,
    resolve_missing_requirement,
)
from app.services.equivalence import compare_analyses
from app.services.pipeline import analyze
from app.services import audit_log, auth, project_service, scope_ledger, usage_tracking
from app.services.access import guard_request, resolve_project_for_guard
from app.services.auth import AccessContext

# Public (unauthenticated) endpoints. Everything else is protected by the
# router-level authorization guard and denies by default.
public_router = APIRouter(prefix="/api")
router = APIRouter(prefix="/api", dependencies=[Depends(guard_request)])
settings = get_settings()


def _ctx(ctx: AccessContext | None) -> AccessContext | None:
    return ctx if isinstance(ctx, AccessContext) else None


def _actor_label(ctx: AccessContext | None = None) -> str:
    context = _ctx(ctx)
    if context is not None:
        return context.actor_label
    label = auth.current_actor()
    return label if label and label != "system" else "You"


def _actor_id(ctx: AccessContext | None = None) -> str | None:
    context = _ctx(ctx)
    return context.user_id if context is not None else None


def _workspace_id(ctx: AccessContext | None = None) -> str | None:
    context = _ctx(ctx)
    return context.workspace_id if context is not None else None


def _log_event(
    db: Session,
    ctx: AccessContext | None,
    request_id: str | None,
    action: str,
    detail: dict[str, Any] | None = None,
    project_id: str | None = None,
) -> None:
    """Append a hash-chained audit event to the active workspace (best effort)."""
    context = _ctx(ctx)
    if context is None:
        return
    audit_log.record(
        db,
        workspace_id=context.workspace_id,
        project_id=project_id or request_id,
        action=action,
        actor_user_id=context.user_id,
        actor_label=context.actor_label,
        target_type="request",
        target_id=request_id or "",
        detail=detail or {},
    )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _uid() -> str:
    return uuid.uuid4().hex


def _audit(
    db: Session,
    request_id: str,
    action: str,
    detail: dict[str, Any] | None = None,
    ctx: AccessContext | None = None,
) -> None:
    db.add(
        models.Audit(
            id=_uid(),
            request_id=request_id,
            action=action,
            actor=_actor_label(ctx)[:80],
            detail_json=json.dumps(detail or {}, ensure_ascii=False),
        )
    )


def _get_request(db: Session, request_id: str, ctx: AccessContext | None = None) -> models.Request:
    record = db.query(models.Request).filter(models.Request.id == request_id).first()
    if record is None:
        raise HTTPException(status_code=404, detail="Request not found")
    context = _ctx(ctx)
    if context is not None and record.workspace_id != context.workspace_id:
        # Cross-workspace records are indistinguishable from missing ones.
        raise HTTPException(status_code=404, detail="Request not found")
    return record


def _latest_analysis(db: Session, request_id: str) -> models.Analysis:
    record = (
        db.query(models.Analysis)
        .filter(models.Analysis.request_id == request_id)
        .order_by(models.Analysis.created_at.desc())
        .first()
    )
    if record is None:
        raise HTTPException(status_code=404, detail="No analysis found. Run analysis first.")
    return record


def _payload(record: models.Analysis) -> dict[str, Any]:
    return json.loads(record.result_json)


def _request_dict(record: models.Request) -> dict[str, Any]:
    latest = max(record.analyses, key=lambda a: a.created_at) if record.analyses else None
    analysis_summary: dict[str, Any] = {}
    if latest is not None:
        try:
            analysis_summary = json.loads(latest.result_json).get("summary", {})
        except (TypeError, ValueError):
            analysis_summary = {}
    return {
        "id": record.id,
        "title": record.title,
        "client_name": record.client_name,
        "original_text": record.original_text,
        "raw_text": record.original_text,
        "status": record.status,
        "analysis_state": record.analysis_state,
        "domain_override": record.domain_override or "",
        "domain_confirmed": bool(record.domain_confirmed),
        "model_name": record.model_name,
        "model_version": record.model_version,
        "prompt_version": record.prompt_version,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "needs_review": record.analysis_state == "done" and record.status != "approved",
        "analysis_summary": analysis_summary,
        "segments": [
            {"id": s.id, "index": s.index, "text": s.text, "start": s.start_char, "end": s.end_char}
            for s in sorted(record.segments, key=lambda s: s.index)
        ],
    }


def _brief_dict(brief: models.Brief) -> dict[str, Any]:
    content = json.loads(brief.sections_json)
    return {
        "id": brief.id,
        "request_id": brief.request_id,
        "content": content,
        "sections": content,
        "version": brief.version,
        "approved": brief.approved,
        "updated_at": brief.updated_at,
        "approved_by": brief.approved_by,
        "approved_at": brief.approved_at,
        "parent_version": brief.parent_version,
        "source": brief.source,
        "change_set_id": brief.change_set_id,
    }


def _change_dict(record: models.ProposedChange) -> dict[str, Any]:
    return {
        "id": record.id,
        "request_id": record.request_id,
        "analysis_id": record.analysis_id,
        "source_text": record.source_text,
        "normalized_text": record.normalized_text,
        "intent": record.intent,
        "status": record.status,
        "confidence": record.confidence,
        "signals": json.loads(record.signals_json or "[]"),
        "review_note": record.review_note,
        "reviewed": record.reviewed,
        "created_at": record.created_at,
        "reviewed_at": record.reviewed_at,
    }


@public_router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "briefready"}


@router.get("/usage/summary")
def usage_summary(
    request_id: str | None = Query(None),
    ctx: AccessContext = Depends(guard_request),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Real token/latency/cost summary from usage records only (scoped to the active workspace)."""
    if request_id:
        _get_request(db, request_id, ctx)
        return usage_tracking.summary(request_id)
    scoped = usage_tracking.scoped_summary(
        [r.id for r in db.query(models.Request.id).filter(models.Request.workspace_id == ctx.workspace_id).all()]
    )
    return scoped


@router.get("/requests/{request_id}/usage")
def request_usage(
    request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)
) -> dict[str, Any]:
    _get_request(db, request_id, ctx)
    return usage_tracking.summary(request_id)


@public_router.get("/config")
def public_config() -> dict[str, Any]:
    """Non-secret runtime configuration for the Settings screen."""
    return {
        "llm_provider": settings.llm_provider,
        "llm_model": settings.llm_model,
        "max_input_chars": settings.max_input_chars,
        "prompt_version": settings.prompt_version,
        "model_version": settings.model_version,
        "database": "postgresql" if settings.database_url.startswith("postgresql") else "sqlite",
        "auth_required": True,
        "demo_accounts": bool(settings.seed_demo_accounts),
    }


@router.get("/dashboard/summary")
def dashboard_summary(
    db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)
) -> dict[str, Any]:
    """Every number here is computed from the database, scoped to the active workspace."""
    requests = (
        db.query(models.Request)
        .filter(models.Request.workspace_id == ctx.workspace_id)
        .order_by(models.Request.updated_at.desc())
        .all()
    )
    request_ids = [r.id for r in requests]
    requirements = (
        db.query(models.Requirement).filter(models.Requirement.request_id.in_(request_ids)).all()
        if request_ids
        else []
    )
    findings_count = (
        db.query(models.Finding).filter(models.Finding.request_id.in_(request_ids)).count() if request_ids else 0
    )
    analyzed = [r for r in requests if r.analysis_state == "done"]
    approved = [r for r in requests if r.status == "approved"]
    needs_review = [r for r in analyzed if r.status != "approved"]
    return {
        "total_requests": len(requests),
        "analyzed_requests": len(analyzed),
        "needs_review_requests": len(needs_review),
        "approved_requests": len(approved),
        "pending_requests": sum(1 for r in requests if r.analysis_state == "pending"),
        "failed_requests": sum(1 for r in requests if r.analysis_state == "failed"),
        "total_requirements": len(requirements),
        "confirmed_requirements": sum(1 for r in requirements if r.status == "confirmed"),
        "unclear_requirements": sum(1 for r in requirements if r.status == "unclear"),
        "missing_requirements": sum(1 for r in requirements if r.status == "missing"),
        "total_findings": findings_count,
        "recent_requests": [_request_dict(r) for r in requests[:5]],
        "workspace_id": ctx.workspace_id,
        "role": ctx.role,
    }


@router.post("/analyze", response_model=schemas.AnalysisOut)
def analyze_text(payload: schemas.CreateRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Preview an analysis without persisting it."""
    result = analyze(payload.text, payload.title, payload.client_name, db=db)
    return {"id": "preview", "request_id": "preview", "created_at": _now(), **result}


@router.post("/compare", response_model=schemas.CompareOut)
def compare_texts(payload: schemas.CompareIn) -> dict[str, Any]:
    """Compare two client briefs by canonical requirement concepts.

    The comparison runs the real analysis pipeline for both texts, then aligns
    confirmed requirements semantically. Original quotes are preserved and never
    rewritten to match.
    """
    left = analyze(payload.left_text, payload.left_title)
    right = analyze(payload.right_text, payload.right_title)
    return compare_analyses(left, right)


@router.post("/requests", response_model=schemas.RequestOut, status_code=201)
def create_request(
    payload: schemas.CreateRequest, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)
) -> dict[str, Any]:
    if not (payload.text or "").strip():
        raise HTTPException(status_code=422, detail="The client request cannot be empty or whitespace")
    record = models.Request(
        id=_uid(),
        title=(payload.title or "").strip() or "Untitled request",
        client_name=(payload.client_name or "").strip(),
        original_text=payload.text,
        model_name=settings.model_name,
        model_version=settings.model_version,
        prompt_version=settings.prompt_version,
        workspace_id=ctx.workspace_id,
        created_by=ctx.user_id,
    )
    db.add(record)
    from app.services import scope_change as scope_change_service

    scope_change_service.ensure_initial_message(db, record)
    _audit(db, record.id, "request_created", {"title": payload.title}, ctx=ctx)
    _log_event(db, ctx, record.id, "request_created", {"title": record.title})
    db.commit()
    db.refresh(record)
    return _request_dict(record)


@router.get("/requests", response_model=list[schemas.RequestOut])
def list_requests(
    q: str | None = Query(None, max_length=200),
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> list[dict[str, Any]]:
    records = (
        db.query(models.Request)
        .filter(models.Request.workspace_id == ctx.workspace_id)
        .order_by(models.Request.updated_at.desc())
        .all()
    )
    if ctx.role != "owner":
        from app.services.access import visible_project_ids

        visible = visible_project_ids(db, ctx)
        records = [r for r in records if r.id in visible]
    needle = (q or "").strip().lower()
    if needle:
        records = [
            r
            for r in records
            if needle in (r.title or "").lower()
            or needle in (r.client_name or "").lower()
            or needle in (r.original_text or "").lower()
            or any(
                needle in (req.statement or "").lower() or needle in (req.quote or "").lower()
                for req in r.requirements
            )
        ]
    return [_request_dict(r) for r in records]


@router.patch("/requests/{request_id}", response_model=schemas.RequestOut)
def update_request(
    request_id: str,
    payload: schemas.RequestUpdate,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, Any]:
    record = _get_request(db, request_id, ctx)
    if payload.title is not None:
        title = payload.title.strip()
        if not title:
            raise HTTPException(status_code=422, detail="Title cannot be empty")
        record.title = title[:300]
    if payload.client_name is not None:
        record.client_name = payload.client_name.strip()[:120]
    record.updated_at = _now()
    _audit(db, request_id, "request_updated", {"title": record.title}, ctx=ctx)
    db.commit()
    db.refresh(record)
    return _request_dict(record)


@router.get("/requests/{request_id}", response_model=schemas.RequestOut)
def get_request(
    request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)
) -> dict[str, Any]:
    return _request_dict(_get_request(db, request_id, ctx))


@router.delete("/requests/{request_id}", status_code=204)
def delete_request(
    request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)
) -> Response:
    record = _get_request(db, request_id, ctx)
    _log_event(db, ctx, request_id, "request_deleted", {"title": record.title})
    db.delete(record)
    db.commit()
    return Response(status_code=204)


_ANALYSIS_LOCKS_GUARD = threading.Lock()
_ANALYSIS_LOCKS: dict[str, threading.Lock] = {}


def _analysis_lock_for(request_id: str) -> threading.Lock:
    with _ANALYSIS_LOCKS_GUARD:
        lock = _ANALYSIS_LOCKS.get(request_id)
        if lock is None:
            lock = threading.Lock()
            _ANALYSIS_LOCKS[request_id] = lock
        return lock


@router.post("/requests/{request_id}/analyze", response_model=schemas.AnalysisOut)
def analyze_request(
    request_id: str,
    force: bool = False,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, Any]:
    with _analysis_lock_for(request_id):
        return _analyze_request_impl(request_id, bool(force), db, ctx)


def _analyze_request_impl(request_id: str, force: bool, db: Session, ctx: AccessContext) -> dict[str, Any]:
    record = _get_request(db, request_id, ctx)
    # Repeated POSTs (double click/retry) return the existing analysis instead
    # of creating duplicate rows. Explicit re-analysis (domain override) passes
    # force=True and records a new analysis.
    if not force:
        existing = (
            db.query(models.Analysis)
            .filter(models.Analysis.request_id == request_id)
            .order_by(models.Analysis.created_at.desc())
            .first()
        )
        if existing is not None:
            return {
                "id": existing.id,
                "request_id": request_id,
                "created_at": existing.created_at,
                **_payload(existing),
            }
    record.analysis_state = "pending"
    db.commit()
    analysis_id = _uid()
    usage_tracking.set_context(request_id=request_id, analysis_id=analysis_id)
    try:
        result = analyze(record.original_text, record.title, record.client_name, db=db, domain_override=record.domain_override or None)
    except Exception as exc:
        record.analysis_state = "failed"
        db.commit()
        usage_tracking.clear_context()
        raise HTTPException(status_code=500, detail=f"Analysis failed: {exc}") from exc

    for index, segment in enumerate(result["segments"]):
        db.add(
            models.Segment(
                id=_uid(), request_id=request_id, index=index, text=segment["text"],
                start_char=segment["start"], end_char=segment["end"],
            )
        )

    analysis = models.Analysis(
        id=analysis_id, request_id=request_id, engine=result["engine"],
        status=result.get("status", "complete"), result_json=json.dumps(result),
    )
    db.add(analysis)
    db.flush()

    for req in result["requirements"]:
        evidence = req.get("evidence") or []
        db.add(
            models.Requirement(
                id=req["id"], request_id=request_id, segment_id=evidence[0]["segment_id"] if evidence else "",
                statement=req["statement"], type=req["type"], quote=req.get("quote"),
                start_char=req.get("start_char", -1), end_char=req.get("end_char", -1),
                quote_found=req.get("quote_found", False), semantic_support=req.get("semantic_support", "supported"),
                status=req["status"], conflict_flag=req.get("conflict_flag", False),
                evidence_status=req.get("evidence_status", "needs_confirmation"),
                reason=req.get("reason", ""), llm_confidence=req.get("confidence", 0.0),
            )
        )

    for finding in result["findings"]:
        evidence = finding.get("evidence") or []
        db.add(
            models.Finding(
                id=finding["id"], request_id=request_id, analysis_id=analysis.id, type=finding["type"],
                dimension=finding["dimension"], issue=finding["issue"],
                why_it_matters=finding["why_it_matters"], what_could_go_wrong=finding["what_could_go_wrong"],
                clarification_question=finding["clarification_question"], trigger_text=finding["trigger_text"],
                start_char=evidence[0]["start"] if evidence else -1,
                end_char=evidence[0]["end"] if evidence else -1,
                severity=finding["severity"], evidence_json=json.dumps(evidence),
            )
        )

    for question in result["questions"]:
        db.add(
            models.Question(
                id=question["id"], analysis_id=analysis.id, finding_id=question.get("finding_id", ""),
                text=question["text"], priority=question["priority"], resolved=False,
                answer="", evidence_json=json.dumps(question.get("evidence", [])),
            )
        )

    for dependency in result["dependencies"]:
        db.add(
            models.Dependency(
                id=dependency["id"], request_id=request_id, from_requirement=dependency["from_requirement"],
                to_decision=dependency["to_decision"], explanation=dependency["explanation"],
            )
        )

    change = proposed_change_from_text(record.original_text)
    approved_brief = (
        db.query(models.Brief)
        .filter(models.Brief.request_id == request_id, models.Brief.approved.is_(True))
        .order_by(models.Brief.version.desc())
        .first()
    )
    # A modification is recorded as a proposal. It must not supersede an
    # approved brief; an approved brief stays the latest visible version.
    if change is None or approved_brief is None:
        db.add(
            models.Brief(
                id=_uid(), request_id=request_id, analysis_id=analysis.id, version=1,
                sections_json=json.dumps(result["brief"], ensure_ascii=False), approved=False,
                workspace_id=record.workspace_id, source="analysis",
            )
        )
    if change is not None:
        db.add(
            models.ProposedChange(
                id=_uid(), request_id=request_id, analysis_id=analysis.id,
                source_text=change["source_text"], normalized_text=change["normalized_text"],
                intent=change["intent"], status=change["status"], confidence=change["confidence"],
                signals_json=json.dumps(change["signals"]),
            )
        )
        _audit(db, request_id, "modification_recorded", {"analysis_id": analysis.id}, ctx=ctx)
    record.analysis_state = "done"
    record.model_name = result["model_name"]
    record.model_version = result["model_version"]
    record.prompt_version = result["prompt_version"]
    record.updated_at = _now()
    _audit(
        db,
        request_id,
        "analysis_run",
        {
            "engine": result["engine"],
            "analysis_id": analysis.id,
            "status": result.get("status", "complete"),
            "validation_mode": result.get("validation_mode", "deterministic_overlap"),
            "masked_spans": len((result.get("input_guard") or {}).get("masked_spans") or []),
        },
        ctx=ctx,
    )
    _log_event(
        db,
        ctx,
        request_id,
        "analysis_run",
        {"analysis_id": analysis.id, "engine": result["engine"], "language": (result.get("language") or {}).get("code")},
    )
    db.commit()
    usage_tracking.clear_context()
    return {"id": analysis.id, "request_id": request_id, "created_at": analysis.created_at, **result}


@router.get("/requests/{request_id}/analysis", response_model=schemas.AnalysisOut)
def get_analysis(request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> dict[str, Any]:
    _get_request(db, request_id, ctx)
    analysis = _latest_analysis(db, request_id)
    return {"id": analysis.id, "request_id": request_id, "created_at": analysis.created_at, **_payload(analysis)}


@router.get("/requests/{request_id}/findings", response_model=list[schemas.FindingOut])
def get_findings(request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> list[dict[str, Any]]:
    _get_request(db, request_id, ctx)
    return _payload(_latest_analysis(db, request_id))["findings"]


@router.post("/requests/{request_id}/findings/{finding_id}/dismiss")
def dismiss_finding(
    request_id: str, finding_id: str, payload: dict[str, str], db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, str]:
    """Record a finding dismissal with a note in the audit trail."""
    _get_request(db, request_id, ctx)
    _audit(db, request_id, "finding_dismissed", {"finding_id": finding_id, "note": payload.get("note", "")})
    db.commit()
    return {"status": "dismissed", "finding_id": finding_id}


@router.get("/requests/{request_id}/dependencies", response_model=list[schemas.DependencyOut])
def get_dependencies(request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> list[dict[str, Any]]:
    _get_request(db, request_id, ctx)
    return _payload(_latest_analysis(db, request_id))["dependencies"]


@router.get("/requests/{request_id}/questions", response_model=list[schemas.QuestionOut])
def get_questions(request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> list[dict[str, Any]]:
    _get_request(db, request_id, ctx)
    return _payload(_latest_analysis(db, request_id))["questions"]


@router.patch("/requests/{request_id}/questions/{question_id}", response_model=schemas.QuestionOut)
def answer_question(
    request_id: str, question_id: str, payload: dict[str, Any], db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, Any]:
    """Persist an answer and apply deterministic question lifecycle rules.

    One transaction performs the whole update: answer history, conditional
    follow-ups/retirement, linked missing-decision confirmation, radar
    recomputation, and a three-way-merged draft brief version that preserves
    manual edits while leaving approved baseline rows immutable.
    """
    record = _get_request(db, request_id, ctx)
    # Serialise with brief saves so version numbering and the latest-brief
    # base for the three-way merge cannot race each other.
    with _BRIEF_SAVE_LOCK:
        analysis = _latest_analysis(db, request_id)
        result = _payload(analysis)
        questions = result.get("questions") or []
        target = next((q for q in questions if q.get("id") == question_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Question not found")

        title = record.title or "Untitled request"
        client_name = record.client_name or ""
        previous_answer_before = str(target.get("answer") or "")
        old_auto = compose_brief(
            title, client_name, result.get("requirements") or [], questions, result.get("radar") or {}
        )
        timestamp = _now()
        actor = _actor_label(ctx)
        outcome = apply_answer_rules(
            questions,
            question_id,
            str(payload.get("answer", "") or ""),
            timestamp=timestamp,
            actor=actor,
        )
        if outcome is None:
            raise HTTPException(status_code=404, detail="Question not found")
        updated = outcome["question"]

        # Idempotent re-submission of the same settled answer: no duplicate
        # history, follow-ups, audit entry or brief version.
        if not outcome["changed"]:
            return updated

        linked = None
        reopened = None
        requirement_changed = False
        from app.services.plan_mode import _is_deferred_answer

        # Keep the latest Plan Mode answer row in step with answers/corrections
        # saved through the clarification-question endpoint. The guided UI
        # records the first answer through Plan Mode but edits and corrections
        # through this endpoint, so without this sync PlanAnswer (and therefore
        # approved snapshots and SRS decisions) kept the superseded answer.
        project_row = (
            db.query(models.Project)
            .filter(models.Project.request_id == request_id)
            .first()
        )
        if project_row is not None:
            latest_session = (
                db.query(models.PlanningSession)
                .filter(models.PlanningSession.project_id == project_row.id)
                .order_by(models.PlanningSession.created_at.desc())
                .first()
            )
            if latest_session is not None:
                plan_rows = (
                    db.query(models.PlanAnswer)
                    .filter(
                        models.PlanAnswer.session_id == latest_session.id,
                        models.PlanAnswer.question_id == question_id,
                    )
                    .order_by(models.PlanAnswer.created_at.asc())
                    .all()
                )
                user_plan_rows = [
                    row for row in plan_rows
                    if str(row.source or "user") != "follow_up_rule"
                ]
                if user_plan_rows:
                    user_plan_rows[-1].answer = outcome["normalized_answer"] or "Decide later"

        normalized_answer = str(outcome.get("normalized_answer") or "").strip()
        if normalized_answer and not _is_deferred_answer(normalized_answer):
            linked = resolve_missing_requirement(
                updated, result.get("findings") or [], result.get("requirements") or []
            )
            if linked is not None:
                requirement_changed = confirm_linked_requirement(
                    updated,
                    linked,
                    result.get("findings") or [],
                    answer=normalized_answer,
                    timestamp=timestamp,
                    actor=actor,
                )
                req_row = (
                    db.query(models.Requirement)
                    .filter(models.Requirement.id == linked.get("id"))
                    .first()
                )
                if req_row is not None:
                    req_row.statement = linked.get("statement", req_row.statement)
                    req_row.status = linked.get("status", "confirmed")
                    req_row.evidence_status = linked.get("evidence_status", "human_approved")
                    req_row.reason = linked.get("reason", "")
        else:
            # Clearing an answer or answering "Decide later" removes a
            # previous human approval from scope instead of leaving a stale
            # confirmed requirement and SRS decision behind.
            linked_id = str(updated.get("linked_requirement_id") or "")
            reopened = next(
                (
                    r for r in (result.get("requirements") or [])
                    if linked_id and r.get("id") == linked_id
                ),
                None,
            )
            if reopened is not None:
                requirement_changed = reopen_linked_requirement(
                    reopened,
                    result.get("findings") or [],
                    question=updated,
                    timestamp=timestamp,
                    actor=actor,
                )
                req_row = (
                    db.query(models.Requirement)
                    .filter(models.Requirement.id == reopened.get("id"))
                    .first()
                )
                if req_row is not None:
                    req_row.statement = reopened.get("statement", req_row.statement)
                    req_row.status = reopened.get("status", "missing")
                    req_row.evidence_status = reopened.get("evidence_status", "needs_confirmation")
                    req_row.reason = reopened.get("reason", "")

        refresh_analysis_after_answer(result)
        new_auto = compose_brief(
            title, client_name, result.get("requirements") or [], result.get("questions") or [],
            result.get("radar") or {},
        )

        new_brief_version: int | None = None
        latest = (
            db.query(models.Brief)
            .filter(models.Brief.request_id == request_id)
            .order_by(models.Brief.version.desc())
            .first()
        )
        if latest is not None:
            try:
                latest_content = json.loads(latest.sections_json or "{}")
            except ValueError:
                latest_content = {}
            merged = merge_brief_3way(old_auto, latest_content, new_auto)
            if merged != latest_content:
                existing_versions = [
                    row.version
                    for row in db.query(models.Brief).filter(models.Brief.request_id == request_id).all()
                ]
                version = (max(existing_versions) if existing_versions else 0) + 1
                stamp = _now()
                brief = models.Brief(
                    id=_uid(),
                    request_id=request_id,
                    analysis_id=latest.analysis_id or analysis.id,
                    version=version,
                    sections_json=json.dumps(merged, ensure_ascii=False),
                    # Answers always produce an unapproved draft. If the
                    # latest row was an approved baseline it stays untouched;
                    # this new row is its unapproved child draft.
                    approved=False,
                    updated_at=stamp,
                    workspace_id=latest.workspace_id or _workspace_id(ctx),
                    parent_version=latest.version,
                    source="question_answers",
                )
                db.add(brief)
                new_brief_version = version
                had_manual_edits = latest_content != old_auto
                _audit(
                    db,
                    request_id,
                    "brief_recomposed_from_answers",
                    {
                        "version": version,
                        "parent_version": latest.version,
                        "parent_was_approved": bool(latest.approved),
                        "question_id": question_id,
                        "manual_edits_preserved": had_manual_edits,
                        "preserved_manual_edit_keys": [
                            key for key in latest_content
                            if key in merged and merged.get(key) != new_auto.get(key)
                            and latest_content.get(key) != old_auto.get(key)
                        ],
                    },
                    ctx=ctx,
                )
                _log_event(
                    db,
                    ctx,
                    request_id,
                    "brief_recomposed_from_answers",
                    {
                        "version": version,
                        "parent_version": latest.version,
                        "trigger": "question_answer",
                        "question_id": question_id,
                    },
                )

        analysis.result_json = json.dumps(result, ensure_ascii=False)
        result_questions = result.get("questions") or []
        question_by_id = {q.get("id"): q for q in result_questions}
        existing_rows = {
            row.id: row
            for row in db.query(models.Question).filter(models.Question.analysis_id == analysis.id).all()
        }
        for qid, qdata in question_by_id.items():
            row = existing_rows.get(qid)
            if row is not None:
                row.answer = str(qdata.get("answer") or "")
                row.resolved = bool(qdata.get("resolved"))
                row.text = str(qdata.get("text") or "")
                row.priority = str(qdata.get("priority") or "planning")
                row.finding_id = str(qdata.get("finding_id") or "")
                row.evidence_json = json.dumps(qdata.get("evidence") or [], ensure_ascii=False)
            else:
                db.add(
                    models.Question(
                        id=str(qid),
                        analysis_id=analysis.id,
                        finding_id=str(qdata.get("finding_id") or ""),
                        text=str(qdata.get("text") or ""),
                        priority=str(qdata.get("priority") or "planning"),
                        resolved=bool(qdata.get("resolved")),
                        answer=str(qdata.get("answer") or ""),
                        evidence_json=json.dumps(qdata.get("evidence") or [], ensure_ascii=False),
                    )
                )

        audit_detail: dict[str, Any] = {
            "question_id": question_id,
            "answer": outcome["normalized_answer"],
            "previous_answer": previous_answer_before,
            "answer_revision": updated.get("answer_revision", 0),
            "classification": outcome["classification"],
            "outcome": outcome["outcome"],
            "rule_id": outcome.get("rule_id", "generic"),
            "follow_up_ids": outcome.get("follow_up_ids", []),
            "created_follow_up_ids": outcome.get("created_ids", []),
            "retired_question_ids": outcome.get("retired_ids", []),
            "retired_reason": outcome.get("retired_reason", ""),
            "linked_requirement_id": linked.get("id") if linked else updated.get("linked_requirement_id", ""),
            "brief_version": new_brief_version,
        }
        _audit(db, request_id, "question_answered", audit_detail, ctx=ctx)
        if outcome.get("created_ids") or outcome.get("reactivated_ids"):
            _audit(
                db,
                request_id,
                "conditional_followups_created",
                {
                    "parent_question_id": question_id,
                    "rule_id": outcome.get("rule_id", "generic"),
                    "created_question_ids": outcome.get("created_ids", []),
                    "reactivated_question_ids": outcome.get("reactivated_ids", []),
                    "follow_up_ids": outcome.get("follow_up_ids", []),
                },
                ctx=ctx,
            )
        retired_ids = list(outcome.get("retired_ids") or [])
        if updated.get("status") == "retired":
            retired_ids.append(question_id)
        if retired_ids:
            _audit(
                db,
                request_id,
                "question_retired",
                {
                    "question_ids": retired_ids,
                    "parent_question_id": question_id,
                    "reason": outcome.get("retired_reason", ""),
                    "follow_up_state": updated.get("follow_up_state", ""),
                },
                ctx=ctx,
            )
        if linked is not None and requirement_changed:
            _audit(
                db,
                request_id,
                "missing_decision_confirmed_by_answer",
                {
                    "requirement_id": linked.get("id"),
                    "question_id": question_id,
                    "answer": outcome["normalized_answer"],
                    "evidence_status": "human_approved",
                    "status": "confirmed",
                },
                ctx=ctx,
            )
        _log_event(
            db,
            ctx,
            request_id,
            "question_answered",
            {
                "question_id": question_id,
                "answer_revision": updated.get("answer_revision", 0),
                "classification": outcome["classification"],
                "outcome": outcome["outcome"],
                "linked_requirement_id": linked.get("id") if linked else "",
            },
        )
        db.commit()
        return updated


@router.patch("/requirements/{requirement_id}", response_model=schemas.RequirementOut)
def update_requirement(requirement_id: str, payload: schemas.RequirementUpdate, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> dict[str, Any]:
    record = db.query(models.Requirement).filter(models.Requirement.id == requirement_id).first()
    if record is None:
        raise HTTPException(status_code=404, detail="Requirement not found")
    if payload.statement is not None:
        record.statement = payload.statement
    if payload.status is not None:
        if payload.status not in {"confirmed", "unclear", "missing"}:
            raise HTTPException(status_code=400, detail="Invalid status")
        record.status = payload.status
    if payload.evidence_status is not None:
        record.evidence_status = payload.evidence_status
    _audit(db, record.request_id, "requirement_updated", {"requirement_id": requirement_id}, ctx=ctx)
    db.commit()

    analysis = _latest_analysis(db, record.request_id)
    result = _payload(analysis)
    for req in result["requirements"]:
        if req["id"] == requirement_id:
            if payload.statement is not None:
                req["statement"] = payload.statement
                req["text"] = payload.statement
            if payload.status is not None:
                req["status"] = payload.status
            if payload.evidence_status is not None:
                req["evidence_status"] = payload.evidence_status
            break
    analysis.result_json = json.dumps(result)
    db.commit()
    return next(r for r in result["requirements"] if r["id"] == requirement_id)


@router.get("/requests/{request_id}/brief", response_model=schemas.BriefOut)
def get_brief(request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> dict[str, Any]:
    _get_request(db, request_id, ctx)
    brief = (
        db.query(models.Brief)
        .filter(models.Brief.request_id == request_id)
        .order_by(models.Brief.version.desc())
        .first()
    )
    if brief is None:
        raise HTTPException(status_code=404, detail="No brief found. Run analysis first.")
    return _brief_dict(brief)


_BRIEF_SAVE_LOCK = threading.Lock()


def _save_brief(request_id: str, payload: schemas.BriefUpdate, db: Session, ctx: AccessContext | None = None) -> dict[str, Any]:
    # Serialise version numbering inside this process: two editors saving at
    # once can never both be assigned the same next version. Callers that send
    # base_version also get a 409 conflict instead of silently overwriting a
    # newer edit.
    with _BRIEF_SAVE_LOCK:
        latest = (
            db.query(models.Brief)
            .filter(models.Brief.request_id == request_id)
            .order_by(models.Brief.version.desc())
            .first()
        )
        if latest is None:
            raise HTTPException(status_code=404, detail="No brief found. Run analysis first.")
        if payload.base_version is not None and payload.base_version != latest.version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Brief changed since version {payload.base_version} "
                    f"(current version {latest.version}). Reload before saving."
                ),
            )
        approved = bool(payload.approved) if payload.approved is not None else False
        try:
            unchanged = json.loads(latest.sections_json) == payload.content and bool(latest.approved) == approved
        except ValueError:
            unchanged = False
        if unchanged:
            return _brief_dict(latest)
        # Briefs are append-only: a save creates a new immutable version so the
        # Living Scope Ledger can diff any two versions side by side.
        existing_versions = [
            row.version
            for row in db.query(models.Brief).filter(models.Brief.request_id == request_id).all()
        ]
        version = (max(existing_versions) if existing_versions else 0) + 1
        stamp = _now()
        brief = models.Brief(
            id=_uid(), request_id=request_id, analysis_id=latest.analysis_id,
            version=version, sections_json=json.dumps(payload.content, ensure_ascii=False),
            approved=approved, updated_at=stamp,
            workspace_id=latest.workspace_id or _workspace_id(ctx),
            approved_by=_actor_label(ctx) if approved else "",
            approved_by_user_id=_actor_id(ctx) if approved else None,
            approved_at=stamp if approved else None,
            parent_version=latest.version,
            source="manual_edit",
        )
        db.add(brief)
        _audit(db, request_id, "brief_edited", {"version": version, "parent_version": latest.version}, ctx=ctx)
        _log_event(db, ctx, request_id, "brief_edited", {"version": version, "parent_version": latest.version})
        db.commit()
        db.refresh(brief)
        return _brief_dict(brief)


@router.get("/requests/{request_id}/brief/versions")
def brief_versions(request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> list[dict[str, Any]]:
    """Every stored brief version, oldest first, for side-by-side comparison."""
    _get_request(db, request_id, ctx)
    rows = (
        db.query(models.Brief)
        .filter(models.Brief.request_id == request_id)
        .order_by(models.Brief.version.asc())
        .all()
    )
    versions = []
    for row in rows:
        try:
            section_count = len(json.loads(row.sections_json or "{}"))
        except ValueError:
            section_count = 0
        versions.append({
            "version": row.version, "approved": row.approved,
            "updated_at": row.updated_at, "sections": section_count,
            "approved_by": row.approved_by, "approved_at": row.approved_at,
            "parent_version": row.parent_version, "source": row.source,
            "change_set_id": row.change_set_id,
        })
    return versions


@router.get("/requests/{request_id}/brief/versions/{version}")
def brief_version(request_id: str, version: int, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> dict[str, Any]:
    _get_request(db, request_id, ctx)
    row = (
        db.query(models.Brief)
        .filter(models.Brief.request_id == request_id, models.Brief.version == version)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Brief version not found")
    return {
        "version": row.version, "approved": row.approved,
        "updated_at": row.updated_at, "content": json.loads(row.sections_json or "{}"),
        "approved_by": row.approved_by, "approved_at": row.approved_at,
        "parent_version": row.parent_version, "source": row.source,
        "change_set_id": row.change_set_id,
    }


@router.put("/requests/{request_id}/brief", response_model=schemas.BriefOut)
def update_brief(request_id: str, payload: schemas.BriefUpdate, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> dict[str, Any]:
    _get_request(db, request_id, ctx)
    return _save_brief(request_id, payload, db, ctx)


@router.patch("/requests/{request_id}/brief", response_model=schemas.BriefOut)
def patch_brief(request_id: str, payload: schemas.BriefUpdate, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> dict[str, Any]:
    _get_request(db, request_id, ctx)
    return _save_brief(request_id, payload, db, ctx)


@router.post("/requests/{request_id}/approve", response_model=schemas.BriefOut)
def approve_brief(request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> dict[str, Any]:
    record = _get_request(db, request_id, ctx)
    brief = (
        db.query(models.Brief)
        .filter(models.Brief.request_id == request_id)
        .order_by(models.Brief.version.desc())
        .first()
    )
    if brief is None:
        raise HTTPException(status_code=404, detail="No brief found. Run analysis first.")
    stamp = _now()
    brief.approved = True
    brief.updated_at = stamp
    brief.approved_by = _actor_label(ctx)
    brief.approved_by_user_id = _actor_id(ctx)
    brief.approved_at = stamp
    record.status = "approved"
    record.updated_at = stamp
    _audit(db, request_id, "brief_approved", {"version": brief.version, "approved_by": brief.approved_by}, ctx=ctx)
    _log_event(db, ctx, request_id, "brief_approved", {"version": brief.version, "approved_by": brief.approved_by})
    # Approving the brief also freezes an immutable project baseline snapshot
    # so the guided flow (Question -> Answer -> Brief -> Baseline -> SRS) can
    # generate an SRS without requiring a separate Plan Mode round trip.
    project = project_service.ensure_project(db, request_id=request_id)
    baseline = project_service.create_baseline(
        db,
        project,
        approved_by=_actor_label(ctx),
        extra={"approved_brief_version": brief.version, "request_id": request_id},
    )
    project.lifecycle_status = "approved"
    project.updated_at = stamp
    db.commit()
    db.refresh(brief)
    result = _brief_dict(brief)
    result["baseline"] = project_service.baseline_dict(baseline)
    return result


@router.get("/requests/{request_id}/export")
def export_brief(
    request_id: str,
    format: str = Query("md", pattern="^(md|txt)$"),
    scope: str = Query("brief", pattern="^(brief|questions)$"),
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> Response:
    record = _get_request(db, request_id, ctx)
    if scope == "questions":
        analysis = (
            db.query(models.Analysis)
            .filter(models.Analysis.request_id == request_id)
            .order_by(models.Analysis.created_at.desc())
            .first()
        )
        if analysis is None:
            raise HTTPException(status_code=404, detail="No analysis found. Run analysis first.")
        payload = json.loads(analysis.result_json)
        questions = [
            q for q in payload.get("questions", [])
            if q.get("status") != "retired"
            and q.get("follow_up_state") not in {"retired", "parent_retired"}
        ]
        lines = [f"# Clarification questions - {record.title}", ""]
        for index, question in enumerate(questions, start=1):
            lines.append(f"{index}. [{question.get('priority', 'planning').upper()}] {question.get('text', '')}")
        markdown = "\n".join(lines).strip() + "\n"
        _audit(db, request_id, "questions_exported", {"format": format, "count": len(questions)})
        db.commit()
        filename = f"questions-{request_id[:8]}.{format}"
        media = "text/plain; charset=utf-8" if format == "txt" else "text/markdown; charset=utf-8"
        return Response(
            content=markdown,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    brief = (
        db.query(models.Brief)
        .filter(models.Brief.request_id == request_id)
        .order_by(models.Brief.version.desc())
        .first()
    )
    if brief is None:
        raise HTTPException(status_code=404, detail="No brief found. Run analysis first.")
    markdown = brief_to_markdown(json.loads(brief.sections_json))
    _audit(db, request_id, "brief_exported", {"format": format})
    db.commit()
    if format == "txt":
        return Response(
            content=markdown, media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="brief-{request_id[:8]}.txt"'},
        )
    return Response(
        content=markdown, media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="brief-{request_id[:8]}.md"'},
    )


@router.get("/requests/{request_id}/audit", response_model=list[schemas.AuditOut])
def get_audit(request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> list[dict[str, Any]]:
    _get_request(db, request_id, ctx)
    events = (
        db.query(models.Audit)
        .filter(models.Audit.request_id == request_id)
        .order_by(models.Audit.created_at.asc())
        .all()
    )
    return [
        {"id": e.id, "action": e.action, "actor": e.actor, "detail": json.loads(e.detail_json), "created_at": e.created_at}
        for e in events
    ]


def _feedback_dict(record: models.Feedback) -> dict[str, Any]:
    return {
        "id": record.id,
        "request_id": record.request_id,
        "target_id": record.target_id,
        "category": record.category,
        "note": record.note,
        "correction": record.correction,
        "model_name": record.model_name,
        "prompt_version": record.prompt_version,
        "reviewed": record.reviewed,
        "created_at": record.created_at,
    }


@router.post("/requests/{request_id}/ask", response_model=schemas.AskOut)
def ask_briefready(request_id: str, payload: schemas.AskRequest, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> dict[str, Any]:
    """Answer a question using only the selected request's saved analysis."""
    record = _get_request(db, request_id, ctx)
    analysis = _latest_analysis(db, request_id)
    saved = _payload(analysis)
    saved["raw_text"] = record.original_text
    result = answer_about_request(payload.question, saved, request_id)
    _audit(db, request_id, "ask_answered", {"topic": result["topic"]})
    db.commit()
    return result


@router.post("/requests/{request_id}/feedback", response_model=schemas.FeedbackOut, status_code=201)
def add_feedback(
    request_id: str, payload: schemas.FeedbackIn, db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, Any]:
    """Record a poor-result report with the exact model output that produced it."""
    record = _get_request(db, request_id, ctx)
    analysis = _latest_analysis(db, request_id)
    saved = _payload(analysis)
    feedback = models.Feedback(
        id=_uid(),
        request_id=request_id,
        target_id=payload.target_id,
        category=payload.category,
        note=payload.note,
        correction=payload.correction,
        original_output_json=json.dumps(saved),
        model_name=f"{record.model_name}/{settings.llm_model}",
        prompt_version=settings.prompt_version,
    )
    db.add(feedback)
    _audit(db, request_id, "feedback_added", {"category": payload.category, "feedback_id": feedback.id})
    db.commit()
    db.refresh(feedback)
    return _feedback_dict(feedback)


@router.get("/requests/{request_id}/feedback", response_model=list[schemas.FeedbackOut])
def list_feedback(request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> list[dict[str, Any]]:
    _get_request(db, request_id, ctx)
    rows = (
        db.query(models.Feedback)
        .filter(models.Feedback.request_id == request_id)
        .order_by(models.Feedback.created_at.asc())
        .all()
    )
    return [_feedback_dict(row) for row in rows]


@router.post("/feedback/{feedback_id}/review", response_model=schemas.FeedbackOut)
def review_feedback(
    feedback_id: str, payload: schemas.FeedbackReview, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)
) -> dict[str, Any]:
    """Mark feedback reviewed; optionally export a labelled evaluation fixture.

    Unreviewed feedback is NEVER used to modify production requirements or to
    train a model. Only an explicit human review can promote an example.
    """
    row = db.query(models.Feedback).filter(models.Feedback.id == feedback_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Feedback not found")
    row.reviewed = payload.reviewed
    if payload.reviewed and payload.add_to_eval_fixtures and row.correction:
        from pathlib import Path

        fixture = {
            "id": f"reviewed_{row.id[:8]}",
            "category": row.category,
            "source": "human_reviewed_feedback",
            "text": _get_request(db, row.request_id).original_text,
            "expected_correction": row.correction,
            "target_id": row.target_id,
        }
        path = Path(__file__).resolve().parents[2] / "evaluations" / "datasets" / "reviewed_examples.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(fixture, ensure_ascii=False) + "\n")
    _audit(db, row.request_id, "feedback_reviewed", {"feedback_id": feedback_id, "reviewed": payload.reviewed}, ctx=ctx)
    db.commit()
    return _feedback_dict(row)


@router.post("/requests/{request_id}/proposed-changes", response_model=schemas.ProposedChangeOut, status_code=201)
def add_proposed_change(
    request_id: str, payload: schemas.ProposedChangeIn, db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, Any]:
    """Record a follow-up change without altering the original brief or scope."""
    _get_request(db, request_id, ctx)
    change = proposed_change_from_text(payload.text, allow_additive=True)
    if change is None:
        raise HTTPException(status_code=422, detail="Text was not classified as a modification request")
    analysis = (
        db.query(models.Analysis)
        .filter(models.Analysis.request_id == request_id)
        .order_by(models.Analysis.created_at.desc())
        .first()
    )
    row = models.ProposedChange(
        id=_uid(), request_id=request_id, analysis_id=analysis.id if analysis else None,
        source_text=change["source_text"], normalized_text=change["normalized_text"],
        intent=change["intent"], status=change["status"], confidence=change["confidence"],
        signals_json=json.dumps(change["signals"]),
    )
    db.add(row)
    _audit(db, request_id, "proposed_change_added", {"change_id": row.id})
    db.commit()
    db.refresh(row)
    return _change_dict(row)


@router.get("/requests/{request_id}/proposed-changes", response_model=list[schemas.ProposedChangeOut])
def list_proposed_changes(request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> list[dict[str, Any]]:
    _get_request(db, request_id, ctx)
    rows = (
        db.query(models.ProposedChange)
        .filter(models.ProposedChange.request_id == request_id)
        .order_by(models.ProposedChange.created_at.asc())
        .all()
    )
    return [_change_dict(row) for row in rows]


@router.post("/proposed-changes/{change_id}/review", response_model=schemas.ProposedChangeOut)
def review_proposed_change(
    change_id: str, payload: schemas.ProposedChangeReview, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)
) -> dict[str, Any]:
    """Human review of a proposed change. Acceptance never auto-edits the brief."""
    row = db.query(models.ProposedChange).filter(models.ProposedChange.id == change_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Proposed change not found")
    if payload.decision not in {"accepted", "rejected", "needs_info"}:
        raise HTTPException(status_code=422, detail="Decision must be accepted, rejected or needs_info")
    row.status = payload.decision
    row.review_note = payload.note
    row.reviewed = True
    row.reviewed_at = _now()
    _audit(db, row.request_id, "proposed_change_reviewed", {"change_id": change_id, "decision": payload.decision}, ctx=ctx)
    db.commit()
    db.refresh(row)
    return _change_dict(row)


@router.get("/requests/{request_id}/scope-ledger")
def get_scope_ledger(request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> dict[str, Any]:
    """Living Scope Ledger derived from real stored analysis, briefs, changes and audits."""
    _get_request(db, request_id, ctx)
    analysis = (
        db.query(models.Analysis)
        .filter(models.Analysis.request_id == request_id)
        .order_by(models.Analysis.created_at.desc())
        .first()
    )
    payload: dict[str, Any] | None = None
    if analysis is not None:
        payload = _payload(analysis)
        payload.setdefault("created_at", analysis.created_at)
    briefs = (
        db.query(models.Brief)
        .filter(models.Brief.request_id == request_id)
        .order_by(models.Brief.version.asc())
        .all()
    )
    changes = (
        db.query(models.ProposedChange)
        .filter(models.ProposedChange.request_id == request_id)
        .order_by(models.ProposedChange.created_at.asc())
        .all()
    )
    audits = (
        db.query(models.Audit)
        .filter(models.Audit.request_id == request_id)
        .order_by(models.Audit.created_at.asc())
        .all()
    )
    return scope_ledger.build_ledger(request_id, payload, briefs, changes, audits)


@router.get("/requests/{request_id}/comments", response_model=list[schemas.CommentOut])
def get_comments(request_id: str, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> list[dict[str, Any]]:
    _get_request(db, request_id, ctx)
    comments = (
        db.query(models.Comment)
        .filter(models.Comment.request_id == request_id)
        .order_by(models.Comment.created_at.asc())
        .all()
    )
    return [
        {"id": c.id, "author": c.author, "body": c.body, "created_at": c.created_at} for c in comments
    ]


@router.post("/requests/{request_id}/comments", response_model=schemas.CommentOut, status_code=201)
def add_comment(request_id: str, payload: schemas.CommentIn, db: Session = Depends(get_db), ctx: AccessContext = Depends(guard_request)) -> dict[str, Any]:
    _get_request(db, request_id, ctx)
    comment = models.Comment(id=_uid(), request_id=request_id, author=payload.author, body=payload.body)
    db.add(comment)
    _audit(db, request_id, "comment_added", {"author": payload.author})
    db.commit()
    db.refresh(comment)
    return {"id": comment.id, "author": comment.author, "body": comment.body, "created_at": comment.created_at}
