"""Deterministic language / script detection for English, Hindi, Marathi and mixed input.

The detector separates three questions that matter for evidence-preserving
extraction:

* **Script** — Devanagari or Latin characters (plus other scripts for disclosure).
* **Language** — English, Hindi (``hi``), Marathi (``mr``) or code-switched
  ``mixed`` with a ``primary`` language and ``components`` list (e.g.
  ``["hi", "en"]`` or ``["hi", "mr", "en"]``).
* **Romanisation** — Hinglish / romanised Marathi is Latin-script text that
  contains romanised Hindi/Marathi function words. It is labelled ``mixed``
  with ``romanized: True`` and the ``hinglish`` tag.

Hindi vs Marathi is the hardest Devanagari ambiguity (shared script, shared
loanwords). It is resolved with *language-specific* marker words (function words
and grammatical endings) counted with substring matching; shared/neutral words
(customer, order, payment, website, modern) do not vote. The result is a
transparent rule score, not a statistical claim, and the matched markers are
returned for inspection.
"""

from __future__ import annotations

import re
from typing import Any

SCRIPTS: list[tuple[str, str, str]] = [
    ("han", "Chinese (Han)", r"[\u4e00-\u9fff]"),
    ("hiragana", "Japanese", r"[\u3040-\u30ff]"),
    ("hangul", "Korean", r"[\uac00-\ud7af]"),
    ("cyrillic", "Russian/Cyrillic", r"[\u0400-\u04ff]"),
    ("arabic", "Arabic", r"[\u0600-\u06ff]"),
    ("devanagari", "Devanagari", r"[\u0900-\u097f]"),
    ("latin", "Latin script", r"[A-Za-z]"),
]

# Hindi-specific function words and grammatical markers (Devanagari).
HINDI_MARKERS: tuple[str, ...] = (
    "है", "हैं", "होगा", "होगी", "होंगे", "करें", "करो", "कीजिए", "कीजिये", "चाहिए", "चाहिये", "नहीं",
    "हटा", "हटाओ", "हटाएं", "जोड़ें", "जोड़ो", "जोड़ना", "शामिल", "लेकिन", "लिए", "करना", "करने", "होना",
    "दें", "दो", "दिखाएं", "दिखाओ", "सकें", "सके", "उपयोगकर्ता", "उपयोगकर्ताओं", "छात्र", "छात्रों",
    "शिक्षक", "शिक्षकों", "अभिभावक", "अभिभावकों", "प्रशासक", "व्यवस्थापक", "आसान", "जल्दी", "तेज़", "तेज",
    "अच्छा", "अच्छी", "आधुनिक", "सुविधा", "प्रणाली", "रिपोर्ट", "फीस", "उपस्थिति", "पंजीकरण", "भुगतान",
    "पेमेंट", "डिलीवरी", "महीने", "महीनों", "दिन", "हफ्ते", "हफ्तों", "सप्ताह", "बजट", "लागत", "खर्च",
    "चाहते", "चाहती", "बनाएं", "बनाना", "बनाओ", "डालें", "डालो", "रखें", "रखो", "लें", "भेजें", "और",
    "के", "का", "की", "को", "में", "से", "पर",
)

# Marathi-specific function words and grammatical markers (Devanagari).
MARATHI_MARKERS: tuple[str, ...] = (
    "आहे", "आहेत", "आहे.", "करा", "करावे", "करावी", "करावा", "करणे", "करून", "पाहिजे", "हवे", "हवी", "हवा",
    "हवेत", "नको", "काढा", "काढून", "टाका", "टाकावे", "हटवा", "द्या", "घ्या", "पाठवा", "ठेवा", "बदला",
    "असावे", "असावी", "असावा", "असेल", "असतील", "आणि", "किंवा", "पण", "तसेच", "साठी", "मध्ये", "मधून",
    "च्या", "चे", "विद्यार्थी", "विद्यार्थ्यांना", "विद्यार्थ्यांनी", "विद्यार्थ्यांचे",
    "शिक्षक", "शिक्षकांनी", "शिक्षकांना", "शिक्षकांचे", "पालक", "पालकांना", "पालकांनी", "व्यवस्थापक",
    "व्यवस्थापकांना", "व्यवस्थापकांनी", "प्रशासक", "संकेतस्थळ", "प्रणाली", "प्रणालीत", "उपस्थिती",
    "नोंदणी", "नोंदवा", "नोंदवतात", "नोंदवणे", "अहवाल", "अहवालाची", "शाळा", "महाविद्यालय", "कॉलेज",
    "परीक्षा", "निकाल", "पाहतात", "पाहू", "पहा", "दाखवा", "दाखवतात", "जोडा", "जोडणे", "समाविष्ट", "लवकर",
    "जलद", "सोपे", "सोपी", "चांगले", "चांगली", "किंमत", "बजेट", "दिवस", "दिवसांत", "दिवसात", "आठवडे",
    "आठवड्यात", "महिने", "महिन्यात", "महिन्यांत", "देयक", "भरणा", "फी", "ग्राहक", "ग्राहकांना",
    "ग्राहकांनी", "वापरकर्ता", "वापरकर्ते", "खरेदी", "विक्री", "ऍप", "अॅप", "मागोवा", "ट्रॅकिंग",
    "रिव्ह्यू", "अभिप्राय", "चॅट", "बुकिंग", "वेळापत्रक", "हजेरी", "सूचना", "सूचनांची", "मराठी", "इंग्रजी",
    "तयार", "होणार", "मिळेल", "दिसेल", "राहील", "जाईल", "येईल",
)

