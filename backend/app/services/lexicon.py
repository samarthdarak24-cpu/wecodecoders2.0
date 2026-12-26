"""Multilingual canonical lexicon (English / Hindi / Marathi / romanised Hinglish).

The analyser never translates the client's text before computing offsets. Quotes
remain exact slices of the original message. This module only provides a
*canonical English reading* of non-English words so that:

* domain profiles (written with English signals) can detect Hindi/Marathi domains,
* the scope-change diff can align a Hindi reply with an English approved baseline,
* statements can be shown in English while the original quote stays verbatim.

``canonicalize`` leaves English text untouched (apart from number normalisation
and lower-casing), so Round 2 English behaviour is unchanged.
"""

from __future__ import annotations

import re

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# Each entry: canonical English word/phrase -> regex alternatives (matched
# case-insensitively; Devanagari alternatives are matched as substrings so
# inflected forms such as "ऑर्डरचा" or "शिक्षकांनी" still resolve).
_ENTRIES: list[tuple[str, tuple[str, ...]]] = [
    # --- project types / domains -------------------------------------------
    ("ecommerce website", (
        r"ई-?कॉमर्स\s*(?:वेबसाइट|वेबसाईट|साइट|दुकान|स्टोर|स्टोअर|व्यवसाय)?", r"ई-?कॉमर्स", r"ई-?कॉमर्स",
        r"ऑनलाइन\s*(?:स्टोर|स्टोअर|शॉप|शॉपिंग|दुकान|खरीदारी|खरेदी)",
        r"\be-?commerce(?:\s+(?:website|site|store|platform|application|app))?\b",
        r"\bonline\s+(?:store|shop|shopping|dukan|shopping\s+website)\b", r"\bshopping\s+website\b",
    )),
    ("website", (r"वेबसाइट", r"वेबसाईट", r"संकेतस्थळ", r"वेब\s*(?:एप्लिकेशन|अॅप|ऍप)", r"\bwebsite\b", r"\bweb\s*app(?:lication)?\b")),
    ("mobile app", (r"मोबाइल\s*(?:ऐप|ऍप|अॅप|एप्लिकेशन|ऍप्लिकेशन)", r"मोबाईल\s*(?:ऐप|अॅप)", r"अँड्रॉइड\s*(?:ऐप|अॅप)", r"\bmobile\s+app(?:lication)?\b", r"\bandroid\s+app\b", r"\bios\s+app\b")),
    ("food delivery", (r"फूड\s*(?:डिलीवरी|डिलिव्हरी|डिलेव्हरी)", r"खाना\s*(?:डिलीवरी|डिलिव्हरी|पोहोच)", r"रेस्टोरेंट", r"रेस्टॉरंट", r"\bfood\s+delivery\b", r"\brestaurants?\b")),
    ("hospital", (r"अस्पताल", r"रुग्णालय", r"क्लिनिक", r"दवाखाना", r"डॉक्टर(?:ों|ांची|ांच्या)?", r"\bhospitals?\b", r"\bclinics?\b", r"\bdoctors?\b")),
    ("real estate", (r"रियल\s*एस्टेट", r"रिअल\s*एस्टेट", r"प्रॉपर्टी(?:ज|ची|चे)?", r"मालमत्ता", r"संपत्ति", r"प्रॉपर्टीज", r"\breal\s+estate\b", r"\bproperty\b", r"\bproperties\b")),
    ("mobile banking", (r"मोबाइल\s*(?:बैंकिंग|बँकिंग)", r"बैंकिंग\s*(?:ऐप|अॅप|ऍप)", r"बँकिंग\s*(?:अॅप|ऍप)", r"\bmobile\s+banking\b", r"\bbanking\s+app(?:lication)?\b")),
    ("college management", (r"कॉलेज\s*(?:मैनेजमेंट|व्यवस्थापन|प्रबंधन)", r"महाविद्यालय\s*(?:व्यवस्थापन|व्यवस्थापन\s*प्रणाली)", r"विद्यालय\s*(?:प्रबंधन|व्यवस्थापन)", r"\bcollege\s+management\b", r"\bschool\s+management\b")),
    ("learning management", (r"लर्निंग\s*मैनेजमेंट", r"शिक्षण\s*(?:प्रणाली|व्यवस्थापन|व्यवस्थापन\s*प्रणाली)", r"शिक्षण\s*पोर्टल", r"\blearning\s+management\b", r"\blms\b")),
    ("ecommerce", (r"\be-?commerce\b", r"\bonline\s+shopping\b", r"ऑनलाइन\s*(?:शॉपिंग|खरीदारी|खरेदी)")),
    # --- e-commerce capabilities -------------------------------------------
    ("product listings", (
        r"प्रोडक्ट\s*(?:लिस्टिंग|लिस्ट|सूची|कैटलॉग|पेज)", r"प्रोडक्ट्स?\s*(?:की|की\s*लिस्ट|की\s*सूची|की\s*लिस्टिंग)",
        r"उत्पाद\s*(?:सूची|लिस्टिंग|लिस्ट|कैटलॉग|पृष्ठ)", r"उत्पादांची\s*यादी", r"उत्पाद\s*यादी", r"प्रॉडक्ट\s*(?:लिस्टिंग|यादी|सूची)",
        r"\bproduct\s*(?:listings?|list|catalog(?:ue)?|pages?)\b", r"\bproducts?\s+ki\s+(?:list|suchi)\b",
    )),
    ("shopping cart", (r"शॉपिंग\s*कार्ट", r"कार्ट", r"बास्केट", r"\bshopping\s+cart\b", r"\badd\s+to\s+cart\b", r"\bcart\b", r"\bbasket\b")),
    ("guest checkout", (r"गेस्ट\s*(?:चेकआउट|चेक\s*आउट)", r"\bguest\s+check\s?out\b")),
    ("payment provider", (r"पेमेंट\s*(?:प्रोवाइडर|प्रदाता|प्रोव्हायडर|गेटवे)", r"भुगतान\s*(?:प्रदाता|प्रोवाइडर|गेटवे)", r"पेमेंट\s*गेटवे", r"\bpayment\s+(?:provider|gateway|service\s+provider)\b")),
    ("online payments", (r"ऑनलाइन\s*(?:पेमेंट्स?|पेमेंट|भुगतान)", r"पेमेंट्स?", r"पेमेंट", r"भुगतान", r"\bpayments?\b", r"\bpay\s+online\b", r"\bpayment\s+gateway\b", r"\bbhugtan\b")),
    ("razorpay", (r"रेज़रपे", r"रेझरपे", r"रेजरपे", r"\brazorpay\b")),
    ("stripe", (r"स्ट्राइप", r"\bstripe\b")),
    ("paypal", (r"पेपैल", r"पेपाल", r"\bpaypal\b")),
    ("phonepe", (r"फोनपे", r"\bphonepe\b")),
    ("paytm", (r"पेटीएम", r"\bpaytm\b")),
    ("order tracking", (
        r"ऑर्डर\s*(?:ट्रैकिंग|ट्रॅकिंग|ट्रैक|ट्रॅक)", r"ऑर्डरचा\s*मागोवा", r"ऑर्डरचे\s*मागोवा", r"ऑर्डर\s*ट्रॅकिंग",
        r"\border\s+tracking\b", r"\btrack(?:ing)?\s+(?:the\s+|their\s+|your\s+)?orders?\b", r"\border\s+track\b",
    )),
    ("order management", (r"ऑर्डर\s*(?:मैनेजमेंट|व्यवस्थापन|हिस्ट्री|इतिहास)", r"\border\s+(?:management|history)\b")),
    ("customer login", (
        r"कस्टमर\s*(?:लॉगिन|लॉगइन|लॉग-इन)", r"ग्राहक\s*(?:लॉगिन|लॉगइन|लॉग-इन)", r"वापरकर्ता\s*(?:लॉगिन|लॉगइन)", r"वापरकर्ते\s*(?:लॉगिन|लॉगइन)",
        r"यूजर\s*(?:लॉगिन|लॉगइन)", r"यूज़र\s*(?:लॉगिन|लॉगइन)", r"लॉगिन", r"लॉगइन", r"लॉग-इन", r"लॉग\s*इन",
        r"\bcustomer\s+log\s?in\b", r"\buser\s+log\s?in\b", r"\blog\s?in\b", r"\blogin\b", r"\bsign\s?in\b",
    )),
    ("checkout", (r"चेकआउट", r"चेक\s*आउट", r"खरीदारी\s*(?:पूरी|पूर्ण)", r"\bcheck\s?out\b", r"\bcheckout\b", r"\bguest\s+checkout\b")),

    ("customer registration", (
        r"कस्टमर\s*(?:रजिस्ट्रेशन|पंजीकरण|साइनअप|साइन\s*अप)", r"ग्राहक\s*(?:पंजीकरण|नोंदणी|रजिस्ट्रेशन)", r"यूजर\s*(?:रजिस्ट्रेशन|पंजीकरण)", r"यूज़र\s*(?:रजिस्ट्रेशन|पंजीकरण)",
        r"वापरकर्ता\s*(?:नोंदणी|रजिस्ट्रेशन)", r"रजिस्ट्रेशन", r"पंजीकरण", r"नोंदणी", r"साइन\s*अप", r"रजिस्टर\s*(?:करें|करा|करो)?", r"नोंदणी\s*करा",
        r"\bcustomer\s+(?:registration|accounts?|sign\s?up)\b", r"\buser\s+(?:registration|accounts?)\b", r"\bregistration\b", r"\bsign\s?up\b", r"\bregister\b",
    )),
    ("contact page", (r"संपर्क\s*(?:पेज|पृष्ठ|फॉर्म|फॉर्म|स्वरूप|पान)?", r"संपर्क\s*करा", r"\bcontact\s+(?:us\s+)?(?:page|form|section)\b", r"\bcontact\s+us\b", r"\bcontact\b")),
    ("about page", (r"हमारे\s*बारे\s*में", r"हमारे\s*बारे", r"आमच्याबद्दल", r"आमच्या\s*बद्दल", r"\babout\s+(?:us\s+)?(?:page|section)\b", r"\babout\s+us\b")),
    ("customer review", (
        r"कस्टमर\s*(?:रिव्यू|रिव्ह्यू|समीक्षा|फीडबैक|फीडबॅक|रिव्यूज|रिव्ह्यूज)", r"ग्राहक\s*(?:समीक्षा|रिव्यू|रिव्ह्यू|अभिप्राय)", r"ग्राहक\s*अभिप्राय",
        r"प्रोडक्ट\s*(?:रिव्यू|रिव्ह्यू|समीक्षा)", r"प्रॉडक्ट\s*(?:रिव्ह्यू|समीक्षा)", r"उत्पाद\s*(?:समीक्षा|रिव्ह्यू)", r"रिव्यूज?", r"रिव्ह्यूज?", r"समीक्षा", r"अभिप्राय", r"रेटिंग",
        r"\bcustomer\s+reviews?\b", r"\bproduct\s+reviews?\b", r"\breview\s+(?:page|section|system|feature)\b", r"\breviews?\b", r"\bguest\s+reviews?\b", r"\bratings?\b",
    )),
    ("wishlist", (r"विशलिस्ट", r"विश\s*लिस्ट", r"पसंदीदा\s*(?:उत्पाद|वस्तु|लिस्ट)?", r"आवडते\s*(?:उत्पाद|उत्पादन)?", r"\bwish\s?list\b")),
    ("blog", (r"ब्लॉग", r"\bblog\b")),
    ("product search", (r"प्रोडक्ट\s*(?:खोज|सर्च|शोध)", r"उत्पाद\s*(?:खोज|शोध|सर्च)", r"\bproduct\s+search\b")),
    ("search", (r"खोज", r"सर्च", r"शोध", r"फ़िल्टर", r"फिल्टर", r"फिल्टर्स", r"\bsearch\b", r"\bfilters?\b")),
    ("home page", (r"होम\s*पेज", r"मुख्य\s*(?:पृष्ठ|पान)", r"\bhome\s?page\b")),
    ("admin panel", (r"एडमिन\s*(?:पैनल|पॅनेल|डैशबोर्ड|डॅशबोर्ड)", r"अॅडमिन\s*(?:पॅनेल|डॅशबोर्ड)", r"प्रशासन\s*(?:पैनल|डैशबोर्ड)", r"व्यवस्थापक\s*(?:पॅनेल|पैनल|डॅशबोर्ड|डैशबोर्ड)", r"प्रशासक\s*(?:डैशबोर्ड|पैनल)", r"\badmin\s+(?:panel|dashboard|portal)\b")),
    ("notifications", (r"नोटिफिकेशन", r"नोटिफिकेशन्स", r"अधिसूचना", r"सूचनाएं", r"सूचनांच", r"सूचना", r"अलर्ट", r"\bnotifications?\b", r"\balerts?\b")),
    ("reports", (r"रिपोर्ट्स", r"रिपोर्ट", r"अहवाल", r"विश्लेषण", r"\breports?\b", r"\banalytics\b", r"\breporting\b")),
    ("attendance", (r"उपस्थिति", r"उपस्थिती", r"हजेरी", r"हजरी", r"\battendance\b", r"\bhajeri\b")),
    ("results", (r"परीक्षा\s*(?:परिणाम|निकाल)", r"परीक्षेचा\s*निकाल", r"परीक्षेचे\s*निकाल", r"परिणाम", r"निकाल", r"रिजल्ट", r"\bexam\s+results?\b", r"\bresults?\b")),
    ("fees payment", (r"फीस\s*(?:भुगतान|भरणा|भरा|जमा)", r"शुल्क\s*(?:भुगतान|भरणा|जमा)", r"फी\s*(?:भरणा|भरा|जमा)", r"\bfee\s*payments?\b", r"\bpay\s+fees?\b")),
    ("fees", (r"ट्यूशन\s*फीस", r"फीस\s*(?:भुगतान|भरणा|जमा)?", r"शुल्क\s*(?:भुगतान|भरणा|जमा)?", r"फी\s*(?:भरणा|भरा|जमा)?", r"फीस", r"शुल्क", r"फी", r"\bfees?\b", r"\bfee\s+payments?\b", r"\btuition\b")),
    ("timetable", (r"समय\s*सारणी", r"टाइमटेबल", r"वेळापत्रक", r"वेळ\s*सारणी", r"\btime\s?table\b")),
    ("video uploads", (r"वीडियो\s*(?:अपलोड|अपलोडिंग|शेअर)?", r"व्हिडिओ\s*(?:अपलोड|अपलोडिंग)?", r"लेक्चर\s*(?:वीडियो|व्हिडिओ)", r"\bvideo\s+uploads?\b", r"\bupload\s+(?:lecture\s+)?videos?\b", r"\blecture\s+videos?\b")),
    ("study material", (r"अध्ययन\s*सामग्री", r"अभ्यास\s*साहित्य", r"स्टडी\s*मटेरियल", r"नोट्स", r"\blearning\s+documents?\b", r"\bstudy\s+material\b", r"\bpdf\s+notes?\b", r"\bnotes\b")),
    ("file uploads", (r"फाइल\s*(?:अपलोड|अपलोडिंग)?", r"फ़ाइल\s*(?:अपलोड|अपलोडिंग)?", r"फाईल\s*(?:अपलोड|अपलोडिंग)?", r"अपलोड", r"अपलोडिंग", r"\bfile\s+uploads?\b", r"\bupload\s+files?\b", r"\bupload\b")),
    ("booking", (r"बुकिंग", r"अपॉइंटमेंट", r"अपॉईंटमेंट", r"आरक्षण", r"\bbookings?\b", r"\bappointments?\b", r"\breservations?\b")),
    ("dark mode", (r"डार्क\s*मोड", r"गडद\s*मोड", r"\bdark\s+mode\b")),
    ("offline mode", (r"ऑफलाइन\s*(?:मोड|सपोर्ट)?", r"ऑफलाइन", r"\boffline(?:\s+mode)?\b")),
    ("multi-language", (r"मल्टी\s*(?:लैंग्वेज|भाषा)", r"बहुभाषी", r"अनेक\s*भाषा", r"मराठी\s*(?:आणि|व)\s*हिंदी", r"हिंदी\s*(?:और|व)\s*मराठी", r"हिंदी\s*(?:और|व)\s*अंग्रेजी", r"मराठी\s*(?:आणि|व)\s*इंग्रजी", r"\bmulti[- ]?languages?\b", r"\bmultiple\s+languages?\b")),
    # --- actions / answers --------------------------------------------------
    ("launch", (r"लॉन्च", r"लॉन्चिंग", r"शुभारंभ", r"लाँच", r"\blaunch\b")),
    ("delivery", (r"डिलीवरी", r"डिलिव्हरी", r"डिलेव्हरी", r"\bdelivery\b")),
    ("days", (r"दिवसांत", r"दिवसात", r"दिवस", r"दिनों", r"दिन", r"\bdays?\b", r"\bdin\b")),
    ("weeks", (r"आठवड्यांत", r"आठवड्यात", r"आठवडे", r"आठवड्या", r"सप्ताह", r"हफ्तों", r"हफ्ते", r"\bweeks?\b", r"\bhafte\b", r"\bsaptah\b")),
    ("months", (r"महिन्यांत", r"महिन्यात", r"महिन्या", r"महिने", r"महिना", r"महिनों", r"महीने", r"महीना", r"\bmonths?\b", r"\bmahine\b", r"\bmahina\b")),
    ("pages", (r"पृष्ठे", r"पृष्ठ", r"पाने", r"पेज", r"\bpages?\b")),
    ("budget", (r"बजेट", r"बजट", r"लागत", r"खर्च", r"किंमत", r"\bbudget\b")),
    ("june", (r"जून", r"\bjune\b")),
    ("july", (r"जुलै", r"जुलाई", r"\bjuly\b")),
    ("august", (r"ऑगस्ट", r"अगस्त", r"\baugust\b")),
    ("september", (r"सप्टेंबर", r"सितंबर", r"\bseptember\b")),
    ("march", (r"मार्च", r"\bmarch\b")),
    ("april", (r"एप्रिल", r"अप्रैल", r"\bapril\b")),
    ("december", (r"डिसेंबर", r"दिसंबर", r"\bdecember\b")),
    # --- roles ---------------------------------------------------------------
    ("teacher", (r"शिक्षकांनी", r"शिक्षकांना", r"शिक्षकांचे", r"शिक्षक", r"शिक्षिका", r"टीचर", r"अध्यापक", r"\bteachers?\b", r"\bfaculty\b")),
    ("student", (r"विद्यार्थ्यांनी", r"विद्यार्थ्यांना", r"विद्यार्थी", r"छात्रों", r"छात्राएं", r"छात्र", r"स्टूडेंट्स", r"स्टूडेंट", r"\bstudents?\b", r"\bpupils?\b")),
    ("admin", (r"एडमिन", r"अॅडमिन", r"एडमिनिस्ट्रेटर", r"प्रशासक", r"व्यवस्थापकांनी", r"व्यवस्थापकाने", r"व्यवस्थापक", r"\badmins?\b", r"\badministrators?\b")),
    ("parent", (r"अभिभावकों", r"अभिभावक", r"पालकांना", r"पालकांनी", r"पालक", r"\bparents?\b", r"\bguardians?\b")),
    ("customer", (r"ग्राहकांना", r"ग्राहकांनी", r"ग्राहक", r"कस्टमर्स", r"कस्टमर", r"\bcustomers?\b", r"\bshoppers?\b", r"\bbuyers?\b")),
    ("user", (r"उपयोगकर्ताओं", r"उपयोगकर्ता", r"वापरकर्ते", r"वापरकर्ता", r"यूजर्स", r"यूज़र", r"यूजर", r"\busers?\b")),
]

