"""Deterministic Hindi / Marathi / Hinglish scope extraction.

Every quote is an exact slice of the original reply with character offsets onto
the original text; statements are canonical English so the Living Scope Ledger
can align a Hindi/Marathi reply with an English approved baseline. No machine
translation is stored or invented: the mapping is a transparent rule lexicon
(``app.services.lexicon``), and the canonical reading is derived on demand.

Rules run per segment only for Hindi/Marathi/mixed text. English rules remain in
``extractor.py`` so Round 2 English behaviour is unchanged.
"""

from __future__ import annotations

import re
from typing import Any

from app.services import extractor, lexicon
from app.services.evidence import make_evidence, verified

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_PUBLIC_PHONE_RE = re.compile(r"फोन|फ़ोन|\bphones?\b|मोबाइल|\bmobile\b", re.I)
_PUBLIC_PROFILE_RE = re.compile(r"प्रोफ़ाइल|प्रोफाइल|\bprofiles?\b", re.I)
_PRIVACY_NEGATION_RE = re.compile(
    r"दाखवू\s*नका|दाखवू\s*नको|शामिल\s*न\s*करें|शामिल\s*न\s*करा|समावेश\s*न\s*करा|"
    r"नहीं|नही|नको|नका|न\s*करें|न\s*करा|\bnahi\b|\bnahin\b|\bnot\b|\bnever\b|\bdo\s+not\b|\bdon't\b",
    re.I,
)
_CONDITION_RE = re.compile(
    r"(?:when|whenever|if|once|जब|अगर|यदि|जेव्हा|जर|\bjab\w*\b|\bagar\b|\byadi\b)\s+([^,.;।!?]+)",
    re.I,
)
_ROMAN_HINT = re.compile(
    r"\b(?:chahiye|chahie|karo|karein|karna|karne|kijiye|hoga|hogi|honge|nahi|nahin|hata|hatao|hata\s+do|"
    r"jodo|jodna|jodein|shamil|ke\s+liye|ki\s+zaroorat|mujhe|hume|humein|ahe|aahe|ahet|pahije|hava|havi|nako|kara|karun|dakhva|dakhvat|sathi|madhe)\b",
    re.I,
)


def is_multilingual_text(text: str) -> bool:
    return bool(_DEVANAGARI.search(text or "") or _ROMAN_HINT.search(text or ""))


def _rule(pattern: str, flags: int = re.IGNORECASE | re.UNICODE) -> re.Pattern[str]:
    return re.compile(pattern, flags)


