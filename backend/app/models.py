from datetime import datetime, timezone

from sqlalchemy import Boolean, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Request(Base):
    __tablename__ = "requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(300), default="Untitled request")
    client_name: Mapped[str] = mapped_column(String(120), default="")
    original_text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="draft")
    analysis_state: Mapped[str] = mapped_column(String(20), default="pending")
    model_name: Mapped[str] = mapped_column(String(80), default="")
    model_version: Mapped[str] = mapped_column(String(40), default="")
    prompt_version: Mapped[str] = mapped_column(String(20), default="")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)
    # Round 3: every request belongs to a workspace and records its creator.
    workspace_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # User-confirmed domain override (empty = use detected domain).
    domain_override: Mapped[str] = mapped_column(String(60), default="")
    domain_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)

    segments: Mapped[list["Segment"]] = relationship(back_populates="request", cascade="all, delete-orphan")
    requirements: Mapped[list["Requirement"]] = relationship(back_populates="request", cascade="all, delete-orphan")
    analyses: Mapped[list["Analysis"]] = relationship(back_populates="request", cascade="all, delete-orphan")
    findings: Mapped[list["Finding"]] = relationship(back_populates="request", cascade="all, delete-orphan")
    dependencies: Mapped[list["Dependency"]] = relationship(back_populates="request", cascade="all, delete-orphan")
    briefs: Mapped[list["Brief"]] = relationship(back_populates="request", cascade="all, delete-orphan")
    comments: Mapped[list["Comment"]] = relationship(back_populates="request", cascade="all, delete-orphan")
    audits: Mapped[list["Audit"]] = relationship(back_populates="request", cascade="all, delete-orphan")
    feedback: Mapped[list["Feedback"]] = relationship(back_populates="request", cascade="all, delete-orphan")
    proposed_changes: Mapped[list["ProposedChange"]] = relationship(back_populates="request", cascade="all, delete-orphan")
    usage_records: Mapped[list["UsageRecord"]] = relationship(back_populates="request", cascade="all, delete-orphan")


class Segment(Base):
    __tablename__ = "segments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id", ondelete="CASCADE"))
    index: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text, default="")
    start_char: Mapped[int] = mapped_column(Integer, default=0)
    end_char: Mapped[int] = mapped_column(Integer, default=0)

    request: Mapped[Request] = relationship(back_populates="segments")


class Requirement(Base):
    __tablename__ = "requirements"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id", ondelete="CASCADE"))
    segment_id: Mapped[str] = mapped_column(String(36), default="")
    statement: Mapped[str] = mapped_column(Text, default="")
    type: Mapped[str] = mapped_column(String(40), default="feature")
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_char: Mapped[int] = mapped_column(Integer, default=-1)
    end_char: Mapped[int] = mapped_column(Integer, default=-1)
    quote_found: Mapped[bool] = mapped_column(Boolean, default=False)
    semantic_support: Mapped[str] = mapped_column(String(20), default="supported")
    status: Mapped[str] = mapped_column(String(20), default="unclear")
    conflict_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence_status: Mapped[str] = mapped_column(String(30), default="needs_confirmation")
    reason: Mapped[str] = mapped_column(Text, default="")
    llm_confidence: Mapped[float] = mapped_column(Float, default=0.0)

    request: Mapped[Request] = relationship(back_populates="requirements")


class Analysis(Base):
    __tablename__ = "analyses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id", ondelete="CASCADE"))
    engine: Mapped[str] = mapped_column(String(40), default="deterministic")
    status: Mapped[str] = mapped_column(String(32), default="complete")
    result_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)

    request: Mapped[Request] = relationship(back_populates="analyses")
    findings: Mapped[list["Finding"]] = relationship(back_populates="analysis", cascade="all, delete-orphan")
    questions: Mapped[list["Question"]] = relationship(back_populates="analysis", cascade="all, delete-orphan")
    proposed_changes: Mapped[list["ProposedChange"]] = relationship(back_populates="analysis", cascade="all, delete-orphan")


