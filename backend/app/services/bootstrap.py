"""Idempotent Round 3 bootstrap.

* Seeds five demo accounts (owner/admin/editor/reviewer/viewer) in one demo
  workspace when ``SEED_DEMO_ACCOUNTS`` is enabled (default for local/demo use).
* Backfills pre-Round-3 requests/projects/briefs into a workspace so existing
  Round 2 rows are preserved and reachable (never deleted or rewritten).
* Records the immutable initial source message for every request that lacks one.
* Seeds one reviewed sample project (with an approved brief) in the demo
  workspace so the scope-change workflow can be demonstrated immediately.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.config import get_settings
from app.database import SessionLocal
from app.services import auth

logger = logging.getLogger("briefready.bootstrap")

DEMO_WORKSPACE_NAME = "BriefReady Demo Workspace"
DEMO_PASSWORD = "BriefReady#2026"
DEMO_ACCOUNTS: tuple[tuple[str, str, str], ...] = (
    ("owner@demo.briefready.app", "Demo Owner", "owner"),
    ("admin@demo.briefready.app", "Demo Admin", "admin"),
    ("editor@demo.briefready.app", "Demo Editor", "editor"),
    ("reviewer@demo.briefready.app", "Demo Reviewer", "reviewer"),
    ("viewer@demo.briefready.app", "Demo Viewer", "viewer"),
)

SAMPLE_TITLE = "Sweet Crumbs bakery e-commerce website"
SAMPLE_CLIENT = "Sweet Crumbs Bakery"
SAMPLE_TEXT = (
    "Build a modern e-commerce website quickly, with product listings, shopping cart and online payment. "
    "We also need customer login, order tracking and a contact page."
)
SAMPLE_REPLY = (
    "Please add a customer review page and remove order tracking. "
    "The payment provider will be Razorpay. Delivery should be in 30 days."
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _uid() -> str:
    return uuid.uuid4().hex


def _slug(value: str) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", "-", (value or "workspace").lower()).strip("-")[:120] or "workspace"


def demo_accounts_public() -> list[dict[str, str]]:
    if not get_settings().seed_demo_accounts:
        return []
    return [
        {"role": role, "name": name, "email": email, "password": DEMO_PASSWORD}
        for email, name, role in DEMO_ACCOUNTS
    ]


def _ensure_user(db: Session, email: str, name: str, password: str, *, status: str = "active") -> models.User:
    user = db.query(models.User).filter(models.User.email == email).first()
    if user is not None:
        return user
    user = models.User(
        id=_uid(),
        email=email,
        name=name,
        password_hash=auth.hash_password(password),
        status=status,
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(user)
    db.flush()
    return user


def ensure_workspace(db: Session, name: str, owner: models.User) -> models.Workspace:
    membership = (
        db.query(models.WorkspaceMembership)
        .filter(models.WorkspaceMembership.user_id == owner.id, models.WorkspaceMembership.role == "owner")
        .first()
    )
    if membership is not None:
        workspace = db.query(models.Workspace).filter(models.Workspace.id == membership.workspace_id).first()
        if workspace is not None:
            return workspace
    base_slug = _slug(name)
    slug = base_slug
    suffix = 1
    while db.query(models.Workspace).filter(models.Workspace.slug == slug).first() is not None:
        suffix += 1
        slug = f"{base_slug}-{suffix}"
    workspace = models.Workspace(
        id=_uid(),
        name=name,
        slug=slug,
        owner_id=owner.id,
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(workspace)
    db.flush()
    db.add(
        models.WorkspaceMembership(
            id=_uid(),
            workspace_id=workspace.id,
            user_id=owner.id,
            role="owner",
            status="active",
            accepted_at=_now(),
            created_at=_now(),
            updated_at=_now(),
        )
    )
    db.flush()
    return workspace


def _ensure_demo(db: Session) -> models.Workspace | None:
    settings = get_settings()
    if not settings.seed_demo_accounts:
        return None
    owner_user: models.User | None = None
    for email, name, role in DEMO_ACCOUNTS:
        user = _ensure_user(db, email, name, DEMO_PASSWORD)
        if role == "owner":
            owner_user = user
    assert owner_user is not None
    workspace = ensure_workspace(db, DEMO_WORKSPACE_NAME, owner_user)
    for email, _name, role in DEMO_ACCOUNTS:
        user = db.query(models.User).filter(models.User.email == email).first()
        if user is None:
            continue
        existing = (
            db.query(models.WorkspaceMembership)
            .filter(
                models.WorkspaceMembership.workspace_id == workspace.id,
                models.WorkspaceMembership.user_id == user.id,
            )
            .first()
        )
        if existing is None:
            db.add(
                models.WorkspaceMembership(
                    id=_uid(),
                    workspace_id=workspace.id,
                    user_id=user.id,
                    role=role,
                    status="active",
                    accepted_at=_now(),
                    created_at=_now(),
                    updated_at=_now(),
                )
            )
    db.flush()
    return workspace


def _legacy_owner(db: Session) -> models.User:
    email = "legacy@briefready.local"
    user = db.query(models.User).filter(models.User.email == email).first()
    if user is not None:
        return user
    # A random, unrecoverable password: this account exists only to own
    # migrated Round 2 data and cannot be used to sign in.
    import secrets

    return _ensure_user(db, email, "Legacy workspace owner", secrets.token_urlsafe(32), status="disabled")


def _backfill_legacy(db: Session, demo_workspace: models.Workspace | None) -> None:
    orphans = db.query(models.Request).filter(models.Request.workspace_id.is_(None)).all()
    if orphans:
        if demo_workspace is not None:
            target = demo_workspace
            owner = db.query(models.User).filter(models.User.id == demo_workspace.owner_id).first()
        else:
            owner = _legacy_owner(db)
            target = ensure_workspace(db, "BriefReady Legacy Workspace", owner)
        for record in orphans:
            record.workspace_id = target.id
            record.created_by = record.created_by or (owner.id if owner else None)
        db.flush()
        logger.info("Backfilled %s legacy request(s) into workspace %s", len(orphans), target.name)

    # Projects follow their request's workspace.
    projects = db.query(models.Project).filter(models.Project.workspace_id.is_(None)).all()
    for project in projects:
        request = (
            db.query(models.Request).filter(models.Request.id == project.request_id).first()
            if project.request_id
            else None
        )
        if request is not None:
            project.workspace_id = request.workspace_id
            project.created_by = project.created_by or request.created_by
    db.flush()

    # Briefs follow their request's workspace.
    briefs = db.query(models.Brief).filter(models.Brief.workspace_id.is_(None)).all()
    for brief in briefs:
        request = db.query(models.Request).filter(models.Request.id == brief.request_id).first()
        if request is not None:
            brief.workspace_id = request.workspace_id
            if brief.approved and not brief.approved_at:
                brief.approved_at = brief.updated_at
                brief.approved_by = brief.approved_by or "Round 2 owner"
    db.flush()


def _ensure_source_messages(db: Session) -> None:
    requests = db.query(models.Request).all()
    for request in requests:
        existing = (
            db.query(models.SourceMessage)
            .filter(models.SourceMessage.request_id == request.id, models.SourceMessage.kind == "initial_request")
            .first()
        )
        if existing is not None:
            continue
        project = db.query(models.Project).filter(models.Project.request_id == request.id).first()
        db.add(
            models.SourceMessage(
                id=_uid(),
                workspace_id=request.workspace_id,
                project_id=project.id if project else None,
                request_id=request.id,
                sequence=1,
                kind="initial_request",
                body=request.original_text,
                author_label=request.client_name or "Client",
                created_by=request.created_by,
                created_at=request.created_at,
            )
        )
    db.flush()


def _seed_sample_project(db: Session, workspace: models.Workspace) -> None:
    """Create one approved sample project so scope changes can be demoed at once."""
    owner = db.query(models.User).filter(models.User.id == workspace.owner_id).first()
    if owner is None:
        return
    exists = (
        db.query(models.Request)
        .filter(models.Request.workspace_id == workspace.id, models.Request.title == SAMPLE_TITLE)
        .first()
    )
    if exists is not None:
        return
    from app.services.pipeline import analyze
    from app.services import usage_tracking

    request_id = _uid()
    project_id = request_id
    created_at = _now()
    request = models.Request(
        id=request_id,
        title=SAMPLE_TITLE,
        client_name=SAMPLE_CLIENT,
        original_text=SAMPLE_TEXT,
        status="approved",
        analysis_state="pending",
        model_name=get_settings().model_name,
        model_version=get_settings().model_version,
        prompt_version=get_settings().prompt_version,
        created_at=created_at,
        updated_at=created_at,
        workspace_id=workspace.id,
        created_by=owner.id,
    )
    db.add(request)
    db.flush()
    project = models.Project(
        id=project_id,
        request_id=request_id,
        name=SAMPLE_TITLE,
        slug=_slug(SAMPLE_TITLE),
        description=SAMPLE_TEXT[:4000],
        project_type="E-commerce",
        lifecycle_status="approved",
        workspace_id=workspace.id,
        created_by=owner.id,
        created_at=created_at,
        updated_at=created_at,
    )
    db.add(project)
    db.add(
        models.SourceMessage(
            id=_uid(),
            workspace_id=workspace.id,
            project_id=project_id,
            request_id=request_id,
            sequence=1,
            kind="initial_request",
            body=SAMPLE_TEXT,
            author_label=SAMPLE_CLIENT,
            created_by=owner.id,
            created_at=created_at,
        )
    )
    analysis_id = _uid()
    usage_tracking.set_context(request_id=request_id, analysis_id=analysis_id)
    try:
        result = analyze(SAMPLE_TEXT, SAMPLE_TITLE, SAMPLE_CLIENT, db=db)
    finally:
        usage_tracking.clear_context()
    for index, segment in enumerate(result["segments"]):
        db.add(
            models.Segment(
                id=_uid(),
                request_id=request_id,
                index=index,
                text=segment["text"],
                start_char=segment["start"],
                end_char=segment["end"],
            )
        )
    analysis = models.Analysis(
        id=analysis_id,
        request_id=request_id,
        engine=result["engine"],
        status=result.get("status", "complete"),
        result_json=json.dumps(result, ensure_ascii=False),
        created_at=created_at,
    )
    db.add(analysis)
    db.flush()
    for req in result["requirements"]:
        evidence = req.get("evidence") or []
        db.add(
            models.Requirement(
                id=req["id"],
                request_id=request_id,
                segment_id=evidence[0]["segment_id"] if evidence else "",
                statement=req["statement"],
                type=req["type"],
                quote=req.get("quote"),
                start_char=req.get("start_char", -1),
                end_char=req.get("end_char", -1),
                quote_found=req.get("quote_found", False),
                semantic_support=req.get("semantic_support", "supported"),
                status=req["status"],
                conflict_flag=req.get("conflict_flag", False),
                evidence_status=req.get("evidence_status", "needs_confirmation"),
                reason=req.get("reason", ""),
                llm_confidence=req.get("confidence", 0.0),
            )
        )
    for finding in result["findings"]:
        evidence = finding.get("evidence") or []
        db.add(
            models.Finding(
                id=finding["id"],
                request_id=request_id,
                analysis_id=analysis.id,
                type=finding["type"],
                dimension=finding["dimension"],
                issue=finding["issue"],
                why_it_matters=finding["why_it_matters"],
                what_could_go_wrong=finding["what_could_go_wrong"],
                clarification_question=finding["clarification_question"],
                trigger_text=finding["trigger_text"],
                start_char=evidence[0]["start"] if evidence else -1,
                end_char=evidence[0]["end"] if evidence else -1,
                severity=finding["severity"],
                evidence_json=json.dumps(evidence, ensure_ascii=False),
            )
        )
    for question in result["questions"]:
        db.add(
            models.Question(
                id=question["id"],
                analysis_id=analysis.id,
                finding_id=question.get("finding_id", ""),
                text=question["text"],
                priority=question["priority"],
                resolved=False,
                answer="",
                evidence_json=json.dumps(question.get("evidence", []), ensure_ascii=False),
            )
        )
    for dependency in result["dependencies"]:
        db.add(
            models.Dependency(
                id=dependency["id"],
                request_id=request_id,
                from_requirement=dependency["from_requirement"],
                to_decision=dependency["to_decision"],
                explanation=dependency["explanation"],
            )
        )
    db.add(
        models.Brief(
            id=_uid(),
            request_id=request_id,
            analysis_id=analysis.id,
            version=1,
            sections_json=json.dumps(result["brief"], ensure_ascii=False),
            approved=True,
            updated_at=created_at,
            workspace_id=workspace.id,
            approved_by=f"{owner.name} <{owner.email}>",
            approved_by_user_id=owner.id,
            approved_at=created_at,
            parent_version=None,
            source="analysis",
        )
    )
    request.analysis_state = "done"
    request.model_name = result["model_name"]
    request.model_version = result["model_version"]
    request.prompt_version = result["prompt_version"]
    db.add(
        models.Audit(
            id=_uid(),
            request_id=request_id,
            action="request_created",
            actor=owner.name,
            detail_json=json.dumps({"title": SAMPLE_TITLE, "source": "demo_seed"}),
            created_at=created_at,
        )
    )
    db.add(
        models.Audit(
            id=_uid(),
            request_id=request_id,
            action="brief_approved",
            actor=owner.name,
            detail_json=json.dumps({"version": 1, "source": "demo_seed"}),
            created_at=created_at,
        )
    )


def bootstrap_round3() -> None:
    db = SessionLocal()
    try:
        demo_workspace: models.Workspace | None = None
        try:
            demo_workspace = _ensure_demo(db)
            if demo_workspace is not None:
                has_requests = (
                    db.query(models.Request)
                    .filter(models.Request.workspace_id == demo_workspace.id)
                    .count()
                )
                if has_requests == 0:
                    _seed_sample_project(db, demo_workspace)
            _backfill_legacy(db, demo_workspace)
            _ensure_source_messages(db)
            db.commit()
        except IntegrityError:
            db.rollback()
            logger.info("Round 3 bootstrap raced with another worker; rows already exist")
    finally:
        db.close()