# (key, compiled pattern, category, canonical statement, requirement type)
FEATURE_RULES: list[tuple[str, re.Pattern[str], str, str, str]] = [
    ("project_ecommerce", _rule(r"(?:ई-?कॉमर्स|ऑनलाइन\s*(?:स्टोर|स्टोअर|शॉप|दुकान)(?:\s*(?:वेबसाइट|वेबसाईट))?|online\s+(?:store|dukan|shop)|ecommerce\s+website)"), "ecommerce", "E-commerce website", "project_type"),
    ("project_education", _rule(r"(?:कॉलेज\s*(?:मैनेजमेंट|व्यवस्थापन|प्रबंधन)|महाविद्यालय\s*व्यवस्थापन|college\s+management)"), "education", "College management application", "project_type"),
    ("project_school", _rule(r"(?:(?:स्कूल|शाळ\w*|विद्यालय)[^।.!?\n]{0,32}?(?:मैनेजमेंट|व्यवस्थापन|प्रबंधन)(?:\s*(?:सिस्टम|प्रणाली|सिस्टम))?|(?:स्कूल|शाळ\w*|विद्यालय)\s*(?:सिस्टम|प्रणाली)|school\s+management(?:\s+(?:system|erp|software))?)"), "education", "School management system", "project_type"),
    ("project_lms", _rule(r"(?:लर्निंग\s*मैनेजमेंट|शिक्षण\s*(?:प्रणाली|व्यवस्थापन))"), "education", "Learning management system", "project_type"),
    ("project_mobile_banking", _rule(r"(?:मोबाइल\s*(?:बैंकिंग|बँकिंग)|mobile\s+banking)"), "fintech", "Mobile banking application", "project_type"),
    ("project_food", _rule(r"(?:फूड\s*(?:डिलीवरी|डिलिव्हरी|डिलेव्हरी)|खाना\s*डिलीवरी|food\s+delivery)"), "food_delivery", "Food delivery website", "project_type"),
    ("project_realestate", _rule(r"(?:रियल\s*एस्टेट|रिअल\s*एस्टेट|मालमत्ता\s*वेबसाइट|real\s+estate)"), "real_estate", "Real estate website", "project_type"),
    ("project_website", _rule(r"(?:वेबसाइट|वेबसाईट|संकेतस्थळ)"), "platform", "Website", "project_type"),
    ("product_listings", _rule(r"(?:(?:प्रोडक्ट|प्रॉडक्ट|उत्पादन?)\s*(?:लिस्टिंग|लिस्ट|सूची|कैटलॉग|यादी|पेज)|उत्पादांची\s*यादी|product\s+listings?|product\s+catalog(?:ue)?)"), "catalog", "Product catalogue", "deliverable"),
    ("product_browsing", _rule(r"(?:(?:प्रोडक्ट|प्रॉडक्ट|उत्पादन?|उत्पादने|उत्पादों|products?)\s*(?:को\s+)?(?:देख\w*|पाह\w*|ब्राउझ\w*|ब्राउज़\w*|browse\w*|dekh\w*)|(?:browse|dekh\w*|देख\w*|पाह\w*)\s+(?:the\s+|our\s+)?(?:products?|प्रोडक्ट|प्रॉडक्ट|उत्पादन?|उत्पादने|उत्पादों))"), "catalog", "Product browsing", "feature"),
    ("shopping_cart", _rule(r"(?:शॉपिंग\s*कार्ट|कार्ट|बास्केट|shopping\s+cart|\bcart\b)"), "cart", "Shopping cart", "feature"),
    ("guest_checkout", _rule(r"(?:गेस्ट\s*(?:चेकआउट|चेक\s*आउट)|guest\s+check\s?out)"), "orders", "Guest checkout", "feature"),
    ("checkout", _rule(r"(?:चेकआउट|चेक\s*आउट|\bcheckout\b)"), "orders", "Checkout and purchases", "feature"),
    ("online_payments", _rule(r"(?:ऑनलाइन\s*(?:पेमेंट्स?|पेमेंट|भुगतान)|(?:पेमेंट्स?|भुगतान)(?:\s*(?:करा|करें|कर|करणे|हवे|हवी|हवा|होणार|होगा|होगी|की\s*सुविधा))|online\s+payments?|payment\s+(?:karein|karna|karo|hoga|hogi|chahiye|ki\s+suvidha))"), "payments", "Online payments", "feature"),
    ("order_tracking", _rule(r"(?:(?:ऑर्डर|ऑर्डरचा|ऑर्डरचे)\s*(?:ट्रैकिंग|ट्रॅकिंग|ट्रैक|मागोवा)|\border\s+tracking\b|\border\s+track\b)"), "orders", "Order tracking", "feature"),
    ("customer_reviews", _rule(r"(?:(?:कस्टमर|ग्राहक|प्रोडक्ट|प्रॉडक्ट|उत्पाद)\s*(?:रिव्यू|रिव्ह्यू|समीक्षा|अभिप्राय|फीडबैक)(?:\s*(?:पेज|पृष्ठ|सेक्शन))?|(?:रिव्यू|रिव्ह्यू)(?:\s*(?:पेज|पृष्ठ|सेक्शन))?|customer\s+reviews?|review\s+page)"), "engagement", "Customer reviews", "deliverable"),
    ("wishlist", _rule(r"(?:विशलिस्ट|विश\s*लिस्ट|पसंदीदा\s*(?:उत्पाद|वस्तु|लिस्ट)?|आवडते\s*(?:उत्पादन|उत्पाद)?|wish\s?list)"), "engagement", "Wishlist", "feature"),
    ("blog", _rule(r"(?:ब्लॉग|\bblog\b)"), "engagement", "Blog section", "deliverable"),
    ("contact_page", _rule(r"(?:संपर्क\s*(?:पेज|पृष्ठ|पान|फॉर्म)|contact\s+(?:us\s+)?(?:page|form))"), "deliverable", "Contact page", "deliverable"),
    ("login", _rule(r"(?:(?:कस्टमर|ग्राहक|वापरकर्ता|विद्यार्थी|शिक्षक|यूजर|छात्र)?\s*(?:लॉगिन|लॉगइन|लॉग-इन|लॉग\s*इन)|(?:customer|user|student|teacher)\s+login|login\s+(?:karna|karo|karein|kijiye))"), "user_auth", "Customer login", "feature"),
    ("registration", _rule(r"(?:(?:कस्टमर|ग्राहक|विद्यार्थी|छात्र)?\s*(?:रजिस्ट्रेशन|पंजीकरण|नोंदणी)|(?:register|registration|sign\s?up)\s+(?:karna|karo|karein|करा|करें))"), "user_auth", "Customer registration", "feature"),
    ("notifications", _rule(r"(?:नोटिफिकेशन|अधिसूचना|सूचना|सूचित\s*कर|कळवा|\bnotifications?\b|\bnotify\b|\binform(?:s|ed|ing)?\b)"), "notifications", "Notifications", "feature"),
    ("attendance", _rule(r"(?:उपस्थिति|उपस्थिती|हजेरी|हजरी|attendance|hajeri)"), "attendance", "Attendance tracking", "feature"),
    ("exam_results", _rule(r"(?:परीक्षा\s*(?:परिणाम|निकाल)|निकाल|परिणाम|रिझल्ट|exam\s+results?|\bresults?\b)"), "education", "Exam results", "feature"),
    ("timetable", _rule(r"(?:वेळापत्रक|टाइमटेबल|समय\s*सारणी|timetable|time\s+table)"), "education", "Timetable", "feature"),
    ("fee_payment", _rule(r"(?:फीस|शुल्क|फी(?:\s|$)|\bfees?\b|\bfee\s+payments?\b|फी\s*(?:भुगतान|भरणा|भरा|जमा|भरतात|भरावी|भरावेत)|शुल्क\s*(?:भुगतान|भरणा|जमा))"), "payments", "Fee payment", "feature"),
    ("video_uploads", _rule(r"(?:वीडियो|व्हिडिओ|video\s+uploads?|lecture\s+videos?)"), "education", "Video uploads", "deliverable"),
    ("study_material", _rule(r"(?:अभ्यास\s*साहित्य|स्टडी\s*मटेरियल|नोट्स|study\s+material|pdf\s+notes?)"), "education", "Study material", "deliverable"),
    ("admin_dashboard", _rule(r"(?:एडमिन\s*(?:पैनल|डैशबोर्ड)|प्रशासन\s*पैनल|admin\s+(?:panel|dashboard))"), "dashboard", "Admin dashboard", "feature"),
    ("reports", _rule(r"(?:रिपोर्ट्स?|अहवाल|\breports?\b)"), "analytics", "Reporting and analytics", "feature"),
    ("booking", _rule(r"(?:बुकिंग|अपॉइंटमेंट|आरक्षण|booking|appointments?)"), "booking", "Booking and scheduling", "feature"),
    # --- music learning (Hindi / English code-mixed) ------------------------
    ("music_guitar", _rule(r"\bguitar\b|गिटार"), "music_education", "Guitar lessons", "feature"),
    ("music_keyboard", _rule(r"\bkeyboard\b|कीबोर्ड"), "music_education", "Keyboard lessons", "feature"),
    ("music_lessons_browse", _rule(r"lessons?\s*(?:देख\w*|पाह\w*|बघ\w*|browse\w*|dekh\w*)|(?:देख\w*|पाह\w*|browse\w*|dekh\w*)\s+lessons?"), "education", "Students view lessons", "feature"),
    ("music_practice_track", _rule(r"(?:daily\s+)?practice(?:\s+time)?\s*(?:track|ट्रॅक|ट्रैक|track\s*कर\w*)|(?:track|ट्रॅक|ट्रैक)\s+(?:daily\s+)?practice(?:\s+time)?"), "education", "Track daily practice", "feature"),
    ("lesson_upload_ml", _rule(r"lessons?\s*(?:upload|अपलोड)|upload\s+(?:new\s+)?lessons?"), "education", "Teachers upload lessons", "feature"),
    ("mobile_support_ml", _rule(r"(?:mobile|मोबाइल|मोबाईल)[^।.!?\n]{0,20}(?:अच्छा\s*चलना|work\s+well|चलना\s*चाहिए)"), "platform", "Mobile support", "constraint"),
    ("beginner_audience", _rule(r"\bbeginners?\b|शुरुआती|नवशिक्यां"), "education", "Beginner target audience", "constraint"),
    # --- delivery / logistics (Marathi) --------------------------------------
    ("logistics_request_ml", _rule(r"डिलिव्हरी\s*विनंती(?:\s*तयार\s*करू\s*शकतील)?"), "logistics", "Customer delivery requests", "feature"),
    ("logistics_tracking_ml", _rule(r"पार्सलचा\s*मागोवा(?:\s*घेऊ\s*शकतील)?"), "logistics", "Customer parcel tracking", "feature"),
    ("logistics_assign_ml", _rule(r"डिस्पॅचर[^।.!?\n]{0,40}?नियुक्त\s*करतील|डिलिव्हरी\s*ड्रायव्हर्सना\s*नियुक्त\s*करतील"), "logistics", "Dispatcher assigns deliveries to drivers", "feature"),
    ("logistics_status_ml", _rule(r"डिलिव्हरीची\s*स्थिती\s*अपडेट\s*कर\w*"), "logistics", "Driver updates delivery status", "feature"),
    ("logistics_complete_ml", _rule(r"डिलिव्हरी\s*पूर्ण\s*झाल्याची\s*नोंद\s*कर\w*"), "logistics", "Driver records completed deliveries", "feature"),
    # --- online learning (Hinglish) ------------------------------------------
    ("browse_courses_hinglish", _rule(r"courses?\s+browse\s+kar\s+(?:sakein?|saken|sake|sakti|sakte)"), "education", "Student course browsing", "feature"),
    ("complete_lessons_hinglish", _rule(r"lessons?\s+complete\s+(?:karein|kare|karo|kar\w*)"), "education", "Complete lessons", "feature"),
]

