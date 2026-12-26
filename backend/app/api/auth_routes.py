"""Round 3 authentication, workspace, membership, invitation and access routes."""

from __future__ import annotations

import json
import re
import secrets
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app import collab_schemas, models
from app.config import get_settings
from app.database import get_db
from app.services import audit_log, auth, permissions, project_service
from app.services.auth import AccessContext, get_access_context
from app.services.bootstrap import demo_accounts_public

router = APIRouter(prefix="/api")
settings = get_settings()

_login_hits: dict[str, deque[float]] = defaultdict(deque)


def _now() -> str:
    return auth.now()


def _uid() -> str:
    return secrets.token_hex(16)


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (value or "workspace").lower()).strip("-")[:120] or "workspace"


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _check_login_rate(ip: str, email: str) -> None:
    key = f"{ip}:{email}"
    now_ts = time.monotonic()
    hits = _login_hits[key]
    while hits and now_ts - hits[0] > 60:
        hits.popleft()
    if len(hits) >= settings.login_max_attempts_per_minute:
        raise HTTPException(status_code=429, detail="Too many sign-in attempts. Wait a minute and try again.")
    hits.append(now_ts)


def _membership(db: Session, user_id: str, workspace_id: str) -> models.WorkspaceMembership | None:
    return (
        db.query(models.WorkspaceMembership)
        .filter(
            models.WorkspaceMembership.user_id == user_id,
            models.WorkspaceMembership.workspace_id == workspace_id,
            models.WorkspaceMembership.status == "active",
        )
        .first()
    )


def _workspace_summary(db: Session, workspace: models.Workspace, membership: models.WorkspaceMembership) -> dict[str, Any]:
    member_count = (
        db.query(models.WorkspaceMembership)
        .filter(models.WorkspaceMembership.workspace_id == workspace.id, models.WorkspaceMembership.status == "active")
        .count()
    )
    project_count = db.query(models.Project).filter(models.Project.workspace_id == workspace.id).count()
    return {
        "id": workspace.id,
        "name": workspace.name,
        "slug": workspace.slug,
        "owner_id": workspace.owner_id,
        "role": membership.role,
        "role_label": permissions.ROLE_LABELS.get(membership.role, membership.role),
        "member_count": member_count,
        "project_count": project_count,
        "created_at": workspace.created_at,
    }


def me_payload(db: Session, ctx: AccessContext) -> dict[str, Any]:
    memberships = (
        db.query(models.WorkspaceMembership)
        .filter(
            models.WorkspaceMembership.user_id == ctx.user_id,
            models.WorkspaceMembership.status == "active",
        )
        .order_by(models.WorkspaceMembership.created_at.asc())
        .all()
    )
    workspaces: list[dict[str, Any]] = []
    for membership in memberships:
        workspace = db.query(models.Workspace).filter(models.Workspace.id == membership.workspace_id).first()
        if workspace is not None:
            workspaces.append(_workspace_summary(db, workspace, membership))
    return {
        "user": {"id": ctx.user.id, "email": ctx.user.email, "name": ctx.user.name},
        "workspace": {
            "id": ctx.workspace.id,
            "name": ctx.workspace.name,
            "slug": ctx.workspace.slug,
            "owner_id": ctx.workspace.owner_id,
        },
        "role": ctx.role,
        "role_label": permissions.ROLE_LABELS.get(ctx.role, ctx.role),
        "permissions": sorted(ctx.workspace_actions),
        "csrf_token": ctx.csrf_token,
        "session": auth.session_dict(ctx.session),
        "workspaces": workspaces,
        "demo": {"enabled": settings.seed_demo_accounts},
    }


def _session_response(payload: dict[str, Any], token: str, csrf: str) -> Response:
    response = _json_response(payload)
    auth.set_session_cookies(response, token, csrf)
    return response


def _json_response(payload: dict[str, Any]) -> Response:
    from fastapi.responses import JSONResponse

    return JSONResponse(content=json.loads(json.dumps(payload, default=str)))


