"""AIT/RCTI RLS tests for the Phase 20.1 outbox using only the isolated DB harness."""

import uuid
import asyncio
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.database.session import AsyncSessionFactory, set_rls_context, tenant_session
from app.models.college import College
from app.models.document import Document
from app.models.website import CrawlJob, WebsiteSource
from app.services.durable_jobs import (
    claim_dispatch_execution,
    claim_document,
    claim_crawl_job,
    mark_dispatch_finished,
    publish_dispatch,
    record_dispatch,
    reconcile_dispatches,
    release_document_lease,
    renew_dispatch_execution,
    renew_job_lease,
    WORKER_SYSTEM_PRINCIPAL,
    _backfill_legacy_pending_jobs,
)
from app.tasks.document_tasks import _mark_document_failed, _mark_document_processing_status
from tests.config import (
    AIT_COLLEGE_ID, RCTI_COLLEGE_ID, ASYNC_ADMIN_URL, SYNC_ADMIN_URL,
    assert_disposable_loopback_target, verify_safety_guard,
)


@pytest.mark.asyncio
async def test_ait_and_rcti_outbox_rows_are_isolated_for_reads_and_updates():
    assert verify_safety_guard().get("status") == "SAFE"
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")
    ait_id, rcti_id = uuid.UUID(AIT_COLLEGE_ID), uuid.UUID(RCTI_COLLEGE_ID)
    outbox_ids = [uuid.uuid4(), uuid.uuid4()]
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    inserted = False
    try:
        async with admin_engine.connect() as connection:
            exists = await connection.scalar(text("SELECT to_regclass('public.durable_task_outbox') IS NOT NULL"))
        if not exists:
            pytest.skip("isolated test DB has not applied migration 045")

        async with admin_engine.begin() as connection:
            for outbox_id, college_id in zip(outbox_ids, (ait_id, rcti_id)):
                await connection.execute(text("""
                    INSERT INTO public.durable_task_outbox
                        (id, college_id, task_name, task_args, dedupe_key)
                    VALUES (:id, :college_id, 'test.task', '[]'::jsonb, :dedupe_key)
                """), {"id": outbox_id, "college_id": college_id,
                      "dedupe_key": f"phase20-1-rls:{outbox_id}"})
            inserted = True

        async with AsyncSessionFactory() as session:
            async with session.begin():
                await set_rls_context(session, college_id=ait_id, user_id=uuid.uuid4(), is_super_admin=False)
                visible = await session.execute(text("""
                    SELECT id FROM durable_task_outbox WHERE id IN (:ait_id, :rcti_id) ORDER BY id
                """), {"ait_id": outbox_ids[0], "rcti_id": outbox_ids[1]})
                assert [row[0] for row in visible] == [outbox_ids[0]]
                changed = await session.execute(text("""
                    UPDATE durable_task_outbox SET last_error='cross-tenant-attempt' WHERE id=:rcti_id
                """), {"rcti_id": outbox_ids[1]})
                assert changed.rowcount == 0

        async with AsyncSessionFactory() as session:
            async with session.begin():
                await set_rls_context(session, college_id=rcti_id, user_id=uuid.uuid4(), is_super_admin=False)
                visible = await session.execute(text("""
                    SELECT id FROM durable_task_outbox WHERE id IN (:ait_id, :rcti_id) ORDER BY id
                """), {"ait_id": outbox_ids[0], "rcti_id": outbox_ids[1]})
                assert [row[0] for row in visible] == [outbox_ids[1]]
                changed = await session.execute(text("""
                    UPDATE durable_task_outbox SET last_error='cross-tenant-attempt' WHERE id=:ait_id
                """), {"ait_id": outbox_ids[0]})
                assert changed.rowcount == 0
    finally:
        if inserted:
            async with admin_engine.begin() as connection:
                await connection.execute(text("DELETE FROM public.durable_task_outbox WHERE id IN (:ait_id,:rcti_id)"),
                                         {"ait_id": outbox_ids[0], "rcti_id": outbox_ids[1]})
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_forward_migration_047_revokes_outbox_delete_and_is_idempotent():
    assert verify_safety_guard().get("status") == "SAFE"
    assert_disposable_loopback_target(SYNC_ADMIN_URL, expected_user="postgres")
    migration_path = (
        Path(__file__).resolve().parents[2]
        / "database"
        / "migrations"
        / "047_restrict_durable_outbox_delete.sql"
    )
    migration_sql = migration_path.read_text(encoding="utf-8")
    connection = await asyncpg.connect(SYNC_ADMIN_URL)
    try:
        await connection.execute(migration_sql)
        await connection.execute(migration_sql)
        assert await connection.fetchval("""
            SELECT NOT has_table_privilege(
                'college_app_user', 'public.durable_task_outbox', 'DELETE'
            )
        """)
        assert await connection.fetchval("""
            SELECT has_table_privilege(
                'college_app_user', 'public.durable_task_outbox', 'SELECT'
            ) AND has_table_privilege(
                'college_app_user', 'public.durable_task_outbox', 'INSERT'
            ) AND has_table_privilege(
                'college_app_user', 'public.durable_task_outbox', 'UPDATE'
            ) AND NOT has_table_privilege(
                'college_app_user', 'public.durable_task_outbox', 'TRUNCATE'
            ) AND NOT has_table_privilege(
                'college_app_user', 'public.durable_task_outbox', 'REFERENCES'
            ) AND NOT has_table_privilege(
                'college_app_user', 'public.durable_task_outbox', 'TRIGGER'
            )
        """)
        assert await connection.fetchval("""
            SELECT NOT EXISTS (
                SELECT 1
                  FROM pg_class AS relation
                  CROSS JOIN LATERAL aclexplode(
                      COALESCE(relation.relacl, acldefault('r', relation.relowner))
                  ) AS privilege
                 WHERE relation.oid='public.durable_task_outbox'::regclass
                   AND privilege.grantee=0
                   AND privilege.privilege_type='DELETE'
            )
        """)
        assert await connection.fetchval("""
            SELECT NOT EXISTS (
                SELECT 1 FROM pg_policy
                 WHERE polrelid='public.durable_task_outbox'::regclass
                   AND polcmd IN ('d', '*')
            )
        """)
    finally:
        await connection.close()


