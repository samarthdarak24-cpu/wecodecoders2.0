"""Authentication, password hashing, server-managed sessions and access context.

Design notes
------------
* Passwords are stored as salted scrypt hashes (PBKDF2-SHA256 fallback).
* Session tokens are random 256-bit values; only their SHA-256 digest is stored.
* The session cookie is HttpOnly. A separate non-HttpOnly CSRF cookie plus the
  ``X-CSRF-Token`` header protects cookie-authenticated write requests.
* ``get_access_context`` authenticates every protected API call and resolves the
  active workspace membership. It never trusts a workspace id supplied by a
  non-member.
"""

from __future__ import annotations

import base64
import contextvars
import hashlib
import hmac
import re
import secrets
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app import models
from app.config import get_settings
from app.database import get_db
from app.services import audit_log, permissions

settings = get_settings()

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_current_actor: contextvars.ContextVar[str] = contextvars.ContextVar("briefready_actor", default="system")

# Injectable clock seam. ``None`` means real UTC wall-clock time (production
# default); tests may freeze it with ``override_clock`` / ``set_clock_for_tests``
# to verify exact session expiry boundaries without sleeping.
_clock_override: datetime | None = None


def _coerce_clock(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        parsed = parse_time(value)
        if parsed is None:
            raise ValueError(f"Invalid clock value: {value!r}")
        return parsed
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def set_clock_for_tests(value: datetime | str | None) -> datetime | None:
    """Freeze/assert the auth clock; returns the previous override. Tests only."""
    global _clock_override
    previous = _clock_override
    _clock_override = _coerce_clock(value)
    return previous


@contextmanager
def override_clock(value: datetime | str | None) -> Iterator[datetime]:
    """Temporarily override the auth clock (context manager)."""
    global _clock_override
    previous = _clock_override
    _clock_override = _coerce_clock(value)
    try:
        yield utcnow()
    finally:
        _clock_override = previous


def utcnow() -> datetime:
    if _clock_override is not None:
        return _clock_override
    return datetime.now(timezone.utc)


def now() -> str:
    return utcnow().isoformat()


def future(hours: float) -> str:
    return (utcnow() + timedelta(hours=hours)).isoformat()


def future_seconds(seconds: float) -> str:
    return (utcnow() + timedelta(seconds=seconds)).isoformat()


def session_ttl_seconds() -> int:
    """Effective session lifetime in seconds (env override aware)."""
    return int(settings.effective_session_ttl_seconds)


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def is_past(value: str | None) -> bool:
    parsed = parse_time(value)
    return parsed is None or parsed <= utcnow()


# ---------------------------------------------------------------------------
# Password hashing
# ---------------------------------------------------------------------------


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(data: str) -> bytes:
    return base64.b64decode(data.encode("ascii"))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    try:
        derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=64)
        return f"scrypt$16384$8$1${_b64(salt)}${_b64(derived)}"
    except (AttributeError, ValueError):  # pragma: no cover - platform fallback
        derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 600_000, dklen=64)
        return f"pbkdf2_sha256$600000${_b64(salt)}${_b64(derived)}"


def verify_password(password: str, stored: str) -> bool:
    if not stored or not password:
        return False
    try:
        parts = stored.split("$")
        if parts[0] == "scrypt" and len(parts) == 6:
            _, n, r, p, salt_b64, hash_b64 = parts
            derived = hashlib.scrypt(
                password.encode("utf-8"),
                salt=_unb64(salt_b64),
                n=int(n),
                r=int(r),
                p=int(p),
                dklen=len(_unb64(hash_b64)),
            )
            return hmac.compare_digest(derived, _unb64(hash_b64))
        if parts[0] == "pbkdf2_sha256" and len(parts) == 4:
            _, iterations, salt_b64, hash_b64 = parts
            expected = _unb64(hash_b64)
            derived = hashlib.pbkdf2_hmac(
                "sha256", password.encode("utf-8"), _unb64(salt_b64), int(iterations), dklen=len(expected)
            )
            return hmac.compare_digest(derived, expected)
    except Exception:
        return False
    return False


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def validate_email(email: str) -> str:
    cleaned = normalize_email(email)
    if len(cleaned) > 254 or not _EMAIL_RE.match(cleaned):
        raise HTTPException(status_code=422, detail="Enter a valid email address")
    return cleaned


