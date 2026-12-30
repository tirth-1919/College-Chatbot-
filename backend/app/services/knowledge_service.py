"""Knowledge Base Ingestion, Processing, Verification, and Publishing Service.

Orchestrates the lifecycle of academic institutional knowledge from raw
crawled websites and processed PDFs into categorized, deduplicated,
vector-indexed chunks, enforcing strict human-in-the-loop governance.
"""

import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy import select, and_, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.knowledge import KnowledgeChunk, KnowledgeReview, ExtractedFact
from app.models.website import WebsitePage
from app.models.document import Document, DocumentPage
from app.database.session import set_rls_context
from app.services.text_normalizer import text_normalizer
from app.services.chunking_service import chunker_service
from app.services.embedding_service import embedding_service
from app.services.classifier_service import classifier_service
from app.services.content_eligibility import is_synthetic_content

logger = logging.getLogger(__name__)


def _is_valid_embedding(vector: Any) -> bool:
    """Return whether a stored or newly generated vector matches pgvector."""
    try:
        return vector is not None and len(vector) == embedding_service.DIMENSION
    except (TypeError, AttributeError):
        return False


class KnowledgeService:
    """Enterprise knowledge processing, review lifecycle, and vector indexing manager."""

    @staticmethod
    def _mark_plain_website_headings(content: str) -> str:
        """Recover simple standalone headings from legacy cleaned page text."""
        lines: List[str] = []
        raw_lines = content.splitlines()
        for index, line in enumerate(raw_lines):
            stripped = line.strip()
            next_text = next(
                (candidate.strip() for candidate in raw_lines[index + 1 :] if candidate.strip()),
                "",
            )
            if (
                stripped
                and not stripped.startswith(("#", "|", "-", "*"))
                and 15 <= len(stripped) <= 100
                and 2 <= len(stripped.split()) <= 12
                and not re.search(r"[.!?;:]$", stripped)
                and (
                    len(next_text) > 100
                    or re.search(r"[.!?;:]$", next_text)
                )
            ):
                lines.append(f"## {stripped}")
            else:
                lines.append(line)
        return "\n".join(lines)

    # ==========================================================================
    # 1. Ingestion & Processing Pipeline
    # ==========================================================================

    async def process_website_pages(
        self,
        college_id: uuid.UUID,
        session: AsyncSession,
        page_ids: Optional[List[uuid.UUID]] = None,
    ) -> Dict[str, int]:
        """Ingests crawled website pages into staged knowledge chunks.

        Normalizes HTML content, chunks text by headings, classifies,
        computes SHA256 hashes for deduplication, generates 768-dim embeddings,
        and saves chunks in 'PENDING_REVIEW' state.
        """
        query = select(WebsitePage).where(
            WebsitePage.college_id == college_id,
            WebsitePage.is_stale.is_(False),
        )
        if page_ids:
            query = query.where(WebsitePage.id.in_(page_ids))

        result = await session.execute(query)
        pages = list(result.scalars().all())

        chunks_created = 0
        chunks_skipped = 0

        for page in pages:
            # Retire old published evidence before attempting to embed the new
            # version. This is committed separately so an embedding outage does
            # not leave stale page content searchable.
            await session.execute(
                update(KnowledgeChunk)
                .where(
                    KnowledgeChunk.college_id == college_id,
                    KnowledgeChunk.source_type == "OFFICIAL_WEBSITE",
                    KnowledgeChunk.source_id == page.id,
                    KnowledgeChunk.status.in_(["PENDING_REVIEW", "APPROVED", "PUBLISHED"]),
                )
                .values(status="STALE", is_active=False, updated_at=datetime.now(timezone.utc))
            )
            await session.commit()
            await set_rls_context(
                session, college_id=college_id, user_id=None, is_super_admin=False
            )

            # WebsitePage stores the normalized content in cleaned_text. Older
            # code paths may still populate cleaned_content, so keep a safe
            # fallback while preserving the canonical schema.
            raw_text = getattr(page, "cleaned_text", None) or getattr(page, "cleaned_content", None) or ""
            if not raw_text.strip():
                continue

            processed_chunks = chunker_service.chunk_content(
                content=self._mark_plain_website_headings(raw_text),
                source_url=page.url,
                default_heading=page.title or "Official College Website",
                extra_metadata={
                    "crawl_job_id": str(page.crawl_job_id) if page.crawl_job_id else None,
                    "source_title": page.title or "Official College Website",
                },
            )

            for p_chunk in processed_chunks:
                # Deduplication check by college_id + content_hash
                existing_stmt = select(KnowledgeChunk).where(
                    and_(
                        KnowledgeChunk.college_id == college_id,
                        KnowledgeChunk.source_type == "OFFICIAL_WEBSITE",
                        KnowledgeChunk.source_id == page.id,
                        KnowledgeChunk.content_hash == p_chunk.content_hash,
                    )
                )
                existing = await session.execute(existing_stmt)
                existing_chunk = existing.scalar_one_or_none()
                if existing_chunk and existing_chunk.status not in ("STALE", "SUPERSEDED"):
                    chunks_skipped += 1
                    continue

                # Generate vector embedding (768-dim). Fail loudly so the task can be
                # marked failed instead of silently storing a non-semantic fallback vector.
                old_metadata = existing_chunk.chunk_metadata or {} if existing_chunk else {}
                old_embedding_matches = (
                    existing_chunk is not None
                    and old_metadata.get("embedding_model") == embedding_service.model_name
                    and _is_valid_embedding(existing_chunk.embedding)
                )
                try:
                    embedding_vector = (
                        existing_chunk.embedding
                        if old_embedding_matches
                        else await embedding_service.get_embedding(p_chunk.chunk_text)
                    )
                except Exception as exc:
                    logger.error("Website knowledge indexing failed for college %s page %s: %s", college_id, page.id, exc)
                    raise RuntimeError(f"Embedding generation failed for website chunk: {exc}") from exc
                if not _is_valid_embedding(embedding_vector):
                    raise RuntimeError("Website embedding vector has an invalid dimension.")

                if existing_chunk:
                    existing_chunk.source_url = p_chunk.source_url
                    existing_chunk.category = p_chunk.category
                    existing_chunk.heading = p_chunk.heading
                    existing_chunk.chunk_text = p_chunk.chunk_text
                    existing_chunk.chunk_metadata = {
                        **(p_chunk.metadata or {}),
                        "embedding_model": embedding_service.model_name,
                    }
                    existing_chunk.embedding = embedding_vector
                    existing_chunk.status = "PENDING_REVIEW"
                    existing_chunk.is_active = False
                    existing_chunk.updated_at = datetime.now(timezone.utc)
                    chunks_created += 1
                    continue

                new_chunk = KnowledgeChunk(
                    id=uuid.uuid4(),
                    college_id=college_id,
                    source_type="OFFICIAL_WEBSITE",
                    source_id=page.id,
                    source_url=p_chunk.source_url,
                    category=p_chunk.category,
                    heading=p_chunk.heading,
                    content_hash=p_chunk.content_hash,
                    chunk_text=p_chunk.chunk_text,
                    chunk_metadata={**(p_chunk.metadata or {}), "embedding_model": embedding_service.model_name},
                    embedding=embedding_vector,
                    status="PENDING_REVIEW",  # Never auto-publish
                    is_active=False,
                )
                session.add(new_chunk)
                chunks_created += 1

        await session.commit()
        return {
            "pages_processed": len(pages),
            "chunks_created": chunks_created,
            "chunks_skipped": chunks_skipped,
        }

    async def process_document_pages(
        self,
        college_id: uuid.UUID,
        document_id: uuid.UUID,
        session: AsyncSession,
        lease_token: Optional[str] = None,
    ) -> Dict[str, int]:
        """Ingests OCR and PDF pages into staged knowledge chunks."""
        from app.services.durable_jobs import lock_document_workflow

        await lock_document_workflow(session, college_id, document_id)
        document_state = await session.execute(text("""
            SELECT processing_status, lease_owner,
                   lease_expires_at > NOW() AS lease_active
              FROM documents
             WHERE id=:document_id AND college_id=:college_id
        """), {"document_id": str(document_id), "college_id": str(college_id)})
        document_row = document_state.one_or_none()
        if not document_row or document_row.processing_status != "INDEXING":
            await session.rollback()
            raise RuntimeError("Document is no longer available for indexing")
        if lease_token:
            owns_live_lease = (
                document_row.lease_owner == lease_token
                and document_row.lease_active
            )
        else:
            owns_live_lease = not document_row.lease_active
        if not owns_live_lease:
            await session.rollback()
            raise RuntimeError("Document lease ownership was lost before indexing")

        doc_stmt = select(Document).where(
            and_(Document.college_id == college_id, Document.id == document_id)
        )
        doc_res = await session.execute(doc_stmt)
        doc = doc_res.scalar_one_or_none()
        if not doc:
            raise ValueError(f"Document {document_id} not found for this college tenant.")

        page_stmt = (
            select(DocumentPage)
            .where(DocumentPage.document_id == document_id)
            .order_by(DocumentPage.page_number)
        )
        page_res = await session.execute(page_stmt)
        pages = list(page_res.scalars().all())

        chunks_created = 0
        chunks_skipped = 0
        existing_facts_res = await session.execute(
            select(ExtractedFact.fact_key, ExtractedFact.fact_value).where(
                and_(
                    ExtractedFact.college_id == college_id,
                    ExtractedFact.source_type == "PDF",
                    ExtractedFact.source_id == doc.id,
                )
            )
        )
        existing_facts = set(existing_facts_res.all())
        facts_created = 0

        for page in pages:
            text_content = page.extracted_text or ""
            if not text_content.strip():
                continue

            paragraphs = [
                paragraph.strip()
                for paragraph in re.split(r"\n\s*\n", text_content)
                if paragraph.strip()
            ]
            for paragraph_index, paragraph_text in enumerate(paragraphs):
                if len(paragraph_text) < 40:
                    continue
                fact_key = f"Page {page.page_number} paragraph {paragraph_index + 1}"
                fact_value = paragraph_text
                if (fact_key, fact_value) not in existing_facts:
                    category, _, _ = classifier_service.classify_text(
                        text=paragraph_text,
                        source_url=None,
                    )
                    session.add(
                        ExtractedFact(
                            id=uuid.uuid4(),
                            college_id=college_id,
                            source_type="PDF",
                            source_id=doc.id,
                            category=category,
                            fact_key=fact_key,
                            fact_value=fact_value,
                            verification_status="PENDING",
                        )
                    )
                    existing_facts.add((fact_key, fact_value))
                    facts_created += 1

            processed_chunks = chunker_service.chunk_content(
                content=text_content,
                page_number=page.page_number,
                default_heading=f"{doc.original_filename} - Page {page.page_number}",
                extra_metadata={
                    "document_id": str(document_id),
                    "original_filename": doc.original_filename,
                    "document_title": doc.title or doc.original_filename,
                    "ocr_applied": page.ocr_applied,
                    "is_synthetic": is_synthetic_content(doc.original_filename, doc.title),
                    "retrieval_eligible": not is_synthetic_content(doc.original_filename, doc.title),
                },
            )

            for p_chunk in processed_chunks:
                # Deduplication check
                existing_stmt = select(KnowledgeChunk).where(
                    and_(
                        KnowledgeChunk.college_id == college_id,
                        KnowledgeChunk.source_type == "PDF",
                        KnowledgeChunk.source_id == doc.id,
                        KnowledgeChunk.content_hash == p_chunk.content_hash,
                    )
                )
                existing = await session.execute(existing_stmt)
                existing_chunk = existing.scalar_one_or_none()
                if existing_chunk and (
                    (existing_chunk.chunk_metadata or {}).get("embedding_model") == embedding_service.model_name
                    and _is_valid_embedding(existing_chunk.embedding)
                ):
                    if existing_chunk.status in {"STALE", "SUPERSEDED", "FAILED"}:
                        existing_chunk.source_url = p_chunk.source_url
                        existing_chunk.page_number = page.page_number
                        existing_chunk.category = p_chunk.category
                        existing_chunk.heading = p_chunk.heading
                        existing_chunk.chunk_text = p_chunk.chunk_text
                        existing_chunk.chunk_metadata = {
                            **(p_chunk.metadata or {}),
                            "embedding_model": embedding_service.model_name,
                        }
                        existing_chunk.status = "PENDING_REVIEW"
                        existing_chunk.is_active = False
                        existing_chunk.updated_at = datetime.now(timezone.utc)
                        chunks_created += 1
                    else:
                        chunks_skipped += 1
                    continue

                try:
                    embedding_vector = await embedding_service.get_embedding(p_chunk.chunk_text)
                except Exception as exc:
                    logger.error("Document knowledge indexing failed for college %s document %s page %s: %s", college_id, document_id, page.id, exc)
                    raise RuntimeError(f"Embedding generation failed for document chunk: {exc}") from exc
                if not _is_valid_embedding(embedding_vector):
                    raise RuntimeError("Document embedding vector has an invalid dimension.")

                if existing_chunk:
                    existing_chunk.source_url = p_chunk.source_url
                    existing_chunk.page_number = page.page_number
                    existing_chunk.category = p_chunk.category
                    existing_chunk.heading = p_chunk.heading
                    existing_chunk.chunk_text = p_chunk.chunk_text
                    existing_chunk.chunk_metadata = {**(p_chunk.metadata or {}), "embedding_model": embedding_service.model_name}
                    existing_chunk.embedding = embedding_vector
                    existing_chunk.status = "PENDING_REVIEW"
                    existing_chunk.is_active = False
                    existing_chunk.updated_at = datetime.now(timezone.utc)
                    chunks_created += 1
                    continue

                new_chunk = KnowledgeChunk(
                    id=uuid.uuid4(),
                    college_id=college_id,
                    source_type="PDF",
                    source_id=doc.id,
                    page_number=page.page_number,
                    category=p_chunk.category,
                    heading=p_chunk.heading,
                    content_hash=p_chunk.content_hash,
                    chunk_text=p_chunk.chunk_text,
                    chunk_metadata={**(p_chunk.metadata or {}), "embedding_model": embedding_service.model_name},
                    embedding=embedding_vector,
                    status="PENDING_REVIEW",  # Never auto-publish
                    is_active=False,
                )
                session.add(new_chunk)
                chunks_created += 1

        if not chunks_created and not chunks_skipped:
            raise ValueError(f"Document {document_id} contains no usable knowledge chunks.")

        if lease_token:
            from app.services.durable_jobs import LEASE_SECONDS

            fenced = await session.execute(text("""
                UPDATE documents
                   SET processing_status='PENDING_REVIEW',
                       lease_expires_at=NOW() + (:seconds * INTERVAL '1 second'),
                       last_heartbeat_at=NOW()
                 WHERE id=:document_id AND college_id=:college_id
                   AND processing_status='INDEXING'
                   AND lease_owner=:lease_token AND lease_expires_at > NOW()
            """), {"seconds": LEASE_SECONDS, "document_id": str(document_id),
                   "college_id": str(college_id), "lease_token": lease_token})
        else:
            fenced = await session.execute(text("""
                UPDATE documents
                   SET processing_status='PENDING_REVIEW',
                       lease_owner=NULL, lease_expires_at=NULL,
                       last_heartbeat_at=NOW()
                 WHERE id=:document_id AND college_id=:college_id
                   AND processing_status='INDEXING'
                   AND (lease_owner IS NULL OR lease_expires_at IS NULL
                        OR lease_expires_at <= NOW())
            """), {"document_id": str(document_id), "college_id": str(college_id)})
        if fenced.rowcount != 1:
            await session.rollback()
            if lease_token:
                raise RuntimeError("Document lease ownership was lost during indexing")
            raise RuntimeError("Document state changed during indexing")

        await session.commit()
        return {
            "pages_processed": len(pages),
            "chunks_created": chunks_created,
            "chunks_skipped": chunks_skipped,
            "facts_created": facts_created,
        }

    # ==========================================================================
    # 2. Human-in-the-Loop Review & Publishing Lifecycle
    # ==========================================================================

    async def approve_chunk(
        self,
        college_id: uuid.UUID,
        chunk_id: uuid.UUID,
        reviewer_id: Optional[uuid.UUID],
        comments: Optional[str],
        session: AsyncSession,
    ) -> Optional[KnowledgeChunk]:
        """Approves a chunk. Retains status as APPROVED (not yet published)."""
        stmt = select(KnowledgeChunk).where(
            and_(KnowledgeChunk.college_id == college_id, KnowledgeChunk.id == chunk_id)
        )
        res = await session.execute(stmt)
        chunk = res.scalar_one_or_none()
        if not chunk:
            return None

        chunk.status = "APPROVED"
        chunk.is_active = False  # Approved, but separate publishing action required

        review = KnowledgeReview(
            id=uuid.uuid4(),
            chunk_id=chunk.id,
            reviewed_by_user_id=reviewer_id,
            review_action="APPROVE",
            notes=comments,
        )
        session.add(review)
        await session.commit()
        return chunk

    async def reject_chunk(
        self,
        college_id: uuid.UUID,
        chunk_id: uuid.UUID,
        reviewer_id: Optional[uuid.UUID],
        comments: Optional[str],
        session: AsyncSession,
    ) -> Optional[KnowledgeChunk]:
        """Rejects a chunk and marks it inactive."""
        stmt = select(KnowledgeChunk).where(
            and_(KnowledgeChunk.college_id == college_id, KnowledgeChunk.id == chunk_id)
        )
        res = await session.execute(stmt)
        chunk = res.scalar_one_or_none()
        if not chunk:
            return None

        chunk.status = "REJECTED"
        chunk.is_active = False

        review = KnowledgeReview(
            id=uuid.uuid4(),
            chunk_id=chunk.id,
            reviewed_by_user_id=reviewer_id,
            review_action="REJECT",
            notes=comments,
        )
        session.add(review)
        await session.commit()
        return chunk

    async def publish_chunk(
        self,
        college_id: uuid.UUID,
        chunk_id: uuid.UUID,
        reviewer_id: Optional[uuid.UUID],
        session: AsyncSession,
    ) -> Optional[KnowledgeChunk]:
        """Promotes an APPROVED chunk to PUBLISHED, enabling live student vector retrieval."""
        stmt = select(KnowledgeChunk).where(
            and_(KnowledgeChunk.college_id == college_id, KnowledgeChunk.id == chunk_id)
        )
        res = await session.execute(stmt)
        chunk = res.scalar_one_or_none()
        if not chunk:
            return None

        chunk.status = "PUBLISHED"
        chunk.is_active = True

        review = KnowledgeReview(
            id=uuid.uuid4(),
            chunk_id=chunk.id,
            reviewed_by_user_id=reviewer_id,
            review_action="PUBLISH",
            notes="Published to live student RAG retrieval",
        )
        session.add(review)
        await session.commit()
        return chunk

    async def unpublish_chunk(
        self,
        college_id: uuid.UUID,
        chunk_id: uuid.UUID,
        reviewer_id: Optional[uuid.UUID],
        session: AsyncSession,
    ) -> Optional[KnowledgeChunk]:
        """Reverts a PUBLISHED chunk back to APPROVED and disables live retrieval."""
        stmt = select(KnowledgeChunk).where(
            and_(KnowledgeChunk.college_id == college_id, KnowledgeChunk.id == chunk_id)
        )
        res = await session.execute(stmt)
        chunk = res.scalar_one_or_none()
        if not chunk:
            return None

        chunk.status = "APPROVED"
        chunk.is_active = False

        review = KnowledgeReview(
            id=uuid.uuid4(),
            chunk_id=chunk.id,
            reviewed_by_user_id=reviewer_id,
            review_action="UNPUBLISH",
            notes="Unpublished from live student RAG retrieval",
        )
        session.add(review)
        await session.commit()
        return chunk

    async def update_chunk_text(
        self,
        college_id: uuid.UUID,
        chunk_id: uuid.UUID,
        new_text: str,
        reviewer_id: Optional[uuid.UUID],
        session: AsyncSession,
    ) -> Optional[KnowledgeChunk]:
        """Edits chunk text and recalculates hash and embedding."""
        stmt = select(KnowledgeChunk).where(
            and_(KnowledgeChunk.college_id == college_id, KnowledgeChunk.id == chunk_id)
        )
        res = await session.execute(stmt)
        chunk = res.scalar_one_or_none()
        if not chunk:
            return None

        normalized = text_normalizer.normalize_text(new_text)
        chunk.chunk_text = normalized
        chunk.content_hash = text_normalizer.compute_sha256(normalized)
        chunk.embedding = await embedding_service.get_embedding(normalized)

        review = KnowledgeReview(
            id=uuid.uuid4(),
            chunk_id=chunk.id,
            reviewed_by_user_id=reviewer_id,
            review_action="EDIT",
            edited_chunk_text=normalized,
            notes="Administrator corrected chunk text",
        )
        session.add(review)
        await session.commit()
        return chunk


knowledge_service = KnowledgeService()