_COMBINED = re.compile(
    "|".join(
        f"(?P<g{index}>{'|'.join(f'(?:{alt})' for alt in alternatives)})"
        for index, (_canonical, alternatives) in enumerate(_ENTRIES)
    ),
    re.IGNORECASE,
)
_GROUP_TO_CANONICAL = {f"g{index}": canonical for index, (canonical, _alts) in enumerate(_ENTRIES)}


def normalize_digits(text: str) -> str:
    """Convert Devanagari digits to ASCII without changing string length."""
    return (text or "").translate(_DEVANAGARI_DIGITS)


def canonicalize(text: str) -> str:
    """Return the canonical English reading of *text* (single pass, non-overlapping).

    Most specific entries are listed first and a single alternation scan is used,
    so a matched phrase is never re-translated by a later, shorter entry.
    """
    if not text:
        return ""
    value = normalize_digits(text)

    def _replace(match: re.Match[str]) -> str:
        found = match.group(0)
        # English (ASCII) text is left untouched so Round 2 behaviour and
        # concepts such as "customer accounts" are not rewritten by synonyms.
        # Only Devanagari / other non-ASCII terms are mapped to a canonical
        # English reading.
        if found.isascii():
            return found
        return " " + _GROUP_TO_CANONICAL.get(match.lastgroup or "", found) + " "

    return re.sub(r"\s+", " ", _COMBINED.sub(_replace, value)).strip()


