"""Regression tests for the problem-statement audit fixes.

Covers deterministic extraction of responsibilities, explicit constraints,
prohibitions, named pages, calendar hand-off versus launch dates, tentative
wording, confirmed-only checklists and de-duplicated prioritised questions.
"""

from __future__ import annotations

from app.services.brief import compose_brief
from app.services.pipeline import analyze

DETAILED = (
    "We need a 5-page website for our bakery: Home, About, Menu, Gallery and Contact. "
    "Visitors should be able to browse the menu, view the gallery and send a message through the contact form. "
    "The site must use WordPress and load in under 3 seconds on mobile. "
    "The client will provide all text and photos by 15 March 2026. "
    "The first release must launch by 30 April 2026. "
    "The developer is responsible for design, development and hosting setup. "
    "The client is responsible for content and final approval. Budget is $5,000."
)
EXPLICIT = (
    "Build a customer portal with two roles: admin and customer. "
    "Customers can log in, view invoices and download PDFs. Admins can create invoices and see payments. "
    "Do not store credit card details on our servers; payments must go through Stripe. "
    "The system must be accessible to screen readers. "
    "The deadline is 30 June 2026. We will provide the logo and brand colours. "
    "The agency is responsible for development and testing; our team is responsible for user training."
)
DEADLINE = (
    "We need a mobile app for booking haircuts. Client provides the salon list and photos. "
    "Developer must deliver on 1 August 2026. Include push notifications and Google Maps. Use Flutter."
)
EMAIL = (
    "Hi, we need a modern website quickly for our startup. It should have a few pages and look simple. "
    "We also need an online booking feature maybe. Our budget is limited. Please send a quote by Friday. "
    "I think the designer will write the text, not sure."
)


def _statements(result: dict, status: str) -> str:
    return " | ".join(r["statement"].lower() for r in result["requirements"] if r.get("status") == status)


def _unclear(result: dict) -> list[dict]:
    return [r for r in result["requirements"] if r.get("status") == "unclear"]


def test_detailed_brief_keeps_handoff_and_launch_dates_separate_and_lists_pages():
    result = analyze(DETAILED, "Bakery")
    assert not any(f.get("type") == "conflict" for f in result["findings"])
    confirmed = _statements(result, "confirmed")
    for expected in (
        "client provides all text",
        "client provides photos by 15 march 2026",
        "date: 30 april 2026",
        "home page",
        "about page",
        "menu page",
        "contact page",
        "5 pages",
        "use wordpress",
        "load in under 3 seconds on mobile",
        "development team is responsible for design",
    ):
        assert expected in confirmed, (expected, confirmed)
    missing = _statements(result, "missing")
    assert "page and screen inventory" not in missing, missing

    brief = result["brief"]
    checklist = brief["deliverables_checklist"].lower()
    assert "home page" in checklist and "contact page" in checklist
    assert "date:" not in checklist
    assert "budget" not in checklist
    assert "use wordpress" not in checklist
    assert "load in under 3 seconds" not in checklist
    responsibilities = brief["responsibilities"].lower()
    assert "client provides all text" in responsibilities
    assert "development team is responsible for design" in responsibilities


def test_conflicting_launch_dates_are_still_reported():
    result = analyze(
        "Build a website. Launch by 10 January 2027. It must also go live by 20 February 2027.",
        "Conflict",
    )
    conflicts = [f for f in result["findings"] if f.get("type") == "conflict"]
    assert conflicts, result["findings"]
    quotes = [ev.get("quote") for ev in conflicts[0]["evidence"]]
    assert "by 10 January 2027" in quotes and "by 20 February 2027" in quotes


def test_explicit_constraints_prohibitions_and_responsibilities():
    result = analyze(EXPLICIT, "Portal")
    confirmed = _statements(result, "confirmed")
    for expected in (
        "payment provider: stripe",
        "be accessible to screen readers",
        "agency is responsible for development",
        "agency is responsible for testing",
        "our team is responsible for user training",
        "our team provides the logo",
        "our team provides brand colours",
    ):
        assert expected in confirmed, (expected, confirmed)
    assert "we provides" not in confirmed

    excluded = [r for r in result["requirements"] if r.get("exclusion")]
    assert any("store credit card details on our servers" in r["statement"].lower() for r in excluded)
    assert "do not store credit card details" not in confirmed
    brief = result["brief"]
    assert "excluded: store credit card details on our servers" in brief["out_of_scope"].lower()
    assert "store credit card details" not in brief["confirmed_scope"].lower()

    checklist = brief["deliverables_checklist"].lower()
    assert "customer login" in checklist
    assert "payment provider: stripe" in checklist
    assert "date: 30 june 2026" not in checklist
    assert "our team provides the logo" not in checklist
    assert "agency is responsible for development" not in checklist
    assert "customer role" not in checklist
    responsibilities = brief["responsibilities"].lower()
    assert "our team is responsible for user training" in responsibilities
    assert "customer login" not in responsibilities


