"""Pydantic request models for Round 3 identity, workspace and scope routes."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class RegisterIn(BaseModel):
    email: str
    password: str
    name: str = ""
    invite_token: str | None = None


class LoginIn(BaseModel):
    email: str
    password: str


class WorkspaceCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class WorkspaceUpdateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class InvitationCreateIn(BaseModel):
    email: str
    role: str = "editor"


class MemberRoleUpdateIn(BaseModel):
    role: str


class ProjectAccessIn(BaseModel):
    role: str | None = None
    permissions: list[str] = Field(default_factory=list)
    denied: bool = False


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    author_label: str = "Client"


class ChangeItemDecisionIn(BaseModel):
    decision: str
    reason: str = ""


class BulkDecisionIn(BaseModel):
    item_ids: list[str] = Field(default_factory=list)
    decision: str
    reason: str = ""


class FinalizeIn(BaseModel):
    reason: str = ""


class RejectChangeSetIn(BaseModel):
    reason: str = ""


class ProjectProfileIn(BaseModel):
    domain_override: str = ""
    domain_confirmed: bool = True
    reanalyze: bool = False


class AnalyzePreviewIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    title: str = "Preview"
    client_name: str = ""


class ScopeChangePayload(BaseModel):
    model_config = {"extra": "allow"}
