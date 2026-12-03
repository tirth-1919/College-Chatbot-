"""Scheduled, tenant-isolated weekly knowledge-gap email reports."""

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, text

from app.database.session import tenant_session
from app.models.college import College
from app.models.membership import CollegeMembership
from app.models.registration import NotificationLog
from app.models.user import User
from app.services.knowledge_gap_report_service import (
    load_weekly_knowledge_gaps,
    render_weekly_knowledge_gap_report,
    weekly_report_window,
)
from app.services.notification_service import NotificationService
from app.tasks.celery_app import celery_app
from app.tasks.document_tasks import run_async

logger = logging.getLogger("college_chatbot.tasks.knowledge_gap_reports")
_SYSTEM_ACTOR_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
_EVENT_TYPE = "WEEKLY_KNOWLEDGE_GAP_REPORT"


async def _send_report_for_college(
    college_id: uuid.UUID,
    period_start: datetime,
    period_end: datetime,
) -> tuple[int, bool]:
    """Send one idempotent report per opted-in admin in the tenant."""
    sent_count = 0
    delivery_failed = False
    async with tenant_session(
        college_id=college_id,
        user_id=_SYSTEM_ACTOR_ID,
        is_super_admin=True,
    ) as session:
        lock_key = f"weekly-knowledge-gap:{college_id}:{period_end.date().isoformat()}"
        lock_result = await session.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": lock_key},
        )
        if not lock_result.scalar_one():
            return 0, False

        college = await session.get(College, college_id)
        if college is None or not college.is_active or college.status != "APPROVED":
            return 0, False

        gaps = await load_weekly_knowledge_gaps(
            session,
            college_id,
            period_start,
            period_end,
        )
        if not gaps:
            return 0, False

        admins_result = await session.execute(
            select(User.email, User.preferences)
            .join(CollegeMembership, CollegeMembership.user_id == User.id)
            .where(
                CollegeMembership.college_id == college_id,
                CollegeMembership.role_in_college == "ADMIN",
                User.role == "COLLEGE_ADMIN",
                User.is_active.is_(True),
            )
        )
        recipients: dict[str, str] = {}
        for email, preferences in admins_result.all():
            if not isinstance(email, str) or not email.strip():
                continue
            user_preferences = preferences if isinstance(preferences, dict) else {}
            if user_preferences.get("email_notifications", True) is False:
                continue
            recipients.setdefault(email.casefold(), email)

        subject = f"Weekly knowledge-gap report: {college.name}"
        content = render_weekly_knowledge_gap_report(
            college.name,
            period_start,
            period_end,
            gaps,
        )
        metadata = {
            "period_start": period_start.date().isoformat(),
            "period_end": period_end.date().isoformat(),
            "grouped_questions": len(gaps),
            "total_occurrences": sum(gap["occurrences"] for gap in gaps),
        }
        notification_service = NotificationService(session)
        for recipient_email in recipients.values():
            already_sent = await session.execute(
                select(NotificationLog.id)
                .where(
                    NotificationLog.college_id == college_id,
                    NotificationLog.recipient_email == recipient_email,
                    NotificationLog.event_type == _EVENT_TYPE,
                    NotificationLog.delivery_status == "SENT",
                    NotificationLog.metadata_["period_end"].as_string()
                    == period_end.date().isoformat(),
                )
                .limit(1)
            )
            if already_sent.scalar_one_or_none() is not None:
                continue

            notification = await notification_service.send_notification(
                recipient_email=recipient_email,
                event_type=_EVENT_TYPE,
                subject=subject,
                content=content,
                college_id=college_id,
                metadata=metadata,
                audit_content=(
                    f"Weekly knowledge-gap report delivered for {college.name}; "
                    f"{len(gaps)} grouped questions and {metadata['total_occurrences']} occurrences."
                ),
            )
            if notification.delivery_status == "SENT":
                sent_count += 1
            else:
                delivery_failed = True

    return sent_count, delivery_failed


async def _send_weekly_knowledge_gap_reports(
    now: datetime | None = None,
) -> int:
    """Discover eligible colleges, then send each tenant's previous-week report."""
    period_start, period_end = weekly_report_window(now or datetime.now(timezone.utc))
    async with tenant_session(
        college_id=None,
        user_id=_SYSTEM_ACTOR_ID,
        is_super_admin=True,
    ) as session:
        colleges = (
            await session.execute(
                select(College.id).where(
                    College.is_active.is_(True),
                    College.status == "APPROVED",
                )
            )
        ).scalars().all()

    total_sent = 0
    any_failures = False
    for college_id in colleges:
        try:
            sent, failed = await _send_report_for_college(
                college_id,
                period_start,
                period_end,
            )
            total_sent += sent
            any_failures = any_failures or failed
        except Exception:
            logger.exception(
                "Weekly knowledge-gap report failed for college %s.",
                college_id,
            )
            any_failures = True

    if any_failures:
        raise RuntimeError("One or more weekly knowledge-gap reports could not be delivered.")
    return total_sent


@celery_app.task(
    name="app.tasks.knowledge_gap_report_tasks.send_weekly_knowledge_gap_reports_task",
    bind=True,
    max_retries=3,
    acks_late=True,
    reject_on_worker_lost=True,
)
def send_weekly_knowledge_gap_reports_task(self) -> int:
    """Deliver the weekly report, retrying failures with Celery backoff."""
    try:
        return run_async(_send_weekly_knowledge_gap_reports())
    except Exception as exc:
        logger.exception("Weekly knowledge-gap report task failed.")
        countdown = min(60 * (2 ** self.request.retries), 1800)
        raise self.retry(exc=exc, countdown=countdown)