@pytest.mark.asyncio
async def test_postgres_worker_capability_is_narrow_and_unsigned_identity_is_rejected():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    dispatch_id = await _create_outbox_row(college_id, uuid.uuid4().hex)
    async with tenant_session(
        college_id=None, user_id=WORKER_SYSTEM_PRINCIPAL, is_super_admin=False
    ) as session:
        assert await session.scalar(text("SELECT current_user")) == "college_app_user"
        assert await session.scalar(text("""
            SELECT NOT has_table_privilege(
                current_user, 'public.worker_reconciliation_tenants', 'INSERT'
            ) AND NOT has_table_privilege(
                current_user, 'public.worker_reconciliation_tenants', 'UPDATE'
            ) AND NOT has_table_privilege(
                current_user, 'public.worker_reconciliation_tenants', 'DELETE'
            )
        """)) is True
        assert await session.scalar(text("""
            SELECT has_table_privilege(
                current_user, 'public.durable_task_outbox', 'SELECT'
            ) AND has_table_privilege(
                current_user, 'public.durable_task_outbox', 'INSERT'
            ) AND has_table_privilege(
                current_user, 'public.durable_task_outbox', 'UPDATE'
            ) AND NOT has_table_privilege(
                current_user, 'public.durable_task_outbox', 'DELETE'
            )
        """)) is True
        assert await session.scalar(text("SELECT public.is_durable_worker_context()")) is True
        assert await session.scalar(text("SELECT count(*) FROM durable_task_outbox")) >= 0
        assert await session.scalar(text("SELECT count(*) FROM worker_reconciliation_tenants")) >= 0
        assert await session.scalar(text("SELECT count(*) FROM documents")) == 0
        assert await session.scalar(text("SELECT count(*) FROM crawl_jobs")) == 0
        with pytest.raises(DBAPIError):
            await session.execute(text("""
                DELETE FROM durable_task_outbox
                 WHERE id=:id AND college_id=:college_id
            """), {"id": dispatch_id, "college_id": college_id})
        await session.rollback()

    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        async with admin_engine.connect() as connection:
            assert await connection.scalar(text("""
                SELECT EXISTS (
                    SELECT 1 FROM public.durable_task_outbox
                     WHERE id=:id AND college_id=:college_id
                )
            """), {"id": dispatch_id, "college_id": college_id}) is True
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(text(
                "DELETE FROM public.durable_task_outbox WHERE id=:id"
            ), {"id": dispatch_id})
        await admin_engine.dispose()

    async with AsyncSessionFactory() as session:
        async with session.begin():
            await session.execute(text("""
                SELECT set_config('app.current_user_id', :user_id, true),
                       set_config('app.current_college_id', '', true),
                       set_config('app.is_super_admin', '0', true),
                       set_config('app.request_context_signature', '', true)
            """), {"user_id": str(WORKER_SYSTEM_PRINCIPAL)})
            assert await session.scalar(text("SELECT public.is_durable_worker_context()")) is False


