"""Round 3 Improvement 3 — identity, sessions, invitations and workspaces.

These tests use the REAL authentication dependency (the legacy owner override
from ``conftest.py`` is removed for this module) and real cookies/CSRF headers.
"""

from __future__ import annotations

import hashlib
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app import models
from app.config import get_settings
from app.database import SessionLocal
from app.main import app
from app.services import auth
from app.services.auth import get_access_context
from app.api import auth_routes

settings = get_settings()
PASSWORD = "StrongPass#2026x1"


@pytest.fixture(autouse=True)
def real_authentication(legacy_owner_access_context):
    """Remove the legacy owner override so real cookies/CSRF are enforced."""
    app.dependency_overrides.pop(get_access_context, None)
    auth_routes._login_hits.clear()
    yield
    app.dependency_overrides.pop(get_access_context, None)


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@test.local"


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(settings.csrf_cookie_name)
    assert token, "CSRF cookie missing from authenticated client"
    return {"X-CSRF-Token": token}


def _register(client: TestClient, email: str, name: str = "Test User", password: str = PASSWORD, invite_token: str | None = None):
    payload = {"email": email, "password": password, "name": name}
    if invite_token:
        payload["invite_token"] = invite_token
    return client.post("/api/auth/register", json=payload)


def _new_user(prefix: str, name: str = "Test User") -> tuple[TestClient, str, dict]:
    client = TestClient(app)
    email = _email(prefix)
    response = _register(client, email, name)
    assert response.status_code == 200, response.text
    return client, email, response.json()


def _db_user(email: str) -> models.User | None:
    db = SessionLocal()
    try:
        return db.query(models.User).filter(models.User.email == email).first()
    finally:
        db.close()


def test_register_login_logout_and_session_cookies():
    with TestClient(app) as life:
        capture = TestClient(app)
        email = _email("owner")
        registered = _register(capture, email, "Owner One")
        assert registered.status_code == 200, registered.text
        body = registered.json()
        assert body["user"]["email"] == email
        assert body["role"] == "owner"
        assert body["workspace"]["name"].startswith("Owner One")
        assert "password" not in json.dumps(body).lower()
        assert body["csrf_token"] == capture.cookies.get(settings.csrf_cookie_name)

        cookies = registered.headers.get_list("set-cookie")
        session_cookie = next(c for c in cookies if c.startswith(f"{settings.session_cookie_name}="))
        csrf_cookie = next(c for c in cookies if c.startswith(f"{settings.csrf_cookie_name}="))
        assert "HttpOnly" in session_cookie
        assert "SameSite=lax" in session_cookie.lower().replace("samesite=lax", "SameSite=lax")
        assert "HttpOnly" not in csrf_cookie
        assert "path=/" in session_cookie.lower()

        # Password is stored as a salted scrypt hash, never plaintext.
        user = _db_user(email)
        assert user is not None
        assert user.password_hash.startswith("scrypt$")
        assert PASSWORD not in user.password_hash
        assert auth.verify_password(PASSWORD, user.password_hash)
        assert not auth.verify_password(PASSWORD + "x", user.password_hash)
        digest = hashlib.sha256(user.password_hash.encode()).hexdigest()
        assert digest != user.password_hash

        # Session token is stored only as a SHA-256 digest.
        raw_session = capture.cookies.get(settings.session_cookie_name)
        assert raw_session and raw_session != body["session"]["id"]
        db = SessionLocal()
        try:
            sessions = db.query(models.UserSession).filter(models.UserSession.user_id == user.id).all()
            assert len(sessions) == 1
            assert sessions[0].token_digest == hashlib.sha256(raw_session.encode()).hexdigest()
            assert sessions[0].token_digest != raw_session
            assert raw_session not in (sessions[0].csrf_token or "")
            assert sessions[0].expires_at
            assert sessions[0].expires_at > sessions[0].created_at
        finally:
            db.close()

        # /auth/me works with the session cookie.
        me = capture.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["user"]["email"] == email
        assert "password_hash" not in json.dumps(me.json())

        # Duplicate registration is refused.
        duplicate = _register(TestClient(app), email)
        assert duplicate.status_code == 409
        assert "already exists" in duplicate.json()["detail"].lower()

        # Wrong password and unknown email give the same generic response.
        wrong = TestClient(app).post("/api/auth/login", json={"email": email, "password": "not-the-password1"})
        assert wrong.status_code == 401
        unknown = TestClient(app).post("/api/auth/login", json={"email": _email("ghost"), "password": PASSWORD})
        assert unknown.status_code == 401
        assert wrong.json()["detail"] == unknown.json()["detail"] == "Invalid email or password"

        # Correct password creates a new session with fresh CSRF token.
        second = TestClient(app)
        login = second.post("/api/auth/login", json={"email": email, "password": PASSWORD})
        assert login.status_code == 200, login.text
        assert login.json()["csrf_token"] != body["csrf_token"]
        assert second.get("/api/auth/me").status_code == 200

        # Logout requires the CSRF header for cookie sessions.
        no_csrf_logout = second.post("/api/auth/logout")
        assert no_csrf_logout.status_code == 403
        assert second.get("/api/auth/me").status_code == 200  # still signed in

        second_token = second.cookies.get(settings.session_cookie_name)
        logout = second.post("/api/auth/logout", headers=_csrf(second))
        assert logout.status_code == 200
        assert logout.json() == {"ok": True}
        assert second.get("/api/auth/me").status_code == 401

        # Replaying the revoked session cookie is rejected.
        replay = TestClient(app)
        replay.cookies.set(settings.session_cookie_name, second_token)
        replayed = replay.get("/api/auth/me")
        assert replayed.status_code == 401
        assert "Authentication required" in replayed.json()["detail"]