_PROVIDER_BRANDS: tuple[tuple[str, str], ...] = (
    ("razorpay", "Razorpay"), ("रेज़रपे", "Razorpay"), ("रेझरपे", "Razorpay"), ("रेजरपे", "Razorpay"), ("रेझरपे", "Razorpay"),
    ("stripe", "Stripe"), ("स्ट्राइप", "Stripe"),
    ("paypal", "PayPal"), ("पेपैल", "PayPal"), ("पेपाल", "PayPal"),
    ("phonepe", "PhonePe"), ("फोनपे", "PhonePe"),
    ("paytm", "Paytm"), ("पेटीएम", "Paytm"),
    ("payu", "PayU"), ("cashfree", "Cashfree"), ("instamojo", "Instamojo"),
)
_PROVIDER_BRAND_RE = re.compile(
    "|".join(sorted({re.escape(b) for b, _n in _PROVIDER_BRANDS}, key=len, reverse=True)),
    re.I,
)
_PROVIDER_ASSIGN_RE = re.compile(
    r"(?:होगा|होगी|होंगे|होईल|होणार|होणारे|होते|होता|होती|आहे|ahe|hoga|hogi|honge|hoyil|hot[ae]|will\s+be|is\b|से|ने|\bse\b|\bne\b|:|=)",
    re.I,
)
_PROVIDER_CUE_RE = re.compile(
    r"(?:पेमेंट|पेमेंट्स|भुगतान|payment|payments)\s*(?:प्रोवाइडर|प्रदाता|प्रोव्हायडर|गेटवे|provider|gateway|का|के|की|चा|ची|साठी|लिए|करता|करते|करण्या|se|ke|ka)|"
    r"(?:प्रोवाइडर|प्रदाता|provider)\s*(?:होगा|होगी|होणार|आहे|ahe|hoga|hogi|will\s+be|is)?",
    re.I,
)