# Words ignored when comparing requirements for the scope-change diff.
STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "the", "is", "are", "am", "be", "been", "being", "to", "of", "and", "or", "in", "on",
        "for", "with", "this", "that", "these", "those", "it", "its", "as", "at", "by", "from", "has",
        "have", "had", "should", "must", "will", "would", "can", "could", "may", "might", "need", "needs",
        "needed", "want", "wants", "wanted", "we", "i", "our", "my", "me", "us", "you", "your", "they",
        "their", "them", "please", "also", "new", "add", "added", "adding", "include", "includes",
        "including", "provide", "provides", "provided", "support", "supports", "supported", "feature",
        "features", "functionality", "option", "options", "system", "application", "app", "website",
        "web", "platform", "solution", "allow", "allows", "allowed", "able", "make", "makes", "making",
        "use", "using", "used", "get", "gets", "like", "want", "there", "here", "into", "than", "then",
        "so", "such", "very", "more", "most", "some", "any", "all", "each", "every", "other", "only",
        "just", "now", "still", "already", "do", "does", "did", "not", "no", "yes", "if", "when", "whenever",
        "once", "within", "about", "around", "under", "over", "after", "before", "during", "per", "via",
        "etc", "ok", "okay", "hi", "hello", "dear", "sir", "madam", "thanks", "thank", "karo", "karein",
        "karna", "karna", "kijiye", "karna", "hai", "hain", "hoga", "hogi", "honge", "ke", "ki", "ka",
        "ko", "se", "mein", "me", "aur", "ya", "bhi", "hi", "toh", "to", "na", "nahi", "mat", "liye",
        "karen", "kar", "karu", "kara", "karun", "ahe", "aahe", "ahet", "ani", "va", "la", "na", "chi",
        "che", "cha", "madhe", "sathi", "pan", "tar", "upay", "yojana",
    }
)

