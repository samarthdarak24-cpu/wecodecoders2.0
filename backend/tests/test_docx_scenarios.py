"""Regression tests for the DOCX Round 3 end-to-end specification.

Locks the four scenario oracles from Part D (Confirmed / Unclear / Missing /
clarification questions / roles), the domain-aware omission rules from H5 and
the multilingual inputs from Part H (HIN-001, MAR-001, MIX-001, H4). These are
semantic assertions on the real deterministic pipeline; no expected output is
hardcoded into the application.
"""

from __future__ import annotations

from app.services.pipeline import analyze

# ---------------------------------------------------------------------------
# Exact scenario inputs from the specification (Part D)
# ---------------------------------------------------------------------------

SMARTBUDGET = (
    "I want to build a personal finance application for salaried employees. Users should be able to record "
    "their income and daily expenses, organize spending into categories, set monthly budgets, track savings "
    "goals and view monthly spending charts. Users should also be able to export their financial reports. "
    "The application should be simple, secure and easy to use on mobile devices."
)
MELODYLEARN = (
    "Build a music learning application for beginners who want to learn guitar and keyboard. Students should "
    "be able to browse lessons, watch or listen to lesson media, save their favourite lessons, track their "
    "daily practice sessions and see their learning progress. Teachers should be able to upload lessons and "
    "organize them by instrument and difficulty level. The application should work well on mobile devices."
)
CRAFTCART = (
    "Create an online shopping platform for handmade products from small local sellers. Customers should be "
    "able to browse products, view product details, add items to a shopping cart, place orders and track "
    "delivery. Sellers should be able to add products, update prices and manage stock. Administrators should "
    "be able to manage sellers and orders. The platform should initially serve customers in Maharashtra."
)
ROUTEFLOW = (
    "Build a delivery management platform for a local delivery business. Customers should be able to create "
    "delivery requests and track their parcels. Dispatchers should assign deliveries to drivers. Drivers "
    "should be able to view assigned deliveries, update delivery status and record successful deliveries. "
    "Administrators should have an overview of all deliveries and driver activity. The system should help "
    "reduce delivery time."
)

SCENARIOS: dict[str, dict] = {
    "SmartBudget": {
        "text": SMARTBUDGET,
        "domain": "personal_finance",
        "confirmed": [
            "personal finance application", "salaried employees", "record income", "record daily expenses",
            "organize spending into categories", "set monthly budgets", "track savings goals",
            "view monthly spending charts", "export financial reports", "mobile device support",
        ],
        "unclear_quotes": ["simple", "secure", "easy"],
        "missing_any": [
            ["currency"], ["manual", "bank"], ["recurring"], ["budget rules"], ["savings-goal"],
            ["report export formats"], ["alerts"], ["retention"], ["account", "profile"],
        ],
        "questions_first": [
            "currency", "entered manually", "recurring income", "separate budgets", "receive alerts",
            "export formats", "retained",
        ],
        "roles": set(),
        "forbidden_question_terms": ["guitar", "parcel", "delivery", "gps", "supplier", "refund", "gateway"],
    },
    "MelodyLearn": {
        "text": MELODYLEARN,
        "domain": "music_education",
        "confirmed": [
            "music learning application", "beginner target audience", "guitar", "keyboard", "browse lessons",
            "watch or listen to lesson media", "save favourite lessons", "track daily practice sessions",
            "learning progress", "upload lessons", "organize lessons by instrument", "difficulty level",
            "mobile device support",
        ],
        "unclear_quotes": ["beginners", "work well on mobile devices"],
        "missing_any": [
            ["formats"], ["recorded lessons"], ["offline"], ["progress measurement"], ["teacher"],
            ["free", "paid"], ["licensing"], ["review", "approval"], ["additional instruments"],
        ],
        "questions_first": [
            "audio and video formats", "recorded lessons only", "download lessons", "progress be measured",
            "view individual student progress", "lessons free", "properly licensed",
        ],
        "roles": {"Student", "Teacher"},
        "forbidden_question_terms": ["currency", "parcel", "gps", "shipping", "refund", "commission", "gateway"],
    },
    "CraftCart": {
        "text": CRAFTCART,
        "domain": "ecommerce",
        "confirmed": [
            "online shopping platform", "handmade products", "local sellers", "product browsing",
            "product detail view", "shopping cart", "place orders", "track delivery", "seller adds products",
            "seller updates prices", "seller manages stock", "administrator manages sellers and orders",
            "maharashtra",
        ],
        "unclear_quotes": ["small local sellers", "track delivery"],
        "missing_any": [
            ["payment methods"], ["seller verification"], ["delivery partner"], ["shipping fees"],
            ["cancellation", "refund"], ["guest checkout"], ["commission"], ["product image"],
            ["inventory"],
        ],
        "questions_first": [
            "payment methods", "sellers be verified", "delivery be handled", "shipping fees",
            "cancellation, return and refund", "without creating an account", "commission and settlement",
        ],
        "roles": {"Seller", "Customer", "Administrator"},
        "forbidden_question_terms": ["currency", "guitar", "parcel", "gps", "lesson", "course"],
    },
    "RouteFlow": {
        "text": ROUTEFLOW,
        "domain": "logistics",
        "confirmed": [
            "delivery management platform", "customer delivery requests", "customer parcel tracking",
            "dispatcher assigns deliveries to drivers", "driver views assigned deliveries",
            "driver updates delivery status", "driver records successful deliveries",
            "administrator overview of deliveries", "administrator overview of driver activity",
        ],
        "unclear_quotes": ["help reduce delivery time", "track their parcels", "successful deliveries"],
        "missing_any": [
            ["service area"], ["gps"], ["route optimization"], ["time windows"], ["proof of delivery"],
            ["notifications"], ["vehicle"], ["failed delivery"], ["traffic"], ["assignment rules"],
        ],
        "questions_first": [
            "towns or areas", "status milestones or live gps", "assign drivers manually", "time windows",
            "proof is needed", "failed deliveries", "calculate routes",
        ],
        "roles": {"Customer", "Dispatcher", "Driver", "Administrator"},
        "forbidden_question_terms": ["currency", "guitar", "course", "refund", "commission", "budget"],
    },
}