def _invitation_or_error(db: Session, token: str) -> models.WorkspaceInvitation:
    digest = auth.hash_token(token)
    invitation = db.query(models.WorkspaceInvitation).filter(models.WorkspaceInvitation.token_digest == digest).first()
    if invitation is None:
        raise HTTPException(status_code=404, detail="Invitation not found")
    if invitation.status == "revoked" or invitation.revoked_at:
        raise HTTPException(status_code=410, detail="This invitation was revoked")
    if invitation.status == "accepted" or invitation.accepted_at:
        raise HTTPException(status_code=410, detail="This invitation was already used")
    if auth.is_past(invitation.expires_at):
        if invitation.status == "pending":
            invitation.status = "expired"
            db.commit()
        raise HTTPException(status_code=410, detail="This invitation has expired")
    if invitation.status != "pending":
        raise HTTPException(status_code=410, detail="This invitation is no longer valid")
    return invitation


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


@router.get("/auth/demo-accounts")
def demo_accounts() -> dict[str, Any]:
    accounts = demo_accounts_public()
    return {
        "enabled": bool(accounts),
        "accounts": accounts,
        "note": "Demo accounts exist only when SEED_DEMO_ACCOUNTS is enabled. Never enable demo accounts in production.",
    }


@router.post("/auth/register")
def register(payload: collab_schemas.RegisterIn, request: Request, db: Session = Depends(get_db)) -> Response:
    email = auth.validate_email(payload.email)
    password = auth.validate_password(payload.password)
    name = (payload.name or "").strip()[:120] or email.split("@")[0]
    if db.query(models.User).filter(models.User.email == email).first() is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists")

    invitation: models.WorkspaceInvitation | None = None
    if payload.invite_token:
        invitation = _invitation_or_error(db, payload.invite_token.strip())
        if invitation.email != email:
            raise HTTPException(status_code=400, detail="This invitation was sent to a different email address")

    user = models.User(
        id=_uid(),
        email=email,
        name=name,
        password_hash=auth.hash_password(password),
        status="active",
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(user)
    db.flush()

    if invitation is not None:
        workspace = db.query(models.Workspace).filter(models.Workspace.id == invitation.workspace_id).first()
        if workspace is None:
            raise HTTPException(status_code=404, detail="Workspace not found")
        existing = _membership(db, user.id, workspace.id)
        if existing is None:
            db.add(
                models.WorkspaceMembership(
                    id=_uid(),
                    workspace_id=workspace.id,
                    user_id=user.id,
                    role=invitation.role,
                    status="active",
                    invited_by=invitation.invited_by,
                    invited_at=invitation.created_at,
                    accepted_at=_now(),
                    created_at=_now(),
                    updated_at=_now(),
                )
            )
        invitation.status = "accepted"
        invitation.accepted_at = _now()
        invitation.accepted_by = user.id
        audit_log.record(
            db,
            workspace_id=workspace.id,
            action="invitation_accepted",
            actor_user_id=user.id,
            actor_label=f"{user.name} <{user.email}>",
            target_type="invitation",
            target_id=invitation.id,
            detail={"role": invitation.role, "via": "registration"},
        )
    else:
        workspace_name = f"{name}'s workspace"[:120]
        base_slug = _slug(workspace_name)
        slug = base_slug
        suffix = 1
        while db.query(models.Workspace).filter(models.Workspace.slug == slug).first() is not None:
            suffix += 1
            slug = f"{base_slug}-{suffix}"
        workspace = models.Workspace(
            id=_uid(), name=workspace_name, slug=slug, owner_id=user.id, created_at=_now(), updated_at=_now()
        )
        db.add(workspace)
        db.flush()
        db.add(
            models.WorkspaceMembership(
                id=_uid(),
                workspace_id=workspace.id,
                user_id=user.id,
                role="owner",
                status="active",
                accepted_at=_now(),
                created_at=_now(),
                updated_at=_now(),
            )
        )

    token, session = auth.create_session(
        db, user, ip_address=_client_ip(request), user_agent=request.headers.get("user-agent", "")
    )
    audit_log.record(
        db,
        workspace_id=workspace.id,
        action="user_registered",
        actor_user_id=user.id,
        actor_label=f"{user.name} <{user.email}>",
        target_type="user",
        target_id=user.id,
        detail={"workspace_id": workspace.id},
    )
    db.commit()
    membership = _membership(db, user.id, workspace.id)
    ctx = AccessContext(user=user, session=session, workspace=workspace, membership=membership, auth_method="cookie", db=db)
    return _session_response(me_payload(db, ctx), token, session.csrf_token)


@router.post("/auth/login")
def login(payload: collab_schemas.LoginIn, request: Request, db: Session = Depends(get_db)) -> Response:
    email = auth.normalize_email(payload.email)
    _check_login_rate(_client_ip(request), email)
    user = db.query(models.User).filter(models.User.email == email).first()
    # Always run one hash verification to keep timing similar for unknown emails.
    stored = user.password_hash if user is not None else auth.hash_password("placeholder-value-1")
    valid = auth.verify_password(payload.password or "", stored)
    if user is None or not valid or user.status != "active":
        raise HTTPException(status_code=401, detail="Invalid email or password")
    token, session = auth.create_session(
        db, user, ip_address=_client_ip(request), user_agent=request.headers.get("user-agent", "")
    )
    membership = auth._load_membership(db, user.id, None)
    if membership is None:
        db.rollback()
        raise HTTPException(status_code=403, detail="This account has no active workspace membership")
    workspace = db.query(models.Workspace).filter(models.Workspace.id == membership.workspace_id).first()
    audit_log.record(
        db,
        workspace_id=workspace.id,
        action="login",
        actor_user_id=user.id,
        actor_label=f"{user.name} <{user.email}>",
        target_type="session",
        target_id=session.id,
        detail={"method": "password"},
    )
    db.commit()
    ctx = AccessContext(user=user, session=session, workspace=workspace, membership=membership, auth_method="cookie", db=db)
    return _session_response(me_payload(db, ctx), token, session.csrf_token)


@router.post("/auth/logout")
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    token, method = auth._token_from_request(request)
    resolved = auth.resolve_session(db, token)
    if resolved is not None:
        user, session = resolved
        if method == "cookie" and request.headers.get("x-csrf-token") != session.csrf_token:
            raise HTTPException(status_code=403, detail="CSRF validation failed")
        auth.revoke_session(db, session)
        membership = auth._load_membership(db, user.id, None)
        if membership is not None:
            audit_log.record(
                db,
                workspace_id=membership.workspace_id,
                action="logout",
                actor_user_id=user.id,
                actor_label=f"{user.name} <{user.email}>",
                target_type="session",
                target_id=session.id,
            )
        db.commit()
    response = _json_response({"ok": True})
    auth.clear_session_cookies(response)
    return response


@router.get("/auth/me")
def me(ctx: AccessContext = Depends(get_access_context)) -> dict[str, Any]:
    return me_payload(ctx.db, ctx)


@router.post("/auth/refresh")
def refresh_session(request: Request, ctx: AccessContext = Depends(get_access_context)) -> dict[str, Any]:
    session = ctx.session
    if session is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    session.expires_at = auth.future_seconds(auth.session_ttl_seconds())
    session.last_seen_at = _now()
    ctx.db.commit()
    return me_payload(ctx.db, ctx)


@router.get("/auth/invitations/{token}")
def invitation_preview(token: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    digest = auth.hash_token(token)
    invitation = db.query(models.WorkspaceInvitation).filter(models.WorkspaceInvitation.token_digest == digest).first()
    if invitation is None:
        return {"valid": False, "status": "not_found"}
    workspace = db.query(models.Workspace).filter(models.Workspace.id == invitation.workspace_id).first()
    status = invitation.status
    if status == "pending" and auth.is_past(invitation.expires_at):
        status = "expired"
    return {
        "valid": status == "pending",
        "status": status,
        "workspace_name": workspace.name if workspace else "",
        "email": invitation.email,
        "role": invitation.role,
        "expires_at": invitation.expires_at,
    }


@router.post("/auth/invitations/{token}/accept")
def invitation_accept(
    token: str, ctx: AccessContext = Depends(get_access_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    invitation = _invitation_or_error(db, token)
    if invitation.email != ctx.user.email:
        raise HTTPException(status_code=403, detail="This invitation was sent to a different email address")
    workspace = db.query(models.Workspace).filter(models.Workspace.id == invitation.workspace_id).first()
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    existing = _membership(db, ctx.user_id, workspace.id)
    if existing is None:
        db.add(
            models.WorkspaceMembership(
                id=_uid(),
                workspace_id=workspace.id,
                user_id=ctx.user_id,
                role=invitation.role,
                status="active",
                invited_by=invitation.invited_by,
                invited_at=invitation.created_at,
                accepted_at=_now(),
                created_at=_now(),
                updated_at=_now(),
            )
        )
    invitation.status = "accepted"
    invitation.accepted_at = _now()
    invitation.accepted_by = ctx.user_id
    audit_log.record(
        db,
        workspace_id=workspace.id,
        action="invitation_accepted",
        actor_user_id=ctx.user_id,
        actor_label=ctx.actor_label,
        target_type="invitation",
        target_id=invitation.id,
        detail={"role": invitation.role, "via": "accept_endpoint"},
    )
    db.commit()
    return {
        "accepted": True,
        "workspace": {
            "id": workspace.id,
            "name": workspace.name,
            "slug": workspace.slug,
            "role": invitation.role,
        },
    }


# ---------------------------------------------------------------------------
# Workspaces and members
# ---------------------------------------------------------------------------


def _require_workspace_member(db: Session, user_id: str, workspace_id: str) -> tuple[models.Workspace, models.WorkspaceMembership]:
    membership = _membership(db, user_id, workspace_id)
    workspace = db.query(models.Workspace).filter(models.Workspace.id == workspace_id).first()
    if membership is None or workspace is None:
        raise HTTPException(status_code=403, detail="You do not have access to this workspace.")
    return workspace, membership


def _require_active_workspace(db: Session, ctx: AccessContext, workspace_id: str) -> models.Workspace:
    """Require the caller to be a member of the workspace *and* have it active.

    Non-members and unknown workspace ids get the same generic denial, so the
    response never confirms whether another tenant's workspace exists.
    """
    workspace, _membership = _require_workspace_member(db, ctx.user_id, workspace_id)
    if ctx.workspace_id != workspace_id:
        raise HTTPException(status_code=403, detail="Switch to this workspace before managing it.")
    return workspace


@router.get("/workspaces")
def list_workspaces(ctx: AccessContext = Depends(get_access_context), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return me_payload(db, ctx)["workspaces"]


@router.post("/workspaces", status_code=201)
def create_workspace(
    payload: collab_schemas.WorkspaceCreateIn,
    ctx: AccessContext = Depends(get_access_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="Workspace name cannot be empty")
    base_slug = _slug(name)
    slug = base_slug
    suffix = 1
    while db.query(models.Workspace).filter(models.Workspace.slug == slug).first() is not None:
        suffix += 1
        slug = f"{base_slug}-{suffix}"
    workspace = models.Workspace(id=_uid(), name=name[:120], slug=slug, owner_id=ctx.user_id, created_at=_now(), updated_at=_now())
    db.add(workspace)
    db.flush()
    membership = models.WorkspaceMembership(
        id=_uid(), workspace_id=workspace.id, user_id=ctx.user_id, role="owner", status="active",
        accepted_at=_now(), created_at=_now(), updated_at=_now(),
    )
    db.add(membership)
    audit_log.record(
        db, workspace_id=workspace.id, action="workspace_created",
        actor_user_id=ctx.user_id, actor_label=ctx.actor_label,
        target_type="workspace", target_id=workspace.id, detail={"name": workspace.name},
    )
    db.commit()
    db.refresh(workspace)
    return _workspace_summary(db, workspace, membership)


@router.get("/workspaces/{workspace_id}")
def get_workspace(
    workspace_id: str, ctx: AccessContext = Depends(get_access_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    workspace, membership = _require_workspace_member(db, ctx.user_id, workspace_id)
    summary = _workspace_summary(db, workspace, membership)
    summary["permissions"] = sorted(permissions.effective_actions(membership.role))
    summary["is_active"] = workspace.id == ctx.workspace_id
    return summary


@router.patch("/workspaces/{workspace_id}")
def update_workspace(
    workspace_id: str,
    payload: collab_schemas.WorkspaceUpdateIn,
    ctx: AccessContext = Depends(get_access_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _require_active_workspace(db, ctx, workspace_id)
    if not ctx.can("workspace.manage"):
        raise HTTPException(status_code=403, detail="Only workspace owners and admins can rename the workspace")
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="Workspace name cannot be empty")
    workspace = db.query(models.Workspace).filter(models.Workspace.id == workspace_id).first()
    workspace.name = name[:120]
    workspace.updated_at = _now()
    audit_log.record(
        db, workspace_id=workspace_id, action="workspace_updated",
        actor_user_id=ctx.user_id, actor_label=ctx.actor_label,
        target_type="workspace", target_id=workspace_id, detail={"name": workspace.name},
    )
    db.commit()
    return _workspace_summary(db, workspace, ctx.membership)


@router.get("/workspaces/{workspace_id}/members")
def list_members(
    workspace_id: str, ctx: AccessContext = Depends(get_access_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    _require_workspace_member(db, ctx.user_id, workspace_id)
    rows = (
        db.query(models.WorkspaceMembership, models.User)
        .join(models.User, models.User.id == models.WorkspaceMembership.user_id)
        .filter(models.WorkspaceMembership.workspace_id == workspace_id, models.WorkspaceMembership.status == "active")
        .order_by(models.WorkspaceMembership.created_at.asc())
        .all()
    )
    return [
        {
            "user_id": user.id,
            "email": user.email,
            "name": user.name,
            "role": membership.role,
            "role_label": permissions.ROLE_LABELS.get(membership.role, membership.role),
            "status": membership.status,
            "accepted_at": membership.accepted_at,
            "created_at": membership.created_at,
            "is_owner": membership.role == "owner",
        }
        for membership, user in rows
    ]


@router.patch("/workspaces/{workspace_id}/members/{user_id}")
def update_member_role(
    workspace_id: str,
    user_id: str,
    payload: collab_schemas.MemberRoleUpdateIn,
    ctx: AccessContext = Depends(get_access_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _require_active_workspace(db, ctx, workspace_id)
    if not ctx.can("member.manage"):
        raise HTTPException(status_code=403, detail="Your role cannot manage workspace members")
    new_role = (payload.role or "").strip().lower()
    if new_role not in permissions.ASSIGNABLE_ROLES:
        raise HTTPException(status_code=422, detail="Role must be one of: admin, editor, reviewer, viewer")
    target = _membership(db, user_id, workspace_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Member not found")
    if target.role == "owner":
        raise HTTPException(status_code=403, detail="The workspace owner's role cannot be changed")
    if ctx.role != "owner" and (new_role in {"owner", "admin"} or target.role == "admin"):
        raise HTTPException(status_code=403, detail="Admins cannot grant admin access or modify another admin")
    if new_role == target.role:
        return {"user_id": user_id, "role": target.role, "unchanged": True}
    old_role = target.role
    target.role = new_role
    target.updated_at = _now()
    audit_log.record(
        db, workspace_id=workspace_id, action="member_role_changed",
        actor_user_id=ctx.user_id, actor_label=ctx.actor_label,
        target_type="user", target_id=user_id, detail={"from": old_role, "to": new_role},
    )
    db.commit()
    return {"user_id": user_id, "role": new_role, "previous_role": old_role}


@router.delete("/workspaces/{workspace_id}/members/{user_id}")
def remove_member(
    workspace_id: str,
    user_id: str,
    ctx: AccessContext = Depends(get_access_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _require_active_workspace(db, ctx, workspace_id)
    if not ctx.can("member.manage"):
        raise HTTPException(status_code=403, detail="Your role cannot manage workspace members")
    target = _membership(db, user_id, workspace_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Member not found")
    if target.role == "owner":
        raise HTTPException(status_code=403, detail="The workspace owner cannot be removed")
    if ctx.role != "owner" and target.role == "admin":
        raise HTTPException(status_code=403, detail="Admins cannot remove another admin")
    target.status = "removed"
    target.updated_at = _now()
    # Remove any project-level override rows for the removed member while auditing them.
    overrides = (
        db.query(models.ProjectAccess)
        .filter(models.ProjectAccess.workspace_id == workspace_id, models.ProjectAccess.user_id == user_id)
        .all()
    )
    for override in overrides:
        db.delete(override)
    audit_log.record(
        db, workspace_id=workspace_id, action="member_removed",
        actor_user_id=ctx.user_id, actor_label=ctx.actor_label,
        target_type="user", target_id=user_id, detail={"previous_role": target.role},
    )
    db.commit()
    return {"removed": True, "user_id": user_id}


# ---------------------------------------------------------------------------
# Invitations
# ---------------------------------------------------------------------------


def _invitation_dict(invitation: models.WorkspaceInvitation) -> dict[str, Any]:
    status = invitation.status
    if status == "pending" and auth.is_past(invitation.expires_at):
        status = "expired"
    return {
        "id": invitation.id,
        "workspace_id": invitation.workspace_id,
        "email": invitation.email,
        "role": invitation.role,
        "status": status,
        "invited_by": invitation.invited_by,
        "expires_at": invitation.expires_at,
        "accepted_at": invitation.accepted_at,
        "revoked_at": invitation.revoked_at,
        "created_at": invitation.created_at,
    }


@router.post("/workspaces/{workspace_id}/invitations", status_code=201)
def create_invitation(
    workspace_id: str,
    payload: collab_schemas.InvitationCreateIn,
    ctx: AccessContext = Depends(get_access_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _require_active_workspace(db, ctx, workspace_id)
    if not ctx.can("invitation.manage"):
        raise HTTPException(status_code=403, detail="Your role cannot invite members")
    email = auth.validate_email(payload.email)
    role = (payload.role or "").strip().lower()
    if role not in permissions.ASSIGNABLE_ROLES:
        raise HTTPException(status_code=422, detail="Role must be one of: admin, editor, reviewer, viewer")
    if ctx.role != "owner" and role == "admin":
        raise HTTPException(status_code=403, detail="Only the workspace owner can invite admins")
    existing_user = db.query(models.User).filter(models.User.email == email).first()
    if existing_user is not None and _membership(db, existing_user.id, workspace_id) is not None:
        raise HTTPException(status_code=409, detail="This person is already a member of the workspace")
    pending = (
        db.query(models.WorkspaceInvitation)
        .filter(
            models.WorkspaceInvitation.workspace_id == workspace_id,
            models.WorkspaceInvitation.email == email,
            models.WorkspaceInvitation.status == "pending",
        )
        .all()
    )
    for old in pending:
        if auth.is_past(old.expires_at):
            old.status = "expired"
    # Supersede earlier pending invitations for the same email/workspace.
    for old in pending:
        if old.status == "pending":
            old.status = "revoked"
            old.revoked_at = _now()
            old.revoked_by = ctx.user_id
    token = secrets.token_urlsafe(32)
    invitation = models.WorkspaceInvitation(
        id=_uid(),
        workspace_id=workspace_id,
        email=email,
        role=role,
        token_digest=auth.hash_token(token),
        invited_by=ctx.user_id,
        expires_at=auth.future(settings.invitation_ttl_hours),
        status="pending",
        created_at=_now(),
    )
    db.add(invitation)
    audit_log.record(
        db, workspace_id=workspace_id, action="invitation_created",
        actor_user_id=ctx.user_id, actor_label=ctx.actor_label,
        target_type="invitation", target_id=invitation.id, detail={"email": email, "role": role},
    )
    db.commit()
    db.refresh(invitation)
    return {
        "invitation": _invitation_dict(invitation),
        "token": token,
        "invite_path": f"/?invite={token}",
        "note": "The invitation token is shown once. It is single-use and expires automatically.",
    }


@router.get("/workspaces/{workspace_id}/invitations")
def list_invitations(
    workspace_id: str, ctx: AccessContext = Depends(get_access_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    _require_active_workspace(db, ctx, workspace_id)
    if not ctx.can("invitation.manage"):
        raise HTTPException(status_code=403, detail="Your role cannot view workspace invitations")
    rows = (
        db.query(models.WorkspaceInvitation)
        .filter(models.WorkspaceInvitation.workspace_id == workspace_id)
        .order_by(models.WorkspaceInvitation.created_at.desc())
        .all()
    )
    return [_invitation_dict(row) for row in rows]


@router.post("/workspaces/{workspace_id}/invitations/{invitation_id}/revoke")
def revoke_invitation(
    workspace_id: str,
    invitation_id: str,
    ctx: AccessContext = Depends(get_access_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _require_active_workspace(db, ctx, workspace_id)
    if not ctx.can("invitation.manage"):
        raise HTTPException(status_code=403, detail="Your role cannot revoke invitations")
    invitation = (
        db.query(models.WorkspaceInvitation)
        .filter(models.WorkspaceInvitation.id == invitation_id, models.WorkspaceInvitation.workspace_id == workspace_id)
        .first()
    )
    if invitation is None:
        raise HTTPException(status_code=404, detail="Invitation not found")
    if invitation.status != "pending":
        raise HTTPException(status_code=409, detail="Only pending invitations can be revoked")
    invitation.status = "revoked"
    invitation.revoked_at = _now()
    invitation.revoked_by = ctx.user_id
    audit_log.record(
        db, workspace_id=workspace_id, action="invitation_revoked",
        actor_user_id=ctx.user_id, actor_label=ctx.actor_label,
        target_type="invitation", target_id=invitation.id, detail={"email": invitation.email},
    )
    db.commit()
    return _invitation_dict(invitation)


# ---------------------------------------------------------------------------
# Project-level access overrides
# ---------------------------------------------------------------------------


def _project_in_workspace(db: Session, ctx: AccessContext, project_id: str) -> models.Project:
    project = db.query(models.Project).filter(models.Project.id == project_id).first()
    if project is None:
        project = db.query(models.Project).filter(models.Project.request_id == project_id).first()
    if project is None:
        request = db.query(models.Request).filter(models.Request.id == project_id).first()
        if request is None or request.workspace_id != ctx.workspace_id:
            raise HTTPException(status_code=404, detail="Project not found")
        project = project_service.ensure_project(db, request_id=request.id, create_if_missing=True)
    if project.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def _access_entry(db: Session, project: models.Project, membership: models.WorkspaceMembership, user: models.User) -> dict[str, Any]:
    override = (
        db.query(models.ProjectAccess)
        .filter(models.ProjectAccess.project_id == project.id, models.ProjectAccess.user_id == user.id)
        .first()
    )
    actions, denied = permissions.effective_project_access(membership.role, override)
    return {
        "user_id": user.id,
        "email": user.email,
        "name": user.name,
        "workspace_role": membership.role,
        "override": (
            {
                "role": override.role,
                "permissions": permissions.parse_permissions(override.permissions_json),
                "denied": bool(override.denied),
                "updated_at": override.updated_at,
            }
            if override is not None
            else None
        ),
        "effective_role": (override.role if override is not None and override.role else membership.role),
        "denied": denied,
        "effective_permissions": [] if denied else sorted(actions),
    }


@router.get("/projects/{project_id}/access")
def get_project_access(
    project_id: str, ctx: AccessContext = Depends(get_access_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    project = _project_in_workspace(db, ctx, project_id)
    can_manage = ctx.can("project.access.manage", project.id)
    if not can_manage and not ctx.can("view", project.id):
        raise HTTPException(status_code=403, detail="You do not have access to this project")
    rows = (
        db.query(models.WorkspaceMembership, models.User)
        .join(models.User, models.User.id == models.WorkspaceMembership.user_id)
        .filter(
            models.WorkspaceMembership.workspace_id == ctx.workspace_id,
            models.WorkspaceMembership.status == "active",
        )
        .order_by(models.WorkspaceMembership.created_at.asc())
        .all()
    )
    members = []
    for membership, user in rows:
        if not can_manage and user.id != ctx.user_id:
            continue
        members.append(_access_entry(db, project, membership, user))
    return {
        "project_id": project.id,
        "workspace_id": ctx.workspace_id,
        "can_manage": can_manage,
        "valid_grants": list(permissions.VALID_GRANTS),
        "assignable_roles": list(permissions.ASSIGNABLE_ROLES),
        "members": members,
    }


@router.put("/projects/{project_id}/access/{user_id}")
def set_project_access(
    project_id: str,
    user_id: str,
    payload: collab_schemas.ProjectAccessIn,
    ctx: AccessContext = Depends(get_access_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    project = _project_in_workspace(db, ctx, project_id)
    if not ctx.can("project.access.manage", project.id):
        raise HTTPException(status_code=403, detail="Only workspace owners and admins can change project access")
    target_membership = _membership(db, user_id, ctx.workspace_id)
    target_user = db.query(models.User).filter(models.User.id == user_id).first()
    if target_membership is None or target_user is None:
        raise HTTPException(status_code=404, detail="Member not found")
    if target_membership.role == "owner":
        raise HTTPException(status_code=403, detail="The workspace owner's access cannot be restricted or changed")
    if ctx.role != "owner" and target_membership.role == "admin":
        raise HTTPException(status_code=403, detail="Admins cannot modify another admin's project access")
    if ctx.role != "owner" and user_id == ctx.user_id:
        raise HTTPException(status_code=403, detail="Admins cannot change their own project access")
    role = (payload.role or "").strip().lower() or None
    if role is not None and role not in permissions.ASSIGNABLE_ROLES:
        raise HTTPException(status_code=422, detail="Project role override must be one of: admin, editor, reviewer, viewer")
    if role == "admin" and ctx.role != "owner":
        raise HTTPException(status_code=403, detail="Only the workspace owner can grant admin access")
    grants: list[str] = []
    for grant in payload.permissions or []:
        normalized = permissions.normalize_grant(grant)
        if normalized not in permissions.VALID_GRANTS:
            raise HTTPException(status_code=422, detail=f"Unknown permission grant: {grant}")
        if normalized not in grants:
            grants.append(normalized)
    override = (
        db.query(models.ProjectAccess)
        .filter(models.ProjectAccess.project_id == project.id, models.ProjectAccess.user_id == user_id)
        .first()
    )
    if override is None:
        override = models.ProjectAccess(
            id=_uid(), workspace_id=ctx.workspace_id, project_id=project.id, user_id=user_id, created_at=_now()
        )
        db.add(override)
    override.role = role
    override.permissions_json = json.dumps(grants)
    override.denied = bool(payload.denied)
    override.updated_by = ctx.user_id
    override.updated_at = _now()
    audit_log.record(
        db, workspace_id=ctx.workspace_id, project_id=project.id, action="project_access_updated",
        actor_user_id=ctx.user_id, actor_label=ctx.actor_label,
        target_type="user", target_id=user_id, detail={"role": role, "permissions": grants, "denied": bool(payload.denied)},
    )
    # Invalidate cached effective actions for this request context.
    ctx._project_cache.pop(project.id, None)
    db.commit()
    db.refresh(override)
    return _access_entry(db, project, target_membership, target_user)


@router.delete("/projects/{project_id}/access/{user_id}")
def clear_project_access(
    project_id: str,
    user_id: str,
    ctx: AccessContext = Depends(get_access_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    project = _project_in_workspace(db, ctx, project_id)
    if not ctx.can("project.access.manage", project.id):
        raise HTTPException(status_code=403, detail="Only workspace owners and admins can change project access")
    override = (
        db.query(models.ProjectAccess)
        .filter(models.ProjectAccess.project_id == project.id, models.ProjectAccess.user_id == user_id)
        .first()
    )
    if override is None:
        raise HTTPException(status_code=404, detail="No project-level override exists for this member")
    db.delete(override)
    audit_log.record(
        db, workspace_id=ctx.workspace_id, project_id=project.id, action="project_access_removed",
        actor_user_id=ctx.user_id, actor_label=ctx.actor_label,
        target_type="user", target_id=user_id,
    )
    db.commit()
    return {"removed": True, "user_id": user_id, "project_id": project.id}


# ---------------------------------------------------------------------------
# Workspace audit trail
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/audit")
def workspace_audit(
    workspace_id: str,
    limit: int = Query(100, ge=1, le=500),
    project_id: str | None = Query(None),
    ctx: AccessContext = Depends(get_access_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _require_workspace_member(db, ctx.user_id, workspace_id)
    query = db.query(models.AuditEvent).filter(models.AuditEvent.workspace_id == workspace_id)
    if project_id:
        query = query.filter(models.AuditEvent.project_id == project_id)
    events = query.order_by(models.AuditEvent.seq.desc()).limit(limit).all()
    events.reverse()
    return {
        "workspace_id": workspace_id,
        "events": [audit_log.event_dict(event) for event in events],
        "verification": audit_log.verify_chain(db, workspace_id),
    }
