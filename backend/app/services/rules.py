"""Deterministic rule modules: vague terms, missing decisions, conflicts,
acceptance gaps and dependencies. Every finding carries a four-part
explanation plus source evidence."""

import re
import uuid
from typing import Any

from app.services.evidence import make_evidence

VAGUE_TERMS: dict[str, tuple[str, str, str, str]] = {
    "fast": ("Define a measurable target.", "Different owners may interpret speed differently.", "A performance target may be assumed without agreement.", "What load time is acceptable?"),
    "quick": ("Define a measurable target and deadline.", "A vague deadline causes scheduling disputes.", "The agreed launch date is missed.", "What is the target launch date?"),
    "quickly": ("Define a measurable target and deadline.", "A vague deadline causes scheduling disputes.", "The agreed launch date is missed.", "Does “quickly” mean a launch date or a speed target, and what exact value applies?"),
    "slow": ("Define the unacceptable threshold.", "No shared definition of slow.", "Performance is rejected at review.", "What response time is unacceptable?"),
    "simple": ("Describe the exact screens and steps.", "Different users call different flows simple.", "A built flow is rejected as too complex.", "Which user tasks must feel simple, and what measurable criteria define that?"),
    "easy": ("Name the role and task.", "Ease is subjective without a task.", "The interface fails real users.", "Which user task must be easy, and for whom?"),
    "easily": ("Name the role, task and success measure.", "Ease is subjective without a task.", "The interface fails real users.", "Which user task must be easy, and for whom?"),
    "user-friendly": ("Specify users and usability criteria.", "No measurable usability target.", "Design sign-off is delayed.", "What usability criteria should be met?"),
    "modern": ("List the visual style or references.", "Different people picture different designs.", "A design is built and rejected, causing rework.", "What does modern mean? Any reference sites or brand guidelines?"),
    "attractive": ("Describe specific visual attributes or reference designs.", "Attractiveness is subjective and not testable.", "The design is rejected at review despite best effort.", "Which visual attributes or reference designs define attractive?"),
    "nice": ("Replace with specific attributes.", "Not testable.", "Review is subjective.", "Which specific attributes are required?"),
    "good": ("Replace with specific attributes.", "Not testable.", "Review is subjective.", "Which specific attributes are required?"),
    "better": ("State the baseline and target.", "No comparison point.", "Improvement cannot be verified.", "Better than what, and by how much?"),
    "efficient": ("Define the metric to improve.", "Efficiency has no agreed measure.", "Optimisation targets the wrong thing.", "Which metric should improve?"),
    "as soon as possible": ("Agree a specific date.", "No date can be planned against.", "Delivery expectations diverge.", "What is the binding launch date?"),
    "asap": ("Agree a specific date.", "No date can be planned against.", "Delivery expectations diverge.", "What is the binding launch date?"),
    "sometimes": ("State when the behaviour applies.", "Edge cases are undefined.", "Inconsistent behaviour reported.", "When should this behaviour apply?"),
    "etc": ("List the remaining items explicitly.", "Scope is open-ended.", "Extra work is disputed.", "What are the remaining items?"),
    "and so on": ("List the remaining items explicitly.", "Scope is open-ended.", "Extra work is disputed.", "What are the remaining items?"),
    "several": ("Give an exact number or range.", "Quantity is undefined.", "Estimate is wrong.", "How many exactly?"),
    "a few": ("Give an exact number or range.", "Quantity is undefined.", "Estimate is wrong.", "How many exactly?"),
    "appropriate": ("State who decides and by which rule.", "Decision authority is unclear.", "Approval is blocked.", "Who decides what is appropriate?"),
    "seamless": ("Describe integrations and failure behaviour.", "No failure-path definition.", "Integration breaks in production.", "What integrations and failure states must be handled?"),
    "robust": ("Specify error rates and recovery.", "Reliability is untestable.", "Outages exceed expectations.", "What error rate and recovery behaviour are expected?"),
    "scalable": ("State users, data volume and growth period.", "Capacity has no target.", "System fails at launch.", "What load and growth should be supported?"),
    "clean": ("Describe layout and spacing rules.", "Style is subjective.", "Design is rejected.", "What layout rules define clean?"),
    "soon": ("Agree a specific date.", "No date can be planned.", "Timeline dispute.", "What is the target date?"),
    "accurate": ("State the required accuracy and how it will be measured.", "Accuracy has no threshold or test set.", "The model is judged subjectively at review.", "What accuracy threshold and evaluation dataset should be used?"),
    "reliable": ("Define uptime, failure rates and recovery expectations.", "Reliability is untestable without targets.", "Outages exceed expectations.", "What uptime and recovery targets are required?"),
    "professional": ("Describe the visual and content standards expected.", "Professional is subjective.", "Design is rejected at review.", "What brand or design references define professional?"),
    "premium": ("Describe the visual and content standard expected.", "Premium is subjective without a reference.", "Design is rejected at review despite best effort.", "What visual, brand or content standards define premium?"),
    "affordable": ("State the budget or cost ceiling.", "Affordability has no agreed limit.", "The solution is built outside budget.", "What budget or monthly cost ceiling applies?"),
    "intuitive": ("Name the user, task and success measure.", "Intuition differs by user.", "Users cannot complete the flow.", "Which task must be intuitive, and how will it be tested?"),
    "secure": ("State the security standard, threats and controls required.", "Security is not measurable as written.", "A compliance or security review fails.", "Which security standards and threats must be addressed?"),
    "stable": ("Define error rates and load conditions.", "Stability has no measurable target.", "Failures appear under real load.", "What load and error rate define stable?"),
    "instant": ("State the maximum latency and test conditions.", "Instant is not a measurable performance target.", "Performance is judged subjectively or fails in real conditions.", "What maximum response or transfer time defines instant, under what load?"),
    "instantly": ("State the maximum latency and test conditions.", "Instantly is not a measurable performance target.", "Performance is judged subjectively or fails in real conditions.", "What maximum load or response time defines instantly, under what load?"),
    "perfect": ("Define the measurable behaviour and test conditions.", "Perfect is not testable as written.", "Acceptance is subjective.", "What measurable behaviour and test conditions define perfect?"),
    "perfectly": ("Define the measurable behaviour and test conditions.", "Perfectly is not testable as written.", "Acceptance is subjective.", "What measurable behaviour and test conditions define working perfectly?"),
    "every device": ("List the exact devices, browsers and versions.", "Every device is unbounded and untestable.", "Some devices fail and acceptance is disputed.", "Which devices, browsers and versions must be supported?"),
    "beautiful": ("Describe specific visual attributes or reference designs.", "Beauty is subjective and not testable.", "The design is rejected at review.", "Which visual attributes or reference designs define beautiful?"),
    "easy to use": ("Name the user, task and success measure.", "Usability is subjective without a task.", "The interface fails real users.", "Which user task must be easy to use, and how will it be tested?"),
    "easy to understand": ("Name the audience and the information to understand.", "Clarity is subjective without an audience.", "Users misunderstand the interface.", "Which audience and information must be easy to understand?"),
    "user friendly": ("Specify users and usability criteria.", "No measurable usability target.", "Design sign-off is delayed.", "What usability criteria should be met?"),
    "high performance": ("State latency, throughput and test conditions.", "Performance has no agreed target.", "The system fails under expected load.", "What latency and throughput targets define high performance?"),
    "highly secure": ("State the security standard, threats and controls required.", "Security is not measurable as written.", "A compliance or security review fails.", "Which security standards and threats must be addressed?"),
    "completely secure": ("State the security standard, threats and controls required.", "Absolute security is not measurable.", "A compliance or security review fails.", "Which security standards and threats must be addressed?"),
    "safe": ("State the safety or security standard required.", "Safety is not measurable as written.", "A review fails because no standard was agreed.", "Which safety or security standard applies?"),
    "always available": ("Define uptime, maintenance windows and recovery targets.", "Availability has no measurable target.", "Outages exceed expectations.", "What uptime and recovery targets are required?"),
    "error-free": ("Define acceptable error rates and test coverage.", "Zero errors is not a testable acceptance rule.", "Defects are disputed at release.", "What error rate and test coverage are acceptable?"),
    "smooth": ("Define the measurable interaction or performance target.", "Smoothness is subjective.", "The experience is rejected at review.", "What measurable behaviour defines smooth?"),
    "smoothly": ("Define the measurable interaction or performance target.", "Smoothness is subjective.", "The experience is rejected at review.", "What measurable behaviour defines smooth?"),
    "limited": ("State the exact budget, time or capacity limit.", "A limit with no number cannot be planned or tested.", "Work is scoped beyond the real budget or capacity.", "What exact budget or capacity limit applies?"),
    "maybe": ("Confirm whether this is required or optional.", "Optional ideas treated as commitments cause rework.", "Unconfirmed features enter scope, or a needed one is dropped.", "Is this confirmed as required, or still optional?"),
    "perhaps": ("Confirm whether this is required or optional.", "Optional ideas treated as commitments cause rework.", "Unconfirmed features enter scope, or a needed one is dropped.", "Is this confirmed as required, or still optional?"),
    "possibly": ("Confirm whether this is required or optional.", "Optional ideas treated as commitments cause rework.", "Unconfirmed features enter scope, or a needed one is dropped.", "Is this confirmed as required, or still optional?"),
    "probably": ("Confirm whether this is required or optional.", "Optional ideas treated as commitments cause rework.", "Unconfirmed features enter scope, or a needed one is dropped.", "Is this confirmed as required, or still optional?"),
    "might": ("Confirm whether this is required or optional.", "Optional ideas treated as commitments cause rework.", "Unconfirmed features enter scope, or a needed one is dropped.", "Is this confirmed as required, or still optional?"),
    "not sure": ("Confirm which part of the statement is decided.", "Uncertain statements must not be treated as agreed scope.", "A tentative detail is built as a firm commitment or dropped by mistake.", "Is this confirmed as required, or still optional?"),
    "not certain": ("Confirm which part of the statement is decided.", "Uncertain statements must not be treated as agreed scope.", "A tentative detail is built as a firm commitment or dropped by mistake.", "Is this confirmed as required, or still optional?"),
    "unsure": ("Confirm which part of the statement is decided.", "Uncertain statements must not be treated as agreed scope.", "A tentative detail is built as a firm commitment or dropped by mistake.", "Is this confirmed as required, or still optional?"),
    "uncertain": ("Confirm which part of the statement is decided.", "Uncertain statements must not be treated as agreed scope.", "A tentative detail is built as a firm commitment or dropped by mistake.", "Is this confirmed as required, or still optional?"),
    "tentative": ("Confirm whether this is required or optional.", "Optional ideas treated as commitments cause rework.", "Unconfirmed features enter scope, or a needed one is dropped.", "Is this confirmed as required, or still optional?"),
    "i think": ("Confirm whether this is required or optional.", "A personal guess is not a client commitment.", "A tentative detail is built as agreed scope.", "Is this confirmed as required, or still optional?"),
    "we think": ("Confirm whether this is required or optional.", "A personal guess is not a client commitment.", "A tentative detail is built as agreed scope.", "Is this confirmed as required, or still optional?"),
    "i guess": ("Confirm whether this is required or optional.", "A guess is not a client commitment.", "A tentative detail is built as agreed scope.", "Is this confirmed as required, or still optional?"),
    "we guess": ("Confirm whether this is required or optional.", "A guess is not a client commitment.", "A tentative detail is built as agreed scope.", "Is this confirmed as required, or still optional?"),
    "if possible": ("Confirm whether this is a must-have or a nice-to-have.", "Nice-to-haves can crowd out committed scope.", "Optional work displaces required scope.", "Is this confirmed as required, or still optional?"),
    "hopefully": ("Confirm whether this is required or only desirable.", "A wish is not a testable commitment.", "A desirable item is treated as agreed scope.", "Is this confirmed as required, or still optional?"),
}

