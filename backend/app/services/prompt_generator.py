"""Seven project-specific master development prompt groups with versioning."""

from __future__ import annotations

import io
import json
import re
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app import models
from app.services import project_service as ps

GROUP_TITLES = [
    (1, "Project Planning & Requirements"),
    (2, "UI/UX Design & Design System"),
    (3, "System Architecture & Database"),
    (4, "Frontend Development"),
    (5, "Backend Development"),
    (6, "Integration, Security & Testing"),
    (7, "Deployment & Production"),
]

GROUP_ROLES = {
    1: "Senior product analyst and delivery lead",
    2: "Senior product designer and design-systems engineer",
    3: "Principal software architect and database designer",
    4: "Senior frontend engineer",
    5: "Senior backend engineer",
    6: "QA automation and application-security engineer",
    7: "DevOps and production-readiness engineer",
}

GROUP_OBJECTIVES = {
    1: "Turn the approved baseline and SRS into an executable delivery plan with explicit scope, roles, journeys, acceptance criteria and open decisions.",
    2: "Define the complete UI/UX system, page inventory, responsive behavior, accessibility and interaction states for the confirmed features.",
    3: "Define the system architecture, data model, API contracts, folder structure, environment configuration and architecture decisions.",
    4: "Implement the user-facing application pages, routing, state management, forms, validation, API integration and accessible states.",
    5: "Implement the backend services, persistence, authorization, validation, error handling and automated tests for the confirmed APIs.",
    6: "Integrate frontend and backend, run security and regression checks, and produce requirement-to-test evidence without fabricating results.",
    7: "Prepare production build, configuration, CI/CD, monitoring, backup, rollback and deployment documentation with explicit approval gates.",
}


def _now() -> str:
    return ps.now()


def _text(value: Any) -> str:
    return str(value or "").strip()


def _load_srs(srs: models.SrsDocument) -> dict[str, Any]:
    try:
        return json.loads(srs.content_json or "{}")
    except ValueError:
        return {}


_SOURCE_SECTION_IDS = ("2.5", "2.7", "4", "Appendix C")
_EXCLUSION_PREFIX = re.compile(
    r"^\s*(?:out\s+of\s+scope|not\s+in\s+scope|excluded|exclusion)\b",
    re.IGNORECASE,
)


def _str_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [text for text in (_text(item) for item in value) if text]
    return []


def _fr_statement(fr: dict[str, Any]) -> str:
    for key in ("statement", "feature", "title", "description", "expected_behavior"):
        value = _text(fr.get(key))
        if value:
            return value
    return ""


def _is_confirmed_fr(fr: dict[str, Any]) -> bool:
    return _text(fr.get("status")).upper() == "CONFIRMED"


def _is_exclusion_fr(fr: dict[str, Any], statement: str) -> bool:
    if fr.get("exclusion") is True:
        return True
    if _text(fr.get("scope")).lower() in {"out_of_scope", "out-of-scope", "excluded"}:
        return True
    return bool(_EXCLUSION_PREFIX.match(statement or ""))


def _evidence_quotes(evidence: Any) -> list[str]:
    quotes: list[str] = []
    for item in evidence if isinstance(evidence, (list, tuple)) else []:
        quote = _text(item.get("quote")) if isinstance(item, dict) else _text(item)
        if quote and quote not in quotes:
            quotes.append(quote)
    return quotes


def _fr_traceability(fr: dict[str, Any], trace_row: dict[str, Any] | None = None) -> dict[str, Any]:
    row = trace_row or {}
    source_ids = _str_list(fr.get("source_requirement_ids")) or _str_list(row.get("source_requirement_ids"))
    quotes = _evidence_quotes(fr.get("evidence")) or _evidence_quotes(row.get("evidence"))
    return {
        "requirement_id": _text(fr.get("id")) or "FR-UNIDENTIFIED",
        "statement": _fr_statement(fr),
        "source_requirement_ids": source_ids,
        "evidence_quotes": quotes,
        "acceptance_criteria": _text(fr.get("acceptance_criteria")),
        "srs_section": _text(fr.get("section")),
    }


