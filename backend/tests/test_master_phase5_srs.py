"""Phase 5 SRS semantic tests: confirmed-only scope, exclusions, TBDs, traceability, PDF."""

from __future__ import annotations

import base64
import copy
import json
import re
import zlib
from types import SimpleNamespace

from app.database import SessionLocal
from app.services import project_service, srs_generator


def _pdf_text(pdf: bytes) -> str:
    """Decode ReportLab ASCII85+Flate page streams to inspect rendered text."""
    decoded: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", pdf, re.S):
        raw = match.group(1).strip()
        try:
            data = zlib.decompress(base64.a85decode(raw, adobe=True))
        except Exception:
            continue
        decoded.append(data.decode("latin1", errors="ignore"))
    return "\n".join(decoded)


def _content() -> dict:
    snapshot = {
        "project": {"name": "Alpha <App> & Co", "description": "Order tracking portal", "project_type": "web"},
        "original_request": {"text": "Build an order tracking portal. We do not want guest checkout."},
        "requirements": [
            {
                "id": "req-1",
                "statement": "Customer creates orders",
                "type": "feature",
                "status": "confirmed",
                "quote": "create orders",
                "start_char": 0,
                "end_char": 12,
                "category": "orders",
            },
            {
                "id": "req-2",
                "statement": "Budget is Rs 50,000",
                "type": "constraint",
                "status": "confirmed",
                "quote": "Budget is Rs 50,000",
                "start_char": 0,
                "end_char": 18,
                "category": "timeline",
            },
            {
                "id": "req-3",
                "statement": "Excluded: Guest checkout",
                "type": "exclusion",
                "status": "confirmed",
                "exclusion": True,
                "quote": "We do not want guest checkout",
                "start_char": 0,
                "end_char": 30,
                "category": "ecommerce",
            },
            {
                "id": "req-4",
                "statement": "Which payment provider should be used",
                "type": "decision",
                "status": "missing",
                "category": "payments",
            },
            {
                "id": "req-5",
                "statement": "App must be fast",
                "type": "feature",
                "status": "unclear",
                "quote": "App must be fast",
                "start_char": 0,
                "end_char": 16,
                "category": "general",
            },
        ],
        "findings": [
            {
                "id": "f-1",
                "type": "missing_decision",
                "issue": "Payment provider is not stated",
                "clarification_question": "Which payment provider should be used?",
                "title": "Payment provider",
            }
        ],
        "questions": [
            {"id": "q-1", "text": "Which payment provider should be used?", "resolved": False},
            {"id": "q-2", "text": "Who are the primary users?", "resolved": False},
        ],
        "answers": [
            {"question_id": "q-2", "question": "Who are the primary users?", "answer": "Store staff and team leads."},
            {"question_id": "q-1", "question": "Which payment provider should be used?", "answer": "Decide later"},
        ],
        "plan": {
            "items": {
                "exclusions": [{"text": "Guest checkout", "source_requirement_ids": ["req-3"]}],
                "unresolved_tbd": [{"text": "Which payment provider should be used?", "status": "TBD"}],
                "assumptions_dependencies": [
                    {"id": "DEC-001", "text": "Who are the primary users? -> Store staff and team leads.", "status": "CLIENT_CONFIRMED"},
                ],
            }
        },
    }
    project = SimpleNamespace(
        id="proj-1", name="Alpha <App> & Co", description="Order tracking portal",
        project_type="web", request_id=None,
    )
    baseline = SimpleNamespace(
        id="base-1",
        version=1,
        snapshot_json=json.dumps(snapshot),
        approved_by="Owner",
        approved_at="2026-12-25T10:00:00+00:00",
    )
    return srs_generator.build_srs_content(project, baseline, version=1)


def test_srs_is_confirmed_only_and_separates_exclusions_and_tbds() -> None:
    content = _content()
    frs = content["functional_requirements"]
    assert frs and all(fr["status"] == "CONFIRMED" for fr in frs)
    statements = " | ".join(fr["statement"] for fr in frs)
    assert "Customer creates orders" in statements
    assert "Guest checkout" not in statements
    assert "App must be fast" not in statements
    assert "payment provider" not in statements.lower()

    exclusions = content["exclusions"]
    assert any("Guest checkout" in (e.get("text") or "") for e in exclusions)
    assert all(e.get("out_of_scope") is True for e in exclusions)

    # Missing/unclear/open items are tracked in Appendix C and never confirmed.
    tbd_ids = {t["id"] for t in content["tbd_list"]}
    assert tbd_ids
    sections_blob = json.dumps(content["sections"], ensure_ascii=False)
    for tbd_id in tbd_ids:
        assert tbd_id in sections_blob

    # Traceability has one row per confirmed FR, with source IDs and evidence.
    trace = content["traceability"]
    assert len(trace) == len(frs)
    for row, fr in zip(trace, frs):
        assert row["source_requirement_ids"] == fr["source_requirement_ids"]
        assert row["evidence"] and row["evidence"][0]["quote"] == "create orders"
    assert srs_generator.validate_srs_content(content)["passed"] is True


