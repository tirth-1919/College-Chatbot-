"""Scheduled chat-session maintenance tasks."""

import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text

from app.database.session import set_rls_context, tenant_session
from app.models.chat import ChatSession
from app.repositories.chat_repository import ChatRepository
from app.tasks.celery_app import celery_app
from app.tasks.document_tasks import run_async

logger = logging.getLogger("college_chatbot.tasks.sessions")

_SYSTEM_ACTOR_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
_ARCHIVE_JOB_LOCK_KEY = 4846505001179720776
_SESSION_ARCHIVE_DAYS = 90


def _session_archive_cutoff(now: datetime) -> datetime:
    return now - timedelta(days=_SESSION_ARCHIVE_DAYS)


def _anonymous_session_archive_cutoff(now: datetime) -> datetime:
    return now - timedelta(hours=24)


async def _archive_inactive_sessions(
    inactive_before: datetime,
    anonymous_inactive_before: datetime,
) -> int:
    archived_count = 0
    async with tenant_session(
        college_id=None,
        user_id=_SYSTEM_ACTOR_ID,
        is_super_admin=True,
    ) as session:
        lock_result = await session.execute(
            text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
            {"lock_key": _ARCHIVE_JOB_LOCK_KEY},
        )
        if not lock_result.scalar_one():
            logger.info("Skipping duplicate inactive-session archive run; another task holds the lock.")
            return 0

        result = await session.execute(
            select(ChatSession.college_id)
            .where(ChatSession.is_active.is_(True))
            .distinct()
        )
        college_ids = list(result.scalars().all())

        for college_id in college_ids:
            await set_rls_context(
                session,
                college_id=college_id,
                user_id=_SYSTEM_ACTOR_ID,
                is_super_admin=True,
            )
            repository = ChatRepository(session)
            archived_count += await repository.archive_expired_anonymous_sessions_for_college(
                college_id, anonymous_inactive_before
            )
            archived_count += await repository.archive_inactive_sessions_for_college(
                college_id, inactive_before
            )

    return archived_count


@celery_app.task(
    name="app.tasks.session_tasks.archive_inactive_sessions_task",
    bind=True,
    max_retries=3,
    acks_late=True,
    reject_on_worker_lost=True,
)
def archive_inactive_sessions_task(self) -> int:
    """Archive anonymous sessions after 24 hours and other sessions after 90 days."""
    now = datetime.now(timezone.utc)
    inactive_before = _session_archive_cutoff(now)
    anonymous_inactive_before = _anonymous_session_archive_cutoff(now)
    try:
        archived_count = run_async(
            _archive_inactive_sessions(inactive_before, anonymous_inactive_before)
        )
        logger.info("Archived %d inactive chat sessions.", archived_count)
        return archived_count
    except Exception as exc:
        logger.exception("Scheduled inactive-session archival failed.")
        countdown = min(60 * (2 ** self.request.retries), 1800)
        raise self.retry(exc=exc, countdown=countdown)
