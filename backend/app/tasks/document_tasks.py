"""Celery Document Processing & OCR Background Task Definitions.

Executes asynchronous PDF deconstruction, table parsing, and OCR
with tenant isolation through durable worker dispatch.
"""

import asyncio
import concurrent.futures
import logging
import threading
from typing import Optional
import uuid

from app.services.document_service import document_service
from app.tasks.celery_app import celery_app
from app.services.durable_jobs import (
    claim_document,
    lock_document_workflow,
    release_document_lease,
    renew_job_lease,
    LEASE_RENEW_SECONDS,
)
from app.core.config import settings
from app.tasks.execution_context import get_lease_lost_event
from app.services.document_processing_runner import (
    execute_document_processing_in_subprocess,
)

logger = logging.getLogger("college_chatbot.tasks.document")


# ---------------------------------------------------------------------------
# Persistent worker event loop
# ---------------------------------------------------------------------------
# The SQLAlchemy async engine (``app.database.connection.async_engine``) binds
# its pooled connections to the event loop that opened them.  Calling
# ``asyncio.run()`` for every Celery task creates and tears down a fresh loop
# each time, leaving the engine's connection pool full of connections bound to
# already-closed loops.  The next task then fails with
# ``RuntimeError: Event loop is closed`` (and, once the pool is further
# corrupted, with ``not enough values to unpack ...``) — and the document is
# left permanently stuck in QUEUED because even the FAILED-status update (which
# also used ``asyncio.run``) hits the same dead connections.
#
# Running one long-lived event loop in a background daemon thread keeps every
# pooled connection valid for the lifetime of the worker process and avoids
# unsafe event-loop nesting inside the synchronous Celery task body.  This
# preserves the existing retry behaviour (any exception raised by the
# coroutine still propagates to the task body) and tenant isolation (the
# services and ``tenant_session`` calls are unchanged).
_worker_loop: "Optional[asyncio.AbstractEventLoop]" = None
_worker_loop_lock = threading.Lock()


def _get_worker_loop() -> "asyncio.AbstractEventLoop":
    """Lazily create and start a single persistent event loop for the worker.

    The loop is reused for every subsequent task in this process, so the async
    engine's pooled connections always remain bound to a live loop.
    """
    global _worker_loop
    if _worker_loop is not None and not _worker_loop.is_closed():
        return _worker_loop
    with _worker_loop_lock:
        if _worker_loop is None or _worker_loop.is_closed():
            loop = asyncio.new_event_loop()
            thread = threading.Thread(
                target=loop.run_forever,
                name="celery-async-worker-loop",
                daemon=True,
            )
            thread.start()
            _worker_loop = loop
    return _worker_loop


def run_async(coro):
    """Run *coro* on the worker's persistent event loop and return its result.

    Safe to call from the synchronous Celery task body — it does not create or
    close an event loop.  Any exception raised by the coroutine propagates to
    the caller, preserving the existing retry / FAILED-status behaviour.
    """
    loop = _get_worker_loop()
    started = threading.Event()
    finished = threading.Event()

    async def tracked():
        started.set()
        try:
            return await coro
        finally:
            finished.set()

    future = asyncio.run_coroutine_threadsafe(tracked(), loop)
    while True:
        try:
            return future.result(timeout=0.1)
        except concurrent.futures.TimeoutError:
            lost_event = get_lease_lost_event()
            if lost_event and lost_event.is_set():
                future.cancel()
                if started.wait(timeout=5) and not finished.wait(timeout=10):
                    raise RuntimeError(
                        "Cancelled durable task did not finish its cleanup"
                    )
                raise RuntimeError("Durable task lease ownership was lost")


async def run_with_renewable_lease(
    coro,
    table: str,
    job_id: uuid.UUID,
    college_id: uuid.UUID,
    token: str,
    cancellation_event: threading.Event | None = None,
):
    """Renew a fenced lease every 20s and cancel work immediately if ownership is lost."""
    work = asyncio.create_task(coro)
    try:
        while True:
            done, _ = await asyncio.wait({work}, timeout=LEASE_RENEW_SECONDS)
            if done:
                return await work
            if not await renew_job_lease(table, job_id, college_id, token):
                if cancellation_event is not None:
                    cancellation_event.set()
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
                raise RuntimeError("Durable job lease ownership was lost")
    except asyncio.CancelledError:
        if cancellation_event is not None:
            cancellation_event.set()
        work.cancel()
        await asyncio.gather(work, return_exceptions=True)
        raise
    finally:
        if not work.done():
            if cancellation_event is not None:
                cancellation_event.set()
            work.cancel()
        await asyncio.gather(work, return_exceptions=True)


def _run_mark_failed_sync(
    document_id: uuid.UUID,
    college_id: uuid.UUID,
    reason: str,
    lease_token: Optional[str] = None,
) -> None:
    """Run _mark_document_failed from a synchronous (non-async) context.

    This is only safe to call when there is no running event loop on the current
    thread — i.e. from a Celery synchronous task worker.  It runs the update on
    the worker's single persistent event loop (see ``run_async``) instead of
    creating a throwaway loop with ``asyncio.run()``, so the async engine's
    pooled connections stay bound to a live loop across retries.

    For async callers (FastAPI route handlers) use await _mark_document_failed()
    directly instead of going through this function.
    """
    run_async(_mark_document_failed(document_id, college_id, reason, lease_token))