# Uncertainty cues mark a sentence as tentative rather than confirmed. They are
# checked against the containing sentence because the cue often sits outside
# the exact quoted phrase ("We also need booking maybe" -> quote "booking").
UNCERTAINTY_CUES = re.compile(
    r"\b(?:maybe|perhaps|possibly|probably|might|not\s+sure|not\s+certain|unsure|uncertain|"
    r"tentative(?:ly)?|i\s+think|we\s+think|i\s+guess|we\s+guess|if\s+possible|hopefully)\b",
    re.I,
)

# Explicit page inventories: a stated page/screen count or an explicit list of
# named pages answers the generic "how many pages or screens?" decision.
_PAGE_NAME = (
    r"(?:home|about(?:\s+us)?|menu|gallery|contact(?:\s+us)?|services?|pricing|blog|faq|"
    r"portfolio|shop|products?|cart|checkout|login|register|sign[- ]?up|dashboard|"
    r"profile|terms|privacy|landing)"
)
PAGE_COUNT_RE = re.compile(
    r"\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|single)[\s-]+(?:pages?|screens?)\b",
    re.I,
)
PAGE_LIST_RE = re.compile(
    rf"\b{_PAGE_NAME}(?:\s+pages?)?\s*(?:,|/|&|\band\b)\s*(?:the\s+)?{_PAGE_NAME}(?:\s+pages?)?(?:\s*(?:,|/|&|\band\b)\s*(?:the\s+)?{_PAGE_NAME}(?:\s+pages?)?)*\b",
    re.I,
)


