"""Deny-by-default authorization for every protected API route.

``guard_request`` is attached once at router level. It looks up the matched
route template, resolves the project/request in the active workspace and checks
the caller's effective permission (workspace role + project override/grant).
Hiding a frontend button is never treated as access control.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app import models
from app.database import get_db
from app.services import audit_log, project_service
from app.services.auth import AccessContext, get_access_context

# Explicit action for every core request-analysis route: (method, template) -> action.
CORE_ROUTE_ACTIONS: dict[tuple[str, str], str] = {
    ("GET", "/api/requests"): "view",
    ("POST", "/api/requests"): "request.create",
    ("GET", "/api/requests/{request_id}"): "view",
    ("PATCH", "/api/requests/{request_id}"): "request.edit",
    ("DELETE", "/api/requests/{request_id}"): "project.delete",
    ("POST", "/api/requests/{request_id}/analyze"): "analysis.run",
    ("GET", "/api/requests/{request_id}/analysis"): "view",
    ("GET", "/api/requests/{request_id}/findings"): "view",
    ("POST", "/api/requests/{request_id}/findings/{finding_id}/dismiss"): "review.comment",
    ("GET", "/api/requests/{request_id}/dependencies"): "view",
    ("GET", "/api/requests/{request_id}/questions"): "view",
    ("PATCH", "/api/requests/{request_id}/questions/{question_id}"): "request.edit",
    ("PATCH", "/api/requirements/{requirement_id}"): "brief.edit",
    ("GET", "/api/requests/{request_id}/brief"): "view",
    ("PUT", "/api/requests/{request_id}/brief"): "brief.edit",
    ("PATCH", "/api/requests/{request_id}/brief"): "brief.edit",
    ("GET", "/api/requests/{request_id}/brief/versions"): "view",
    ("GET", "/api/requests/{request_id}/brief/versions/{version}"): "view",
    ("POST", "/api/requests/{request_id}/approve"): "brief.approve",
    ("GET", "/api/requests/{request_id}/export"): "view",
    ("GET", "/api/requests/{request_id}/audit"): "view",
    ("POST", "/api/requests/{request_id}/ask"): "view",
    ("POST", "/api/requests/{request_id}/feedback"): "review.comment",
    ("GET", "/api/requests/{request_id}/feedback"): "view",
    ("POST", "/api/feedback/{feedback_id}/review"): "review.comment",
    ("POST", "/api/requests/{request_id}/proposed-changes"): "scope.propose",
    ("GET", "/api/requests/{request_id}/proposed-changes"): "view",
    ("POST", "/api/proposed-changes/{change_id}/review"): "review.comment",
    ("GET", "/api/requests/{request_id}/scope-ledger"): "view",
    ("GET", "/api/requests/{request_id}/comments"): "view",
    ("POST", "/api/requests/{request_id}/comments"): "review.comment",
    ("GET", "/api/requests/{request_id}/usage"): "view",
    ("GET", "/api/requests/{request_id}/messages"): "view",
    ("POST", "/api/requests/{request_id}/messages"): "scope.propose",
    ("PATCH", "/api/requests/{request_id}/project-profile"): "brief.edit",
    ("POST", "/api/requests/{request_id}/replies"): "scope.propose",
    ("GET", "/api/requests/{request_id}/scope-changes"): "view",
}

GLOBAL_ROUTE_ACTIONS: dict[tuple[str, str], str] = {
    ("GET", "/api/dashboard/summary"): "view",
    ("GET", "/api/usage/summary"): "view",
    ("GET", "/api/studio/summary"): "view",
    ("GET", "/api/config"): "view",
    ("POST", "/api/analyze"): "request.create",
    ("POST", "/api/compare"): "request.create",
    ("GET", "/api/scope-changes/{change_set_id}"): "view",
    ("POST", "/api/scope-changes/{change_set_id}/items/{item_id}/decision"): "scope.approve",
    ("POST", "/api/scope-changes/{change_set_id}/decide"): "scope.approve",
    ("POST", "/api/scope-changes/{change_set_id}/finalize"): "scope.approve",
    ("POST", "/api/scope-changes/{change_set_id}/reject"): "scope.approve",
}


def classify_action(method: str, template: str) -> str | None:
    """Return the required permission for a route template, or None (deny)."""
    method = method.upper()
    key = (method, template)
    if key in CORE_ROUTE_ACTIONS:
        return CORE_ROUTE_ACTIONS[key]
    if key in GLOBAL_ROUTE_ACTIONS:
        return GLOBAL_ROUTE_ACTIONS[key]
    if template.startswith("/api/ai/"):
        return "provider.manage"
    if template.startswith("/api/projects"):
        # Project-scoped routes (Studio, scope changes, replies, access overrides).
        if "/access" in template:
            return "view" if method in {"GET", "HEAD"} else "project.access.manage"
        if template.endswith("/audit") and method in {"GET", "HEAD"}:
            return "view"
        if "/export" in template and method in {"GET", "HEAD"}:
            return "view"
        if method in {"GET", "HEAD"}:
            return "view"
        if template.endswith("/approve") or template.endswith("/approve-plan") or template.endswith("/deploy"):
            return "studio.approve"
        if template.endswith("/scope-changes") or template.endswith("/replies") or template.endswith("/messages"):
            return "scope.propose"
        if template.endswith("/profile") or template.endswith("/reanalyze"):
            return "brief.edit"
        return "studio.edit"
    if template.startswith("/api/scope-changes"):
        if method in {"GET", "HEAD"}:
            return "view"
        return "scope.approve"
    if template.startswith("/api/projects/") or template.startswith("/api/srs") or template.startswith("/api/prompt-groups"):
        return "view" if method == "GET" else "studio.edit"
    return None


def _request_or_404(db: Session, request_id: str) -> models.Request:
    record = db.query(models.Request).filter(models.Request.id == request_id).first()
    if record is None:
        raise HTTPException(status_code=404, detail="Request not found")
    return record


def _project_for_request(db: Session, request: models.Request) -> models.Project:
    """Return the 1:1 project, creating it lazily now that we are authorised."""
    return project_service.ensure_project(db, request_id=request.id, create_if_missing=True)


def resolve_project_for_guard(
    db: Session,
    ctx: AccessContext,
    path_params: dict[str, Any],
) -> tuple[str | None, str | None]:
    """Resolve (project_id, request_id) for the route being called.

    Raises 404 when the resource does not exist OR belongs to another workspace
    (never reveals cross-tenant records).
    """
    if "change_set_id" in path_params:
        change_set = (
            db.query(models.ScopeChangeSet)
            .filter(models.ScopeChangeSet.id == path_params["change_set_id"])
            .first()
        )
        if change_set is None or change_set.workspace_id != ctx.workspace_id:
            raise HTTPException(status_code=404, detail="Change set not found")
        return change_set.project_id, change_set.request_id

    if "project_id" in path_params:
        project_id = path_params["project_id"]
        project = db.query(models.Project).filter(models.Project.id == project_id).first()
        if project is None:
            project = db.query(models.Project).filter(models.Project.request_id == project_id).first()
        if project is not None:
            if project.workspace_id != ctx.workspace_id:
                raise HTTPException(status_code=404, detail="Project not found")
            return project.id, project.request_id
        # A project can be addressed by its request id before the row is lazily created.
        request = db.query(models.Request).filter(models.Request.id == project_id).first()
        if request is None or request.workspace_id != ctx.workspace_id:
            raise HTTPException(status_code=404, detail="Project not found")
        ensured = _project_for_request(db, request)
        return ensured.id, request.id

    request_id: str | None = None
    if "request_id" in path_params:
        request_id = path_params["request_id"]
    elif "requirement_id" in path_params:
        requirement = db.query(models.Requirement).filter(models.Requirement.id == path_params["requirement_id"]).first()
        if requirement is None:
            raise HTTPException(status_code=404, detail="Requirement not found")
        request_id = requirement.request_id
    elif "change_id" in path_params:
        change = db.query(models.ProposedChange).filter(models.ProposedChange.id == path_params["change_id"]).first()
        if change is None:
            raise HTTPException(status_code=404, detail="Proposed change not found")
        request_id = change.request_id
    elif "feedback_id" in path_params:
        feedback = db.query(models.Feedback).filter(models.Feedback.id == path_params["feedback_id"]).first()
        if feedback is None:
            raise HTTPException(status_code=404, detail="Feedback not found")
        request_id = feedback.request_id

    if request_id is None:
        return None, None
    request = _request_or_404(db, request_id)
    if request.workspace_id != ctx.workspace_id:
        # Do not reveal that another workspace's record exists.
        raise HTTPException(status_code=404, detail="Request not found")
    project = _project_for_request(db, request)
    return project.id, request.id


def guard_request(
    request: Request,
    ctx: AccessContext = Depends(get_access_context),
    db: Session = Depends(get_db),
) -> AccessContext:
    route = request.scope.get("route")
    template = getattr(route, "path", "") or ""
    needed = classify_action(request.method, template)
    if needed is None:
        # Deny by default for any API route that has no explicit policy entry.
        raise HTTPException(status_code=403, detail="This action is not permitted for your role.")
    try:
        project_id, _request_id = resolve_project_for_guard(db, ctx, dict(request.path_params))
    except HTTPException as exc:
        if exc.status_code == 404:
            raise
        raise
    if not ctx.can(needed, project_id):
        audit_log.record(
            db,
            workspace_id=ctx.workspace_id,
            project_id=project_id,
            action="access_denied",
            actor_user_id=ctx.user_id,
            actor_label=ctx.actor_label,
            target_type="route",
            target_id=f"{request.method} {template}",
            detail={"required": needed, "role": ctx.role, "path": request.url.path},
            commit=True,
        )
        raise HTTPException(
            status_code=403,
            detail=f"Your role does not allow this action ({needed.replace('.', ' ')}).",
        )
    return ctx


# ---------------------------------------------------------------------------
# Small policy helpers reused inside route handlers
# ---------------------------------------------------------------------------


def can_access_project_record(db: Session, ctx: AccessContext, project: models.Project) -> bool:
    if project.workspace_id != ctx.workspace_id:
        return False
    if project.id in (None, ""):
        return True
    return ctx.can("view", project.id) and not ctx.effective_project(project.id)[1]


def visible_project_ids(db: Session, ctx: AccessContext) -> set[str]:
    """All projects in the active workspace that are not explicitly denied to ctx."""
    if ctx.role == "owner":
        ids = {row[0] for row in db.query(models.Project.id).filter(models.Project.workspace_id == ctx.workspace_id).all()}
        # Requests addressed before their Project row exists are still visible.
        ids |= {
            row[0]
            for row in db.query(models.Request.id)
            .filter(models.Request.workspace_id == ctx.workspace_id)
            .all()
        }
        return ids
    denied = {
        row[0]
        for row in db.query(models.ProjectAccess.project_id)
        .filter(
            models.ProjectAccess.workspace_id == ctx.workspace_id,
            models.ProjectAccess.user_id == ctx.user_id,
            models.ProjectAccess.denied.is_(True),
        )
        .all()
    }
    ids = {row[0] for row in db.query(models.Project.id).filter(models.Project.workspace_id == ctx.workspace_id).all()}
    ids |= {row[0] for row in db.query(models.Request.id).filter(models.Request.workspace_id == ctx.workspace_id).all()}
    return ids - denied


def request_permissions(db: Session, ctx: AccessContext, request_id: str) -> dict[str, Any]:
    project = (
        db.query(models.Project)
        .filter((models.Project.id == request_id) | (models.Project.request_id == request_id))
        .first()
    )
    project_id = project.id if project is not None else None
    actions, denied = ctx.effective_project(project_id)
    return {
        "role": ctx.role,
        "workspace_id": ctx.workspace_id,
        "workspace_name": ctx.workspace.name,
        "my_role": ctx.role,
        "my_permissions": [] if denied else sorted(actions),
    }


def json_detail(raw: str | None) -> Any:
    try:
        return json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
