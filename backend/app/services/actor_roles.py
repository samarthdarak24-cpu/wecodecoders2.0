"""Actor→action extraction with atomic clauses (English, Hindi, Marathi, Hinglish).

Each requirement ties a named actor to one action and one object, e.g.::

    "Teachers should mark attendance and upload results."
      -> Teacher marks attendance   (quote "Teachers should mark attendance")
      -> Teacher uploads results    (quote "upload results")
    "शिक्षक उपस्थिती नोंदवतात आणि विद्यार्थी निकाल पाहतात."
      -> Teacher marks attendance   (exact Hindi quote)
      -> Student views results      (exact Hindi quote)

The extractor is deliberately conservative:

* it only emits an item when an actor (role) and an action verb are both present
  (the actor or verb may be inherited from the previous coordinated clause in the
  same sentence, never invented),
* it skips items already covered by an existing Round 2 requirement (same
  action + object tokens in a requirement's statement), so existing behaviour is
  preserved while genuinely new actor-specific duties are added,
* quotes are exact slices of the original text with character offsets.
"""

from __future__ import annotations

import re
from typing import Any

from app.services import extractor, lexicon
from app.services.evidence import make_evidence, verified

ROLE_PATTERNS: list[tuple[str, str]] = [
    ("Teacher", r"\b(?:teachers?|faculty|instructors?|professors?)\b|शिक्षकांनी|शिक्षकांना|शिक्षकांचे|शिक्षकांच्या|शिक्षक|शिक्षिका|शिक्षिके|टीचर|अध्यापक|शिक्षकां"),
    ("Student", r"\b(?:students?|pupils?|learners?)\b|विद्यार्थ्यांनी|विद्यार्थ्यांना|विद्यार्थ्यांचे|विद्यार्थ्यांच्या|विद्यार्थी|विद्यार्थ्यां|छात्रों|छात्राएं|छात्र|छात्रों|स्टूडेंट्स|स्टूडेंट"),
    ("Admin", r"\b(?:admins?|administrators?)\b|एडमिनिस्ट्रेटर|एडमिन|अॅडमिन|प्रशासकांनी|प्रशासक|व्यवस्थापकांनी|व्यवस्थापकांना|व्यवस्थापक|व्यवस्थापकाने"),
    ("Parent", r"\b(?:parents?|guardians?)\b|अभिभावकों|अभिभावक|पालकांना|पालकांनी|पालक"),
    ("Customer", r"\b(?:customers?|shoppers?|buyers?|clients?)\b|ग्राहकांनी|ग्राहकांना|ग्राहक|कस्टमर्स|कस्टमर"),
    ("User", r"\b(?:users?|members?)\b(?!\s+(?:records?|accounts?|profiles?|roles?|permissions?|data|details?|information|management|list)\b)|उपयोगकर्ताओं|उपयोगकर्ता|वापरकर्ते|वापरकर्ता|यूजर्स|यूज़र|यूजर|यूज़र|युजर"),
]
_ROLE_RES = [(name, re.compile(pattern, re.I)) for name, pattern in ROLE_PATTERNS]

# Delivery/logistics roles are only needed by the multilingual role pass; the
# English actor-action pass keeps its original role vocabulary so existing
# English requirement extraction is unchanged.
_MULTILINGUAL_ROLE_RES = _ROLE_RES + [
    ("Dispatcher", re.compile(r"\bdispatchers?\b|डिस्पॅचर\w*|डिस्पॅचर", re.I)),
    ("Driver", re.compile(r"\bdrivers?\b|ड्रायव्हर्सना|ड्रायव्हर्स|ड्रायव्हर\w*|ड्रायवर\w*|चालक\w*", re.I)),
]