def _section_items(content: dict[str, Any], section_id: str) -> list[dict[str, str]]:
    for section in content.get("sections") or []:
        if not isinstance(section, dict) or str(section.get("id")) != section_id:
            continue
        items: list[dict[str, str]] = []
        for block in section.get("blocks") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "list":
                for item in block.get("items") or []:
                    if isinstance(item, dict):
                        text = _text(item.get("text"))
                        status = _text(item.get("status"))
                    else:
                        text, status = _text(item), ""
                    if text:
                        items.append({"text": text, "status": status})
            elif block.get("type") == "paragraph":
                text = _text(block.get("text"))
                if text:
                    items.append({"text": text, "status": _text(block.get("status"))})
        return items
    return []


def _project_context(project: models.Project, srs: models.SrsDocument, content: dict[str, Any]) -> dict[str, Any]:
    meta = content.get("meta") or {}
    frs = [fr for fr in (content.get("functional_requirements") or []) if isinstance(fr, dict)]
    tbd_list = content.get("tbd_list") or []
    sections = content.get("sections") or []
    trace_by_id = {
        str(row.get("srs_requirement_id")): row
        for row in (content.get("traceability") or [])
        if isinstance(row, dict) and row.get("srs_requirement_id")
    }

    confirmed: list[dict[str, Any]] = []
    unconfirmed: list[dict[str, Any]] = []
    out_of_scope: list[dict[str, Any]] = []
    traceability: list[dict[str, Any]] = []
    for fr in frs:
        statement = _fr_statement(fr)
        fr_id = _text(fr.get("id"))
        if not statement and not fr_id:
            continue
        status = _text(fr.get("status")) or "UNKNOWN"
        entry = {"id": fr_id or "FR-UNIDENTIFIED", "statement": statement or "Statement not recorded in SRS", "status": status}
        if _is_exclusion_fr(fr, statement):
            out_of_scope.append(entry)
        elif _is_confirmed_fr(fr):
            confirmed.append(fr)
            traceability.append(_fr_traceability(fr, trace_by_id.get(fr_id)))
        else:
            unconfirmed.append(entry)

    # Explicit exclusions live in the SRS ``exclusions`` list (never in the
    # confirmed FR list), so read them from there for the prompt scope section.
    seen_out_of_scope = {
        _text(item.get("statement")).lower()
        for item in out_of_scope
        if isinstance(item, dict) and _text(item.get("statement"))
    }
    for idx, exc in enumerate(content.get("exclusions") or [], 1):
        if isinstance(exc, dict):
            raw = _text(exc.get("text")) or _text(exc.get("statement"))
            if not raw:
                continue
            statement = raw if raw.lower().startswith(("excluded:", "out of scope:", "not in scope:")) else f"Excluded: {raw}"
            ex_id = _text(exc.get("id")) or f"EXC-{idx:03d}"
            ex_status = _text(exc.get("status")) or "NOT_APPLICABLE"
        else:
            raw = _text(exc)
            if not raw:
                continue
            statement = raw if raw.lower().startswith(("excluded:", "out of scope:", "not in scope:")) else f"Excluded: {raw}"
            ex_id = f"EXC-{idx:03d}"
            ex_status = "NOT_APPLICABLE"
        if statement.lower() in seen_out_of_scope:
            continue
        seen_out_of_scope.add(statement.lower())
        out_of_scope.append({"id": ex_id, "statement": statement, "status": ex_status})

    section_titles = {
        str(section.get("id")): _text(section.get("title"))
        for section in sections
        if isinstance(section, dict) and _text(section.get("title"))
    }
    assumptions = [item for item in _section_items(content, "2.7") if item["status"].upper() != "TBD"]
    confirmed_constraints = [
        item["text"] for item in _section_items(content, "2.5") if item["status"].upper() == "CONFIRMED"
    ]
    return {
        "project_name": project.name,
        "project_type": project.project_type,
        "description": project.description,
        "baseline_version": meta.get("baseline_version"),
        "srs_version": srs.version,
        "srs_id": srs.id,
        "functional_requirements": confirmed,
        "confirmed_requirement_ids": [_text(fr.get("id")) for fr in confirmed if _text(fr.get("id"))],
        "unconfirmed_requirements": unconfirmed,
        "out_of_scope_requirements": out_of_scope,
        "traceability": traceability,
        "tbd_list": tbd_list,
        "assumptions": assumptions,
        "confirmed_constraints": confirmed_constraints,
        "section_titles": [section_titles[sid] for sid in _SOURCE_SECTION_IDS if section_titles.get(sid)],
    }