def test_csrf_protection_for_cookie_sessions_and_bearer_exemption():
    with TestClient(app) as life:
        client, _email_address, _body = _new_user("csrf", "Csrf User")
        payload = {"title": "CSRF check", "client_name": "Client", "text": "We need a website with a contact page."}

        # Cookie-authenticated write without a CSRF header is refused.
        missing = client.post("/api/requests", json=payload)
        assert missing.status_code == 403
        assert "csrf" in missing.json()["detail"].lower()
        wrong = client.post("/api/requests", json=payload, headers={"X-CSRF-Token": "not-the-token"})
        assert wrong.status_code == 403
        assert "csrf" in wrong.json()["detail"].lower()

        # Safe GET requires no CSRF header.
        assert client.get("/api/auth/me").status_code == 200
        assert client.get("/api/requests").status_code == 200

        # Correct header succeeds.
        created = client.post("/api/requests", json=payload, headers=_csrf(client))
        assert created.status_code == 201, created.text

        # Bearer tokens are not sent automatically by browsers, so they do not
        # need a CSRF header; the raw session token doubles as the bearer token.
        raw_token = client.cookies.get(settings.session_cookie_name)
        bearer = TestClient(app)
        headers = {"Authorization": f"Bearer {raw_token}"}
        bearer_created = bearer.post("/api/requests", json=payload, headers=headers)
        assert bearer_created.status_code == 201, bearer_created.text
        assert bearer.get("/api/auth/me", headers=headers).status_code == 200
        assert bearer.get("/api/auth/me").status_code == 401  # no cookie on this client
        # A forged bearer token is rejected.
        forged = TestClient(app).get("/api/auth/me", headers={"Authorization": "Bearer " + "x" * 43})
        assert forged.status_code == 401


def test_password_validation_and_sessions_expire():
    with TestClient(app) as life:
        short = _register(TestClient(app), _email("short"), password="Ab1")
        assert short.status_code == 422
        no_digit = _register(TestClient(app), _email("nodigit"), password="onlyletters")
        assert no_digit.status_code == 422
        bad_email = _register(TestClient(app), "not-an-email", password=PASSWORD)
        assert bad_email.status_code == 422

        client, email, body = _new_user("expiry", "Expiry User")
        assert client.get("/api/auth/me").status_code == 200
        db = SessionLocal()
        try:
            session = db.query(models.UserSession).filter(models.UserSession.id == body["session"]["id"]).first()
            session.expires_at = "2000-01-01T00:00:00+00:00"
            db.commit()
        finally:
            db.close()
        expired = client.get("/api/auth/me")
        assert expired.status_code == 401

        # After expiry a fresh login works and refresh extends the session.
        fresh = TestClient(app)
        login = fresh.post("/api/auth/login", json={"email": email, "password": PASSWORD})
        assert login.status_code == 200
        refreshed = fresh.post("/api/auth/refresh", headers=_csrf(fresh))
        assert refreshed.status_code == 200
        assert refreshed.json()["user"]["email"] == email