def validate_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < 8:
        raise HTTPException(status_code=422, detail="Password must be at least 8 characters long")
    if len(password) > 200:
        raise HTTPException(status_code=422, detail="Password is too long")
    if password.strip() != password or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise HTTPException(
            status_code=422,
            detail="Password must include at least one letter and one number, with no leading or trailing spaces",
        )
    return password


# ---------------------------------------------------------------------------
# Tokens and sessions
# ---------------------------------------------------------------------------


def hash_token(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def create_session(
    db: Session,
    user: models.User,
    *,
    ip_address: str = "",
    user_agent: str = "",
) -> tuple[str, models.UserSession]:
    token = secrets.token_urlsafe(32)
    # Derive created_at, last_seen_at and expires_at from one clock reading so
    # the persisted session lifetime is exactly session_ttl_seconds() with no
    # microsecond drift between separate clock calls.
    created = utcnow()
    expires = created + timedelta(seconds=session_ttl_seconds())
    session = models.UserSession(
        id=secrets.token_hex(16),
        user_id=user.id,
        token_digest=hash_token(token),
        csrf_token=secrets.token_urlsafe(24),
        created_at=created.isoformat(),
        expires_at=expires.isoformat(),
        last_seen_at=created.isoformat(),
        ip_address=(ip_address or "")[:80],
        user_agent=(user_agent or "")[:300],
    )
    db.add(session)
    user.last_login_at = created.isoformat()
    return token, session


def _token_from_request(request: Request) -> tuple[str | None, str]:
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
        if token:
            return token, "bearer"
    cookie = request.cookies.get(settings.session_cookie_name)
    if cookie:
        return cookie, "cookie"
    return None, ""


def resolve_session(db: Session, token: str | None) -> tuple[models.User, models.UserSession] | None:
    if not token:
        return None
    session = (
        db.query(models.UserSession)
        .filter(models.UserSession.token_digest == hash_token(token))
        .first()
    )
    if session is None:
        return None
    if session.revoked_at or is_past(session.expires_at):
        return None
    user = db.query(models.User).filter(models.User.id == session.user_id).first()
    if user is None or user.status != "active":
        return None
    return user, session


def revoke_session(db: Session, session: models.UserSession | None) -> None:
    if session is not None and not session.revoked_at:
        session.revoked_at = now()


def set_session_cookies(response: Response, token: str, csrf_token: str) -> None:
    max_age = int(session_ttl_seconds())
    secure = bool(settings.cookie_secure)
    same_site = settings.cookie_samesite.lower()
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=max_age,
        httponly=True,
        secure=secure,
        samesite=same_site,
        path="/",
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        max_age=max_age,
        httponly=False,
        secure=secure,
        samesite=same_site,
        path="/",
    )


def clear_session_cookies(response: Response) -> None:
    secure = bool(settings.cookie_secure)
    same_site = settings.cookie_samesite.lower()
    response.delete_cookie(settings.session_cookie_name, path="/", httponly=True, secure=secure, samesite=same_site)
    response.delete_cookie(settings.csrf_cookie_name, path="/", secure=secure, samesite=same_site)


def current_actor() -> str:
    return _current_actor.get()


def set_current_actor(value: str) -> None:
    _current_actor.set(value)


# ---------------------------------------------------------------------------
# Access context
# ---------------------------------------------------------------------------


