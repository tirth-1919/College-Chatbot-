"""Scheduled creation of evidence-backed FAQ drafts for human review."""

import logging
import uuid

from sqlalchemy import select, text

from app.database.session import tenant_session
from app.models.college import College
from app.services.faq_drafting_service import faq_drafting_service
from app.tasks.celery_app import celery_app
from app.tasks.document_tasks import run_async

logger = logging.getLogger("college_chatbot.tasks.faq_drafts")

_SYSTEM_ACTOR_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
_MAX_AUTOMATIC_DRAFTS_PER_COLLEGE = 10


async def _create_weekly_verified_faq_drafts() -> int:
    async with tenant_session(
        college_id=None,
        user_id=_SYSTEM_ACTOR_ID,
        is_super_admin=True,
    ) as session:
        college_ids = (
            await session.execute(
                select(College.id).where(
                    College.is_active.is_(True),
                    College.status == "APPROVED",
                )
            )
        ).scalars().all()

    created_count = 0
    failures: list[uuid.UUID] = []
    for college_id in college_ids:
        try:
            async with tenant_session(
                college_id=college_id,
                user_id=_SYSTEM_ACTOR_ID,
                is_super_admin=True,
            ) as session:
                lock_result = await session.execute(
                    text(
                        "SELECT pg_try_advisory_xact_lock("
                        "hashtextextended(:lock_key, 0))"
                    ),
                    {"lock_key": f"weekly-verified-faq-drafts:{college_id}"},
                )
                if not lock_result.scalar_one():
                    logger.info(
                        "Skipping duplicate FAQ draft run for college %s.",
                        college_id,
                    )
                    continue

                candidates = await faq_drafting_service.list_candidates(
                    session,
                    college_id,
                    min_occurrences=3,
                    limit=_MAX_AUTOMATIC_DRAFTS_PER_COLLEGE,
                )
                for candidate in candidates:
                    draft = await faq_drafting_service.create_pending_draft(
                        session,
                        college_id,
                        candidate,
                    )
                    if draft:
                        created_count += 1
        except Exception:
            logger.exception(
                "Scheduled verified FAQ draft generation failed for college %s.",
                college_id,
            )
            failures.append(college_id)

    if failures:
        raise RuntimeError(
            "Weekly FAQ draft generation failed for "
            f"{len(failures)} college(s); Celery will retry the idempotent task."
        )
    return created_count


@celery_app.task(
    name="app.tasks.faq_draft_tasks.create_weekly_verified_faq_drafts_task",
    bind=True,
    max_retries=3,
    acks_late=True,
    reject_on_worker_lost=True,
)
def create_weekly_verified_faq_drafts_task(self) -> int:
    """Create at most ten new inactive FAQ drafts per approved college weekly."""
    try:
        return run_async(_create_weekly_verified_faq_drafts())
    except Exception as exc:
        logger.exception("Weekly verified FAQ draft task failed.")
        countdown = min(60 * (2 ** self.request.retries), 1800)
        raise self.retry(exc=exc, countdown=countdown)