# Words shared by Hindi and Marathi (or neutral loanwords): no vote.
SHARED_DEVANAGARI: frozenset[str] = frozenset(
    {
        "वेबसाइट", "ऑनलाइन", "ऑफलाइन", "ऑर्डर", "पेमेंट", "डिलीवरी", "आधुनिक", "सुरक्षित", "विश्वासार्ह",
        "नोटिफिकेशन", "अलर्ट", "बजट", "सिस्टम", "अॅप", "ऐप", "ऍप", "ऐप्लिकेशन", "लॉगिन", "रिव्यू",
    }
)

# Romanised Hindi (Hinglish) function words, matched on word boundaries.
ROMAN_HINDI_MARKERS: tuple[str, ...] = (
    "hai", "hain", "hoga", "hogi", "honge", "karo", "karein", "karen", "karna", "karne", "kijiye",
    "kijie", "chahiye", "chahie", "chaiye", "nahi", "nahin", "nahī", "hata", "hatao", "hataye", "hatado",
    "jodo", "jodna", "jodein", "shamil", "shamel", "liye", "liye", "lekin", "magar", "dikhao", "dikhana",
    "dikhaye", "dekhe", "dekh", "sake", "sakein", "sakte", "sakta", "sakti", "chahate", "chahte", "banao",
    "banana", "banaye", "banade", "kijiye", "kro", "krna", "karna", "dalna", "dalo", "rakho", "rakhna",
    "bhejo", "bhejna", "bhej", "mujhe", "hume", "humein", "hamara", "hamari", "mera", "meri", "apna",
    "apni", "wala", "wali", "wale", "kaise", "kya", "kyun", "kitna", "kitne", "sath", "saath", "bhi",
    "toh", "aur", "ya", "mein", "ka", "ki", "ke", "ko", "se", "abhi", "turant", "jaldi",
    "zaroorat", "jarurat", "zaruri", "zaroori", "aasan", "asan", "accha", "achha", "badhiya", "naya",
    "nayi", "naye", "sahi", "chalu", "band", "milega", "milegi", "dena", "dena", "chahiye", "padhega",
    # Common conjugated verb forms that unambiguously mark Hindi/Hinglish.
    "dekhenge", "dekhegi", "dekhega", "dekhein", "dekhna", "dekhni", "dikhega", "dikhegi",
    "karega", "karegi", "karenge", "karunga", "karungi", "karte", "karta", "karti",
    "hota", "hoti", "hote", "jayega", "jayegi", "jayenge", "denge", "dega", "degi",
    "lenge", "lega", "legi", "lena", "rakhega", "rakhenge", "banayenge", "banayega",
    "bhejenge", "bhejega", "batao", "batayein", "batana", "dijiye", "hona", "padhna", "likhna",
    "karni", "karna", "karo", "karein", "kijiye", "deni", "dena", "hogi", "hoga", "honge",
)