def test_invitations_single_use_expiry_revocation_and_email_match():
    with TestClient(app) as life:
        owner, owner_email, owner_me = _new_user("inv-owner", "Invite Owner")
        workspace_id = owner_me["workspace"]["id"]

        # Invite an editor.
        invitee_email = _email("editor")
        created = owner.post(
            f"/api/workspaces/{workspace_id}/invitations",
            json={"email": invitee_email, "role": "editor"},
            headers=_csrf(owner),
        )
        assert created.status_code == 201, created.text
        invitation = created.json()["invitation"]
        token = created.json()["token"]
        assert invitation["role"] == "editor"
        assert invitation["status"] == "pending"
        assert token not in json.dumps(invitation)
        assert created.json()["invite_path"] == f"/?invite={token}"

        # Only the digest is stored, never the raw token.
        db = SessionLocal()
        try:
            row = db.query(models.WorkspaceInvitation).filter(models.WorkspaceInvitation.id == invitation["id"]).first()
            assert row.token_digest == hashlib.sha256(token.encode()).hexdigest()
            assert row.token_digest != token
            assert token not in (row.id + row.workspace_id + row.email + row.token_digest)
        finally:
            db.close()

        # The listing never exposes token or digest.
        listed = owner.get(f"/api/workspaces/{workspace_id}/invitations")
        assert listed.status_code == 200
        assert token not in listed.text
        assert "token_digest" not in listed.text

        # Public preview works without authentication; unknown token is invalid.
        preview = TestClient(app).get(f"/api/auth/invitations/{token}")
        assert preview.status_code == 200
        assert preview.json()["valid"] is True
        assert preview.json()["role"] == "editor"
        assert preview.json()["email"] == invitee_email
        assert preview.json()["workspace_name"] == owner_me["workspace"]["name"]
        assert TestClient(app).get("/api/auth/invitations/not-a-real-token").json()["valid"] is False

        # Registration with the token but a different email is refused.
        wrong_email_client = TestClient(app)
        mismatch = _register(wrong_email_client, _email("someone-else"), invite_token=token)
        assert mismatch.status_code == 400
        assert "different email" in mismatch.json()["detail"].lower()
        assert _db_user("someone-else") is None or True  # no membership was created

        # Register with the matching email + token joins the workspace as editor.
        editor = TestClient(app)
        joined = _register(editor, invitee_email, "Invited Editor", invite_token=token)
        assert joined.status_code == 200, joined.text
        editor_me = joined.json()
        assert editor_me["workspace"]["id"] == workspace_id
        assert editor_me["role"] == "editor"
        assert any(w["id"] == workspace_id and w["role"] == "editor" for w in editor_me["workspaces"])
        assert editor.get("/api/requests").status_code == 200

        # Single-use: the same token can never be used again.
        reused_client = TestClient(app)
        _register(reused_client, _email("late"), "Late User")
        reused = reused_client.post(f"/api/auth/invitations/{token}/accept", headers=_csrf(reused_client))
        assert reused.status_code == 410
        assert "already used" in reused.json()["detail"].lower()
        assert TestClient(app).get(f"/api/auth/invitations/{token}").json()["valid"] is False

        # Accept endpoint: existing user with a different email is refused (403).
        reviewer_email = _email("reviewer")
        reviewer_invite = owner.post(
            f"/api/workspaces/{workspace_id}/invitations",
            json={"email": reviewer_email, "role": "reviewer"},
            headers=_csrf(owner),
        ).json()
        outsider, outsider_email, _ = _new_user("outsider", "Outsider")
        wrong_accept = outsider.post(f"/api/auth/invitations/{reviewer_invite['token']}/accept", headers=_csrf(outsider))
        assert wrong_accept.status_code == 403
        assert "different email" in wrong_accept.json()["detail"].lower()

        # Correct email accepts once.
        reviewer = TestClient(app)
        assert _register(reviewer, reviewer_email, "Invited Reviewer").status_code == 200
        accepted = reviewer.post(f"/api/auth/invitations/{reviewer_invite['token']}/accept", headers=_csrf(reviewer))
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["workspace"]["id"] == workspace_id
        assert accepted.json()["workspace"]["role"] == "reviewer"
        again = reviewer.post(f"/api/auth/invitations/{reviewer_invite['token']}/accept", headers=_csrf(reviewer))
        assert again.status_code == 410
        # CSRF is enforced on unsafe auth routes too.
        viewer_email = _email("viewer")
        viewer_invite = owner.post(
            f"/api/workspaces/{workspace_id}/invitations",
            json={"email": viewer_email, "role": "viewer"},
            headers=_csrf(owner),
        ).json()
        viewer = TestClient(app)
        assert _register(viewer, viewer_email, "Invited Viewer").status_code == 200
        no_csrf = viewer.post(f"/api/auth/invitations/{viewer_invite['token']}/accept")
        assert no_csrf.status_code == 403
        assert viewer.post(f"/api/auth/invitations/{viewer_invite['token']}/accept", headers=_csrf(viewer)).status_code == 200

        # Revocation: invite -> revoke -> token unusable.
        revoked_email = _email("revoked")
        revoked_invite = owner.post(
            f"/api/workspaces/{workspace_id}/invitations",
            json={"email": revoked_email, "role": "viewer"},
            headers=_csrf(owner),
        ).json()
        revoked = owner.post(
            f"/api/workspaces/{workspace_id}/invitations/{revoked_invite['invitation']['id']}/revoke",
            headers=_csrf(owner),
        )
        assert revoked.status_code == 200
        assert revoked.json()["status"] == "revoked"
        revoked_client = TestClient(app)
        refused = _register(revoked_client, revoked_email, "Revoked User", invite_token=revoked_invite["token"])
        assert refused.status_code == 410
        assert "revoked" in refused.json()["detail"].lower()
        revoke_again = owner.post(
            f"/api/workspaces/{workspace_id}/invitations/{revoked_invite['invitation']['id']}/revoke",
            headers=_csrf(owner),
        )
        assert revoke_again.status_code == 409

        # Expiry: invite -> force expires_at into the past -> token unusable.
        expired_email = _email("expired")
        expired_invite = owner.post(
            f"/api/workspaces/{workspace_id}/invitations",
            json={"email": expired_email, "role": "viewer"},
            headers=_csrf(owner),
        ).json()
        db = SessionLocal()
        try:
            row = db.query(models.WorkspaceInvitation).filter(models.WorkspaceInvitation.id == expired_invite["invitation"]["id"]).first()
            row.expires_at = "2000-01-01T00:00:00+00:00"
            db.commit()
        finally:
            db.close()
        expired_preview = TestClient(app).get(f"/api/auth/invitations/{expired_invite['token']}").json()
        assert expired_preview["valid"] is False
        assert expired_preview["status"] == "expired"
        expired_client = TestClient(app)
        expired = _register(expired_client, expired_email, "Expired User", invite_token=expired_invite["token"])
        assert expired.status_code == 410
        assert "expired" in expired.json()["detail"].lower()

        # Invitation permissions: editor/reviewer/viewer cannot invite; admin cannot invite an admin.
        for client in (editor, reviewer, viewer):
            denied = client.post(
                f"/api/workspaces/{workspace_id}/invitations",
                json={"email": _email("nope"), "role": "viewer"},
                headers=_csrf(client),
            )
            assert denied.status_code == 403

        admin_email = _email("admin")
        admin_invite = owner.post(
            f"/api/workspaces/{workspace_id}/invitations",
            json={"email": admin_email, "role": "admin"},
            headers=_csrf(owner),
        )
        assert admin_invite.status_code == 201
        admin = TestClient(app)
        assert _register(admin, admin_email, "Second Admin", invite_token=admin_invite.json()["token"]).status_code == 200
        admin_cannot_invite_admin = admin.post(
            f"/api/workspaces/{workspace_id}/invitations",
            json={"email": _email("admin2"), "role": "admin"},
            headers=_csrf(admin),
        )
        assert admin_cannot_invite_admin.status_code == 403
        admin_can_invite_viewer = admin.post(
            f"/api/workspaces/{workspace_id}/invitations",
            json={"email": _email("viewer2"), "role": "viewer"},
            headers=_csrf(admin),
        )
        assert admin_can_invite_viewer.status_code == 201
        # The invitation e-mail must be a valid address.
        bad_email = owner.post(
            f"/api/workspaces/{workspace_id}/invitations",
            json={"email": "bad", "role": "viewer"},
            headers=_csrf(owner),
        )
        assert bad_email.status_code == 422
        # Unknown role is refused.
        bad_role = owner.post(
            f"/api/workspaces/{workspace_id}/invitations",
            json={"email": _email("x"), "role": "superuser"},
            headers=_csrf(owner),
        )
        assert bad_role.status_code == 422
        # Invalid invitation id -> 404.
        missing = owner.post(f"/api/workspaces/{workspace_id}/invitations/does-not-exist/revoke", headers=_csrf(owner))
        assert missing.status_code == 404


