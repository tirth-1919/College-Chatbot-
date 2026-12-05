"""Language instructions and safe no-evidence replies for chatbot answers."""

import re
from typing import Dict, Set


class MultilingualConfig:
    SUPPORTED_LANGUAGES = ["en", "hi", "gu", "hinglish"]
    DEFAULT_LANGUAGE = "en"

    # Unicode ranges for script detection
    _DEVANAGARI_RE = re.compile(r'[\u0900-\u097F]')
    _GUJARATI_RE = re.compile(r'[\u0A80-\u0AFF]')

    # Common Hinglish / Hindi Romanized marker words (Latin script)
    _HINGLISH_MARKERS = frozenset({
        "kya", "hai", "hain", "mera", "meri", "mujhe", "tumhara", "aapka",
        "aapki", "kaise", "kab", "kahan", "kitna", "kitne", "kitni",
        "batao", "bata", "chahiye", "chahta", "chahti", "kaun", "kaisa",
        "nahi", "nahi", "nahin", "hoga", "hogi", "honge", "ko", "se",
        "mein", "par", "ke", "ki", "ka", "or", "aur", "lekin", "agar",
        "toh", "sirf", "sab", "kuch", "bahut", "thoda", "accha", "theek",
        "samjha", "samjhi", "bhi", "hi", "jo", "jab", "jahan", "yahan",
        "wahan", "woh", "yeh", "ye", "aap", "tum", "main", "hum",
        "college", "fees", "admission", "kitni", "kya"
    })
    _GUJARATI_LATIN_MARKERS = frozenset({
        "shu", "chhe", "che", "ketli", "ketla", "ketlu", "tamari",
        "maru", "kem", "kayi", "kevi",
    })

    LANGUAGE_NAMES = {
        "en": "English",
        "hi": "Hindi (हिन्दी)",
        "gu": "Gujarati (ગુજરાતી)",
        "hinglish": "Hinglish",
    }

    PROTECTED_ENTITIES: Set[str] = {
        "AICTE", "UGC", "NAAC", "NBA", "GTU", "NIRF", "ACPC", "GUJCET",
        "JEE", "JEE Main", "NEET", "GATE", "CAT", "B.Tech", "B.E.",
        "M.Tech", "M.E.", "BCA", "MCA", "Diploma", "Ph.D", "FRC", "MYSY",
        "TFW", "TFWS", "SC", "ST", "SEBC", "EWS", "TPO", "HOD", "IEEE",
        "CSI", "NSS", "NCC", "CGPA", "SGPA", "CPI", "SPI", ".edu", ".in",
        ".ac.in", ".pdf", "http", "https", "www", "@",
    }

    SYSTEM_LANGUAGE_INSTRUCTIONS: Dict[str, str] = {
        "en": (
            "Respond in clear, formal English. Keep official course names, technical terms, "
            "dates, amounts, and citations exactly as retrieved. Never invent institutional facts."
        ),
        "hi": (
            "सरल और स्पष्ट हिन्दी (देवनागरी लिपि) में उत्तर दें। आधिकारिक पाठ्यक्रम के नाम, "
            "तकनीकी शब्द, तारीखें, राशि और उद्धरण ज्यों के त्यों रखें। संस्थान से जुड़ी जानकारी न गढ़ें।"
        ),
        "gu": (
            "સરળ અને સ્પષ્ટ ગુજરાતીમાં જવાબ આપો. સત્તાવાર અભ્યાસક્રમનાં નામ, ટેકનિકલ શબ્દો, "
            "તારીખો, રકમ અને સંદર્ભો જેમના તેમ રાખો. સંસ્થા વિશેની માહિતી ઘડી કાઢશો નહીં."
        ),
        "hinglish": (
            "Reply in natural Hinglish using Latin script: a clear Hindi-English mix. Keep official "
            "course names, technical terms, dates, amounts, and citations exactly as retrieved. "
            "Never invent institutional facts."
        ),
    }

    FALLBACK_NO_INFO_MESSAGES: Dict[str, str] = {
        "en": (
            "I apologize, but no verified institutional record was found answering this question "
            "in the official college documents or published website. Please contact the campus "
            "admissions helpdesk for official guidance."
        ),
        "hi": (
            "आधिकारिक कॉलेज रिकॉर्ड या प्रकाशित वेबसाइट में इस प्रश्न का सत्यापित उत्तर नहीं मिला। "
            "आधिकारिक जानकारी के लिए कृपया कॉलेज हेल्पडेस्क से संपर्क करें।"
        ),
        "gu": (
            "સત્તાવાર કોલેજના રેકોર્ડ અથવા પ્રકાશિત વેબસાઇટમાં આ પ્રશ્નનો ચકાસાયેલ જવાબ મળ્યો નથી. "
            "સત્તાવાર માહિતી માટે કૃપા કરીને કોલેજ હેલ્પડેસ્કનો સંપર્ક કરો."
        ),
        "hinglish": (
            "Maaf kijiye, official college records ya published website mein is sawal ka verified jawab "
            "nahi mila. Official guidance ke liye college helpdesk se sampark karein."
        ),
    }

    @classmethod
    def get_instruction(cls, lang: str) -> str:
        return cls.SYSTEM_LANGUAGE_INSTRUCTIONS.get(lang.lower().strip(), cls.SYSTEM_LANGUAGE_INSTRUCTIONS["en"])

    @classmethod
    def get_language_instruction(cls, lang: str) -> str:
        return cls.get_instruction(lang)

    @classmethod
    def get_fallback_message(cls, lang: str) -> str:
        return cls.FALLBACK_NO_INFO_MESSAGES.get(lang.lower().strip(), cls.FALLBACK_NO_INFO_MESSAGES["en"])

    @classmethod
    def get_no_reliable_info_message(cls, lang: str) -> str:
        return cls.get_fallback_message(lang)

    @classmethod
    def is_supported(cls, lang: str) -> bool:
        return lang.lower().strip() in cls.SUPPORTED_LANGUAGES

    @classmethod
    def detect_language(cls, text: str) -> str:
        """Automatically detect language from message text.

        Detection priority:
        1. Gujarati Unicode script  → "gu"
        2. Devanagari Unicode script → "hi"
        3. Latin script with Hinglish marker words → "hinglish"
        4. Default fallback → "en"
        """
        if not text or not text.strip():
            return cls.DEFAULT_LANGUAGE

        stripped = text.strip()

        # 1. Gujarati Unicode characters (gu)
        if cls._GUJARATI_RE.search(stripped):
            return "gu"

        # 2. Devanagari Unicode characters → Hindi (hi)
        if cls._DEVANAGARI_RE.search(stripped):
            return "hi"

        # 3. Latin script — check for Hinglish marker words
        latin_words = set(re.findall(r'[a-zA-Z]+', stripped.lower()))
        gujarati_hits = latin_words & cls._GUJARATI_LATIN_MARKERS
        if gujarati_hits:
            return "gu"
        hinglish_hits = latin_words & cls._HINGLISH_MARKERS
        # Need at least 2 Hinglish markers OR any single strong marker
        # (excluding very common English words used in Hinglish too)
        strong_markers = {"kya", "hai", "hain", "nahi", "nahin", "batao", "chahiye",
                          "kaise", "kahan", "kitna", "kitne", "aapka", "aapki"}
        if hinglish_hits & strong_markers:
            return "hinglish"
        if len(hinglish_hits) >= 2:
            return "hinglish"

        # 4. Default: English
        return "en"

    @classmethod
    def auto_detect_and_normalize(cls, text: str, client_lang: str = "en") -> str:
        """Detect language from text; fall back to client_lang hint if detection yields 'en'.

        This lets a purely-English question still use the user's preferred session language,
        while Devanagari / Gujarati / Hinglish text always overrides the client hint.
        """
        detected = cls.detect_language(text)
        # Only trust the client_lang hint when our detector returns English
        # (i.e., the user may have typed their question in transliteration we missed)
        if detected == "en" and client_lang in cls.SUPPORTED_LANGUAGES:
            return client_lang
        return detected


multilingual_config = MultilingualConfig()
