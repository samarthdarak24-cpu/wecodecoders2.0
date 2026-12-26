"""Role and permission policy for workspaces and projects.

The policy is explicit and table-driven so it can be tested and explained:

    Role      View  Create/Edit  Review/Comment  Approve scope change  Manage workspace/members
    owner      Yes       Yes           Yes              Yes                    Yes
    admin      Yes       Yes           Yes              Yes (assigned)         Yes (assigned)
    editor     Yes       Yes           Yes              No (grantable)          No
    reviewer   Yes       No            Yes              Grantable only          No
    viewer     Yes       No            No               No                     No

Extra grants (``approve_changes``, ``edit``, ``manage_members``,
``manage_project``, ``manage_providers``) and an optional role override live in
``project_access`` and apply to one project. A denied row blocks that member
from the project (workspace owners can never be blocked). The viewer role is
strictly read-only: extra grants are ignored for viewers.
"""

from __future__ import annotations

import json
from typing import Any

ROLES: tuple[str, ...] = ("owner", "admin", "editor", "reviewer", "viewer")
ASSIGNABLE_ROLES: tuple[str, ...] = ("admin", "editor", "reviewer", "viewer")
ROLE_LABELS: dict[str, str] = {
    "owner": "Owner",
    "admin": "Admin",
    "editor": "Editor",
    "reviewer": "Reviewer",
    "viewer": "Viewer",
}

ALL_ACTIONS: tuple[str, ...] = (
    "view",
    "request.create",
    "request.edit",
    "analysis.run",
    "brief.edit",
    "brief.approve",
    "scope.propose",
    "scope.approve",
    "review.comment",
    "project.delete",
    "project.access.manage",
    "studio.edit",
    "studio.approve",
    "workspace.manage",
    "member.manage",
    "invitation.manage",
    "provider.manage",
    "audit.view",
)

# Base actions granted by workspace role (before project overrides/grants).
ROLE_ACTIONS: dict[str, frozenset[str]] = {
    "owner": frozenset(ALL_ACTIONS),
    "admin": frozenset(
        {
            "view",
            "request.create",
            "request.edit",
            "analysis.run",
            "brief.edit",
            "brief.approve",
            "scope.propose",
            "scope.approve",
            "review.comment",
            "project.delete",
            "project.access.manage",
            "studio.edit",
            "studio.approve",
            "workspace.manage",
            "member.manage",
            "invitation.manage",
            "provider.manage",
            "audit.view",
        }
    ),
    "editor": frozenset(
        {
            "view",
            "request.create",
            "request.edit",
            "analysis.run",
            "brief.edit",
            "scope.propose",
            "review.comment",
            "studio.edit",
            "audit.view",
        }
    ),
    "reviewer": frozenset({"view", "review.comment", "audit.view"}),
    "viewer": frozenset({"view", "audit.view"}),
}

# Project-level extra grants -> additional actions they unlock.
GRANT_ACTIONS: dict[str, frozenset[str]] = {
    "approve_changes": frozenset({"scope.approve", "brief.approve", "studio.approve"}),
    "edit": frozenset({"brief.edit", "request.edit", "analysis.run", "scope.propose", "studio.edit"}),
    "manage_members": frozenset({"member.manage", "invitation.manage"}),
    "manage_project": frozenset({"project.delete", "project.access.manage"}),
    "manage_providers": frozenset({"provider.manage"}),
}
VALID_GRANTS: tuple[str, ...] = tuple(GRANT_ACTIONS)


def normalize_grant(value: str) -> str:
    return (value or "").strip().lower()


def parse_permissions(raw: str | None) -> list[str]:
    try:
        values = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(values, list):
        return []
    return [normalize_grant(str(v)) for v in values if normalize_grant(str(v)) in GRANT_ACTIONS]


def effective_actions(
    base_role: str,
    *,
    override_role: str | None = None,
    extra_permissions: list[str] | None = None,
) -> set[str]:
    """Return the effective action set for a member on one project."""
    if base_role == "owner":
        return set(ALL_ACTIONS)
    role = override_role if override_role in ROLES and override_role != "owner" else base_role
    if role not in ROLE_ACTIONS:
        role = "viewer"
    actions = set(ROLE_ACTIONS[role])
    # Viewers are strictly read-only, regardless of project grants.
    if role != "viewer":
        for grant in extra_permissions or []:
            actions |= set(GRANT_ACTIONS.get(normalize_grant(grant), frozenset()))
    return actions


def effective_project_access(
    membership_role: str,
    override: Any | None,
) -> tuple[set[str], bool]:
    """Return (effective actions, denied) for a workspace member on one project.

    ``override`` is a ProjectAccess row or None.
    """
    if membership_role == "owner":
        return set(ALL_ACTIONS), False
    if override is None:
        return effective_actions(membership_role), False
    if bool(getattr(override, "denied", False)):
        return set(), True
    actions = effective_actions(
        membership_role,
        override_role=getattr(override, "role", None),
        extra_permissions=parse_permissions(getattr(override, "permissions_json", "[]")),
    )
    return actions, False


def role_rank(role: str) -> int:
    order = {"viewer": 1, "reviewer": 2, "editor": 3, "admin": 4, "owner": 5}
    return order.get(role, 0)


def can_manage_role(actor_role: str, target_role: str) -> bool:
    """Actor may assign/manage a role only if it is strictly below their own."""
    if actor_role == "owner":
        return target_role in ASSIGNABLE_ROLES
    if actor_role == "admin":
        return target_role in {"editor", "reviewer", "viewer"} or target_role == "admin"
    return False