def page_inventory_answered(all_text: str) -> bool:
    """True when the brief states a page count or an explicit list of pages."""
    text = all_text or ""
    if PAGE_COUNT_RE.search(text):
        return True
    for match in PAGE_LIST_RE.finditer(text):
        before = text[max(0, match.start() - 32) : match.start()]
        series = match.group(0)
        if ":" in before or re.search(r"\b(?:pages?|screens?|include[sd]?|with)\s*$", before, re.I) or series[:1].isupper():
            return True
    return False

DECISION_CHECKS: dict[str, list[str]] = {
    "ecommerce": [
        "Which pages should the website include at launch?",
        "Who provides product names, descriptions, images and content?",
        "What are the delivery and shipping requirements?",
    ],
    "payments": [
        "Which payment provider or methods should be supported?",
        "Which currencies and payment methods must be supported?",
        "What is the refund and failed-payment handling policy?",
    ],
    "catalog": [],
    "search": [],
    "orders": [],
    "user_auth": [],
    "platform": [],
    "notifications": [
        "Which notification channel(s) should be used (in-app, email, SMS, push)?",
    ],
    "mobile": [
        "Which Android and iOS versions must be supported?",
        "Does the app need to work offline?",
        "Who owns the App Store and Play Store accounts?",
        "Which push notification events are required?",
    ],
    "ai_ml": [
        "Where does the training data come from, and who owns it?",
        "What accuracy or evaluation metric must the model meet?",
        "How will the model be evaluated before launch?",
        "Where will the model be deployed and monitored?",
    ],
    "iot": [
        "Which hardware devices and sensors are being used, and who supplies them?",
        "How does the device connect to the internet?",
        "How often must sensor data be collected?",
        "How is the device powered and calibrated?",
    ],
    "api": [
        "Which authentication method should the API use?",
        "Which endpoints and request/response contracts are required?",
        "What rate limits apply?",
        "Which external systems must the API integrate with?",
    ],
    "saas": [
        "What subscription plans and pricing model are required?",
        "Which payment and billing provider should be used?",
        "How should tenants and their data be isolated?",
        "Is a free trial required?",
    ],
    "erp": [
        "Which ERP modules are in scope at launch?",
        "Which roles and permissions are required?",
        "What data must be migrated from existing systems?",
    ],
    "education": [],
    "healthcare": [
        "Which health data regulations must be met?",
        "Which appointment and patient workflows are in scope?",
        "Which external systems (labs, calendars, records) must integrate?",
    ],
    "fintech": [
        "Which payment networks must be supported?",
    ],
    "desktop": [
        "Which operating systems and versions must be supported?",
        "How will the application be distributed and updated?",
    ],
    "data": [
        "Where does the data come from, and who owns it?",
        "How often must data be refreshed?",
        "What retention and access rules apply?",
    ],
}

DIMENSIONS = {
    "vague_term": "ambiguity",
    "missing_decision": "missing_decision",
    "conflict": "conflict",
    "acceptance_gap": "weak_acceptance",
    "dependency": "unclear_responsibility",
}

# Source-kind labels keep client-stated facts separate from AI interpretation,
# missing information and suggested dependencies (used by the API and UI).
SOURCE_KIND_BY_TYPE = {
    "conflict": "client_stated",
    "vague_term": "ai_interpretation",
    "missing_decision": "missing_information",
    "acceptance_gap": "ai_interpretation",
    "dependency": "suggested",
}

NUMERIC_DEADLINE = re.compile(r"\b(?:within|in|by|under)\s+(\d+)\s*(days?|weeks?|months?)\b", re.I)
CHANGED_DEADLINE = re.compile(
    r"\b(?:changed|updated|moved|extended|revised|pushed|set)\b[^.!?\n]{0,60}?\bto\s+(\d+)\s*(days?|weeks?|months?)\b",
    re.I,
)
DATE_DEADLINE = re.compile(r"\b(?:by|on|before)\s+([A-Z][a-z]+\s+\d{1,2}(?:,\s*\d{4})?|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\b")
SUBJECTIVE_ACCEPTANCE = re.compile(
    r"\b(work|working|function|functions|fast|quick|quickly|soon|modern|attractive|beautiful|simple|easy|easily|good|nice|smooth|smoothly|seamless|user[- ]friendly|robust|premium|perfect|perfectly|instant|instantly|secure)\b",
    re.I,
)

