"""Shared college-question intent and multilingual retrieval helpers."""

import re
from typing import Set


_TOKEN_RE = re.compile(r"[\w\u0900-\u097f\u0a80-\u0aff]+", re.UNICODE)
_IMAGE_TERMS = {
    "photo", "photos", "photograph", "photographs", "picture", "pictures",
    "image", "images", "visual", "visuals", "gallery", "galleries",
    "ફોટો", "ફોટા", "तस्वीर", "तस्वीरें", "फोटो", "चित्र",
}
_FEE_TERMS = {
    "fee", "fees", "tuition", "cost", "charges", "शुल्क", "फीस", "ફી", "ફીસ",
    "ketli", "ketla", "ketlu",
}
_ADMISSION_TERMS = {
    "admission", "admissions", "प्रवेश", "दाखिला", "एडमिशन", "પ્રવેશ", "દાખલ",
}
_SCHOLARSHIP_TERMS = {
    "scholarship", "scholarships", "छात्रवृत्ति", "वृत्ति", "શિષ્યવૃત્તિ",
}
_CONTACT_TERMS = {
    "phone", "telephone", "mobile", "number", "email", "e-mail", "address",
    "website", "web", "contact", "helpline", "पता", "फोन", "मोबाइल", "ईमेल",
    "वेबसाइट", "संपर्क", "સરનામું", "ફોન", "મોબાઇલ", "ઈમેલ", "વેબસાઇટ",
    "સંપર્ક",
}
_COURSE_TERMS = {
    "course", "courses", "program", "programs", "branch", "branches", "degree",
    "degrees", "diploma", "कोर्स", "पाठ्यक्रम", "અભ્યાસક્રમ", "કોર્સ",
}
_LIST_TERMS = {
    "list", "all", "offered", "offer", "available", "provide", "provides",
    "show", "which", "કયા", "કઈ", "કયા", "कौन", "कौनसे", "कौनसा", "सूची",
}
_ADMISSION_DOCUMENT_TERMS = {
    "document", "documents", "paperwork", "certificate", "certificates",
    "दस्तावेज", "दस्तावेज़", "પ્રમાણપત્ર", "દસ્તાવેજ",
}
_ADMISSION_ELIGIBILITY_TERMS = {
    "eligibility", "eligible", "qualification", "qualifications", "योग्यता",
    "पात्रता", "લાયકાત", "પાત્ર",
}
_ADMISSION_DATE_TERMS = {
    "date", "dates", "deadline", "deadlines", "when", "कब", "तारीख", "अंतिम",
    "તારીખ", "છેલ્લી",
}
_FACILITY_TERMS = {
    "hostel", "hostels", "library", "libraries", "facility", "facilities",
    "laboratory", "laboratories", "lab", "labs", "canteen", "canteens",
    "auditorium", "auditoriums", "campus", "sports", "હોસ્ટેલ", "પુસ્તકાલય",
    "છાત્રાલય", "લાઇબ્રેરી", "छात्रावास", "पुस्तकालय", "सुविधा", "सुविधाएं",
}
_GENERIC_FACILITY_TERMS = {
    "facility", "facilities", "सुविधा", "सुविधाएं", "સુવિધા",
}

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "do", "does",
    "for", "from", "how", "i", "in", "is", "it", "me", "my", "of", "on", "or",
    "please", "tell", "the", "this", "to", "what", "when", "where", "which",
    "who", "why", "with", "you", "your", "ni", "chhe", "che", "shu", "ketli",
    "ketla", "ketlu", "में", "की", "का", "के", "है", "क्या", "कैसे", "कितनी",
    "कितना", "માં", "ની", "નું", "છે", "શું", "કેટલી", "કેટલા",
    "college", "institution", "institute", "university", "campus", "ait", "rcti",
}


def tokenize(text: str) -> Set[str]:
    return {match.group(0).casefold() for match in _TOKEN_RE.finditer(text or "")}


def specific_facility_terms(text: str) -> Set[str]:
    """Return concrete facility terms, excluding generic facility wording."""
    return tokenize(text) & (_FACILITY_TERMS - _GENERIC_FACILITY_TERMS)


def classify_question(text: str) -> str:
    """Return a specific institutional intent without treating facts as images."""
    tokens = tokenize(text)
    if tokens & _IMAGE_TERMS:
        return "image"
    if tokens & _FEE_TERMS or tokens & {"વાર્ષિક", "સેમેસ્ટર", "वार्षिक", "सेमेस्टर"}:
        return "fee"
    if tokens & _CONTACT_TERMS:
        return "contact"
    if tokens & _SCHOLARSHIP_TERMS:
        return "scholarship"
    if tokens & _ADMISSION_TERMS:
        if tokens & _ADMISSION_DOCUMENT_TERMS:
            return "admission_documents"
        if tokens & _ADMISSION_ELIGIBILITY_TERMS:
            return "admission_eligibility"
        if tokens & _ADMISSION_DATE_TERMS:
            return "admission_dates"
        return "admission_process"
    if tokens & _COURSE_TERMS and tokens & _LIST_TERMS:
        return "course_list"
    if tokens & _FACILITY_TERMS:
        return "facility"
    return "general"


def canonical_search_terms(text: str, intent: str | None = None) -> Set[str]:
    """Add English retrieval vocabulary while retaining the user's original words."""
    intent = intent or classify_question(text)
    terms = tokenize(text) - _STOPWORDS
    expansions = {
        "fee": {"fee", "fees", "tuition", "semester", "annual", "yearly", "cost"},
        "contact": {"contact", "phone", "email", "address", "website", "helpline"},
        "scholarship": {"scholarship", "financial", "aid", "grant"},
        "admission_process": {"admission", "admissions", "process", "procedure", "apply", "application"},
        "admission_eligibility": {"admission", "eligibility", "eligible", "qualification"},
        "admission_documents": {"admission", "document", "documents", "certificate", "paperwork"},
        "admission_dates": {"admission", "date", "dates", "deadline", "schedule"},
        "course_list": {"course", "courses", "program", "programs", "branch"},
        "facility": {"facility", "facilities", "hostel", "library", "laboratory", "campus"},
    }
    return terms | expansions.get(intent, set())


def is_institutional_question(text: str) -> bool:
    if classify_question(text) != "general":
        return True
    return bool(tokenize(text) & {
        "college", "institution", "institute", "university", "campus", "ait", "rcti",
    })