_DURATION_RE = re.compile(
    r"(?P<n>\d+)\s*(?P<unit>दिनों|दिन|दिवसांत|दिवसात|दिवस|आठवड्यांत|आठवड्यात|आठवडे|आठवड्या|आठवडा|महिन्यांत|महिन्यात|महिने|महिन्या|महिना|महिनों|महीने|महीना|days?|weeks?|months?|din|hafte|hafton|saptah|mahine|mahina|mahino)\b",
    re.I,
)
_DELIVERY_CONTEXT_RE = re.compile(r"(?:डिलीवरी|डिलिव्हरी|डिलेव्हरी|delivery|लॉन्च|लाँच|launch|release|deadline|timeline|ready|तयार|प्रकल्प|project|पूर्ण|complete|finish)", re.I)
_BUDGET_RE = re.compile(
    r"(?:बजेट|बजट|budget)[^.!?।\n]{0,25}?(?:₹|rs\.?|inr)?\s*(?P<n>\d[\d,]*)\s*(?P<unit>हजार|लाख|करोड़|करोड|k|thousand|lakh|lakhs|crore|crores)?",
    re.I,
)


def _unit_en(unit: str) -> str:
    unit = unit.lower()
    if unit.startswith(("दिन", "दिवस", "din", "day")):
        return "days"
    if unit.startswith(("आठवड", "हफ्त", "सप्ताह", "hafte", "hafton", "saptah", "week")):
        return "weeks"
    return "months"


def _unit_hi(unit: str) -> str:
    unit = unit.lower()
    if unit.startswith(("दिन", "दिवस", "din", "day")):
        return "days"
    if unit.startswith(("आठवड", "हफ्त", "सप्ताह", "hafte", "hafton", "saptah", "week")):
        return "weeks"
    return "months"


def _brand_display(raw: str) -> str:
    canonical = lexicon.canonicalize(raw).strip().lower()
    for brand, display in _PROVIDER_BRANDS:
        if brand.lower() == raw.strip().lower() or brand.lower() == canonical:
            return display
    return raw.strip().capitalize()


def _clause_around(segment_text: str, start: int, end: int) -> str:
    """Exact substring around [start, end] bounded by sentence separators."""
    left = max(segment_text.rfind(sep, 0, start) for sep in (".", "!", "?", "।", "\n")) + 1
    rights = [segment_text.find(sep, end) for sep in (".", "!", "?", "।", "\n")]
    rights = [pos for pos in rights if pos != -1]
    right = min(rights) if rights else len(segment_text)
    return segment_text[left:right].strip()


def _segment_for_offset(segments: list[dict[str, Any]], offset: int) -> dict[str, Any] | None:
    for segment in segments:
        if segment["start"] <= offset < segment["end"]:
            return segment
    return segments[0] if segments else None


def _quote_ok(raw_text: str, segment: dict[str, Any], quote: str) -> str:
    quote = quote.strip()
    return quote if quote and quote in raw_text else ""