def _feature_texts(ctx: dict[str, Any]) -> list[str]:
    texts: list[str] = []
    for fr in ctx.get("functional_requirements") or []:
        statement = _fr_statement(fr)
        if not statement:
            continue
        fr_id = _text(fr.get("id"))
        texts.append(f"{fr_id}: {statement}" if fr_id else statement)
    return texts


def _req_ids(ctx: dict[str, Any]) -> list[str]:
    if "confirmed_requirement_ids" in ctx:
        return list(ctx.get("confirmed_requirement_ids") or [])
    return [_text(fr.get("id")) for fr in ctx.get("functional_requirements") or [] if _text(fr.get("id"))]


def _base_prompt_text(data: dict[str, Any]) -> str:
    def bullets(items: list[Any], empty: str = "- None confirmed") -> str:
        return "\n".join(f"- {item}" for item in items) if items else empty
    def numbered(items: list[Any]) -> str:
        return "\n".join(f"{idx}. {item}" for idx, item in enumerate(items, 1)) if items else "1. Confirm prerequisites before starting."

    ctx = data.get("project_context") or {}
    baseline = ctx.get("baseline_version")
    srs_version = ctx.get("srs_version")
    baseline_text = f"v{baseline}" if baseline not in (None, "") else "not recorded"
    srs_text = f"v{srs_version}" if srs_version not in (None, "") else "not recorded"
    project_name = _text(ctx.get("project_name")) or "Untitled project"
    project_type = _text(ctx.get("project_type")) or "type not recorded"
    description = _text(ctx.get("description")) or "No description confirmed."

    traceability = data.get("traceability") or []
    trace_lines: list[str] = []
    for row in traceability:
        if not isinstance(row, dict):
            continue
        req_id = _text(row.get("requirement_id")) or "FR-UNIDENTIFIED"
        statement = _text(row.get("statement")) or "No statement recorded"
        sources = ", ".join(_str_list(row.get("source_requirement_ids"))) or "Not recorded in SRS"
        section = _text(row.get("srs_section")) or "not recorded"
        quotes = _str_list(row.get("evidence_quotes"))
        evidence_text = "; ".join(f'"{quote}"' for quote in quotes) if quotes else "No exact source quote stored"
        acceptance = _text(row.get("acceptance_criteria")) or "Not recorded in SRS"
        trace_lines.append(
            f"- {req_id}: {statement}\n"
            f"  - Source requirement(s): {sources}\n"
            f"  - SRS section: {section}\n"
            f"  - Evidence quote: {evidence_text}\n"
            f"  - Acceptance criteria: {acceptance}"
        )
    traceability_text = "\n".join(trace_lines) if trace_lines else "- No confirmed in-scope functional requirements are recorded in the approved SRS."

    return "\n".join([
        f"# Group {data['group_number']}: {data['title']}",
        "",
        "## 1. Role",
        data.get("role") or GROUP_ROLES.get(data["group_number"], ""),
        "",
        "## 2. Project context",
        f"Project: {project_name} ({project_type})",
        f"Approved baseline: {baseline_text} · SRS: {srs_text}",
        description,
        "",
        "## 3. Source SRS sections and requirement IDs",
        "Sections: " + (", ".join(_str_list(data.get("source_sections"))) or "Approved SRS"),
        "Requirement IDs (confirmed in scope): " + (", ".join(_str_list(data.get("source_requirement_ids"))) or "None confirmed in the approved SRS"),
        "",
        "## 4. Objective",
        data.get("objective") or "",
        "",
        "## 5. Scope and exclusions",
        "In scope (confirmed requirements only):",
        bullets(data.get("scope") or [], "- No confirmed in-scope requirements recorded."),
        "Out of scope / exclusions:",
        bullets(data.get("exclusions") or []),
        "",
        "## 6. Requirement traceability and evidence",
        traceability_text,
        "",
        "## 7. Ordered implementation steps",
        numbered(data.get("steps") or []),
        "",
        "## 8. Technical constraints",
        bullets(data.get("technical_constraints") or []),
        "",
        "## 9. Expected files / deliverables",
        bullets(data.get("deliverables") or []),
        "",
        "## 10. Acceptance criteria",
        bullets(data.get("acceptance_criteria") or []),
        "",
        "## 11. Testing instructions",
        bullets(data.get("testing_instructions") or []),
        "",
        "## 12. Security and privacy constraints",
        bullets(data.get("security_privacy") or []),
        "",
        "## 13. Completion checklist",
        bullets(data.get("completion_checklist") or []),
        "",
        "## 14. Open / missing decisions (unresolved; not confirmed scope)",
        bullets(data.get("open_decisions") or [], "- None recorded in the approved SRS."),
        "",
        "## 15. Assumptions and dependencies (SRS context only; not confirmed requirements)",
        bullets(data.get("assumptions") or [], "- None recorded in the approved SRS."),
        "",
        "## 16. Handoff to the next group",
        data.get("handoff") or "",
        "",
    ])