@pytest.mark.asyncio
async def test_postgres_college_insert_trigger_registers_tenant_without_app_dml():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.uuid4()
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        async with tenant_session(
            college_id=None, user_id=uuid.uuid4(), is_super_admin=True
        ) as session:
            session.add(College(
                id=college_id,
                name="Phase 20.2 registry trigger test",
                slug=f"phase-20-2-{college_id.hex}",
                official_domain=f"{college_id.hex}.example.test",
                contact_email=f"phase-20-2-{college_id.hex}@example.test",
                status="PENDING",
                is_active=False,
            ))

        async with tenant_session(
            college_id=None, user_id=WORKER_SYSTEM_PRINCIPAL, is_super_admin=False
        ) as session:
            registered = await session.scalar(text("""
                SELECT EXISTS (
                    SELECT 1 FROM worker_reconciliation_tenants WHERE college_id=:college_id
                )
            """), {"college_id": college_id})
        assert registered is True
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(text("DELETE FROM public.colleges WHERE id=:id"), {"id": college_id})
        await admin_engine.dispose()


async def _create_outbox_row(college_id: uuid.UUID, suffix: str) -> uuid.UUID:
    async with tenant_session(college_id=college_id) as session:
        return await record_dispatch(
            session,
            college_id=college_id,
            task_name="app.tasks.test_durable_outbox_task",
            args=[suffix],
            queue="documents",
            dedupe_key=f"phase20-1:{suffix}",
        )