def extract_multilingual_requirements(
    raw_text: str,
    segments: list[dict[str, Any]],
    lang: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], set[str]]:
    """Extract canonical requirements with exact original-language quotes."""
    requirements: list[dict[str, Any]] = []
    categories: set[str] = set()
    seen: set[tuple[str, str]] = set()

    def add(key: str, category: str, statement: str, req_type: str, quote: str, segment: dict[str, Any], priority: str = "should", condition: str = "") -> None:
        quote = _quote_ok(raw_text, segment, quote)
        if not quote:
            return
        marker = (key, re.sub(r"\W+", " ", quote).strip().lower())
        if marker in seen:
            return
        seen.add(marker)
        evidence = make_evidence(raw_text, segment, quote)
        if not verified(evidence):
            return
        req = extractor._requirement(category, statement, req_type, quote, evidence, priority=priority)
        req["language"] = (lang or {}).get("code", "und")
        req["extraction_rule"] = f"multilingual:{key}"
        if condition:
            req["condition"] = condition
        requirements.append(req)
        categories.add(category)

    for segment in segments:
        text = segment["text"]
        condition_match = _CONDITION_RE.search(text)
        condition = (
            re.sub(r"\s+", " ", condition_match.group(1)).strip(" .,;:!?।")
            if condition_match else ""
        )
        # --- Rule-based features ------------------------------------------
        guest_spans: list[tuple[int, int]] = []
        for key, pattern, category, statement, req_type in FEATURE_RULES:
            if key == "checkout":
                continue
            for match in pattern.finditer(text):
                quote = match.group(0)
                if key == "guest_checkout":
                    guest_spans.append((match.start(), match.end()))
                add(
                    key, category, statement, req_type, quote, segment,
                    condition=condition if key == "notifications" else "",
                )
        # Generic checkout: skip matches that are part of "guest checkout".
        for key, pattern, category, statement, req_type in FEATURE_RULES:
            if key != "checkout":
                continue
            for match in pattern.finditer(text):
                if any(match.start() < ge and match.end() > gs for gs, ge in guest_spans):
                    continue
                add(key, category, statement, req_type, match.group(0), segment)
        # Education project type should win over the generic "website" word when
        # both appear ("college management website"); project_type merge at the
        # pipeline level keeps the specific type.

        # --- Payment provider answer --------------------------------------
        brand_match = _PROVIDER_BRAND_RE.search(text)
        if brand_match is not None:
            clause = _clause_around(text, brand_match.start(), brand_match.end())
            canonical_clause = lexicon.canonicalize(clause).lower()
            has_payment = bool(
                re.search(r"(?:पेमेंट|पेमेंट्स|भुगतान|payment|payments)", clause, re.I)
            )
            has_provider = (
                "provider" in canonical_clause
                or "gateway" in canonical_clause
                or bool(_PROVIDER_CUE_RE.search(clause))
                or bool(_PROVIDER_CUE_RE.search(canonical_clause))
            )
            has_assignment = bool(
                _PROVIDER_ASSIGN_RE.search(clause) or _PROVIDER_ASSIGN_RE.search(canonical_clause)
            )
            if has_provider or (has_payment and has_assignment):
                display = _brand_display(brand_match.group(0))
                add("payment_provider", "payments", f"Payment provider: {display}", "feature", clause, segment, priority="must")

        # --- Public phone / profile privacy exclusion ----------------------
        # "सार्वजनिक फोन नंबर दाखवू नका", "सार्वजनिक फ़ोन नंबर और
        # सार्वजनिक प्रोफ़ाइल शामिल न करें", "Phone numbers public nahi
        # chahiye but public profile nahi chahiye" are explicit exclusions,
        # not positive scope.  Keep the entire client sentence as the exact
        # quote/evidence (including both phone and profile when both occur).
        if _PUBLIC_PHONE_RE.search(text) and _PRIVACY_NEGATION_RE.search(text):
            quote = text.strip()
            has_profile = bool(_PUBLIC_PROFILE_RE.search(quote))
            statement = "Excluded: Show phone numbers" + (
                " or public profiles" if has_profile else ""
            )
            evidence = make_evidence(raw_text, segment, quote)
            if verified(evidence):
                req = extractor._requirement(
                    "privacy", statement, "exclusion", quote, evidence, priority="must"
                )
                req["language"] = (lang or {}).get("code", "und")
                req["extraction_rule"] = "multilingual:public_privacy_exclusion"
                req["exclusion"] = True
                req["polarity"] = "excluded"
                req["original_type"] = "constraint"
                req["reason"] = "Explicitly excluded (negated) in the client message."
                requirements.append(req)
                categories.add("privacy")

        # --- Timeline / delivery duration ---------------------------------
        duration_match = _DURATION_RE.search(text)
        if duration_match and _DELIVERY_CONTEXT_RE.search(text):
            clause = _clause_around(text, duration_match.start(), duration_match.end())
            number = lexicon.normalize_digits(duration_match.group("n"))
            unit = _unit_en(duration_match.group("unit"))
            statement = f"Delivery within {number} {unit}"
            add("timeline", "timeline", statement, "date", clause, segment, priority="must")

        # --- Budget --------------------------------------------------------
        budget_match = _BUDGET_RE.search(text)
        if budget_match:
            clause = _clause_around(text, budget_match.start(), budget_match.end())
            number = lexicon.normalize_digits(budget_match.group("n"))
            unit = (budget_match.group("unit") or "").strip()
            statement = f"Budget: {number} {unit}".strip()
            add("budget", "budget", statement, "constraint", clause, segment)

    return requirements, categories