def build_group_content(group_number: int, title: str, ctx: dict[str, Any], project: models.Project, version: int) -> dict[str, Any]:
    features = _feature_texts(ctx)
    req_ids = _req_ids(ctx)
    source_sections = list(ctx.get("section_titles") or []) or ["Approved SRS"]
    common_exclusions = [
        "Do not invent missing decisions or replace TBD items with unapproved assumptions.",
        "Do not include features not traceable to the approved SRS or an explicitly approved change.",
        "Do not embed real secrets, API keys or production credentials in source or logs.",
    ]
    explicit_exclusions = [
        f"{item['id']}: {item['statement']}"
        for item in ctx.get("out_of_scope_requirements") or []
    ]
    exclusions = explicit_exclusions or ["No explicit out-of-scope items recorded in the approved SRS."]
    exclusions = exclusions + common_exclusions

    open_decisions: list[str] = []
    for item in ctx.get("tbd_list") or []:
        if isinstance(item, dict):
            question = _text(item.get("question"))
            if not question:
                continue
            tbd_id = _text(item.get("id")) or "TBD"
            status = _text(item.get("status")) or "OPEN"
            section = _text(item.get("section"))
            suffix = f"unresolved {status}" + (f"; SRS section {section}" if section else "")
            open_decisions.append(f"{tbd_id}: {question} ({suffix})")
        else:
            text = _text(item)
            if text:
                open_decisions.append(f"Open TBD: {text}")
    for item in ctx.get("unconfirmed_requirements") or []:
        open_decisions.append(
            f"{item['id']} (unconfirmed {item['status']}; not in scope): {item['statement']}"
        )

    assumptions = [
        f"[{item.get('status') or 'UNSPECIFIED'}] {item.get('text')}"
        for item in ctx.get("assumptions") or []
        if item.get("text")
    ]
    base_constraints: list[str] = []
    if _text(project.project_type):
        base_constraints.append("Project type (from project record): " + _text(project.project_type))
    else:
        base_constraints.append("Project type is not confirmed in the project record.")
    base_constraints.extend(
        f"Confirmed SRS constraint: {text}" for text in ctx.get("confirmed_constraints") or []
    )
    common_security = [
        "Validate all input and enforce server-side authorization for protected operations.",
        "Keep secrets server-side; commit only placeholder environment variable names, never real values.",
        "Never log credentials, tokens or sensitive personal data.",
    ]
    common_tests = [
        "Run the relevant automated tests and record the exact command, exit code and output.",
        "Map each implemented requirement ID to at least one automated or manual test case.",
        "Report any untested requirement honestly; do not claim READY when tests fail or are missing.",
    ]
    common_done = [
        "All in-scope items for this group are implemented or explicitly marked blocked.",
        "Tests pass, or remaining failures are documented with evidence.",
        "No unresolved TBD item was silently converted into confirmed scope.",
        "Files changed are listed in the handoff notes.",
    ]
    if group_number == 1:
        scope = [f"Confirm scope for: {f}" for f in features] or ["No confirmed in-scope functional requirements recorded; confirm scope from the approved baseline before implementation."]
        steps = [
            "Read the approved baseline, original request, SRS and every TBD in Appendix C.",
            "Build a requirement traceability table from source requirement -> FR ID -> acceptance criterion.",
            "Define personas, roles/permissions, core journeys, sitemap and scope boundaries.",
            "Prioritize features and mark any unresolved decision as TBD, not as confirmed scope.",
            "Produce the open-decision register and hand off the approved scope to Group 2.",
        ]
        deliverables = ["Approved scope statement", "Role/permission matrix", "User journeys and sitemap", "Acceptance criteria table", "Open-decision register"]
        handoff = "Group 2 receives the approved page inventory, role matrix, journeys and acceptance criteria; any change to scope must be approved before design."
        acceptance = [f"Scope covers {f}" for f in features] or ["No confirmed in-scope functional requirements recorded; every confirmed SRS feature needs an owner, journey and acceptance criterion."]
        constraints = ["Use only confirmed baseline decisions; label proposals as PROPOSED."]
    elif group_number == 2:
        scope = [f"Design screens and states for: {f}" for f in features] or ["No confirmed in-scope functional requirements recorded; do not design unconfirmed screens."]
        steps = [
            "Inventory every screen implied by the confirmed features and roles.",
            "Define layout, navigation, responsive breakpoints and design tokens.",
            "Specify loading, empty, success, error and disabled states for each screen.",
            "Define form validation, keyboard navigation and accessibility behavior.",
            "Review each screen against the SRS acceptance criteria and hand off specifications to Group 4.",
        ]
        deliverables = ["Page inventory", "Wireframe/screen specifications", "Design tokens and component inventory", "Responsive rules", "Accessibility and interaction acceptance tests"]
        handoff = "Group 4 receives component specifications, page states, validation rules and responsive breakpoints; Group 3 receives any UI-driven data needs."
        acceptance = [f"Every screen for {f} has loading, empty, error and success states." for f in features] or ["No confirmed in-scope pages recorded; confirm requirements before design acceptance."]
        constraints = ["No fake metrics or placeholder content in production UI.", "All interactive controls must be keyboard accessible and have visible focus states."]
    elif group_number == 3:
        scope = ["Define architecture, database entities, API contracts, folder structure and environment configuration."]
        steps = [
            "Choose a stack consistent with confirmed constraints and record the decision.",
            "Model entities, relationships and migrations for the confirmed features.",
            "Define API endpoints, request/response contracts, validation and error semantics.",
            "Define folder structure, environment variables and integration boundaries.",
            "Record architecture decision records and hand off contracts to Groups 4 and 5.",
        ]
        deliverables = ["Architecture overview", "ERD and data dictionary", "API contract table", "Folder structure", "Environment template", "Architecture decision records"]
        handoff = "Groups 4 and 5 implement against the same API contracts and data dictionary; changes require an updated decision record."
        acceptance = ["Every confirmed feature maps to entities and API operations.", "No service or table exists without a confirmed requirement or approved proposal."]
        constraints = ["Use a single source of truth for requirements and schema.", "Keep secrets out of source control; use placeholder env vars."]
    elif group_number == 4:
        scope = [f"Implement frontend behavior for: {f}" for f in features] or ["No confirmed in-scope functional requirements recorded; do not implement unconfirmed frontend behavior."]
        steps = [
            "Set up routing, layout and the typed API client from the Group 3 contracts.",
            "Implement each confirmed page with loading, empty, error and success states.",
            "Implement forms with client validation and server error display.",
            "Wire navigation, role-appropriate views and responsive behavior.",
            "Run typecheck/lint/tests and record which requirement IDs are covered.",
        ]
        deliverables = ["Working pages and components", "Routing and navigation", "Typed API client", "Form validation", "Frontend tests"]
        handoff = "Group 6 receives the integrated frontend, test results and any UI requirement gaps for end-to-end verification."
        acceptance = [f"User can complete the flow for: {f}" for f in features] or ["No confirmed in-scope pages recorded; do not claim UI acceptance without confirmed requirements."]
        constraints = ["Do not call third-party services directly from the browser unless the approved architecture explicitly requires it.", "Do not expose secrets or API keys in client-side code, browser storage or public client-side environment variables."]
    elif group_number == 5:
        scope = [f"Implement backend behavior for: {f}" for f in features] or ["No confirmed in-scope functional requirements recorded; do not implement unconfirmed backend behavior."]
        steps = [
            "Create models/migrations and persistence for the approved data entities.",
            "Implement endpoints with request validation and consistent error responses.",
            "Implement authorization and ownership checks for protected operations.",
            "Add integration tests for success, validation and failure paths.",
            "Document endpoints and hand off test evidence to Group 6.",
        ]
        deliverables = ["Backend modules", "Models and migrations", "API endpoints", "Validation and error handling", "Backend tests"]
        handoff = "Group 6 receives running APIs, contract tests, known limitations and any failing requirement IDs."
        acceptance = [f"API supports: {f}" for f in features] or ["No confirmed backend requirements recorded; confirm scope before acceptance."]
        constraints = ["Validate and authorize on the server, never only in the UI.", "Return explicit errors; never silently swallow failures."]
    elif group_number == 6:
        scope = ["Integrate all layers, test against SRS acceptance criteria, run security checks and report defects truthfully."]
        steps = [
            "Verify frontend/backend integration for each confirmed journey.",
            "Run unit, integration, API and browser tests and capture exact output.",
            "Map every SRS requirement ID to a test result; mark untested items manual/NOT TESTED.",
            "Run security checks for input validation, authorization and secret exposure.",
            "Produce the defect report and hand off verified build evidence to Group 7.",
        ]
        deliverables = ["Integrated build", "Test plan and results", "Requirement traceability report", "Security review", "Defect report"]
        handoff = "Group 7 receives a build with known test results and unresolved defects clearly listed; do not deploy a failing build without approval."
        acceptance = ["No critical defect remains unlisted.", "Traceability shows every requirement as passed, failed, manual or untested."]
        constraints = ["Never fabricate test results.", "Do not mark READY while any required acceptance test fails."]
    else:
        scope = ["Prepare production build, CI/CD, monitoring, backup, rollback and deployment documentation."]
        steps = [
            "Define production environment variables with placeholders only.",
            "Configure build, CI checks and deployment steps behind an explicit approval gate.",
            "Define health checks, logging, monitoring and error tracking.",
            "Document backup/restore and rollback procedures.",
            "Record deployment prerequisites, staging verification and known limitations.",
        ]
        deliverables = ["Production instructions", "Deployment configuration", "CI pipeline", "Monitoring and backup plan", "Rollback procedure"]
        handoff = "Operations receives the verified build, deployment checklist and rollback instructions; production deployment requires explicit owner approval."
        acceptance = ["Build passes in a clean environment.", "Rollback and backup procedures are documented and testable.", "No real secret is committed."]
        constraints = ["Deployment is optional and approval-gated.", "Do not claim deployment works without a real staging run."]

    data: dict[str, Any] = {
        "group_number": group_number,
        "title": title,
        "role": GROUP_ROLES[group_number],
        "project_context": ctx,
        "source_sections": source_sections,
        "source_requirement_ids": req_ids,
        "objective": GROUP_OBJECTIVES[group_number],
        "scope": scope,
        "exclusions": exclusions,
        "open_decisions": open_decisions,
        "assumptions": assumptions,
        "traceability": list(ctx.get("traceability") or []),
        "steps": steps,
        "technical_constraints": base_constraints + constraints,
        "deliverables": deliverables,
        "acceptance_criteria": acceptance,
        "testing_instructions": common_tests,
        "security_privacy": common_security,
        "completion_checklist": common_done,
        "handoff": handoff,
        "status": "draft",
        "version": version,
        "provider": "deterministic",
        "model": "deterministic-v1",
        "generated_at": _now(),
    }
    data["prompt_text"] = _base_prompt_text(data)
    return data