# action -> regex of verb forms (English, Devanagari, romanised)
VERB_PATTERNS: list[tuple[str, str]] = [
    ("login", r"\b(?:log\s?in|login|sign\s?in)\b|लॉगिन|लॉगइन|लॉग-इन|लॉग\s*इन|साइन\s*इन"),
    ("register", r"\b(?:register|registration|sign\s?up)\b|रजिस्ट्रेशन|पंजीकरण|नोंदणी|साइन\s*अप|रजिस्टर"),
    ("mark", r"\b(?:mark|marks|record|records|enter|enters|maintain|maintains)\b|नोंदवतात|नोंदवा|नोंदवणे|नोंदवून|नोंदव\w*|नोंद\s*कर\w*|नोंद|मार्क|हजेरी\s*(?:घेत\w*|लाव\w*|नोंद\w*|टाक\w*)|दर्ज\s*(?:कर\w*)?|दर्ज|हजेरी\s*(?:कर\w*)"),
    ("upload", r"\b(?:upload|uploads|publish|publishes|post|posts|share|shares)\b|अपलोड\w*|प्रकाशित\s*कर\w*|प्रकाशित|जाहीर\s*कर\w*|जाहीर"),
    ("view", r"\b(?:view|views|see|sees|check|checks|access|accesses|download|downloads|browse|browses|dekh\w*|dikha\w*)\b|पाहतात|पाहता|पाहतो|पाहते|पाहती|पाहावेत|पाहावे|पाहावा|पाहायला|पाहू\s*शकत|पाहू\s*शक|पाहू|पहा|पाहा|देख\s*सक|देख\s*सके|देखें|देख|देखा|देखू|दिसत|डाउनलोड|दाखवा|दाखव\w*|दाखवतात"),
    ("manage", r"\b(?:manage|manages|administer|administers|handle|handles|maintain|maintains|control|controls|oversee|oversees)\b|व्यवस्थापित|व्यवस्थापन\s*कर\w*|सांभाळ\w*|संभाळ\w*|प्रबंध|मैनेज|नियंत्र"),
    ("send", r"\b(?:send|sends|sent|notify|notifies|inform|informs|deliver|delivers)\b|भेज\w*|पाठव\w*|पाठवा|सूचित\s*कर\w*|कळव\w*|bhej\w*|pathav\w*"),
    ("create", r"\b(?:create|creates|add|adds|make|makes|design|designs|build|builds|develop|develops|generate|generates|prepare|prepares|bana\w*)\b|तयार\s*कर\w*|तयार|बनव\w*|बनाएं|बनाना|बनाओ|बना|जोडा|जोड़ें|जोड़ो|तैयार"),
    ("update", r"\b(?:edit|edits|update|updates|modify|modifies|revise|revises)\b|अद्ययावत|अपडेट|संपादित|बदला|बदलें|बदलो|बदल"),
    ("approve", r"\b(?:approve|approves|verify|verifies|confirm|confirms)\b|मंजूर|मंजुरी|स्वीकार|सत्यापित|पुष्टी"),
    ("delete", r"\b(?:delete|deletes|remove|removes|reject|rejects)\b|हटवा|हटवणे|हटाओ|हटाएं|काढून\s*टाक|काढा"),
    ("pay", r"\b(?:pay|pays|paid|pay\s+kar\w*)\b|भुगतान\s*कर\w*|पेमेंट\s*कर\w*|फी\s*(?:भर\w*|जमा\w*)|फीस\s*(?:भर\w*|जमा\w*)|शुल्क\s*(?:भर\w*|जमा\w*)|फी\s*भरणा|भरणा"),
]
_VERB_RES = [(action, re.compile(pattern, re.I)) for action, pattern in VERB_PATTERNS]

