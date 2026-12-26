"""Hash-chained audit events for workspace activity.

Every sensitive action appends an AuditEvent. Each event includes the hash of
the previous event in the same workspace, so accidental or casual rewriting of
history is detectable. This complements the legacy per-request ``audits``
table used by the Round 2 UI.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app import models


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _digest(prev_hash: str, payload: dict[str, Any]) -> str:
    return hashlib.sha256((prev_hash + "|" + _canonical(payload)).encode("utf-8")).hexdigest()


def record(
    db: Session,
    *,
    workspace_id: str | None,
    action: str,
    actor_user_id: str | None = None,
    actor_label: str = "system",
    project_id: str | None = None,
    target_type: str = "",
    target_id: str = "",
    detail: dict[str, Any] | None = None,
    commit: bool = False,
) -> models.AuditEvent | None:
    """Append one audit event. Does not commit unless ``commit=True``."""
    if not workspace_id:
        # Legacy/unowned records: keep the legacy audit trail only.
        return None
    # ``SessionLocal`` disables autoflush, so flush pending events first: several
    # events recorded inside one transaction must still form a strictly linear
    # sequence and hash chain.
    db.flush()
    previous = (
        db.query(models.AuditEvent)
        .filter(models.AuditEvent.workspace_id == workspace_id)
        .order_by(models.AuditEvent.seq.desc())
        .first()
    )
    created_at = now()
    event_id = uuid.uuid4().hex
    prev_hash = previous.event_hash if previous else ""
    seq = (previous.seq if previous else 0) + 1
    safe_detail = _safe(detail or {})
    payload = {
        "id": event_id,
        "workspace_id": workspace_id,
        "project_id": project_id,
        "actor_user_id": actor_user_id,
        "actor_label": actor_label,
        "action": action,
        "target_type": target_type,
        "target_id": target_id,
        "detail": safe_detail,
        "created_at": created_at,
    }
    event = models.AuditEvent(
        id=event_id,
        workspace_id=workspace_id,
        project_id=project_id,
        actor_user_id=actor_user_id,
        actor_label=actor_label,
        action=action,
        target_type=target_type,
        target_id=target_id,
        detail_json=_canonical(safe_detail),
        created_at=created_at,
        prev_hash=prev_hash,
        event_hash=_digest(prev_hash, payload),
        seq=seq,
    )
    db.add(event)
    if commit:
        db.commit()
        db.refresh(event)
    return event


def _safe(value: Any) -> Any:
    """Keep metadata JSON-safe and trim very long strings (never store secrets)."""
    if isinstance(value, dict):
        return {str(k): _safe(v) for k, v in value.items() if "password" not in str(k).lower() and "token" not in str(k).lower()}
    if isinstance(value, (list, tuple)):
        return [_safe(v) for v in value][:50]
    if isinstance(value, str):
        return value[:1000]
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return str(value)[:200]


def event_dict(event: models.AuditEvent) -> dict[str, Any]:
    try:
        detail = json.loads(event.detail_json or "{}")
    except ValueError:
        detail = {}
    return {
        "id": event.id,
        "workspace_id": event.workspace_id,
        "project_id": event.project_id,
        "actor_user_id": event.actor_user_id,
        "actor": event.actor_label,
        "action": event.action,
        "target_type": event.target_type,
        "target_id": event.target_id,
        "detail": detail,
        "created_at": event.created_at,
        "seq": event.seq,
        "prev_hash": event.prev_hash,
        "event_hash": event.event_hash,
    }


def verify_chain(db: Session, workspace_id: str) -> dict[str, Any]:
    """Recompute the hash chain for a workspace and report the first mismatch."""
    events = (
        db.query(models.AuditEvent)
        .filter(models.AuditEvent.workspace_id == workspace_id)
        .order_by(models.AuditEvent.seq.asc())
        .all()
    )
    prev_hash = ""
    broken_at: str | None = None
    for event in events:
        try:
            detail = json.loads(event.detail_json or "{}")
        except ValueError:
            detail = {}
        payload = {
            "id": event.id,
            "workspace_id": event.workspace_id,
            "project_id": event.project_id,
            "actor_user_id": event.actor_user_id,
            "actor_label": event.actor_label,
            "action": event.action,
            "target_type": event.target_type,
            "target_id": event.target_id,
            "detail": detail,
            "created_at": event.created_at,
        }
        if event.prev_hash != prev_hash or _digest(prev_hash, payload) != event.event_hash:
            broken_at = event.id
            break
        prev_hash = event.event_hash
    return {
        "workspace_id": workspace_id,
        "event_count": len(events),
        "valid": broken_at is None,
        "broken_at": broken_at,
        "chain_head": prev_hash,
    }
