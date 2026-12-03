"""Shared helpers for durable unanswered-question tracking."""

import hashlib


def unanswered_question_key(question: str) -> str:
    canonical = " ".join(question.casefold().split())
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
