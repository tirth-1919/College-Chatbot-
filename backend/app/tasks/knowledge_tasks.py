"""Celery & Async Knowledge Pipeline Background Task Definitions.

Executes asynchronous chunking, category classification, and pgvector
embedding generation with tenant isolation through durable worker dispatch.

All database sessions in this module use ``tenant_session()`` instead of
raw ``AsyncSessionLocal()`` so that the ``app.current_college_id`` GUC is
set before every query, activating PostgreSQL RLS policies for the task's
tenant scope.
"""

import logging
from typing import List, Optional
import uuid
from app.database.session import tenant_session
from app.services.knowledge_service import knowledge_service
from app.tasks.celery_app import celery_app
from app.tasks.document_tasks import run_async, run_with_renewable_lease

logger = logging.getLogger("college_chatbot.tasks.knowledge")


@celery_app.task(
    name="app.tasks.knowledge_tasks.process_website_knowledge_task",
    bind=True,
    max_retries=2,
    acks_late=True,
    reject_on_worker_lost=True,
)
def process_website_knowledge_task(self, college_id_str: str, page_ids_str: Optional[List[str]] = None):
    """Celery background worker task for ingesting crawled website pages into knowledge chunks."""
    logger.info("Starting Celery website knowledge task: college=%s", college_id_str)
    try:
        college_id = uuid.UUID(college_id_str)
        page_ids = [uuid.UUID(p) for p in page_ids_str] if page_ids_str else None

        async def _run():
            async with tenant_session(college_id=college_id) as session:
                return await knowledge_service.process_website_pages(
                    college_id=college_id, session=session, page_ids=page_ids
                )

        return run_async(_run())
    except Exception as exc:
        logger.error("Celery website knowledge task failed: %s", exc)
        raise self.retry(exc=exc, countdown=15)


@celery_app.task(
    name="app.tasks.knowledge_tasks.process_document_knowledge_task",
    bind=True,
    max_retries=2,
    acks_late=True,
    reject_on_worker_lost=True,
)
def process_document_knowledge_task(self, college_id_str: str, document_id_str: str):
    """Celery background worker task for ingesting document pages into knowledge chunks."""
    logger.info("Starting Celery document knowledge task: college=%s doc=%s", college_id_str, document_id_str)
    college_id = None
    document_id = None
    lease_token = None
    try:
        college_id = uuid.UUID(college_id_str)
        document_id = uuid.UUID(document_id_str)
        from app.services.durable_jobs import claim_document_indexing

        lease_token = run_async(claim_document_indexing(document_id, college_id))
        if not lease_token:
            raise RuntimeError("Document is already leased or is not ready for indexing")

        async def _run():
            async with tenant_session(college_id=college_id) as session:
                return await knowledge_service.process_document_pages(
                    college_id=college_id,
                    document_id=document_id,
                    session=session,
                    lease_token=lease_token,
                )

        return run_async(run_with_renewable_lease(
            _run(), "documents", document_id, college_id, lease_token
        ))
    except Exception as exc:
        logger.error("Celery document knowledge task failed: %s", exc)
        raise self.retry(exc=exc, countdown=15)
    finally:
        if lease_token and college_id and document_id:
            from app.services.durable_jobs import release_document_lease

            run_async(release_document_lease(document_id, college_id, lease_token))


async def dispatch_website_knowledge_processing(
    college_id: uuid.UUID,
    page_ids: Optional[List[uuid.UUID]] = None,
) -> str:
    """Dispatch website knowledge processing only to the durable Celery queue."""
    from app.services.durable_jobs import queue_durable_task
    ids = sorted(str(p) for p in page_ids) if page_ids else None
    return await queue_durable_task(
        college_id=college_id,
        task_name="app.tasks.knowledge_tasks.process_website_knowledge_task",
        args=[str(college_id), ids], queue="default",
        dedupe_key=f"website-knowledge:{','.join(ids) if ids else 'all'}:{uuid.uuid4()}",
    )


async def dispatch_document_knowledge_processing(
    college_id: uuid.UUID,
    document_id: uuid.UUID,
) -> str:
    """Dispatch document knowledge processing only to the durable Celery queue."""
    from app.services.durable_jobs import queue_durable_task
    return await queue_durable_task(
        college_id=college_id,
        task_name="app.tasks.knowledge_tasks.process_document_knowledge_task",
        args=[str(college_id), str(document_id)], queue="default",
        dedupe_key=f"document-knowledge:{document_id}:{uuid.uuid4()}",
    )