_OPEN_DECISION = re.compile(
    r"\b(?:not|haven't|have not|has not|never)\s+(?:yet\s+)?(?:decided|selected|chosen|picked|confirmed|"
    r"agreed|settled|finali[sz]ed|final|determined)\b|\bundecided\b|\bto be (?:decided|confirmed|finali[sz]ed)\b|"
    r"\bstill\s+(?:being\s+)?(?:decid\w+|finali[sz]\w+|confirm\w+)\b",
    re.I,
)

_counter = 0


def _fid(prefix: str) -> str:
    global _counter
    _counter += 1
    return f"{prefix}_{uuid.uuid4().hex[:8]}_{_counter:03d}"


def reset_counters() -> None:
    global _counter
    _counter = 0


def is_open_decision(text: str) -> bool:
    return bool(_OPEN_DECISION.search(text or ""))


def strip_open_decisions(text: str) -> str:
    """Remove sentences that explicitly leave a decision open.

    Keyword matching must not treat words inside "we have not finalised the
    payment networks" as if the question had been answered.
    """
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text or "")
    return " ".join(sentence for sentence in sentences if not is_open_decision(sentence))


def _finding(
    kind: str,
    title: str,
    hint: str,
    risk: str,
    wrong: str,
    question: str,
    evidence: list[dict[str, Any]],
    severity: str,
    trigger: str = "",
    module: str = "",
    confidence: float = 0.9,
    source_kind: str | None = None,
    priority_num: int | None = None,
    order: int | None = None,
) -> dict[str, Any]:
    finding = {
        "id": _fid(kind.split("_")[0]),
        "type": kind,
        "dimension": DIMENSIONS.get(kind, "ambiguity"),
        "issue": title,
        "why_it_matters": hint,
        "what_could_go_wrong": wrong,
        "clarification_question": question,
        "title": title,
        "detail": risk,
        "trigger_text": trigger,
        "severity": severity,
        "module": module or kind,
        "evidence": evidence,
        "confidence": confidence,
        "source_kind": source_kind or SOURCE_KIND_BY_TYPE.get(kind, "ai_interpretation"),
        "requires_human_review": kind in {"conflict", "missing_decision"} or (
            kind == "vague_term" and (trigger or "").lower() in {"secure", "instant", "instantly", "premium"}
        ),
    }
    if priority_num is not None:
        finding["priority_num"] = priority_num
    if order is not None:
        finding["order"] = order
    return finding