# Deterministic clarification-question renderings. The review queue is built in
# English; when the client wrote in Hindi / Marathi / Hinglish the question is
# re-rendered through these templates (no machine translation, no invented
# meaning) and the English source wording stays attached as ``source_text``.
# Anything without a template stays in English and is explicitly marked so.
# (pattern on the English question, Hindi, Marathi, romanised Hinglish)
_QUESTION_RENDERINGS: list[tuple[re.Pattern[str], str, str, str]] = [
    # --- Music learning / online learning (checked before generic rows) ----
    (
        re.compile(r"audio\s+and\s+video\s+formats|upload\s+limits", re.I),
        "पहले रिलीज़ में शिक्षक कौन-से ऑडियो और वीडियो फ़ॉर्मैट अपलोड कर सकेंगे, और अपलोड की सीमा क्या होगी?",
        "पहिल्या रिलीजमध्ये शिक्षक कोणत्या ऑडिओ आणि व्हिडिओ फॉरमॅट अपलोड करू शकतील आणि अपलोड मर्यादा काय असेल?",
        "Pehle release mein teachers kaunse audio aur video formats upload kar sakenge, aur upload limit kya hogi?",
    ),
    (
        re.compile(r"recorded\s+lessons?\s+only|live\s+classes?", re.I),
        "पहले रिलीज़ में केवल रिकॉर्डेड पाठ होंगे या लाइव क्लासेस भी शामिल होंगी?",
        "पहिल्या रिलीजमध्ये फक्त रेकॉर्डेड धडे असतील की लाइव्ह क्लासेसही असतील?",
        "Pehle release mein sirf recorded lessons honge ya live classes bhi shamil hongi?",
    ),
    (
        re.compile(r"download\s+lessons?|streaming\s+only|offline\s+practice", re.I),
        "क्या छात्र ऑफ़लाइन अभ्यास के लिए पाठ डाउनलोड कर सकेंगे, या केवल स्ट्रीमिंग होगी?",
        "विद्यार्थी ऑफलाइन सरावासाठी धडे डाउनलोड करू शकतील, की फक्त स्ट्रीमिंग असेल?",
        "Kya students offline practice ke liye lessons download kar sakenge, ya sirf streaming hogi?",
    ),
    (
        re.compile(r"progress\s+be\s+measured|progress\s+measurement", re.I),
        "प्रगति कैसे मापी जाएगी: पूरे किए गए पाठ, अभ्यास का समय या मूल्यांकन?",
        "प्रगती कशी मोजली जाईल: पूर्ण झालेले धडे, सरावाचा वेळ की मूल्यमापन?",
        "Progress kaise measure hoga: complete lessons, practice time ya assessment?",
    ),
    (
        re.compile(r"teachers?\s+(?:view|see)\s+(?:individual\s+)?student\s+progress", re.I),
        "क्या शिक्षक प्रत्येक छात्र की प्रगति देख सकेंगे?",
        "शिक्षक प्रत्येक विद्यार्थ्याची प्रगती पाहू शकतील का?",
        "Kya teachers har student ka progress dekh sakenge?",
    ),
    (
        re.compile(r"(?:lessons?|courses?)\s+free|paid\s+individually|subscription[- ]based|free\s+versus\s+paid", re.I),
        "पाठ मुफ़्त होंगे, अलग से भुगतान वाले, या सब्सक्रिप्शन-आधारित?",
        "धडे मोफत असतील, स्वतंत्रपणे पैसे देऊन, की सदस्यता-आधारित?",
        "Lessons free honge, alag se paid, ya subscription-based?",
    ),
    (
        re.compile(r"licensed\s+and\s+owned|properly\s+licensed|uploaded\s+media", re.I),
        "अपलोड की गई सामग्री का लाइसेंस और स्वामित्व सुनिश्चित करने की ज़िम्मेदारी किसकी होगी?",
        "अपलोड केलेल्या सामग्रीचे परवाने आणि मालकी सुनिश्चित करण्याची जबाबदारी कोणाची असेल?",
        "Uploaded media ka license aur ownership confirm karne ki zimmedari kiski hogi?",
    ),
    (
        re.compile(r"uploaded\s+lessons?\s+be\s+reviewed|reviewed\s+or\s+approved", re.I),
        "क्या अपलोड किए गए पाठ छात्रों को दिखाने से पहले जाँचे या स्वीकृत किए जाएँगे?",
        "अपलोड केलेले धडे विद्यार्थ्यांना दाखवण्यापूर्वी तपासले किंवा मंजूर केले जातील का?",
        "Kya uploaded lessons students ko dikhane se pehle review ya approve kiye jayenge?",
    ),
    (
        re.compile(r"students?\s+and\s+teachers?\s+interact|teacher[- ]student\s+interaction", re.I),
        "छात्र और शिक्षक कैसे संवाद करेंगे (जैसे मैसेजिंग, फ़ीडबैक या सवाल)?",
        "विद्यार्थी आणि शिक्षक कसे संवाद करतील (उदा. मेसेजिंग, फीडबॅक किंवा प्रश्न)?",
        "Students aur teachers kaise interact karenge (jaise messaging, feedback ya questions)?",
    ),
    (
        re.compile(r"additional\s+instruments?", re.I),
        "क्या पहले रिलीज़ में गिटार और कीबोर्ड के अलावा अन्य वाद्य-यंत्र चाहिए?",
        "पहिल्या रिलीजमध्ये गिटार आणि कीबोर्ड व्यतिरिक्त इतर वाद्ये हवी आहेत का?",
        "Kya pehle release mein guitar aur keyboard ke alawa dusre instruments chahiye?",
    ),
    # --- Delivery / logistics ------------------------------------------------
    (
        re.compile(r"towns?\s+or\s+areas?|service\s+area|which\s+areas?", re.I),
        "पहले रिलीज़ में कौन-से शहर या क्षेत्र शामिल हैं?",
        "पहिल्या रिलीजमध्ये कोणती शहरे किंवा भाग समाविष्ट आहेत?",
        "Pehle release mein kaunse shehar ya areas shamil hain?",
    ),
    (
        re.compile(r"status\s+milestones?|live\s+GPS|live\s+location|live\s+tracking", re.I),
        "ग्राहकों को डिलीवरी स्थिति के चरण दिखने चाहिए या लाइव GPS लोकेशन?",
        "ग्राहकांना डिलिव्हरी स्थितीचे टप्पे दिसावेत की थेट GPS लोकेशन?",
        "Customers ko delivery status milestones dikhne chahiye ya live GPS location?",
    ),
    (
        re.compile(r"dispatchers?\s+assign|suggest\s+assignments|assign\s+drivers\s+manually", re.I),
        "क्या डिस्पैचर ड्राइवरों को मैन्युअली चुनेंगे या सिस्टम सुझाव देगा?",
        "डिस्पॅचर ड्रायव्हर्सना स्वतः नेमतील की सिस्टम सूचना देईल?",
        "Kya dispatchers drivers ko manually assign karenge ya system suggestion dega?",
    ),
    (
        re.compile(r"delivery\s+time\s+windows?", re.I),
        "क्या डिलीवरी के लिए समय-सीमा (टाइम विंडो) ज़रूरी है?",
        "डिलिव्हरीसाठी वेळेच्या मर्यादा (टाइम विंडो) आवश्यक आहेत का?",
        "Kya delivery ke liye time windows zaroori hain?",
    ),
    (
        re.compile(r"proof\s+is\s+needed\s+to\s+mark\s+a\s+delivery|proof\s+of\s+delivery", re.I),
        "डिलीवरी सफल मानने के लिए कौन-सा प्रमाण चाहिए: प्राप्तकर्ता का नाम, OTP, हस्ताक्षर या फ़ोटो?",
        "डिलिव्हरी यशस्वी मानण्यासाठी कोणता पुरावा हवा: प्राप्तकर्त्याचे नाव, OTP, सही की फोटो?",
        "Delivery successful mark karne ke liye kya proof chahiye: recipient name, OTP, signature ya photo?",
    ),
    (
        re.compile(r"failed\s+deliver(?:y|ies)|reattempts?", re.I),
        "असफल डिलीवरी और दोबारा कोशिश को कैसे संभाला जाएगा?",
        "अयशस्वी डिलिव्हरी आणि पुन्हा प्रयत्न कसे हाताळले जातील?",
        "Failed deliveries aur reattempts ko kaise handle kiya jayega?",
    ),
    (
        re.compile(r"calculate\s+routes?|route\s+optimization|only\s+record\s+assigned", re.I),
        "क्या सिस्टम रूट की गणना करेगा या केवल सौंपी गई डिलीवरी दर्ज करेगा?",
        "सिस्टम मार्ग (रूट) मोजेल की फक्त नेमलेल्या डिलिव्हरीची नोंद ठेवेल?",
        "Kya system routes calculate karega ya sirf assigned deliveries record karega?",
    ),
    (
        re.compile(r"vehicle\s+and\s+driver\s+eligibility|vehicle\s+eligibility", re.I),
        "वाहन और ड्राइवर पात्रता के क्या नियम होंगे (लाइसेंस, वाहन प्रकार, दस्तावेज़)?",
        "वाहन आणि ड्रायव्हर पात्रतेचे कोणते नियम असतील (परवाना, वाहन प्रकार, कागदपत्रे)?",
        "Vehicle aur driver eligibility ke kya rules honge (licence, vehicle type, documents)?",
    ),
    (
        re.compile(r"traffic\s+or\s+maps\s+data\s+provider|maps\s+data\s+provider", re.I),
        "यातायात या मैप्स डेटा प्रदाता (यदि कोई हो) कौन-सा उपयोग किया जाएगा?",
        "वाहतूक किंवा नकाशे डेटा प्रदाता (असल्यास) कोणता वापरला जाईल?",
        "Traffic ya maps data provider (agar koi ho) kaunsa use hoga?",
    ),
    # --- Platform questions ---------------------------------------------------
    (
        re.compile(r"devices?\s+and\s+browsers?", re.I),
        "कौन-से डिवाइस और ब्राउज़र ऐप को सपोर्ट करने चाहिए?",
        "कोणती डिव्हाइस आणि ब्राउझर अॅपने सपोर्ट करावेत?",
        "Kaunse devices aur browsers app ko support karne chahiye?",
    ),
    (
        re.compile(r"payment\s+(?:provider|gateway|service\s+provider)", re.I),
        "कौन-सा भुगतान प्रदाता (पेमेंट गेटवे) इस्तेमाल होगा?",
        "कोणता पेमेंट प्रदाता (पेमेंट गेटवे) वापरला जाईल?",
        "Payment provider (gateway) kaunsa use hoga?",
    ),
    (
        re.compile(r"currenc|payment\s+methods?\b", re.I),
        "कौन-सी मुद्राएँ और भुगतान विधियाँ समर्थित होनी चाहिए?",
        "कोणत्या चलने आणि पेमेंट पद्धती समर्थित असाव्यात?",
        "Kaunsi currencies aur payment methods support karni hain?",
    ),
    (
        re.compile(r"refund|failed[- ]payment", re.I),
        "रिफंड और असफल भुगतान की नीति क्या होगी?",
        "रिफंड आणि अयशस्वी पेमेंटचे धोरण काय असेल?",
        "Refund aur failed payment ki policy kya hogi?",
    ),
    (
        re.compile(r"delivery|shipping", re.I),
        "डिलीवरी और शिपिंग की क्या ज़रूरतें हैं?",
        "डिलिव्हरी आणि शिपिंगच्या काय आवश्यकता आहेत?",
        "Delivery aur shipping ki kya requirements hain?",
    ),
    (
        re.compile(r"product\s+(?:names?|descriptions?|images?|data|content)|who\s+provides?\s+.*content", re.I),
        "उत्पाद के नाम, विवरण, तस्वीरें और सामग्री कौन देगा?",
        "उत्पादनांची नावे, वर्णन, प्रतिमा आणि मजकूर कोण देणार?",
        "Product names, descriptions, images aur content kaun dega?",
    ),
    (
        re.compile(r"\bpages?\b", re.I),
        "लॉन्च के समय वेबसाइट में कौन-से पेज होने चाहिए?",
        "लॉन्चच्या वेळी वेबसाइटवर कोणती पाने असावीत?",
        "Launch ke time website mein kaunse pages hone chahiye?",
    ),
    (
        re.compile(r"notification|sms|whatsapp|reminder", re.I),
        "सूचनाएँ किस चैनल से और कब भेजी जानी चाहिए?",
        "सूचना कोणत्या माध्यमातून आणि कधी पाठवल्या पाहिजेत?",
        "Notifications kis channel se aur kab bheji jani chahiye?",
    ),
    (
        re.compile(r"budget|cost|price|pricing|payment\s+terms?", re.I),
        "इस प्रोजेक्ट का बजट कितना है?",
        "या प्रकल्पाचे बजेट किती आहे?",
        "Is project ka budget kitna hai?",
    ),
    (
        re.compile(r"timeline|deadline|launch\s+date|by\s+when|when\s+should|duration", re.I),
        "प्रोजेक्ट कब तक पूरा होना चाहिए?",
        "प्रकल्प कधीपर्यंत पूर्ण व्हावा?",
        "Project kab tak complete hona chahiye?",
    ),
    (
        re.compile(r"attendance", re.I),
        "उपस्थिति कैसे दर्ज की जाएगी?",
        "हजेरी कशी नोंदवली जाईल?",
        "Attendance kaise mark hogi?",
    ),
    (
        re.compile(r"booking|appointment|reservation|slot", re.I),
        "बुकिंग और अपॉइंटमेंट कैसे काम करेंगे?",
        "बुकिंग आणि अपॉइंटमेंट कसे चालतील?",
        "Booking aur appointment kaise kaam karenge?",
    ),
    (
        re.compile(r"report|analytic|dashboard|export", re.I),
        "कौन-सी रिपोर्ट्स और डैशबोर्ड चाहिए?",
        "कोणते अहवाल आणि डॅशबोर्ड हवे आहेत?",
        "Kaunsi reports aur dashboard chahiye?",
    ),
    (
        re.compile(r"\broles?\b|permission|who\s+can|access\s+rights|user\s+rights", re.I),
        "किन भूमिकाओं को कौन-सी पहुँच चाहिए?",
        "कोणत्या भूमिकांना कोणता प्रवेश हवा आहे?",
        "Kis role ko kaunsa access chahiye?",
    ),
    (
        re.compile(r"integrat|third[- ]party|sms|email\s+service|api\b", re.I),
        "किन बाहरी सेवाओं (इंटीग्रेशन) से जोड़ना है?",
        "कोणत्या बाह्य सेवांशी (इंटिग्रेशन) जोडायचे आहे?",
        "Kis third-party service se integrate karna hai?",
    ),
]