# Romanised Marathi markers, matched on word boundaries.
ROMAN_MARATHI_MARKERS: tuple[str, ...] = (
    "ahe", "aahe", "ahet", "pahije", "pahijet", "hava", "havi", "have", "havet", "nako", "naka", "kara",
    "karun", "karna", "karne", "karava", "karave", "karavi", "kadha", "kadhun", "taka", "takun", "hata",
    "hatva", "dakhva", "dakhvat", "pahata", "pahu", "paha", "dya", "ghya", "theva", "pathva", "badla",
    "asave", "asavi", "asava", "asel", "astil", "ani", "kinva", "tasech", "sathi", "madhe",
    "madhun", "che", "vidyarthi", "vidyarthyanna", "vidyarthyanni",
    "shikshak", "shikshakanni", "shikshakanna", "palak", "palakanna", "palakanni", "vyavasthapak",
    "sanketasthal", "pranali", "upasthiti", "nondani", "nondva", "nondvat", "ahaval", "shala",
    "mahavidyalay", "kolej", "parixa", "pariksha", "nikal", "lavkar", "jald", "sope", "sopi", "changale",
    "changli", "kimm mat", "kimmat", "deyak", "bharna", "phi", "gahak", "gahakanna", "vaparkarta",
    "kharedi", "vikri", "magova", "revu", "velapatrak", "hajeri",
    "soochna", "suchna", "tayar", "hona", "milet", "disel", "rahil", "jail", "yeil", "jasta", "kam",
)

# Latin-script tokens that commonly appear inside Hindi/Marathi messages without
# making the message "mixed" (brands, technologies, loanwords).
EMBEDDED_LATIN_ALLOWED: frozenset[str] = frozenset(
    {
        "razorpay", "stripe", "paypal", "phonepe", "paytm", "gpay", "google", "pay", "upi", "whatsapp",
        "sms", "email", "otp", "api", "sql", "excel", "pdf", "android", "ios", "app", "whatsapp", "gst",
        "pan", "aadhaar", "aadhar", "qr", "url", "seo", "crm", "erp", "gps", "chatbot", "whatsapp",
        "instagram", "facebook", "youtube", "linkedin", "razorpay", "payu", "cashfree", "instamojo",
    }
)

_ROMAN_HI_RE = re.compile(r"\b(?:" + "|".join(sorted({re.escape(w) for w in ROMAN_HINDI_MARKERS}, key=len, reverse=True)) + r")\b", re.I)
_ROMAN_MR_RE = re.compile(r"\b(?:" + "|".join(sorted({re.escape(w) for w in ROMAN_MARATHI_MARKERS}, key=len, reverse=True)) + r")\b", re.I)
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9'+-]*")


def _devanagari_scores(text: str) -> tuple[int, int, list[str], list[str]]:
    hi_hits: list[str] = []
    mr_hits: list[str] = []
    hi_score = 0
    mr_score = 0
    for marker in HINDI_MARKERS:
        if marker in SHARED_DEVANAGARI:
            continue
        if marker in text:
            hi_hits.append(marker)
            hi_score += 1 if len(marker) <= 2 else 2
    for marker in MARATHI_MARKERS:
        if marker in SHARED_DEVANAGARI:
            continue
        # Skip Hindi markers that are substrings of the Marathi marker itself.
        if marker in text:
            mr_hits.append(marker)
            mr_score += 1 if len(marker) <= 2 else 2
    return hi_score, mr_score, hi_hits, mr_hits


def _roman_scores(text: str) -> tuple[int, int, list[str], list[str]]:
    hi_hits = [m.group(0).lower() for m in _ROMAN_HI_RE.finditer(text)]
    mr_hits = [m.group(0).lower() for m in _ROMAN_MR_RE.finditer(text)]
    # Words that appear in both lists vote for neither.
    both = set(hi_hits) & set(mr_hits)
    hi_unique = [w for w in hi_hits if w not in both]
    mr_unique = [w for w in mr_hits if w not in both]
    return len(hi_unique), len(mr_unique), hi_unique, mr_unique


