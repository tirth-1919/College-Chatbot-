"""Tenant-scoped durable task dispatch and fenced job leases.

PostgreSQL is the source of truth; Redis/Celery messages are wake-up hints. All
outbox and job access goes through the least-privilege application role with a
signed tenant (or signed platform-system) RLS context.
"""

import json
import asyncio
import logging
import uuid
from typing import Any

from sqlalchemy import text

from app.database.session import tenant_session

logger = logging.getLogger("college_chatbot.durable_jobs")
LEASE_SECONDS = 60
LEASE_RENEW_SECONDS = 20
OUTBOX_LEASE_SECONDS = 30
# A non-human principal identifies the worker's signed capability context.
# Migration 046 authorizes this principal only for the outbox and reconciliation
# tenant registry; it is deliberately not marked platform-super-admin.
WORKER_SYSTEM_PRINCIPAL = uuid.UUID("00000000-0000-4000-8000-000000000020")


def _worker_session(college_id: uuid.UUID | None = None):
    """Signed worker capability context; tenant-scoped when a college is given."""
    return tenant_session(
        college_id=college_id,
        user_id=WORKER_SYSTEM_PRINCIPAL,
        is_super_admin=False,
    )


async def record_dispatch(session: Any, *, college_id: uuid.UUID, task_name: str,
                          args: list[Any], queue: str | None, dedupe_key: str,
                          countdown: int = 0) -> uuid.UUID:
    """Insert an outbox record into the caller's transaction."""
    dispatch_id = uuid.uuid4()
    await session.execute(text("""
        INSERT INTO durable_task_outbox
             (id, college_id, task_name, task_args, queue_name, countdown_seconds, dedupe_key,
             state, available_at, created_at, updated_at)
        VALUES (:id, :college_id, :task_name, CAST(:task_args AS jsonb), :queue, :countdown,
                :dedupe_key, 'PENDING', NOW(), NOW(), NOW())
        ON CONFLICT (college_id, dedupe_key) DO NOTHING
    """), {"id": str(dispatch_id), "college_id": str(college_id), "task_name": task_name,
          "task_args": json.dumps(args), "queue": queue, "dedupe_key": dedupe_key,
          "countdown": countdown})
    result = await session.execute(text("""
        SELECT id FROM durable_task_outbox WHERE college_id=:college_id AND dedupe_key=:dedupe_key
    """), {"college_id": str(college_id), "dedupe_key": dedupe_key})
    return uuid.UUID(str(result.scalar_one()))


async def enqueue_dispatch(
    *, college_id: uuid.UUID, task_name: str, args: list[Any], queue: str | None = None,
    dedupe_key: str, countdown: int = 0,
) -> uuid.UUID:
    """Persist a task intent before any Redis publication is attempted."""
    async with tenant_session(college_id=college_id) as session:
        return await record_dispatch(session, college_id=college_id, task_name=task_name,
                                     args=args, queue=queue, dedupe_key=dedupe_key,
                                     countdown=countdown)