def _question_target(lang: dict[str, Any] | None) -> tuple[str, int] | None:
    """Return (template column key, index into _QUESTION_RENDERINGS rows) target."""
    if not lang:
        return None
    code = lang.get("code")
    if code not in {"hi", "mr", "mixed"} and not lang.get("romanized"):
        return None
    scripts = " ".join(str(script).lower() for script in (lang.get("scripts") or []))
    has_devanagari = "devanagari" in scripts
    primary = lang.get("primary") or "en"
    if lang.get("romanized") and not has_devanagari:
        # Hinglish (Latin script) gets romanised Hindi questions; romanised
        # Marathi has no vetted templates yet, so it discloses English.
        return ("hi_roman", 3) if primary == "hi" else None
    if primary == "mr":
        return ("mr", 2)
    if primary == "hi" or has_devanagari:
        return ("hi", 1)
    return None


# Column positions in each _QUESTION_RENDERINGS row: 0 pattern, 1 hi, 2 mr, 3 hi_roman
def questions_for_language(questions: list[dict[str, Any]], lang: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Render clarification questions in the detected client language.

    Every question keeps the English ``source_text`` so reviewers can audit the
    wording. Questions without a deterministic template stay in English and are
    flagged with ``translated: False`` and a ``translation_note`` (never a
    fabricated translation).
    """
    target = _question_target(lang)
    rendered: list[dict[str, Any]] = []
    used_texts: set[str] = set()
    for question in questions:
        item = dict(question)
        source_text = item.get("text", "")
        if target is None:
            item.update(
                {
                    "language": "en",
                    "source_text": source_text,
                    "translated": False,
                    "translation_note": "English input; questions are generated in English.",
                }
            )
            rendered.append(item)
            continue
        key, column = target
        rendered_text: str | None = None
        duplicate_suppressed = False
        for pattern, *variants in _QUESTION_RENDERINGS:
            if pattern.search(source_text):
                candidate = variants[column - 1]
                # A broad template may match several distinct English questions
                # (for example three logistics questions mention "delivery").
                # Never show the same rendered question twice: the first keeps
                # the template, the rest stay in English with an honest note.
                if candidate not in used_texts:
                    rendered_text = candidate
                    used_texts.add(candidate)
                else:
                    duplicate_suppressed = True
                break
        if rendered_text is not None:
            item.update(
                {
                    "language": key,
                    "text": rendered_text,
                    "source_text": source_text,
                    "translated": True,
                    "translation_note": "Deterministic template rendering; verify before sending.",
                }
            )
        else:
            note = (
                f"Duplicate {key} template already used for another question; shown in English."
                if duplicate_suppressed
                else f"No deterministic {key} template for this question; shown in English."
            )
            item.update(
                {
                    "language": "en",
                    "source_text": source_text,
                    "translated": False,
                    "translation_note": note,
                }
            )
        rendered.append(item)
    return rendered
