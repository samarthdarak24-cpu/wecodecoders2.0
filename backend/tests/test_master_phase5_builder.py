"""Phase 5 App Builder semantic tests: confirmed scope, escaping, plan gating metadata."""

from __future__ import annotations

import json
from types import SimpleNamespace

from app.services import app_builder


def _fixtures():
    project = SimpleNamespace(
        id="proj-1",
        name='Order <script>alert(1)</script> "Portal" & Co',
        slug="order-portal",
        description="Tracks </p><script>alert(2)</script> orders & returns",
        project_type="Web app",
    )
    baseline = SimpleNamespace(id="base-1", version=2)
    content = {
        "functional_requirements": [
            {
                "id": "FR-ORD-001",
                "statement": "Customer creates orders",
                "status": "CONFIRMED",
                "source_requirement_ids": ["req-1"],
            },
            {
                "id": "FR-ORD-002",
                "statement": "Admin <img src=x onerror=alert(3)> updates order status",
                "status": "CONFIRMED",
                "source_requirement_ids": ["req-2"],
            },
        ],
        "exclusions": [{"text": "Guest checkout", "status": "NOT_APPLICABLE"}],
        "tbd_list": [{"id": "TBD-001", "question": "Which payment provider should be used?"}],
    }
    srs = SimpleNamespace(id="srs-1", version=3, content_json=json.dumps(content))
    plan = {
        "requirement_map": [
            {"fr_id": "FR-ORD-001", "test_strategy": "automated API/template tests"},
            {"fr_id": "FR-ORD-002", "test_strategy": "manual acceptance procedure required"},
        ]
    }
    return project, baseline, srs, plan, content


def test_build_plan_contains_only_confirmed_scope_and_surfaces_blockers() -> None:
    project, baseline, srs, plan, content = _fixtures()
    payload = app_builder._build_plan_payload(None, project, baseline, srs, [])
    assert payload["approved"] is False
    mapped_ids = [row["fr_id"] for row in payload["requirement_map"]]
    assert mapped_ids == ["FR-ORD-001", "FR-ORD-002"]
    statements = " ".join(row["statement"] for row in payload["requirement_map"])
    assert "Guest checkout" not in statements
    assert any(b["id"] == "TBD-001" for b in payload["blockers"])
    assert payload["baseline_id"] == "base-1" and payload["srs_id"] == "srs-1"
    assert all(p["requirement_ids"] and p["requirement_ids"][0].startswith("FR-") for p in payload["pages"])


def test_generated_files_escape_untrusted_text_and_omit_exclusions() -> None:
    project, baseline, srs, plan, content = _fixtures()
    files = app_builder._build_files(project, baseline, srs, plan)
    for required in (
        "package.json", "server.js", "lib/app.js", "public/index.html",
        "public/app.js", "tests/app.test.js", "project.config.json",
        "srs_traceability.json", "README.md",
    ):
        assert required in files, required

    html = files["public/index.html"]
    assert "<script>alert(1)</script>" not in html
    assert "<script>alert(2)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "&lt;/p&gt;&lt;script&gt;alert(2)&lt;/script&gt;" in html
    assert "__PROJECT_NAME__" not in html and "__PROJECT_DESCRIPTION__" not in html

    config = json.loads(files["project.config.json"])
    assert config["features"] == [
        "Customer creates orders",
        "Admin <img src=x onerror=alert(3)> updates order status",
    ]
    assert config["requirementIds"] == ["FR-ORD-001", "FR-ORD-002"]
    assert not any("Guest checkout" in f for f in config["features"])
    assert config["baselineVersion"] == 2 and config["srsVersion"] == 3

    trace = json.loads(files["srs_traceability.json"])
    assert [r["fr_id"] for r in trace["requirements"]] == ["FR-ORD-001", "FR-ORD-002"]
    assert [r["source_requirement_ids"] for r in trace["requirements"]] == [["req-1"], ["req-2"]]
    assert trace["requirements"][0]["test_strategy"].startswith("automated")

    package = json.loads(files["package.json"])
    assert package["private"] is True and "start" in package["scripts"]
    assert files["data/db.json"].strip() == json.dumps({"items": []}, indent=2)