# canonical object -> regex
OBJECT_PATTERNS: list[tuple[str, str]] = [
    ("notifications", r"\b(?:notifications?|alerts?)\b|सूचना|सूचनाएं?|अधिसूचना|नोटिफिकेशन|कळवा|सूचित"),
    ("user records", r"\buser\s+records?\b|वापरकर्ता\s*रेकॉर्ड|उपयोगकर्ता\s*रिकॉर्ड"),
    ("attendance", r"\battendance\b|उपस्थिति|उपस्थिती|हजेरी|हजरी"),
    ("results", r"\b(?:exam\s+results?|results?|scorecards?|marks)\b|परीक्षा\s*परिणाम|परीक्षा\s*निकाल|परीक्षेचा\s*निकाल|परीक्षेचे\s*निकाल|परिणाम|निकाल|रिजल्ट"),
    ("timetable", r"\b(?:timetables?|time\s+tables?)\b|समय\s*सारणी|टाइमटेबल|वेळापत्रक|वेळ\s*सारणी"),
    ("fees", r"\b(?:fees?|fee\s+payments?|tuition\s+fees?)\b|फीस|शुल्क|फी|ट्यूशन"),
    ("users", r"\b(?:users?|user\s+accounts?|accounts?)\b|उपयोगकर्ताओं|उपयोगकर्ता|वापरकर्ते|वापरकर्ता|खाते|खाती|यूज़र|यूजर|यूजर्स"),
    ("courses", r"\b(?:courses?|classes?|subjects?|batches?)\b|कोर्स|पाठ्यक्रम|अभ्यासक्रम|विषय|कक्षाएं|वर्ग"),
    ("students", r"\b(?:students?|student\s+accounts?)\b|छात्रों|छात्र|विद्यार्थी|विद्यार्थ्यांचे"),
    ("teachers", r"\b(?:teachers?|faculty|teacher\s+accounts?)\b|शिक्षक|शिक्षकांचे|टीचर"),
    ("reports", r"\b(?:reports?|analytics|insights|report\s+cards?)\b|रिपोर्ट|अहवाल|विश्लेषण"),
    ("videos", r"\b(?:lecture\s+videos?|videos?|study\s+material|learning\s+documents?)\b|वीडियो|व्हिडिओ|अभ्यास\s*साहित्य|अध्ययन\s*सामग्री"),
    ("notes", r"\b(?:pdf\s+notes?|notes?)\b|नोट्स|टिप्पणी"),
    ("quizzes", r"\b(?:quizzes?|quiz|online\s+tests?|tests?|exams?)\b|क्विझ|क्विज|परीक्षा|ऑनलाइन\s*टेस्ट"),
    ("orders", r"\b(?:orders?|order\s+history)\b|ऑर्डर|ऑर्डरची|मागणी"),
    ("invoices", r"\b(?:invoices?|bills?|receipts?)\b|इनव्हॉइस|बीजक|रसीद"),
    ("profile", r"\bprofile\b|प्रोफाइल|प्रोफाईल"),
    ("dashboard", r"\b(?:dashboard|panels?)\b|डैशबोर्ड|डॅशबोर्ड|पॅनेल|पैनल"),
    ("records", r"\b(?:records?|student\s+records?)\b|रेकॉर्ड|नोंदी"),
    ("roles and permissions", r"\b(?:roles?|permissions?)\b|भूमिका|परवानगी|परवान्या"),
    ("products", r"\bproducts?\b|उत्पाद|प्रोडक्ट|प्रॉडक्ट"),
]
_OBJECT_RES = [(name, re.compile(pattern, re.I)) for name, pattern in OBJECT_PATTERNS]
_OBJECT_RES_BY_NAME = dict(_OBJECT_RES)

THIRD_PERSON: dict[str, str] = {
    "login": "logs in",
    "register": "registers",
    "mark": "marks",
    "upload": "uploads",
    "view": "views",
    "manage": "manages",
    "send": "sends",
    "create": "creates",
    "update": "updates",
    "approve": "approves",
    "delete": "deletes",
    "pay": "pays",
}

# Synonyms used only for duplicate detection against existing requirements.
ACTION_SYNONYMS: dict[str, set[str]] = {
    "login": {"login", "log"},
    "register": {"registration", "register", "signup"},
    "mark": {"mark", "record", "entry"},
    "upload": {"upload", "publish", "upload"},
    "view": {"view", "see", "check", "access"},
    "manage": {"manage", "management", "administer"},
    "send": {"send", "notify", "alert", "notification", "message"},
    "create": {"create", "creation", "add", "build"},
    "update": {"update", "edit", "change", "modify"},
    "approve": {"approve", "approval", "verify"},
    "delete": {"delete", "remove"},
    "pay": {"pay", "payment"},
}
INTRANSITIVE = {"login", "register"}

