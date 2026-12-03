import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.tasks import session_tasks
from app.tasks.celery_app import celery_app


class _TenantSessionContext:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, _exc_type, _exc_value, _traceback):
        return False


@pytest.mark.asyncio
async def test_archive_task_uses_lock_and_scopes_updates_to_each_college():
    college_ids = [uuid.uuid4(), uuid.uuid4()]
    database = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[
                SimpleNamespace(scalar_one=MagicMock(return_value=True)),
                SimpleNamespace(
                    scalars=MagicMock(
                        return_value=SimpleNamespace(all=MagicMock(return_value=college_ids))
                    )
                ),
            ]
        )
    )
    repository = SimpleNamespace(
        archive_expired_anonymous_sessions_for_college=AsyncMock(side_effect=[1, 1]),
        archive_inactive_sessions_for_college=AsyncMock(side_effect=[2, 3]),
    )

    with (
        patch.object(
            session_tasks,
            "tenant_session",
            return_value=_TenantSessionContext(database),
        ) as tenant_session,
        patch.object(session_tasks, "set_rls_context", new_callable=AsyncMock) as set_context,
        patch.object(session_tasks, "ChatRepository", return_value=repository),
    ):
        archived_count = await session_tasks._archive_inactive_sessions(
            datetime.now(timezone.utc) - timedelta(days=90),
            datetime.now(timezone.utc) - timedelta(hours=24),
        )

    assert archived_count == 7
    tenant_session.assert_called_once_with(
        college_id=None,
        user_id=session_tasks._SYSTEM_ACTOR_ID,
        is_super_admin=True,
    )
    assert set_context.await_count == 2
    assert [call.kwargs["college_id"] for call in set_context.await_args_list] == college_ids
    for archive_method in (
        repository.archive_expired_anonymous_sessions_for_college,
        repository.archive_inactive_sessions_for_college,
    ):
        assert [call.args[0] for call in archive_method.await_args_list] == college_ids


@pytest.mark.asyncio
async def test_archive_task_skips_when_another_worker_holds_the_advisory_lock():
    database = SimpleNamespace(
        execute=AsyncMock(
            return_value=SimpleNamespace(scalar_one=MagicMock(return_value=False))
        )
    )
    repository = MagicMock()

    with (
        patch.object(
            session_tasks,
            "tenant_session",
            return_value=_TenantSessionContext(database),
        ),
        patch.object(session_tasks, "ChatRepository", return_value=repository),
    ):
        archived_count = await session_tasks._archive_inactive_sessions(
            datetime.now(timezone.utc) - timedelta(days=90),
            datetime.now(timezone.utc) - timedelta(hours=24),
        )

    assert archived_count == 0
    repository.assert_not_called()
    database.execute.assert_awaited_once()


def test_scheduled_archive_task_uses_retention_cutoffs_and_hourly_beat_schedule():
    now = datetime(2026, 12, 1, 2, 15, tzinfo=timezone.utc)
    cutoff = session_tasks._session_archive_cutoff(now)
    anonymous_cutoff = session_tasks._anonymous_session_archive_cutoff(now)
    schedule = celery_app.conf["beat_schedule"]["archive-inactive-chat-sessions-hourly"]

    assert cutoff == now - timedelta(days=90)
    assert anonymous_cutoff == now - timedelta(hours=24)
    assert schedule["task"] == "app.tasks.session_tasks.archive_inactive_sessions_task"
    assert schedule["schedule"].hour == set(range(24))
    assert schedule["schedule"].minute == {0}
    assert session_tasks.archive_inactive_sessions_task.max_retries == 3