class Finding(Base):
    __tablename__ = "findings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id", ondelete="CASCADE"))
    analysis_id: Mapped[str] = mapped_column(ForeignKey("analyses.id", ondelete="CASCADE"))
    requirement_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    type: Mapped[str] = mapped_column(String(40))
    dimension: Mapped[str] = mapped_column(String(40), default="ambiguity")
    issue: Mapped[str] = mapped_column(Text, default="")
    why_it_matters: Mapped[str] = mapped_column(Text, default="")
    what_could_go_wrong: Mapped[str] = mapped_column(Text, default="")
    clarification_question: Mapped[str] = mapped_column(Text, default="")
    trigger_text: Mapped[str] = mapped_column(String(200), default="")
    start_char: Mapped[int] = mapped_column(Integer, default=-1)
    end_char: Mapped[int] = mapped_column(Integer, default=-1)
    severity: Mapped[str] = mapped_column(String(20), default="medium")
    evidence_json: Mapped[str] = mapped_column(Text, default="[]")

    request: Mapped[Request] = relationship(back_populates="findings")
    analysis: Mapped[Analysis] = relationship(back_populates="findings")


class Question(Base):
    __tablename__ = "questions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    analysis_id: Mapped[str] = mapped_column(ForeignKey("analyses.id", ondelete="CASCADE"))
    finding_id: Mapped[str] = mapped_column(String(36), default="")
    text: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(20), default="planning")
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    answer: Mapped[str] = mapped_column(Text, default="")
    evidence_json: Mapped[str] = mapped_column(Text, default="[]")

    analysis: Mapped[Analysis] = relationship(back_populates="questions")


class Dependency(Base):
    __tablename__ = "dependencies"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id", ondelete="CASCADE"))
    from_requirement: Mapped[str] = mapped_column(Text, default="")
    to_decision: Mapped[str] = mapped_column(Text, default="")
    explanation: Mapped[str] = mapped_column(Text, default="")

    request: Mapped[Request] = relationship(back_populates="dependencies")


class Brief(Base):
    __tablename__ = "briefs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id", ondelete="CASCADE"))
    analysis_id: Mapped[str] = mapped_column(ForeignKey("analyses.id", ondelete="CASCADE"), default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    sections_json: Mapped[str] = mapped_column(Text, default="{}")
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)
    # Round 3: immutable approval metadata + lineage for scope-change versions.
    workspace_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    approved_by: Mapped[str] = mapped_column(String(160), default="")
    approved_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    approved_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    parent_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(30), default="analysis")
    change_set_id: Mapped[str | None] = mapped_column(String(36), nullable=True)

    request: Mapped[Request] = relationship(back_populates="briefs")


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id", ondelete="CASCADE"))
    author: Mapped[str] = mapped_column(String(80), default="You")
    body: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)

    request: Mapped[Request] = relationship(back_populates="comments")


class Feedback(Base):
    __tablename__ = "feedback"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id", ondelete="CASCADE"))
    target_id: Mapped[str] = mapped_column(String(60), default="")
    category: Mapped[str] = mapped_column(String(60))
    note: Mapped[str] = mapped_column(Text, default="")
    correction: Mapped[str] = mapped_column(Text, default="")
    original_output_json: Mapped[str] = mapped_column(Text, default="{}")
    model_name: Mapped[str] = mapped_column(String(80), default="")
    prompt_version: Mapped[str] = mapped_column(String(20), default="")
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[str] = mapped_column(String(40), default=_now)

    request: Mapped[Request] = relationship(back_populates="feedback")


class ProposedChange(Base):
    """A change request recorded as a proposal, never applied automatically."""

    __tablename__ = "proposed_changes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id", ondelete="CASCADE"))
    analysis_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("analyses.id", ondelete="SET NULL"), nullable=True
    )
    source_text: Mapped[str] = mapped_column(Text, default="")
    normalized_text: Mapped[str] = mapped_column(Text, default="")
    intent: Mapped[str] = mapped_column(String(30), default="modification")
    status: Mapped[str] = mapped_column(String(20), default="proposed")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    signals_json: Mapped[str] = mapped_column(Text, default="[]")
    review_note: Mapped[str] = mapped_column(Text, default="")
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    reviewed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)

    request: Mapped[Request] = relationship(back_populates="proposed_changes")
    analysis: Mapped[Analysis | None] = relationship(back_populates="proposed_changes")


class UsageRecord(Base):
    """One actual LLM call attempt. Never stores client text or secrets."""

    __tablename__ = "usage_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("requests.id", ondelete="SET NULL"), nullable=True
    )
    analysis_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("analyses.id", ondelete="SET NULL"), nullable=True
    )
    stage: Mapped[str] = mapped_column(String(60), default="")
    provider: Mapped[str] = mapped_column(String(40), default="")
    model: Mapped[str] = mapped_column(String(120), default="")
    model_version: Mapped[str] = mapped_column(String(40), default="")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(30), default="ok")
    error_type: Mapped[str] = mapped_column(String(80), default="")
    cost_estimate: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="")
    cost_source: Mapped[str] = mapped_column(String(160), default="")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)

    request: Mapped[Request | None] = relationship(back_populates="usage_records")