def test_mobile_provider_tech_and_responsibility_phrases_are_extracted():
    result = analyze(DEADLINE, "Salon app")
    confirmed = _statements(result, "confirmed")
    for expected in (
        "client provides the salon list",
        "client provides photos",
        "mobile application",
        "google maps integration",
        "use flutter",
    ):
        assert expected in confirmed, (expected, confirmed)
    brief = result["brief"]
    checklist = brief["deliverables_checklist"].lower()
    assert "google maps integration" in checklist
    assert "use flutter" not in checklist
    assert "date: 1 august 2026" not in checklist
    assert "client provides the salon list" not in checklist
    assert "client provides the salon list" in brief["responsibilities"].lower()


def test_uncertainty_cues_keep_tentative_scope_unclear_and_out_of_confirmed_brief():
    result = analyze(EMAIL, "Startup site")
    confirmed = _statements(result, "confirmed")
    assert "booking" not in confirmed, confirmed
    assert "send a quote" not in confirmed, confirmed
    unclear = _unclear(result)
    assert any(r.get("quote") == "booking" for r in unclear)

    brief = result["brief"]
    assert "booking and scheduling" not in brief["confirmed_scope"].lower()
    assert "booking and scheduling" not in brief["deliverables_checklist"].lower()
    assert "booking and scheduling" in brief["open_decisions"].lower()
    assert "send a quote" not in brief["deliverables_checklist"].lower()

    questions = result["questions"]
    texts = [q["text"].lower() for q in questions]
    assert any("pages or screens" in text for text in texts)
    assert not any("measurable acceptance criterion" in text for text in texts)
    assert sum(("launch" in text or "deadline" in text) for text in texts) == 1, texts
    ranks = [q.get("priority_num", 9) for q in questions]
    assert ranks == sorted(ranks)


def test_brief_checklist_is_confirmed_deliverables_only_and_keeps_answered_decisions():
    requirements = [
        {
            "id": "r1", "statement": "Record income", "status": "confirmed",
            "evidence_status": "evidence_backed", "type": "feature", "category": "feature",
            "quote": "record income",
        },
        {
            "id": "r2", "statement": "Date: 30 June 2026", "status": "confirmed",
            "evidence_status": "evidence_backed", "type": "date", "category": "timeline",
            "quote": "30 June 2026",
        },
        {
            "id": "r3", "statement": "Use WordPress", "status": "confirmed",
            "evidence_status": "evidence_backed", "type": "constraint", "category": "constraint",
            "quote": "Use WordPress",
        },
        {
            "id": "r4", "statement": "Customer role", "status": "confirmed",
            "evidence_status": "evidence_backed", "type": "responsibility", "category": "roles",
            "quote": "customer",
        },
        {
            "id": "r5", "statement": "Customer login", "status": "confirmed",
            "evidence_status": "evidence_backed", "type": "feature", "category": "user_auth",
            "quote": "customer login",
        },
        {
            "id": "r6", "statement": "Currency and locale for the first release", "status": "confirmed",
            "evidence_status": "human_approved", "type": "decision", "category": "personal_finance",
            "quote": None, "resolution_source": "question_answer",
        },
        {
            "id": "r7", "statement": "Budget rules", "status": "missing",
            "evidence_status": "needs_confirmation", "type": "decision", "category": "personal_finance",
            "quote": None,
        },
    ]
    brief = compose_brief("Budget app", "Client", requirements, [], {"scope_confidence": 50})
    checklist = brief["deliverables_checklist"]
    assert "- [ ] Record income" in checklist
    assert "- [ ] Customer login" in checklist
    assert "- [ ] Currency and locale for the first release" in checklist
    for excluded in ("Date: 30 June 2026", "Use WordPress", "Customer role", "Budget rules"):
        assert excluded not in checklist, excluded
    responsibilities = brief["responsibilities"]
    assert "- Customer role" in responsibilities
    assert "Customer login" not in responsibilities
    assert "Budget rules — To be confirmed" in brief["open_decisions"]