def _by_status(result: dict, status: str) -> list[dict]:
    return [r for r in result["requirements"] if r.get("status") == status and not r.get("exclusion")]


def _role_names(result: dict) -> set[str]:
    return {r.get("name") for r in result.get("roles", []) if r.get("name")}


def _assert_offsets(text: str, requirements: list[dict]) -> int:
    checked = 0
    for req in requirements:
        quote = req.get("quote") or ""
        if not quote:
            assert req.get("status") == "missing", req
            continue
        start, end = req.get("start_char"), req.get("end_char")
        assert isinstance(start, int) and isinstance(end, int), req
        assert 0 <= start < end <= len(text), (quote, start, end)
        assert text[start:end] == quote, (quote, start, end, text[start:end])
        checked += 1
    return checked


# ---------------------------------------------------------------------------
# Part D: four real-world scenarios
# ---------------------------------------------------------------------------


def test_all_four_scenarios_have_distinct_domains_quality_and_exact_evidence():
    profiles = {}
    for name, spec in SCENARIOS.items():
        result = analyze(spec["text"], name, "Test Client")
        text = spec["text"]
        keys = [d["key"] for d in result["project_profile"]["domains"]]
        assert spec["domain"] in keys, (name, keys)
        assert result["project_profile"].get("generic_fallback") is False, name
        profiles[name] = tuple(sorted(keys))
        assert result["quality_report"]["passed"] is True, (name, result["quality_report"]["failures"])
        assert not [s for s in result["stage_report"] if s.get("status") == "error"], name
        checked = _assert_offsets(text, result["requirements"])
        assert checked >= 10, (name, checked)
        # Display hardening: no nested alias parentheses.
        for req in result["requirements"]:
            assert ")(" not in req["statement"].replace(") (", ")|("), (name, req["statement"])
    assert len(set(profiles.values())) == 4, profiles


def test_smartbudget_scenario_oracle():
    spec = SCENARIOS["SmartBudget"]
    result = analyze(spec["text"], "SmartBudget", "Test Client")
    confirmed = " | ".join(r["statement"].lower() for r in _by_status(result, "confirmed"))
    for needle in spec["confirmed"]:
        assert needle in confirmed, (needle, confirmed[:600])
    unclear = _by_status(result, "unclear")
    unclear_text = " | ".join(f"{r['statement']} {r.get('quote')}".lower() for r in unclear)
    for quote in spec["unclear_quotes"]:
        assert any(r.get("quote") == quote for r in unclear), (quote, unclear_text)
    missing = " | ".join(r["statement"].lower() for r in _by_status(result, "missing"))
    for group in spec["missing_any"]:
        assert any(word in missing for word in group), (group, missing)
    assert _role_names(result) == spec["roles"]
    questions = result["questions"]
    assert len(questions) >= 7
    first = [q["text"].lower() for q in questions[:7]]
    for idx, needle in enumerate(spec["questions_first"]):
        assert needle in first[idx], (idx, needle, first)
    # Critical/blocking questions precede optional/refinement ones.
    assert questions[0]["priority"] == "blocking"
    ranks = [q.get("priority_num", 9) for q in questions]
    assert ranks == sorted(ranks), ranks
    everything = " ".join(q["text"].lower() for q in questions)
    for term in spec["forbidden_question_terms"]:
        assert term not in everything, (term, everything)


