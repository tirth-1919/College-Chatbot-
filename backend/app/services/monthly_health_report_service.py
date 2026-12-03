"""College-scoped metrics and PDF rendering for monthly health reports."""

import textwrap
from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

import fitz
from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatMessage, ChatSession
from app.models.feedback_support import Feedback
from app.models.knowledge import UnansweredQuestionOccurrence
from app.services.intent_classifier_service import intent_classifier_service


def previous_month_window(now: datetime) -> tuple[datetime, datetime]:
    """Return the previous complete calendar month as a half-open UTC interval."""
    current = now.astimezone(timezone.utc).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    if current.month == 1:
        start = current.replace(year=current.year - 1, month=12)
    else:
        start = current.replace(month=current.month - 1)
    return start, current


async def collect_monthly_health_metrics(
    session: AsyncSession,
    college_id: uuid.UUID,
    period_start: datetime,
    period_end: datetime,
) -> dict[str, Any]:
    """Collect aggregate-only analytics for one college and calendar period."""
    user_messages = (
        select(ChatMessage.message_text)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(
            ChatSession.college_id == college_id,
            func.lower(ChatMessage.sender_role) == "user",
            ChatMessage.created_at >= period_start,
            ChatMessage.created_at < period_end,
        )
        .order_by(ChatMessage.created_at.desc())
    )
    intent_counts: dict[str, int] = {}
    total_questions = 0
    question_stream = await session.stream_scalars(user_messages)
    async for question in question_stream:
        total_questions += 1
        intent = intent_classifier_service.classify(question)
        intent_counts[intent] = intent_counts.get(intent, 0) + 1

    gaps_query = (
        select(
            UnansweredQuestionOccurrence.question_text,
            func.count(UnansweredQuestionOccurrence.id).label("occurrences"),
        )
        .where(
            UnansweredQuestionOccurrence.college_id == college_id,
            UnansweredQuestionOccurrence.created_at >= period_start,
            UnansweredQuestionOccurrence.created_at < period_end,
        )
        .group_by(
            UnansweredQuestionOccurrence.question_key,
            UnansweredQuestionOccurrence.question_text,
        )
        .order_by(func.count(UnansweredQuestionOccurrence.id).desc())
        .limit(10)
    )
    gaps = [
        {"question": row.question_text, "occurrences": int(row.occurrences)}
        for row in (await session.execute(gaps_query)).all()
    ]

    feedback_query = (
        select(
            func.count(Feedback.id).filter(Feedback.rating > 0).label("positive"),
            func.count(Feedback.id).filter(Feedback.rating < 0).label("negative"),
        )
        .where(
            Feedback.college_id == college_id,
            Feedback.created_at >= period_start,
            Feedback.created_at < period_end,
        )
    )
    feedback = (await session.execute(feedback_query)).one()
    positive = int(feedback.positive or 0)
    negative = int(feedback.negative or 0)
    total_feedback = positive + negative
    satisfaction = (
        round(3.0 + 2.0 * (positive - negative) / total_feedback, 1)
        if total_feedback
        else None
    )

    grounded = and_(
        ChatMessage.is_verified.is_(True),
        ChatMessage.answer_source_type.in_(["OFFICIAL_WEBSITE", "ADMIN_VERIFIED"]),
    )
    rag_query = (
        select(
            func.count(ChatMessage.id).label("answers"),
            func.coalesce(func.sum(case((grounded, 1), else_=0)), 0).label("grounded"),
        )
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(
            ChatSession.college_id == college_id,
            func.lower(ChatMessage.sender_role) == "assistant",
            ChatMessage.created_at >= period_start,
            ChatMessage.created_at < period_end,
        )
    )
    rag = (await session.execute(rag_query)).one()
    answer_count = int(rag.answers or 0)
    grounded_count = int(rag.grounded or 0)
    rag_rate = round(grounded_count / answer_count * 100, 1) if answer_count else None
    rag_status = (
        "NO_DATA" if rag_rate is None
        else "GREEN" if rag_rate >= 75
        else "AMBER" if rag_rate >= 50
        else "RED"
    )
    return {
        "total_questions": total_questions,
        "popular_intents": sorted(
            ({"intent": key, "count": value} for key, value in intent_counts.items()),
            key=lambda row: (-row["count"], row["intent"]),
        )[:5],
        "unanswered_questions": gaps,
        "positive_feedback_count": positive,
        "negative_feedback_count": negative,
        "satisfaction_score": satisfaction,
        "rag_grounded_answers": grounded_count,
        "rag_total_answers": answer_count,
        "rag_grounded_rate": rag_rate,
        "rag_health_status": rag_status,
    }


def render_monthly_health_report_pdf(
    college_name: str,
    period_start: datetime,
    period_end: datetime,
    metrics: dict[str, Any],
) -> bytes:
    """Render a concise, text-based PDF with the month’s aggregate health metrics."""
    document = fitz.open()
    page = document.new_page(width=595, height=842)
    y = 52
    page.insert_text((48, y), "College Chatbot - Monthly Health Report", fontsize=18)
    y += 28
    page.insert_text((48, y), college_name[:100], fontsize=14)
    y += 22
    page.insert_text(
        (48, y),
        f"Period: {period_start:%Y-%m-%d} to {(period_end - timedelta(days=1)):%Y-%m-%d}",
        fontsize=10,
    )
    y += 34

    lines = [
        f"Total student questions: {metrics['total_questions']}",
        "Popular intents:",
        *[
            f"  {item['intent'].replace('_', ' ').title()}: {item['count']}"
            for item in metrics["popular_intents"]
        ],
        "Unanswered questions:",
        *[
            f"  {item['question']} ({item['occurrences']} occurrences)"
            for item in metrics["unanswered_questions"]
        ],
        (
            f"Satisfaction score: {metrics['satisfaction_score']}/5"
            if metrics["satisfaction_score"] is not None
            else "Satisfaction score: no feedback received"
        ),
        (
            f"Feedback: {metrics['positive_feedback_count']} positive, "
            f"{metrics['negative_feedback_count']} negative"
        ),
        f"RAG health: {metrics['rag_health_status']}",
        (
            f"Evidence-grounded answer rate: {metrics['rag_grounded_rate']}% "
            f"({metrics['rag_grounded_answers']}/{metrics['rag_total_answers']})"
            if metrics["rag_grounded_rate"] is not None
            else "Evidence-grounded answer rate: no assistant answers recorded"
        ),
        "Evidence-grounded rate measures approved-source grounding, not answer correctness.",
    ]
    for line in lines:
        for wrapped in textwrap.wrap(str(line), width=86) or [""]:
            if y > 790:
                page = document.new_page(width=595, height=842)
                y = 52
            page.insert_text((48, y), wrapped, fontsize=9)
            y += 15
    pdf_bytes = document.tobytes(garbage=4, deflate=True)
    document.close()
    return pdf_bytes