def _group_dict(row: models.PromptGroup) -> dict[str, Any]:
    try:
        content = json.loads(row.content_json or "{}")
    except ValueError:
        content = {}
    return {
        "id": row.id,
        "group_id": row.id,
        "project_id": row.project_id,
        "srs_id": row.srs_id,
        "group_number": row.group_number,
        "title": row.title,
        "version": row.version,
        "status": row.status,
        "content": content,
        "prompt_text": content.get("prompt_text") or "",
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "approved_at": row.approved_at,
    }


def _approved_srs(db: Session, project_id: str, srs_id: str | None = None) -> models.SrsDocument:
    query = db.query(models.SrsDocument).filter(models.SrsDocument.project_id == project_id)
    if srs_id:
        row = query.filter(models.SrsDocument.id == srs_id).first()
    else:
        row = query.filter(models.SrsDocument.status == "approved").order_by(models.SrsDocument.version.desc()).first()
    if row is None:
        raise HTTPException(status_code=409, detail="Approve an SRS document before generating master development prompts")
    if row.status != "approved":
        raise HTTPException(status_code=409, detail="The selected SRS is not approved")
    return row


def _next_version(db: Session, project_id: str, group_number: int) -> int:
    row = (
        db.query(models.PromptGroup)
        .filter(models.PromptGroup.project_id == project_id, models.PromptGroup.group_number == group_number)
        .order_by(models.PromptGroup.version.desc())
        .first()
    )
    return (row.version + 1) if row else 1


