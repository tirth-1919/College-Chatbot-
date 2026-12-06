"""Celery Website Crawler Task Definitions.

Dispatches asynchronous website crawling jobs to durable worker processes
with tenant isolation.
"""

import logging
from typing import Optional
import uuid

from app.services.crawler_service import crawler_service
from app.tasks.celery_app import celery_app
from app.tasks.document_tasks import run_async, run_with_renewable_lease
from app.services.durable_jobs import claim_crawl_job, release_crawl_lease
from app.core.config import settings

logger = logging.getLogger("college_chatbot.tasks.crawler")


@celery_app.task(
    name="app.tasks.crawler_tasks.run_website_crawl_job",
    bind=True,
    max_retries=1,
    acks_late=True,
    reject_on_worker_lost=True,
)
def run_website_crawl_job(self, job_id_str: str, college_id_str: str, source_id_str: str, user_id_str: Optional[str] = None):
    """Celery background worker entry point for website crawling."""
    logger.info("Executing Celery crawl task: job=%s, college=%s", job_id_str, college_id_str)
    try:
        job_id = uuid.UUID(job_id_str)
        college_id = uuid.UUID(college_id_str)
        source_id = uuid.UUID(source_id_str)
        user_id = uuid.UUID(user_id_str) if user_id_str else None

        lease_token = "test" if settings.ENVIRONMENT.strip().lower() == "test" else run_async(
            claim_crawl_job(job_id, college_id)
        )
        if not lease_token:
            logger.info("Ignoring duplicate or already leased crawl delivery: %s", job_id_str)
            return {"success": True, "status": "ALREADY_CLAIMED"}

        # Run the async crawl coroutine on the worker's single persistent event
        # loop (shared with document_tasks) instead of asyncio.run().  asyncio.run()
        # creates and tears down a fresh loop per task, which strands the async
        # engine's pooled connections on closed loops and leaves crawl jobs stuck
        # mid-run.  Reusing the persistent loop keeps every pooled connection bound
        # to a live loop for the lifetime of the worker process.  Any exception
        # raised by the coroutine still propagates here, preserving the existing
        # retry behaviour and the tenant-scoped status transitions performed inside
        # crawler_service.execute_crawl_job.
        crawl_kwargs = {"user_id": user_id} if user_id else {}
        if lease_token != "test":
            crawl_kwargs["lease_token"] = lease_token
        result = run_async(
            run_with_renewable_lease(crawler_service.execute_crawl_job(
                job_id=job_id,
                college_id=college_id,
                source_id=source_id,
                **crawl_kwargs,
            ), "crawl_jobs", job_id, college_id, lease_token)
        )
        return result
    except Exception as exc:
        logger.error("Celery crawl task failed for job %s: %s", job_id_str, str(exc), exc_info=True)
        raise self.retry(exc=exc, countdown=30)
    finally:
        try:
            if settings.ENVIRONMENT.strip().lower() != "test" and "job_id" in locals() and "college_id" in locals():
                if locals().get("lease_token"):
                    run_async(release_crawl_lease(job_id, college_id, lease_token))
        except Exception:
            logger.exception("Could not release crawl lease for %s", job_id_str)


async def dispatch_crawl_job(
    job_id: uuid.UUID,
    college_id: uuid.UUID,
    source_id: uuid.UUID,
    user_id: Optional[uuid.UUID] = None,
) -> str:
    """Dispatch a crawl only to the durable Celery queue.

    Returns:
        Execution mode string: "CELERY" or "UNAVAILABLE"
    """
    job_id_str = str(job_id)
    college_id_str = str(college_id)
    source_id_str = str(source_id)
    user_id_str = str(user_id) if user_id else None

    from app.services.durable_jobs import queue_durable_task
    args = [job_id_str, college_id_str, source_id_str]
    if user_id_str:
        args.append(user_id_str)
    return await queue_durable_task(
        college_id=college_id, task_name="app.tasks.crawler_tasks.run_website_crawl_job",
        args=args, queue="crawlers", dedupe_key=f"crawl:{job_id_str}",
    )

