"""Regression tests for live-audit findings on the three primary prompts.

These tests assert semantic, data-driven behaviour (domain selection, atomic
requirements, conflicts, exclusions and relevant decisions) without pinning a
single generated sentence.
"""

from __future__ import annotations

from app.services.pipeline import analyze

LIVE_001 = (
    "I want to create a website for my college project assessment. Students should be able to "
    "register, create a team, submit their project title, abstract, technology stack, GitHub "
    "repository link and final report PDF. Faculty evaluators should be able to view assigned "
    "projects, evaluate submissions using a marking rubric, add comments and request "
    "corrections. Students should be able to see their marks and feedback. The admin should "
    "manage departments, students, faculty evaluators, project deadlines and final results. "
    "The website should be modern, secure, easy to use and work properly on mobile phones. "
    "I want the first version ready before the next semester assessment."
)

LIVE_002 = (
    "Create a simple and attractive website for managing college events. "
    "It should be fast and easy for everyone."
)

LIVE_003 = (
    "Build a student attendance website. Teachers should record attendance every day. "
    "The first message says the system must support student login, but later the client says "
    "students must not log in and should only view attendance through a public roll-number "
    "page. The project must launch in 20 days, but the same request also says final delivery "
    "is 45 days from approval. Do not include facial recognition or GPS tracking in the first "
    "release."
)


def test_conflicting_absolute_calendar_deadlines_are_flagged():
    brief = (
        "Build a campus event management platform. The site must be live by 10 January 2027 "
        "and also by 20 February 2027. Students can register for events."
    )
    result = analyze(brief)
    conflicts = [f for f in result["findings"] if f.get("type") == "conflict"]
    assert conflicts, "two different absolute 'by' deadlines must raise a conflict"
    quotes = " ".join(e.get("quote", "") for f in conflicts for e in f.get("evidence", []))
    assert "10 January 2027" in quotes and "20 February 2027" in quotes
    date_reqs = [r for r in result["requirements"] if r.get("type") == "date"]
    assert len(date_reqs) >= 2
    assert all(r.get("conflict_flag") and r.get("status") != "confirmed" for r in date_reqs)


def test_distinct_milestone_dates_are_not_treated_as_a_conflict():
    brief = (
        "Build a reporting portal. Kickoff meeting is on 10 January 2027. "
        "The finished portal must be delivered by 20 February 2027."
    )
    result = analyze(brief)
    conflicts = [f for f in result["findings"] if f.get("type") == "conflict"]
    assert not conflicts, "a milestone date plus a delivery deadline is not a conflict"


def _confirmed(result: dict) -> list[dict]:
    return [
        r for r in result["requirements"]
        if r.get("status") == "confirmed" and not r.get("exclusion")
    ]


def _confirmed_text(result: dict) -> str:
    return " ".join(r.get("statement", "") for r in _confirmed(result)).lower()


def _unclear(result: dict) -> list[dict]:
    return [
        r for r in result["requirements"]
        if r.get("status") == "unclear" and not r.get("exclusion")
    ]


def _missing_text(result: dict) -> str:
    return " ".join(
        r.get("statement", "") for r in result["requirements"] if r.get("status") == "missing"
    ).lower()


def _questions_text(result: dict) -> str:
    return " ".join(q.get("text", "") for q in result.get("questions", [])).lower()


def _assert_quote_offsets(result: dict, raw: str) -> None:
    for req in result["requirements"]:
        quote = req.get("quote")
        if not quote:
            continue
        assert raw[req["start_char"]:req["end_char"]] == quote
        for evidence in req.get("evidence") or []:
            if evidence.get("quote") and isinstance(evidence.get("start"), int):
                assert raw[evidence["start"]:evidence["end"]] == evidence["quote"]
    for finding in result["findings"]:
        for evidence in finding.get("evidence") or []:
            if evidence.get("quote") and isinstance(evidence.get("start"), int):
                assert raw[evidence["start"]:evidence["end"]] == evidence["quote"]