def detect(text: str) -> dict[str, Any]:
    raw = text or ""
    script_codes = [code for code, _name, pattern in SCRIPTS if re.search(pattern, raw)]
    scripts = [name for code, name, pattern in SCRIPTS if re.search(pattern, raw)]

    has_dev = "devanagari" in script_codes
    has_latin = "latin" in script_codes
    latin_words = [w for w in _WORD_RE.findall(raw)]
    lower_words = [w.lower() for w in latin_words]

    hi_s = mr_s = 0
    hi_hits: list[str] = []
    mr_hits: list[str] = []
    dev_lang = ""
    dev_confidence = 0.0
    if has_dev:
        hi_s, mr_s, hi_hits, mr_hits = _devanagari_scores(raw)
        total = hi_s + mr_s
        if mr_s > hi_s:
            dev_lang = "mr"
            dev_confidence = round(mr_s / total, 2) if total else 0.5
        else:
            dev_lang = "hi"
            dev_confidence = round(hi_s / total, 2) if total else 0.5

    roman_hi_s, roman_mr_s, roman_hi_hits, roman_mr_hits = _roman_scores(raw)
    roman_total = roman_hi_s + roman_mr_s
    roman_lang = ""
    if not has_dev and roman_total >= 2:
        roman_lang = "mr" if roman_mr_s > roman_hi_s else "hi"

    other_scripts = [code for code in script_codes if code not in {"latin", "devanagari"}]
    non_allowed_latin = [
        word for word in lower_words if word not in EMBEDDED_LATIN_ALLOWED and word not in {"a", "an", "the", "and", "for", "with", "to", "of", "in", "on", "is", "are"}
    ]

    code = "und"
    primary = ""
    components: list[str] = []
    labels: list[str] = []
    mixed = False
    romanized = False
    confidence = 0.0
    note = ""

    if has_dev:
        primary = dev_lang
        # Latin words that are not allowed embedded loanwords indicate code-switching.
        english_embed = [w for w in non_allowed_latin if w not in EMBEDDED_LATIN_ALLOWED]
        if english_embed or other_scripts:
            code = "mixed"
            mixed = True
            components = [dev_lang] + (["en"] if english_embed else []) + other_scripts
            labels = ["code-switched"]
            confidence = round(min(0.99, 0.5 + dev_confidence * 0.4), 2)
            note = "Devanagari and Latin-script words are mixed; extraction scans both rule sets and keeps original offsets."
        else:
            code = dev_lang
            components = [dev_lang]
            confidence = dev_confidence
            note = "Hindi/Marathi is resolved from language-specific function words; shared loanwords do not vote."
    elif roman_lang:
        primary = roman_lang
        romanized = True
        english_words = [w for w in lower_words if w not in EMBEDDED_LATIN_ALLOWED]
        # Exclude tokens that are themselves romanised markers.
        marker_words = set(roman_hi_hits) | set(roman_mr_hits)
        english_words = [w for w in english_words if w not in marker_words]
        if english_words:
            code = "mixed"
            mixed = True
            components = [roman_lang, "en"]
            labels = ["hinglish"] if roman_lang == "hi" else ["marathi-roman", "code-switched"]
            confidence = 0.7
            note = "Romanised Hindi/Marathi mixed with English (Hinglish) detected; deterministic rules support it and offsets stay on the original text."
        else:
            code = roman_lang
            components = [roman_lang]
            labels = ["romanized"]
            confidence = 0.7
            note = "Romanised Hindi/Marathi detected without Devanagari script."
    elif has_latin:
        code = "en"
        primary = "en"
        components = ["en"]
        confidence = 0.95
    elif other_scripts:
        code = other_scripts[0]
        primary = other_scripts[0]
        components = list(other_scripts)
        confidence = 0.6
    if (other_scripts and code in {"mixed", "en"}) or (other_scripts and not has_dev and not has_latin):
        # e.g. Han + Latin: keep the "mixed" label but mark unsupported below.
        if not has_dev and not roman_lang and has_latin:
            code = "mixed"
            primary = "en"
            components = ["en"] + other_scripts
            mixed = True
            labels = ["code-switched"]

    supported_components = {"en", "hi", "mr"}
    supported = code in {"en", "hi", "mr"} or (code == "mixed" and all(c in supported_components for c in components))
    if not supported and not note:
        note = "Deterministic extraction rules do not cover this language combination. The request uses the generic path; an LLM with multilingual capability is recommended."
    if code == "en" and not note:
        note = "English text: Round 2 deterministic rules apply."

    return {
        "code": code,
        "primary": primary or code,
        "scripts": scripts,
        "script_codes": script_codes,
        "mixed_language": mixed,
        "code_switched": mixed,
        "romanized": romanized,
        "labels": labels,
        "components": components,
        "confidence": confidence,
        "markers": {
            "hindi": hi_hits[:12],
            "marathi": mr_hits[:12],
            "roman_hindi": roman_hi_hits[:12],
            "roman_marathi": roman_mr_hits[:12],
        },
        "deterministic_rules_supported": supported,
        "rules_supported_for": ["en", "hi", "mr", "mixed"],
        "note": note,
    }