def test_melodolearn_scenario_oracle():
    spec = SCENARIOS["MelodyLearn"]
    result = analyze(spec["text"], "MelodyLearn", "Test Client")
    confirmed = " | ".join(r["statement"].lower() for r in _by_status(result, "confirmed"))
    for needle in spec["confirmed"]:
        assert needle in confirmed, (needle, confirmed[:600])
    unclear = _by_status(result, "unclear")
    for quote in spec["unclear_quotes"]:
        assert any(r.get("quote") == quote for r in unclear), (quote, unclear)
    missing = " | ".join(r["statement"].lower() for r in _by_status(result, "missing"))
    for group in spec["missing_any"]:
        assert any(word in missing for word in group), (group, missing)
    assert _role_names(result) == spec["roles"]
    questions = result["questions"]
    assert len(questions) >= 7
    first = [q["text"].lower() for q in questions[:7]]
    for idx, needle in enumerate(spec["questions_first"]):
        assert needle in first[idx], (idx, needle, first)
    everything = " ".join(q["text"].lower() for q in questions)
    for term in spec["forbidden_question_terms"]:
        assert term not in everything, (term, everything)
    # Unconfirmed integrations never enter confirmed scope.
    for term in ("razorpay", "stripe", "paypal", "bank sync", "gps"):
        assert term not in confirmed, (term, confirmed)


def test_craftcart_scenario_oracle():
    spec = SCENARIOS["CraftCart"]
    result = analyze(spec["text"], "CraftCart", "Test Client")
    confirmed = " | ".join(r["statement"].lower() for r in _by_status(result, "confirmed"))
    for needle in spec["confirmed"]:
        assert needle in confirmed, (needle, confirmed[:600])
    unclear = _by_status(result, "unclear")
    for quote in spec["unclear_quotes"]:
        assert any(r.get("quote") == quote for r in unclear), (quote, unclear)
    missing = " | ".join(r["statement"].lower() for r in _by_status(result, "missing"))
    for group in spec["missing_any"]:
        assert any(word in missing for word in group), (group, missing)
    assert _role_names(result) == spec["roles"]
    questions = result["questions"]
    assert len(questions) >= 7
    first = [q["text"].lower() for q in questions[:7]]
    for idx, needle in enumerate(spec["questions_first"]):
        assert needle in first[idx], (idx, needle, first)
    everything = " ".join(q["text"].lower() for q in questions)
    for term in spec["forbidden_question_terms"]:
        assert term not in everything, (term, everything)
    # No invented gateway or delivery integration in confirmed scope.
    for term in ("razorpay", "stripe", "paypal", "paytm", "phonepe", "gps"):
        assert term not in confirmed, (term, confirmed)
    # Dependencies are anchored to real requirement IDs. The retired legacy
    # category -> page-list edge must not reappear, and no invented
    # integration may be linked.
    requirement_ids = {r["id"] for r in result["requirements"]}
    deps = result["dependencies"]
    assert deps, "CraftCart should link order placement to the open payment-methods decision"
    assert all(d.get("from_requirement_id") in requirement_ids for d in deps)
    assert all(d.get("to_requirement_id") in requirement_ids for d in deps)
    assert all(d.get("provenance") and d.get("reason") and d.get("explanation") and d.get("evidence") for d in deps)
    assert any(
        "order placement" in d["from_requirement"].lower()
        and "payment methods" in d["to_decision"].lower()
        for d in deps
    )
    dep_text = " ".join(
        f"{d.get('from_requirement')} {d.get('to_decision')}" for d in deps
    ).lower()
    assert not any(
        d.get("from_requirement") == "ecommerce" or "which pages should" in d.get("to_decision", "").lower()
        for d in deps
    )
    assert "gps" not in dep_text and "razorpay" not in dep_text