# Generic words that do not count as a *value* when deciding whether a reply
# actually answered an open decision.
GENERIC_VALUE_WORDS: frozenset[str] = frozenset(
    {
        "online", "offline", "new", "add", "added", "need", "needed", "please", "change", "update",
        "feature", "support", "system", "service", "website", "web", "app", "application", "platform",
        "page", "pages", "section", "basic", "simple", "normal", "standard", "option", "options",
        "available", "possible", "required", "good", "better", "best", "more", "some", "all", "any",
    }
)


def tokens(text: str) -> list[str]:
    """Canonical English tokens for matching (Devanagari/romanised mapped first)."""
    canonical = canonicalize(text).lower()
    raw = re.findall(r"[a-z0-9]+", canonical)
    result: list[str] = []
    for word in raw:
        stem = _stem(word)
        if stem and stem not in STOPWORDS and len(stem) > 1:
            result.append(stem)
    return result


def _stem(word: str) -> str:
    if word.isdigit():
        return word
    for suffix, replacement in (
        ("ies", "y"),
        ("ing", ""),
        ("ed", ""),
        ("es", ""),
        ("s", ""),
    ):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            if suffix == "s" and word.endswith("ss"):
                continue
            if suffix == "es" and not word.endswith(("ses", "xes", "zes", "ches", "shes")):
                continue
            return word[: -len(suffix)] + replacement
    return word


def token_set(text: str) -> set[str]:
    return set(tokens(text))


def canonical_topic(text: str) -> str:
    """Canonical English phrase (space separated) for display in fallbacks."""
    return " ".join(tokens(text))


def raw_script_flags(text: str) -> dict[str, bool]:
    return {
        "devanagari": bool(re.search(r"[\u0900-\u097F]", text or "")),
        "latin": bool(re.search(r"[A-Za-z]", text or "")),
    }