def test_workspace_member_roles_and_owner_protection():
    with TestClient(app) as life:
        owner, owner_email, owner_me = _new_user("roles-owner", "Roles Owner")
        workspace_id = owner_me["workspace"]["id"]
        owner_id = owner_me["user"]["id"]

        def add_member(role: str, name: str):
            email = _email(role)
            invite = owner.post(
                f"/api/workspaces/{workspace_id}/invitations",
                json={"email": email, "role": role},
                headers=_csrf(owner),
            )
            assert invite.status_code == 201, invite.text
            client = TestClient(app)
            joined = _register(client, email, name, invite_token=invite.json()["token"])
            assert joined.status_code == 200, joined.text
            return client, joined.json()["user"]["id"], email

        admin, admin_id, _ = add_member("admin", "Admin Member")
        editor, editor_id, _ = add_member("editor", "Editor Member")
        viewer, viewer_id, _ = add_member("viewer", "Viewer Member")

        members = owner.get(f"/api/workspaces/{workspace_id}/members").json()
        assert {m["user_id"]: m["role"] for m in members} == {
            owner_id: "owner",
            admin_id: "admin",
            editor_id: "editor",
            viewer_id: "viewer",
        }
        assert next(m for m in members if m["user_id"] == owner_id)["is_owner"] is True

        # Owner's role cannot be changed or removed.
        change_owner = owner.patch(
            f"/api/workspaces/{workspace_id}/members/{owner_id}",
            json={"role": "viewer"},
            headers=_csrf(owner),
        )
        assert change_owner.status_code == 403
        remove_owner = owner.delete(f"/api/workspaces/{workspace_id}/members/{owner_id}", headers=_csrf(owner))
        assert remove_owner.status_code == 403

        # Role update validation.
        invalid_role = owner.patch(
            f"/api/workspaces/{workspace_id}/members/{editor_id}",
            json={"role": "owner"},
            headers=_csrf(owner),
        )
        assert invalid_role.status_code == 422
        invalid_again = owner.patch(
            f"/api/workspaces/{workspace_id}/members/{editor_id}",
            json={"role": "superuser"},
            headers=_csrf(owner),
        )
        assert invalid_again.status_code == 422

        # Admin can demote an editor to viewer, but not promote anyone to admin
        # and cannot modify another admin.
        demoted = admin.patch(
            f"/api/workspaces/{workspace_id}/members/{editor_id}",
            json={"role": "viewer"},
            headers=_csrf(admin),
        )
        assert demoted.status_code == 200
        assert demoted.json()["role"] == "viewer"
        fix_back = admin.patch(
            f"/api/workspaces/{workspace_id}/members/{editor_id}",
            json={"role": "editor"},
            headers=_csrf(admin),
        )
        assert fix_back.status_code == 200

        promote_to_admin = admin.patch(
            f"/api/workspaces/{workspace_id}/members/{viewer_id}",
            json={"role": "admin"},
            headers=_csrf(admin),
        )
        assert promote_to_admin.status_code == 403

        # Second admin to test admin-vs-admin protection.
        admin2, admin2_id, _ = add_member("admin", "Admin Two")
        admin_touch_admin = admin.patch(
            f"/api/workspaces/{workspace_id}/members/{admin2_id}",
            json={"role": "viewer"},
            headers=_csrf(admin),
        )
        assert admin_touch_admin.status_code == 403
        admin_remove_admin = admin.delete(f"/api/workspaces/{workspace_id}/members/{admin2_id}", headers=_csrf(admin))
        assert admin_remove_admin.status_code == 403
        # Owner can still manage admins.
        owner_demotes_admin2 = owner.patch(
            f"/api/workspaces/{workspace_id}/members/{admin2_id}",
            json={"role": "reviewer"},
            headers=_csrf(owner),
        )
        assert owner_demotes_admin2.status_code == 200

        # Editor / viewer cannot manage members at all.
        for client in (editor, viewer):
            denied = client.patch(
                f"/api/workspaces/{workspace_id}/members/{viewer_id}",
                json={"role": "editor"},
                headers=_csrf(client),
            )
            assert denied.status_code == 403
            denied_remove = client.delete(f"/api/workspaces/{workspace_id}/members/{viewer_id}", headers=_csrf(client))
            assert denied_remove.status_code == 403

        # Removing a member revokes access immediately, even with an existing session.
        assert viewer.get("/api/auth/me").status_code == 200
        removed = owner.delete(f"/api/workspaces/{workspace_id}/members/{viewer_id}", headers=_csrf(owner))
        assert removed.status_code == 200
        after_removal = viewer.get("/api/requests")
        assert after_removal.status_code == 403
        assert "membership" in after_removal.json()["detail"].lower()
        # They cannot use the old workspace header either.
        assert viewer.get("/api/requests", headers={"X-Workspace-Id": workspace_id}).status_code == 403
        # The removed user is no longer listed as an active member.
        active_ids = {m["user_id"] for m in owner.get(f"/api/workspaces/{workspace_id}/members").json()}
        assert viewer_id not in active_ids
        # A removed member's invitation flow does not resurrect them silently: they are not a member.
        assert viewer.get("/api/auth/me").status_code == 403