_CLAUSE_BOUNDARY = re.compile(
    r"(?P<hard>[.!?।\n]+(?:\s+|$)|[;]\s*)"
    r"|(?P<condition>जबकि|जेव्हा|जब|\bjab\w*\b)"
    r"|(?P<soft>,|\band\b|&|\baur\b|\bani\b|और|तथा|आणि|तसेच|(?<![\u0900-\u097F])व(?![\u0900-\u097F])|\bplus\b|\bas\s+well\s+as\b|\balong\s+with\b"
    r"|जिसमें|जिसमे|जिनमें|जिसने|जिसको|जिसे|जिसका|जिसकी|जिसके|ज्यामध्ये|जेथे|\bjisme\w*\b|\bjisne\b)",
    re.I,
)

# Particles trimmed from fallback objects and trailing clauses.
_LEAD_STRIP = re.compile(r"^(?:\s*(?:the|a|an|all|their|his|her|its|new|सभी|सर्व|आपले|आपली|आपल्या|आपल्या|त्यांचे|त्यांच्या|तसेच|then|also|to|please)\b[\s,:]*)+", re.I)
_TAIL_SPLIT = re.compile(r"\s+(?:for|in|on|with|to|from|after|before|into|at|by|using|through|साठी|मध्ये|मधून|वर|वरून|साठी|के\s+लिए|के\s+बाद|में|पर|से|तक|बाद|नंतर)\s+", re.I)


# Reporting clauses such as "the client says students must not log in" mention
# a role before the reported subject. The reported subject closest to the verb
# is the actor, not the speaker.
_REPORTING_VERB = re.compile(
    r"\b(?:says?|said|states?|stated|asks?|asked|tells?|told|requests?|requested|wants?|wanted|expects?|expected|mentions?|mentioned|claims?|claimed)\b",
    re.I,
)


def _clauses(segment_text: str) -> list[tuple[str, int, int, str]]:
    """Split a segment into (clause_text, start, end, boundary_kind_before)."""
    clauses: list[tuple[str, int, int, str]] = []
    cursor = 0
    pending_boundary = "start"
    for match in _CLAUSE_BOUNDARY.finditer(segment_text):
        raw_start, raw_end = match.start(), match.end()
        piece = segment_text[cursor:raw_start]
        trimmed = piece.strip()
        if trimmed:
            start = cursor + (len(piece) - len(piece.lstrip()))
            clauses.append((trimmed, start, start + len(trimmed), pending_boundary))
        pending_boundary = (
            "hard" if match.group("hard")
            else "condition" if match.group("condition")
            else "soft"
        )
        cursor = raw_end
    tail = segment_text[cursor:]
    if tail.strip():
        start = cursor + (len(tail) - len(tail.lstrip()))
        clauses.append((tail.strip(), start, start + len(tail.strip()), pending_boundary))
    return clauses


def _find_actors(text: str) -> list[tuple[int, str]]:
    """Return [(char_position, actor_name)] in textual order (first hit per role)."""
    found: list[tuple[int, str]] = []
    for name, pattern in _ROLE_RES:
        match = pattern.search(text)
        if match:
            found.append((match.start(), name))
    found.sort(key=lambda item: item[0])
    ordered: list[tuple[int, str]] = []
    for pos, name in found:
        if all(existing != name for _p, existing in ordered):
            ordered.append((pos, name))
    return ordered


ACTOR_OBJECT = {"Teacher": "teachers", "Student": "students", "Admin": "admins", "Parent": "parents", "Customer": "customers", "User": "users"}
DEFAULT_OBJECT = {"pay": "fees"}


def _actor_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for _name, pattern in _ROLE_RES:
        for match in pattern.finditer(text):
            spans.append((match.start(), match.end()))
    return spans


