"""Round 3 API: replies, Living Scope Ledger change sets, decisions and finalize.

Every route is guarded by the router-level deny-by-default ``guard_request``.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import models
from app.api.routes import _get_request, _request_dict
from app.collab_schemas import (
    BulkDecisionIn,
    ChangeItemDecisionIn,
    FinalizeIn,
    ProjectProfileIn,
    RejectChangeSetIn,
    ReplyIn,
)
from app.database import get_db
from app.services import audit_log, scope_change
from app.services.access import guard_request
from app.services.auth import AccessContext

router = APIRouter(prefix="/api", dependencies=[Depends(guard_request)])


def _guarded_change_set(db: Session, ctx: AccessContext, change_set_id: str) -> models.ScopeChangeSet:
    change_set = scope_change._change_set(db, change_set_id)
    if change_set.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=404, detail="Change set not found")
    return change_set


@router.post("/requests/{request_id}/replies", status_code=201)
def add_client_reply(
    request_id: str,
    payload: ReplyIn,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, Any]:
    """Store an immutable client reply and diff it against the latest approved brief."""
    request = _get_request(db, request_id, ctx)
    change_set = scope_change.create_change_set(db, request, payload.text, payload.author_label, ctx)
    return scope_change.change_set_dict(db, change_set, include_items=True)


@router.get("/requests/{request_id}/messages")
def list_request_messages(
    request_id: str,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, Any]:
    _get_request(db, request_id, ctx)
    return {"messages": scope_change.list_messages(db, request_id)}


@router.get("/requests/{request_id}/scope-changes")
def list_scope_changes(
    request_id: str,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> list[dict[str, Any]]:
    _get_request(db, request_id, ctx)
    rows = (
        db.query(models.ScopeChangeSet)
        .filter(
            models.ScopeChangeSet.request_id == request_id,
            models.ScopeChangeSet.workspace_id == ctx.workspace_id,
        )
        .order_by(models.ScopeChangeSet.created_at.desc())
        .all()
    )
    return [scope_change.change_set_dict(db, row, include_items=False) for row in rows]


@router.get("/scope-changes/{change_set_id}")
def get_scope_change(
    change_set_id: str,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, Any]:
    change_set = _guarded_change_set(db, ctx, change_set_id)
    return scope_change.change_set_dict(db, change_set, include_items=True)


@router.post("/scope-changes/{change_set_id}/items/{item_id}/decision")
def decide_scope_change_item(
    change_set_id: str,
    item_id: str,
    payload: ChangeItemDecisionIn,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, Any]:
    _guarded_change_set(db, ctx, change_set_id)
    scope_change.decide_item(db, change_set_id, item_id, payload.decision, payload.reason, ctx)
    return scope_change.change_set_dict(db, _guarded_change_set(db, ctx, change_set_id), include_items=True)


@router.post("/scope-changes/{change_set_id}/decide")
def decide_scope_change_bulk(
    change_set_id: str,
    payload: BulkDecisionIn,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, Any]:
    """Apply the same decision to several pending items (e.g. accept all added items)."""
    _guarded_change_set(db, ctx, change_set_id)
    entries = [{"item_id": item_id, "decision": payload.decision, "reason": payload.reason} for item_id in payload.item_ids]
    change_set = scope_change.decide_bulk(db, change_set_id, entries, payload.reason, ctx)
    return scope_change.change_set_dict(db, change_set, include_items=True)


@router.post("/scope-changes/{change_set_id}/finalize")
def finalize_scope_change(
    change_set_id: str,
    payload: FinalizeIn,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, Any]:
    """Create a new immutable approved Brief version from accepted item decisions."""
    _guarded_change_set(db, ctx, change_set_id)
    change_set = scope_change.finalize_change_set(db, change_set_id, payload.reason, ctx)
    data = scope_change.change_set_dict(db, change_set, include_items=True)
    brief = db.query(models.Brief).filter(models.Brief.id == change_set.result_brief_id).first()
    if brief is not None:
        data["result_brief"] = {
            "id": brief.id,
            "version": brief.version,
            "approved": brief.approved,
            "parent_version": brief.parent_version,
            "source": brief.source,
            "change_set_id": brief.change_set_id,
            "approved_by": brief.approved_by,
            "approved_at": brief.approved_at,
        }
    return data


@router.post("/scope-changes/{change_set_id}/reject")
def reject_scope_change(
    change_set_id: str,
    payload: RejectChangeSetIn,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, Any]:
    """Reject the whole proposal. The baseline stays approved and the proposal stays in history."""
    _guarded_change_set(db, ctx, change_set_id)
    change_set = scope_change.reject_change_set(db, change_set_id, payload.reason, ctx)
    return scope_change.change_set_dict(db, change_set, include_items=True)


@router.patch("/requests/{request_id}/project-profile")
def confirm_project_profile(
    request_id: str,
    payload: ProjectProfileIn,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(guard_request),
) -> dict[str, Any]:
    """Confirm or correct the detected domain for a request (ask/allow confirm domain)."""
    from app.services.domains import DOMAIN_PROFILES

    record = _get_request(db, request_id, ctx)
    override = (payload.domain_override or "").strip()
    if override and override not in DOMAIN_PROFILES:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown domain profile. Valid values: {', '.join(sorted(DOMAIN_PROFILES))}",
        )
    record.domain_override = override
    record.domain_confirmed = bool(payload.domain_confirmed)
    record.updated_at = scope_change._now()
    db.flush()
    audit_log.record(
        db,
        workspace_id=ctx.workspace_id,
        project_id=record.id,
        action="project_profile_confirmed",
        actor_user_id=ctx.user_id,
        actor_label=ctx.actor_label,
        target_type="request",
        target_id=record.id,
        detail={"domain_override": override, "domain_confirmed": bool(payload.domain_confirmed)},
        commit=False,
    )
    db.commit()
    db.refresh(record)
    response: dict[str, Any] = {
        "request": _request_dict(record),
        "domain_override": record.domain_override,
        "domain_confirmed": bool(record.domain_confirmed),
        "analysis": None,
    }
    if payload.reanalyze:
        from app.api.routes import analyze_request

        response["analysis"] = analyze_request(request_id, force=True, db=db, ctx=ctx)
    return response