def findings_from_decision_specs(
    specs: list[dict[str, Any]], segments: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Turn domain-profile decision specs into missing_decision findings.

    Findings make the missing decisions visible in the Risk Radar and let the
    question builder turn each of them into a prioritised clarification
    question linked to a finding id.
    """
    findings: list[dict[str, Any]] = []
    for spec in specs or []:
        if not spec.get("question"):
            continue
        category = str(spec.get("category") or "")
        anchor = next((s for s in segments if category and category in s["text"].lower()), None)
        if anchor is None:
            anchor = segments[0] if segments else None
        if anchor is None:
            continue
        finding = _finding(
            "missing_decision",
            spec["statement"],
            "This decision is not stated in the client brief.",
            "Confirm before drafting the final scope.",
            "An assumption is built into scope and later rejected.",
            spec["question"],
            [make_evidence("", anchor, anchor["text"])],
            "high",
            "",
            "missing_decisions",
            0.8,
            source_kind="missing_information",
            priority_num=int(spec.get("priority_num") or 2),
            order=int(spec.get("order", 1000)),
        )
        findings.append(finding)
    return findings


def detect_vague_terms(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    # Longest phrase first so "every device" is one finding, not "device".
    ordered_terms = sorted(VAGUE_TERMS.items(), key=lambda item: len(item[0]), reverse=True)
    for segment in segments:
        lower = segment["text"].lower()
        claimed: list[tuple[int, int]] = []
        for term, (hint, risk, wrong, question) in ordered_terms:
            for match in re.finditer(rf"\b{re.escape(term)}\b", lower):
                start, end = match.span()
                if any(s <= start and end <= e for s, e in claimed):
                    continue
                if term == "limited" and re.match(r"\s+to\s+\d", lower[end:]):
                    # "limited to 100 users" is a concrete bound, not vague.
                    continue
                claimed.append((start, end))
                canonical_trigger = "secure" if term in {"secure", "completely secure", "highly secure"} else match.group(0)
                findings.append(
                    _finding(
                        "vague_term",
                        f"Vague term: “{canonical_trigger}”",
                        hint,
                        risk,
                        wrong,
                        question,
                        [make_evidence("", segment, segment["text"][start:end])],
                        "medium",
                        canonical_trigger,
                        "vague_terms",
                        0.95,
                    )
                )
    return findings


ROLE_STEMS = (
    "student", "teacher", "admin", "administrator", "parent", "customer", "manager", "owner",
    "staff", "instructor", "learner", "employer", "seller", "vendor", "driver", "dispatcher",
    "patient", "doctor", "nurse", "agent", "guest", "member", "operator", "supervisor",
    "employee", "supplier", "buyer", "user",
)
WORKFLOW_CUES = (
    "register", "sign up", "log in", "login", "upload", "download", "quiz", "lesson",
    "material", "course", "manage", "purchase", "checkout", "order", "book", "appointment",
    "notification", "report", "dashboard", "search", "enrol", "enroll", "assignment",
    "attendance", "timetable", "results", "balance", "transfer",
)


def named_role_count(all_text: str) -> int:
    """Count distinct user roles explicitly named in the brief."""
    count = 0
    for stem in ROLE_STEMS:
        if re.search(rf"\b{re.escape(stem)}s?\b", all_text):
            count += 1
    return count


def decision_answered_by_role_or_workflow(question: str, all_text: str) -> bool:
    """Role and workflow questions are answered when the brief names concrete
    roles or several concrete user workflows."""
    lowered = question.lower()
    if "role" in lowered and named_role_count(all_text) >= 2:
        return True
    if "workflow" in lowered:
        hits = sum(1 for cue in WORKFLOW_CUES if re.search(rf"\b{re.escape(cue)}\b", all_text))
        if hits >= 3:
            return True
    return False


def _content_owner_assigned(all_text: str) -> bool:
    # A sentence that explicitly leaves ownership open ("we have not decided
    # who will write the food descriptions") mentions "we ... write ...
    # descriptions" but does not assign the work to anyone.
    assigned_text = strip_open_decisions(all_text)
    return bool(
        re.search(
            r"\b(?:client|we|our|team|agency|business|company)\b[^.]{0,50}\b(?:will\s+|to\s+)?"
            r"(?:provide|supply|deliver|write|create)\b[^.]{0,60}\b(?:images?|videos?|descriptions?|content|photos?)\b",
            assigned_text,
            re.I,
        )
    )


def decision_answered(question: str, all_text: str) -> bool:
    """True when the client's text already resolves this decision."""
    lowered = question.lower()
    effective = strip_open_decisions(all_text)
    if is_open_decision(all_text) and any(
        subject in lowered for subject in ("payment network", "provider", "network")
    ):
        # A negated/open sentence about this subject is not an answer.
        if re.search(r"\b(?:not|haven't|have not|has not|never)\s+(?:yet\s+)?(?:decided|selected|chosen|picked|confirmed|agreed|settled|finali[sz]ed|final)\b", all_text, re.I):
            return False
    if decision_answered_by_role_or_workflow(question, effective):
        return True
    if ("link" in lowered and ("parent" in lowered or "children" in lowered)) or "parent-child" in lowered:
        return bool(
            re.search(
                r"\b(?:link(?:ed|ing)?|associate[ds]?|connect(?:ed)?)\b[^.]{0,50}\b(?:child|children|parent|parents)\b"
                r"|\b(?:child|children|parent|parents)\b[^.]{0,50}\b(?:link(?:ed|ing)?|associate[ds]?|connect(?:ed)?)\b",
                effective,
                re.I,
            )
        )
    if any(token in lowered for token in ("content", "images", "descriptions")) and _content_owner_assigned(all_text):
        return True
    # A list of named pages or a stated page count answers page inventory questions.
    if "pages" in lowered or "screens" in lowered:
        if page_inventory_answered(effective):
            return True
        named_pages = sum(
            1
            for phrase in (
                "home page", "homepage", "about page", "contact form", "gallery",
                "product page", "property listing", "listing page", "enquiry form",
            )
            if phrase in effective
        )
        if named_pages >= 2:
            return True
    # Admin product management answers "who can add, edit and delete products".
    if "add, edit" in lowered and re.search(r"\badmin(?:istrator)?\b[^.]{0,40}\bmanage\s+products?\b", effective):
        return True
    explicit_values = {
        "payment provider": [
            "stripe", "paypal", "razorpay", "payu", "square", "checkout.com", "phonepe",
            "phone pe", "paytm", "google pay", "googlepay", "gpay", "bhim", "amazon pay",
            "mobikwik", "freecharge", "cashfree", "instamojo",
        ],
        "authentication method": ["oauth", "email", "phone", "passwordless", "google"],
        "payment networks": ["visa", "mastercard", "upi", "sepa", "ach", "swift", "ideal", "paypal", "stripe"],
    }
    if "provider" in lowered and re.search(
        r"\b(?:which|what)\s+payment\s+provider\b[^.?!]*\?", effective, re.I
    ) and not any(value in effective for value in explicit_values["payment provider"]):
        # The brief itself asks which payment provider to use; naming the
        # subject of an open question is not an answer to it.
        return False
    for key, values in explicit_values.items():
        if key in lowered and any(value in effective for value in values):
            return True
    keywords = set(re.findall(r"[a-z]{4,}", lowered)) - {
        "which", "should", "would", "could", "what", "when", "that", "with", "this", "have", "from",
        "must", "will", "they", "their", "does", "need", "into", "only", "both", "each", "been",
    }
    hits = sum(1 for k in keywords if k in effective)
    return hits >= max(2, len(keywords) // 2)


# Backwards-compatible alias used by domains.py.
_decision_answered = decision_answered

_PAYMENT_CUE = re.compile(
    r"\b(?:payment|payments|pay|paying|paid|checkout|purchase|purchases|purchasing|"
    r"buy|buying|billing|gateway|wallet|card|upi|razorpay|stripe|paypal|phonepe|paytm|"
    r"gpay|bhim|cashfree|instamojo|payu|square)\b",
    re.I,
)

_CURRENCY_MARKER = re.compile(
    r"(?:₹|\brs\.?\s*\d|\binr\b|\brupees?\b|रुपये|रुपया|रुपयांचा|रुपयांत|\$|€|£|\busd\b|\beur\b|\bgbp\b)",
    re.I,
)
_MULTI_CURRENCY = re.compile(
    r"\b(?:multi[- ]?currency|multiple\s+currencies|international\s+(?:payments?|customers?|buyers?|shipping)|"
    r"export|worldwide|globally|foreign\s+currency|forex)\b",
    re.I,
)
_LOCAL_MARKET_CUE = re.compile(
    r"\b(?:kirana|local\s+shop|local\s+customers?|home\s+delivery|neighbou?rhood|village|small\s+town)\b",
    re.I,
)
_EXPLICIT_CONTENT_OPEN = re.compile(
    r"\b(?:not|never)\s+(?:yet\s+)?(?:decided|selected|chosen|confirmed|settled|finali[sz]ed)\b"
    r"[^.!?]{0,80}\bwho\b[^.!?]{0,40}\b(?:write|writes|provide|provides|prepare|prepares|"
    r"create|creates|supply|supplies|own|owns)\b[^.!?]{0,50}\b(?:descriptions?|content|copy|"
    r"images?|photos?|names?|menu)\b"
    r"|\bwho\b[^.!?]{0,40}\b(?:will|should|would|must)\s+(?:write|provide|prepare|create|supply)\b"
    r"[^.!?]{0,50}\b(?:descriptions?|content|copy|images?|photos?|menu)\b[^.!?]{0,60}"
    r"\b(?:not|undecided|tbd|unclear|open)\b",
    re.I,
)


def payment_in_scope(all_text: str) -> bool:
    """True when the brief positively puts payment/checkout in scope.

    A negated clause such as "we do not want online fee payment" or
    "फीस ऑनलाइन भुगतान नहीं चाहिए" is an exclusion, not a payment requirement,
    so it must not trigger payment-provider, currency or refund questions.
    Open payment decisions ("have not yet selected the payment provider") still
    count as payment scope.
    """
    from app.services import lexicon, polarity

    canonical = lexicon.canonicalize(all_text or "")
    for text in ((all_text or ""), canonical):
        for clause in re.split(r"[.!?।;\n]+", text):
            # "supported payment networks" is a payment-rails decision, not a
            # payment flow: it must not pull in provider/refund questions.
            clause = re.sub(r"\bpayment\s+networks?\b", " ", clause, flags=re.I)
            if not _PAYMENT_CUE.search(clause):
                continue
            if polarity._NEGATION.search(clause) and not polarity._UNCERTAINTY.search(clause):
                continue
            return True
    return False


def single_currency_context(all_text: str) -> bool:
    """True when the brief already implies one local currency."""
    from app.services import lexicon

    canonical = lexicon.canonicalize(all_text or "")
    combined = f"{all_text or ''} {canonical}"
    if _MULTI_CURRENCY.search(combined):
        return False
    return bool(_CURRENCY_MARKER.search(combined) or _LOCAL_MARKET_CUE.search(combined))


def missing_requirement_specs(segments: list[dict[str, Any]], categories: set[str]) -> list[dict[str, Any]]:
    """Missing items are rule-produced, never LLM-produced. quote = null."""
    all_text = " ".join(s["text"].lower() for s in segments)
    effective = strip_open_decisions(all_text)
    specs: list[dict[str, Any]] = []
    categories = set(categories)
    if payment_in_scope(all_text):
        categories.add("payments")
    else:
        # An explicitly excluded or absent payment capability must not produce
        # payment questions (education fee exclusions, guest-checkout only,
        # and similar briefs).
        categories.discard("payments")

    def add(statement: str, category: str, question: str, why: str | None = None) -> None:
        if decision_answered(question, all_text):
            return
        if any(spec["question"].lower() == question.lower() for spec in specs):
            return
        specs.append(
            {
                "statement": statement.rstrip("?"),
                "category": category,
                "question": question,
                "why_it_matters": why or "This decision affects scope, cost or delivery.",
                "source": "rule",
            }
        )

    for category in sorted(categories):
        for question in DECISION_CHECKS.get(category, []):
            lowered = question.lower()
            # Shipping is only a decision when the request could involve a
            # physical delivery; a digital product must not inherit it.
            if "shipping" in lowered and not re.search(r"\b(?:ship|shipping|delivery|courier|physical|dispatch)\b", all_text):
                continue
            # A brief that already names four or more concrete user flows has
            # answered the page-list question in substance. E-commerce briefs
            # with three flows (accounts, search, checkout) still need a page
            # inventory decision.
            if "pages" in lowered and _concrete_flow_count(all_text) >= 4:
                continue
            # Explicit "pay online" fixes the payment channel; currencies and
            # refund policy are still useful for generic purchase/checkout
            # wording but are not the primary gap for an explicit online payment.
            if ("currencies" in lowered or "refund" in lowered) and re.search(r"\bpay\s+online\b", effective):
                continue
            # A local business that already quotes one currency does not need a
            # multi-currency question (Rs/INR/₹/रुपये or an explicit local market).
            if "currencies" in lowered and single_currency_context(all_text):
                continue
            # The ecommerce domain profile owns the cancellation/return/refund
            # decision; keep the generic payments question for other domains.
            if "refund" in lowered and "ecommerce" in categories:
                continue
            add(question.rstrip("?"), category, question)

    # Bare business requests need discovery questions, never invented scope.
    if _has_business_stub(all_text):
        add(
            "What does the business do",
            "business",
            "What does your business do, and what services or products does it offer?",
            "The request names no domain or business model, so requirements cannot be derived safely.",
        )
        add(
            "Who will use the app",
            "business",
            "Who will use the app (customers, staff, managers)?",
            "User roles determine the workflows and permissions that are in scope.",
        )
        add(
            "What should users be able to do",
            "business",
            "What should users be able to do in the app?",
            "No concrete capability has been stated yet.",
        )
        add(
            "Which platform should the app target",
            "business",
            "Should the app be mobile, web, or both?",
            "Platform choice affects design, testing and delivery.",
        )
        return specs

    # Contextual missing decisions: only asked when the brief creates the
    # corresponding gap (rather than dumping a universal checklist).
    if re.search(r"\b(?:browser|cross[- ]browser|every device|responsive|desktop and mobile|devices?)\b", effective):
        add(
            "Which devices and browsers must be supported",
            "platform",
            "Which devices and browsers must be supported?",
            "The brief mentions device or browser coverage but does not list the targets.",
        )
    if re.search(r"\bpassword\b", effective):
        add(
            "How should password reset and account verification work",
            "user_auth",
            "How should password reset and account verification work?",
        )
    if re.search(r"\b(?:sign[- ]?up|signup)\b", effective):
        add(
            "Will sign-up use email, phone number, or both",
            "user_auth",
            "Will sign-up use email, phone number, or both?",
        )
    # Parent-child visibility needs an explicit account-linking rule.
    if re.search(r"\bparents?\b", effective) and re.search(r"\b(?:children|child)\b", effective):
        add(
            "How will parents be linked to their children's accounts",
            "education",
            "How will parents be linked to their children's accounts?",
            "Parent visibility cannot be implemented safely without a verified parent–child relationship.",
        )
    # Concurrency targets need an agreed test environment and load profile.
    if re.search(
        r"\b\d[\d,]*\s+(?:active\s+)?(?:students?|users?|customers?|concurrent\s+users?)\b"
        r"[^.]{0,60}\b(?:same time|simultaneously|concurrently|concurrent)\b|\b\d[\d,]*\s+concurrent\s+(?:users?|students?|customers?)\b",
        effective,
    ):
        add(
            "What test environment and load profile will validate the concurrency target",
            "performance",
            "What test environment and load profile will validate the concurrency target?",
            "A concurrency figure can only be accepted with an agreed test environment and workload.",
        )
    # Explicitly open content authorship ("we have not decided who will write
    # the food descriptions") is a missing content-ownership decision.
    if _EXPLICIT_CONTENT_OPEN.search(all_text):
        add(
            "Who provides product and menu descriptions and content",
            "content",
            "Who will write or provide the descriptions and content?",
            "Content authorship and sign-off are explicitly still open.",
        )
    # Notification threshold condition: channel is still a decision.
    if re.search(r"\bnotifications?\b", effective):
        add(
            "Which notification channel(s) should be used",
            "notifications",
            "Which notification channel(s) should be used (in-app, email, SMS, push)?",
            "The trigger event is stated but the delivery channel is not.",
        )
    # Explicitly open payment-network decisions must be surfaced as missing.
    if re.search(r"\bpayment networks?\b", all_text) and re.search(r"\b(?:not|haven't|have not|has not)\s+(?:yet\s+)?finali[sz]ed\b", all_text):
        add(
            "Which payment networks must be supported",
            "fintech",
            "Which payment networks must be supported?",
            "The client explicitly said the supported payment networks are not finalised.",
        )
    return specs


def detect_missing_decisions(segments: list[dict[str, Any]], categories: set[str]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for spec in missing_requirement_specs(segments, categories):
        anchor = next((s for s in segments if spec["category"] in s["text"].lower()), segments[0] if segments else None)
        if anchor is None:
            continue
        findings.append(
            _finding(
                "missing_decision",
                spec["statement"],
                "This decision is not stated in the client brief.",
                "Confirm before drafting the final scope.",
                "An assumption is built into scope and later rejected.",
                spec["question"],
                [make_evidence("", anchor, anchor["text"])],
                "high",
                "",
                "missing_decisions",
                0.8,
                source_kind="missing_information",
            )
        )
    return findings


FROM_TODAY_DEADLINE = re.compile(r"\b(\d+)\s*(days?|weeks?|months?)\s+from\s+(?:today|now)\b", re.I)
FROM_ANCHOR_DEADLINE = re.compile(
    r"\b(\d+)\s*(days?|weeks?|months?)\s+(?:from|after)\s+(?:approval|kickoff|start|sign[- ]?off|today|now)\b",
    re.I,
)


def _deadline_mentions(segment_text: str) -> list[tuple[int, str, int, int]]:
    mentions: list[tuple[int, str, int, int]] = []
    spans: list[tuple[int, int]] = []
    for pattern in (NUMERIC_DEADLINE, CHANGED_DEADLINE, FROM_TODAY_DEADLINE, FROM_ANCHOR_DEADLINE):
        for match in pattern.finditer(segment_text):
            start, end = match.span()
            if any(s <= start and end <= e for s, e in spans):
                continue
            spans.append((start, end))
            mentions.append((int(match.group(1)), match.group(2).lower(), start, end))
    return mentions


def _capability_clause(text: str, start: int, end: int) -> tuple[int, int, str]:
    """Return the local clause bounds and exact slice around a capability mention."""
    boundary = re.compile(r"[.!?।;\n]|,\s*|\b(?:and|but|however|whereas|while)\b", re.I)
    left = 0
    for match in boundary.finditer(text[:start]):
        left = match.end()
    right = len(text)
    match = boundary.search(text, end)
    if match:
        right = match.start()
    return left, right, text[left:right].strip(" ,;:\t")


def _capability_occurrence_negated(text: str, start: int, end: int) -> bool:
    """True when this occurrence (not merely its sentence) is negated/excluded."""
    left, right, _ = _capability_clause(text, start, end)
    prefix = text[left:start]
    suffix = text[end:right]
    if re.search(
        r"\b(?:no|not|never|without|remove[ds]?|removing|disable[ds]?|exclude[ds]?|skip|drop|"
        r"cannot|can't|don't|doesn't|didn't|won't|wouldn't|shouldn't|mustn't|isn't|aren't)\b"
        r"(?:\s+\w+){0,3}\s*$",
        prefix,
        re.I,
    ):
        return True
    if re.search(
        r"^\s*(?:\w+\s+){0,3}(?:removed|disabled|excluded|no longer|not important|not needed|not required|"
        r"isn't needed|won't be included)\b",
        suffix,
        re.I,
    ):
        return True
    return False


def detect_conflicts(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    deadlines: list[tuple[int, str, dict[str, Any], str]] = []
    for segment in segments:
        for value, unit, start, end in _deadline_mentions(segment["text"]):
            deadlines.append((value, unit, segment, segment["text"][start:end].strip()))
        for match in DATE_DEADLINE.finditer(segment["text"]):
            deadlines.append((-1, match.group(1), segment, match.group(0).strip()))

    by_unit: dict[str, list[tuple[int, str, dict[str, Any], str]]] = {}
    for value, unit, segment, quote in deadlines:
        by_unit.setdefault(unit.rstrip("s"), []).append((value, unit, segment, quote))

    for unit, items in by_unit.items():
        values = {item[0] for item in items if item[0] > 0}
        if len(values) > 1:
            first_value = items[0][0]
            first, second = items[0], next(item for item in items if item[0] != first_value)
            findings.append(
                _finding(
                    "conflict",
                    f"Conflicting {unit} estimates ({first[0]} vs {second[0]} {unit})",
                    "Two different values are stated for the same subject.",
                    "The binding deadline is ambiguous.",
                    f"One team builds to {first[0]} {unit}, another to {second[0]} {unit}.",
                    f"Which {unit} timeline is correct?",
                    [
                        make_evidence("", first[2], first[3]),
                        make_evidence("", second[2], second[3]),
                    ],
                    "high",
                    f"{first[0]} {unit} / {second[0]} {unit}",
                    "conflicts",
                    0.9,
                    source_kind="client_stated",
                )
            )

    # Calendar-date roles, corrections and launch-date conflicts are analysed
    # by ``calendar_dates`` (including multilingual dates and explicit
    # "moved to ..."/"Actually, ..." corrections), so this rule module keeps
    # only numeric deadline conflicts and capability contradictions here.
    # General capability contradiction: one clause asks for a capability while
    # another negates or removes the same capability. Both quotes are preserved.
    # The positive and negative statements may live in the same source segment
    # (for example "the first message says ... login, but later ... must not
    # log in"), so each occurrence is classified independently.
    capabilities = {
        "login": r"login|log[- ]?in|sign[- ]?in|authentication",
        "payment": r"payment|payments",
        "chat": r"chat|messaging",
        "notifications": r"notification|alerts?",
        "offline access": r"offline",
        "search": r"search|filtering",
        "about page": r"about page",
        "security": r"secure|security",
        "safety checks": r"safety checks?|safe",
        "reliability": r"reliab\w*",
    }
    for label, pattern in capabilities.items():
        positive: tuple[dict[str, Any], str] | None = None
        negative: tuple[dict[str, Any], str] | None = None
        capability_re = re.compile(rf"\b(?:{pattern})\b", re.I)
        for segment in segments:
            text = segment["text"]
            if is_open_decision(text):
                continue
            for match in capability_re.finditer(text):
                negated = _capability_occurrence_negated(text, match.start(), match.end())
                _, _, quote = _capability_clause(text, match.start(), match.end())
                if not quote:
                    continue
                if negated and negative is None:
                    negative = (segment, quote)
                elif not negated and positive is None:
                    positive = (segment, quote)
        if positive and negative:
            findings.append(
                _finding(
                    "conflict",
                    f"Contradictory {label} requirement",
                    f"The brief both requires and excludes {label}.",
                    "Scope cannot be resolved.",
                    f"A {label} capability could be built and then removed.",
                    f"Which {label} statement is authoritative?",
                    [
                        make_evidence("", positive[0], positive[1]),
                        make_evidence("", negative[0], negative[1]),
                    ],
                    "high",
                    label,
                    "conflicts",
                    0.95,
                    source_kind="client_stated",
                )
            )
    return findings


# Phrases that count as concrete user flows when deciding whether a page list
# is still an open decision. A brief that already names three or more concrete
# flows has answered "which pages?" in substance, even without using the word
# "page"; a sparse brief with only one or two flows still needs the page list.
_CONCRETE_FLOW_PATTERNS = (
    r"\blog\s?in\b|\blogin\b|\bsign\s?in\b",
    r"\bregister\b|\bsign[- ]?up\b|\baccounts?\b",
    r"\b(?:see|view|browse|search|find)\s+(?:for\s+)?(?:the\s+)?(?:products?|items?|restaurants?|properties|listings?)\b|\bproduct\s+search\b|\bproperty\s+search\b",
    r"\badd\s+(?:products?|items?)\s+(?:in|to)\s+(?:the\s+)?(?:shopping\s+)?cart\b|\badd\s+to\s+cart\b",
    r"\bpay\s+online\b|\bonline\s+payments?\b|\bcheckout\b|\bcomplete\s+purchases?\b|\bpurchase\b|\bbuy\b",
    r"\badmin(?:istrator)?s?\s+(?:should\s+|can\s+)?manage\s+products?\b",
    r"\bplace\s+(?:an?\s+)?orders?\b|\border\s+placement\b",
    r"\b(?:view|check)\s+(?:their\s+|the\s+)?(?:attendance|results?|timetable|balances?|transaction\s+history)\b",
    r"\bupload\s+attendance\b",
)


def _concrete_flow_count(all_text: str) -> int:
    return sum(1 for pattern in _CONCRETE_FLOW_PATTERNS if re.search(pattern, all_text, re.I))


def _has_business_stub(all_text: str) -> bool:
    """True for a bare "app for my business" request with no stated capability."""
    if not re.search(r"\b(?:app|application|website|system|software)\s+for\s+my\s+business\b", all_text, re.I):
        return False
    # "manage everything" is not a capability; remove it before the check.
    scrubbed = re.sub(r"\bmanage\s+(?:everything|all|stuff|it\s+all|anything)\b", " ", all_text, flags=re.I)
    concrete = re.search(
        r"\b(?:login|register|payment|pay|order|booking|dashboard|notification|report|search|"
        r"upload|download|attendance|timetable|results?|inventory|invoice|customer|product|"
        r"staff|employee|schedule|manage|track|chat|message|map|delivery)\b",
        scrubbed,
        re.I,
    )
    return concrete is None


def detect_acceptance_gaps(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for segment in segments:
        if SUBJECTIVE_ACCEPTANCE.search(segment["text"]) and not re.search(
            r"\b\d+\s*(s|sec|second|%|minute|hour)\b", segment["text"], re.I
        ):
            findings.append(
                _finding(
                    "acceptance_gap",
                    "Acceptance criteria are subjective",
                    "The statement cannot be tested as written.",
                    "A measurable target is required.",
                    "The deliverable is rejected at review with no objective rule.",
                    "What measurable acceptance criterion should replace this statement?",
                    [make_evidence("", segment, segment["text"])],
                    "medium",
                    segment["text"][:60],
                    "acceptance",
                    0.75,
                )
            )
    return findings


def detect_dependencies(segments: list[dict[str, Any]], categories: set[str]) -> list[dict[str, Any]]:
    """Legacy category-to-dependency findings are retired.

    The old implementation imported the static project-category map and raised
    generic "Missing dependency" questions (for example ecommerce -> page
    list). Dependency edges are now built only between real requirement IDs in
    ``services.dependencies.build_requirement_dependencies``; generic category
    noise must not be reintroduced as findings/questions.
    """
    return []


def run_all_rules(segments: list[dict[str, Any]], categories: set[str]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    findings += detect_vague_terms(segments)
    findings += detect_missing_decisions(segments, categories)
    findings += detect_conflicts(segments)
    findings += detect_acceptance_gaps(segments)
    findings += detect_dependencies(segments, categories)
    return findings
