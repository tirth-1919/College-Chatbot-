from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.services import knowledge_gap_report_service
from app.tasks import knowledge_gap_report_tasks


def test_weekly_report_window_uses_previous_complete_utc_week():
    start, end = knowledge_gap_report_service.weekly_report_window(
        datetime(2026, 6, 17, 15, 30, tzinfo=timezone.utc)
    )

    assert start == datetime(2026, 6, 8, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 6, 15, 0, 0, tzinfo=timezone.utc)


def test_report_text_contains_question_counts_and_no_student_identifiers():
    content = knowledge_gap_report_service.render_weekly_knowledge_gap_report(
        "Example College",
        datetime(2026, 6, 8, tzinfo=timezone.utc),
        datetime(2026, 6, 15, tzinfo=timezone.utc),
        [{"question": "  How   do I apply? ", "occurrences": 4}],
    )

    assert "Example College" in content
    assert "How do I apply? (4 occurrence(s))" in content
    assert "student_id" not in content
    assert "session_id" not in content


@pytest.mark.asyncio
async def test_load_weekly_knowledge_gaps_is_tenant_and_period_scoped():
    college_id = uuid4()
    period_start = datetime(2026, 6, 8, tzinfo=timezone.utc)
    period_end = datetime(2026, 6, 15, tzinfo=timezone.utc)
    grouped_result = MagicMock()
    grouped_result.all.return_value = [
        SimpleNamespace(
            question_key="key-1",
            occurrence_count=3,
            latest_at=datetime(2026, 6, 14, tzinfo=timezone.utc),
        )
    ]
    latest_result = MagicMock()
    latest_result.scalar_one_or_none.return_value = "How do I apply?"
    session = SimpleNamespace(
        execute=AsyncMock(side_effect=[grouped_result, latest_result])
    )

    gaps = await knowledge_gap_report_service.load_weekly_knowledge_gaps(
        session, college_id, period_start, period_end
    )

    assert gaps == [
        {
            "question": "How do I apply?",
            "occurrences": 3,
            "latest_at": datetime(2026, 6, 14, tzinfo=timezone.utc),
        }
    ]
    grouped_query = str(session.execute.await_args_list[0].args[0])
    assert "unanswered_question_occurrences.college_id" in grouped_query
    assert "unanswered_question_occurrences.created_at" in grouped_query
    latest_query = str(session.execute.await_args_list[1].args[0])
    assert "unanswered_question_occurrences.college_id" in latest_query


def _session_context(session):
    @asynccontextmanager
    async def context(**kwargs):
        yield session

    return context


@pytest.mark.asyncio
async def test_report_sends_only_to_opted_in_admin_and_logs_with_college_scope(monkeypatch):
    college_id = uuid4()
    period_start = datetime(2026, 6, 8, tzinfo=timezone.utc)
    period_end = datetime(2026, 6, 15, tzinfo=timezone.utc)
    lock_result = MagicMock()
    lock_result.scalar_one.return_value = True
    admins_result = MagicMock()
    admins_result.all.return_value = [
        ("admin@example.edu", {"email_notifications": True}),
        ("opted-out@example.edu", {"email_notifications": False}),
        ("ADMIN@example.edu", {"email_notifications": True}),
    ]
    dedup_result = MagicMock()
    dedup_result.scalar_one_or_none.return_value = None
    session = SimpleNamespace(
        execute=AsyncMock(side_effect=[lock_result, admins_result, dedup_result]),
        get=AsyncMock(
            return_value=SimpleNamespace(
                name="Example College", status="APPROVED", is_active=True
            )
        ),
    )
    transport = SimpleNamespace(
        send_notification=AsyncMock(
            return_value=SimpleNamespace(delivery_status="SENT")
        )
    )
    monkeypatch.setattr(knowledge_gap_report_tasks, "tenant_session", _session_context(session))
    monkeypatch.setattr(
        knowledge_gap_report_tasks,
        "load_weekly_knowledge_gaps",
        AsyncMock(return_value=[{"question": "How do I apply?", "occurrences": 2}]),
    )
    notification_service = MagicMock(return_value=transport)
    monkeypatch.setattr(
        knowledge_gap_report_tasks, "NotificationService", notification_service
    )

    sent, failed = await knowledge_gap_report_tasks._send_report_for_college(
        college_id, period_start, period_end
    )

    assert (sent, failed) == (1, False)
    transport.send_notification.assert_awaited_once()
    call = transport.send_notification.await_args.kwargs
    assert call["recipient_email"] == "admin@example.edu"
    assert call["college_id"] == college_id
    assert call["event_type"] == "WEEKLY_KNOWLEDGE_GAP_REPORT"
    assert "How do I apply?" in call["content"]
    assert "How do I apply?" not in call["audit_content"]
    admin_query = str(session.execute.await_args_list[1].args[0])
    assert "college_memberships.college_id" in admin_query
    assert "users.role" in admin_query


