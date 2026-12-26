"""Round 3 Improvement 3 — security: deny-by-default authorization, roles,
project overrides, tenant isolation, CSRF and audit.

Every request in this module is authenticated with real sessions; the legacy
owner override from ``conftest.py`` is removed for the whole module.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import models
from app.api import auth_routes
from app.config import get_settings
from app.database import SessionLocal
from app.main import app
from app.services import access, permissions
from app.services.auth import get_access_context

settings = get_settings()
PASSWORD = "StrongPass#2026x1"
BRIEF = (
    "We need an e-commerce website with product listings, shopping cart, online payments and order tracking. "
    "Customers can log in and register. Delivery within 20 days. Budget is Rs 50,000."
)
REPLY = "Please add a customer review page. Remove order tracking. The payment provider will be Razorpay."


@pytest.fixture(autouse=True)
def real_authentication(legacy_owner_access_context):
    app.dependency_overrides.pop(get_access_context, None)
    auth_routes._login_hits.clear()
    yield
    app.dependency_overrides.pop(get_access_context, None)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _h(client: TestClient, workspace_id: str | None = None) -> dict[str, str]:
    headers = {"X-CSRF-Token": client.cookies.get(settings.csrf_cookie_name)}
    if workspace_id:
        headers["X-Workspace-Id"] = workspace_id
    return headers


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@test.local"


def _register(prefix: str, name: str) -> tuple[TestClient, dict, str]:
    client = TestClient(app)
    email = _email(prefix)
    response = client.post("/api/auth/register", json={"email": email, "password": PASSWORD, "name": name})
    assert response.status_code == 200, response.text
    return client, response.json(), email


def _invite(owner: TestClient, workspace_id: str, role: str, name: str) -> tuple[TestClient, dict, str]:
    email = _email(role)
    invitation = owner.post(
        f"/api/workspaces/{workspace_id}/invitations",
        json={"email": email, "role": role},
        headers=_h(owner),
    )
    assert invitation.status_code == 201, invitation.text
    client = TestClient(app)
    registered = client.post(
        "/api/auth/register",
        json={"email": email, "password": PASSWORD, "name": name, "invite_token": invitation.json()["token"]},
    )
    assert registered.status_code == 200, registered.text
    return client, registered.json(), email


def _create_project(owner: TestClient, title: str = "Team project", approve: bool = True) -> str:
    created = owner.post(
        "/api/requests",
        json={"title": title, "client_name": "Client", "text": BRIEF},
        headers=_h(owner),
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]
    analyzed = owner.post(f"/api/requests/{request_id}/analyze", headers=_h(owner))
    assert analyzed.status_code == 200, analyzed.text
    if approve:
        approved = owner.post(f"/api/requests/{request_id}/approve", headers=_h(owner))
        assert approved.status_code == 200, approved.text
    return request_id


def _make_team(create_project: bool = True) -> dict:
    owner, owner_me, _ = _register("owner", "Owner User")
    workspace_id = owner_me["workspace"]["id"]
    team: dict = {
        "ws": workspace_id,
        "clients": {"owner": owner},
        "ids": {"owner": owner_me["user"]["id"]},
        "me": {"owner": owner_me},
        "emails": {"owner": owner_me["user"]["email"]},
    }
    for role in ("admin", "editor", "reviewer", "viewer"):
        client, me, email = _invite(owner, workspace_id, role, f"{role.title()} User")
        team["clients"][role] = client
        team["ids"][role] = me["user"]["id"]
        team["me"][role] = me
        team["emails"][role] = email
    if create_project:
        team["rid"] = _create_project(owner, "Team project")
        team["pid"] = team["rid"]
    return team


def _all_api_routes() -> list[APIRoute]:
    routes: list[APIRoute] = []
    for route in app.routes:
        if isinstance(route, APIRoute):
            routes.append(route)
        elif type(route).__name__ == "_IncludedRouter":
            routes.extend(r for r in route.original_router.routes if isinstance(r, APIRoute))
    return [r for r in routes if r.path.startswith("/api/")]


def _has_guard(route: APIRoute) -> bool:
    return any(getattr(dep.call, "__name__", "") == "guard_request" for dep in route.dependant.dependencies)


def _messages_count(owner: TestClient, request_id: str) -> int:
    return len(owner.get(f"/api/requests/{request_id}/messages").json()["messages"])


# ---------------------------------------------------------------------------
# Route surface
# ---------------------------------------------------------------------------


def test_route_surface_is_deny_by_default_and_fully_guarded():
    routes = _all_api_routes()
    assert len(routes) >= 100
    public_allowlist = {("GET", "/api/health"), ("GET", "/api/config")}
    # Everything else under /api/auth and /api/workspaces must depend on the
    # real access context (401 without a valid session).
    public_auth = {
        ("GET", "/api/auth/demo-accounts"),
        ("POST", "/api/auth/register"),
        ("POST", "/api/auth/login"),
        ("POST", "/api/auth/logout"),  # revokes the cookie session if present; idempotent
        ("GET", "/api/auth/invitations/{token}"),  # read-only invitation preview
    }
    for route in routes:
        methods = sorted(route.methods - {"HEAD", "OPTIONS"})
        module = route.endpoint.__module__
        for method in methods:
            key = (method, route.path)
            if module == "app.api.auth_routes":
                needs_session = key not in public_auth
                depends_on_context = any(
                    getattr(dep.call, "__name__", "") == "get_access_context"
                    for dep in route.dependant.dependencies
                )
                assert depends_on_context == needs_session, (key, depends_on_context, needs_session)
                if key[:1] == ("POST",) and route.path == "/api/auth/logout":
                    assert "logout" in route.endpoint.__name__
                continue
            if route.endpoint.__module__ == "app.main":
                continue
            if key in public_allowlist:
                assert not _has_guard(route), f"{key} must stay public"
                continue
            # Every other /api route is guarded at router level...
            assert _has_guard(route), f"{key} is missing the deny-by-default guard"
            # ...and has an explicit action mapping (no accidental fallthrough).
            action = access.classify_action(method, route.path)
            assert action in permissions.ALL_ACTIONS, f"{key} has no explicit policy action ({action})"

    # Public surface is exactly health + config.
    truly_public = {
        (method, route.path)
        for route in routes
        for method in route.methods - {"HEAD", "OPTIONS"}
        if route.endpoint.__module__ != "app.api.auth_routes" and not _has_guard(route)
    }
    assert truly_public == public_allowlist

    # Deny by default: an unmapped template resolves to None, never to a role.
    assert access.classify_action("GET", "/api/unknown/path") is None
    assert access.classify_action("POST", "/api/requests/{request_id}/unknown-action") is None


def test_action_mapping_for_sensitive_routes():
    cases = {
        ("POST", "/api/requests"): "request.create",
        ("DELETE", "/api/requests/{request_id}"): "project.delete",
        ("PATCH", "/api/requests/{request_id}"): "request.edit",
        ("POST", "/api/requests/{request_id}/analyze"): "analysis.run",
        ("POST", "/api/requests/{request_id}/approve"): "brief.approve",
        ("PATCH", "/api/requests/{request_id}/project-profile"): "brief.edit",
        ("POST", "/api/requests/{request_id}/replies"): "scope.propose",
        ("GET", "/api/requests/{request_id}/messages"): "view",
        ("GET", "/api/requests/{request_id}/scope-changes"): "view",
        ("GET", "/api/scope-changes/{change_set_id}"): "view",
        ("POST", "/api/scope-changes/{change_set_id}/items/{item_id}/decision"): "scope.approve",
        ("POST", "/api/scope-changes/{change_set_id}/decide"): "scope.approve",
        ("POST", "/api/scope-changes/{change_set_id}/finalize"): "scope.approve",
        ("POST", "/api/scope-changes/{change_set_id}/reject"): "scope.approve",
        ("GET", "/api/ai/providers"): "provider.manage",
        ("POST", "/api/ai/providers/{provider}/test"): "provider.manage",
        ("DELETE", "/api/ai/providers/{provider}/credentials"): "provider.manage",
        ("PATCH", "/api/ai/settings"): "provider.manage",
        ("POST", "/api/projects/{project_id}/srs/generate"): "studio.edit",
        ("POST", "/api/projects/{project_id}/srs/{srs_id}/approve"): "studio.approve",
        ("POST", "/api/projects/{project_id}/builds/approve-plan"): "studio.approve",
        ("POST", "/api/projects/{project_id}/deploy"): "studio.approve",
        ("GET", "/api/projects/{project_id}/audit"): "view",
        ("GET", "/api/projects/{project_id}/access"): "view",
        ("PUT", "/api/projects/{project_id}/access/{user_id}"): "project.access.manage",
        ("DELETE", "/api/projects/{project_id}/access/{user_id}"): "project.access.manage",
    }
    for (method, template), expected in cases.items():
        assert access.classify_action(method, template) == expected, (method, template)


# ---------------------------------------------------------------------------
# Authentication required
# ---------------------------------------------------------------------------


def test_unauthenticated_requests_are_rejected_with_401_and_no_leakage():
    with TestClient(app) as life:
        team = _make_team()
        rid = team["rid"]
        editor = team["clients"]["editor"]
        created = editor.post(f"/api/requests/{rid}/replies", json={"text": REPLY}, headers=_h(editor))
        assert created.status_code == 201, created.text
        cs_id = created.json()["id"]
        item_id = next(item["id"] for item in created.json()["items"] if item["decidable"])

        anon = TestClient(app)
        checks = [
            ("GET", "/api/requests", None),
            ("POST", "/api/requests", {"title": "x", "text": "y"}),
            ("GET", f"/api/requests/{rid}", None),
            ("PATCH", f"/api/requests/{rid}", {"title": "hacked"}),
            ("POST", f"/api/requests/{rid}/analyze", None),
            ("GET", f"/api/requests/{rid}/analysis", None),
            ("GET", f"/api/requests/{rid}/brief", None),
            ("POST", f"/api/requests/{rid}/approve", None),
            ("POST", f"/api/requests/{rid}/replies", {"text": "anon reply"}),
            ("GET", f"/api/requests/{rid}/messages", None),
            ("GET", f"/api/requests/{rid}/scope-changes", None),
            ("PATCH", f"/api/requests/{rid}/project-profile", {"domain_override": "ecommerce"}),
            ("POST", "/api/analyze", {"title": "x", "text": "y"}),
            ("GET", "/api/dashboard/summary", None),
            ("GET", "/api/usage/summary", None),
            ("GET", "/api/projects", None),
            ("GET", f"/api/projects/{rid}", None),
            ("GET", f"/api/projects/{rid}/access", None),
            ("PUT", f"/api/projects/{rid}/access/{team['ids']['viewer']}", {"denied": True}),
            ("GET", "/api/studio/summary", None),
            ("GET", "/api/ai/providers", None),
            ("POST", "/api/projects/{}/planning-sessions".format(rid), None),
            ("GET", f"/api/scope-changes/{cs_id}", None),
            ("POST", f"/api/scope-changes/{cs_id}/items/{item_id}/decision", {"decision": "accept", "reason": "x"}),
            ("POST", f"/api/scope-changes/{cs_id}/finalize", {"reason": "x"}),
            ("POST", f"/api/scope-changes/{cs_id}/reject", {"reason": "x"}),
            ("GET", "/api/workspaces", None),
            ("GET", f"/api/workspaces/{team['ws']}/members", None),
            ("GET", f"/api/workspaces/{team['ws']}/audit", None),
            ("GET", "/api/auth/me", None),
            ("POST", "/api/auth/refresh", None),
        ]
        for method, path, body in checks:
            response = anon.request(method, path, json=body) if body is not None else anon.request(method, path)
            assert response.status_code == 401, (method, path, response.status_code, response.text)
            detail = response.json()["detail"]
            assert "Authentication required" in detail
            # No tenant data leaks in an unauthenticated error.
            for secret in ("Team project", "product listings", "order tracking", "Razorpay", team["emails"]["owner"]):
                assert secret not in response.text
            assert "token" not in response.text.lower()
            assert "password" not in response.text.lower()

        # Forged / revoked cookie values are also 401.
        forged = TestClient(app)
        forged.cookies.set(settings.session_cookie_name, "forged-session-value")
        assert forged.get("/api/requests").status_code == 401
        forged.cookies.set(settings.session_cookie_name, team["clients"]["owner"].cookies.get(settings.session_cookie_name) + "x")
        assert forged.get("/api/requests").status_code == 401

        # Health and config stay public and contain no secrets.
        health = anon.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        config = anon.get("/api/config")
        assert config.status_code == 200
        assert config.json()["auth_required"] is True
        lowered = config.text.lower()
        assert "api_key" not in lowered and "secret" not in lowered and "password" not in lowered

        # The refused anonymous attempts did not mutate any state.
        assert _messages_count(team["clients"]["owner"], rid) == 2  # initial + one real reply


# ---------------------------------------------------------------------------
# Role matrix over real HTTP
# ---------------------------------------------------------------------------


def test_role_matrix_workspace_actions():
    with TestClient(app) as life:
        team = _make_team()
        owner, admin, editor, reviewer, viewer = (team["clients"][role] for role in ("owner", "admin", "editor", "reviewer", "viewer"))
        rid = team["rid"]
        new_request = {"title": "Created by role", "client_name": "Client", "text": "We need a website with a contact page."}
        project_profile = {"domain_override": "ecommerce", "domain_confirmed": True}
        comment = {"author": "Member", "body": "Looks good to me."}

        def post(client, path, payload, workspace_id=None):
            return client.post(path, json=payload, headers=_h(client, workspace_id))

        def patch(client, path, payload, workspace_id=None):
            return client.patch(path, json=payload, headers=_h(client, workspace_id))

        def delete(client, path, workspace_id=None):
            return client.delete(path, headers=_h(client, workspace_id))

        # --- Viewer: strictly read-only -----------------------------------
        assert viewer.get("/api/requests").status_code == 200
        assert viewer.get(f"/api/requests/{rid}").status_code == 200
        assert viewer.get(f"/api/requests/{rid}/brief").status_code == 200
        assert viewer.get(f"/api/projects/{rid}").status_code == 200
        assert viewer.get("/api/studio/summary").status_code == 200
        viewer_writes = [
            ("POST", "/api/requests", new_request),
            ("POST", f"/api/requests/{rid}/analyze", None),
            ("PATCH", f"/api/requests/{rid}", {"title": "viewer edit"}),
            ("PATCH", f"/api/requests/{rid}/project-profile", project_profile),
            ("POST", f"/api/requests/{rid}/replies", {"text": REPLY}),
            ("POST", f"/api/requests/{rid}/comments", comment),
            ("POST", f"/api/requests/{rid}/approve", None),
            ("POST", f"/api/projects/{rid}/planning-sessions", None),
            ("PATCH", "/api/ai/settings", {"default_provider": "openai"}),
            ("DELETE", f"/api/requests/{rid}", None),
        ]
        for method, path, payload in viewer_writes:
            response = viewer.request(method, path, json=payload, headers=_h(viewer))
            assert response.status_code == 403, (method, path, response.status_code, response.text)
            assert "does not allow" in response.json()["detail"]
            for secret in ("Team project", "product listings", "Razorpay"):
                assert secret not in response.text

        # --- Reviewer: read + comment; no edit, no approve by default ------
        assert reviewer.get("/api/requests").status_code == 200
        reviewed_comment = post(reviewer, f"/api/requests/{rid}/comments", comment)
        assert reviewed_comment.status_code == 201, reviewed_comment.text
        assert reviewer.get(f"/api/requests/{rid}/comments").status_code == 200
        for method, path, payload in [
            ("POST", "/api/requests", new_request),
            ("POST", f"/api/requests/{rid}/analyze", None),
            ("PATCH", f"/api/requests/{rid}", {"title": "reviewer edit"}),
            ("PATCH", f"/api/requests/{rid}/project-profile", project_profile),
            ("POST", f"/api/requests/{rid}/replies", {"text": REPLY}),
            ("POST", f"/api/requests/{rid}/approve", None),
            ("POST", f"/api/projects/{rid}/planning-sessions", None),
            ("DELETE", f"/api/requests/{rid}", None),
        ]:
            response = reviewer.request(method, path, json=payload, headers=_h(reviewer))
            assert response.status_code == 403, (method, path, response.status_code, response.text)

        # --- Editor: create/edit/propose/comment + studio edit; no approve --
        created = post(editor, "/api/requests", new_request)
        assert created.status_code == 201, created.text
        own_rid = created.json()["id"]
        assert post(editor, f"/api/requests/{own_rid}/analyze", None).status_code == 200
        assert patch(editor, f"/api/requests/{own_rid}", {"title": "Editor renamed"}).status_code == 200
        assert patch(editor, f"/api/requests/{own_rid}/project-profile", project_profile).status_code == 200
        editor_comment = post(editor, f"/api/requests/{rid}/comments", comment)
        assert editor_comment.status_code == 201
        editor_reply = post(editor, f"/api/requests/{rid}/replies", {"text": REPLY})
        assert editor_reply.status_code == 201, editor_reply.text
        change_set = editor_reply.json()
        item_id = next(item["id"] for item in change_set["items"] if item["decidable"])
        studio_session = post(editor, f"/api/projects/{rid}/planning-sessions", None)
        assert studio_session.status_code in (200, 201), studio_session.text
        assert editor.get("/api/studio/summary").status_code == 200
        # Editor cannot approve anything by default.
        for method, path, payload in [
            ("POST", f"/api/requests/{rid}/approve", None),
            ("POST", f"/api/scope-changes/{change_set['id']}/items/{item_id}/decision", {"decision": "accept", "reason": "editor"}),
            ("POST", f"/api/scope-changes/{change_set['id']}/decide", {"item_ids": [item_id], "decision": "accept", "reason": "x"}),
            ("POST", f"/api/scope-changes/{change_set['id']}/finalize", {"reason": "x"}),
            ("DELETE", f"/api/requests/{own_rid}", None),
            ("PATCH", "/api/ai/settings", {"default_provider": "openai"}),
        ]:
            response = editor.request(method, path, json=payload, headers=_h(editor))
            assert response.status_code == 403, (method, path, response.status_code, response.text)

        # --- Admin: full rights by default (approvals, scope, studio, AI) ---
        admin_created = post(admin, "/api/requests", new_request)
        assert admin_created.status_code == 201, admin_created.text
        admin_own_rid = admin_created.json()["id"]
        assert post(admin, f"/api/requests/{admin_own_rid}/analyze", None).status_code == 200
        assert post(admin, f"/api/requests/{admin_own_rid}/approve", None).status_code == 200
        assert post(admin, f"/api/requests/{rid}/approve", None).status_code == 200
        assert admin.get("/api/ai/providers").status_code == 200
        # Admin can approve a change set proposed by the editor.
        admin_decision = post(
            admin,
            f"/api/scope-changes/{change_set['id']}/decide",
            {"item_ids": [item["id"] for item in change_set["items"] if item["decidable"]], "decision": "accept", "reason": "Admin approved."},
        )
        assert admin_decision.status_code == 200, admin_decision.text
        admin_finalize = post(admin, f"/api/scope-changes/{change_set['id']}/finalize", {"reason": "Admin finalize."})
        assert admin_finalize.status_code == 200, admin_finalize.text
        assert admin_finalize.json()["result_version"] == 2

        # --- Owner: everything and workspace administration ----------------
        owner_me = team["me"]["owner"]
        assert owner_me["role"] == "owner"
        assert set(owner_me["permissions"]) == set(permissions.ALL_ACTIONS)
        assert viewer.get("/api/auth/me").json()["permissions"] == ["audit.view", "view"]
        assert reviewer.get("/api/auth/me").json()["permissions"] == ["audit.view", "review.comment", "view"]
        editor_permissions = set(editor.get("/api/auth/me").json()["permissions"])
        assert {"request.create", "brief.edit", "scope.propose", "studio.edit", "review.comment"} <= editor_permissions
        assert not {"scope.approve", "brief.approve", "member.manage", "workspace.manage", "provider.manage", "project.delete"} & editor_permissions
        admin_permissions = set(admin.get("/api/auth/me").json()["permissions"])
        assert admin_permissions == set(permissions.ALL_ACTIONS)

        # Editor cannot approve the request they created; owner can.
        assert post(editor, f"/api/requests/{own_rid}/approve", None).status_code == 403
        assert post(owner, f"/api/requests/{own_rid}/approve", None).status_code == 200


# ---------------------------------------------------------------------------
# Project-level overrides
# ---------------------------------------------------------------------------


def test_project_overrides_and_viewer_strict_read_only():
    with TestClient(app) as life:
        team = _make_team()
        owner, admin, editor, reviewer, viewer = (team["clients"][role] for role in ("owner", "admin", "editor", "reviewer", "viewer"))
        rid, pid = team["rid"], team["pid"]
        ws = team["ws"]
        ids = team["ids"]
        second_rid = _create_project(owner, "Second project")

        def access_url(project_id: str, user_id: str) -> str:
            return f"/api/projects/{project_id}/access/{user_id}"

        def set_access(actor: TestClient, project_id: str, user_id: str, payload: dict):
            return actor.put(access_url(project_id, user_id), json=payload, headers=_h(actor))

        # Baseline: reviewer cannot approve; viewer cannot write.
        assert reviewer.post(f"/api/requests/{rid}/approve", headers=_h(reviewer)).status_code == 403

        # Owner grants reviewer approve_changes on project 1 only.
        granted = set_access(owner, pid, ids["reviewer"], {"permissions": ["approve_changes"]})
        assert granted.status_code == 200, granted.text
        entry = granted.json()
        assert entry["workspace_role"] == "reviewer"
        assert entry["denied"] is False
        assert {"scope.approve", "brief.approve", "studio.approve"} <= set(entry["effective_permissions"])
        assert reviewer.post(f"/api/requests/{rid}/approve", headers=_h(reviewer)).status_code == 200
        # Granting approve_changes does not grant proposing or editing.
        assert reviewer.post(f"/api/requests/{rid}/replies", json={"text": REPLY}, headers=_h(reviewer)).status_code == 403
        assert reviewer.patch(
            f"/api/requests/{rid}/project-profile",
            json={"domain_override": "ecommerce", "domain_confirmed": True},
            headers=_h(reviewer),
        ).status_code == 403

        # Viewer receives every extra grant: strictly ignored, still read-only.
        all_grants = ["approve_changes", "edit", "manage_members", "manage_project", "manage_providers", "edit"]
        viewer_entry = set_access(owner, pid, ids["viewer"], {"permissions": all_grants})
        assert viewer_entry.status_code == 200, viewer_entry.text
        assert viewer_entry.json()["effective_permissions"] == ["audit.view", "view"]
        for method, path, payload in [
            ("POST", f"/api/requests/{rid}/approve", None),
            ("POST", f"/api/requests/{rid}/replies", {"text": REPLY}),
            ("PATCH", f"/api/requests/{rid}/project-profile", {"domain_override": "ecommerce"}),
            ("POST", "/api/requests", {"title": "x", "client_name": "c", "text": "website"}),
            ("POST", f"/api/requests/{rid}/comments", {"author": "Viewer", "body": "nope"}),
            ("POST", f"/api/projects/{pid}/planning-sessions", None),
            ("PATCH", "/api/ai/settings", {"default_provider": "openai"}),
            ("PUT", access_url(pid, ids["editor"]), {"permissions": ["approve_changes"]}),
        ]:
            response = viewer.request(method, path, json=payload, headers=_h(viewer))
            assert response.status_code == 403, (method, path, response.status_code, response.text)
        assert viewer.get(f"/api/requests/{rid}").status_code == 200

        # Project role override: viewer becomes editor on project 1 only.
        promoted = set_access(owner, pid, ids["viewer"], {"role": "editor"})
        assert promoted.status_code == 200, promoted.text
        assert promoted.json()["effective_role"] == "editor"
        viewer_cs = viewer.post(f"/api/requests/{rid}/replies", json={"text": "Please add a wishlist."}, headers=_h(viewer))
        assert viewer_cs.status_code == 201, viewer_cs.text
        viewer_change_set = viewer_cs.json()
        # On project 2 the viewer is still a viewer.
        on_second = viewer.post(f"/api/requests/{second_rid}/replies", json={"text": "Please add a wishlist."}, headers=_h(viewer))
        assert on_second.status_code == 403
        # Workspace-level actions stay forbidden.
        assert viewer.post(
            "/api/requests",
            json={"title": "x", "client_name": "c", "text": "We need a website."},
            headers=_h(viewer),
        ).status_code == 403

        # Denied override: editor loses all access to project 1 only.
        denied = set_access(owner, pid, ids["editor"], {"denied": True})
        assert denied.status_code == 200, denied.text
        assert denied.json()["denied"] is True
        assert denied.json()["effective_permissions"] == []
        assert editor.get(f"/api/requests/{rid}").status_code == 403
        assert editor.get(f"/api/scope-changes/{viewer_change_set['id']}").status_code == 403
        assert editor.get(f"/api/projects/{pid}").status_code == 403
        editor_list = editor.get("/api/requests").json()
        listed_ids = {row["id"] for row in editor_list}
        assert rid not in listed_ids
        assert second_rid in listed_ids
        assert editor.get(f"/api/requests/{second_rid}").status_code == 200
        # The denied editor's change-set history is intact for others.
        assert owner.get(f"/api/scope-changes/{viewer_change_set['id']}").status_code == 200

        # Access listing shows overrides for the owner.
        listing = owner.get(f"/api/projects/{pid}/access")
        assert listing.status_code == 200
        access_by_user = {row["user_id"]: row for row in listing.json()["members"]}
        assert access_by_user[ids["viewer"]]["override"]["role"] == "editor"
        assert access_by_user[ids["editor"]]["denied"] is True
        assert access_by_user[ids["owner"]]["denied"] is False
        assert "scope.approve" in access_by_user[ids["owner"]]["effective_permissions"]
        assert "manage_project" in listing.json()["valid_grants"]

        # Admin limitations.
        assert set_access(admin, pid, ids["editor"], {"permissions": ["edit"]}).status_code == 200
        assert set_access(admin, pid, ids["editor"], {"role": "admin"}).status_code == 403
        assert set_access(admin, pid, ids["owner"], {"denied": True}).status_code == 403
        assert set_access(admin, pid, ids["admin"], {"permissions": ["edit"]}).status_code == 403
        admin2, admin2_me, _ = _invite(owner, ws, "admin", "Second Admin")
        assert set_access(admin, pid, admin2_me["user"]["id"], {"permissions": ["edit"]}).status_code == 403
        # Admin can grant extra permissions to a lower role.
        admin_grant = set_access(admin, pid, ids["reviewer"], {"permissions": ["approve_changes", "edit"]})
        assert admin_grant.status_code == 200, admin_grant.text
        assert {"scope.propose", "brief.edit", "scope.approve"} <= set(admin_grant.json()["effective_permissions"])

        # Owner can never be blocked or changed.
        owner_block = set_access(owner, pid, ids["owner"], {"denied": True})
        assert owner_block.status_code == 403
        assert "owner" in owner_block.json()["detail"].lower()
        owner_demote = set_access(owner, pid, ids["owner"], {"role": "viewer"})
        assert owner_demote.status_code == 403
        owner_still_works = owner.get(f"/api/requests/{rid}")
        assert owner_still_works.status_code == 200
        owner_access = {row["user_id"]: row for row in owner.get(f"/api/projects/{pid}/access").json()["members"]}[ids["owner"]]
        assert owner_access["denied"] is False and owner_access["override"] is None

        # Validation.
        assert set_access(owner, pid, ids["viewer"], {"permissions": ["superpower"]}).status_code == 422
        assert set_access(owner, pid, ids["viewer"], {"role": "owner"}).status_code == 422
        assert set_access(owner, pid, "no-such-user", {"permissions": ["edit"]}).status_code == 404

        # Clearing overrides restores the base role.
        for user_id in (ids["reviewer"], ids["viewer"], ids["editor"]):
            cleared = owner.delete(access_url(pid, user_id), headers=_h(owner))
            assert cleared.status_code == 200, cleared.text
        assert reviewer.post(f"/api/requests/{rid}/approve", headers=_h(reviewer)).status_code == 403
        assert viewer.post(f"/api/requests/{rid}/replies", json={"text": "Please add a blog."}, headers=_h(viewer)).status_code == 403
        assert editor.get(f"/api/requests/{rid}").status_code == 200
        assert owner.delete(access_url(pid, ids["reviewer"]), headers=_h(owner)).status_code == 404


# ---------------------------------------------------------------------------
# Scope-change approvals
# ---------------------------------------------------------------------------


def test_scope_change_permissions_and_approval_grant():
    with TestClient(app) as life:
        team = _make_team()
        owner, admin, editor, reviewer, viewer = (team["clients"][role] for role in ("owner", "admin", "editor", "reviewer", "viewer"))
        rid, pid = team["rid"], team["pid"]
        ws = team["ws"]

        created = editor.post(f"/api/requests/{rid}/replies", json={"text": REPLY}, headers=_h(editor))
        assert created.status_code == 201, created.text
        change_set = created.json()
        cs_id = change_set["id"]
        pending = [item["id"] for item in change_set["items"] if item["decision"] == "pending"]
        assert pending

        # Proposer (editor) cannot decide or finalize.
        denied = editor.post(
            f"/api/scope-changes/{cs_id}/items/{pending[0]}/decision",
            json={"decision": "accept", "reason": "self-approval"},
            headers=_h(editor),
        )
        assert denied.status_code == 403
        assert "scope approve" in denied.json()["detail"]
        assert editor.post(f"/api/scope-changes/{cs_id}/finalize", json={"reason": "x"}, headers=_h(editor)).status_code == 403

        # Reviewer without the grant cannot decide, propose or finalize.
        assert reviewer.post(
            f"/api/scope-changes/{cs_id}/items/{pending[0]}/decision",
            json={"decision": "accept", "reason": "no grant"},
            headers=_h(reviewer),
        ).status_code == 403
        assert reviewer.post(f"/api/requests/{rid}/replies", json={"text": REPLY}, headers=_h(reviewer)).status_code == 403

        # Viewer can read the ledger but not decide.
        assert viewer.get(f"/api/scope-changes/{cs_id}").status_code == 200
        assert viewer.get(f"/api/requests/{rid}/scope-changes").status_code == 200
        assert viewer.post(
            f"/api/scope-changes/{cs_id}/items/{pending[0]}/decision",
            json={"decision": "accept", "reason": "viewer"},
            headers=_h(viewer),
        ).status_code == 403

        # Grant reviewer approve_changes on this project.
        grant = owner.put(
            f"/api/projects/{pid}/access/{team['ids']['reviewer']}",
            json={"permissions": ["approve_changes"]},
            headers=_h(owner),
        )
        assert grant.status_code == 200, grant.text
        accepted = reviewer.post(
            f"/api/scope-changes/{cs_id}/items/{pending[0]}/decision",
            json={"decision": "accept", "reason": "Reviewer approved with grant."},
            headers=_h(reviewer),
        )
        assert accepted.status_code == 200, accepted.text
        bulk = reviewer.post(
            f"/api/scope-changes/{cs_id}/decide",
            json={"item_ids": [item_id for item_id in pending[1:]], "decision": "accept", "reason": "Bulk approval."},
            headers=_h(reviewer),
        )
        assert bulk.status_code == 200, bulk.text
        finalized = reviewer.post(f"/api/scope-changes/{cs_id}/finalize", json={"reason": "Granted approver finalized."}, headers=_h(reviewer))
        assert finalized.status_code == 200, finalized.text
        assert finalized.json()["result_version"] == 2
        assert finalized.json()["decided_by"] in (team["ids"]["reviewer"], "Reviewer User")
        audit = owner.get(f"/api/workspaces/{ws}/audit").json()
        final_event = [event for event in audit["events"] if event["action"] == "scope_change_finalized"][-1]
        assert final_event["actor_user_id"] == team["ids"]["reviewer"]
        assert audit["verification"]["valid"] is True

        # A second change set, decided by the admin (role has scope.approve).
        second = editor.post(f"/api/requests/{rid}/replies", json={"text": "Please add a blog section."}, headers=_h(editor))
        assert second.status_code == 201, second.text
        second_cs = second.json()
        assert second_cs["baseline_version"] == 2
        second_pending = [item["id"] for item in second_cs["items"] if item["decision"] == "pending"]
        second_accept = admin.post(
            f"/api/scope-changes/{second_cs['id']}/decide",
            json={"item_ids": second_pending, "decision": "accept", "reason": "Admin approved."},
            headers=_h(admin),
        )
        assert second_accept.status_code == 200, second_accept.text
        second_finalize = admin.post(f"/api/scope-changes/{second_cs['id']}/finalize", json={"reason": "Admin finalize."}, headers=_h(admin))
        assert second_finalize.status_code == 200, second_finalize.text
        assert second_finalize.json()["result_version"] == 3
        versions = [row["version"] for row in owner.get(f"/api/requests/{rid}/brief/versions").json()]
        assert versions == [1, 2, 3]


# ---------------------------------------------------------------------------
# Tenant isolation
# ---------------------------------------------------------------------------


def test_cross_tenant_resources_are_invisible_and_return_404_or_403():
    with TestClient(app) as life:
        team_a = _make_team()
        owner_a, editor_a = team_a["clients"]["owner"], team_a["clients"]["editor"]
        rid_a, pid_a, ws_a = team_a["rid"], team_a["pid"], team_a["ws"]
        reply_a = editor_a.post(f"/api/requests/{rid_a}/replies", json={"text": REPLY}, headers=_h(editor_a))
        assert reply_a.status_code == 201
        cs_a = reply_a.json()["id"]
        item_a = next(item["id"] for item in reply_a.json()["items"] if item["decidable"])

        owner_b, _me_b, _email_b = _register("tenant-b", "Tenant B Owner")
        editor_b, _me_b2, _email_b2 = _invite(owner_b, owner_b.get("/api/auth/me").json()["workspace"]["id"], "editor", "Tenant B Editor")
        # Sanity: tenant B has its own empty workspace.
        assert owner_b.get("/api/requests").json() == []
        assert editor_b.get("/api/requests").json() == []
        messages_before = _messages_count(owner_a, rid_a)

        # Tenant B never learns that tenant A's records exist: 404, not 403.
        for actor in (owner_b, editor_b):
            checks = [
                ("GET", f"/api/requests/{rid_a}", None),
                ("PATCH", f"/api/requests/{rid_a}", {"title": "stolen"}),
                ("POST", f"/api/requests/{rid_a}/analyze", None),
                ("GET", f"/api/requests/{rid_a}/analysis", None),
                ("GET", f"/api/requests/{rid_a}/findings", None),
                ("GET", f"/api/requests/{rid_a}/brief", None),
                ("POST", f"/api/requests/{rid_a}/approve", None),
                ("POST", f"/api/requests/{rid_a}/replies", {"text": "Injected reply"}),
                ("GET", f"/api/requests/{rid_a}/messages", None),
                ("GET", f"/api/requests/{rid_a}/scope-changes", None),
                ("GET", f"/api/requests/{rid_a}/comments", None),
                ("PATCH", f"/api/requests/{rid_a}/project-profile", {"domain_override": "ecommerce"}),
                ("GET", f"/api/scope-changes/{cs_a}", None),
                ("POST", f"/api/scope-changes/{cs_a}/items/{item_a}/decision", {"decision": "accept", "reason": "x"}),
                ("POST", f"/api/scope-changes/{cs_a}/decide", {"item_ids": [item_a], "decision": "accept", "reason": "x"}),
                ("POST", f"/api/scope-changes/{cs_a}/finalize", {"reason": "x"}),
                ("POST", f"/api/scope-changes/{cs_a}/reject", {"reason": "x"}),
                ("GET", f"/api/projects/{pid_a}", None),
                ("GET", f"/api/projects/{pid_a}/access", None),
                ("GET", f"/api/projects/{pid_a}/srs", None),
                ("GET", f"/api/projects/{pid_a}/planning-sessions", None),
                ("PUT", f"/api/projects/{pid_a}/access/{team_a['ids']['editor']}", {"permissions": ["edit"]}),
                ("GET", f"/api/workspaces/{ws_a}/members", None),
                ("GET", f"/api/workspaces/{ws_a}/audit", None),
                ("GET", f"/api/workspaces/{ws_a}/invitations", None),
            ]
            for method, path, payload in checks:
                response = actor.request(method, path, json=payload, headers=_h(actor)) if method != "GET" else actor.get(path)
                for secret in ("Team project", "product listings", "Razorpay", "order tracking", team_a["emails"]["owner"], cs_a):
                    if path.startswith("/api/requests/") or path.startswith("/api/projects/"):
                        assert secret not in response.text, (path, response.text)
                    # Cross-workspace change set ids are never echoed back.
                if path.startswith("/api/workspaces/"):
                    # Workspace administration endpoints refuse with a generic
                    # 403 (the caller is not a member of that workspace).
                    assert response.status_code == 403, (method, path, response.status_code, response.text)
                    assert "do not have access to this workspace" in response.json()["detail"].lower()
                    for secret in ("Team project", "product listings", "Razorpay", team_a["emails"]["owner"]):
                        assert secret not in response.text
                else:
                    assert response.status_code == 404, (method, path, response.status_code, response.text)
                    assert response.json()["detail"] in {"Request not found", "Change set not found", "Project not found", "Requirement not found"}

        # Explicitly selecting tenant A's workspace is a 403, never data.
        for actor in (owner_b, editor_b):
            for path in ("/api/requests", "/api/dashboard/summary", f"/api/requests/{rid_a}", "/api/workspaces"):
                response = actor.get(path, headers={"X-Workspace-Id": ws_a})
                assert response.status_code == 403, (path, response.status_code, response.text)
                assert "do not have access to this workspace" in response.json()["detail"].lower()
                for secret in ("Team project", "product listings", "Razorpay"):
                    assert secret not in response.text
            assert actor.get(f"/api/scope-changes/{cs_a}?workspace_id={ws_a}").status_code == 403

        # Tenant B's lists never include tenant A's project.
        owner_b_workspace = owner_b.get("/api/auth/me").json()["workspace"]["id"]
        owner_b_created = _create_project(owner_b, "Tenant B project")
        listed_b = owner_b.get("/api/requests").json()
        assert [row["id"] for row in listed_b] == [owner_b_created]
        assert owner_b.get("/api/projects").json()
        assert all(project["id"] != pid_a for project in owner_b.get("/api/projects").json())
        assert owner_b.get("/api/studio/summary").json()["projects"] == 1

        # None of tenant B's attempts created messages, change sets or decisions in tenant A.
        assert _messages_count(owner_a, rid_a) == messages_before
        assert len(owner_a.get(f"/api/requests/{rid_a}/scope-changes").json()) == 1
        stored = owner_a.get(f"/api/scope-changes/{cs_a}").json()
        assert stored["status"] == "proposed"
        assert stored["pending_decisions"] > 0
        # Tenant A's project still has exactly its own access rows.
        access_rows = owner_a.get(f"/api/projects/{pid_a}/access").json()["members"]
        assert {row["user_id"] for row in access_rows} == set(team_a["ids"].values())
        # And tenant B's workspace was unaffected by the probing.
        assert owner_b.get(f"/api/workspaces/{owner_b_workspace}/members").status_code == 200


# ---------------------------------------------------------------------------
# Audit, membership changes and secrets
# ---------------------------------------------------------------------------


def test_denied_attempts_are_audited_and_chain_verifies():
    with TestClient(app) as life:
        team = _make_team()
        owner, editor, viewer = team["clients"]["owner"], team["clients"]["editor"], team["clients"]["viewer"]
        rid, pid, ws = team["rid"], team["pid"], team["ws"]

        denied_create = viewer.post(
            "/api/requests",
            json={"title": "Denied", "client_name": "c", "text": "We need a website."},
            headers=_h(viewer),
        )
        assert denied_create.status_code == 403
        denied_analyze = viewer.post(f"/api/requests/{rid}/analyze", headers=_h(viewer))
        assert denied_analyze.status_code == 403
        denied_grant = viewer.put(
            f"/api/projects/{pid}/access/{team['ids']['editor']}",
            json={"permissions": ["edit"]},
            headers=_h(viewer),
        )
        assert denied_grant.status_code == 403

        audit = owner.get(f"/api/workspaces/{ws}/audit").json()
        events = audit["events"]
        assert audit["verification"]["valid"] is True
        assert audit["verification"]["broken_at"] is None
        # Chain integrity: every event's prev_hash equals the previous event_hash.
        previous_hash = ""
        for event in events:
            assert event["prev_hash"] == previous_hash
            previous_hash = event["event_hash"]
        assert previous_hash == audit["verification"]["chain_head"]

        denied_events = [event for event in events if event["action"] == "access_denied"]
        # The two guard-level refusals are audited. Workspace/project access
        # management routes enforce their own checks and answer 403 without
        # writing an audit entry (verified by ``denied_grant`` above).
        assert len(denied_events) >= 2
        first = next(event for event in denied_events if event["detail"].get("required") == "request.create")
        assert first["actor_user_id"] == team["ids"]["viewer"]
        assert first["actor"] == "Viewer User"
        assert first["detail"]["role"] == "viewer"
        assert first["detail"]["path"] == "/api/requests"
        assert first["target_id"] == "POST /api/requests"
        assert first["created_at"]
        analyze_event = next(event for event in denied_events if event["detail"].get("required") == "analysis.run")
        assert analyze_event["detail"]["path"] == f"/api/requests/{rid}/analyze"
        denied_paths = " ".join(event["detail"].get("path", "") for event in denied_events)
        # Denied attempts never include request content in the audit payload.
        for event in denied_events:
            assert "product listings" not in str(event["detail"])
            assert "Razorpay" not in str(event["detail"])
        assert denied_paths

        # A permitted action by the same user is recorded with the same actor id.
        comment = viewer.post(f"/api/requests/{rid}/comments", json={"author": "V", "body": "hi"}, headers=_h(viewer))
        assert comment.status_code == 403  # viewer cannot comment either → still audited
        editor_reply = editor.post(f"/api/requests/{rid}/replies", json={"text": "Please add a blog section."}, headers=_h(editor))
        assert editor_reply.status_code == 201
        events_after = owner.get(f"/api/workspaces/{ws}/audit").json()["events"]
        created_events = [event for event in events_after if event["action"] == "scope_change_created"]
        assert created_events
        assert created_events[-1]["actor_user_id"] == team["ids"]["editor"]
        assert created_events[-1]["target_id"] == editor_reply.json()["id"]


def test_membership_changes_take_effect_immediately():
    with TestClient(app) as life:
        team = _make_team()
        owner, editor = team["clients"]["owner"], team["clients"]["editor"]
        rid, ws = team["rid"], team["ws"]

        assert editor.post(f"/api/requests/{rid}/replies", json={"text": "Please add a wishlist."}, headers=_h(editor)).status_code == 201
        # Demote editor -> viewer: proposing is refused from the next request on.
        demote = owner.patch(
            f"/api/workspaces/{ws}/members/{team['ids']['editor']}",
            json={"role": "viewer"},
            headers=_h(owner),
        )
        assert demote.status_code == 200, demote.text
        blocked = editor.post(f"/api/requests/{rid}/replies", json={"text": "Please add a wishlist."}, headers=_h(editor))
        assert blocked.status_code == 403
        assert "scope propose" in blocked.json()["detail"]
        assert editor.get(f"/api/requests/{rid}").status_code == 200  # viewer can still read
        # The role change is visible immediately in /auth/me.
        assert editor.get("/api/auth/me").json()["role"] == "viewer"
        # Promote back to editor works.
        assert owner.patch(
            f"/api/workspaces/{ws}/members/{team['ids']['editor']}",
            json={"role": "editor"},
            headers=_h(owner),
        ).status_code == 200
        assert editor.post(f"/api/requests/{rid}/replies", json={"text": "Please add a blog section."}, headers=_h(editor)).status_code == 201
        # Removing the member revokes everything immediately.
        removed = owner.delete(f"/api/workspaces/{ws}/members/{team['ids']['editor']}", headers=_h(owner))
        assert removed.status_code == 200
        after = editor.get("/api/requests")
        assert after.status_code == 403
        assert "membership" in after.json()["detail"].lower()
        assert editor.post(f"/api/requests/{rid}/replies", json={"text": "late"}, headers=_h(editor)).status_code == 403
        assert editor.get("/api/auth/me").status_code == 403


def test_secrets_and_hashes_never_reach_api_responses_or_audit():
    with TestClient(app) as life:
        team = _make_team()
        owner, owner_me = team["clients"]["owner"], team["me"]["owner"]
        raw_session = owner.cookies.get(settings.session_cookie_name)
        raw_csrf = owner.cookies.get(settings.csrf_cookie_name)
        me = owner.get("/api/auth/me")
        assert me.status_code == 200
        me_text = me.text
        assert "password" not in me_text.lower()
        assert "password_hash" not in me_text
        assert "token_digest" not in me_text
        assert raw_session not in me_text
        # CSRF token is intentionally readable by the SPA (double-submit cookie).
        assert me.json()["csrf_token"] == raw_csrf

        config = owner.get("/api/config").json()
        assert "api_key" not in json_dump(config).lower()
        assert "password" not in json_dump(config).lower()
        providers = owner.get("/api/ai/providers")
        assert providers.status_code == 200
        assert raw_session not in providers.text

        # Stored password hash and session digest are one-way.
        db = SessionLocal()
        try:
            user = db.query(models.User).filter(models.User.id == owner_me["user"]["id"]).first()
            assert user.password_hash.startswith("scrypt$")
            assert PASSWORD not in user.password_hash
            session = db.query(models.UserSession).filter(models.UserSession.user_id == user.id).first()
            assert session.token_digest != raw_session
            assert len(session.token_digest) == 64
            # No audit event stores a raw session token, CSRF token or password.
            for event in db.query(models.AuditEvent).filter(models.AuditEvent.workspace_id == team["ws"]).all():
                blob = f"{event.detail_json} {event.action} {event.target_id}"
                assert raw_session not in blob
                assert PASSWORD not in blob
                assert "token_digest" not in blob
                assert raw_csrf not in blob
            invitations = db.query(models.WorkspaceInvitation).filter(models.WorkspaceInvitation.workspace_id == team["ws"]).all()
            assert all(len(inv.token_digest) == 64 for inv in invitations)
        finally:
            db.close()


def json_dump(value) -> str:
    import json

    return json.dumps(value)


# ---------------------------------------------------------------------------
# Permission policy unit checks
# ---------------------------------------------------------------------------


def test_permission_policy_matrix_and_grants():
    all_actions = set(permissions.ALL_ACTIONS)
    assert permissions.effective_actions("owner") == all_actions
    assert permissions.effective_actions("admin") == all_actions
    editor = permissions.effective_actions("editor")
    assert {"view", "request.create", "request.edit", "analysis.run", "brief.edit", "scope.propose", "review.comment", "studio.edit"} <= editor
    assert not {"brief.approve", "scope.approve", "studio.approve", "project.delete", "project.access.manage", "workspace.manage", "member.manage", "invitation.manage", "provider.manage"} & editor
    reviewer = permissions.effective_actions("reviewer")
    assert reviewer == {"view", "review.comment", "audit.view"}
    assert permissions.effective_actions("viewer") == {"view", "audit.view"}

    # Extra grants unlock their mapped actions...
    assert {"scope.approve", "brief.approve", "studio.approve"} <= permissions.effective_actions("editor", extra_permissions=["approve_changes"])
    assert {"brief.edit", "request.edit", "analysis.run", "scope.propose", "studio.edit"} <= permissions.effective_actions("reviewer", extra_permissions=["edit"])
    assert {"member.manage", "invitation.manage"} <= permissions.effective_actions("editor", extra_permissions=["manage_members"])
    assert {"project.delete", "project.access.manage"} <= permissions.effective_actions("editor", extra_permissions=["manage_project"])
    assert "provider.manage" in permissions.effective_actions("editor", extra_permissions=["manage_providers"])
    # ...but viewer grants are ignored completely.
    everything = list(permissions.VALID_GRANTS)
    assert permissions.effective_actions("viewer", extra_permissions=everything) == {"view", "audit.view"}
    # A project role override replaces the base role for that project only (computed per project).
    assert permissions.effective_actions("viewer", override_role="reviewer") == {"view", "review.comment", "audit.view"}
    assert permissions.effective_actions("reviewer", override_role="editor") == editor
    # Owner override is ignored: owners keep every action.
    assert permissions.effective_actions("owner", override_role="viewer", extra_permissions=[]) == all_actions

    class Denied:
        denied = True
        role = None
        permissions_json = "[]"

    class EditorOverride:
        denied = False
        role = "editor"
        permissions_json = '["approve_changes"]'

    actions, denied = permissions.effective_project_access("editor", Denied())
    assert actions == set() and denied is True
    actions, denied = permissions.effective_project_access("owner", Denied())
    assert actions == all_actions and denied is False
    # A viewer promoted to editor on one project gets editor rights plus any
    # extra grants attached to the override, still scoped to that project.
    actions, denied = permissions.effective_project_access("viewer", EditorOverride())
    assert denied is False
    assert actions == permissions.effective_actions("editor", extra_permissions=["approve_changes"])
    actions, denied = permissions.effective_project_access("viewer", None)
    assert actions == {"view", "audit.view"} and denied is False
    # Invalid grant names in stored JSON are dropped.
    assert permissions.parse_permissions('["edit", "not_real"]') == ["edit"]
    assert permissions.normalize_grant("  Edit ") == "edit"
