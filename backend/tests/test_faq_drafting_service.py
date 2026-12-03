import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.faq_drafting_service import faq_drafting_service


def _result(items):
    result = MagicMock()
    result.scalars.return_value.all.return_value = items
    return result


@pytest.mark.asyncio
async def test_faq_candidates_require_repeated_verified_answers_and_live_tenant_evidence():
    college_id = uuid.uuid4()
    session_id = uuid.uuid4()
    evidence_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    citations = [{"title": "Admissions", "evidence_chunk_ids": [str(evidence_id)]}]

    messages = []
    for index in range(3):
        created_at = now - timedelta(minutes=3 - index)
        messages.extend(
            [
                SimpleNamespace(
                    id=uuid.uuid4(),
                    session_id=session_id,
                    sender_role="user",
                    message_text="When do admissions open?",
                    created_at=created_at,
                ),
                SimpleNamespace(
                    id=uuid.uuid4(),
                    session_id=session_id,
                    sender_role="assistant",
                    message_text="Admissions open in January.",
                    is_verified=True,
                    answer_source_type="OFFICIAL_WEBSITE",
                    source_citations=citations,
                    created_at=created_at + timedelta(seconds=1),
                ),
            ]
        )
    messages.reverse()

    session = MagicMock()
    session.execute = AsyncMock(
        side_effect=[
            _result(messages),
            _result([evidence_id]),
        ]
    )

    candidates = await faq_drafting_service.list_candidates(
        session, college_id, min_occurrences=3
    )

    assert len(candidates) == 1
    assert candidates[0]["occurrence_count"] == 3
    assert candidates[0]["answer_text"] == "Admissions open in January."
    assert candidates[0]["evidence_chunk_ids"] == [str(evidence_id)]
    assert "chat_sessions.college_id" in str(session.execute.await_args_list[0].args[0])
    assert "knowledge_chunks.college_id" in str(session.execute.await_args_list[1].args[0])


@pytest.mark.asyncio
async def test_faq_candidates_exclude_unverified_answers_and_unpublished_evidence():
    college_id = uuid.uuid4()
    session_id = uuid.uuid4()
    stale_evidence_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    messages = [
        SimpleNamespace(
            id=uuid.uuid4(),
            session_id=session_id,
            sender_role="user",
            message_text="What is the hostel fee?",
            created_at=now,
        ),
        SimpleNamespace(
            id=uuid.uuid4(),
            session_id=session_id,
            sender_role="assistant",
            message_text="Please check the official fee notice.",
            is_verified=True,
            answer_source_type="ADMIN_VERIFIED",
            source_citations=[
                {"title": "Fees", "evidence_chunk_ids": [str(stale_evidence_id)]}
            ],
            created_at=now + timedelta(seconds=1),
        ),
    ]

    session = MagicMock()
    session.execute = AsyncMock(side_effect=[_result(messages), _result([])])

    candidates = await faq_drafting_service.list_candidates(
        session, college_id, min_occurrences=1
    )

    assert candidates == []


@pytest.mark.asyncio
async def test_auto_draft_creation_is_inactive_and_deduplicated(monkeypatch):
    college_id = uuid.uuid4()
    session = MagicMock()
    session.execute = AsyncMock()
    session.scalar = AsyncMock(return_value=None)
    session.flush = AsyncMock()
    session.add = MagicMock()
    embedding = AsyncMock(return_value=[0.1] * 768)
    monkeypatch.setattr(
        "app.services.faq_drafting_service.embedding_service.get_embedding",
        embedding,
    )
    candidate = {
        "question_key": "a" * 64,
        "question_text": "When does admission open?",
        "answer_text": "The official calendar says January.",
        "occurrence_count": 3,
        "evidence_chunk_ids": [str(uuid.uuid4())],
        "source_citations": [{"title": "Official calendar"}],
    }

    draft = await faq_drafting_service.create_pending_draft(
        session, college_id, candidate
    )

    assert draft is not None
    assert draft.status == "PENDING_REVIEW"
    assert draft.is_active is False
    assert draft.chunk_metadata["auto_faq_question_key"] == candidate["question_key"]
    assert draft.chunk_metadata["evidence_chunk_ids"] == candidate["evidence_chunk_ids"]
    assert session.add.call_count == 2
    assert "pg_advisory_xact_lock" in str(session.execute.await_args.args[0])

    session.scalar.return_value = uuid.uuid4()
    duplicate = await faq_drafting_service.create_pending_draft(
        session, college_id, candidate
    )
    assert duplicate is None
    embedding.assert_awaited_once()
