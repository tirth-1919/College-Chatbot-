"""Safe reuse of verified answers from the current conversation."""

from typing import Optional, Sequence
import uuid

from app.models.chat import ChatMessage
from app.services.question_similarity_service import question_similarity


_REUSE_SIMILARITY_THRESHOLD = 0.80


def find_reusable_prior_answer(
    messages: Sequence[ChatMessage],
    question: str,
) -> Optional[ChatMessage]:
    """Find a highly similar prior turn with a verified college-grounded answer."""
    ordered_messages = sorted(
        messages,
        key=lambda message: message.created_at.timestamp() if message.created_at else 0,
    )

    for index in range(len(ordered_messages) - 1, -1, -1):
        prior_question = ordered_messages[index]
        if (
            prior_question.sender_role != "user"
            or question_similarity(prior_question.message_text, question)
            < _REUSE_SIMILARITY_THRESHOLD
        ):
            continue

        for candidate in ordered_messages[index + 1 :]:
            if candidate.sender_role == "user":
                break
            if candidate.sender_role != "assistant":
                continue
            if (
                candidate.is_verified
                and candidate.answer_source_type in {"OFFICIAL_WEBSITE", "ADMIN_VERIFIED"}
            ):
                return candidate
            break
    return None


def reusable_evidence_ids(
    citations: object,
) -> Optional[set[uuid.UUID]]:
    """Return all evidence IDs only when every stored citation is traceable."""
    if not isinstance(citations, list) or not citations:
        return None

    evidence_ids: set[uuid.UUID] = set()
    for citation in citations:
        if not isinstance(citation, dict):
            return None
        raw_ids = citation.get("evidence_chunk_ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            return None
        try:
            evidence_ids.update(uuid.UUID(str(value)) for value in raw_ids)
        except (TypeError, ValueError, AttributeError):
            return None
    return evidence_ids or None
