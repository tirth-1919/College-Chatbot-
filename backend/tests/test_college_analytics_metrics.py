from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
import uuid

import pytest

from app.services.analytics_service import AnalyticsService


@pytest.mark.asyncio
async def test_peak_usage_heatmap_returns_college_scoped_aggregates():
    college_id = uuid.uuid4()
    session = SimpleNamespace(
        execute=AsyncMock(
            return_value=SimpleNamespace(
                all=lambda: [
                    SimpleNamespace(weekday=1, hour=9, question_count=4),
                    SimpleNamespace(weekday=5, hour=14, question_count=2),
                ]
            )
        )
    )

    cells = await AnalyticsService().get_college_peak_usage_heatmap(college_id, session)

    assert [(cell.weekday, cell.hour, cell.question_count) for cell in cells] == [
        (1, 9, 4),
        (5, 14, 2),
    ]
    statement = str(session.execute.await_args.args[0])
    assert "chat_sessions.college_id" in statement
    assert "chat_messages.sender_role" in statement


@pytest.mark.asyncio
async def test_engagement_metrics_are_aggregate_and_handle_no_activity():
    service = AnalyticsService()
    cutoff = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [
        SimpleNamespace(user_id="student-1", user_questions=3),
        SimpleNamespace(user_id="student-1", user_questions=1),
        SimpleNamespace(user_id="student-2", user_questions=2),
    ]
    session = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[
                SimpleNamespace(all=lambda: rows),
                SimpleNamespace(scalar=lambda: 1),
                SimpleNamespace(all=lambda: []),
                SimpleNamespace(scalar=lambda: 0),
            ]
        )
    )

    metrics = await service.get_college_engagement_metrics(
        uuid.uuid4(), time_cutoff=cutoff, session=session
    )
    empty_metrics = await service.get_college_engagement_metrics(
        uuid.uuid4(), time_cutoff=cutoff, session=session
    )

    assert metrics == {
        "engagement_score": 44.2,
        "returning_student_rate": 50.0,
        "multi_turn_session_rate": 33.3,
        "feedback_participation_rate": 50.0,
        "engagement_active_students": 2,
    }
    assert empty_metrics["engagement_score"] is None
    assert empty_metrics["engagement_active_students"] == 0
    statement = str(session.execute.await_args_list[0].args[0])
    assert "chat_sessions.college_id" in statement
    feedback_statement = str(session.execute.await_args_list[1].args[0])
    assert "feedback.college_id" in feedback_statement
    assert "feedback.created_at" in feedback_statement


@pytest.mark.asyncio
async def test_rag_health_uses_grounded_answers_and_suggests_pending_review():
    session = SimpleNamespace(
        execute=AsyncMock(
            return_value=SimpleNamespace(
                one=lambda: SimpleNamespace(answer_count=4, grounded_count=3)
            )
        )
    )

    health = await AnalyticsService().get_college_rag_health(
        uuid.uuid4(),
        time_cutoff=datetime(2026, 1, 1, tzinfo=timezone.utc),
        pending_reviews=2,
        session=session,
    )

    assert health["rag_grounded_answer_rate"] == 75.0
    assert health["rag_health_status"] == "GREEN"
    assert health["rag_grounded_answers"] == 3
    assert health["rag_assistant_answers"] == 4
    assert any("2 pending" in suggestion for suggestion in health["knowledge_suggestions"])
    statement = str(session.execute.await_args.args[0])
    assert "chat_sessions.college_id" in statement
