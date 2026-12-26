"""General project-understanding engine: one extractor, configurable domain profiles.

The profiles below are DATA, not twenty separate extraction systems. Every profile
contributes (a) signals that detect the domain, (b) features that map to atomic
requirements, (c) decisions that are only asked when relevant, and (d) directed
dependency recommendations. Unknown domains use a deliberately small generic
fallback and are never assigned a false project type.

Attribution: the ambiguity cue-span idea in ``ambiguity_taxonomy.py`` is adapted
from mansvi22/Ambiguity-Compiler (MIT); see docs/THIRD_PARTY_COMPONENTS.md.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.services.evidence import make_evidence, verified
from app.services.rules import decision_answered_by_role_or_workflow, page_inventory_answered

FeatureRule = tuple[str, str, str]  # regex, canonical statement, requirement type
DependencyRule = tuple[str, str, str]  # from capability, to decision, why it matters


@dataclass(frozen=True)
class DecisionRule:
    """A relevant open decision for a domain profile.

    ``when`` is an optional regex over the brief: the decision is only asked
    when the brief creates that context (so profiles never become a universal
    checklist). ``answered_if`` is an optional regex that resolves the decision
    from the text itself; when it is supplied the loose keyword heuristic is
    skipped so domain questions are not silently dropped.
    """

    question: str
    statement: str
    when: str = ""
    answered_if: str = ""
    why: str = ""
    priority_num: int = 2  # 1 = blocking/critical, 2 = planning, 3 = refinement
    always: bool = False  # relevant for every project in the detected domain


@dataclass(frozen=True)
class AmbiguityRule:
    """Domain wording that needs a clarification but does not erase the feature.

    The capability the client asked for stays confirmed; this rule raises an
    ambiguity finding with the exact source phrase so the vague expectation is
    discussed with the client.
    """

    pattern: str
    title: str
    hint: str
    risk: str
    wrong: str
    question: str


@dataclass(frozen=True)
class DomainProfile:
    key: str
    label: str
    signals: tuple[str, ...]
    features: tuple[FeatureRule, ...] = field(default_factory=tuple)
    decisions: tuple[str | DecisionRule, ...] = field(default_factory=tuple)
    dependencies: tuple[DependencyRule, ...] = field(default_factory=tuple)
    ambiguities: tuple[AmbiguityRule, ...] = field(default_factory=tuple)
    project_label: str = ""  # wording used for the project_type requirement


DOMAIN_PROFILES: dict[str, DomainProfile] = {
    # ------------------------------------------------------------------
    # Core product domains. These profiles capture the capabilities a
    # client explicitly states, the decisions that are genuinely open for
    # that kind of product, and wording that needs clarification without
    # downgrading the capability itself.
    # ------------------------------------------------------------------
    "personal_finance": DomainProfile(
        key="personal_finance",
        label="Personal finance / budgeting",
        project_label="Personal finance application",
        signals=(
            r"\bpersonal\s+finance\s+(?:application|app|platform|tool|tracker|management)\b",
            r"\b(?:budgeting|expense[- ]tracking|money[- ]management)\s+(?:application|app|platform|tool)\b",
        ),
        features=(
            (r"\bsalaried\s+employees?\b", "Target audience: salaried employees", "constraint"),
            (r"\brecord\s+(?:their\s+|your\s+)?income\b", "Record income", "feature"),
            (r"\brecord\s+(?:their\s+|your\s+)?(?:daily\s+)?expenses?\b", "Record daily expenses", "feature"),
            (r"\bdaily\s+expenses?\b", "Record daily expenses", "feature"),
            (r"\borgani[sz]e\s+spending\s+into\s+categories\b", "Organize spending into categories", "feature"),
            (r"\bset\s+(?:monthly\s+)?(?:category\s+)?budgets?\b", "Set monthly budgets", "feature"),
            (r"\btrack\s+(?:their\s+)?savings\s+goals?\b", "Track savings goals", "feature"),
            (r"\bview\s+(?:monthly\s+)?spending\s+charts?\b", "View monthly spending charts", "feature"),
            (r"\bexport\s+(?:their\s+)?(?:financial\s+)?reports?\b", "Export financial reports", "feature"),
            (r"\bmobile\s+devices?\b", "Mobile device support", "constraint"),
        ),
        decisions=(
            DecisionRule(
                "Which currency and locale should the first release support?",
                "Currency and locale for the first release",
                why="Amounts, budgets and reports cannot be formatted or validated without a currency and locale.",
                priority_num=1,
                always=True,
            ),
            DecisionRule(
                "Should transactions be entered manually, imported from statements, or synchronized with a bank?",
                "Transaction entry method: manual, statement import or bank synchronization",
                why="The transaction capture flow and any bank integration depend on this choice.",
                priority_num=1,
                always=True,
            ),
            DecisionRule(
                "Should recurring income and expenses be supported?",
                "Support for recurring income and expenses",
                why="Recurring transactions need their own schedule model and generation rules.",
            ),
            DecisionRule(
                "Should users create separate budgets for each category?",
                "Budget rules and per-category budgets",
                why="Per-category budgets, rollover and alert thresholds change the budgeting model.",
            ),
            DecisionRule(
                "Should users receive alerts when they approach or exceed a budget?",
                "Budget alerts and notification preferences",
                why="Alert thresholds, channels and timing are unspecified.",
            ),
            DecisionRule(
                "Which export formats are required: PDF, CSV or both?",
                "Report export formats",
                why="Each export format adds rendering and layout work.",
            ),
            DecisionRule(
                "How long should financial records be retained, and can users delete their data?",
                "Backup, retention and deletion rules",
                why="Retention and deletion rules affect storage, privacy and account management.",
            ),
            DecisionRule(
                "Should users be able to set savings-goal milestones or target dates?",
                "Savings-goal milestones and targets",
                why="Goal tracking needs to know whether milestones, dates or simple progress bars are expected.",
            ),
            DecisionRule(
                "What account and profile model is required: one personal profile per account, or shared household profiles?",
                "Account and profile model",
                why="Profile ownership determines whose records and budgets are visible.",
                always=True,
            ),
        ),
        dependencies=(),
    ),
    "music_education": DomainProfile(
        key="music_education",
        label="Music learning / education",
        project_label="Music learning application",
        signals=(
            r"\bmusic\s+(?:learning|education|lessons?|school|academy)\s+(?:application|app|platform|website|system)\b",
            r"\b(?:learn|learning|lessons?)\s+(?:to\s+play\s+)?(?:guitar|keyboard|piano)\b",
            r"\b(?:guitar|keyboard|piano)\s+(?:and\s+(?:keyboard|guitar)\s+)?lessons?\b",
            # Code-mixed Hindi/English music-learning wording (e.g. "guitar सीखने वाला app").
            r"(?:guitar|keyboard|piano|गिटार|कीबोर्ड)[^।.!?\n]{0,30}(?:सीख\w*|शिक\w*|learn\w*|lessons?)",
        ),
        features=(
            (r"\bfor\s+beginners\b", "Beginner target audience", "constraint"),
            (r"\bguitar\b", "Guitar lessons", "feature"),
            (r"\bkeyboard\b", "Keyboard lessons", "feature"),
            (r"\bbrowse\s+lessons?\b", "Browse lessons", "feature"),
            (r"\bwatch\s+or\s+listen\s+to\s+(?:lesson\s+)?media\b", "Watch or listen to lesson media", "feature"),
            (r"\bsave\s+(?:their\s+)?favou?rite\s+lessons?\b", "Save favourite lessons", "feature"),
            (r"\btrack\s+(?:their\s+)?daily\s+practice\s+sessions?\b", "Track daily practice sessions", "feature"),
            (r"\b(?:see|view|track)\s+(?:their\s+)?learning\s+progress\b", "View learning progress", "feature"),
            (r"\bupload\s+lessons?\b", "Teachers upload lessons", "feature"),
            (r"\borgani[sz]e\s+them\s+by\s+instrument\b", "Organize lessons by instrument", "feature"),
            (r"\bdifficulty\s+level\b", "Organize lessons by difficulty level", "feature"),
            (r"\bmobile\s+devices?\b", "Mobile device support", "constraint"),
        ),
        decisions=(
            DecisionRule(
                "Which audio and video formats should teachers be allowed to upload, and what are the upload limits?",
                "Supported media formats and upload limits",
                why="Upload validation, storage and playback depend on the accepted formats and size limits.",
            ),
            DecisionRule(
                "Will the first release support recorded lessons only, or also live classes?",
                "Recorded lessons versus live classes",
                why="Live classes need scheduling, video conferencing and real-time tools that recorded lessons do not.",
            ),
            DecisionRule(
                "Should students be able to download lessons for offline practice, or is streaming only supported?",
                "Offline downloads versus streaming only",
                why="Offline access changes media storage, licensing and app architecture.",
            ),
            DecisionRule(
                "How should learning progress be measured: completed lessons, practice time or teacher assessment?",
                "Progress measurement",
                why="The progress model determines what data is captured and shown to students.",
            ),
            DecisionRule(
                "Can teachers view individual student progress?",
                "Teacher visibility of student progress and teacher-student interaction",
                why="Student data visibility and interaction rules must be agreed before accounts are designed.",
            ),
            DecisionRule(
                "Are lessons free, paid individually or subscription-based?",
                "Free versus paid lessons and payments",
                why="Monetisation adds payments, entitlements and refund rules to the release.",
            ),
            DecisionRule(
                "Who is responsible for confirming that uploaded media is properly licensed and owned?",
                "Media licensing and ownership",
                why="Unlicensed lesson media creates takedown and legal risk.",
            ),
            DecisionRule(
                "Should uploaded lessons be reviewed or approved before students can see them?",
                "Teacher upload review and approval",
                why="A review step changes the publishing workflow and who can release content.",
            ),
            DecisionRule(
                "How should students and teachers interact (for example messaging, feedback or questions)?",
                "Student-teacher interaction",
                why="Unmoderated interaction channels create safety, moderation and notification work.",
            ),
            DecisionRule(
                "Are any additional instruments beyond guitar and keyboard required in the first release?",
                "Additional instruments in the first release",
                why="Instrument-specific lesson structures and media differ and affect first-release scope.",
            ),
        ),
        dependencies=(),
        ambiguities=(
            AmbiguityRule(
                pattern=r"\bbeginners\b",
                title="Unclear audience level: “beginners”",
                hint="The assumed starting skill level and lesson progression are not defined.",
                risk="Lessons may not match the learners' actual starting level.",
                wrong="Lessons are built for the wrong starting level and must be reworked.",
                question="What skill level or lesson progression should lessons assume for beginners?",
            ),
            AmbiguityRule(
                pattern=r"\bwork\s+well\s+on\s+mobile\s+devices?\b",
                title="Unclear mobile expectation: “work well on mobile devices”",
                hint="Supported devices, browsers and performance expectations on mobile are unspecified.",
                risk="Mobile quality is judged subjectively at acceptance.",
                wrong="The app works on the demo phone but fails on other devices.",
                question="Which devices and browsers must the app support on mobile, and what performance is expected?",
            ),
        ),
    ),
    "logistics": DomainProfile(
        key="logistics",
        label="Delivery / logistics management",
        project_label="Delivery management platform",
        signals=(
            r"\bdelivery\s+management\s+(?:platform|system|software|application|app)\b",
            r"\blocal\s+delivery\s+(?:business|service|company|platform|operation)\b",
            r"\b(?:courier|parcel|fleet|dispatch)\s+(?:management|tracking|platform|system)\b",
            # Marathi logistics wording (e.g. "डिलिव्हरी मॅनेजमेंट प्लॅटफॉर्म").
            r"डिलिव्हरी\s*मॅनेजमेंट\s*प्लॅटफॉर्म|डिलीवरी\s*मैनेजमेंट\s*प्लेटफ[ॉर्म]+|"
            r"डिलिव्हरी\s*व्यवस्थापन\s*(?:प्रणाली|प्लॅटफॉर्म)",
        ),
        features=(
            (r"\bcreate\s+delivery\s+requests?\b", "Customer delivery requests", "feature"),
            (r"\btrack\s+(?:their\s+)?parcels?\b", "Customer parcel tracking", "feature"),
            (r"\bassign\s+deliver(?:y|ies)\s+to\s+drivers?\b", "Dispatcher assigns deliveries to drivers", "feature"),
            (r"\bview\s+assigned\s+deliver(?:y|ies)\b", "Driver views assigned deliveries", "feature"),
            (r"\bupdate\s+delivery\s+status\b", "Driver updates delivery status", "feature"),
            (r"\brecord\s+successful\s+deliver(?:y|ies)\b", "Driver records successful deliveries", "feature"),
            (r"\boverview\s+of\s+all\s+deliver(?:y|ies)\b", "Administrator overview of deliveries", "feature"),
            (r"\bdriver\s+activity\b", "Administrator overview of driver activity", "feature"),
        ),
        decisions=(
            DecisionRule(
                "Which towns or areas are included in the first release?",
                "Initial service area",
                why="Coverage determines routing, delivery promises and which customers can order.",
                priority_num=1,
                always=True,
            ),
            DecisionRule(
                "Should customers see delivery status milestones or live GPS location?",
                "GPS / live tracking requirement",
                why="Live tracking changes driver apps, device permissions and map costs.",
            ),
            DecisionRule(
                "Should dispatchers assign drivers manually or should the system suggest assignments?",
                "Dispatcher assignment rules",
                why="Automatic assignment needs rules for proximity, capacity and working hours.",
            ),
            DecisionRule(
                "Are delivery time windows required?",
                "Delivery time windows",
                why="Promised windows affect scheduling, capacity planning and customer expectations.",
            ),
            DecisionRule(
                "What proof is needed to mark a delivery successful: recipient name, OTP, signature or photo?",
                "Proof of delivery",
                why="The proof step changes the driver flow and what is stored as delivery evidence.",
            ),
            DecisionRule(
                "How should failed deliveries and reattempts be handled?",
                "Failed delivery and reattempt rules",
                why="Failure reasons, reattempt scheduling and charges are undefined.",
            ),
            DecisionRule(
                "Should the system calculate routes or only record assigned deliveries?",
                "Route optimization requirement",
                why="Route calculation requires map and traffic data and a routing algorithm.",
            ),
            DecisionRule(
                "What vehicle and driver eligibility rules apply (licence, vehicle type, documents)?",
                "Vehicle and driver eligibility",
                why="Eligibility checks decide which drivers and vehicles can be assigned.",
            ),
            DecisionRule(
                "Should customers receive notifications, and through which channel?",
                "Customer notifications",
                why="Notification channels and events add integration and consent requirements.",
            ),
            DecisionRule(
                "Which traffic or maps data provider, if any, should be used?",
                "Traffic and maps data provider",
                why="Maps, geocoding and traffic data carry provider cost and licensing decisions.",
                always=True,
            ),
        ),
        dependencies=(),
        ambiguities=(
            AmbiguityRule(
                pattern=r"\btrack\s+(?:their\s+)?parcels?\b",
                title="Unclear tracking expectation: “track their parcels”",
                hint="Status-only milestones and live GPS tracking are both possible.",
                risk="Customers may expect live location while the build shows status updates.",
                wrong="A tracking screen is rejected because it lacks the expected live map.",
                question="Should customers see delivery status milestones or live GPS location?",
            ),
            AmbiguityRule(
                pattern=r"\bsuccessful\s+deliver(?:y|ies)\b",
                title="Unclear proof of delivery: “successful deliveries”",
                hint="The proof or acceptance needed to mark a delivery successful is unspecified.",
                risk="Drivers and customers may disagree about what counts as delivered.",
                wrong="Deliveries are marked complete without auditable proof.",
                question="What proof is needed to mark a delivery successful: recipient name, OTP, signature or photo?",
            ),
            AmbiguityRule(
                pattern=r"\bhelp\s+reduce\s+delivery\s+time\b",
                title="Unclear outcome: “help reduce delivery time”",
                hint="The outcome is not measurable without a target or baseline.",
                risk="The improvement cannot be verified at acceptance.",
                wrong="The feature is judged subjectively and rejected.",
                question="What reduction in delivery time is expected, and what baseline will measure it?",
            ),
        ),
    ),
    "ecommerce": DomainProfile(
        key="ecommerce",
        label="Marketplace / e-commerce",
        project_label="Online shopping platform",
        signals=(
            r"\b(?:e[- ]?commerce|online\s+store|web\s+shop|shopping\s+website|product\s+catalogue|product\s+catalog)\b",
            r"\bonline\s+shopping\s+(?:platform|site|website|store|app|application)\b",
            r"\b(?:online\s+)?marketplace\b",
        ),
        features=(
            (r"\bonline\s+shopping\s+(?:platform|site|website|store)\b", "Online shopping platform", "project_type"),
            (r"\bhandmade\s+products?\b", "Handmade products", "feature"),
            (r"\blocal\s+sellers?\b", "Local sellers", "feature"),
            (r"\bbrowse\s+products?\b", "Product browsing", "feature"),
            (r"\bview\s+product\s+details?\b", "Product detail view", "feature"),
            (r"\b(?:shopping\s+cart|basket)\b", "Shopping cart", "feature"),
            (r"\b(?:checkout|order\s+placement)\b", "Checkout flow", "deliverable"),
            (r"\bplace\s+orders?\b", "Place orders", "feature"),
            (r"\btrack\s+(?:their\s+)?deliver(?:y|ies)\b", "Track delivery", "feature"),
            (r"\badd\s+products?\b", "Seller adds products", "feature"),
            (r"\bupdate\s+prices?\b", "Seller updates prices", "feature"),
            (r"\bmanage\s+stock\b", "Seller manages stock", "feature"),
            (r"\bmanage\s+sellers?\s+and\s+orders?\b", "Administrator manages sellers and orders", "feature"),
            (
                r"\bserve\s+customers?\s+in\s+([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)?)\b",
                "Initial service region: serve customers in {match}",
                "constraint",
            ),
        ),
        decisions=(
            DecisionRule(
                "Which payment methods should be supported in the first release?",
                "Payment methods and gateway",
                why="Payment methods, settlement and gateway choice change checkout and payouts.",
                when=r"\bsellers?\b|\bmarketplace\b",
                priority_num=1,
            ),
            DecisionRule(
                "How should sellers be verified before they can list products?",
                "Seller verification process",
                why="Verification rules determine onboarding effort and marketplace trust.",
                when=r"\bsellers?\b|\bmarketplace\b",
            ),
            DecisionRule(
                "Will delivery be handled by sellers or an external delivery partner?",
                "Delivery partner or self-delivery",
                why="Who ships orders determines integrations, tracking and responsibility for delays.",
                when=r"\bsellers?\b|\bmarketplace\b|\btrack\s+delivery\b",
            ),
            DecisionRule(
                "How should shipping fees be calculated, and which delivery zones are served?",
                "Shipping fees and delivery zones",
                why="Fee rules and zones affect checkout totals and seller payouts.",
                when=r"\bsellers?\b|\bmarketplace\b|\btrack\s+delivery\b",
            ),
            DecisionRule(
                "What are the cancellation, return and refund rules?",
                "Order cancellation, return and refund rules",
                why="Cancellation and refund policies define order state transitions and who bears the cost.",
                when=r"\bsellers?\b|\bmarketplace\b|\borders?\b",
            ),
            DecisionRule(
                "Should customers be allowed to place orders without creating an account (guest checkout)?",
                "Guest checkout versus customer account",
                why="Account requirements change checkout, order history and customer data handling.",
                when=r"\bsellers?\b|\bmarketplace\b|\b(?:checkout|place\s+orders?|placing\s+orders?|ordering)\b",
                answered_if=(
                    r"\b(?:guest\s+checkout|customer\s+accounts?"
                    r"|customers?\s+must\s+create\s+an\s+account"
                    r"|(?:people|customers?|users?)\s+(?:can\s+)?(?:make|create|open|have)\s+(?:an?\s+)?accounts?"
                    r"|customers?\s+must\s+be\s+able\s+to\s+register"
                    r"|\bregister\b)"
                ),
            ),
            DecisionRule(
                "How should seller commission and settlement work?",
                "Seller commission and settlement",
                why="Commission and payout cycles need financial calculations and seller reporting.",
                when=r"\bsellers?\b|\bmarketplace\b",
            ),
            DecisionRule(
                "What are the product image and listing rules for sellers?",
                "Product image and listing rules",
                why="Listing quality rules and who provides product content determine moderation and upload flows.",
                when=r"\bsellers?\b|\bmarketplace\b",
            ),
            DecisionRule(
                "How should inventory be reserved and adjusted when orders are placed or cancelled?",
                "Inventory reservation and stock adjustment",
                why="Stock reservation rules prevent overselling when several customers order at once.",
                when=r"\bmanage\s+stock\b|\bstock\b",
            ),
            DecisionRule(
                "Who provides product names, descriptions, images and content?",
                "Who provides product names, descriptions, images and content",
                why="Product content ownership determines who prepares and approves listings.",
                answered_if=(
                    r"\b(?:client|business|company|we|our\s+(?:team|business)|admin(?:istrator)?s?|team)\b"
                    r"[^.]{0,60}\b(?:provide|provides|supply|supplies|write|writes|create|creates|prepare|prepares)\b"
                    r"[^.]{0,50}\b(?:product\s+)?(?:images?|descriptions?|content|photos?|names?|menu)\b"
                ),
                always=True,
            ),
        ),
        dependencies=(),
        ambiguities=(
            AmbiguityRule(
                pattern=r"\b(?:small\s+)?local\s+sellers?\b",
                title="Unclear seller definition: “small local sellers”",
                hint="Seller eligibility and the definition of a small local seller are unspecified.",
                risk="Different teams may admit different sellers to the marketplace.",
                wrong="Sellers are onboarded who do not meet the intended eligibility rules.",
                question="How is a small local seller defined, and how will seller eligibility be verified?",
            ),
            AmbiguityRule(
                pattern=r"\btrack\s+delivery\b",
                title="Unclear tracking expectation: “track delivery”",
                hint="Whether customers expect order status milestones or detailed courier scan events is unspecified.",
                risk="Order tracking may be built at a depth that does not meet customer expectations.",
                wrong="A tracking screen is rejected because it lacks the expected delivery updates.",
                question="What delivery tracking updates should customers see (for example order status milestones or courier scan events)?",
            ),
        ),
    ),
    "education_assessment": DomainProfile(
        key="education_assessment",
        label="Education / project assessment",
        project_label="College project assessment website",
        signals=(
            r"\b(?:website|platform|system|portal|app)\s+for\s+(?:my\s+|a\s+|the\s+)?(?:college\s+|university\s+|campus\s+)?project\s+assessment\b",
            r"\b(?:college|university|campus)\s+project\s+assessment\b",
            r"\bstudent\s+project\s+(?:assessment|evaluation|submission)\s+(?:website|platform|system|portal|app)\b",
            r"\bfaculty\s+evaluators?\b",
            r"\bmarking\s+rubric\b",
        ),
        features=(
            (r"\bproject\s+title\b", "Submit project title", "deliverable"),
            (r"\babstract\b", "Submit project abstract", "deliverable"),
            (r"\btechnology\s+stack\b", "Submit technology stack", "deliverable"),
            (r"\bGitHub\s+repository\s+link\b", "Submit GitHub repository link", "deliverable"),
            (r"\bfinal\s+report\s+PDF\b", "Submit final report PDF", "deliverable"),
            (r"\bcreate\s+(?:a\s+|their\s+)?team\b", "Student creates team", "feature"),
            (r"\bview\s+(?:their\s+|the\s+)?assigned\s+projects?\b", "Faculty evaluators view assigned projects", "feature"),
            (
                r"\bevaluat(?:e|es|ing)\s+(?:the\s+)?(?:project\s+)?submissions?\s+using\s+(?:a\s+|the\s+)?marking\s+rubric\b|\bmarking\s+rubric\b",
                "Marking rubric evaluation",
                "feature",
            ),
            (r"\badd\s+comments?\b", "Teacher adds comments", "feature"),
            (r"\brequest\s+corrections?\b", "Faculty request corrections", "feature"),
            (
                r"\b(?:see|view)\s+(?:their\s+|the\s+)?marks?\s+and\s+feedback\b",
                "Students view marks, results and feedback",
                "feature",
            ),
            (r"\bproject\s+deadlines?\b", "Admin manages project deadlines", "responsibility"),
            (r"\bdepartments?\b", "Admin manages departments", "responsibility"),
            (r"\bfinal\s+results?\b", "Admin manages final results", "responsibility"),
            (r"\bmobile\s+phones?\b", "Mobile phone support", "constraint"),
        ),
        decisions=(
            DecisionRule(
                "What is the exact assessment deadline and what milestones must be met?",
                "Exact assessment deadline and milestones",
                why="A relative reference to the next semester is not a calendar date that delivery can be planned against.",
                priority_num=1,
                always=True,
                answered_if=(
                    r"\b(?:by|on|before)\s+(?:\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)"
                    r"|(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2})"
                ),
            ),
            DecisionRule(
                "How is the marking rubric structured (criteria, categories, weights and total marks)?",
                "Marking rubric structure, weights and total marks",
                why="Faculty evaluation and final marks cannot be implemented consistently until the rubric structure and weighting are agreed.",
                priority_num=1,
                always=True,
            ),
            DecisionRule(
                "Are teams required, what are the member limits, and who can create or join a team?",
                "Team size limits and team formation rules",
                why="Team creation, membership limits and submission ownership depend on these rules.",
                priority_num=2,
                always=True,
                answered_if=r"\b(?:team\s+(?:size|limit|of\s+\d+)|\d+\s+(?:members?|students?)\s+per\s+team)\b",
            ),
            DecisionRule(
                "Will faculty evaluators be assigned to projects manually or automatically?",
                "Faculty-to-project assignment method",
                why="Evaluation permissions and workload distribution depend on how evaluators are assigned.",
                priority_num=2,
                always=True,
            ),
            DecisionRule(
                "Which file types and maximum file sizes should project submissions allow?",
                "Allowed submission file types and maximum file size",
                why="Upload validation, storage limits and submission acceptance depend on the permitted file types and size caps.",
                priority_num=2,
                always=True,
            ),
            DecisionRule(
                "How many correction rounds are allowed, and what are the revision and resubmission rules and deadlines?",
                "Revision limits and resubmission rules",
                why="Correction requests need a bounded cycle, ownership and deadline before resubmission can be built.",
                priority_num=2,
                always=True,
            ),
            DecisionRule(
                "Can students see marks and feedback immediately, or only after results are published?",
                "When students can see marks and feedback",
                why="Marks visibility affects result states, permissions and notification timing.",
                priority_num=2,
                always=True,
            ),
            DecisionRule(
                "How should students, faculty evaluators and administrators sign in (authentication method), and what permissions does each role have?",
                "Authentication method and role permissions",
                why="Role-based actions and account provisioning depend on the authentication method and permission matrix.",
                priority_num=2,
                always=True,
            ),
            DecisionRule(
                "Which notification events and channels are required (for example submission deadlines, feedback or result publication)?",
                "Notification channels and trigger events",
                why="Notification triggers and delivery channels affect integrations, user preferences and testing.",
                priority_num=2,
                always=True,
            ),
            DecisionRule(
                "What are the data retention and deletion rules for student submissions, marks and feedback?",
                "Data retention and deletion rules for student submissions",
                why="Retention, deletion and archival rules affect storage, privacy and audit requirements.",
                priority_num=2,
                always=True,
            ),
        ),
        dependencies=(
            (
                "Marking rubric evaluation",
                "Marking rubric structure, weights and total marks",
                "Rubric-based evaluation and final score calculation cannot be finalised until the rubric criteria, weights and total marks are agreed.",
            ),
        ),
    ),
    "college_events": DomainProfile(
        key="college_events",
        label="College event management",
        project_label="College event management website",
        signals=(
            r"\b(?:college|campus|university)\s+events?\b",
            r"\b(?:manage|managing|management)\s+(?:of\s+)?(?:college|campus|university)?\s*events?\b",
            r"\bevent\s+management\s+(?:website|platform|system|portal|app|application)\b",
        ),
        features=(),
        decisions=(
            DecisionRule(
                "Which college event types must the website support (for example workshops, cultural festivals or sports events)?",
                "Supported college event types",
                why="Event types determine the data model, workflows and pages that are actually needed.",
                priority_num=1,
                always=True,
            ),
            DecisionRule(
                "Who is the intended audience for the website (students, faculty, external guests or the public)?",
                "Intended audience for college events",
                why="Audience determines access rules, content and communication needs.",
                priority_num=1,
                always=True,
            ),
            DecisionRule(
                "Which event-management capabilities are required in the first release (for example event listings, registration, schedules or venue details)?",
                "Event-management capabilities in scope",
                why="The request names a broad goal but does not state which event capabilities must be built.",
                priority_num=1,
                always=True,
            ),
            DecisionRule(
                "Which organizer roles can create, publish and manage events?",
                "Organizer roles and permissions",
                why="Event publishing and editing permissions must be defined before workflows are built.",
                priority_num=2,
                always=True,
            ),
            DecisionRule(
                "Do attendees need event registration, and if so what attendee information is required?",
                "Event registration and attendee information",
                why="Registration adds attendee accounts, forms, data capture and confirmation handling.",
                priority_num=2,
                always=True,
            ),
            DecisionRule(
                "Do events have capacity limits, waitlists or approval rules?",
                "Event capacity limits and waitlists",
                why="Capacity, waitlists and approvals change registration behaviour and edge cases.",
                priority_num=2,
                always=True,
            ),
            DecisionRule(
                "Which notifications should attendees or organizers receive (for example event reminders or schedule changes), and through which channels?",
                "Event notification channels and triggers",
                why="Notification events and channels affect integrations, preferences and testing.",
                priority_num=2,
                always=True,
            ),
            DecisionRule(
                "Should events include specific dates, times, venues and recurring schedules?",
                "Event date, time, venue and recurrence rules",
                why="Scheduling and venue data need explicit rules before event pages and calendars can be designed.",
                priority_num=2,
                always=True,
            ),
        ),
        dependencies=(),
    ),
    "web_application": DomainProfile(
        key="web_application",
        label="Web application",
        signals=(r"\b(?:web app(?:lication)?|website|web platform|web portal)\b",),
        features=(
            (r"\b(?:responsive|mobile[- ]friendly)\b", "Responsive layout", "constraint"),
            (r"\b(?:browser support|cross[- ]browser)\b", "Cross-browser support", "constraint"),
        ),
        decisions=(
            DecisionRule(
                "How many pages or screens are required, and what should each page contain?",
                "Page and screen inventory (page count and content)",
                why="The number of pages and their content determine design, navigation and build effort.",
                priority_num=2,
                always=True,
            ),
            DecisionRule(
                "What is the target launch deadline for the first release?",
                "Target launch deadline",
                why="A concrete launch date is needed to plan scope and acceptance testing.",
                answered_if=(
                    r"\b(?:within|in|by|before|on)\s+(?:\d+\s*(?:days?|weeks?|months?)|"
                    r"\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)|"
                    r"(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2})"
                ),
                priority_num=2,
                when=r"\b(?:quickly|soon|asap|deadline|timeline|launch|release\s+date)\b",
            ),
        ),
        dependencies=(),
    ),
    "mobile_application": DomainProfile(
        key="mobile_application",
        label="Mobile application",
        signals=(r"\b(?:mobile app|mobile application|smartphone app|android|ios|app store|play store)\b",),
        features=(
            (r"\bandroid\b", "Android support", "constraint"),
            (r"\bios\b", "iOS support", "constraint"),
            (r"\b(?:offline[- ]first|offline mode|works offline)\b", "Offline support", "constraint"),
            (r"\b(?:push notifications?|push alerts?)\b", "Push notifications", "feature"),
        ),
        decisions=("Which Android and iOS versions must be supported?", "Who owns the app store accounts?",),
        dependencies=(("Mobile application", "Target OS versions and store accounts", "Store submission and testing cannot start without these."),),
    ),
    "saas_platform": DomainProfile(
        key="saas_platform",
        label="SaaS platform",
        signals=(r"\b(?:saas|multi[- ]tenant|subscription platform|subscription management)\b",),
        features=(
            (r"\b(?:subscription billing|recurring billing|pricing plans?)\b", "Subscription billing", "feature"),
            (r"\b(?:tenant isolation|multi[- ]tenant)\b", "Tenant data isolation", "constraint"),
        ),
        decisions=("What pricing plans and billing cycle are required?", "How must tenant data be isolated?",),
        dependencies=(("SaaS platform", "Tenant isolation model", "Data model and access control depend on this decision."),),
    ),
    "ai_ml": DomainProfile(
        key="ai_ml",
        label="AI / machine learning",
        signals=(
            r"\b(?:machine[- ]learning|ml model|ai model|deep learning|neural network|computer vision|image classification|object detection|nlp|predictive model|drone images?)\b",
        ),
        features=(
            (r"\b(?:training data|training dataset|labelled data|labeled data)\b", "Training data", "deliverable"),
            (r"\b(?:model evaluation|evaluation metrics?|model accuracy|precision and recall|accuracy threshold)\b", "Model evaluation", "acceptance_criterion"),
            (r"\b(?:model deployment|inference api|serving the model|real[- ]time inference)\b", "Model deployment", "deliverable"),
            (r"\b(?:computer vision|image classification|object detection)\b", "Computer-vision capability", "feature"),
        ),
        decisions=(
            "Where does the training data come from, and who owns it?",
            "What evaluation metric and threshold define success?",
            "Where will the model be deployed and monitored?",
        ),
        dependencies=(("AI model", "Training data source and labels", "Training cannot begin without owned, labelled data."),
                      ("AI model", "Evaluation metric and threshold", "Acceptance testing needs a measurable target.")),
    ),
    "data_engineering": DomainProfile(
        key="data_engineering",
        label="Data engineering",
        signals=(r"\b(?:data pipeline|etl|elt|data warehouse|data lake|streaming data|batch processing|data ingestion)\b",),
        features=(
            (r"\b(?:data sources?|data ingestion|ingest data)\b", "Data ingestion", "feature"),
            (r"\b(?:data quality|data validation|schema validation)\b", "Data quality checks", "acceptance_criterion"),
        ),
        decisions=("Which source systems feed the pipeline?", "How often must data be refreshed?", "What retention rules apply?",),
        dependencies=(("Data pipeline", "Source system contracts", "Ingestion code depends on source schemas and access."),),
    ),
    "api_backend": DomainProfile(
        key="api_backend",
        label="API / backend service",
        signals=(r"\b(?:rest(?:ful)? api|graphql api|api service|backend service|microservices?|api endpoints?)\b",),
        features=(
            (r"\b(?:openapi|swagger|request/?response contract)\b", "API contract", "deliverable"),
            (r"\b(?:rate limit(?:ing)?|throttling)\b", "Rate limiting", "constraint"),
        ),
        decisions=("Which authentication method should the API use?", "Which endpoints and contracts are required?",),
        dependencies=(("API service", "Authentication method", "Endpoint security cannot be implemented before the method is chosen."),),
    ),
    "iot_embedded": DomainProfile(
        key="iot_embedded",
        label="IoT / embedded",
        signals=(r"\b(?:iot|internet of things|sensor network|embedded system|esp32|arduino|raspberry pi|lorawan|lora mesh)\b",),
        features=(
            (r"\b(?:sensors?|actuators?|microcontroller|esp32|arduino|raspberry pi)\b", "Sensors and hardware", "deliverable"),
            (r"\b(?:wi-?fi|bluetooth|lorawan|mqtt|zigbee|mesh network)\b", "Device connectivity", "constraint"),
            (r"\b(?:solar[- ]powered|battery[- ]powered|power supply)\b", "Power source", "constraint"),
        ),
        decisions=(
            "Which devices and sensors are used, and who supplies them?",
            "How are the devices powered and connected?",
            "How often must sensor data be collected?",
        ),
        dependencies=(("IoT devices", "Hardware supply and connectivity", "Firmware and gateways depend on the chosen hardware and radio."),),
    ),
    "robotics_automation": DomainProfile(
        key="robotics_automation",
        label="Robotics / automation",
        signals=(r"\b(?:robot(?:ics)?|autonomous (?:vehicle|warehouse|drone)|warehouse robot|drone|motor control|automation system)\b",),
        features=(
            (r"\b(?:autonomous|navigation|path planning|obstacle avoidance)\b", "Autonomous navigation", "feature"),
            (r"\b(?:monitoring platform|fleet dashboard|telemetry)\b", "Monitoring platform", "deliverable"),
            (r"\b(?:safety|emergency stop|interlock)\b", "Safety controls", "constraint"),
        ),
        decisions=(
            "Which robot hardware and sensors are in scope?",
            "What safety envelope and emergency-stop behaviour are required?",
            "Who monitors the fleet and what telemetry is needed?",
        ),
        dependencies=(("Autonomous robot", "Safety envelope and hardware platform", "Motion control cannot be validated without a safety boundary."),),
    ),
    "hardware_software": DomainProfile(
        key="hardware_software",
        label="Hardware + software product",
        signals=(r"\b(?:hardware device|firmware|pcb|custom board|device interface)\b",),
        features=(
            (r"\b(?:firmware|over[- ]the[- ]air|ota updates?)\b", "Firmware update capability", "feature"),
            (r"\b(?:device interface|hardware interface)\b", "Hardware interface", "deliverable"),
        ),
        decisions=("Which hardware revisions must be supported?", "How will firmware updates be delivered?",),
        dependencies=(("Hardware product", "Hardware revision and firmware update path", "Software compatibility depends on the hardware revision."),),
    ),
    "food_delivery": DomainProfile(
        key="food_delivery",
        label="Food delivery",
        signals=(r"\bfood\s+delivery\s+(?:website|application|app|platform)\b",),
        features=(),
        decisions=(),
        dependencies=(),
    ),
    "real_estate": DomainProfile(
        key="real_estate",
        label="Real estate",
        project_label="Real estate website",
        signals=(r"\breal\s+estate\s+(?:agency|website|platform|app|application)\b|\bproperty\s+(?:listing|search)\b",),
        features=(),
        decisions=(),
        dependencies=(),
    ),
    "productivity": DomainProfile(
        key="productivity",
        label="Notes / productivity",
        signals=(r"\bnotes?\s+(?:app|application)\b",),
        features=(),
        decisions=(),
        dependencies=(),
    ),
    "business": DomainProfile(
        key="business",
        label="Business application",
        signals=(r"\b(?:app|application|website|system|software)\s+for\s+my\s+business\b",),
        features=(),
        decisions=(),
        dependencies=(),
    ),
    "healthcare": DomainProfile(
        key="healthcare",
        label="Healthcare technology",
        signals=(r"\b(?:healthcare|hospital|patient|clinical|medical records?|telemedicine|appointment scheduling)\b",),
        features=(
            (r"\b(?:patient appointments?|appointment scheduling|appointments?)\b", "Appointment scheduling", "feature"),
            (r"\b(?:health records?|medical records?|patient records?)\b", "Patient records", "deliverable"),
        ),
        decisions=(
            "Which health-data regulations must be met?",
            "Which clinical workflows are in scope?",
            "Which external systems must integrate?",
        ),
        dependencies=(("Healthcare system", "Applicable health-data regulations", "Data storage and access controls depend on compliance scope."),),
    ),
    "fintech": DomainProfile(
        key="fintech",
        label="Fintech",
        signals=(
            r"\b(?:fintech|banking apis?|banking platform|payment reconciliation|ledger|kyc|multi[- ]bank|"
            r"mobile\s+banking\s+(?:application|app)|banking\s+(?:application|app)|fingerprint\s+login)\b",
        ),
        features=(
            (r"\b(?:payment reconciliation|reconciliation engine)\b", "Payment reconciliation", "feature"),
            (r"\b(?:ledger|double[- ]entry)\b", "Ledger", "deliverable"),
            (r"\b(?:kyc|known your customer|identity verification)\b", "Identity verification", "constraint"),
        ),
        decisions=(
            "Which payment networks must be supported?",
        ),
        dependencies=(),
    ),
    "online_learning": DomainProfile(
        key="online_learning",
        label="Online learning / education",
        project_label="Online learning application",
        signals=(
            r"\bonline\s+learning\s+(?:app|application|platform|website|system)\b",
            r"\be[- ]?learning\s+(?:app|application|platform|website|system)\b",
        ),
        features=(
            (r"\bonline\s+learning\s+(?:app|application|platform)\b", "Online learning application", "project_type"),
            (r"\bcourses?\s+browse\b|\bbrowse\s+courses?\b", "Student course browsing", "feature"),
            (r"\blessons?\s+complete\b|\bcomplete\s+lessons?\b", "Complete lessons", "feature"),
            (r"\bcourse\s+content\s+upload\b|\bupload\s+(?:course\s+)?content\b", "Teachers upload course content", "feature"),
        ),
        decisions=(
            DecisionRule(
                "Will the first release support recorded lessons only, or also live classes?",
                "Recorded lessons versus live classes",
                why="Live classes need scheduling, video tools and attendance rules that recorded lessons do not.",
            ),
            DecisionRule(
                "How should learning progress be measured: completed lessons, practice time or assessments?",
                "Progress measurement",
                why="The progress model decides what data is captured and shown to students.",
            ),
            DecisionRule(
                "Are courses free, paid individually or subscription-based?",
                "Free versus paid courses and payments",
                why="Monetisation adds payments, entitlements and refund rules to the release.",
            ),
            DecisionRule(
                "Which devices and browsers must the learning app support?",
                "Supported devices and browsers",
                why="Device and browser support affects layout, media playback and testing.",
            ),
        ),
        dependencies=(),
    ),
    "edtech": DomainProfile(
        key="edtech",
        label="Education technology",
        signals=(
            r"\b(?:education technology|e[- ]?learning|lms|learning platform|school management|student management|"
            r"college management|attendance|timetable|exam results)\b",
        ),
        features=(
            (r"\b(?:course management|courses?)\b", "Course management", "feature"),
            (r"\b(?:student|teacher) (?:roles?|accounts?)\b", "User roles", "constraint"),
        ),
        decisions=(),
        dependencies=(),
    ),
    "enterprise_erp": DomainProfile(
        key="enterprise_erp",
        label="Enterprise / ERP",
        signals=(r"\b(?:erp|enterprise resource planning|enterprise system|inventory management|payroll|procurement|crm)\b",),
        features=(
            (r"\b(?:inventory management|inventory)\b", "Inventory management", "feature"),
            (r"\b(?:payroll|procurement|human resources)\b", "Enterprise module", "feature"),
        ),
        decisions=("Which modules are in scope at launch?", "Which roles and permissions are required?", "What data must be migrated?",),
        dependencies=(("ERP system", "Module list and data migration source", "Schema design depends on the modules and legacy data."),),
    ),
    "cloud_devops": DomainProfile(
        key="cloud_devops",
        label="Cloud / DevOps",
        signals=(r"\b(?:devops|ci/?cd|kubernetes|docker|terraform|cloud infrastructure|deployment pipeline)\b",),
        features=(
            (r"\b(?:ci/?cd|deployment pipeline|automated deploy)\b", "CI/CD pipeline", "deliverable"),
            (r"\b(?:kubernetes|docker|container)\b", "Containerisation", "constraint"),
        ),
        decisions=("Which cloud provider and regions apply?", "Which environments are required?", "What is the release approval process?",),
        dependencies=(("Deployment pipeline", "Target cloud provider and environments", "Infrastructure code needs concrete targets."),),
    ),
    "cybersecurity": DomainProfile(
        key="cybersecurity",
        label="Cybersecurity",
        signals=(r"\b(?:cybersecurity|threat detection|vulnerability management|siem|penetration testing|security platform)\b",),
        features=(
            (r"\b(?:threat detection|anomaly detection)\b", "Threat detection", "feature"),
            (r"\b(?:audit logs?|audit trail)\b", "Audit logging", "constraint"),
        ),
        decisions=("What threat model and assets are in scope?", "Which security standards must be met?",),
        dependencies=(("Security platform", "Threat model and asset inventory", "Detection rules depend on what must be protected."),),
    ),
    "blockchain": DomainProfile(
        key="blockchain",
        label="Blockchain / distributed ledger",
        signals=(r"\b(?:blockchain|smart contract|distributed ledger|web3|tokenisation|traceability system)\b",),
        features=(
            (r"\b(?:smart contracts?)\b", "Smart contracts", "deliverable"),
            (r"\b(?:traceability|provenance|immutable record)\b", "Traceability records", "feature"),
        ),
        decisions=(
            "Which chain and permission model are required?",
            "Which records belong on-chain versus off-chain?",
            "Who operates the nodes or accounts?",
        ),
        dependencies=(("Blockchain system", "Chain choice and on-chain data policy", "Contract design depends on the chain and data placement."),),
    ),
    "desktop_application": DomainProfile(
        key="desktop_application",
        label="Desktop application",
        signals=(r"\b(?:desktop app(?:lication)?|windows app|macos app|native desktop)\b",),
        features=((r"\b(?:offline|local database)\b", "Local/offline operation", "constraint"),),
        decisions=("Which operating systems and versions are required?", "How will the app be distributed and updated?",),
        dependencies=(("Desktop application", "Target operating systems", "Packaging and testing depend on the OS matrix."),),
    ),
    "research_data_science": DomainProfile(
        key="research_data_science",
        label="Research / data science",
        signals=(r"\b(?:research project|data science|statistical model|experiments?|notebooks?|scientific dataset)\b",),
        features=(
            (r"\b(?:experiment|statistical analysis)\b", "Experimentation", "feature"),
            (r"\b(?:notebooks?|reproducib)\w*\b", "Reproducible analysis", "deliverable"),
        ),
        decisions=("Which dataset is used and who owns it?", "How will results be validated and reproduced?", "What compute budget is available?",),
        dependencies=(("Research pipeline", "Dataset and compute budget", "Experiments cannot be planned without data and compute limits."),),
    ),
}

GENERIC_PROFILE = DomainProfile(
    key="other_mixed",
    label="Other / mixed domain",
    signals=(),
    decisions=(),
    dependencies=(),
)

# Explicit dependency phrases in the client's own words are treated as explicit;
# profile edges are always recommendations, never client commitments.
_EXPLICIT_DEPENDENCY = re.compile(
    r"\b(?:requires?|depends? on|needs? .{0,40}? before|must exist before|prerequisite)\b", re.I
)


def detect_domains(raw_text: str) -> list[dict[str, Any]]:
    """Return detected domain matches with evidence. Never guesses when no signal matches.

    For Hindi / Marathi / mixed text the English signal regexes are also run on
    the canonical English reading (``lexicon.canonicalize``). The original text
    is never modified; this only identifies the domain profile.
    """
    from app.services import lexicon

    canonical_text = lexicon.canonicalize(raw_text)
    matches: list[dict[str, Any]] = []
    for key, profile in DOMAIN_PROFILES.items():
        hits: list[str] = []
        original_hit = False
        for pattern in profile.signals:
            found = [m.group(0) for m in re.finditer(pattern, raw_text, re.I)]
            if found:
                original_hit = True
                hits.extend(found)
            elif canonical_text and canonical_text != raw_text:
                hits.extend(m.group(0) for m in re.finditer(pattern, canonical_text, re.I))
        if hits:
            matches.append(
                {
                    "key": key,
                    "label": profile.label,
                    "signals": sorted(set(hits), key=str.lower),
                    "profile": profile,
                    "matched_in_original": original_hit,
                }
            )
    return matches


def domain_profile(matches: list[dict[str, Any]]) -> DomainProfile:
    return matches[0]["profile"] if matches else GENERIC_PROFILE


def extract_domain_requirements(
    raw_text: str, segments: list[dict[str, Any]], matches: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], set[str]]:
    """Extract atomic requirements from profile feature rules and domain signals."""
    requirements: list[dict[str, Any]] = []
    categories: set[str] = set()
    seen_quotes: set[str] = set()
    seen_project_types: set[str] = set()

    def add(statement: str, req_type: str, quote: str, category: str, segment: dict[str, Any]) -> None:
        normalised = re.sub(r"\W+", " ", quote).strip().lower()
        if not normalised or normalised in seen_quotes:
            return
        if req_type == "project_type":
            key = statement.strip().lower()
            if key in seen_project_types:
                return
            seen_project_types.add(key)
        seen_quotes.add(normalised)
        evidence = make_evidence(raw_text, segment, quote)
        found = verified(evidence)
        requirements.append(
            {
                "id": f"dom_{uuid.uuid4().hex[:8]}",
                "statement": statement,
                "text": statement,
                "type": req_type,
                "category": category,
                "status": "confirmed" if found else "unclear",
                "conflict_flag": False,
                "evidence_status": "evidence_backed" if found else "needs_confirmation",
                "quote": quote,
                "start_char": evidence["start"],
                "end_char": evidence["end"],
                "quote_found": found,
                "semantic_support": "supported",
                "reason": "Explicitly stated in the client text." if found else "Quote could not be verified.",
                "confidence": 0.9 if found else 0.6,
                "finding_ids": [],
                "evidence": [evidence],
                "label": statement,
                "priority": "should",
            }
        )
        categories.add(category)

    for match in matches:
        profile: DomainProfile = match["profile"]
        for segment in segments:
            text = segment["text"]
            for rule in profile.features:
                pattern, statement, req_type = rule[0], rule[1], rule[2]
                for m in re.finditer(pattern, text, re.I):
                    label = statement
                    if "{match}" in label:
                        captured = m.group(1) if m.lastindex else m.group(0)
                        label = label.replace("{match}", captured)
                    add(label, req_type, m.group(0), profile.key, segment)
            # The domain signal becomes the top-level project requirement only
            # when the profile defines a vetted project label. Profiles without
            # one (for example edtech, whose signals include generic words such
            # as "attendance") still classify the domain for features/decisions
            # but never emit a synthetic "Education technology" project type.
            if profile.project_label:
                for pattern in profile.signals:
                    for m in re.finditer(pattern, text, re.I):
                        add(profile.project_label, "project_type", m.group(0), profile.key, segment)

    if not matches:
        # Unknown domains: keep the client's own words as a project statement.
        # We do not assign a false category and do not invent technologies.
        for segment in segments:
            text = segment["text"].strip()
            if len(text) >= 12 and _EXPLICIT_DEPENDENCY.search(text) is None:
                snippet = text[:160].rstrip()
                add(snippet, "project_type", snippet, "other_mixed", segment)
                break
    return requirements, categories


def _answered(question: str, all_text: str) -> bool:
    from app.services import lexicon

    if decision_answered_by_role_or_workflow(question, all_text):
        return True
    keywords = {w for w in re.findall(r"[a-z]{4,}", question.lower()) if w not in {"which", "should", "what", "when", "that", "with", "this", "have", "from", "must", "whose", "where", "about"}}
    if sum(1 for k in keywords if k in all_text) >= max(2, len(keywords) // 2):
        return True
    # Hindi / Marathi / Hinglish: answer detection runs on the canonical reading.
    canonical = lexicon.canonicalize(all_text).lower()
    return canonical != all_text.lower() and sum(1 for k in keywords if k in canonical) >= max(2, len(keywords) // 2)


_QUESTION_STOPWORDS = {
    "which", "should", "what", "when", "that", "with", "this", "have", "from", "must", "whose",
    "where", "about", "would", "could", "there", "their", "they", "does", "need", "into", "only",
    "both", "each", "been", "will", "your", "users", "user", "system", "support", "supported",
    "required", "require", "first", "release", "should", "allowed", "used", "using", "work",
    "handle", "handled", "applies", "apply", "take", "make", "made",
}


def _decision_relevant(question: str, all_text: str) -> bool:
    """True when at least one distinctive subject word of the decision appears
    in the brief. This keeps a generic domain profile from asking every
    possible question when the request never touches that topic."""
    from app.services import lexicon

    words = {
        w for w in re.findall(r"[a-z]{4,}", question.lower())
        if w not in _QUESTION_STOPWORDS
    }
    if not words:
        return True
    haystack = all_text.lower()
    if any(w in haystack for w in words):
        return True
    canonical = lexicon.canonicalize(all_text).lower()
    return canonical != haystack and any(w in canonical for w in words)


def domain_decision_specs(matches: list[dict[str, Any]], all_text: str) -> list[dict[str, Any]]:
    """Dynamic missing decisions: only decisions relevant to detected domains."""
    specs: list[dict[str, Any]] = []
    seen: set[str] = set()
    profiles = [m["profile"] for m in matches] or [GENERIC_PROFILE]
    # web_application is a broad container profile: when a more specific domain
    # (e-commerce, real estate, logistics, ...) also matched, that domain owns
    # the missing-decision list and the generic page/deadline defaults are noise.
    has_specific_domain = any(p.key != "web_application" for p in profiles)
    order = 0
    for profile in profiles:
        if profile.key == "web_application" and has_specific_domain:
            continue
        for entry in profile.decisions:
            if isinstance(entry, DecisionRule):
                question = entry.question
                statement = entry.statement or question.rstrip("?")
                why = entry.why or f"Relevant because the request describes a {profile.label.lower()} project."
                priority_num = entry.priority_num
                if entry.when:
                    if not re.search(entry.when, all_text, re.I):
                        continue
                elif not entry.always:
                    if not _decision_relevant(question, all_text):
                        continue
                if entry.answered_if and re.search(entry.answered_if, all_text, re.I):
                    continue
                if (
                    not entry.answered_if
                    and "pages or screens" in question.lower()
                    and page_inventory_answered(all_text)
                ):
                    continue
            else:
                question = entry
                statement = question.rstrip("?")
                why = f"Relevant because the request describes a {profile.label.lower()} project."
                priority_num = 2
                if _answered(question, all_text) or not _decision_relevant(question, all_text):
                    continue
            key = question.lower()
            if key in seen:
                continue
            seen.add(key)
            specs.append(
                {
                    "statement": statement,
                    "category": profile.key,
                    "question": question,
                    "why_it_matters": why,
                    "source": "domain_profile",
                    "priority_num": priority_num,
                    "order": order,
                }
            )
            order += 1
    return specs


def domain_ambiguity_findings(segments: list[dict[str, Any]], matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Raise clarification findings for domain wording that needs a bound.

    These findings carry the exact source phrase as evidence. They do not
    change a confirmed capability into an unclear requirement: the client did
    ask for the capability, but the expectation (for example status-only
    versus live GPS tracking) must be clarified.
    """
    from app.services.evidence import make_evidence
    from app.services.rules import _finding

    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for match in matches:
        profile: DomainProfile = match["profile"]
        for rule in profile.ambiguities:
            pattern = re.compile(rule.pattern, re.I)
            for segment in segments:
                for m in pattern.finditer(segment["text"]):
                    quote = m.group(0).strip()
                    key = (rule.title.lower(), quote.lower())
                    if not quote or key in seen:
                        continue
                    seen.add(key)
                    evidence = make_evidence("", segment, quote)
                    findings.append(
                        _finding(
                            "vague_term",
                            rule.title,
                            rule.hint,
                            rule.risk,
                            rule.wrong,
                            rule.question,
                            [evidence],
                            "medium",
                            quote,
                            "domain_profile",
                            0.85,
                        )
                    )
    return findings