@dataclass
class AccessContext:
    user: models.User
    session: models.UserSession | None
    workspace: models.Workspace
    membership: models.WorkspaceMembership
    auth_method: str = "cookie"
    db: Session | None = None
    _project_cache: dict[str, tuple[set[str], bool]] = field(default_factory=dict)

    @property
    def user_id(self) -> str:
        return self.user.id

    @property
    def workspace_id(self) -> str:
        return self.workspace.id

    @property
    def role(self) -> str:
        return self.membership.role

    @property
    def csrf_token(self) -> str:
        return self.session.csrf_token if self.session else ""

    @property
    def actor_label(self) -> str:
        return (self.user.name or self.user.email)[:160]

    @property
    def workspace_actions(self) -> set[str]:
        return set(permissions.effective_actions(self.role))

    def effective_project(self, project_id: str | None) -> tuple[set[str], bool]:
        """Return (actions, denied) for a project, using overrides if present."""
        if self.role == "owner":
            return set(permissions.ALL_ACTIONS), False
        if not project_id or self.db is None:
            return self.workspace_actions, False
        cache_key = str(project_id)
        if cache_key in self._project_cache:
            return self._project_cache[cache_key]
        override = (
            self.db.query(models.ProjectAccess)
            .filter(
                models.ProjectAccess.workspace_id == self.workspace_id,
                models.ProjectAccess.project_id == project_id,
                models.ProjectAccess.user_id == self.user_id,
            )
            .first()
        )
        result = permissions.effective_project_access(self.role, override)
        self._project_cache[cache_key] = result
        return result

    def can(self, action: str, project_id: str | None = None) -> bool:
        if self.role == "owner":
            return True
        actions, denied = self.effective_project(project_id)
        if denied:
            return False
        return action in actions

    def permissions_for(self, project_id: str | None = None) -> list[str]:
        actions, denied = self.effective_project(project_id)
        if denied:
            return []
        return sorted(actions)


def _load_membership(db: Session, user_id: str, workspace_id: str | None) -> models.WorkspaceMembership | None:
    query = db.query(models.WorkspaceMembership).filter(
        models.WorkspaceMembership.user_id == user_id,
        models.WorkspaceMembership.status == "active",
    )
    if workspace_id:
        return query.filter(models.WorkspaceMembership.workspace_id == workspace_id).first()
    return query.order_by(models.WorkspaceMembership.created_at.asc()).first()


def get_access_context(request: Request, db: Session = Depends(get_db)) -> AccessContext:
    """Authenticate the caller, enforce CSRF and resolve the active workspace."""
    token, method = _token_from_request(request)
    resolved = resolve_session(db, token)
    if resolved is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Sign in to continue.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user, session = resolved

    if method == "cookie" and request.method.upper() not in _SAFE_METHODS:
        supplied = request.headers.get("x-csrf-token") or ""
        if not session.csrf_token or not supplied or not hmac.compare_digest(supplied, session.csrf_token):
            raise HTTPException(status_code=403, detail="CSRF validation failed. Refresh the page and try again.")

    requested_ws = request.headers.get(settings.workspace_header) or request.query_params.get("workspace_id")
    membership = _load_membership(db, user.id, requested_ws)
    if membership is None:
        if requested_ws:
            raise HTTPException(status_code=403, detail="You do not have access to this workspace.")
        raise HTTPException(status_code=403, detail="No active workspace membership was found for this account.")
    workspace = db.query(models.Workspace).filter(models.Workspace.id == membership.workspace_id).first()
    if workspace is None:
        raise HTTPException(status_code=403, detail="Workspace is no longer available.")
    ctx = AccessContext(
        user=user,
        session=session,
        workspace=workspace,
        membership=membership,
        auth_method=method,
        db=db,
    )
    set_current_actor(ctx.actor_label)
    request.state.access = ctx
    return ctx


def session_dict(session: models.UserSession | None) -> dict[str, Any] | None:
    if session is None:
        return None
    return {
        "id": session.id,
        "created_at": session.created_at,
        "expires_at": session.expires_at,
        "last_seen_at": session.last_seen_at,
    }
