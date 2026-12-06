"""Scheduled recrawling of active, approved college website sources."""

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, text

from app.database.session import set_rls_context, tenant_session
from app.models.college import College
from app.models.membership import CollegeMembership
from app.models.user import User
from app.models.website import CrawlJob, WebsiteSource
from app.repositories.college_admin_repository import CollegeAdminRepository
from app.tasks.celery_app import celery_app
from app.tasks.document_tasks import run_async
from app.services.durable_jobs import record_dispatch, reconcile_dispatches

logger = logging.getLogger("college_chatbot.tasks.website_reindex")
_SYSTEM_ACTOR_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
_SCHEDULE_LOCK_KEY = 7135043926018817421
_CRAWL_INTERVALS = {
    "DAILY": timedelta(days=1),
    "WEEKLY": timedelta(days=7),
    "MONTHLY": timedelta(days=30),
}


def _is_source_due(source: WebsiteSource, now: datetime) -> bool:
    """Check a source against its configured crawl interval."""
    frequency = source.crawl_frequency.strip().upper()
    interval = _CRAWL_INTERVALS.get(frequency)
    if interval is None:
        logger.warning(
            "Skipping website source %s with unsupported crawl frequency %r.",
            source.id,
            source.crawl_frequency,
        )
        return False
    if source.last_crawled_at is None:
        return True

    last_crawled_at = source.last_crawled_at
    if last_crawled_at.tzinfo is None:
        last_crawled_at = last_crawled_at.replace(tzinfo=timezone.utc)
    return last_crawled_at <= now - interval


async def _schedule_due_website_crawls(now: datetime) -> int:
    """Create and enqueue due crawls under one cross-instance advisory lock."""
    current_time = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    queued_count = 0
    async with tenant_session(
        college_id=None,
        user_id=_SYSTEM_ACTOR_ID,
        is_super_admin=True,
    ) as session:
        lock_result = await session.execute(
            text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
            {"lock_key": _SCHEDULE_LOCK_KEY},
        )
        if not lock_result.scalar_one():
            logger.info("Skipping duplicate website re-index run; another task holds the lock.")
            return 0

        source_result = await session.execute(
            select(WebsiteSource)
            .join(College, College.id == WebsiteSource.college_id)
            .where(
                WebsiteSource.is_active.is_(True),
                College.is_active.is_(True),
                College.status == "APPROVED",
            )
        )
        sources = list(source_result.scalars().all())
        admin_ids: dict[uuid.UUID, Optional[uuid.UUID]] = {}

        for source in sources:
            if not _is_source_due(source, current_time):
                continue

            college_id = source.college_id
            if college_id not in admin_ids:
                await set_rls_context(
                    session,
                    college_id=college_id,
                    user_id=_SYSTEM_ACTOR_ID,
                    is_super_admin=True,
                )
                admin_result = await session.execute(
                    select(User.id)
                    .join(CollegeMembership, CollegeMembership.user_id == User.id)
                    .where(
                        CollegeMembership.college_id == college_id,
                        CollegeMembership.role_in_college == "ADMIN",
                        User.role == "COLLEGE_ADMIN",
                        User.is_active.is_(True),
                    )
                    .order_by(CollegeMembership.is_primary.desc(), User.created_at)
                    .limit(1)
                )
                admin_ids[college_id] = admin_result.scalar_one_or_none()

            admin_id = admin_ids[college_id]
            if admin_id is None:
                logger.warning(
                    "Skipping scheduled crawl for college %s because it has no active College Admin.",
                    college_id,
                )
                continue

            await set_rls_context(
                session,
                college_id=college_id,
                user_id=admin_id,
                is_super_admin=False,
            )
            active_job = await session.execute(
                select(CrawlJob.id)
                .where(
                    CrawlJob.college_id == college_id,
                    CrawlJob.source_id == source.id,
                    CrawlJob.status.in_(["PENDING", "RUNNING", "IN_PROGRESS"]),
                )
                .limit(1)
            )
            if active_job.scalar_one_or_none() is not None:
                continue

            job = await CollegeAdminRepository(session).create_crawl_job(
                college_id,
                source.id,
                initiated_by_user_id=admin_id,
            )
            await record_dispatch(
                session, college_id=college_id,
                task_name="app.tasks.crawler_tasks.run_website_crawl_job",
                args=[
                    str(job.id),
                    str(college_id),
                    str(source.id),
                    str(admin_id),
                ],
                queue="crawlers", dedupe_key=f"scheduled-crawl:{job.id}", countdown=30,
            )
            queued_count += 1

    # Rows and dispatch records committed together before any broker operation.
    await reconcile_dispatches(publish_limit=25)
    logger.info("Queued %s scheduled website crawls.", queued_count)
    return queued_count


@celery_app.task(
    name="app.tasks.website_reindex_tasks.schedule_due_website_crawls_task",
    bind=True,
    max_retries=3,
    acks_late=True,
    reject_on_worker_lost=True,
)
def schedule_due_website_crawls_task(self) -> int:
    """Schedule due website recrawls and retry scheduler failures."""
    try:
        return run_async(_schedule_due_website_crawls(datetime.now(timezone.utc)))
    except Exception as exc:
        logger.exception("Scheduled website re-indexing failed.")
        countdown = min(60 * (2 ** self.request.retries), 1800)
        raise self.retry(exc=exc, countdown=countdown)
