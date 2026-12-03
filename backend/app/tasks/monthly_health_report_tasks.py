"""Scheduled monthly college health report PDF delivery."""

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, text

from app.database.session import tenant_session
from app.models.college import College
from app.models.membership import CollegeMembership
from app.models.registration import NotificationLog
from app.models.user import User
from app.services.email_transport import EmailAttachment
from app.services.monthly_health_report_service import (
    collect_monthly_health_metrics,
    previous_month_window,
    render_monthly_health_report_pdf,
)
from app.services.notification_service import NotificationService
from app.tasks.celery_app import celery_app
from app.tasks.document_tasks import run_async

logger = logging.getLogger("college_chatbot.tasks.monthly_health_report")
_SYSTEM_ACTOR_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
_EVENT_TYPE = "MONTHLY_HEALTH_REPORT"


async def _deliver_college_report(
    college_id: uuid.UUID, period_start: datetime, period_end: datetime
) -> tuple[int, bool]:
    async with tenant_session(
        college_id=college_id, user_id=_SYSTEM_ACTOR_ID, is_super_admin=True
    ) as session:
        lock_key = f"monthly-health-report:{college_id}:{period_start:%Y-%m}"
        lock_result = await session.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": lock_key},
        )
        if not lock_result.scalar_one():
            return 0, False

        college = await session.get(College, college_id)
        if college is None or not college.is_active or college.status != "APPROVED":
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
            prefs = preferences if isinstance(preferences, dict) else {}
            if prefs.get("email_notifications", True) is not False:
                recipients.setdefault(email.casefold(), email)
        if not recipients:
            return 0, False

        metrics = await collect_monthly_health_metrics(
            session, college_id, period_start, period_end
        )
        pdf = render_monthly_health_report_pdf(
            college.name, period_start, period_end, metrics
        )
        month_label = period_start.strftime("%B %Y")
        metadata = {
            "period_start": period_start.date().isoformat(),
            "period_end": period_end.date().isoformat(),
            "total_questions": metrics["total_questions"],
            "rag_health_status": metrics["rag_health_status"],
        }
        notification_service = NotificationService(session)
        sent = 0
        failed = False
        for recipient_email in recipients.values():
            prior_delivery = await session.execute(
                select(NotificationLog.id)
                .where(
                    NotificationLog.college_id == college_id,
                    NotificationLog.recipient_email == recipient_email,
                    NotificationLog.event_type == _EVENT_TYPE,
                    NotificationLog.delivery_status == "SENT",
                    NotificationLog.metadata_["period_start"].as_string()
                    == period_start.date().isoformat(),
                )
                .limit(1)
            )
            if prior_delivery.scalar_one_or_none() is not None:
                continue
            notification = await notification_service.send_notification(
                recipient_email=recipient_email,
                event_type=_EVENT_TYPE,
                subject=f"Monthly chatbot health report: {college.name} - {month_label}",
                content=(
                    f"Your monthly chatbot health report for {month_label} is attached. "
                    "The report contains aggregate college metrics only."
                ),
                college_id=college_id,
                metadata=metadata,
                audit_content=(
                    f"Monthly health report dispatched for {college.name} "
                    f"({month_label}); {metrics['total_questions']} questions."
                ),
                attachments=[
                    EmailAttachment(
                        filename=f"college-health-report-{period_start:%Y-%m}.pdf",
                        content_type="application/pdf",
                        content=pdf,
                    )
                ],
            )
            if notification.delivery_status == "SENT":
                sent += 1
            else:
                failed = True
        return sent, failed


async def _send_monthly_health_reports(now: datetime | None = None) -> int:
    period_start, period_end = previous_month_window(now or datetime.now(timezone.utc))
    async with tenant_session(
        college_id=None, user_id=_SYSTEM_ACTOR_ID, is_super_admin=True
    ) as session:
        college_ids = (
            await session.execute(
                select(College.id).where(
                    College.is_active.is_(True), College.status == "APPROVED"
                )
            )
        ).scalars().all()

    total_sent = 0
    any_failures = False
    for college_id in college_ids:
        try:
            sent, failed = await _deliver_college_report(
                college_id, period_start, period_end
            )
            total_sent += sent
            any_failures = any_failures or failed
        except Exception:
            logger.exception(
                "Monthly health report failed for college %s.", college_id
            )
            any_failures = True
    if any_failures:
        raise RuntimeError("One or more monthly health reports could not be delivered.")
    return total_sent


@celery_app.task(
    name="app.tasks.monthly_health_report_tasks.send_monthly_health_reports_task",
    bind=True,
    max_retries=3,
    acks_late=True,
    reject_on_worker_lost=True,
)
def send_monthly_health_reports_task(self) -> int:
    try:
        return run_async(_send_monthly_health_reports())
    except Exception as exc:
        logger.exception("Monthly health report task failed.")
        countdown = min(60 * (2 ** self.request.retries), 1800)
        raise self.retry(exc=exc, countdown=countdown)
