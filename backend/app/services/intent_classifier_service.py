"""Deterministic multilingual classifier for student inquiry analytics."""

import re
import unicodedata
from typing import Dict, Tuple


class IntentClassifierService:
    """Classifies English, Hindi, Gujarati, and Hinglish college questions."""

    INTENT_CATEGORIES = (
        "ADMISSION",
        "FEES",
        "FACILITIES",
        "ACADEMICS",
        "SCHOLARSHIPS",
        "PLACEMENTS",
        "DEADLINES",
        "HOSTEL",
        "EXAM",
        "OTHER",
    )

    _TERMS: Dict[str, Tuple[Tuple[str, float], ...]] = {
        "ADMISSION": (
            ("admission process", 2.0), ("admission form", 2.0),
            ("eligibility", 1.5), ("admission", 1.0), ("admissions", 1.0),
            ("apply", 1.0), ("application", 1.0), ("acpc", 1.5),
            ("प्रवेश", 1.0), ("दाखिला", 1.0), ("એડમિશન", 1.0),
            ("પ્રવેશ", 1.0), ("દાખલો", 1.0),
        ),
        "FEES": (
            ("hostel fees", 2.5), ("tuition fee", 2.0), ("fee structure", 2.0),
            ("fees", 1.0), ("fee", 1.0), ("tuition", 1.0), ("cost", 1.0),
            ("ફી", 1.0), ("શુલ્ક", 1.0), ("फीस", 1.0), ("शुल्क", 1.0),
        ),
        "FACILITIES": (
            ("facilities", 1.5), ("facility", 1.5), ("campus", 1.0),
            ("library", 1.0), ("canteen", 1.0), ("laboratory", 1.0),
            ("wifi", 1.0), ("transport", 1.0), ("સુવિધાઓ", 1.0),
            ("સુવિધા", 1.0), ("सुविधाएं", 1.0), ("सुविधा", 1.0),
        ),
        "ACADEMICS": (
            ("academic calendar", 2.0), ("course", 1.0), ("courses", 1.0),
            ("syllabus", 1.5), ("curriculum", 1.5), ("subject", 1.0),
            ("semester", 1.0), ("program", 1.0), ("અભ્યાસક્રમ", 1.5),
            ("પાઠ્યક્રમ", 1.5), ("अभ्यासक्रम", 1.5), ("पाठ्यक्रम", 1.5),
        ),
        "SCHOLARSHIPS": (
            ("scholarship", 2.0), ("scholarships", 2.0), ("financial aid", 2.0),
            ("mysy", 1.5), ("tfw", 1.5), ("છાત્રવૃત્તિ", 1.5),
            ("શિષ્યવૃત્તિ", 1.5), ("छात्रवृत्ति", 1.5), ("स्कॉलरशिप", 1.5),
        ),
        "PLACEMENTS": (
            ("placement", 2.0), ("placements", 2.0), ("internship", 1.5),
            ("recruiter", 1.0), ("job", 1.0), ("career fair", 1.5),
            ("પ્લેસમેન્ટ", 1.5), ("નોકરી", 1.0), ("प्लेसमेंट", 1.5),
            ("नौकरी", 1.0),
        ),
        "DEADLINES": (
            ("admission deadline", 3.0), ("application deadline", 3.0),
            ("last date", 2.5), ("due date", 2.0), ("deadline", 2.0),
            ("when to apply", 2.0), ("ક્યારે સુધી", 2.0), ("છેલ્લી તારીખ", 2.5),
            ("अंतिम तिथि", 2.5), ("आखिरी तारीख", 2.5), ("कब तक", 1.5),
        ),
        "HOSTEL": (
            ("hostel", 1.5), ("dormitory", 1.5), ("accommodation", 1.0),
            ("mess", 1.0), ("હોસ્ટેલ", 1.5), ("છાત્રાલય", 1.5),
            ("छात्रावास", 1.5), ("हॉस्टल", 1.5),
        ),
        "EXAM": (
            ("examination", 1.5), ("exam", 1.5), ("hall ticket", 2.0),
            ("exam timetable", 2.0), ("exam schedule", 2.0),
            ("પરીક્ષા", 1.5), ("ટાઈમટેબલ", 1.5), ("પરીક્ષાનું", 1.5),
            ("परीक्षा", 1.5), ("हॉल टिकट", 2.0), ("परीक्षा समय-सारणी", 2.0),
        ),
    }

    @staticmethod
    def _normalize(text: str) -> str:
        normalized = unicodedata.normalize("NFKC", text).casefold()
        normalized = re.sub(r"[^\w\s]+", " ", normalized, flags=re.UNICODE)
        return re.sub(r"\s+", " ", normalized).strip()

    @classmethod
    def classify(cls, question: str) -> str:
        """Return the strongest matching intent, or OTHER when signals are weak."""
        normalized = cls._normalize(question)
        scores = {category: 0.0 for category in cls.INTENT_CATEGORIES}

        for category, terms in cls._TERMS.items():
            for term, weight in terms:
                normalized_term = cls._normalize(term)
                if any("\u0900" <= char <= "\u097f" or "\u0a80" <= char <= "\u0aff" for char in normalized_term):
                    matched = normalized_term in normalized
                else:
                    matched = re.search(
                        rf"(?<!\w){re.escape(normalized_term)}(?!\w)",
                        normalized,
                        flags=re.UNICODE,
                    ) is not None
                if matched:
                    scores[category] += weight

        best_category = max(cls.INTENT_CATEGORIES[:-1], key=scores.__getitem__)
        return best_category if scores[best_category] >= 1.0 else "OTHER"


intent_classifier_service = IntentClassifierService()