def test_routeflow_scenario_oracle():
    spec = SCENARIOS["RouteFlow"]
    result = analyze(spec["text"], "RouteFlow", "Test Client")
    confirmed = " | ".join(r["statement"].lower() for r in _by_status(result, "confirmed"))
    for needle in spec["confirmed"]:
        assert needle in confirmed, (needle, confirmed[:600])
    unclear = _by_status(result, "unclear")
    for quote in spec["unclear_quotes"]:
        assert any(r.get("quote") == quote for r in unclear), (quote, unclear)
    missing = " | ".join(r["statement"].lower() for r in _by_status(result, "missing"))
    for group in spec["missing_any"]:
        assert any(word in missing for word in group), (group, missing)
    assert _role_names(result) == spec["roles"]
    questions = result["questions"]
    assert len(questions) >= 7
    first = [q["text"].lower() for q in questions[:7]]
    for idx, needle in enumerate(spec["questions_first"]):
        assert needle in first[idx], (idx, needle, first)
    everything = " ".join(q["text"].lower() for q in questions)
    for term in spec["forbidden_question_terms"]:
        assert term not in everything, (term, everything)
    # GPS / route optimisation stay unresolved decisions until the client answers.
    for term in ("gps", "route optimization", "live tracking", "bank sync"):
        assert term not in confirmed, (term, confirmed)


def test_domain_aware_omission_rules_h5():
    """Questions follow the project's domain, not a universal checklist."""
    smart = " ".join(q["text"].lower() for q in analyze(SMARTBUDGET, "SmartBudget")["questions"])
    melody = " ".join(q["text"].lower() for q in analyze(MELODYLEARN, "MelodyLearn")["questions"])
    cart = " ".join(q["text"].lower() for q in analyze(CRAFTCART, "CraftCart")["questions"])
    route = " ".join(q["text"].lower() for q in analyze(ROUTEFLOW, "RouteFlow")["questions"])

    assert "currency" in smart and "bank" in smart and "statement" in smart
    assert "currency" not in melody and "audio and video formats" in melody
    assert "audio and video formats" not in smart and "bank" not in melody
    assert "currency" not in cart and "payment methods" in cart and "gps" not in cart
    assert "currency" not in route and "towns or areas" in route
    assert "gps" in route and "proof is needed" in route
    # Unconfirmed integrations stay decisions, not commitments.
    for questions, terms in (
        (smart, ("live classes", "gps")),
        (melody, ("razorpay", "payment methods", "currency")),
        (cart, ("bank synchronization", "gps", "currency")),
        (route, ("razorpay", "currency", "refund")),
    ):
        for term in terms:
            assert term not in questions, (term, questions)


# ---------------------------------------------------------------------------
# Part H: multilingual and complex coordinated inputs
# ---------------------------------------------------------------------------

HIN_001 = (
    "मुझे beginners के लिए guitar सीखने वाला app चाहिए। Students lessons देख सकें, daily practice time track कर सकें "
    "और teachers नए lessons upload कर सकें। App mobile पर अच्छा चलना चाहिए।"
)
MAR_001 = (
    "मला स्थानिक डिलिव्हरी व्यवसायासाठी डिलिव्हरी मॅनेजमेंट प्लॅटफॉर्म तयार करायचा आहे. ग्राहक डिलिव्हरी विनंती तयार करू "
    "शकतील आणि पार्सलचा मागोवा घेऊ शकतील. डिस्पॅचर डिलिव्हरी ड्रायव्हर्सना नियुक्त करतील. ड्रायव्हर्स डिलिव्हरीची स्थिती "
    "अपडेट करू शकतील आणि डिलिव्हरी पूर्ण झाल्याची नोंद करू शकतील."
)
MIX_001 = (
    "Mujhe ek online learning app chahiye jahan students courses browse kar sakein, lessons complete karein, "
    "aur teachers apna course content upload kar sakein. Admin users aur courses manage karega."
)
H4_COORDINATED = (
    "Build an attendance and results management system where teachers mark attendance, students view their "
    "results and administrators manage academic records."
)


def test_hin_001_hindi_code_mixed_music_request():
    result = analyze(HIN_001, "HIN-001", "Asha")
    lang = result["language"]
    assert lang["primary"] == "hi" and lang["mixed_language"] is True
    assert "music_education" in [d["key"] for d in result["project_profile"]["domains"]]
    confirmed = _by_status(result, "confirmed")
    statements = " | ".join(r["statement"].lower() for r in confirmed)
    for needle in ("guitar", "beginner target audience", "students view lessons", "track daily practice", "teachers upload lessons", "mobile support"):
        assert needle in statements, (needle, statements)
    assert _role_names(result) == {"Student", "Teacher"}
    # Exact Unicode source quotes and offsets on the original representation.
    assert _assert_offsets(HIN_001, result["requirements"]) >= 6
    # Domain-aware missing decisions (music domain, not finance).
    missing = " | ".join(r["statement"].lower() for r in _by_status(result, "missing"))
    assert "media formats" in missing and "recorded lessons" in missing
    assert "currency" not in missing
    # Clarification questions: rendered Hindi where a template exists, English
    # fallbacks are explicitly labelled (never a fake translation).
    questions = result["questions"]
    translated = [q for q in questions if q.get("translated")]
    assert translated and all(q["language"] == "hi" for q in translated)
    assert all(any("\u0900" <= ch <= "\u097F" for ch in q["text"]) for q in translated)
    for q in questions:
        if not q.get("translated"):
            assert q["language"] == "en" and "English" in q["translation_note"]
    # No duplicate question wording after rendering.
    assert len({q["text"] for q in questions}) == len(questions)
    assert result["quality_report"]["passed"] is True, result["quality_report"]["failures"]