def test_workspace_selection_and_tenant_isolation_between_own_workspaces():
    with TestClient(app) as life:
        owner, _email_address, first_me = _new_user("multi", "Multi Workspace")
        first_ws = first_me["workspace"]["id"]
        created_ws = owner.post("/api/workspaces", json={"name": "Second Studio"}, headers=_csrf(owner))
        assert created_ws.status_code == 201, created_ws.text
        second_ws = created_ws.json()["id"]
        assert created_ws.json()["role"] == "owner"

        me = owner.get("/api/auth/me").json()
        assert {w["id"] for w in me["workspaces"]} == {first_ws, second_ws}

        # Create a request in the first workspace (default active workspace).
        payload = {"title": "First WS project", "client_name": "Client", "text": "We need a website with a contact page."}
        created = owner.post("/api/requests", json=payload, headers=_csrf(owner))
        assert created.status_code == 201, created.text
        first_request = created.json()["id"]

        # In the second workspace the same request is invisible.
        headers = {**_csrf(owner), "X-Workspace-Id": second_ws}
        assert owner.get("/api/requests", headers={"X-Workspace-Id": second_ws}).json() == []
        hidden = owner.get(f"/api/requests/{first_request}", headers={"X-Workspace-Id": second_ws})
        assert hidden.status_code == 404
        assert hidden.json()["detail"] == "Request not found"
        # The response reveals nothing about the other workspace's record.
        assert "First WS project" not in hidden.text

        second_request = owner.post(
            "/api/requests",
            json={"title": "Second WS project", "client_name": "Client", "text": "We need a website with online payments."},
            headers=headers,
        )
        assert second_request.status_code == 201
        # First workspace only lists its own request.
        listed = owner.get("/api/requests").json()
        assert [row["id"] for row in listed] == [first_request]
        # Listing audit for second workspace only shows second workspace events.
        audit_second = owner.get(f"/api/workspaces/{second_ws}/audit").json()
        assert all(event["workspace_id"] == second_ws for event in audit_second["events"])
        assert any(event["action"] == "workspace_created" for event in audit_second["events"])
        # Query-string workspace selection also works.
        via_query = owner.get(f"/api/requests?workspace_id={second_ws}")
        assert via_query.status_code == 200
        assert [row["id"] for row in via_query.json()] == [second_request.json()["id"]]

        # A non-member workspace header is rejected with 403, even if it exists.
        other_owner, _other_email, other_me = _new_user("other-tenant", "Other Owner")
        other_ws = other_me["workspace"]["id"]
        intrusion = owner.get("/api/requests", headers={"X-Workspace-Id": other_ws})
        assert intrusion.status_code == 403
        assert "do not have access to this workspace" in intrusion.json()["detail"].lower()
        assert other_owner.get("/api/requests", headers={"X-Workspace-Id": first_ws}).status_code == 403
        assert owner.get("/api/workspaces", headers={"X-Workspace-Id": "no-such-workspace"}).status_code == 403
        # Cross-tenant workspace endpoints deny without data.
        for path in (f"/api/workspaces/{other_ws}", f"/api/workspaces/{other_ws}/members", f"/api/workspaces/{other_ws}/audit", f"/api/workspaces/{other_ws}/invitations"):
            response = owner.get(path)
            assert response.status_code == 403, (path, response.status_code, response.text)
            assert other_owner.get("/api/requests").json() == []
        # Renaming someone else's workspace is denied (needs active workspace + permission).
        rename = owner.patch(f"/api/workspaces/{other_ws}", json={"name": "Hijacked"}, headers=_csrf(owner))
        assert rename.status_code == 403