def domain_ambiguity_requirements(
    raw_text: str, segments: list[dict[str, Any]], matches: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Mirror domain ambiguities as Unclear requirements with exact evidence.

    A clarification finding alone is not enough for reviewers who scan the
    requirement list for Unclear items. Each ambiguous phrase becomes one
    acceptance-criterion requirement marked unclear, while the capability the
    client asked for stays Confirmed.
    """
    from app.services.evidence import make_evidence, verified
    from app.services.extractor import _requirement

    requirements: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for match in matches:
        profile: DomainProfile = match["profile"]
        for rule in profile.ambiguities:
            pattern = re.compile(rule.pattern, re.I)
            for segment in segments:
                for m in pattern.finditer(segment["text"]):
                    quote = (m.group(0) or "").strip()
                    key = (rule.title.lower(), quote.lower())
                    if not quote or key in seen:
                        continue
                    seen.add(key)
                    evidence = make_evidence(raw_text, segment, quote)
                    if not verified(evidence):
                        continue
                    requirements.append(
                        _requirement(
                            "ambiguity",
                            rule.title,
                            "acceptance_criterion",
                            evidence["quote"],
                            evidence,
                            priority="should",
                            confidence=0.85,
                            status="unclear",
                        )
                    )
    return requirements


def domain_dependencies(matches: list[dict[str, Any]], all_text: str) -> list[dict[str, Any]]:
    """Directed dependency recommendations. Explicit client statements are kept separate."""
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    profiles = [m["profile"] for m in matches] or [GENERIC_PROFILE]
    for profile in profiles:
        for source, target, explanation in profile.dependencies:
            key = (source.lower(), target.lower())
            if key in seen:
                continue
            seen.add(key)
            edges.append(
                {
                    "id": f"dep_dom_{uuid.uuid4().hex[:8]}",
                    "from_requirement": source,
                    "to_decision": target,
                    "requirement": source,
                    "depends_on": target,
                    "explanation": explanation,
                    "kind": "inferred",
                }
            )
    if _EXPLICIT_DEPENDENCY.search(all_text):
        edges.append(
            {
                "id": f"dep_exp_{uuid.uuid4().hex[:8]}",
                "from_requirement": "Explicitly stated dependency",
                "to_decision": "Client-stated prerequisite",
                "requirement": "Explicitly stated dependency",
                "depends_on": "Client-stated prerequisite",
                "explanation": "The client explicitly described a prerequisite relationship.",
                "kind": "explicit",
            }
        )
    return edges
