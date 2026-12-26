"""Phase 5 prompt generator semantic tests: confirmed scope, exclusions, traceability."""

from __future__ import annotations

from types import SimpleNamespace

from app.services import prompt_generator as pg


def _ctx() -> dict:
    content = {
        "meta": {"baseline_version": 2},
        "functional_requirements": [
            {
                "id": "FR-ORD-001",
                "statement": "Customer creates orders",
                "status": "CONFIRMED",
                "source_requirement_ids": ["req-1"],
                "evidence": [{"quote": "create orders"}],
                "acceptance_criteria": "Order appears in account history",
                "section": "4",
            },
            {
                "id": "FR-PAY-002",
                "statement": "Excluded: Cash on delivery",
                "status": "CONFIRMED",
                "exclusion": True,
            },
            {
                "id": "FR-ORD-003",
                "statement": "Orders sync to ERP",
                "status": "TBD",
                "source_requirement_ids": ["req-9"],
            },
        ],
        "exclusions": [{"text": "Guest checkout", "status": "NOT_APPLICABLE"}],
        "tbd_list": [
            {"id": "TBD-001", "question": "Which payment provider should be used?", "status": "OPEN", "section": "2.7"}
        ],
        "traceability": [
            {
                "srs_requirement_id": "FR-ORD-001",
                "source_requirement_ids": ["req-1"],
                "evidence": [{"quote": "create orders"}],
            }
        ],
        "sections": [
            {"id": "2.5", "title": "2.5 Constraints", "blocks": [
                {"type": "list", "items": [{"text": "Budget is Rs 50,000", "status": "CONFIRMED"}]}
            ]},
            {"id": "2.7", "title": "2.7 Assumptions", "blocks": [
                {"type": "list", "items": [
                    {"text": "Store staff own orders.", "status": "CLIENT_CONFIRMED"},
                    {"text": "Email provider TBD", "status": "TBD"},
                ]}
            ]},
            {"id": "4", "title": "4. System Features", "blocks": []},
        ],
    }
    project = SimpleNamespace(name="Order portal", project_type="Web app", description="Tracks orders")
    srs = SimpleNamespace(id="srs-1", version=1)
    return pg._project_context(project, srs, content)


def test_prompt_context_separates_confirmed_scope_and_exclusions() -> None:
    ctx = _ctx()
    confirmed_ids = [fr["id"] for fr in ctx["functional_requirements"]]
    assert confirmed_ids == ["FR-ORD-001"]
    assert [item["id"] for item in ctx["out_of_scope_requirements"]] == ["FR-PAY-002", "EXC-001"]
    out_text = " | ".join(item["statement"] for item in ctx["out_of_scope_requirements"])
    assert "Cash on delivery" in out_text and "Guest checkout" in out_text
    assert ctx["unconfirmed_requirements"] and ctx["unconfirmed_requirements"][0]["id"] == "FR-ORD-003"
    assert ctx["traceability"] and ctx["traceability"][0]["requirement_id"] == "FR-ORD-001"
    assert ctx["traceability"][0]["evidence_quotes"] == ["create orders"]
    assert ctx["assumptions"] and all("TBD" not in a["status"] for a in ctx["assumptions"])
    assert ctx["confirmed_constraints"] == ["Budget is Rs 50,000"]


def test_group_prompt_contains_confirmed_scope_exclusions_and_open_decisions() -> None:
    ctx = _ctx()
    project = SimpleNamespace(name="Order portal", project_type="Web app", description="Tracks orders")
    content = pg.build_group_content(4, "Frontend and API integration", ctx, project, 1)
    text = content["prompt_text"]
    assert "FR-ORD-001" in text and "Customer creates orders" in text
    assert any("Guest checkout" in item for item in content["exclusions"])
    assert "Guest checkout" in text and "Cash on delivery" in text
    assert any("Cash on delivery" in item for item in content["exclusions"])
    # Excluded/unconfirmed requirements are not listed as confirmed in-scope work.
    in_scope = "\n".join(content["scope"])
    assert "Customer creates orders" in in_scope
    assert "Guest checkout" not in in_scope
    assert "Orders sync to ERP" not in in_scope
    # TBD / unconfirmed decisions appear as unresolved, not as confirmed requirements.
    open_text = "\n".join(content["open_decisions"])
    assert "TBD-001" in open_text and "payment provider" in open_text.lower()
    assert "FR-ORD-003" in open_text and "TBD" in open_text
    # Traceability section carries source requirement ID and exact evidence quote.
    assert "req-1" in text and "create orders" in text
    assert "Assumptions and dependencies" in text
    # Deterministic prompt text for identical inputs.
    again = pg.build_group_content(4, "Frontend and API integration", ctx, project, 1)
    assert again["prompt_text"] == text
