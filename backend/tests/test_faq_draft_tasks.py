import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.tasks import faq_draft_tasks


def _result(items=None, scalar=None):
    result = MagicMock()
    result.scalars.return_value.all.return_value = items or []
    result.scalar_one.return_value = scalar
    return result


@pytest.mark.asyncio
async def test_weekly_faq_draft_task_is_locked_tenant_scoped_and_idempotent(monkeypatch):
    college_id = uuid.uuid4()
    session = MagicMock()
    session.execute = AsyncMock(
        side_effect=[
            _result([college_id]),
            _result(scalar=True),
        ]
    )
    tenant_contexts = []

    @asynccontextmanager
    async def fake_tenant_session(**kwargs):
        tenant_contexts.append(kwargs)
        yield session

    candidate = {
        "question_key": "b" * 64,
        "question_text": "What is the examination schedule?",
        "answer_text": "See the approved exam calendar.",
    }
    monkeypatch.setattr(faq_draft_tasks, "tenant_session", fake_tenant_session)
    monkeypatch.setattr(
        faq_draft_tasks.faq_drafting_service,
        "list_candidates",
        AsyncMock(return_value=[candidate]),
    )
    monkeypatch.setattr(
        faq_draft_tasks.faq_drafting_service,
        "create_pending_draft",
        AsyncMock(return_value=SimpleNamespace(id=uuid.uuid4())),
    )

    created = await faq_draft_tasks._create_weekly_verified_faq_drafts()

    assert created == 1
    assert tenant_contexts[0]["college_id"] is None
    assert tenant_contexts[1]["college_id"] == college_id
    assert tenant_contexts[1]["is_super_admin"] is True
    assert "pg_try_advisory_xact_lock" in str(session.execute.await_args_list[1].args[0])
    faq_draft_tasks.faq_drafting_service.create_pending_draft.assert_awaited_once_with(
        session, college_id, candidate
    )


def test_weekly_faq_draft_schedule_is_registered():
    schedule = faq_draft_tasks.celery_app.conf.beat_schedule
    assert (
        schedule["weekly-verified-faq-drafts"]["task"]
        == "app.tasks.faq_draft_tasks.create_weekly_verified_faq_drafts_task"
    )
