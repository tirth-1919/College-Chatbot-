"""Tenant-scoped weekly summaries of repeated unanswered student questions."""

from datetime import datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge import UnansweredQuestionOccurrence

MAX_REPORTED_QUESTIONS = 10


def weekly_report_window(now: datetime) -> tuple[datetime, datetime]:
    """Return the previous complete Monday-to-Monday UTC reporting interval."""
    current = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    current_week = current.date() - timedelta(days=current.weekday())
    period_end = datetime.combine(current_week, time.min, tzinfo=timezone.utc)
    return period_end - timedelta(days=7), period_end


async def load_weekly_knowledge_gaps(
    session: AsyncSession,
    college_id: UUID,
    period_start: datetime,
    period_end: datetime,
) -> list[dict[str, Any]]:
    """Group tenant occurrences and return the latest question text per top group."""
    occurrence = UnansweredQuestionOccurrence
    grouped = await session.execute(
        select(
            occurrence.question_key,
            func.count(occurrence.id).label("occurrence_count"),
            func.max(occurrence.created_at).label("latest_at"),
        )
        .where(
            occurrence.college_id == college_id,
            occurrence.created_at >= period_start,
            occurrence.created_at < period_end,
        )
        .group_by(occurrence.question_key)
        .order_by(desc("occurrence_count"), desc("latest_at"))
        .limit(MAX_REPORTED_QUESTIONS)
    )

    gaps: list[dict[str, Any]] = []
    for row in grouped.all():
        latest_question = await session.execute(
            select(occurrence.question_text)
            .where(
                occurrence.college_id == college_id,
                occurrence.question_key == row.question_key,
                occurrence.created_at >= period_start,
                occurrence.created_at < period_end,
            )
            .order_by(desc(occurrence.created_at))
            .limit(1)
        )
        question_text = latest_question.scalar_one_or_none()
        if question_text:
            gaps.append(
                {
                    "question": question_text,
                    "occurrences": int(row.occurrence_count),
                    "latest_at": row.latest_at,
                }
            )
    return gaps


def render_weekly_knowledge_gap_report(
    college_name: str,
    period_start: datetime,
    period_end: datetime,
    gaps: list[dict[str, Any]],
) -> str:
    """Render a concise report without exposing student or session identifiers."""
    report_lines = [
        f"Weekly knowledge-gap report for {college_name}",
        (
            f"Reporting period: {period_start.date().isoformat()} through "
            f"{(period_end - timedelta(days=1)).date().isoformat()} UTC"
        ),
        "",
        "Repeated questions without a verified college answer:",
    ]
    for index, gap in enumerate(gaps, start=1):
        question = " ".join(str(gap["question"]).split())
        report_lines.append(
            f"{index}. {question} ({int(gap['occurrences'])} occurrence(s))"
        )
    report_lines.extend(
        [
            "",
            "Review these topics in the College Admin knowledge workflow before publishing any new answer.",
        ]
    )
    return "\n".join(report_lines)