@pytest.mark.asyncio
async def test_postgres_outbox_publish_ack_duplicate_and_recovery():
    """Exercise durable intent, failed publish recovery, ack-crash replay, and duplicate fencing."""
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    dispatch_id = await _create_outbox_row(college_id, uuid.uuid4().hex)
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        # The broker is unavailable, but Postgres retains the pending intent.
        with patch("app.tasks.celery_app.celery_app.send_task", side_effect=ConnectionError("test broker down")) as send:
            publish_result = await publish_dispatch(dispatch_id)
            assert publish_result == "PENDING"
            assert 1 <= send.call_count <= 3
        async with admin_engine.begin() as connection:
            state, error = (await connection.execute(text("""
                SELECT state, last_error FROM public.durable_task_outbox WHERE id=:id
            """), {"id": dispatch_id})).one()
            assert state == "PENDING"
            assert error == "ConnectionError"
            await connection.execute(text("""
                UPDATE public.durable_task_outbox SET available_at=NOW() WHERE id=:id
            """), {"id": dispatch_id})

        # Redis recovers: republish carries the same stable ID and acknowledges.
        with patch("app.tasks.celery_app.celery_app.send_task") as send:
            assert await publish_dispatch(dispatch_id) == "CELERY"
            assert send.call_args.kwargs["task_id"] == str(dispatch_id)
        assert send.call_args.kwargs["headers"]["durable_college_id"] == str(college_id)

        first_token = await claim_dispatch_execution(str(dispatch_id), college_id)
        assert isinstance(first_token, str)
        assert await claim_dispatch_execution(str(dispatch_id), college_id) is False
        await mark_dispatch_finished(str(dispatch_id), college_id, first_token, success=True)
        assert await claim_dispatch_execution(str(dispatch_id), college_id) is False

        # Crash after Redis accepted the message but before outbox ack: expire
        # publisher lease and confirm reconciliation republishes the same ID.
        crash_id = await _create_outbox_row(college_id, uuid.uuid4().hex)
        from app.services.durable_jobs import _claim_dispatches
        claimed = await _claim_dispatches(limit=1, dispatch_id=crash_id)
        assert len(claimed) == 1
        with patch("app.tasks.celery_app.celery_app.send_task") as send:
            send("first publication", task_id=str(crash_id))
            async with admin_engine.begin() as connection:
                await connection.execute(text("""
                    UPDATE public.durable_task_outbox
                       SET lease_expires_at=NOW() - INTERVAL '1 second'
                     WHERE id=:id
                """), {"id": crash_id})
            result = await reconcile_dispatches(dispatch_id=crash_id)
            assert result["published"] == 1
            assert send.call_args.kwargs["task_id"] == str(crash_id)
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(text("DELETE FROM public.durable_task_outbox WHERE id IN (:id1,:id2)"),
                                     {"id1": dispatch_id, "id2": locals().get("crash_id", dispatch_id)})
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_worker_loss_redelivery_is_fenced_then_recovered_after_execution_lease_expiry():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    dispatch_id = await _create_outbox_row(college_id, uuid.uuid4().hex)
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        async with admin_engine.begin() as connection:
            await connection.execute(text("""
                UPDATE public.durable_task_outbox
                   SET state='PUBLISHED', published_at=NOW()
                 WHERE id=:id AND college_id=:college_id
            """), {"id": dispatch_id, "college_id": college_id})

        old_token = await claim_dispatch_execution(str(dispatch_id), college_id)
        assert isinstance(old_token, str)

        # A broker redelivery while the execution lease is live is rejected
        # before business work; the outbox remains the recovery source.
        assert await claim_dispatch_execution(str(dispatch_id), college_id) is False
        async with admin_engine.begin() as connection:
            await connection.execute(text("""
                UPDATE public.durable_task_outbox
                   SET execution_expires_at=NOW() - INTERVAL '1 second'
                 WHERE id=:id AND college_id=:college_id
            """), {"id": dispatch_id, "college_id": college_id})

        with patch("app.tasks.celery_app.celery_app.send_task") as send:
            result = await reconcile_dispatches(dispatch_id=dispatch_id)
        assert result["published"] == 1
        assert send.call_args.kwargs["task_id"] == str(dispatch_id)

        replacement_token = await claim_dispatch_execution(
            str(dispatch_id), college_id
        )
        assert isinstance(replacement_token, str)
        assert replacement_token != old_token
        assert not await mark_dispatch_finished(
            str(dispatch_id), college_id, old_token, success=True
        )
        assert await mark_dispatch_finished(
            str(dispatch_id), college_id, replacement_token, success=True
        )
        async with admin_engine.connect() as connection:
            state = await connection.scalar(text("""
                SELECT state FROM public.durable_task_outbox WHERE id=:id
            """), {"id": dispatch_id})
        assert state == "COMPLETED"
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(text(
                "DELETE FROM public.durable_task_outbox WHERE id=:id"
            ), {"id": dispatch_id})
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_postgres_reconciler_backfills_pending_crawl_before_publication():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    source_id, job_id = uuid.uuid4(), uuid.uuid4()
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        async with tenant_session(college_id=college_id) as session:
            session.add(WebsiteSource(
                id=source_id, college_id=college_id, base_url=f"https://example.test/{source_id}",
                max_depth=1, max_pages=1, crawl_frequency="WEEKLY", is_active=False,
            ))
            session.add(CrawlJob(id=job_id, college_id=college_id, source_id=source_id, status="PENDING"))
        with patch("app.tasks.celery_app.celery_app.send_task") as send:
            result = await reconcile_dispatches(publish_limit=100)
        assert result["published"] >= 1
        matching = [call for call in send.call_args_list if call.kwargs["args"][0] == str(job_id)]
        assert len(matching) == 1
        assert matching[0].args[0] == "app.tasks.crawler_tasks.run_website_crawl_job"
        assert matching[0].kwargs["task_id"]
        assert matching[0].kwargs["queue"] == "crawlers"

        # Reconciliation must not create another dispatch while the original
        # stable-ID publication is active.
        with patch("app.tasks.celery_app.celery_app.send_task") as second_send:
            await reconcile_dispatches(publish_limit=100)
        assert not any(
            call.kwargs.get("args", [None])[0] == str(job_id)
            for call in second_send.call_args_list
        )
        async with admin_engine.connect() as connection:
            dispatch_count = await connection.scalar(text("""
                SELECT count(*) FROM public.durable_task_outbox
                 WHERE task_args->>0=:job_id
            """), {"job_id": str(job_id)})
        assert dispatch_count == 1
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(text("DELETE FROM public.crawl_jobs WHERE id=:id"), {"id": job_id})
            await connection.execute(text("DELETE FROM public.website_sources WHERE id=:id"), {"id": source_id})
            await connection.execute(text("DELETE FROM public.durable_task_outbox WHERE task_args->>0=:id"),
                                     {"id": str(job_id)})
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_postgres_document_lease_retry_expiry_and_stale_failure_rejection():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    other_college_id = uuid.UUID(RCTI_COLLEGE_ID)
    document_id = uuid.uuid4()
    other_document_id = uuid.uuid4()
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        async with tenant_session(college_id=college_id) as session:
            session.add(Document(
                id=document_id, college_id=college_id, uploaded_by_user_id=None,
                original_filename="phase20-1-lease-test.pdf",
                storage_path=f"test/{document_id}.pdf", mime_type="application/pdf",
                file_size_bytes=32, total_pages=1, checksum_sha256=uuid.uuid4().hex * 2,
                processing_status="PROCESSING", category="GENERAL",
            ))
        async with tenant_session(college_id=other_college_id) as session:
            session.add(Document(
                id=other_document_id, college_id=other_college_id, uploaded_by_user_id=None,
                original_filename="phase20-1-cross-tenant.pdf",
                storage_path=f"test/{other_document_id}.pdf", mime_type="application/pdf",
                file_size_bytes=32, total_pages=1, checksum_sha256=uuid.uuid4().hex * 2,
                processing_status="PROCESSING", category="GENERAL",
            ))

        # AIT cannot claim or modify an RCTI job, including one that could be
        # eligible for lease recovery.
        assert await claim_document(other_document_id, college_id) is None
        async with tenant_session(college_id=college_id) as session:
            cross_tenant_update = await session.execute(text("""
                UPDATE documents SET processing_status='FAILED'
                 WHERE id=:id AND college_id=:other_college_id
            """), {"id": other_document_id, "other_college_id": other_college_id})
            assert cross_tenant_update.rowcount == 0
        retry_token = await claim_document(document_id, college_id)
        assert retry_token
        assert await renew_job_lease("documents", document_id, college_id, retry_token)
        await release_document_lease(document_id, college_id, retry_token)

        # Retryable attempt remains PROCESSING and claimable with a new token.
        retry_token_2 = await claim_document(document_id, college_id)
        assert retry_token_2 and retry_token_2 != retry_token
        async with admin_engine.begin() as connection:
            await connection.execute(text("""
                UPDATE public.documents SET lease_expires_at=NOW() - INTERVAL '1 second'
                 WHERE id=:id AND college_id=:college_id
            """), {"id": document_id, "college_id": college_id})
        terminal_token = await claim_document(document_id, college_id)
        assert terminal_token and terminal_token != retry_token_2

        # A stale attempt cannot renew or write terminal failure; current
        # ownership can perform the terminal update.
        assert not await renew_job_lease("documents", document_id, college_id, retry_token_2)
        await _mark_document_failed(document_id, college_id, "stale test failure", retry_token_2)
        async with tenant_session(college_id=college_id) as session:
            assert await session.scalar(text("SELECT processing_status FROM documents WHERE id=:id"),
                                        {"id": document_id}) == "PROCESSING"
        await _mark_document_failed(document_id, college_id, "terminal test failure", terminal_token)
        async with admin_engine.connect() as connection:
            state = await connection.scalar(text("SELECT processing_status FROM public.documents WHERE id=:id"),
                                            {"id": document_id})
        assert state == "FAILED"
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(text("DELETE FROM public.documents WHERE id=:id"), {"id": document_id})
            await connection.execute(text("DELETE FROM public.documents WHERE id=:id"), {"id": other_document_id})
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_postgres_indexing_state_is_recovered_after_worker_interruption():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    document_id = uuid.uuid4()
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        async with tenant_session(college_id=college_id) as session:
            session.add(Document(
                id=document_id,
                college_id=college_id,
                uploaded_by_user_id=None,
                original_filename="interrupted-indexing.pdf",
                storage_path=f"test/{document_id}.pdf",
                mime_type="application/pdf",
                file_size_bytes=32,
                total_pages=1,
                checksum_sha256=uuid.uuid4().hex * 2,
                processing_status="INDEXING",
                category="GENERAL",
                lease_owner="active-indexing-owner",
            ))
        async with admin_engine.begin() as connection:
            await connection.execute(text("""
                UPDATE public.documents
                   SET lease_expires_at=NOW() + INTERVAL '1 minute'
                 WHERE id=:id AND college_id=:college_id
            """), {"id": document_id, "college_id": college_id})

        assert await claim_document(document_id, college_id) is None
        await _backfill_legacy_pending_jobs()
        async with admin_engine.connect() as connection:
            active_outbox_count = await connection.scalar(text("""
                SELECT count(*) FROM public.durable_task_outbox
                 WHERE task_name='app.tasks.document_tasks.process_pdf_document_task'
                   AND task_args->>0=:document_id
                   AND state IN ('PENDING','PUBLISHING','PUBLISHED','RUNNING')
            """), {"document_id": str(document_id)})
        assert active_outbox_count == 0

        async with admin_engine.begin() as connection:
            await connection.execute(text("""
                UPDATE public.documents SET lease_expires_at=NOW() - INTERVAL '1 second'
                 WHERE id=:id AND college_id=:college_id
            """), {"id": document_id, "college_id": college_id})
        await _backfill_legacy_pending_jobs()
        async with admin_engine.connect() as connection:
            outbox_args = await connection.scalar(text("""
                SELECT task_args FROM public.durable_task_outbox
                 WHERE task_name='app.tasks.document_tasks.process_pdf_document_task'
                   AND task_args->>0=:document_id
                   AND state IN ('PENDING','PUBLISHING','PUBLISHED','RUNNING')
            """), {"document_id": str(document_id)})
        assert outbox_args is not None
        reclaimed_token = await claim_document(document_id, college_id)
        assert reclaimed_token
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(text(
                "DELETE FROM public.durable_task_outbox WHERE task_args->>0=:document_id"
            ), {"document_id": str(document_id)})
            await connection.execute(text(
                "DELETE FROM public.documents WHERE id=:document_id"
            ), {"document_id": document_id})
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_postgres_expired_outbox_execution_token_is_rejected_before_reclaim():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    dispatch_id = await _create_outbox_row(college_id, uuid.uuid4().hex)
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        async with admin_engine.begin() as connection:
            await connection.execute(text("""
                UPDATE public.durable_task_outbox SET state='PUBLISHED', published_at=NOW()
                 WHERE id=:id AND college_id=:college_id
            """), {"id": dispatch_id, "college_id": college_id})
        assert await claim_dispatch_execution(
            str(dispatch_id), uuid.UUID(RCTI_COLLEGE_ID)
        ) is None
        token = await claim_dispatch_execution(str(dispatch_id), college_id)
        assert isinstance(token, str)
        async with admin_engine.begin() as connection:
            await connection.execute(text("""
                UPDATE public.durable_task_outbox
                   SET execution_expires_at=NOW() - INTERVAL '1 second'
                 WHERE id=:id AND college_id=:college_id
            """), {"id": dispatch_id, "college_id": college_id})

        assert not await renew_dispatch_execution(
            str(dispatch_id), uuid.UUID(RCTI_COLLEGE_ID), token
        )
        assert not await mark_dispatch_finished(
            str(dispatch_id), uuid.UUID(RCTI_COLLEGE_ID), token, success=True
        )
        assert not await renew_dispatch_execution(str(dispatch_id), college_id, token)
        assert not await mark_dispatch_finished(
            str(dispatch_id), college_id, token, success=True
        )
        async with admin_engine.connect() as connection:
            state, current_token = (await connection.execute(text("""
                SELECT state, execution_token FROM public.durable_task_outbox WHERE id=:id
            """), {"id": dispatch_id})).one()
        assert state == "RUNNING"
        assert current_token == token
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(text("DELETE FROM public.durable_task_outbox WHERE id=:id"),
                                     {"id": dispatch_id})
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_postgres_replacement_outbox_owner_fences_expired_token():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    dispatch_id = await _create_outbox_row(college_id, uuid.uuid4().hex)
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        async with admin_engine.begin() as connection:
            await connection.execute(text("""
                UPDATE public.durable_task_outbox SET state='PUBLISHED', published_at=NOW()
                 WHERE id=:id AND college_id=:college_id
            """), {"id": dispatch_id, "college_id": college_id})
        old_token = await claim_dispatch_execution(str(dispatch_id), college_id)
        assert isinstance(old_token, str)
        async with admin_engine.begin() as connection:
            await connection.execute(text("""
                UPDATE public.durable_task_outbox
                   SET execution_expires_at=NOW() - INTERVAL '1 second'
                 WHERE id=:id AND college_id=:college_id
            """), {"id": dispatch_id, "college_id": college_id})

        replacement_token = await claim_dispatch_execution(str(dispatch_id), college_id)
        assert isinstance(replacement_token, str)
        assert replacement_token != old_token
        assert not await renew_dispatch_execution(str(dispatch_id), college_id, old_token)
        assert not await mark_dispatch_finished(
            str(dispatch_id), college_id, old_token, success=True
        )
        assert await renew_dispatch_execution(str(dispatch_id), college_id, replacement_token)
        assert await mark_dispatch_finished(
            str(dispatch_id), college_id, replacement_token, success=True
        )
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(text("DELETE FROM public.durable_task_outbox WHERE id=:id"),
                                     {"id": dispatch_id})
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_postgres_expired_document_token_cannot_update_or_fail_before_reclaim():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    document_id = uuid.uuid4()
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        async with tenant_session(college_id=college_id) as session:
            session.add(Document(
                id=document_id, college_id=college_id, uploaded_by_user_id=None,
                original_filename="expired-document-token.pdf",
                storage_path=f"test/{document_id}.pdf", mime_type="application/pdf",
                file_size_bytes=32, total_pages=1, checksum_sha256=uuid.uuid4().hex * 2,
                processing_status="PROCESSING", category="GENERAL",
            ))
        token = await claim_document(document_id, college_id)
        assert token
        async with admin_engine.begin() as connection:
            await connection.execute(text("""
                UPDATE public.documents SET lease_expires_at=NOW() - INTERVAL '1 second'
                 WHERE id=:id AND college_id=:college_id
            """), {"id": document_id, "college_id": college_id})

        assert not await renew_job_lease("documents", document_id, college_id, token)
        assert not await _mark_document_processing_status(
            document_id, college_id, token, "PENDING_REVIEW"
        )
        await _mark_document_failed(document_id, college_id, "stale failure", token)
        async with admin_engine.connect() as connection:
            state = await connection.scalar(text(
                "SELECT processing_status FROM public.documents WHERE id=:id AND college_id=:college_id"
            ), {"id": document_id, "college_id": college_id})
        assert state == "PROCESSING"
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(text("DELETE FROM public.documents WHERE id=:id"), {"id": document_id})
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_postgres_expired_crawl_token_cannot_update_or_fail_before_reclaim():
    assert verify_safety_guard().get("status") == "SAFE"
    from app.services.crawler_service import crawler_service

    college_id = uuid.UUID(AIT_COLLEGE_ID)
    source_id, job_id = uuid.uuid4(), uuid.uuid4()
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        async with tenant_session(college_id=college_id) as session:
            session.add(WebsiteSource(
                id=source_id, college_id=college_id, base_url=f"https://example.test/{source_id}",
                max_depth=1, max_pages=1, crawl_frequency="WEEKLY", is_active=False,
            ))
            session.add(CrawlJob(id=job_id, college_id=college_id, source_id=source_id, status="PENDING"))
        token = await claim_crawl_job(job_id, college_id)
        assert token
        async with admin_engine.begin() as connection:
            await connection.execute(text("""
                UPDATE public.crawl_jobs SET lease_expires_at=NOW() - INTERVAL '1 second'
                 WHERE id=:id AND college_id=:college_id
            """), {"id": job_id, "college_id": college_id})

        with pytest.raises(RuntimeError, match="lease ownership was lost"):
            async with tenant_session(college_id=college_id) as session:
                await crawler_service._update_job_progress(
                    session, job_id, 10, 5, 0, token
                )
        async with tenant_session(college_id=college_id) as session:
            await crawler_service._fail_job(session, job_id, "stale failure", token)
        async with admin_engine.connect() as connection:
            state, discovered = (await connection.execute(text("""
                SELECT status, pages_discovered FROM public.crawl_jobs
                 WHERE id=:id AND college_id=:college_id
            """), {"id": job_id, "college_id": college_id})).one()
        assert state == "RUNNING"
        assert discovered == 0
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(text("DELETE FROM public.crawl_jobs WHERE id=:id"), {"id": job_id})
            await connection.execute(text("DELETE FROM public.website_sources WHERE id=:id"), {"id": source_id})
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_postgres_lease_loss_during_blocking_pdf_extraction_stops_business_completion(monkeypatch):
    assert verify_safety_guard().get("status") == "SAFE"
    from app.services.document_service import document_service
    from app.services.knowledge_service import knowledge_service
    from app.tasks import document_tasks

    college_id = uuid.UUID(AIT_COLLEGE_ID)
    document_id = uuid.uuid4()
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    extraction_started = threading.Event()
    extraction_release = threading.Event()
    extraction_finished = threading.Event()

    def blocking_pdf_pipeline(**_kwargs):
        extraction_started.set()
        extraction_release.wait(timeout=10)
        extraction_finished.set()
        page = SimpleNamespace(
            page_number=1, extracted_text="Verified PDF content " * 8,
            is_scanned=True, ocr_applied=True, ocr_confidence=90.0,
            tables_markdown=[], has_tables=False, word_count=24, char_count=160,
        )
        return {"title": "Blocking OCR", "total_pages": 1, "pages": [page], "ocr_applied": True}

    async def get_pdf_bytes(*_args, **_kwargs):
        return b"local test PDF bytes"

    try:
        async with tenant_session(college_id=college_id) as session:
            session.add(Document(
                id=document_id, college_id=college_id, uploaded_by_user_id=None,
                original_filename="blocking-ocr.pdf",
                storage_path=f"test/{document_id}.pdf", mime_type="application/pdf",
                file_size_bytes=32, total_pages=1, checksum_sha256=uuid.uuid4().hex * 2,
                processing_status="QUEUED", category="GENERAL",
            ))
        token = await claim_document(document_id, college_id)
        assert token
        monkeypatch.setattr(document_tasks, "LEASE_RENEW_SECONDS", 0.02)
        with patch("app.services.document_service.document_storage_service.get_file_bytes",
                   side_effect=get_pdf_bytes), \
             patch("app.services.document_service.pdf_processor.process_pdf",
                   side_effect=blocking_pdf_pipeline), \
             patch.object(knowledge_service, "process_document_pages", new=AsyncMock()) as indexing:
            work = asyncio.create_task(document_tasks.run_with_renewable_lease(
                document_service.execute_document_processing(document_id, college_id, token),
                "documents", document_id, college_id, token,
            ))
            assert await asyncio.to_thread(extraction_started.wait, 3)
            async with admin_engine.begin() as connection:
                await connection.execute(text("""
                    UPDATE public.documents SET lease_expires_at=NOW() - INTERVAL '1 second'
                     WHERE id=:id AND college_id=:college_id
                """), {"id": document_id, "college_id": college_id})
            with pytest.raises(RuntimeError, match="lease ownership was lost"):
                await asyncio.wait_for(work, timeout=3)
            extraction_release.set()
            assert await asyncio.to_thread(extraction_finished.wait, 3)
            indexing.assert_not_awaited()

        async with admin_engine.connect() as connection:
            status = await connection.scalar(text(
                "SELECT processing_status FROM public.documents WHERE id=:id AND college_id=:college_id"
            ), {"id": document_id, "college_id": college_id})
            page_count = await connection.scalar(text(
                "SELECT count(*) FROM public.document_pages WHERE document_id=:id"
            ), {"id": document_id})
        assert status == "PROCESSING"
        assert page_count == 0
    finally:
        extraction_release.set()
        async with admin_engine.begin() as connection:
            await connection.execute(text("DELETE FROM public.documents WHERE id=:id"), {"id": document_id})
        await admin_engine.dispose()
