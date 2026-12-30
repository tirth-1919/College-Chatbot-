from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.repositories.college_admin_repository import CollegeAdminRepository
from app.tasks import website_reindex_tasks


@pytest.mark.parametrize(
    ("frequency", "age_days", "due"),
    [
        ("DAILY", 1, True),
        ("WEEKLY", 6, False),
        ("WEEKLY", 7, True),
        ("MONTHLY", 29, False),
        ("MONTHLY", 30, True),
        ("UNKNOWN", 90, False),
    ],
)
def test_source_due_respects_configured_frequency(frequency, age_days, due):
    now = datetime(2026, 6, 17, tzinfo=timezone.utc)
    source = SimpleNamespace(
        id=uuid4(),
        crawl_frequency=frequency,
        last_crawled_at=now - timedelta(days=age_days),
    )

    assert website_reindex_tasks._is_source_due(source, now) is due


@pytest.mark.asyncio
async def test_due_source_queues_under_its_college_admin_identity(monkeypatch):
    college_id = uuid4()
    source_id = uuid4()
    admin_id = uuid4()
    job = SimpleNamespace(
        id=uuid4(),
        college_id=college_id,
        source_id=source_id,
    )
    source = SimpleNamespace(
        id=source_id,
        college_id=college_id,
        crawl_frequency="WEEKLY",
        last_crawled_at=None,
    )
    lock_result = MagicMock()
    lock_result.scalar_one.return_value = True
    sources_result = MagicMock()
    sources_result.scalars.return_value.all.return_value = [source]
    admin_result = MagicMock()
    admin_result.scalar_one_or_none.return_value = admin_id
    active_job_result = MagicMock()
    active_job_result.scalar_one_or_none.return_value = None
    session = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[
                lock_result,
                sources_result,
                admin_result,
                active_job_result,
            ]
        )
    )

    @asynccontextmanager
    async def tenant_session(**kwargs):
        yield session

    repository = MagicMock()
    repository.create_crawl_job = AsyncMock(return_value=job)
    set_context = AsyncMock()
    monkeypatch.setattr(website_reindex_tasks, "tenant_session", tenant_session)
    monkeypatch.setattr(website_reindex_tasks, "set_rls_context", set_context)
    monkeypatch.setattr(
        website_reindex_tasks,
        "CollegeAdminRepository",
        MagicMock(return_value=repository),
    )
    record_dispatch = AsyncMock(return_value=uuid4())
    reconcile_dispatches = AsyncMock(return_value={"published": 1})
    monkeypatch.setattr(website_reindex_tasks, "record_dispatch", record_dispatch)
    monkeypatch.setattr(website_reindex_tasks, "reconcile_dispatches", reconcile_dispatches)

    queued = await website_reindex_tasks._schedule_due_website_crawls(
        datetime(2026, 6, 17, tzinfo=timezone.utc)
    )

    assert queued == 1
    repository.create_crawl_job.assert_awaited_once_with(
        college_id, source_id, initiated_by_user_id=admin_id
    )
    assert set_context.await_count == 2
    assert set_context.await_args_list[0].kwargs == {
        "college_id": college_id,
        "user_id": website_reindex_tasks._SYSTEM_ACTOR_ID,
        "is_super_admin": True,
    }
    assert set_context.await_args_list[1].kwargs == {
        "college_id": college_id,
        "user_id": admin_id,
        "is_super_admin": False,
    }
    record_dispatch.assert_awaited_once()
    assert record_dispatch.await_args.args[0] is session
    assert record_dispatch.await_args.kwargs["task_name"] == "app.tasks.crawler_tasks.run_website_crawl_job"
    assert record_dispatch.await_args.kwargs["args"] == [
            str(job.id),
            str(college_id),
            str(source_id),
            str(admin_id),
        ]
    assert record_dispatch.await_args.kwargs["countdown"] == 30
    reconcile_dispatches.assert_awaited_once_with(publish_limit=25)
    active_job_query = str(session.execute.await_args_list[3].args[0])
    assert "crawl_jobs.college_id" in active_job_query
    assert "crawl_jobs.source_id" in active_job_query