def test_mar_001_marathi_logistics_request():
    result = analyze(MAR_001, "MAR-001", "Asha")
    assert result["language"]["code"] == "mr"
    assert "logistics" in [d["key"] for d in result["project_profile"]["domains"]]
    confirmed = _by_status(result, "confirmed")
    statements = " | ".join(r["statement"].lower() for r in confirmed)
    for needle in (
        "delivery management platform", "customer delivery requests", "customer parcel tracking",
        "dispatcher assigns deliveries to drivers", "driver updates delivery status",
        "driver records completed deliveries",
    ):
        assert needle in statements, (needle, statements)
    assert _role_names(result) == {"Customer", "Dispatcher", "Driver"}
    assert _assert_offsets(MAR_001, result["requirements"]) >= 8
    missing = " | ".join(r["statement"].lower() for r in _by_status(result, "missing"))
    assert "service area" in missing and "proof of delivery" in missing
    assert "currency" not in missing
    questions = result["questions"]
    assert len(questions) >= 5
    assert all(q["language"] == "mr" for q in questions if q.get("translated"))
    assert any(q.get("translated") and q["language"] == "mr" for q in questions)
    assert len({q["text"] for q in questions}) == len(questions)
    assert result["quality_report"]["passed"] is True, result["quality_report"]["failures"]


def test_mix_001_hinglish_online_learning_request():
    result = analyze(MIX_001, "MIX-001", "Asha")
    lang = result["language"]
    assert lang["code"] == "mixed" and lang["primary"] == "hi" and lang["romanized"] is True
    assert "online_learning" in [d["key"] for d in result["project_profile"]["domains"]]
    statements = " | ".join(r["statement"].lower() for r in _by_status(result, "confirmed"))
    for needle in ("online learning application", "student course browsing", "complete lessons", "teachers upload course content"):
        assert needle in statements, (needle, statements)
    assert {"Student", "Teacher", "Administrator"}.issubset(_role_names(result))
    assert _assert_offsets(MIX_001, result["requirements"]) >= 8
    questions = result["questions"]
    translated = [q for q in questions if q.get("translated")]
    assert translated
    # Romanised Hinglish renderings contain no Devanagari and keep the English source.
    assert all(q["language"] == "hi_roman" and q.get("source_text") for q in translated)
    assert all(not any("\u0900" <= ch <= "\u097F" for ch in q["text"]) for q in translated)
    for q in questions:
        if not q.get("translated"):
            assert q["language"] == "en" and "English" in q["translation_note"]
    assert result["quality_report"]["passed"] is True, result["quality_report"]["failures"]


def test_h4_coordinated_attendance_requirements_and_evidence():
    result = analyze(H4_COORDINATED, "H4", "Asha")
    actor_action = [r for r in result["requirements"] if r.get("actor_action")]
    triples = {(r.get("actor"), r.get("action"), r.get("object")): r for r in actor_action}
    expected = {
        ("Teacher", "mark", "attendance"): "teachers mark attendance",
        ("Student", "view", "results"): "students view their results",
        ("Admin", "manage", "records"): "administrators manage academic records",
    }
    for triple, quote in expected.items():
        assert triple in triples, (triple, sorted(triples))
        req = triples[triple]
        assert req["quote"] == quote, (triple, req["quote"])
        assert H4_COORDINATED[req["start_char"]:req["end_char"]] == quote
    # The finance/music/logistics domains must not leak into an education brief.
    questions = " ".join(q["text"].lower() for q in result["questions"])
    for term in ("currency", "guitar", "parcel", "gps"):
        assert term not in questions, (term, questions)
    # No synthetic "Education technology" project type from a weak signal word.
    project_types = [r["statement"] for r in result["requirements"] if r["type"] == "project_type"]
    assert "Education technology" not in project_types, project_types
    assert result["quality_report"]["passed"] is True, result["quality_report"]["failures"]