class Audit(Base):
    __tablename__ = "audits"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(60))
    actor: Mapped[str] = mapped_column(String(80), default="You")
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)

    request: Mapped[Request] = relationship(back_populates="audits")


# ---------------------------------------------------------------------------
# Master integration entities.  These are additive tables; existing Request
# tables and routes remain the requirement-analysis core.
# ---------------------------------------------------------------------------


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("requests.id", ondelete="CASCADE"), nullable=True, unique=True
    )
    name: Mapped[str] = mapped_column(String(300), default="Untitled project")
    slug: Mapped[str] = mapped_column(String(160), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    project_type: Mapped[str] = mapped_column(String(120), default="software")
    lifecycle_status: Mapped[str] = mapped_column(String(40), default="requirements")
    workspace_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)


class PlanningSession(Base):
    __tablename__ = "planning_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    baseline_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="active")
    plan_version: Mapped[int] = mapped_column(Integer, default=0)
    plan_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)


class PlanMessage(Base):
    __tablename__ = "plan_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("planning_sessions.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(20), default="assistant")
    kind: Mapped[str] = mapped_column(String(30), default="message")
    content: Mapped[str] = mapped_column(Text, default="")
    question_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=_now)


class PlanAnswer(Base):
    __tablename__ = "plan_answers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("planning_sessions.id", ondelete="CASCADE"))
    question_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    question: Mapped[str] = mapped_column(Text, default="")
    answer: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(30), default="user")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)


class ProjectBaseline(Base):
    __tablename__ = "project_baselines"
    __table_args__ = (UniqueConstraint("project_id", "version", name="uq_baseline_project_version"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    approval_state: Mapped[str] = mapped_column(String(30), default="approved")
    approved_by: Mapped[str] = mapped_column(String(120), default="project owner")
    approved_at: Mapped[str] = mapped_column(String(40), default=_now)
    created_at: Mapped[str] = mapped_column(String(40), default=_now)


class SrsDocument(Base):
    __tablename__ = "srs_documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    baseline_id: Mapped[str] = mapped_column(ForeignKey("project_baselines.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(30), default="draft")
    content_json: Mapped[str] = mapped_column(Text, default="{}")
    provider: Mapped[str] = mapped_column(String(60), default="deterministic")
    model: Mapped[str] = mapped_column(String(120), default="deterministic-v1")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)
    approved_at: Mapped[str | None] = mapped_column(String(40), nullable=True)


class PromptGroup(Base):
    __tablename__ = "prompt_groups"
    __table_args__ = (UniqueConstraint("project_id", "group_number", "version", name="uq_prompt_group_version"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    srs_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    group_number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200), default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(30), default="draft")
    content_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)
    approved_at: Mapped[str | None] = mapped_column(String(40), nullable=True)


class BuildJob(Base):
    __tablename__ = "build_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    baseline_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    srs_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    prompt_group_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(30), default="QUEUED")
    phase: Mapped[str] = mapped_column(String(40), default="QUEUED")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    plan_json: Mapped[str] = mapped_column(Text, default="{}")
    approved_plan: Mapped[bool] = mapped_column(Boolean, default=False)
    current_file: Mapped[str] = mapped_column(String(300), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    provider: Mapped[str] = mapped_column(String(60), default="deterministic")
    model: Mapped[str] = mapped_column(String(120), default="deterministic-v1")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)
    started_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    finished_at: Mapped[str | None] = mapped_column(String(40), nullable=True)


class BuildEvent(Base):
    __tablename__ = "build_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("build_jobs.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer, default=1)
    phase: Mapped[str] = mapped_column(String(40), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    file_ref: Mapped[str] = mapped_column(String(300), default="")
    meta_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)