def _find_verbs(text: str) -> list[tuple[str, int, int]]:
    found: list[tuple[int, str, int, int]] = []
    for action, pattern in _VERB_RES:
        for match in pattern.finditer(text):
            if action == "mark" and (match.group(0) or "").lower().startswith("record"):
                # "user records" / "student records" is a noun phrase, not
                # the imperative/verb "record attendance".
                before = text[max(0, match.start() - 24) : match.start()].lower()
                if re.search(r"\b(?:user|users|student|students|teacher|teachers|parent|parents|admin|admins)\s+$", before):
                    continue
            found.append((match.start(), action, match.start(), match.end()))
    found.sort(key=lambda item: item[0])
    # Drop overlapping matches (the earlier, longer verb phrase wins).
    chosen: list[tuple[str, int, int]] = []
    last_end = -1
    for _pos, action, start, end in found:
        if start < last_end:
            continue
        chosen.append((action, start, end))
        last_end = end
    return chosen


def _find_objects(
    text: str,
    verb_start: int = 0,
    verb_end: int = 0,
    exclude: list[tuple[int, int]] | None = None,
    min_start: int = 0,
) -> list[str]:
    """Objects in the clause, in textual order.

    English is SVO (object after the verb) while Hindi/Marathi are SOV (object
    before the verb), so objects are collected from the whole clause. Matches
    overlapping an excluded span (the subject phrase) are dropped, and when two
    object patterns overlap the longer matched phrase wins ("exam results" ->
    *results*, never *exams*). ``min_start`` drops object phrases that occur
    before the actor phrase (for example "results management system where
    teachers mark attendance" must not treat "results" as the duty's object).
    """
    exclusions = list(exclude or [])
    hits: list[tuple[int, int, int, int, str]] = []
    for order, (name, pattern) in enumerate(_OBJECT_RES):
        for match in pattern.finditer(text):
            s0, e0 = match.start(), match.end()
            if s0 < min_start:
                continue
            if any(s0 < ex_end and e0 > ex_start for ex_start, ex_end in exclusions):
                continue
            if name == "courses" and re.search(
                r"\bfor\s+(?:(?:the|their|his|her|its|our|all)\s+)?$",
                text[max(0, s0 - 28) : s0],
                re.I,
            ):
                # "upload results for their classes": the class is the
                # audience/context of the upload, not a second course object.
                continue
            length = e0 - s0
            hits.append((-length, s0, e0, order, name))
    hits.sort()
    ordered: list[str] = []
    chosen: list[tuple[int, int]] = []
    for _neg, s0, e0, _order, name in hits:
        if any(s0 < c1 and e0 > c0 for c0, c1 in chosen):
            continue
        chosen.append((s0, e0))
        if name not in ordered:
            ordered.append(name)
    return ordered


def _fallback_object(text: str, verb_end: int) -> str | None:
    tail = text[verb_end:]
    tail = _LEAD_STRIP.sub("", tail).strip(" .,;:!?।")
    if not tail:
        return None
    split = _TAIL_SPLIT.split(tail, maxsplit=1)
    candidate = split[0].strip(" .,;:!?।")
    if not candidate:
        return None
    words = [word for word in lexicon.tokens(candidate) if not word.isdigit()]
    if not words:
        return None
    phrase = " ".join(words[:4])
    if phrase in lexicon.STOPWORDS:
        return None
    return phrase


def _statement(actor: str, action: str, obj: str) -> str:
    verb = THIRD_PERSON.get(action, action + "s")
    return f"{actor} {verb} {obj}".strip()


def _condition_for(segment_text: str) -> str:
    match = re.search(
        r"(?:when|whenever|if|once|जब|अगर|यदि|जेव्हा|जर|\bjab\w*\b|\bagar\b|\byadi\b)\s+([^,.;।!?]+)",
        segment_text,
        re.I,
    )
    if not match:
        return ""
    # Keep the client's original wording (with exact threshold digits) so the
    # condition stays traceable in Hindi / Marathi / Hinglish as well as
    # English; trim only leading/trailing punctuation and excess spaces.
    return re.sub(r"\s+", " ", match.group(1)).strip(" .,;:!?।")