def test_live001_college_project_assessment_domain_extraction_and_decisions() -> None:
    result = analyze(LIVE_001, "LIVE-001", "Synthetic College Client")
    profile = result["project_profile"]
    domain_keys = {item["key"] for item in profile.get("domains", [])}
    assert "education_assessment" in domain_keys, profile
    assert profile.get("primary_domain") == "Education / project assessment"

    confirmed = _confirmed_text(result)
    for concept in (
        "college project assessment website",
        "student registration",
        "team",
        "project title",
        "abstract",
        "technology stack",
        "github repository link",
        "final report pdf",
        "assigned projects",
        "marking rubric",
        "comments",
        "corrections",
        "marks",
        "feedback",
        "departments",
        "project deadlines",
        "final results",
        "mobile",
    ):
        assert concept in confirmed, (concept, confirmed)
    assert "reporting and analytics" not in confirmed, confirmed

    unclear_quotes = " ".join((r.get("quote") or "").lower() for r in _unclear(result))
    for phrase in ("modern", "secure", "easy", "before the next semester assessment"):
        assert phrase in unclear_quotes, (phrase, unclear_quotes)
    assert "before the next semester assessment" not in confirmed

    missing = _missing_text(result)
    questions = _questions_text(result)
    for expected in (
        "deadline", "rubric", "team", "faculty", "file", "revision",
        "marks", "authentication", "notification", "retention",
    ):
        assert expected in missing, (expected, missing)
        assert expected in questions or any(
            expected in (m.get("question") or "") for m in result["requirements"]
        ), (expected, questions)
    combined = f"{missing} {questions}"
    for forbidden in ("currency", "shipping", "gps", "supplier", "refund", "payment gateway"):
        assert forbidden not in combined, (forbidden, combined)

    deps = result.get("dependencies", [])
    assert any(
        "rubric" in (d.get("from_requirement") or "").lower()
        and "rubric" in (d.get("to_decision") or "").lower()
        for d in deps
    ), deps
    _assert_quote_offsets(result, LIVE_001)


def test_live002_vague_college_events_uses_event_decisions_not_generic_pages() -> None:
    result = analyze(LIVE_002, "LIVE-002", "Synthetic Events Client")
    profile = result["project_profile"]
    domain_keys = {item["key"] for item in profile.get("domains", [])}
    assert "college_events" in domain_keys, profile

    confirmed = _confirmed_text(result)
    assert "college event management website" in confirmed
    for invented in ("registration", "payment", "ticket", "dashboard", "login"):
        assert invented not in confirmed, confirmed

    unclear_quotes = {(r.get("quote") or "").lower() for r in _unclear(result)}
    assert {"simple", "attractive", "fast", "easy"} <= unclear_quotes, unclear_quotes

    missing = _missing_text(result)
    questions = _questions_text(result)
    for expected in (
        "event types", "audience", "capabilities", "organizer", "registration",
        "capacity", "notification", "venue",
    ):
        assert expected in missing, (expected, missing)
        assert expected in questions, (expected, questions)
    assert "page and screen inventory" not in missing
    combined = f"{missing} {questions}"
    for forbidden in ("currency", "shipping", "gps", "guitar", "parcel", "invoice", "refund"):
        assert forbidden not in combined, (forbidden, combined)
    _assert_quote_offsets(result, LIVE_002)


def test_live003_conflicts_exclusions_and_public_attendance_view() -> None:
    result = analyze(LIVE_003, "LIVE-003", "Synthetic Attendance Client")
    conflicts = [f for f in result["findings"] if f.get("type") == "conflict"]
    assert len(conflicts) >= 2, conflicts

    login_conflicts = [f for f in conflicts if "login" in (f.get("title") or "").lower()]
    assert login_conflicts, conflicts
    login_quotes = " ".join(e.get("quote", "").lower() for e in login_conflicts[0]["evidence"])
    assert "student login" in login_quotes and "not log in" in login_quotes, login_quotes

    deadline_conflicts = [
        f for f in conflicts if "day" in (f.get("title") or "").lower()
    ]
    assert deadline_conflicts, conflicts
    deadline_quotes = " ".join(e.get("quote", "").lower() for e in deadline_conflicts[0]["evidence"])
    assert "20 days" in deadline_quotes and "45 days" in deadline_quotes, deadline_quotes

    login_reqs = [
        r for r in result["requirements"]
        if "login" in (r.get("statement") or "").lower() and not r.get("exclusion")
    ]
    assert login_reqs, result["requirements"]
    assert all(r["status"] == "unclear" and r["conflict_flag"] for r in login_reqs), login_reqs

    date_reqs = [
        r for r in result["requirements"]
        if r.get("type") == "date" and any(days in (r.get("quote") or "") for days in ("20 days", "45 days"))
    ]
    assert len(date_reqs) >= 2, date_reqs
    assert all(r["status"] == "unclear" and r["conflict_flag"] for r in date_reqs), date_reqs

    excluded = [r for r in result["requirements"] if r.get("exclusion")]
    excluded_text = " ".join((r.get("statement") or "").lower() for r in excluded)
    assert "facial recognition" in excluded_text, excluded
    assert "gps tracking" in excluded_text, excluded
    assert "view attendance" not in excluded_text, excluded
    assert all("customer views attendance" not in (r.get("statement") or "").lower() for r in excluded)

    confirmed = _confirmed_text(result)
    assert "facial recognition" not in confirmed
    assert "gps tracking" not in confirmed
    assert "student login" not in confirmed
    assert "view attendance" in confirmed or "views attendance" in confirmed
    assert any(
        "view attendance" in (r.get("quote") or "").lower()
        and "public roll-number page" in (r.get("quote") or "").lower()
        for r in _confirmed(result)
    ), _confirmed(result)

    brief = result["brief"]
    assert "facial recognition" in (brief.get("out_of_scope") or "").lower()
    assert "gps tracking" in (brief.get("out_of_scope") or "").lower()
    assert "facial recognition" not in (brief.get("confirmed_scope") or "").lower()
    assert "student login" not in (brief.get("confirmed_scope") or "").lower()

    questions = _questions_text(result)
    assert "login" in questions and ("timeline" in questions or "deadline" in questions or "day" in questions)
    for unrelated in ("guitar", "payment", "shipping", "ecommerce", "e-commerce", "delivery route"):
        assert unrelated not in questions, (unrelated, questions)
    _assert_quote_offsets(result, LIVE_003)