@celery_app.task(
    name="app.tasks.document_tasks.process_pdf_document_task",
    bind=True,
    max_retries=2,
    acks_late=True,
    reject_on_worker_lost=True,
)
def process_pdf_document_task(self, document_id_str: str, college_id_str: str):
    """Celery background worker task for PDF text extraction and OCR."""
    logger.info("Starting Celery document processing task: doc=%s, college=%s", document_id_str, college_id_str)
    document_id = uuid.UUID(document_id_str)
    college_id = uuid.UUID(college_id_str)
    lease_token: Optional[str] = None
    cancellation_event = get_lease_lost_event()
    owns_cancellation_event = cancellation_event is None
    if cancellation_event is None:
        cancellation_event = threading.Event()
        from app.tasks.execution_context import set_lease_lost_event
        set_lease_lost_event(cancellation_event)
    try:
        lease_token = "test" if settings.ENVIRONMENT.strip().lower() == "test" else run_async(
            claim_document(document_id, college_id)
        )
        if not lease_token:
            logger.info("Ignoring duplicate or already leased document delivery: %s", document_id_str)
            return {"success": True, "status": "ALREADY_CLAIMED"}
        if settings.ENVIRONMENT.strip().lower() == "test":
            processing = document_service.execute_document_processing(
                document_id=document_id,
                college_id=college_id,
                lease_token=lease_token,
            )
        else:
            processing = execute_document_processing_in_subprocess(
                document_id=document_id,
                college_id=college_id,
                lease_token=lease_token,
                cancellation_event=cancellation_event,
            )
        result = run_async(
            run_with_renewable_lease(
                processing,
                "documents",
                document_id,
                college_id,
                lease_token,
                cancellation_event,
            )
        )
        # Service-level failures participate in Celery retry just like exceptions.
        if isinstance(result, dict) and not result.get("success", True):
            logger.error(
                "Document processing returned failure for %s: %s",
                document_id_str,
                result.get("error"),
            )
            raise RuntimeError(str(result.get("error") or "Document processing failed"))
        return result
    except Exception as exc:
        logger.error("Celery document task failed for %s: %s", document_id_str, str(exc), exc_info=True)
        retries = getattr(getattr(self, "request", None), "retries", 0)
        max_retries = getattr(self, "max_retries", 2)
        terminal = retries >= max_retries
        if terminal:
            try:
                _run_mark_failed_sync(document_id, college_id, f"Task execution error: {exc}", lease_token)
            except Exception:
                logger.exception("Could not update document status to FAILED for %s", document_id_str)
            raise
        # Keep PROCESSING claimable after token-checked release. Celery will
        # consume the retry as a new unique attempt.
        raise self.retry(exc=exc, countdown=15)
    except BaseException:
        cancellation_event.set()
        raise
    finally:
        try:
            if settings.ENVIRONMENT.strip().lower() != "test" and locals().get("lease_token"):
                run_async(release_document_lease(document_id, college_id, lease_token))
        except Exception:
            logger.exception("Could not release document lease for %s", document_id_str)
        if owns_cancellation_event:
            from app.tasks.execution_context import set_lease_lost_event
            set_lease_lost_event(None)


async def _mark_document_failed(
    document_id: uuid.UUID,
    college_id: uuid.UUID,
    reason: str,
    lease_token: Optional[str] = None,
) -> None:
    """Sets a document's processing_status to FAILED with the given reason."""
    from datetime import datetime, timezone
    from app.database.session import tenant_session
    from sqlalchemy import text

    try:
        async with tenant_session(college_id=college_id) as session:
            await session.execute(text("""
                UPDATE documents SET processing_status='FAILED', failure_reason=:reason, updated_at=:now
                 WHERE id=:document_id AND college_id=:college_id
                   AND lease_owner=:lease_token
                   AND lease_expires_at > NOW()
            """), {"reason": reason, "now": datetime.now(timezone.utc),
                  "document_id": str(document_id), "college_id": str(college_id),
                  "lease_token": lease_token})
    except Exception:
        logger.exception(
            "Failed to mark document %s as FAILED in database",
            document_id,
        )


async def _mark_document_processing_status(
    document_id: uuid.UUID,
    college_id: uuid.UUID,
    lease_token: str,
    status: str,
    *,
    failure_reason: str | None = None,
) -> bool:
    """Write a worker-owned document status only while its fencing lease is live."""
    from sqlalchemy import text
    from app.database.session import tenant_session

    if status not in {"PROCESSING", "INDEXING", "PENDING_REVIEW"}:
        raise ValueError("Unsupported processing status")
    async with tenant_session(college_id=college_id) as session:
        await lock_document_workflow(session, college_id, document_id)
        result = await session.execute(text("""
            UPDATE documents
               SET processing_status=:status, failure_reason=:failure_reason, updated_at=NOW()
             WHERE id=:document_id AND college_id=:college_id
               AND processing_status IN ('PROCESSING','INDEXING','PENDING_REVIEW')
               AND lease_owner=:lease_token AND lease_expires_at > NOW()
        """), {"document_id": str(document_id), "college_id": str(college_id),
               "lease_token": lease_token, "status": status,
               "failure_reason": failure_reason})
        return result.rowcount == 1


async def dispatch_document_processing(
    document_id: uuid.UUID,
    college_id: uuid.UUID,
    dedupe_key: Optional[str] = None,
) -> str:
    """Dispatch document processing only to the durable Celery queue.

    This is an async function so that the FAILED status update can be awaited
    directly when called from an async FastAPI route handler.  Calling
    loop.run_until_complete() or asyncio.run() from inside a running event loop
    raises RuntimeError; awaiting _mark_document_failed avoids that entirely.

    Returns:
        Execution mode: 'CELERY' or 'UNAVAILABLE'
    """
    doc_id_str = str(document_id)
    college_id_str = str(college_id)

    from app.services.durable_jobs import queue_durable_task
    return await queue_durable_task(
        college_id=college_id,
        task_name="app.tasks.document_tasks.process_pdf_document_task",
        args=[doc_id_str, college_id_str],
        queue="documents",
        dedupe_key=dedupe_key or f"pdf:{doc_id_str}",
    )