def generate_prompt_groups(db: Session, project_id: str, srs_id: str | None = None) -> list[dict[str, Any]]:
    project = ps.ensure_project(db, project_id=project_id, create_if_missing=False)
    srs = _approved_srs(db, project.id, srs_id)
    content = _load_srs(srs)
    ctx = _project_context(project, srs, content)
    created: list[dict[str, Any]] = []
    for number, title in GROUP_TITLES:
        version = _next_version(db, project.id, number)
        group_content = build_group_content(number, title, ctx, project, version)
        row = models.PromptGroup(
            id=ps.uid(), project_id=project.id, srs_id=srs.id, group_number=number, title=title,
            version=version, status="draft", content_json=json.dumps(group_content, ensure_ascii=False),
            created_at=_now(), updated_at=_now(),
        )
        db.add(row)
        created.append(row)
    db.commit()
    for row in created:
        db.refresh(row)
    return [_group_dict(r) for r in created]


def list_prompt_groups(db: Session, project_id: str, include_history: bool = False) -> list[dict[str, Any]]:
    ps.ensure_project(db, project_id=project_id, create_if_missing=False)
    rows = (
        db.query(models.PromptGroup)
        .filter(models.PromptGroup.project_id == project_id)
        .order_by(models.PromptGroup.group_number.asc(), models.PromptGroup.version.desc())
        .all()
    )
    if include_history:
        return [_group_dict(r) for r in rows]
    latest: dict[int, models.PromptGroup] = {}
    for row in rows:
        latest.setdefault(row.group_number, row)
    return [_group_dict(latest[n]) for n in sorted(latest)]