def test_deferred_answer_is_not_promoted_to_confirmed_decision() -> None:
    content = _content()
    section_27 = next(s for s in content["sections"] if s["id"] == "2.7")
    blob = json.dumps(section_27, ensure_ascii=False)
    assert "Store staff and team leads." in blob
    assert "Decide later" not in blob
    # The deferred question is still open, so it must still be tracked as a TBD.
    tbd_blob = " ".join(t["question"].lower() for t in content["tbd_list"])
    assert "payment provider" in tbd_blob


def test_srs_content_is_deterministic_and_pdf_handles_special_characters() -> None:
    first = _content()
    second = _content()
    for key in ("functional_requirements", "exclusions", "tbd_list", "traceability", "sections"):
        assert json.dumps(first[key], sort_keys=True, ensure_ascii=False) == json.dumps(
            second[key], sort_keys=True, ensure_ascii=False
        ), key
    pdf = srs_generator.render_srs_pdf(first)
    assert pdf.startswith(b"%PDF")
    assert len(pdf) > 2000


def test_no_invented_provider_or_technology_facts_and_honest_pdf_cover() -> None:
    content = _content()
    blob = json.dumps(content, ensure_ascii=False).lower()
    forbidden = (
        "stripe", "razorpay", "paypal", "phonepe", "paytm", "braintree", "square",
        "aws", "azure", "gcp", "react", "angular", "vue", "node.js", "nodejs",
        "django", "flask", "postgres", "postgresql", "mysql", "mongodb", "redis",
        "docker", "kubernetes",
    )
    invented = [term for term in forbidden if term in blob]
    assert not invented, invented

    # The undecided provider stays an explicit open question, not a chosen vendor.
    assert any("payment provider" in t["question"].lower() for t in content["tbd_list"])
    for section_id in ("2.4", "3.2", "3.3", "3.4"):
        section = next(s for s in content["sections"] if s["id"] == section_id)
        assert section["status"] == "TBD"

    # Draft PDF cover states its real version/status, without inventing an
    # organisation or claiming the draft is approved.
    pdf_text = _pdf_text(srs_generator.render_srs_pdf(content))
    assert "Version 1.0 draft" in pdf_text
    assert "Team Calfus" not in pdf_text
    assert "Version 1.0 approved" not in pdf_text


def test_approved_snapshot_preserves_exclusions_and_srs_never_confirms_out_of_scope(monkeypatch):
    payload = {
        "requirements": [
            {
                "id": "req-1",
                "statement": "Record income",
                "type": "feature",
                "status": "confirmed",
                "quote": "Record income",
                "start_char": 0,
                "end_char": 13,
                "evidence": [{"quote": "Record income", "start_char": 0, "end_char": 13}],
            },
            {
                "id": "req-2",
                "statement": "Out of scope: Automatic bank synchronization",
                "type": "feature",
                "status": "confirmed",
                "exclusion": True,
                "quote": "automatic bank synchronization",
                "start_char": 20,
                "end_char": 51,
                "evidence": [{"quote": "automatic bank synchronization", "start_char": 20, "end_char": 51}],
            },
        ],
        "findings": [],
        "questions": [],
        "dependencies": [],
        "roles": [],
        "project_overview": {},
    }
    monkeypatch.setattr(project_service, "latest_analysis_payload", lambda db, project: payload)
    project = SimpleNamespace(
        id="proj-snapshot-exclusion",
        name="Budget app",
        slug="budget-app",
        description="Budget app with a confirmed exclusion",
        project_type="software",
        request_id=None,
        lifecycle_status="requirements",
        created_at="2026-12-25T00:00:00+00:00",
        updated_at="2026-12-25T00:00:00+00:00",
    )
    with SessionLocal() as db:
        snapshot = project_service.build_snapshot(db, project)
    excluded = next(req for req in snapshot["requirements"] if req["id"] == "req-2")
    assert excluded["exclusion"] is True, "approved baseline snapshot dropped the exclusion flag"
    baseline = SimpleNamespace(
        id="base-snapshot-exclusion",
        version=1,
        snapshot_json=json.dumps(snapshot),
        approved_by="Owner",
        approved_at="2026-12-25T00:00:00+00:00",
    )
    content = srs_generator.build_srs_content(project, baseline, version=1)
    statements = " | ".join(fr["statement"] for fr in content["functional_requirements"])
    assert "Record income" in statements
    assert "Automatic bank synchronization" not in statements
    assert any("Automatic bank synchronization" in (e.get("text") or "") for e in content["exclusions"])
    validation = content["validation"]
    assert validation["passed"] is True, validation
    checks = {check["name"]: check["passed"] for check in validation["checks"]}
    assert checks["functional_requirements_confirmed_in_scope"] is True


