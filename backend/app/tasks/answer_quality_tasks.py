"""Asynchronous sampled answer-quality evaluation."""

import logging
import uuid

from sqlalchemy import desc, select, text

from app.database.session import tenant_session
from app.models.answer_quality import AnswerQualityEvaluation
from app.models.chat import ChatMessage, ChatSession
from app.models.knowledge import KnowledgeChunk
from app.services.ai_provider_service import ai_provider_service
from app.services.answer_quality_service import (
    EVALUATOR_VERSION,
    InvalidQualityResponse,
    QUALITY_SYSTEM_INSTRUCTION,
    build_quality_evaluation_prompt,
    parse_quality_scores,
    should_sample_answer_quality,
)
from app.services.conversation_reuse_service import reusable_evidence_ids
from app.tasks.celery_app import celery_app
from app.tasks.document_tasks import run_async

logger = logging.getLogger("college_chatbot.tasks.answer_quality")
_SYSTEM_ACTOR_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


async def _evaluate_answer_quality(
    college_id: uuid.UUID,
    session_id: uuid.UUID,
    message_id: uuid.UUID,
) -> bool:
    async with tenant_session(
        college_id=college_id,
        user_id=_SYSTEM_ACTOR_ID,
        is_super_admin=True,
    ) as session:
        lock_result = await session.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:message_id, 0))"),
            {"message_id": str(message_id)},
        )
        if not lock_result.scalar_one():
            return False

        chat_session = await session.get(ChatSession, session_id)
        assistant_message = await session.get(ChatMessage, message_id)
        if (
            chat_session is None
            or assistant_message is None
            or chat_session.college_id != college_id
            or assistant_message.session_id != session_id
            or assistant_message.sender_role.casefold() != "assistant"
        ):
            raise LookupError("Answer-quality evaluation target was not found in the tenant.")
        if not should_sample_answer_quality(message_id):
            return False

        existing = await session.execute(
            select(AnswerQualityEvaluation.id).where(
                AnswerQualityEvaluation.message_id == message_id
            )
        )
        if existing.scalar_one_or_none() is not None:
            return False

        question_result = await session.execute(
            select(ChatMessage.message_text)
            .where(
                ChatMessage.session_id == session_id,
                ChatMessage.sender_role == "user",
                ChatMessage.created_at <= assistant_message.created_at,
            )
            .order_by(desc(ChatMessage.created_at))
            .limit(1)
        )
        question = question_result.scalar_one_or_none()
        if not question:
            raise ValueError("Answer-quality evaluation has no preceding student question.")

        evidence_ids = reusable_evidence_ids(assistant_message.source_citations or [])
        evidence: list[str] = []
        if assistant_message.is_verified and evidence_ids:
            evidence_result = await session.execute(
                select(KnowledgeChunk.chunk_text).where(
                    KnowledgeChunk.id.in_(evidence_ids),
                    KnowledgeChunk.college_id == college_id,
                    KnowledgeChunk.status == "PUBLISHED",
                    KnowledgeChunk.is_active.is_(True),
                )
            )
            evidence = [text_value for text_value in evidence_result.scalars().all()]

        prompt = build_quality_evaluation_prompt(
            question,
            assistant_message.message_text,
            evidence,
            is_verified=assistant_message.is_verified and bool(evidence),
        )
        result = await ai_provider_service.generate_response(
            prompt=prompt,
            system_instruction=QUALITY_SYSTEM_INSTRUCTION,
            context_chunks=[],
            language="en",
            session=session,
        )
        if result.get("provider") in ("UNAVAILABLE", "NO_RELIABLE_INFORMATION"):
            raise RuntimeError("AI providers could not evaluate answer quality.")
        scores = parse_quality_scores(result.get("text") or "")
        if not assistant_message.is_verified:
            scores["evidence_support_score"] = None

        session.add(
            AnswerQualityEvaluation(
                college_id=college_id,
                session_id=session_id,
                message_id=message_id,
                relevance_score=scores["relevance_score"],
                completeness_score=scores["completeness_score"],
                evidence_support_score=scores["evidence_support_score"],
                evaluator_version=EVALUATOR_VERSION,
            )
        )
        await session.flush()
        return True


@celery_app.task(
    name="app.tasks.answer_quality_tasks.evaluate_answer_quality_task",
    bind=True,
    max_retries=3,
    acks_late=True,
    reject_on_worker_lost=True,
)
def evaluate_answer_quality_task(
    self,
    college_id: str,
    session_id: str,
    message_id: str,
) -> bool:
    """Evaluate one stable sampled answer and retry transient/provider failures."""
    try:
        return run_async(
            _evaluate_answer_quality(
                uuid.UUID(college_id),
                uuid.UUID(session_id),
                uuid.UUID(message_id),
            )
        )
    except InvalidQualityResponse as exc:
        # Bad evaluator output is not transient; acknowledge this sample instead
        # of retrying the same unsupported response several times.
        logger.warning("Skipping sampled answer-quality evaluation: %s", exc)
        return False
    except Exception as exc:
        logger.exception("Sampled answer-quality evaluation failed.")
        countdown = min(60 * (2 ** self.request.retries), 1800)
        raise self.retry(exc=exc, countdown=countdown)
