"""Lightweight multilingual lexical similarity for prior student questions."""

import unicodedata
from datetime import datetime
from typing import Optional, Sequence, TypedDict
import uuid


_STOP_WORDS = {
    "a", "an", "and", "are", "about", "can", "do", "does", "for", "from",
    "how", "i", "in", "is", "it", "me", "my", "of", "on", "or", "please",
    "tell", "the", "this", "to", "what", "when", "where", "which", "who",
    "with", "you", "your", "કે", "ક્યારે", "ક્યાં", "કેમ", "શું", "છે",
    "માં", "ની", "નું", "ના", "માટે", "તમે", "મને", "કૃપા", "क्या", "कैसे",
    "कब", "कहाँ", "क्यों", "है", "हैं", "में", "का", "की", "के", "को",
    "से", "बताएं", "बताइए", "मुझे",
}
_GUJARATI_SUFFIXES = ("માં", "થી", "ને", "નો", "ની", "નું")
_SIMILARITY_THRESHOLD = 0.60
_MIN_TOKEN_OVERLAP = 2
_MAX_SUGGESTIONS = 3


class SimilarQuestionMatch(TypedDict):
    session_id: uuid.UUID
    session_title: str
    matched_question: str
    similarity_score: float
    created_at: datetime
    archived_at: Optional[datetime]


def _normalize_tokens(value: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    tokens: list[str] = []
    current: list[str] = []
    for character in normalized:
        if unicodedata.category(character)[0] in {"L", "M", "N"}:
            current.append(character)
        elif current:
            tokens.append("".join(current))
            current = []
    if current:
        tokens.append("".join(current))

    normalized_tokens = []
    for token in tokens:
        for suffix in _GUJARATI_SUFFIXES:
            if token.endswith(suffix) and len(token) - len(suffix) >= 3:
                token = token[: -len(suffix)]
                break
        normalized_tokens.append(token)

    significant_tokens = [token for token in normalized_tokens if token not in _STOP_WORDS]
    return tuple(significant_tokens or tokens)


def _character_ngrams(tokens: Sequence[str], size: int = 3) -> set[str]:
    text = " ".join(tokens)
    if len(text) < size:
        return {text} if text else set()
    return {text[index : index + size] for index in range(len(text) - size + 1)}


def question_similarity(left: str, right: str) -> float:
    """Return a conservative lexical similarity score in the range [0, 1]."""
    left_tokens = _normalize_tokens(left)
    right_tokens = _normalize_tokens(right)
    if len(left_tokens) < 2 or len(right_tokens) < 2:
        return 0.0
    if left_tokens == right_tokens:
        return 1.0

    left_set = set(left_tokens)
    right_set = set(right_tokens)
    overlap = left_set & right_set
    if len(overlap) < _MIN_TOKEN_OVERLAP:
        return 0.0

    jaccard = len(overlap) / len(left_set | right_set)
    containment = len(overlap) / min(len(left_set), len(right_set))
    left_grams = _character_ngrams(left_tokens)
    right_grams = _character_ngrams(right_tokens)
    gram_similarity = (
        2 * len(left_grams & right_grams) / (len(left_grams) + len(right_grams))
        if left_grams and right_grams
        else 0.0
    )
    return round(max(jaccard, containment * 0.78, gram_similarity * 0.88), 4)


def find_similar_previous_questions(
    question: str,
    previous_questions: Sequence[
        tuple[str, uuid.UUID, datetime, str, Optional[datetime]]
    ],
) -> list[SimilarQuestionMatch]:
    """Rank the best prior-question match per owned conversation."""
    query_tokens = _normalize_tokens(question)
    if len(query_tokens) < 2:
        return []

    best_by_session: dict[uuid.UUID, SimilarQuestionMatch] = {}
    for message_text, session_id, created_at, session_title, archived_at in previous_questions:
        similarity = question_similarity(question, message_text)
        if similarity < _SIMILARITY_THRESHOLD:
            continue
        suggestion: SimilarQuestionMatch = {
            "session_id": session_id,
            "session_title": session_title,
            "matched_question": message_text[:240],
            "similarity_score": similarity,
            "created_at": created_at,
            "archived_at": archived_at,
        }
        existing = best_by_session.get(session_id)
        if existing is None or similarity > existing["similarity_score"]:
            best_by_session[session_id] = suggestion

    return sorted(
        best_by_session.values(),
        key=lambda item: (
            item["similarity_score"],
            item["created_at"],
        ),
        reverse=True,
    )[:_MAX_SUGGESTIONS]