def test_srs_recognises_out_of_scope_prefix_without_exclusion_flag() -> None:
    snapshot = {
        "project": {"name": "Legacy baseline", "description": "Budget app", "project_type": "software"},
        "original_request": {"text": "Build a budget app. Automatic bank synchronization is out of scope."},
        "requirements": [
            {
                "id": "req-1",
                "statement": "Record income",
                "type": "feature",
                "status": "confirmed",
                "quote": "Record income",
                "start_char": 0,
                "end_char": 13,
            },
            {
                "id": "req-2",
                "statement": "Out of scope: Automatic bank synchronization",
                "type": "feature",
                "status": "confirmed",
                "quote": "Automatic bank synchronization is out of scope",
                "start_char": 18,
                "end_char": 67,
            },
        ],
    }
    project = SimpleNamespace(
        id="proj-legacy-exclusion", name="Legacy baseline", description="Budget app", project_type="software", request_id=None,
    )
    baseline = SimpleNamespace(
        id="base-legacy-exclusion",
        version=1,
        snapshot_json=json.dumps(snapshot),
        approved_by="Owner",
        approved_at="2026-12-25T00:00:00+00:00",
    )
    content = srs_generator.build_srs_content(project, baseline, version=1)
    assert [fr["statement"] for fr in content["functional_requirements"]] == ["Record income"]
    assert any("Automatic bank synchronization" in (e.get("text") or "") for e in content["exclusions"])
    assert content["validation"]["passed"] is True, content["validation"]


def test_validation_enforces_semantic_fr_contract() -> None:
    base = _content()
    checks = {check["name"]: check for check in base["validation"]["checks"]}
    for name in (
        "functional_requirements_confirmed_in_scope",
        "functional_requirements_actionable",
        "functional_requirements_evidence_supported",
        "acceptance_criteria_testable_or_linked_tbd",
        "no_invented_vendors_thresholds_roles_or_compliance",
    ):
        assert checks[name]["passed"] is True, checks[name]

    def failed_checks(content: dict) -> set[str]:
        result = srs_generator.validate_srs_content(content)
        assert result["passed"] is False
        return {check["name"] for check in result["checks"] if not check["passed"]}

    # An exclusion smuggled into the FR list, or an unresolved FR status.
    excluded = copy.deepcopy(base)
    fr = excluded["functional_requirements"][0]
    fr["statement"] = "Excluded: Guest checkout"
    fr["feature"] = fr["title"] = fr["description"] = fr["statement"]
    fr["expected_behavior"] = "The system shall support: Excluded: Guest checkout."
    assert "functional_requirements_confirmed_in_scope" in failed_checks(excluded)

    unresolved = copy.deepcopy(base)
    unresolved["functional_requirements"][0]["status"] = "TBD"
    assert "functional_requirements_confirmed_in_scope" in failed_checks(unresolved)

    # Vague/non-actionable behaviour and missing evidence quote.
    vague = copy.deepcopy(base)
    vague["functional_requirements"][0]["statement"] = "App must be fast"
    vague["functional_requirements"][0]["expected_behavior"] = "It should be fast."
    assert "functional_requirements_actionable" in failed_checks(vague)

    unsupported = copy.deepcopy(base)
    unsupported["functional_requirements"][0]["evidence"] = []
    assert "functional_requirements_evidence_supported" in failed_checks(unsupported)

    # Generic acceptance criteria or a phantom TBD reference.
    weak = copy.deepcopy(base)
    weak["functional_requirements"][0]["acceptance_criteria"] = "Good"
    assert "acceptance_criteria_testable_or_linked_tbd" in failed_checks(weak)

    phantom = copy.deepcopy(base)
    phantom["functional_requirements"][0]["acceptance_criteria"] = "TBD (TBD-999)"
    assert "acceptance_criteria_testable_or_linked_tbd" in failed_checks(phantom)

    # Invented vendor, threshold, privileged role or compliance claim absent
    # from the FR's exact evidence quote.
    for injected in (
        "Stripe checkout",
        "Response within 2 seconds",
        "Super Admin approves users",
        "GDPR compliant",
    ):
        tampered = copy.deepcopy(base)
        fr = tampered["functional_requirements"][0]
        fr["statement"] = f"Customer creates orders with {injected}"
        fr["expected_behavior"] = f"The system shall support: {fr['statement']}."
        failed = failed_checks(tampered)
        assert "no_invented_vendors_thresholds_roles_or_compliance" in failed, injected

    # The same term is accepted when the exact evidence quote really states it.
    grounded = copy.deepcopy(base)
    fr = grounded["functional_requirements"][0]
    fr["statement"] = "Customer creates orders with Stripe within 2 seconds"
    fr["expected_behavior"] = f"The system shall support: {fr['statement']}."
    fr["evidence"] = [{"quote": "create orders with Stripe within 2 seconds", "start_char": 0, "end_char": 42}]
    result = srs_generator.validate_srs_content(grounded)
    invented = next(c for c in result["checks"] if c["name"] == "no_invented_vendors_thresholds_roles_or_compliance")
    assert invented["passed"] is True, invented