def _get_row(db: Session, project_id: str, group_id: str) -> models.PromptGroup:
    ps.ensure_project(db, project_id=project_id, create_if_missing=False)
    row = db.query(models.PromptGroup).filter(models.PromptGroup.id == group_id).first()
    if row is None or row.project_id != project_id:
        raise HTTPException(status_code=404, detail="Prompt group not found")
    return row


def get_prompt_group(db: Session, project_id: str, group_id: str) -> dict[str, Any]:
    return _group_dict(_get_row(db, project_id, group_id))


def update_prompt_group(db: Session, project_id: str, group_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    row = _get_row(db, project_id, group_id)
    if row.status == "approved":
        raise HTTPException(status_code=409, detail="Approved prompt groups are immutable. Regenerate to create a new version.")
    try:
        content = json.loads(row.content_json or "{}")
    except ValueError:
        content = {}
    editable = {
        "prompt_text", "objective", "scope", "exclusions", "steps", "technical_constraints",
        "deliverables", "acceptance_criteria", "testing_instructions", "security_privacy",
        "completion_checklist", "handoff",
    }
    changed = False
    for key, value in patch.items():
        if key in editable and value is not None:
            content[key] = value
            changed = True
    if not changed:
        raise HTTPException(status_code=422, detail="No editable prompt fields supplied")
    if "prompt_text" not in patch or patch.get("prompt_text") is None:
        content["prompt_text"] = _base_prompt_text({**content, "group_number": row.group_number, "title": row.title, "role": content.get("role", GROUP_ROLES[row.group_number]), "project_context": content.get("project_context") or {}})
    content["edited_at"] = _now()
    row.content_json = json.dumps(content, ensure_ascii=False)
    row.updated_at = _now()
    db.commit()
    db.refresh(row)
    return _group_dict(row)


def approve_prompt_group(db: Session, project_id: str, group_id: str) -> dict[str, Any]:
    row = _get_row(db, project_id, group_id)
    if row.status == "approved":
        return _group_dict(row)
    row.status = "approved"
    row.approved_at = _now()
    row.updated_at = _now()
    db.commit()
    db.refresh(row)
    return _group_dict(row)


def regenerate_prompt_group(db: Session, project_id: str, group_id: str) -> dict[str, Any]:
    row = _get_row(db, project_id, group_id)
    project = ps.get_project(db, project_id)
    srs = _approved_srs(db, project.id, row.srs_id)
    ctx = _project_context(project, srs, _load_srs(srs))
    version = _next_version(db, project.id, row.group_number)
    title = dict(GROUP_TITLES).get(row.group_number, row.title)
    content = build_group_content(row.group_number, title, ctx, project, version)
    new_row = models.PromptGroup(
        id=ps.uid(), project_id=project.id, srs_id=srs.id, group_number=row.group_number,
        title=title, version=version, status="draft",
        content_json=json.dumps(content, ensure_ascii=False), created_at=_now(), updated_at=_now(),
    )
    db.add(new_row)
    db.commit()
    db.refresh(new_row)
    return _group_dict(new_row)


def render_prompt_groups_pdf(groups: list[dict[str, Any]]) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer
    from xml.sax.saxutils import escape

    base = getSampleStyleSheet()
    title_style = ParagraphStyle("PromptTitle", parent=base["Title"], fontSize=18, leading=22)
    body = ParagraphStyle("PromptBody", parent=base["BodyText"], fontSize=8.5, leading=11.5, spaceAfter=3)
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm, title="BriefReady Master Development Prompts")
    story: list[Any] = [Paragraph("Master Development Prompt Groups", title_style), Spacer(1, 3 * mm)]
    for idx, group in enumerate(groups):
        if idx:
            story.append(PageBreak())
        story.append(Paragraph(escape(f"Group {group['group_number']}: {group['title']} (v{group['version']})"), title_style))
        story.append(Spacer(1, 2 * mm))
        text = escape(str(group.get("prompt_text") or "")).replace("\n", "<br/>")
        story.append(Paragraph(text, body))
    doc.build(story)
    return buffer.getvalue()