async def _claim_dispatches(limit: int = 25, dispatch_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    """Atomically lease due outbox rows. The signed system context is RLS, not a DB bypass."""
    token = str(uuid.uuid4())
    async with _worker_session() as session:
        result = await session.execute(text("""
            WITH candidates AS (
                SELECT id FROM durable_task_outbox
                 WHERE available_at <= NOW()
                   AND (CAST(:dispatch_id AS uuid) IS NULL OR id = CAST(:dispatch_id AS uuid))
                   AND (state = 'PENDING'
                        OR (state = 'PUBLISHING' AND lease_expires_at < NOW())
                        OR (state = 'RUNNING' AND execution_expires_at < NOW())
                        OR (state = 'PUBLISHED' AND published_at < NOW() - INTERVAL '5 minutes'))
                 ORDER BY created_at
                 FOR UPDATE SKIP LOCKED LIMIT :limit
            )
            UPDATE durable_task_outbox o
               SET state = 'PUBLISHING', lease_token = :token,
                   lease_expires_at = NOW() + (:lease_seconds * INTERVAL '1 second'),
                   attempts = attempts + 1, last_attempt_at = NOW(), updated_at = NOW()
              FROM candidates c WHERE o.id = c.id
            RETURNING o.id, o.college_id, o.task_name, o.task_args, o.queue_name,
                      o.lease_token, o.attempts, o.countdown_seconds
        """), {"limit": limit, "token": token, "lease_seconds": OUTBOX_LEASE_SECONDS,
              "dispatch_id": str(dispatch_id) if dispatch_id else None})
        return [dict(row._mapping) for row in result.fetchall()]


async def _backfill_legacy_pending_jobs() -> int:
    """Close the row-commit/outbox-insert crash window for crawl and PDF jobs."""
    async with _worker_session() as session:
        tenant_rows = await session.execute(text(
            "SELECT college_id FROM worker_reconciliation_tenants ORDER BY college_id"
        ))
        college_ids = [uuid.UUID(str(row.college_id)) for row in tenant_rows.fetchall()]

    count = 0
    for college_id in college_ids:
        # Business rows are always scanned under their tenant's signed RLS
        # context; the worker capability itself cannot read cross-tenant jobs.
        async with _worker_session(college_id) as session:
            crawls = await session.execute(text("""
                SELECT j.id, j.college_id, j.source_id, j.initiated_by_user_id
                  FROM crawl_jobs j
                 WHERE j.status IN ('PENDING','IN_PROGRESS','RUNNING')
                   AND (j.status='PENDING' OR j.lease_expires_at IS NULL OR j.lease_expires_at < NOW())
                   AND NOT EXISTS (
                       SELECT 1 FROM durable_task_outbox o
                        WHERE o.task_name='app.tasks.crawler_tasks.run_website_crawl_job'
                          AND o.task_args->>0=j.id::text AND o.state IN ('PENDING','PUBLISHING','PUBLISHED','RUNNING')
                   )
                 ORDER BY j.created_at LIMIT 100
            """))
            docs = await session.execute(text("""
                SELECT d.id, d.college_id FROM documents d
                 WHERE d.processing_status IN ('QUEUED','UPLOADED','REPROCESSING','PROCESSING','INDEXING')
                   AND (d.processing_status NOT IN ('PROCESSING','INDEXING')
                        OR d.lease_expires_at IS NULL OR d.lease_expires_at < NOW())
                   AND NOT EXISTS (
                       SELECT 1 FROM durable_task_outbox o
                        WHERE o.task_name='app.tasks.document_tasks.process_pdf_document_task'
                          AND o.task_args->>0=d.id::text AND o.state IN ('PENDING','PUBLISHING','PUBLISHED','RUNNING')
                   )
                 ORDER BY d.created_at LIMIT 100
            """))
            for row in crawls.fetchall():
                args = [str(row.id), str(row.college_id), str(row.source_id)]
                if row.initiated_by_user_id:
                    args.append(str(row.initiated_by_user_id))
                await session.execute(text("""
                    INSERT INTO durable_task_outbox
                        (college_id, task_name, task_args, queue_name, dedupe_key, state, available_at)
                    VALUES (:college_id, 'app.tasks.crawler_tasks.run_website_crawl_job',
                        CAST(:args AS jsonb), 'crawlers', :dedupe_key, 'PENDING', NOW())
                    ON CONFLICT (college_id, dedupe_key) DO NOTHING
                """), {"college_id": str(row.college_id), "args": json.dumps(args),
                      "dedupe_key": f"crawl-reconcile:{row.id}"})
                count += 1
            for row in docs.fetchall():
                await session.execute(text("""
                    INSERT INTO durable_task_outbox
                        (college_id, task_name, task_args, queue_name, dedupe_key, state, available_at)
                    VALUES (:college_id, 'app.tasks.document_tasks.process_pdf_document_task',
                        CAST(:args AS jsonb), 'documents', :dedupe_key, 'PENDING', NOW())
                    ON CONFLICT (college_id, dedupe_key) DO NOTHING
                """), {"college_id": str(row.college_id), "args": json.dumps([str(row.id), str(row.college_id)]),
                      "dedupe_key": f"pdf-reconcile:{row.id}"})
                count += 1
    return count


async def reconcile_dispatches(publish_limit: int = 25, dispatch_id: uuid.UUID | None = None) -> dict[str, int]:
    """Publish pending intents and recover expired publisher leases."""
    from app.tasks.celery_app import celery_app

    recovered = 0 if dispatch_id else await _backfill_legacy_pending_jobs()
    rows = await _claim_dispatches(publish_limit, dispatch_id)
    published = failed = 0
    for row in rows:
        try:
            args = row["task_args"]
            if isinstance(args, str):
                args = json.loads(args)
            celery_app.send_task(row["task_name"], args=args, queue=row["queue_name"], task_id=str(row["id"]),
                                 countdown=int(row["countdown_seconds"] or 0),
                                 headers={
                                     "durable_outbox": True,
                                     "durable_college_id": str(row["college_id"]),
                                 })
            async with tenant_session(college_id=uuid.UUID(str(row["college_id"]))) as session:
                await session.execute(text("""
                    UPDATE durable_task_outbox
                       SET state='PUBLISHED', published_at=NOW(), lease_token=NULL,
                           lease_expires_at=NULL, last_error=NULL, updated_at=NOW()
                                         WHERE id=:id AND college_id=:college_id AND state='PUBLISHING' AND lease_token=:token
                                             AND lease_expires_at > NOW()
                """), {"id": str(row["id"]), "college_id": str(row["college_id"]), "token": row["lease_token"]})
            published += 1
        except Exception as exc:
            logger.warning("Durable dispatch publish failed (%s)", type(exc).__name__)
            async with tenant_session(college_id=uuid.UUID(str(row["college_id"]))) as session:
                await session.execute(text("""
                    UPDATE durable_task_outbox
                       SET state='PENDING', lease_token=NULL, lease_expires_at=NULL,
                           last_error=:error, available_at=NOW() + INTERVAL '1 second', updated_at=NOW()
                                         WHERE id=:id AND college_id=:college_id AND state='PUBLISHING' AND lease_token=:token
                                             AND lease_expires_at > NOW()
                """), {"id": str(row["id"]), "college_id": str(row["college_id"]),
                      "token": row["lease_token"], "error": type(exc).__name__[:120]})
            failed += 1
    return {"recovered": recovered, "claimed": len(rows), "published": published, "failed": failed}


async def publish_dispatch(dispatch_id: uuid.UUID) -> str:
    for attempt in range(3):
        result = await reconcile_dispatches(publish_limit=1, dispatch_id=dispatch_id)
        if result["published"]:
            return "CELERY"
        if attempt < 2:
            await asyncio.sleep(0.6 * (attempt + 1))
    return "PENDING"


async def claim_dispatch_execution(
    task_id: str, college_id: uuid.UUID
) -> str | bool | None:
    """Fence duplicate Celery deliveries; None means this is not an outbox task."""
    token = str(uuid.uuid4())
    async with _worker_session() as session:
        result = await session.execute(text("""
            UPDATE durable_task_outbox SET state='RUNNING',
                execution_token=:token, execution_expires_at=NOW() + INTERVAL '60 seconds', updated_at=NOW()
             WHERE id=:id AND college_id=:college_id AND (
                 state IN ('PUBLISHING','PUBLISHED') OR
                 (state='RUNNING' AND execution_expires_at < NOW())
             ) RETURNING id
        """), {"id": task_id, "college_id": str(college_id), "token": token})
        if result.scalar_one_or_none():
            return token
        exists = await session.execute(text("""
            SELECT 1 FROM durable_task_outbox WHERE id=:id AND college_id=:college_id
        """), {"id": task_id, "college_id": str(college_id)})
        return False if exists.scalar_one_or_none() else None


async def renew_dispatch_execution(
    task_id: str, college_id: uuid.UUID, token: str
) -> bool:
    async with _worker_session() as session:
        result = await session.execute(text("""
            UPDATE durable_task_outbox SET execution_expires_at=NOW() + INTERVAL '60 seconds', updated_at=NOW()
             WHERE id=:id AND college_id=:college_id
               AND state='RUNNING' AND execution_token=:token
               AND execution_expires_at > NOW()
        """), {"id": task_id, "college_id": str(college_id), "token": token})
        return result.rowcount == 1


async def mark_dispatch_finished(
    task_id: str,
    college_id: uuid.UUID,
    token: str,
    *,
    success: bool,
    retrying: bool = False,
    error: str | None = None,
) -> bool:
    state = "COMPLETED" if success else ("PUBLISHED" if retrying else "FAILED")
    async with _worker_session() as session:
        result = await session.execute(text("""
            UPDATE durable_task_outbox SET state=:state,
                available_at=CASE WHEN :retrying THEN NOW() + INTERVAL '20 seconds' ELSE available_at END,
                published_at=CASE WHEN :retrying THEN NOW() ELSE published_at END,
                execution_expires_at=NULL, execution_token=NULL,
                last_error=CASE WHEN :success THEN NULL
                                WHEN :retrying THEN 'retry_scheduled'
                                ELSE COALESCE(:error, 'task_failed') END,
                updated_at=NOW()
                         WHERE id=:id AND college_id=:college_id
                             AND state='RUNNING' AND execution_token=:token
                             AND execution_expires_at > NOW()
        """), {"id": task_id, "college_id": str(college_id), "token": token,
               "state": state, "success": success, "retrying": retrying,
               "error": error})
        return result.rowcount == 1


async def lock_document_workflow(
    session: Any,
    college_id: uuid.UUID,
    document_id: uuid.UUID,
    *,
    wait: bool = True,
) -> bool:
    """Serialize document indexing, processing claims, and admin approval."""
    lock_function = (
        "pg_advisory_xact_lock" if wait else "pg_try_advisory_xact_lock"
    )
    result = await session.execute(text(f"""
        SELECT {lock_function}(hashtextextended(:lock_key, 0))
    """), {"lock_key": f"{college_id}:{document_id}"})
    return True if wait else bool(result.scalar_one())


async def queue_durable_task(
    *, college_id: uuid.UUID, task_name: str, args: list[Any], dedupe_key: str,
    queue: str | None = None, countdown: int = 0,
) -> str:
    """Persist first, then make a bounded immediate reconciliation attempt.

    A broker error deliberately returns PENDING rather than failure: PostgreSQL
    retains the intent and the worker/API reconciliation loop will retry it.
    """
    if not __import__("app.core.config", fromlist=["settings"]).settings.CELERY_PUBLISHING_ENABLED:
        return "UNAVAILABLE"
    try:
        dispatch_id = await enqueue_dispatch(college_id=college_id, task_name=task_name, args=args,
                                             queue=queue, dedupe_key=dedupe_key, countdown=countdown)
        return await publish_dispatch(dispatch_id)
    except Exception as exc:
        logger.warning("Could not persist or publish task intent (%s)", type(exc).__name__)
        return "UNAVAILABLE"


async def _claim_job(table: str, id_column: str, job_id: uuid.UUID, college_id: uuid.UUID) -> str | None:
    token = str(uuid.uuid4())
    status_column = "status" if table == "crawl_jobs" else "processing_status"
    eligible = "('PENDING','IN_PROGRESS','RUNNING')" if table == "crawl_jobs" else "('QUEUED','UPLOADED','PROCESSING','REPROCESSING','INDEXING')"
    async with tenant_session(college_id=college_id) as session:
        if table == "documents":
            await lock_document_workflow(session, college_id, job_id)
        result = await session.execute(text(f"""
            UPDATE {table}
               SET {status_column} = :running, lease_owner = :token,
                   lease_expires_at = NOW() + (:seconds * INTERVAL '1 second'), last_heartbeat_at = NOW(),
                   attempt_count = attempt_count + 1,
                   idempotency_key = COALESCE(idempotency_key, :idempotency)
             WHERE {id_column} = :job_id AND college_id = :college_id
               AND {status_column} IN {eligible}
               AND (lease_expires_at IS NULL OR lease_expires_at < NOW())
            RETURNING lease_owner
        """), {"running": "RUNNING" if table == "crawl_jobs" else "PROCESSING",
              "token": token, "seconds": LEASE_SECONDS,
              "job_id": str(job_id), "college_id": str(college_id), "idempotency": f"{table}:{job_id}"})
        return token if result.scalar_one_or_none() else None


async def claim_crawl_job(job_id: uuid.UUID, college_id: uuid.UUID) -> str | None:
    return await _claim_job("crawl_jobs", "id", job_id, college_id)


async def claim_document(document_id: uuid.UUID, college_id: uuid.UUID) -> str | None:
    return await _claim_job("documents", "id", document_id, college_id)


async def claim_document_indexing(
    document_id: uuid.UUID, college_id: uuid.UUID
) -> str | None:
    """Lease an already-extracted document for explicit indexing."""
    token = str(uuid.uuid4())
    async with tenant_session(college_id=college_id) as session:
        await lock_document_workflow(session, college_id, document_id)
        result = await session.execute(text("""
            UPDATE documents
               SET processing_status='INDEXING',
                   lease_owner=:token,
                   lease_expires_at=NOW() + (:seconds * INTERVAL '1 second'),
                   last_heartbeat_at=NOW(),
                   attempt_count=attempt_count + 1
             WHERE id=:document_id AND college_id=:college_id
               AND processing_status IN ('PENDING_REVIEW','INDEXING')
               AND (lease_expires_at IS NULL OR lease_expires_at < NOW())
            RETURNING lease_owner
        """), {"token": token, "seconds": LEASE_SECONDS,
               "document_id": str(document_id), "college_id": str(college_id)})
        return token if result.scalar_one_or_none() else None


async def renew_job_lease(table: str, job_id: uuid.UUID, college_id: uuid.UUID, token: str) -> bool:
    if table not in {"crawl_jobs", "documents"}:
        raise ValueError("Unsupported durable job table")
    async with tenant_session(college_id=college_id) as session:
        result = await session.execute(text(f"""
            UPDATE {table} SET lease_expires_at=NOW() + (:seconds * INTERVAL '1 second'),
                   last_heartbeat_at=NOW()
             WHERE id=:job_id AND college_id=:college_id AND lease_owner=:token
               AND lease_expires_at > NOW()
        """), {"seconds": LEASE_SECONDS, "job_id": str(job_id), "college_id": str(college_id), "token": token})
        return result.rowcount == 1


async def release_job_lease(table: str, job_id: uuid.UUID, college_id: uuid.UUID, token: str) -> bool:
    if table not in {"crawl_jobs", "documents"}:
        raise ValueError("Unsupported durable job table")
    async with tenant_session(college_id=college_id) as session:
        result = await session.execute(text(f"""
            UPDATE {table} SET lease_owner=NULL, lease_expires_at=NULL, last_heartbeat_at=NOW()
                         WHERE id=:job_id AND college_id=:college_id AND lease_owner=:token
                             AND lease_expires_at > NOW()
        """), {"job_id": str(job_id), "college_id": str(college_id), "token": token})
        return result.rowcount == 1


async def release_crawl_lease(job_id: uuid.UUID, college_id: uuid.UUID, token: str) -> bool:
    return await release_job_lease("crawl_jobs", job_id, college_id, token)


async def release_document_lease(document_id: uuid.UUID, college_id: uuid.UUID, token: str) -> bool:
    return await release_job_lease("documents", document_id, college_id, token)
