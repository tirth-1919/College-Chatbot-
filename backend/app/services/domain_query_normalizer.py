"""Conservative spelling corrections for common college-domain query typos."""

import re
from typing import Dict, List, Tuple


_DOMAIN_TYPO_MAP: Dict[str, str] = {
    "admision": "admission",
    "admisson": "admission",
    "admisison": "admission",
    "adimission": "admission",
    "admisssion": "admission",
    "admissionn": "admission",
    "aplication": "application",
    "applicaton": "application",
    "eligiblity": "eligibility",
    "eligibilty": "eligibility",
    "deadine": "deadline",
    "dealdine": "deadline",
    "scholorship": "scholarship",
    "scholarhip": "scholarship",
    "scholarshp": "scholarship",
    "placment": "placement",
    "placeemnt": "placement",
    "hostal": "hostel",
    "hostle": "hostel",
    "hostell": "hostel",
    "tution": "tuition",
    "tuiton": "tuition",
    "cource": "course",
    "corse": "course",
    "enginering": "engineering",
    "enginnering": "engineering",
    "facilites": "facilities",
    "facilties": "facilities",
    "semister": "semester",
    "semseter": "semester",
    "departmant": "department",
    "professer": "professor",
}

_LATIN_WORD = re.compile(r"[A-Za-z]+")


def normalize_domain_query(query: str) -> Tuple[str, List[Tuple[str, str]]]:
    """Correct a curated set of college-term typos without rewriting user text."""
    corrections: List[Tuple[str, str]] = []

    def replace_match(match: re.Match[str]) -> str:
        original = match.group(0)
        corrected = _DOMAIN_TYPO_MAP.get(original.casefold())
        if corrected is None:
            return original

        if original.isupper():
            corrected = corrected.upper()
        elif original[0].isupper():
            corrected = corrected.capitalize()
        corrections.append((original, corrected))
        return corrected

    normalized_query = _LATIN_WORD.sub(replace_match, query)
    return normalized_query, corrections