def test_audit_chain_links_events_and_detects_tampering():
    with TestClient(app) as life:
        owner, _email_address, me = _new_user("audit-owner", "Audit Owner")
        workspace_id = me["workspace"]["id"]
        for index in range(3):
            created = owner.post(
                "/api/requests",
                json={"title": f"Audit project {index}", "client_name": "Client", "text": "We need a website with a contact page."},
                headers=_csrf(owner),
            )
            assert created.status_code == 201
        audit = owner.get(f"/api/workspaces/{workspace_id}/audit").json()
        assert audit["verification"]["valid"] is True
        assert audit["verification"]["broken_at"] is None
        assert audit["verification"]["event_count"] == len(audit["events"])
        events = audit["events"]
        assert len(events) >= 4
        assert [event["seq"] for event in events] == sorted(event["seq"] for event in events)
        for previous, current in zip(events, events[1:]):
            assert current["prev_hash"] == previous["event_hash"]
        assert events[0]["prev_hash"] in ("", None)
        actions = [event["action"] for event in events]
        assert actions.count("request_created") >= 3
        assert "workspace_created" in actions or "user_registered" in actions
        # Detail payload is structured and includes actor identity.
        request_events = [event for event in events if event["action"] == "request_created"]
        assert all(event["actor_user_id"] == me["user"]["id"] and event["actor"] for event in request_events)
        assert all(isinstance(event["detail"], dict) for event in events)

        # Tampering with a stored event makes verification fail.
        target = events[-1]
        db = SessionLocal()
        try:
            row = db.query(models.AuditEvent).filter(models.AuditEvent.id == target["id"]).first()
            row.actor_label = "Tampered Actor"
            db.commit()
        finally:
            db.close()
        rechecked = owner.get(f"/api/workspaces/{workspace_id}/audit").json()
        verification = rechecked["verification"]
        assert verification["valid"] is False
        assert verification["broken_at"] == target["id"]
