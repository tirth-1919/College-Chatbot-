import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from app.services.conversation_reuse_service import (
    find_reusable_prior_answer,
    reusable_evidence_ids,
)


def _turn(role, text, created_at, **values):
    return SimpleNamespace(
        id=uuid.uuid4(),
        sender_role=role,
        message_text=text,
        created_at=created_at,
        **values,
    )


def test_finds_a_highly_similar_prior_verified_answer():
    created_at = datetime.now(timezone.utc)
    previous_question = _turn(
        "user",
        "When is the admission deadline?",
        created_at,
    )
    previous_answer = _turn(
        "assistant",
        "The verified deadline is listed on the admissions page.",
        created_at,
        is_verified=True,
        answer_source_type="OFFICIAL_WEBSITE",
    )

    answer = find_reusable_prior_answer(
        [previous_question, previous_answer],
        "What is the deadline for admission?",
    )

    assert answer is previous_answer


def test_does_not_reuse_unverified_or_interrupted_answers():
    created_at = datetime.now(timezone.utc)
    previous_question = _turn(
        "user",
        "When is the admission deadline?",
        created_at,
    )
    unverified_answer = _turn(
        "assistant",
        "I am not sure.",
        created_at,
        is_verified=False,
        answer_source_type="NO_RELIABLE_INFORMATION",
    )
    next_question = _turn(
        "user",
        "What is the deadline for admission?",
        created_at,
    )

    assert find_reusable_prior_answer(
        [previous_question, unverified_answer],
        "What is the deadline for admission?",
    ) is None
    assert find_reusable_prior_answer(
        [previous_question, next_question],
        "What is the deadline for admission?",
    ) is None


def test_reusable_evidence_ids_require_complete_valid_citation_provenance():
    evidence_id = uuid.uuid4()

    assert reusable_evidence_ids([
        {"evidence_chunk_ids": [str(evidence_id)]},
        {"evidence_chunk_ids": [str(evidence_id)]},
    ]) == {evidence_id}
    assert reusable_evidence_ids([]) is None
    assert reusable_evidence_ids([{"title": "Untraceable source"}]) is None
    assert reusable_evidence_ids([{"evidence_chunk_ids": ["not-a-uuid"]}]) is None