class GeneratedFile(Base):
    __tablename__ = "generated_files"
    __table_args__ = (UniqueConstraint("project_id", "path", name="uq_generated_file_path"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    job_id: Mapped[str] = mapped_column(String(36), default="")
    path: Mapped[str] = mapped_column(String(400), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    language: Mapped[str] = mapped_column(String(40), default="text")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)


class FileVersion(Base):
    __tablename__ = "file_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    file_id: Mapped[str] = mapped_column(ForeignKey("generated_files.id", ondelete="CASCADE"))
    project_id: Mapped[str] = mapped_column(String(36), default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    content: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(40), default="generated")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)


class TestRun(Base):
    __tablename__ = "test_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    build_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="RUNNING")
    total: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    results_json: Mapped[str] = mapped_column(Text, default="{}")
    traceability_json: Mapped[str] = mapped_column(Text, default="[]")
    started_at: Mapped[str] = mapped_column(String(40), default=_now)
    finished_at: Mapped[str | None] = mapped_column(String(40), nullable=True)


class Deployment(Base):
    __tablename__ = "deployments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    build_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="BLOCKED")
    target: Mapped[str] = mapped_column(String(300), default="")
    approved_by: Mapped[str] = mapped_column(String(120), default="")
    approval_text: Mapped[str] = mapped_column(Text, default="")
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)


class ProviderCredential(Base):
    __tablename__ = "provider_credentials"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    provider: Mapped[str] = mapped_column(String(40), unique=True)
    encrypted_key: Mapped[str] = mapped_column(Text, default="")
    key_last4: Mapped[str] = mapped_column(String(8), default="")
    configured: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)


class PreviewSession(Base):
    __tablename__ = "preview_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    build_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="stopped")
    port: Mapped[int] = mapped_column(Integer, default=0)
    pid: Mapped[int] = mapped_column(Integer, default=0)
    url: Mapped[str] = mapped_column(String(300), default="")
    logs: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    stopped_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_health: Mapped[str] = mapped_column(String(40), default="")


# ---------------------------------------------------------------------------
# Round 3: identity, secure collaborative workspaces, scope change governance
# and tamper-evident audit events. Additive tables; Round 2 rows are preserved.
# ---------------------------------------------------------------------------


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160), default="")
    password_hash: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | disabled
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)
    last_login_at: Mapped[str | None] = mapped_column(String(40), nullable=True)


class UserSession(Base):
    """Server-managed session. Only the SHA-256 digest of the cookie token is stored."""

    __tablename__ = "user_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_digest: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    csrf_token: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    expires_at: Mapped[str] = mapped_column(String(40), index=True)
    last_seen_at: Mapped[str] = mapped_column(String(40), default=_now)
    revoked_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ip_address: Mapped[str] = mapped_column(String(80), default="")
    user_agent: Mapped[str] = mapped_column(String(300), default="")


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), default="Workspace")
    slug: Mapped[str] = mapped_column(String(160), default="")
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    settings_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)


class WorkspaceMembership(Base):
    __tablename__ = "workspace_memberships"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id", name="uq_membership_workspace_user"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # owner | admin | editor | reviewer | viewer
    role: Mapped[str] = mapped_column(String(20), default="viewer")
    status: Mapped[str] = mapped_column(String(20), default="active")
    invited_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    invited_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    accepted_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)


class WorkspaceInvitation(Base):
    """Single-use, expiring invitation. Only the SHA-256 digest of the token is stored."""

    __tablename__ = "workspace_invitations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    role: Mapped[str] = mapped_column(String(20), default="viewer")
    token_digest: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    invited_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    expires_at: Mapped[str] = mapped_column(String(40))
    accepted_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    accepted_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    revoked_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | accepted | revoked | expired
    created_at: Mapped[str] = mapped_column(String(40), default=_now)


class ProjectAccess(Base):
    """Optional project-level override of a workspace member's role/permissions."""

    __tablename__ = "project_access"
    __table_args__ = (UniqueConstraint("project_id", "user_id", name="uq_project_access_project_user"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # Optional role override within this project (never "owner").
    role: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Extra granted permissions for this project, e.g. ["approve_changes", "edit"].
    permissions_json: Mapped[str] = mapped_column(Text, default="[]")
    # True blocks this member from the project entirely (owner can never be blocked).
    denied: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)


class SourceMessage(Base):
    """Immutable client message. The initial request and every later reply are stored here."""

    __tablename__ = "source_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    project_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    request_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    sequence: Mapped[int] = mapped_column(Integer, default=1)
    kind: Mapped[str] = mapped_column(String(30), default="initial_request")  # initial_request | client_reply
    body: Mapped[str] = mapped_column(Text, default="")
    author_label: Mapped[str] = mapped_column(String(120), default="Client")
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=_now)


