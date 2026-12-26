"""Round 3 Improvement 2 — domain-aware & multilingual intelligence tests.

Covers language/script detection (English, Hindi, Marathi, Hinglish), domain
profiles with user confirm/override, atomic splitting of coordinated features
and actor duties, actor -> action -> object attachments in all supported
languages, conditions and explicit exclusions (negation), exact original-text
quotes/offsets, language-aware clarification questions with honest fallback, and
verification that the evaluation results file matches a fresh recomputation.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services import assumption_firewall, brief as brief_service, multilingual, polarity
from app.services.pipeline import analyze

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

EN_SCHOOL = (
    "We need a school management system for a CBSE school. "
    "Teachers mark attendance every morning and upload exam results. "
    "Students view their results online. "
    "Admin manages students, teachers and timetables. "
    "Parents should receive an SMS alert if a student is absent. "
    "The school does not want online fee payment in phase one. "
    "Launch within 45 days."
)
EN_RETAIL = (
    "We want an online store for our handmade jewellery business. "
    "Shoppers can browse products, add items to the shopping cart and pay online. "
    "We do not want guest checkout; customers must create an account before ordering. "
    "The payment gateway will be PhonePe. Delivery should be within 12 days. "
    "Budget is Rs 80,000. We also need a customer review page."
)
HI_SCHOOL = (
    "स्कूल के लिए एक मैनेजमेंट सिस्टम चाहिए। शिक्षक उपस्थिति दर्ज करेंगे। "
    "विद्यार्थी निकाल देख सकेंगे। एडमिन यूज़र और कोर्स मैनेज करेगा। "
    "अभिभावकों को SMS सूचना मिलेगी। फीस ऑनलाइन भुगतान नहीं चाहिए। "
    "लॉन्च 30 दिन में करना है।"
)
MR_SCHOOL = (
    "आम्हाला शाळेसाठी व्यवस्थापन प्रणाली हवी आहे. शिक्षक हजेरी घेतात. "
    "विद्यार्थी निकाल पाहतात. पालकांना सूचना मिळतील. ऑनलाइन फी भरणा नको आहे. "
    "प्रकल्प 60 दिवसांत पूर्ण व्हावा."
)
HINGLISH_SCHOOL = (
    "Hamare coaching classes ke liye ek school management system chahiye. "
    "Teachers attendance mark karenge aur results upload karenge. "
    "Students results dekh sakenge. Admin users aur courses manage karega. "
    "Parents ko SMS notification milega. Online fee payment nahi chahiye. "
    "Course 60 din me launch karna hai."
)
RESTAURANT = (
    "We need a restaurant website for our family restaurant. "
    "Customers can browse the menu and book a table online. "
    "Online ordering should be available only if the kitchen is open; otherwise show a message. "
    "We have not yet selected the payment provider. Launch by 15 March."
)


def _actor_pairs(result: dict) -> set[tuple[str, str, str]]:
    return {
        (req.get("actor"), req.get("action"), req.get("object"))
        for req in result["requirements"]
        if req.get("actor") and req.get("action")
    }


def _positive(result: dict) -> list[dict]:
    return [
        req
        for req in result["requirements"]
        if req.get("status") != "missing" and not req.get("exclusion")
    ]


def _assert_offsets(text: str, requirements: list[dict]) -> int:
    checked = 0
    for req in requirements:
        quote = req.get("quote") or ""
        if not quote:
            assert req.get("status") == "missing", req
            continue
        start, end = req.get("start_char"), req.get("end_char")
        assert isinstance(start, int) and isinstance(end, int), req
        assert 0 <= start < end <= len(text), req
        assert text[start:end] == quote, (quote, start, end, text[start:end])
        checked += 1
    return checked


# ---------------------------------------------------------------------------
# Language / script detection
# ---------------------------------------------------------------------------


def test_language_detection_english_hindi_marathi_hinglish():
    en = analyze(EN_SCHOOL, "school", "Asha")["language"]
    assert en["code"] == "en" and en["primary"] == "en"
    assert not en["mixed_language"] and not en["romanized"]
    assert any("latin" in s.lower() for s in en["scripts"])

    hi = analyze(HI_SCHOOL, "school", "Asha")["language"]
    assert hi["code"] == "hi" and hi["primary"] == "hi"
    assert any("devanagari" in s.lower() for s in hi["scripts"])

    mr = analyze(MR_SCHOOL, "school", "Asha")["language"]
    assert mr["code"] == "mr" and mr["primary"] == "mr"
    assert any("devanagari" in s.lower() for s in mr["scripts"])

    hinglish = analyze(HINGLISH_SCHOOL, "school", "Asha")["language"]
    assert hinglish["code"] == "mixed"
    assert hinglish["primary"] == "hi"
    assert hinglish["mixed_language"] is True
    assert hinglish["romanized"] is True


def test_hindi_and_marathi_are_disambiguated_by_function_words():
    hi = analyze("हमें ऑनलाइन स्टोर चाहिए और ग्राहक लॉगिन कर सकें।", "h", "A")["language"]
    mr = analyze("आम्हाला ऑनलाइन स्टोअर हवे आहे आणि ग्राहक लॉगिन करू शकतात.", "m", "A")["language"]
    assert hi["code"] == "hi"
    assert mr["code"] == "mr"


# ---------------------------------------------------------------------------
# Domain profiles + confirm / override
# ---------------------------------------------------------------------------


def test_domain_profiles_detected_across_languages_and_confirmed_overridden_via_api():
    for text in (EN_RETAIL, HI_SCHOOL, MR_SCHOOL, HINGLISH_SCHOOL):
        result = analyze(text, "domain", "Asha")
        keys = [d["key"] for d in result["project_profile"]["domains"]]
        assert keys, text
    retail = analyze(EN_RETAIL, "retail", "Asha")
    assert "ecommerce" in [d["key"] for d in retail["project_profile"]["domains"]]
    school = analyze(HINGLISH_SCHOOL, "school", "Asha")
    assert "edtech" in [d["key"] for d in school["project_profile"]["domains"]]

    with TestClient(app) as client:
        created = client.post(
            "/api/requests",
            json={"title": "School portal", "client_name": "Asha", "text": HINGLISH_SCHOOL},
        )
        assert created.status_code == 201, created.text
        request_id = created.json()["id"]
        analyzed = client.post(f"/api/requests/{request_id}/analyze")
        assert analyzed.status_code == 200, analyzed.text
        profile = analyzed.json()["project_profile"]
        assert "edtech" in [d["key"] for d in profile["domains"]]

        # Invalid domain override is rejected and nothing is changed.
        bad = client.patch(f"/api/requests/{request_id}/project-profile", json={"domain_override": "astrology"})
        assert bad.status_code == 422, bad.text

        # The user confirms a different domain; re-analysis uses the override.
        patched = client.patch(
            f"/api/requests/{request_id}/project-profile",
            json={"domain_override": "ecommerce", "domain_confirmed": True, "reanalyze": True},
        )
        assert patched.status_code == 200, patched.text
        payload = patched.json()
        assert payload["domain_override"] == "ecommerce"
        assert payload["domain_confirmed"] is True
        assert payload["analysis"] is not None
        assert payload["analysis"]["project_profile"].get("domain_override") == "ecommerce"
        assert "ecommerce" in [d["key"] for d in payload["analysis"]["project_profile"]["domains"]]

        # The override is persisted on the request.
        detail = client.get(f"/api/requests/{request_id}")
        assert detail.status_code == 200, detail.text
        body = detail.json()
        record = body.get("request", body)
        assert record.get("domain_override") == "ecommerce"
        assert record.get("domain_confirmed") is True


# ---------------------------------------------------------------------------
# Atomic splitting of coordinated features / duties
# ---------------------------------------------------------------------------


def test_coordinated_features_and_actor_duties_are_split_atomically():
    retail = analyze(EN_RETAIL, "retail", "Asha")
    statements = [r["statement"].lower() for r in _positive(retail)]
    assert any("product" in s and "catalog" in s or "brows" in s for s in statements)
    assert any("shopping cart" in s for s in statements)
    assert any("online payments" in s for s in statements)

    pairs = _actor_pairs(retail)
    assert ("Customer", "view", "products") in pairs
    assert ("Customer", "pay", "online") in pairs

    result = analyze(
        "Teachers mark attendance and upload exam results. "
        "Admin manages users, courses and reports.",
        "duties",
        "Asha",
    )
    pairs = _actor_pairs(result)
    assert ("Teacher", "mark", "attendance") in pairs
    assert ("Teacher", "upload", "results") in pairs
    assert ("Admin", "manage", "users") in pairs
    assert ("Admin", "manage", "courses") in pairs
    assert ("Admin", "manage", "reports") in pairs
    # Each duty is its own requirement, not one combined statement.
    duty_statements = [r["statement"] for r in result["requirements"] if r.get("actor_action")]
    assert len(duty_statements) == len(set(duty_statements)) == 5


# ---------------------------------------------------------------------------
# Actor -> action attachments in English, Hindi, Marathi, Hinglish
# ---------------------------------------------------------------------------


def test_actor_action_attachments_english():
    pairs = _actor_pairs(analyze(EN_SCHOOL, "school", "Asha"))
    assert ("Teacher", "mark", "attendance") in pairs
    assert ("Teacher", "upload", "results") in pairs
    assert ("Student", "view", "results") in pairs
    assert ("Admin", "manage", "students") in pairs
    assert ("Admin", "manage", "teachers") in pairs
    assert ("Admin", "manage", "timetable") in pairs


def test_actor_action_attachments_hindi():
    pairs = _actor_pairs(analyze(HI_SCHOOL, "school", "Asha"))
    assert ("Teacher", "mark", "attendance") in pairs
    assert ("Student", "view", "results") in pairs
    assert ("Admin", "manage", "users") in pairs
    assert ("Admin", "manage", "courses") in pairs


def test_actor_action_attachments_marathi():
    result = analyze(MR_SCHOOL, "school", "Asha")
    pairs = _actor_pairs(result)
    assert ("Teacher", "mark", "attendance") in pairs
    assert ("Student", "view", "results") in pairs
    for req in result["requirements"]:
        if req.get("actor_action"):
            assert req["quote"] in MR_SCHOOL


def test_actor_action_attachments_hinglish():
    pairs = _actor_pairs(analyze(HINGLISH_SCHOOL, "school", "Asha"))
    assert ("Teacher", "mark", "attendance") in pairs
    assert ("Teacher", "upload", "results") in pairs
    assert ("Student", "view", "results") in pairs
    assert ("Admin", "manage", "users") in pairs
    assert ("Admin", "manage", "courses") in pairs


# ---------------------------------------------------------------------------
# Conditions, exclusions, negation
# ---------------------------------------------------------------------------


def test_negation_becomes_exclusion_and_never_confirmed_scope():
    retail = analyze(EN_RETAIL, "retail", "Asha")
    excluded = [r for r in retail["requirements"] if r.get("exclusion")]
    assert any("guest checkout" in r["statement"].lower() for r in excluded)
    for req in excluded:
        assert req["type"] == "exclusion"
        assert req["statement"].startswith("Excluded:")
        assert assumption_firewall.may_enter_scope(req) is False
        assert req["quote"] and req["quote"] in EN_RETAIL
    guest_excluded = [r for r in excluded if "guest checkout" in r["statement"].lower()][0]
    assert guest_excluded.get("original_type") == "feature"
    # The positive requirement in the same sentence is kept.
    assert not any(
        "guest checkout" in r["statement"].lower() for r in _positive(retail)
    )
    assert any("customer registration" in r["statement"].lower() for r in _positive(retail))

    school = analyze(EN_SCHOOL, "school", "Asha")
    fee_excluded = [r for r in school["requirements"] if r.get("exclusion")]
    assert any("online payments" in r["statement"].lower() for r in fee_excluded)
    assert not any(
        "payment" in (r["statement"] + " " + (r.get("quote") or "")).lower() for r in _positive(school)
    )

    hindi = analyze(HI_SCHOOL, "school", "Asha")
    assert any(r.get("exclusion") for r in hindi["requirements"])
    assert not any("payment" in (r["statement"] + " " + r["quote"]).lower() for r in _positive(hindi))

    marathi = analyze(MR_SCHOOL, "school", "Asha")
    mr_excluded = [r for r in marathi["requirements"] if r.get("exclusion")]
    assert any("fee payment" in r["statement"].lower() for r in mr_excluded)
    assert not any("fee" in r["statement"].lower() for r in _positive(marathi))

    hinglish = analyze(HINGLISH_SCHOOL, "school", "Asha")
    hi_excluded = [r for r in hinglish["requirements"] if r.get("exclusion")]
    assert any("fee payment" in r["statement"].lower() or "online payments" in r["statement"].lower() for r in hi_excluded)
    assert not any(
        ("fee" in r["statement"].lower() or "payment" in r["statement"].lower()) for r in _positive(hinglish)
    )


def test_open_decisions_are_not_treated_as_exclusions():
    # "have not yet selected" is an open decision, not a rejection.
    result = analyze(RESTAURANT, "restaurant", "Asha")
    assert not any(r.get("exclusion") for r in result["requirements"])
    lone = analyze("We have not yet selected the payment provider.", "lone", "Asha")
    assert not any(r.get("exclusion") for r in lone["requirements"])
    assert not polarity.is_negated(
        "We have not yet selected the payment provider.",
        {"quote": "payment provider", "start_char": 28, "end_char": 44, "type": "feature"},
    )
    # A direct rejection in the same area is still an exclusion.
    assert polarity.is_negated(
        "We do not want the payment provider integration.",
        {"quote": "payment provider", "start_char": 17, "end_char": 33, "type": "feature"},
    )


def test_conditions_are_captured_and_exclusions_listed_out_of_scope_in_brief():
    school = analyze(EN_SCHOOL, "school", "Asha")
    conditional = [r for r in school["requirements"] if r.get("condition") and "absent" in r["condition"].lower()]
    assert conditional, [(r.get("statement"), r.get("condition")) for r in school["requirements"]]
    assert conditional[0]["quote"] in EN_SCHOOL

    restaurant = analyze(RESTAURANT, "restaurant", "Asha")
    kitchen = [r for r in restaurant["requirements"] if r.get("condition") and "kitchen" in r["condition"].lower()]
    assert kitchen, [(r.get("statement"), r.get("condition")) for r in restaurant["requirements"]]
    assert kitchen[0]["quote"] in RESTAURANT

    content = brief_service.compose_brief(
        "Retail", "Asha", analyze(EN_RETAIL, "retail", "Asha")["requirements"],
        analyze(EN_RETAIL, "retail", "Asha").get("questions", []), {},
    )
    assert "Excluded:" in content["out_of_scope"]
    assert "guest checkout" in content["out_of_scope"].lower()
    assert "guest checkout" not in content["confirmed_scope"].lower()


# ---------------------------------------------------------------------------
# Evidence integrity: exact quotes + offsets on the original text
# ---------------------------------------------------------------------------


def test_quotes_and_offsets_are_exact_on_original_multilingual_text():
    for text in (EN_RETAIL, EN_SCHOOL, HI_SCHOOL, MR_SCHOOL, HINGLISH_SCHOOL, RESTAURANT):
        result = analyze(text, "offsets", "Asha")
        checked = _assert_offsets(text, result["requirements"])
        assert checked > 0, text
    # Non-English requirements are quoted in the original script, never a
    # translated string.
    for text, code in ((HI_SCHOOL, "hi"), (MR_SCHOOL, "mr")):
        result = analyze(text, "offsets", "Asha")
        ml = [r for r in result["requirements"] if r.get("language") == code and r.get("quote")]
        assert ml
        for req in ml:
            assert req["quote"] in text
            assert any("\u0900" <= ch <= "\u097F" for ch in req["quote"])
    hinglish = analyze(HINGLISH_SCHOOL, "offsets", "Asha")
    assert any(r.get("language") == "mixed" and r.get("quote") in HINGLISH_SCHOOL for r in hinglish["requirements"])


# ---------------------------------------------------------------------------
# Clarifying questions in the detected language
# ---------------------------------------------------------------------------


def test_clarifying_questions_render_in_detected_language_with_honest_fallback():
    hi = analyze(HI_SCHOOL, "school", "Asha")
    assert hi["questions"], "expected clarification questions for the Hindi brief"
    translated = [q for q in hi["questions"] if q.get("translated")]
    assert translated
    for q in translated:
        assert q["language"] == "hi"
        assert q["source_text"] != q["text"]
        assert any("\u0900" <= ch <= "\u097F" for ch in q["text"])
        assert q.get("translation_note")
    for q in hi["questions"]:
        if not q.get("translated"):
            assert q["language"] == "en"
            assert q["text"] == q["source_text"]
            assert "English" in q["translation_note"]

    mr = analyze(MR_SCHOOL, "school", "Asha")
    assert any(q.get("translated") and q["language"] == "mr" for q in mr["questions"])
    for q in mr["questions"]:
        if q.get("translated"):
            assert any("\u0900" <= ch <= "\u097F" for ch in q["text"])

    hinglish = analyze(HINGLISH_SCHOOL, "school", "Asha")
    roman = [q for q in hinglish["questions"] if q.get("language") == "hi_roman"]
    assert roman and all(q["translated"] and not any("\u0900" <= ch <= "\u097F" for ch in q["text"]) for q in roman)
    assert all(q["source_text"] for q in roman)

    english = analyze(EN_SCHOOL, "school", "Asha")
    for q in english["questions"]:
        assert q.get("translated") in (None, False)
        assert q.get("language") in (None, "en")

    # A question without a deterministic template is never machine-invented: it
    # stays English and is explicitly flagged.
    fallback = multilingual.questions_for_language(
        [{"text": "Should the kiosk support fingerprint login for staff?", "priority": "should"}],
        {"code": "hi", "primary": "hi", "scripts": ["Devanagari"], "romanized": False},
    )
    assert fallback[0]["language"] == "en"
    assert fallback[0]["translated"] is False
    assert fallback[0]["text"] == "Should the kiosk support fingerprint login for staff?"
    assert "No deterministic hi template" in fallback[0]["translation_note"]

    # Romanised Marathi has no vetted templates -> English with a flag.
    romanized_mr = multilingual.questions_for_language(
        [{"text": "Which payment provider or methods should be supported?", "priority": "should"}],
        {"code": "mixed", "primary": "mr", "scripts": ["Latin script"], "romanized": True},
    )
    assert romanized_mr[0]["language"] == "en"
    assert romanized_mr[0]["translated"] is False


# ---------------------------------------------------------------------------
# Evaluation runner: computed metrics match a fresh recomputation
# ---------------------------------------------------------------------------


def test_round3_eval_results_match_fresh_recomputation():
    from evaluations import run_round3_eval as ev

    dataset = json.loads((BACKEND / "evaluations" / "datasets" / "multilingual_scope_eval.json").read_text(encoding="utf-8"))
    results = json.loads((BACKEND / "evaluations" / "results" / "round3_eval_results.json").read_text(encoding="utf-8"))

    assert results["dataset_version"] == dataset["dataset_version"]
    assert results["counts"]["brief_cases"] == len(dataset["brief_cases"])
    assert results["counts"]["scope_cases"] == len(dataset["scope_cases"])
    assert results["counts"]["gold_requirements"] == sum(len(c["gold"]["requirements"]) for c in dataset["brief_cases"])
    assert results["counts"]["gold_scope_changes"] == sum(len(c["gold_changes"]) for c in dataset["scope_cases"])
    assert results["mode"].startswith("deterministic")

    raw = ev.collect_raw(dataset, include_scope_diff=True)
    briefs = ev.score_briefs(dataset["brief_cases"], raw["briefs"])
    scope = ev.score_scope_cases(dataset["scope_cases"], raw["scope"])

    stored = results["pipeline"]
    assert stored["briefs"]["extraction"] == briefs["extraction"]
    assert stored["briefs"]["actor_to_action"] == briefs["actor_to_action"]
    assert stored["briefs"]["missing_decisions"] == briefs["missing_decisions"]
    assert stored["briefs"]["exclusions"] == briefs["exclusions"]
    assert stored["briefs"]["conditions"] == briefs["conditions"]
    assert stored["briefs"]["evidence_integrity"] == briefs["evidence_integrity"]
    assert stored["briefs"]["language_detection"] == briefs["language_detection"]
    assert stored["briefs"]["conflicts"] == briefs["conflicts"]
    assert stored["scope_changes"]["classification"] == scope["classification"]
    assert stored["scope_changes"]["evidence_integrity"] == scope["evidence_integrity"]
    assert stored["scope_changes"]["reply_language_detection"] == scope["reply_language_detection"]

    # Internal consistency of the reported numbers (never hard-coded).
    extraction = stored["briefs"]["extraction"]
    tp, fp, fn = extraction["tp"], extraction["fp"], extraction["fn"]
    assert extraction["precision"] == round(tp / (tp + fp), 4)
    assert extraction["recall"] == round(tp / (tp + fn), 4)
    f1 = 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else 0.0
    assert extraction["f1"] == round(f1, 4)
    assert extraction["false_positives"] == fp and extraction["false_negatives"] == fn

    # Canonical strict extraction: headline counts come from the alignment
    # totals, type/status tables are clearly separated diagnostics, and every
    # arithmetic invariant passes.
    assert extraction["semantics"].startswith("Strict extraction")
    assert extraction["invariants"]["all_passed"] is True
    assert all(extraction["invariants"]["checks"].values())
    alignment = extraction["alignment"]
    assert tp == alignment["exact_matches"]
    assert fp == alignment["unmatched_predictions"] + alignment["mismatched_pairs"]
    assert fn == alignment["unmatched_gold"] + alignment["mismatched_pairs"]
    assert tp + fn == alignment["gold_total"]
    assert tp + fp == alignment["predicted_total"]
    diag = extraction["classification_diagnostics"]
    assert "not the headline" in diag["semantics"]
    assert diag["by_type_totals"] == {
        key: sum(row[key] for row in diag["by_type"].values()) for key in ("tp", "fp", "fn")
    }
    assert diag["by_status_totals"] == {
        key: sum(row[key] for row in diag["by_status"].values()) for key in ("tp", "fp", "fn")
    }
    assert diag["by_type_totals"]["tp"] == alignment["type_matches"]
    assert diag["by_type_totals"]["fp"] == alignment["unmatched_predictions"] + alignment["type_mismatches"]
    assert diag["by_type_totals"]["fn"] == alignment["unmatched_gold"] + alignment["type_mismatches"]
    assert diag["by_status_totals"]["tp"] == alignment["status_matches"]
    assert diag["by_status_totals"]["fp"] == alignment["unmatched_predictions"] + alignment["status_mismatches"]
    assert diag["by_status_totals"]["fn"] == alignment["unmatched_gold"] + alignment["status_mismatches"]
    assert sum(sum(cols.values()) for cols in diag["type_confusion_matrix"].values()) == alignment["gold_total"] + alignment["unmatched_predictions"]
    assert sum(sum(cols.values()) for cols in diag["status_confusion_matrix"].values()) == alignment["gold_total"] + alignment["unmatched_predictions"]
    assert "by_type" not in extraction and "by_status" not in extraction
    assert {key: sum(row[key] for row in extraction["by_language"].values()) for key in ("tp", "fp", "fn")} == {
        "tp": tp, "fp": fp, "fn": fn,
    }

    matrix = stored["briefs"]["language_detection"]["confusion_matrix"]
    total = sum(sum(cols.values()) for cols in matrix.values())
    correct = sum(cols.get(row, 0) for row, cols in matrix.items())
    assert total == len(dataset["brief_cases"])
    assert stored["briefs"]["language_detection"]["accuracy"] == round(correct / total, 4)

    scope_matrix = stored["scope_changes"]["classification"]["confusion_matrix"]
    gold_changes = sum(len(c["gold_changes"]) for c in dataset["scope_cases"])
    assert sum(sum(cols.values()) for cols in scope_matrix.values()) == gold_changes
    evidence = stored["briefs"]["evidence_integrity"]
    assert evidence["match_rate"] == round(evidence["exact_quote_and_offset_matches"] / evidence["quoted_requirements"], 4)
    assert evidence["match_rate"] <= 1.0
    scope_evidence = stored["scope_changes"]["evidence_integrity"]
    assert scope_evidence["match_rate"] == round(
        scope_evidence["exact_quote_and_offset_matches"] / scope_evidence["quotes_checked"], 4
    )

    comparison = results["comparison"]
    assert comparison["baseline_available"] is True
    assert "baseline" in comparison and "updated" in comparison
    assert "git HEAD" in comparison["baseline_source"] or "HEAD" in comparison["baseline_source"]
    baseline_extraction = comparison["baseline"]["extraction"]
    base_tp, base_fp, base_fn = baseline_extraction["tp"], baseline_extraction["fp"], baseline_extraction["fn"]
    assert baseline_extraction["f1"] == round(2 * base_tp / (2 * base_tp + base_fp + base_fn), 4) if base_tp else True
    assert comparison["updated"]["extraction"]["f1"] == extraction["f1"]
    assert comparison["baseline"]["actor_to_action"]["tp"] < comparison["updated"]["actor_to_action"]["tp"]
    assert comparison["baseline"]["exclusions"]["negated_as_confirmed_errors"] >= 0
    assert comparison["baseline"]["exclusions"]["negated_as_confirmed_errors"] >= comparison["updated"]["exclusions"]["negated_as_confirmed_errors"]
    assert "not applicable" in comparison["baseline_scope_classification"].lower()

def test_api_preserves_round3_metadata_for_ui_consumers():
    """The typed API response must not strip the Round 3 fields the UI relies on."""
    expected = analyze(HINGLISH_SCHOOL, "school", "Asha")
    expected_pairs = _actor_pairs(expected)
    assert expected_pairs, "precondition: direct analysis attaches actor metadata"
    with TestClient(app) as client:
        created = client.post(
            "/api/requests",
            json={"title": "Hinglish school", "client_name": "Asha", "text": HINGLISH_SCHOOL},
        )
        assert created.status_code == 201, created.text
        request_id = created.json()["id"]
        analyzed = client.post(f"/api/requests/{request_id}/analyze")
        assert analyzed.status_code == 200, analyzed.text
        data = analyzed.json()
        api_pairs = {(r.get("actor"), r.get("action"), r.get("object")) for r in data["requirements"] if r.get("actor") and r.get("action")}
        assert api_pairs == expected_pairs
        assert api_pairs <= {
            ("Teacher", "mark", "attendance"),
            ("Teacher", "upload", "results"),
            ("Student", "view", "results"),
            ("Admin", "manage", "users"),
            ("Admin", "manage", "courses"),
        }
        excluded = [r for r in data["requirements"] if r.get("exclusion")]
        assert excluded and all(r["type"] == "exclusion" and r.get("original_type") for r in excluded)
        assert data["language"]["code"] == "mixed"
        assert data["language"]["primary"] == "hi"
        assert data["language"]["romanized"] is True

        fetched = client.get(f"/api/requests/{request_id}/analysis").json()
        fetched_pairs = {(r.get("actor"), r.get("action"), r.get("object")) for r in fetched["requirements"] if r.get("actor") and r.get("action")}
        assert fetched_pairs == expected_pairs
        assert any(r.get("exclusion") for r in fetched["requirements"])

        hi_created = client.post(
            "/api/requests",
            json={"title": "Hindi school", "client_name": "Asha", "text": HI_SCHOOL},
        )
        hi_id = hi_created.json()["id"]
        hi_data = client.post(f"/api/requests/{hi_id}/analyze").json()
        translated = [q for q in hi_data["questions"] if q.get("translated")]
        assert translated, hi_data["questions"][:2]
        assert all(q["language"] == "hi" and q["source_text"] and q["source_text"] != q["text"] and q["translation_note"] for q in translated)
        assert hi_data["language"]["code"] == "hi" and hi_data["language"]["primary"] == "hi"

        # English briefs keep their English questions untouched (no translation metadata).
        en_created = client.post(
            "/api/requests",
            json={"title": "English school", "client_name": "Asha", "text": EN_SCHOOL},
        )
        en_data = client.post(f"/api/requests/{en_created.json()['id']}/analyze").json()
        assert en_data["questions"]
        assert all(not q.get("translated") for q in en_data["questions"])
        assert all(not q.get("translation_note") for q in en_data["questions"])
        direct_en = analyze(EN_SCHOOL, "school", "Asha")
        assert sorted(q["text"] for q in en_data["questions"]) == sorted(q["text"] for q in direct_en["questions"])
        assert all(q.get("text") and not q.get("language") and not q.get("source_text") for q in en_data["questions"])