@pytest.mark.asyncio
async def test_active_crawl_is_not_queued_again(monkeypatch):
    college_id = uuid4()
    source_id = uuid4()
    admin_id = uuid4()
    source = SimpleNamespace(
        id=source_id,
        college_id=college_id,
        crawl_frequency="WEEKLY",
        last_crawled_at=None,
    )
    lock_result = MagicMock()
    lock_result.scalar_one.return_value = True
    sources_result = MagicMock()
    sources_result.scalars.return_value.all.return_value = [source]
    admin_result = MagicMock()
    admin_result.scalar_one_or_none.return_value = admin_id
    active_job_result = MagicMock()
    active_job_result.scalar_one_or_none.return_value = uuid4()
    session = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[
                lock_result,
                sources_result,
                admin_result,
                active_job_result,
            ]
        )
    )

    @asynccontextmanager
    async def tenant_session(**kwargs):
        yield session

    monkeypatch.setattr(website_reindex_tasks, "tenant_session", tenant_session)
    monkeypatch.setattr(
        website_reindex_tasks,
        "set_rls_context",
        AsyncMock(),
    )
    monkeypatch.setattr(website_reindex_tasks, "CollegeAdminRepository", MagicMock())
    monkeypatch.setattr(website_reindex_tasks, "record_dispatch", AsyncMock())
    monkeypatch.setattr(website_reindex_tasks, "reconcile_dispatches", AsyncMock())

    queued = await website_reindex_tasks._schedule_due_website_crawls(
        datetime(2026, 6, 17, tzinfo=timezone.utc)
    )

    assert queued == 0
    website_reindex_tasks.record_dispatch.assert_not_awaited()
    assert len(session.execute.await_args_list) == 4


@pytest.mark.asyncio
async def test_dashboard_stats_include_stale_pages_and_latest_verification():
    verified_at = datetime(2026, 6, 17, tzinfo=timezone.utc)
    result = MagicMock()
    result.fetchone.return_value = (
        2,
        18,
        3,
        verified_at,
        4,
        5,
        7,
        8,
        4.5,
        1,
        3,
        2,
        4,
        2,
    )
    published_candidates = SimpleNamespace(
        all=lambda: [
            ("Verified subject content", "Subjects", {"retrieval_eligible": True}),
            ("Synthetic E2E fixture", "Audit test", {"original_filename": "synthetic_e2e.pdf"}),
        ]
    )
    session = SimpleNamespace(execute=AsyncMock(side_effect=[result, published_candidates]))

    stats = await CollegeAdminRepository(session).get_dashboard_stats(uuid4())

    assert stats["stale_pages_count"] == 3
    assert stats["stale_knowledge_chunks_count"] == 3
    assert stats["published_chunks"] == 1
    assert stats["failed_chunks"] == 2
    assert stats["approved_chunks"] == 4
    assert stats["last_website_verification_at"] == verified_at
    statement = session.execute.await_args_list[0].args[0]
    query = str(statement)
    assert "website_pages.is_stale IS true" in query
    assert "max(website_sources.last_crawled_at)" in query
    assert "knowledge_chunks.status =" in query
    assert "STALE" in statement.compile().params.values()
    assert "FAILED" in statement.compile().params.values()
    assert "APPROVED" in statement.compile().params.values()
    assert "lower(chat_messages.sender_role)" in query
    assert "length(trim(website_pages.cleaned_text))" in query
    published_query = str(session.execute.await_args_list[1].args[0])
    assert "PUBLISHED" in session.execute.await_args_list[1].args[0].compile().params.values()
    assert "knowledge_chunks.embedding IS NOT NULL" in published_query
    assert "knowledge_chunks.is_active IS true" in published_query
    assert stats["satisfaction_score"] == 4.5
    assert stats["rating_count"] == 2


@pytest.mark.asyncio
async def test_stale_website_page_filter_is_tenant_scoped_and_excludes_empty_pages():
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    session = SimpleNamespace(execute=AsyncMock(return_value=result))
    college_id = uuid4()

    pages = await CollegeAdminRepository(session).list_website_pages(
        college_id,
        limit=500,
        stale_only=True,
    )

    assert pages == []
    query = str(session.execute.await_args.args[0])
    assert "website_pages.college_id =" in query
    assert "website_pages.is_stale IS true" in query
    assert "website_pages.content_length >" in query
    assert "length(trim(website_pages.cleaned_text)) >" in query