@pytest.mark.asyncio
async def test_report_skips_recipient_when_period_already_delivered(monkeypatch):
    college_id = uuid4()
    period_start = datetime(2026, 6, 8, tzinfo=timezone.utc)
    period_end = datetime(2026, 6, 15, tzinfo=timezone.utc)
    lock_result = MagicMock()
    lock_result.scalar_one.return_value = True
    admins_result = MagicMock()
    admins_result.all.return_value = [("admin@example.edu", {})]
    already_sent_result = MagicMock()
    already_sent_result.scalar_one_or_none.return_value = uuid4()
    session = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[lock_result, admins_result, already_sent_result]
        ),
        get=AsyncMock(
            return_value=SimpleNamespace(
                name="Example College", status="APPROVED", is_active=True
            )
        ),
    )
    sender = MagicMock()
    monkeypatch.setattr(knowledge_gap_report_tasks, "tenant_session", _session_context(session))
    monkeypatch.setattr(
        knowledge_gap_report_tasks,
        "load_weekly_knowledge_gaps",
        AsyncMock(return_value=[{"question": "How do I apply?", "occurrences": 2}]),
    )
    monkeypatch.setattr(
        knowledge_gap_report_tasks,
        "NotificationService",
        MagicMock(return_value=SimpleNamespace(send_notification=sender)),
    )

    sent, failed = await knowledge_gap_report_tasks._send_report_for_college(
        college_id, period_start, period_end
    )

    assert (sent, failed) == (0, False)
    sender.assert_not_called()
    dedup_query = str(session.execute.await_args_list[2].args[0])
    assert "notification_logs" in dedup_query


@pytest.mark.asyncio
async def test_report_delivery_failure_is_returned_for_task_retry(monkeypatch):
    college_id = uuid4()
    period_start = datetime(2026, 6, 8, tzinfo=timezone.utc)
    period_end = datetime(2026, 6, 15, tzinfo=timezone.utc)
    lock_result = MagicMock()
    lock_result.scalar_one.return_value = True
    admins_result = MagicMock()
    admins_result.all.return_value = [("admin@example.edu", {})]
    dedup_result = MagicMock()
    dedup_result.scalar_one_or_none.return_value = None
    session = SimpleNamespace(
        execute=AsyncMock(side_effect=[lock_result, admins_result, dedup_result]),
        get=AsyncMock(
            return_value=SimpleNamespace(
                name="Example College", status="APPROVED", is_active=True
            )
        ),
    )
    transport = SimpleNamespace(
        send_notification=AsyncMock(
            return_value=SimpleNamespace(delivery_status="FAILED")
        )
    )
    monkeypatch.setattr(knowledge_gap_report_tasks, "tenant_session", _session_context(session))
    monkeypatch.setattr(
        knowledge_gap_report_tasks,
        "load_weekly_knowledge_gaps",
        AsyncMock(return_value=[{"question": "How do I apply?", "occurrences": 2}]),
    )
    monkeypatch.setattr(
        knowledge_gap_report_tasks,
        "NotificationService",
        MagicMock(return_value=transport),
    )

    sent, failed = await knowledge_gap_report_tasks._send_report_for_college(
        college_id, period_start, period_end
    )

    assert (sent, failed) == (0, True)


def test_celery_weekly_report_schedule_is_monday_morning_utc():
    from app.tasks.celery_app import celery_app

    schedule = celery_app.conf["beat_schedule"]["weekly-knowledge-gap-reports"]

    assert schedule["task"] == (
        "app.tasks.knowledge_gap_report_tasks.send_weekly_knowledge_gap_reports_task"
    )
    assert schedule["schedule"]._orig_minute == 0
    assert schedule["schedule"]._orig_hour == 8
    assert schedule["schedule"]._orig_day_of_week == "mon"

