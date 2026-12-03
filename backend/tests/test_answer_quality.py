import json
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.answer_quality import AnswerQualityEvaluation
from app.services.analytics_service import AnalyticsService
from app.services.answer_quality_service import (
    build_quality_evaluation_prompt,
    parse_quality_scores,
    should_sample_answer_quality,
)
from app.tasks.answer_quality_tasks import _evaluate_answer_quality


def test_quality_sampling_is_stable_and_approximately_five_percent():
    message_ids = [uuid.uuid5(uuid.NAMESPACE_URL, f"quality-{index}") for index in range(5_000)]
    decisions = [should_sample_answer_quality(message_id) for message_id in message_ids]

    assert decisions == [
        should_sample_answer_quality(message_id) for message_id in message_ids
    ]
    assert 0.04 < sum(decisions) / len(decisions) < 0.06


def test_quality_prompt_is_bounded_and_treats_conversation_as_untrusted_data():
    prompt = build_quality_evaluation_prompt(
        "Q" * 5_000,
        "A" * 5_000,
        ["Evidence" * 1_000 for _ in range(10)],
        is_verified=True,
    )

    assert "untrusted quoted content" in prompt
    payload = json.loads(prompt.split("\n", maxsplit=1)[1])
    assert len(prompt) < 45_000
    assert len(payload["evidence"]) == 8
    assert all(len(item) <= 4_000 for item in payload["evidence"])


def test_quality_scores_require_valid_bounded_numeric_values():
    assert parse_quality_scores(
        '{"relevance_score": 80, "completeness_score": 75.5, "evidence_support_score": null}'
    ) == {
        "relevance_score": 80.0,
        "completeness_score": 75.5,
        "evidence_support_score": None,
    }

    with pytest.raises(ValueError):
        parse_quality_scores(
            '{"relevance_score": true, "completeness_score": 50, "evidence_support_score": null}'
        )
    with pytest.raises(ValueError):
        parse_quality_scores(
            '{"relevance_score": 101, "completeness_score": 50, "evidence_support_score": null}'
        )


@pytest.mark.asyncio
async def test_sampled_quality_task_uses_current_tenant_evidence_and_persists_scores():
    college_id = uuid.uuid4()
    session_id = uuid.uuid4()
    message_id = uuid.uuid4()
    chunk_id = uuid.uuid4()
    session = AsyncMock()
    chat_session = SimpleNamespace(college_id=college_id)
    assistant_message = SimpleNamespace(
        session_id=session_id,
        sender_role="assistant",
        message_text="The official answer is in the college handbook.",
        created_at=datetime.now(timezone.utc),
        source_citations=[{"evidence_chunk_ids": [str(chunk_id)]}],
        is_verified=True,
    )

    lock_result = MagicMock()
    lock_result.scalar_one.return_value = True
    existing_result = MagicMock()
    existing_result.scalar_one_or_none.return_value = None
    question_result = MagicMock()
    question_result.scalar_one_or_none.return_value = "Where is the answer documented?"
    evidence_result = MagicMock()
    evidence_result.scalars.return_value.all.return_value = [
        "The college handbook contains the approved answer."
    ]
    session.execute.side_effect = [
        lock_result,
        existing_result,
        question_result,
        evidence_result,
    ]
    session.get = AsyncMock(side_effect=[chat_session, assistant_message])
    session.add = MagicMock()
    session.flush = AsyncMock()

    @asynccontextmanager
    async def fake_tenant_session(**kwargs):
        assert kwargs["college_id"] == college_id
        assert kwargs["is_super_admin"] is True
        yield session

    with (
        patch("app.tasks.answer_quality_tasks.tenant_session", fake_tenant_session),
        patch("app.tasks.answer_quality_tasks.should_sample_answer_quality", return_value=True),
        patch("app.tasks.answer_quality_tasks.ai_provider_service") as provider,
    ):
        provider.generate_response = AsyncMock(
            return_value={
                "provider": "GEMINI",
                "text": (
                    '{"relevance_score": 90, "completeness_score": 85, '
                    '"evidence_support_score": 80}'
                ),
            }
        )
        evaluated = await _evaluate_answer_quality(college_id, session_id, message_id)

    assert evaluated is True
    provider.generate_response.assert_awaited_once()
    prompt = provider.generate_response.call_args.kwargs["prompt"]
    assert "approved answer" in prompt
    evaluation = session.add.call_args.args[0]
    assert isinstance(evaluation, AnswerQualityEvaluation)
    assert evaluation.college_id == college_id
    assert evaluation.message_id == message_id
    assert evaluation.relevance_score == 90
    assert evaluation.completeness_score == 85
    assert evaluation.evidence_support_score == 80


@pytest.mark.asyncio
async def test_quality_analytics_returns_aggregates_without_student_content():
    session = AsyncMock()
    result = MagicMock()
    result.one.return_value = SimpleNamespace(
        evaluated_answers=8,
        relevance=82.36,
        completeness=76.24,
        evidence_supported_answers=5,
        evidence_support=89.86,
        version="quality-v1",
    )
    session.execute.return_value = result

    response = await AnalyticsService().get_answer_quality_analytics(
        time_range="30D",
        session=session,
    )

    assert response.evaluated_answers == 8
    assert response.average_relevance_score == 82.4
    assert response.average_completeness_score == 76.2
    assert response.evidence_supported_answers == 5
    assert response.average_evidence_support_score == 89.9
    assert not hasattr(response, "questions")
    assert not hasattr(response, "answers")
