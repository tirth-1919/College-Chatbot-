"""Builds tenant-scoped FAQ draft candidates from verified chat answers."""

import hashlib
import logging
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatMessage, ChatSession
from app.models.knowledge import KnowledgeChunk, KnowledgeReview
from app.services.embedding_service import embedding_service
from app.services.unanswered_question_service import unanswered_question_key

logger = logging.getLogger(__name__)


class FaqDraftEmbeddingUnavailable(RuntimeError):
    """Raised when an auto-draft cannot be indexed because embeddings failed."""


class FaqDraftingService:
    """Finds repeated, evidence-backed answers without exposing student identities."""

    async def list_candidates(
        self,
        session: AsyncSession,
        college_id: uuid.UUID,
        *,
        min_occurrences: int = 3,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        cutoff = datetime.now(timezone.utc) - timedelta(days=90)
        messages = (
            await session.execute(
                select(ChatMessage)
                .join(ChatSession, ChatMessage.session_id == ChatSession.id)
                .where(
                    ChatSession.college_id == college_id,
                    ChatMessage.created_at >= cutoff,
                    ChatMessage.sender_role.in_(["user", "assistant"]),
                )
                .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
                .limit(10_000)
            )
        ).scalars().all()
        messages = list(reversed(messages))

        pending_questions: dict[uuid.UUID, str] = {}
        answer_pairs: list[dict[str, Any]] = []
        all_evidence_ids: set[uuid.UUID] = set()

        for message in messages:
            if message.sender_role == "user":
                pending_questions[message.session_id] = message.message_text.strip()
                continue

            question = pending_questions.pop(message.session_id, None)
            if (
                not question
                or not message.is_verified
                or message.answer_source_type not in {"OFFICIAL_WEBSITE", "ADMIN_VERIFIED"}
            ):
                continue

            citations = message.source_citations if isinstance(message.source_citations, list) else []
            citation_ids: set[uuid.UUID] = set()
            for citation in citations:
                if not isinstance(citation, dict):
                    continue
                raw_ids = citation.get("evidence_chunk_ids")
                if not isinstance(raw_ids, list):
                    continue
                for raw_id in raw_ids:
                    if isinstance(raw_id, str):
                        try:
                            citation_ids.add(uuid.UUID(raw_id))
                        except ValueError:
                            continue
            if not citation_ids:
                continue

            all_evidence_ids.update(citation_ids)
            answer_pairs.append(
                {
                    "question": question,
                    "question_key": unanswered_question_key(question),
                    "answer": message.message_text.strip(),
                    "citations": citations,
                    "evidence_ids": citation_ids,
                    "created_at": message.created_at,
                }
            )

        if not answer_pairs:
            return []

        published_ids = set(
            (
                await session.execute(
                    select(KnowledgeChunk.id).where(
                        KnowledgeChunk.college_id == college_id,
                        KnowledgeChunk.id.in_(all_evidence_ids),
                        KnowledgeChunk.status == "PUBLISHED",
                        KnowledgeChunk.is_active.is_(True),
                        KnowledgeChunk.embedding.is_not(None),
                    )
                )
            ).scalars().all()
        )

        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for pair in answer_pairs:
            live_ids = pair["evidence_ids"] & published_ids
            if not live_ids:
                continue
            citations = []
            for citation in pair["citations"]:
                if not isinstance(citation, dict):
                    continue
                raw_ids = citation.get("evidence_chunk_ids")
                valid_ids = _live_citation_ids(raw_ids, live_ids)
                if valid_ids:
                    citations.append({**citation, "evidence_chunk_ids": valid_ids})
            pair["citations"] = citations
            pair["evidence_ids"] = live_ids
            grouped[pair["question_key"]].append(pair)

        candidates = []
        for question_key, pairs in grouped.items():
            if len(pairs) < min_occurrences:
                continue
            latest = max(pairs, key=lambda pair: pair["created_at"])
            evidence_ids = sorted(
                {str(source_id) for pair in pairs for source_id in pair["evidence_ids"]}
            )
            candidates.append(
                {
                    "question_key": question_key,
                    "question_text": latest["question"],
                    "answer_text": latest["answer"],
                    "occurrence_count": len(pairs),
                    "evidence_chunk_ids": evidence_ids,
                    "source_citations": latest["citations"],
                    "last_answered_at": latest["created_at"].isoformat(),
                }
            )

        return sorted(
            candidates,
            key=lambda item: (-item["occurrence_count"], item["question_text"].casefold()),
        )[:limit]

    async def create_pending_draft(
        self,
        session: AsyncSession,
        college_id: uuid.UUID,
        candidate: dict[str, Any],
    ) -> KnowledgeChunk | None:
        """Create an idempotent, inactive draft that still requires human approval."""
        lock_key = f"verified-faq-draft:{college_id}:{candidate['question_key']}"
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": lock_key},
        )
        existing_id = await session.scalar(
            select(KnowledgeChunk.id)
            .where(
                KnowledgeChunk.college_id == college_id,
                KnowledgeChunk.source_type == "ADMIN_STRUCTURED",
                KnowledgeChunk.chunk_metadata["auto_faq_question_key"].astext
                == candidate["question_key"],
            )
            .limit(1)
        )
        if existing_id:
            return None

        answer_text = candidate["answer_text"]
        try:
            vector = await embedding_service.get_embedding(
                f"{candidate['question_text']}\n{answer_text}"
            )
        except Exception as exc:
            logger.warning(
                "Auto FAQ embedding unavailable for tenant %s: %s",
                college_id,
                type(exc).__name__,
            )
            raise FaqDraftEmbeddingUnavailable(
                "FAQ draft could not be indexed while the embedding service is unavailable."
            ) from exc

        chunk_id = uuid.uuid4()
        now = datetime.now(timezone.utc)
        chunk = KnowledgeChunk(
            id=chunk_id,
            college_id=college_id,
            source_type="ADMIN_STRUCTURED",
            source_id=chunk_id,
            category="FAQ",
            heading=candidate["question_text"][:255],
            content_hash=hashlib.sha256(
                f"{candidate['question_text']}\n{answer_text}".encode("utf-8")
            ).hexdigest(),
            chunk_text=answer_text,
            embedding=vector,
            status="PENDING_REVIEW",
            is_active=False,
            created_at=now,
            updated_at=now,
            chunk_metadata={
                "source_title": "Auto-drafted FAQ — pending college admin review",
                "embedding_model": embedding_service.model_name,
                "source_citations": candidate["source_citations"],
                "evidence_chunk_ids": candidate["evidence_chunk_ids"],
                "auto_faq_question_key": candidate["question_key"],
                "verified_answer_occurrences": candidate["occurrence_count"],
            },
        )
        session.add(chunk)
        session.add(
            KnowledgeReview(
                id=uuid.uuid4(),
                chunk_id=chunk.id,
                reviewed_by_user_id=None,
                review_action="AUTO_DRAFT_CREATED",
                notes=(
                    f"Generated from {candidate['occurrence_count']} repeated "
                    "verified answers; approval is required before publication."
                ),
            )
        )
        await session.flush()
        return chunk


def _live_citation_ids(raw_ids: Any, live_ids: set[uuid.UUID]) -> list[str]:
    if not isinstance(raw_ids, list):
        return []
    valid_ids = set()
    for raw_id in raw_ids:
        if not isinstance(raw_id, str):
            continue
        try:
            evidence_id = uuid.UUID(raw_id)
        except ValueError:
            continue
        if evidence_id in live_ids:
            valid_ids.add(str(evidence_id))
    return sorted(valid_ids)


faq_drafting_service = FaqDraftingService()