class ScopeChangeSet(Base):
    """A proposal comparing one new client reply with the last approved baseline."""

    __tablename__ = "scope_change_sets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    request_id: Mapped[str] = mapped_column(String(36), index=True)
    source_reply_id: Mapped[str] = mapped_column(ForeignKey("source_messages.id", ondelete="RESTRICT"))
    baseline_brief_id: Mapped[str] = mapped_column(String(36), default="")
    baseline_version: Mapped[int] = mapped_column(Integer, default=0)
    baseline_snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    # proposed | reviewing | approved | rejected | superseded
    status: Mapped[str] = mapped_column(String(20), default="proposed")
    summary_json: Mapped[str] = mapped_column(Text, default="{}")
    analysis_json: Mapped[str] = mapped_column(Text, default="{}")
    engine: Mapped[str] = mapped_column(String(80), default="deterministic")
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    updated_at: Mapped[str] = mapped_column(String(40), default=_now)
    decided_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decided_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    decision_reason: Mapped[str] = mapped_column(Text, default="")
    result_brief_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    result_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parent_version: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ScopeChangeItem(Base):
    """One classified difference between the approved baseline and the new reply."""

    __tablename__ = "scope_change_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), index=True)
    change_set_id: Mapped[str] = mapped_column(ForeignKey("scope_change_sets.id", ondelete="CASCADE"), index=True)
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    # added | removed | modified | unchanged | resolved | still_unresolved | conflict
    category: Mapped[str] = mapped_column(String(24), default="added")
    area: Mapped[str] = mapped_column(String(40), default="scope")  # scope | decision
    baseline_requirement_id: Mapped[str] = mapped_column(String(40), default="")
    baseline_statement: Mapped[str] = mapped_column(Text, default="")
    baseline_status: Mapped[str] = mapped_column(String(20), default="")
    baseline_type: Mapped[str] = mapped_column(String(40), default="")
    baseline_quote: Mapped[str] = mapped_column(Text, default="")
    baseline_start_char: Mapped[int] = mapped_column(Integer, default=-1)
    baseline_end_char: Mapped[int] = mapped_column(Integer, default=-1)
    proposed_statement: Mapped[str] = mapped_column(Text, default="")
    proposed_type: Mapped[str] = mapped_column(String(40), default="")
    proposed_status: Mapped[str] = mapped_column(String(20), default="")
    proposed_quote: Mapped[str] = mapped_column(Text, default="")
    proposed_start_char: Mapped[int] = mapped_column(Integer, default=-1)
    proposed_end_char: Mapped[int] = mapped_column(Integer, default=-1)
    rationale: Mapped[str] = mapped_column(Text, default="")
    impact_json: Mapped[str] = mapped_column(Text, default="{}")
    evidence_json: Mapped[str] = mapped_column(Text, default="[]")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    decision: Mapped[str] = mapped_column(String(20), default="pending")  # pending | accepted | rejected | not_required
    decided_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decided_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    decision_reason: Mapped[str] = mapped_column(Text, default="")
    resulting_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    baseline_json: Mapped[str] = mapped_column(Text, default="{}")
    proposed_json: Mapped[str] = mapped_column(Text, default="{}")


class ScopeChangeDecision(Base):
    """Immutable decision log for scope change items."""

    __tablename__ = "scope_change_decisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), index=True)
    project_id: Mapped[str] = mapped_column(String(36), index=True)
    change_set_id: Mapped[str] = mapped_column(String(36), index=True)
    item_id: Mapped[str] = mapped_column(String(36), index=True)
    reviewer_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reviewer_label: Mapped[str] = mapped_column(String(160), default="")
    decision: Mapped[str] = mapped_column(String(20), default="accepted")
    reason: Mapped[str] = mapped_column(Text, default="")
    resulting_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), default=_now)


class AuditEvent(Base):
    """Hash-chained audit event: actor, workspace, project, action, target, timestamp."""

    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36), index=True)
    project_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    actor_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    actor_label: Mapped[str] = mapped_column(String(160), default="system")
    action: Mapped[str] = mapped_column(String(80))
    target_type: Mapped[str] = mapped_column(String(60), default="")
    target_id: Mapped[str] = mapped_column(String(80), default="")
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[str] = mapped_column(String(40), default=_now)
    prev_hash: Mapped[str] = mapped_column(String(64), default="")
    event_hash: Mapped[str] = mapped_column(String(64), default="")
