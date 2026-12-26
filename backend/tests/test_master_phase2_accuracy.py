"""Phase 2 accuracy regressions.

These tests exercise general, data-driven rules (payment scope, local currency,
content ownership, conditional capabilities, notification consolidation,
actor-duty deduplication, and domain-decision gating) on short briefs. They do
not hardcode dataset ids or expected gold labels beyond semantic invariants.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.services import rules
from app.services.pipeline import analyze

BACKEND = Path(__file__).resolve().parents[1]
RESULTS = BACKEND / "evaluations" / "results"


def _missing(result: dict) -> list[dict]:
    return [r for r in result["requirements"] if r.get("status") == "missing"]


def _missing_text(result: dict) -> str:
    return " ".join(r.get("statement", "").lower() for r in _missing(result))


def _questions(result: dict) -> str:
    return " ".join(q.get("text", "").lower() for q in result.get("questions", []))


def _confirmed_statements(result: dict) -> list[str]:
    return [
        r.get("statement", "")
        for r in result["requirements"]
        if r.get("status") == "confirmed" and not r.get("exclusion")
    ]


RESTAURANT = (
    "We need a restaurant website for our family restaurant. Customers can browse the menu and "
    "book a table online. Online ordering should be available only if the kitchen is open; "
    "otherwise show a message. We have not decided who will write the food descriptions. "
    "Launch by 15 March."
)

RETAIL_LOCAL = (
    "We want an online store for our handmade jewellery business. Shoppers can browse products, "
    "add items to the shopping cart and pay online. We do not want guest checkout; customers "
    "must create an account before ordering. The payment gateway will be PhonePe. Delivery "
    "should be within 12 days. Budget is Rs 80,000. We also need a customer review page."
)

SCHOOL_EXCLUDED_PAYMENT = (
    "We need a school management system for a CBSE school. Teachers mark attendance every "
    "morning and upload exam results. Parents should receive an SMS alert if a student is "
    "absent. The school does not want online fee payment in phase one. Launch within 45 days."
)

MIXED_SCHOOL = (
    "School management system chahiye. Teachers attendance mark karenge aur results upload "
    "karenge. Students results dekh sakenge. Parents ko SMS notification milega. Admin ko "
    "courses aur reports manage karna hai. Fee payment nahi chahiye. Course 60 din me launch "
    "karna hai."
)

MIXED_RETAIL = (
    "We need an online store for our kirana shop. Customers login karein aur products browse "
    "karein. Admin products manage karega. Payment Razorpay se hoga. Home delivery chahiye "
    "within 3 days. Customers ko order tracking chahiye."
)


def test_excluded_or_open_payment_scope_does_not_trigger_payment_questions() -> None:
    result = analyze(SCHOOL_EXCLUDED_PAYMENT, "School", "Asha")
    missing = _missing_text(result)
    assert "notification channel" in missing
    assert "provider" not in missing
    assert "currencies" not in missing
    assert "refund" not in missing
    assert rules.payment_in_scope("फीस ऑनलाइन भुगतान नहीं चाहिए") is False
    assert rules.payment_in_scope("Customers pay online at checkout") is True


def test_payment_networks_only_brief_does_not_trigger_provider_or_refund() -> None:
    text = (
        "Create a mobile banking application. Customers should check balances, view "
        "transaction history and transfer money. The app should use fingerprint login. "
        "We have not finalized the supported payment networks."
    )
    result = analyze(text, "Banking", "Client")
    missing = _missing_text(result)
    assert "payment networks" in missing
    assert "provider" not in missing
    assert "currencies" not in missing
    assert "refund" not in missing


def test_single_currency_context_suppresses_multi_currency_question() -> None:
    assert rules.single_currency_context("Budget is Rs 80,000 for our kirana shop") is True
    assert rules.single_currency_context(
        "We serve international customers paying in USD and EUR"
    ) is False
    result = analyze(RETAIL_LOCAL, "Jewellery", "Client")
    assert "currency" not in _missing_text(result)
    assert "currencies" not in _questions(result)


def test_explicit_open_content_ownership_survives_quality_repair() -> None:
    result = analyze(RESTAURANT, "Restaurant", "Client")
    missing_items = _missing(result)
    statements = " ".join(r.get("statement", "").lower() for r in missing_items)
    assert "descriptions" in statements
    questions = _questions(result)
    assert "descriptions and content" in questions
    findings = [
        f for f in result["findings"]
        if f.get("type") == "missing_decision" and "descriptions" in (f.get("title") or "").lower()
    ]
    assert findings, "explicitly open content ownership must remain a missing-decision finding"
    # Explicit launch date answers the deadline decision.
    assert "deadline" not in _missing_text(result)
    assert rules._EXPLICIT_CONTENT_OPEN.search(
        "The client will write the food descriptions."
    ) is None


def test_conditional_availability_attaches_to_capability_not_constraint() -> None:
    result = analyze(RESTAURANT, "Restaurant", "Client")
    assert not any(
        (r.get("statement") or "").lower().startswith("condition:")
        for r in result["requirements"]
    )
    ordering = [
        r for r in result["requirements"]
        if (r.get("statement") or "").lower() == "online ordering"
    ]
    assert ordering, _confirmed_statements(result)
    assert "kitchen is open" in (ordering[0].get("condition") or "").lower()
    assert ordering[0].get("quote") in RESTAURANT


def test_ecommerce_guest_checkout_and_refund_decisions_are_gated() -> None:
    retail = analyze(RETAIL_LOCAL, "Jewellery", "Client")
    missing = _missing_text(retail)
    assert "guest checkout" not in missing
    assert "cancellation" not in missing
    assert "product names" in missing or "content" in missing

    marketplace = analyze(
        "Create an online shopping platform for handmade products from small local sellers. "
        "Customers browse products, add items to the cart, place orders and track delivery. "
        "Sellers add products, update prices and manage stock.",
        "CraftCart",
        "Client",
    )
    market_missing = _missing_text(marketplace)
    for expected in ("payment methods", "seller", "delivery", "shipping", "commission", "inventory"):
        assert expected in market_missing, (expected, market_missing)

    mixed = analyze(MIXED_RETAIL, "Kirana", "Client")
    mixed_missing = _missing_text(mixed)
    assert "refund" in mixed_missing
    assert "failed-payment" not in mixed_missing
    assert "currencies" not in mixed_missing


def test_paraphrased_ecommerce_briefs_yield_same_missing_decisions() -> None:
    variants = [
        "Build an online store with customer accounts, product search and checkout.",
        "We need a shopping website where people can make accounts, find products and buy things.",
        "Create an e-commerce platform. Customers must be able to register, search for items "
        "and complete purchases.",
    ]
    missing_sets = [
        {r["statement"].lower() for r in _missing(analyze(text, "Store", "Client"))}
        for text in variants
    ]
    assert all(s == missing_sets[0] for s in missing_sets), missing_sets


def test_actor_duty_replaces_duplicate_generic_feature() -> None:
    result = analyze(MIXED_SCHOOL, "School", "Client")
    confirmed = " ".join(_confirmed_statements(result))
    assert "Course management" not in confirmed
    assert "Reporting and analytics" not in confirmed
    duties = [
        r for r in result["requirements"]
        if r.get("actor_action") and r.get("actor") == "Admin" and r.get("action") == "manage"
    ]
    assert {r.get("object") for r in duties} >= {"courses", "reports"}
    # The notification echo is consolidated into one requirement.
    notifications = [
        r for r in result["requirements"]
        if r.get("category") == "notifications"
        and r.get("status") == "confirmed"
        and not r.get("exclusion")
    ]
    assert len(notifications) == 1
    assert "sms" in (notifications[0].get("statement") or "").lower()


def test_mixed_payment_provider_is_preferred_over_generic_online_payments() -> None:
    result = analyze(MIXED_RETAIL, "Kirana", "Client")
    confirmed = _confirmed_statements(result)
    assert any("Razorpay" in s for s in confirmed), confirmed
    assert not any(s.strip().lower() == "online payments" for s in confirmed), confirmed
    assert any(s.strip().lower() == "customer login" for s in confirmed), confirmed


def test_round3_eval_results_show_phase2_improvement() -> None:
    current = json.loads((RESULTS / "round3_eval_results.json").read_text(encoding="utf-8"))
    baseline = json.loads(
        (RESULTS / "history" / "2026-12-25_round3_baseline_eval_results.json").read_text(
            encoding="utf-8"
        )
    )
    now = current["pipeline"]["briefs"]
    before = baseline["pipeline"]["briefs"]
    assert now["extraction"]["f1"] >= 0.95
    assert now["extraction"]["f1"] > before["extraction"]["f1"]
    assert now["missing_decisions"]["recall"] == 1.0
    assert now["missing_decisions"]["f1"] > before["missing_decisions"]["f1"]
    assert now["exclusions"]["negated_as_confirmed_errors"] == 0
    assert now["conditions"]["recall"] == 1.0
    assert now["evidence_integrity"]["match_rate"] == 1.0
    assert current["pipeline"]["scope_changes"]["classification"]["f1"] == 1.0