def test_domain_profiles_do_not_false_positive_on_unrelated_briefs() -> None:
    unrelated = analyze(
        "Create a simple website for a neighbourhood bakery with an online menu. "
        "Customers should view the menu and book a table.",
        "Bakery",
        "Client",
    )
    assert "college_events" not in {d["key"] for d in unrelated["project_profile"].get("domains", [])}
    assert "education_assessment" not in {d["key"] for d in unrelated["project_profile"].get("domains", [])}
    assert "event types" not in _missing_text(unrelated)
    assert "marking rubric" not in _missing_text(unrelated)


def test_live014_multilingual_feedback_word_does_not_create_fee_payment() -> None:
    """The English word "feedback" must not be read as a "fee" payment request.

    Regression for the live-browser LIVE-014 multilingual run: the unbounded
    ``fees?`` alternative in the multilingual lexicon matched the substring
    "fee" inside "feedback" and marked "Fee payment" as confirmed scope.
    """
    text = (
        "मुझे एक college project assessment website चाहिए. Students should be able to register, "
        "create a team and submit their project title and abstract. Faculty should evaluate "
        "submissions using a marking rubric and give feedback. The website should be secure and "
        "easy to use on mobile."
    )
    result = analyze(text, "LIVE-014", "Synthetic Bilingual Client")
    import re as _re

    fee_reqs = [
        r for r in result["requirements"]
        if _re.search(r"\bfees?\b|\bpayments?\b", (r.get("statement") or "").lower())
    ]
    assert fee_reqs == [], fee_reqs
    feedback_reqs = [
        r for r in result["requirements"]
        if "feedback" in (r.get("statement") or "").lower()
    ]
    assert feedback_reqs, result["requirements"]
    assert all((r.get("quote") or "").lower() != "fee" for r in result["requirements"])
    _assert_quote_offsets(result, text)


def test_multilingual_english_substrings_do_not_trigger_unrelated_features() -> None:
    """Word boundaries: "information" is not Notifications, "reported" is not Reporting."""
    text = (
        "मुझे एक college website चाहिए. Students should see information about courses, "
        "issues should be reported to the admin and students should register."
    )
    result = analyze(text, "SUBSTR", "Synthetic Client")
    confirmed = _confirmed_text(result)
    assert "notifications" not in confirmed, confirmed
    assert "reporting and analytics" not in confirmed, confirmed
    assert all((r.get("quote") or "").lower() not in {"inform", "report"} for r in result["requirements"])
    _assert_quote_offsets(result, text)


def test_multilingual_real_fee_report_notification_result_mentions_still_extract() -> None:
    """Word-boundary fix must not stop genuine mentions from being extracted."""
    fee_text = "College management website. Students should pay fees online. Parents ko attendance dikhni chahiye."
    fee_result = analyze(fee_text, "FEES", "Synthetic Client")
    assert "fee payment" in _confirmed_text(fee_result), _confirmed_text(fee_result)
    _assert_quote_offsets(fee_result, fee_text)

    report_text = "College management website. Admin should download reports and students should register."
    report_result = analyze(report_text, "REPORTS", "Synthetic Client")
    assert "reporting and analytics" in _confirmed_text(report_result), _confirmed_text(report_result)
    _assert_quote_offsets(report_result, report_text)

    notify_text = "College management website. Students should receive notifications and register."
    notify_result = analyze(notify_text, "NOTIFY", "Synthetic Client")
    assert "notifications" in _confirmed_text(notify_result), _confirmed_text(notify_result)
    _assert_quote_offsets(notify_result, notify_text)

    result_text = "College management website. Students should see exam results and register."
    result_result = analyze(result_text, "RESULTS", "Synthetic Client")
    assert "exam results" in _confirmed_text(result_result), _confirmed_text(result_result)
    _assert_quote_offsets(result_result, result_text)