def _covering_existing(item: dict[str, Any], existing: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the requirement that already covers this actor duty, if any."""
    actor = item["actor"].lower()
    action = item["action"]
    obj = item["object"]
    synonyms = ACTION_SYNONYMS.get(action, {action})
    object_tokens = set(lexicon.tokens(obj)) if obj else set()
    for req in existing:
        statement = req.get("statement") or ""
        quote = req.get("quote") or ""
        if req.get("exclusion"):
            # An excluded item never "covers" a positive actor duty.
            continue
        if not quote and req.get("status") == "missing":
            continue
        tokens = set(lexicon.tokens(f"{statement} {quote}"))
        actor_hit = actor in tokens or ((req.get("actor") or "").lower() == actor)
        if action in INTRANSITIVE or not object_tokens:
            if action in INTRANSITIVE and not object_tokens:
                # "Customers can log in / register" is a capability, not an
                # actor duty with an object. Do not tag the existing login
                # requirement as a duty (or invent an object-less duty).
                return None
            if actor_hit and (tokens & synonyms):
                return req
            continue
        existing_object = req.get("object")
        if existing_object:
            # Actor-action items carry an explicit object: only the *same*
            # actor, object and action is a duplicate ("Admin manages reports"
            # must not swallow "Admin manages users", and "User manages fees"
            # must not swallow "Admin manages fees").
            same_actor = (req.get("actor") or "").lower() == actor
            if same_actor and set(lexicon.tokens(existing_object)) == object_tokens and (tokens & synonyms):
                return req
            continue
        if not actor_hit:
            # A generic feature ("Fee payment", "Attendance tracking") is not an
            # actor-specific duty. Keep the actor-attached requirement so the
            # actor -> action -> object link is explicit.
            continue
        if object_tokens <= tokens and (tokens & synonyms):
            return req
        # Actor + object with a generic action such as "view" already stated
        # in Round 2 form ("Student can view exam results").
        if action == "view" and object_tokens <= tokens:
            return req
    return None


def _covered(item: dict[str, Any], existing: list[dict[str, Any]]) -> bool:
    return _covering_existing(item, existing) is not None


def extract_actor_actions(
    raw_text: str,
    segments: list[dict[str, Any]],
    existing: list[dict[str, Any]],
    lang_code: str = "en",
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return (new actor-action requirements, errors).  Existing items are kept."""
    results: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    errors: list[str] = []
    covered_by_new: list[dict[str, Any]] = list(existing)

    for segment in segments:
        segment_text = segment["text"]
        if not _find_actors(segment_text):
            continue
        condition = _condition_for(segment_text)
        current_actor: str | None = None
        current_action: str | None = None
        pending_actors: list[tuple[str, int]] = []  # (actor, clause start offset)
        pending_objects: list[tuple[str, int]] = []  # (object, clause start offset)

        def emit(actor: str, action: str, obj: str, quote_source: str) -> None:
            if action in INTRANSITIVE and not obj:
                # Object-less login/register are capabilities, not duties.
                return
            key = (actor, action, obj)
            if key in seen:
                return
            seen.add(key)
            item = {
                "actor": actor,
                "action": action,
                "object": obj,
                "condition": condition,
                "statement": _statement(actor, action, obj),
            }
            covering = _covering_existing(item, covered_by_new)
            if covering is not None:
                # The duty is already stated (for example a Round 2 requirement
                # such as "Student can view exam results"). Do not duplicate it,
                # but attach the actor -> action -> object link so it is not
                # lost.
                if not covering.get("actor_action") and not covering.get("actor"):
                    covering["actor"] = actor
                    covering["action"] = action
                    covering["object"] = obj
                    covering["actor_action"] = True
                    if condition and not covering.get("condition"):
                        covering["condition"] = condition
                return
            quote = quote_source.strip(" .,;:!?।")
            if not quote:
                return
            evidence = make_evidence(raw_text, segment, quote)
            if not verified(evidence):
                return
            statement = item["statement"]
            if condition:
                statement = f"{statement} when {condition}"
            req = extractor._requirement(
                "responsibility", statement, "responsibility", quote, evidence, priority="must"
            )
            req["actor"] = actor
            req["action"] = action
            req["object"] = obj
            req["condition"] = condition
            req["actor_action"] = True
            results.append(req)
            covered_by_new.append(req)

        for clause_text, clause_start, clause_end, boundary in _clauses(segment_text):
            if boundary in {"hard", "condition"}:
                # A condition clause ("... जेव्हा विद्यार्थ्याची उपस्थिती
                # ७५% पेक्षा कमी असेल") describes a trigger, not a new
                # actor duty continuation of the main clause.
                current_actor = None
                current_action = None
                pending_actors = []
                pending_objects = []
                if boundary == "condition":
                    continue
            actor_hits = _find_actors(clause_text)  # [(position, actor)]
            actors = [name for _pos, name in actor_hits]
            actor_spans = _actor_spans(clause_text)
            verbs = _find_verbs(clause_text)

            if verbs:
                action, verb_start, verb_end = verbs[0]
                # The first role word before the verb is the subject. A second
                # role word before the verb in the same clause is an object in
                # SOV / Hinglish word order ("Admin users manage karega",
                # "शिक्षक विद्यार्थ्यांना निकाल दाखवतात").
                before_verb = [(pos, name) for pos, name in actor_hits if pos < verb_start]
                subject_actors = [before_verb[0][1]] if before_verb else []
                first_actor_pos = before_verb[0][0] if before_verb else -1
                if len(before_verb) > 1 and _REPORTING_VERB.search(
                    clause_text[before_verb[0][0]:before_verb[-1][0]]
                ):
                    # "the client says students must not log in": the speaker
                    # is the client, but the actor performing the action is
                    # the reported subject nearest the verb.
                    first_actor_pos, reported_actor = before_verb[-1]
                    subject_actors = [reported_actor]
                subject_spans = [
                    span for span in sorted(actor_spans) if span[0] == first_actor_pos
                ][:1]
                # Objects are collected from the whole clause (SVO and SOV) but
                # never from the subject phrase, the verb phrase itself, or a
                # noun phrase that precedes a mid-clause actor.
                object_floor = first_actor_pos if first_actor_pos > 0 else 0
                explicit = _find_objects(
                    clause_text, 0, 0, subject_spans + [(verb_start, verb_end)], object_floor
                )
                if not explicit:
                    # Some verb phrases contain the object noun itself
                    # ("शिक्षक हजेरी घेतात" = teachers take attendance). Keep the
                    # object phrase when it overlaps only the verb span.
                    explicit = _find_objects(clause_text, 0, 0, subject_spans, object_floor)
                for _pos, name in before_verb[1:]:
                    mapped = ACTOR_OBJECT.get(name, name.lower() + "s")
                    if mapped not in explicit:
                        explicit.append(mapped)
                if action in INTRANSITIVE:
                    targets: list[tuple[str, str]] = [("", clause_text)]
                else:
                    targets = [(obj, clause_text) for obj in explicit]
                    if not targets:
                        fallback = _fallback_object(clause_text, verb_end)
                        if fallback:
                            targets = [(fallback, clause_text)]
                        elif action in DEFAULT_OBJECT:
                            targets = [(DEFAULT_OBJECT[action], clause_text)]
                    # Objects fronted before the verb in SOV sentences
                    # ("प्रशासक वापरकर्ते, कोर्स ... व्यवस्थापित करतात").
                    for pending_obj, pending_start in pending_objects:
                        if all(pending_obj != obj for obj, _q in targets):
                            span = segment_text[pending_start:clause_end].strip()
                            targets.append((pending_obj, span))
                pending_objects = []
                if not targets:
                    # A verb without a concrete object ("Admin manages") adds
                    # nothing, and an intransitive capability ("ग्राहक लॉगिन
                    # कर सकें") must not become the inherited actor for the
                    # next coordinated clause.
                    if subject_actors and action not in INTRANSITIVE:
                        current_actor = subject_actors[-1]
                    current_action = action
                    continue
                pending_by_actor = {a: start for a, start in pending_actors if a not in subject_actors}
                performers = list(subject_actors)
                for pending_actor, _start in pending_actors:
                    if pending_actor not in performers:
                        performers.append(pending_actor)
                if not performers and current_actor:
                    performers = [current_actor]
                inherited_current = not subject_actors and not pending_actors and bool(current_actor)
                pending_actors = []
                if not performers:
                    current_action = action
                    continue
                for actor in performers:
                    for obj, obj_source in targets:
                        source = obj_source
                        if actor in pending_by_actor:
                            # Span from the clause naming the actor through the verb
                            # clause gives evidence for both the actor and the duty.
                            source = segment_text[pending_by_actor[actor]:clause_end].strip() or obj_source
                        elif (
                            obj_source == clause_text
                            and subject_actors
                            and first_actor_pos > 0
                            and actor == subject_actors[0]
                        ):
                            # "results management system where teachers mark
                            # attendance": evidence starts at the actor phrase.
                            source = clause_text[first_actor_pos:].strip()
                        elif inherited_current and obj_source == clause_text:
                            source = clause_text
                        emit(actor, action, obj, source)
                current_actor = (
                    None if action in INTRANSITIVE
                    else (subject_actors[-1] if subject_actors else performers[-1])
                )
                current_action = action
            else:
                objects = _find_objects(clause_text, 0, 0, [])
                # A clause without a verb is normally a coordinated continuation
                # of the previous verb ("... and upload results", "... and
                # courses and reports"). Role words there are objects of the
                # ongoing action ("Admin manages students and teachers"), not new
                # subjects. Bare role words at the start of a sentence ("Teachers
                # and students should log in") become pending subjects instead.
                if current_action and (actors or objects) and current_actor:
                    continuation = list(objects)
                    if actors and not objects:
                        continuation = [ACTOR_OBJECT.get(a, a.lower() + "s") for a in actors]
                    for obj in continuation:
                        emit(current_actor, current_action, obj, clause_text)
                elif not current_action:
                    # A clause such as "प्रशासक वापरकर्ते, कोर्स ... व्यवस्थापित
                    # करतात" names the actor and some objects before the verb
                    # arrives in a later comma-separated clause. The first role
                    # word is the subject; later role words that also match an
                    # object pattern ("वापरकर्ते" = users) are objects.
                    first_pos = actor_hits[0][0] if actor_hits else None
                    first_span = None
                    for span_start, span_end in sorted(actor_spans):
                        if span_start == first_pos:
                            first_span = (span_start, span_end)
                            break
                    exclusions = [first_span] if first_span else []
                    non_actor_objects = _find_objects(clause_text, 0, 0, exclusions)
                    if actors:
                        if all(actors[0] != existing for existing, _s in pending_actors):
                            pending_actors.append((actors[0], clause_start))
                        for actor in actors[1:]:
                            mapped_object = ACTOR_OBJECT.get(actor, actor.lower() + "s")
                            if not any(actor == o or mapped_object == o for o in non_actor_objects):
                                if all(actor != existing for existing, _s in pending_actors):
                                    pending_actors.append((actor, clause_start))
                    for obj in non_actor_objects:
                        if all(obj != existing for existing, _s in pending_objects):
                            pending_objects.append((obj, clause_start))
    return results, errors


def extract_multilingual_roles(
    raw_text: str, segments: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Role detection for non-English text (mirrors extractor.extract_roles)."""
    found: dict[str, dict[str, Any]] = {}
    for segment in segments:
        text = segment["text"]
        for name, pattern in _MULTILINGUAL_ROLE_RES:
            if name in found:
                continue
            match = pattern.search(text)
            if match:
                quote = match.group(0).strip()
                evidence = make_evidence(raw_text, segment, quote)
                if verified(evidence):
                    found[name] = {
                        "name": name,
                        "quote": quote,
                        "start": evidence["start"],
                        "end": evidence["end"],
                        "segment_id": segment["id"],
                        "evidence": evidence,
                    }
    if len(found) < 2:
        return [], []
    ordered = sorted(found.values(), key=lambda item: item["start"])
    role_requirements: list[dict[str, Any]] = []
    roles_meta: list[dict[str, Any]] = []
    for item in ordered:
        roles_meta.append(
            {"name": item["name"], "quote": item["quote"], "start": item["start"], "end": item["end"]}
        )
        req = extractor._requirement(
            "roles", f"{item['name']} role", "responsibility", item["quote"], item["evidence"], priority="should"
        )
        role_requirements.append(req)
    return role_requirements, roles_meta
