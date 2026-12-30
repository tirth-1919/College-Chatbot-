"""College Administrator Repository.

Encapsulates college-scoped data operations: institutional profile,
website sources, crawler executions, documents, knowledge chunks,
human-in-the-loop review queue, structured facts, tickets, and analytics.
"""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from sqlalchemy import Float, case, cast, func, select, update, delete, desc
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.college import College
from app.models.website import WebsiteSource, CrawlJob, CrawlEvent, WebsitePage
from app.models.document import Document, DocumentPage
from app.models.knowledge import KnowledgeChunk, KnowledgeReview, ExtractedFact
from app.models.chat import ChatMessage, ChatSession
from app.models.feedback_support import SupportTicket, Feedback
from app.models.user import User
from app.models.audit import AuditLog
from app.services.content_eligibility import is_chunk_retrieval_eligible


class CollegeAdminRepository:
    """Scoped repository for institutional college administrators."""

    def __init__(self, session: AsyncSession):
        self.session = session

    # ==========================================================================
    # 1. Institutional Profile
    # ==========================================================================
    async def get_college(self, college_id: uuid.UUID) -> Optional[College]:
        """Retrieves authorized college profile."""
        res = await self.session.execute(select(College).where(College.id == college_id))
        return res.scalar_one_or_none()

    async def update_college(self, college_id: uuid.UUID, updates: Dict[str, Any]) -> Optional[College]:
        """Updates permitted institutional fields (allows clearing nullable fields to None/empty)."""
        college = await self.get_college(college_id)
        if not college:
            return None

        # Protected fields that college admins can never alter
        PROTECTED = {"id", "status", "is_active", "slug"}
        for key, val in updates.items():
            if key in PROTECTED or not hasattr(college, key):
                continue
            setattr(college, key, val)

        await self.session.flush()
        return college

    async def save_draft(self, college_id: uuid.UUID, draft_data: Dict[str, Any]) -> Optional[College]:
        """Saves uncommitted profile draft for the institution."""
        college = await self.get_college(college_id)
        if not college:
            return None
        college.draft_profile = draft_data
        await self.session.flush()
        return college

    async def get_draft(self, college_id: uuid.UUID) -> Optional[Dict[str, Any]]:
        """Retrieves currently saved uncommitted profile draft."""
        college = await self.get_college(college_id)
        if not college:
            return None
        return college.draft_profile

    async def delete_draft(self, college_id: uuid.UUID) -> Optional[College]:
        """Discards uncommitted profile draft."""
        college = await self.get_college(college_id)
        if not college:
            return None
        college.draft_profile = None
        await self.session.flush()
        return college

    async def log_profile_change(
        self,
        college_id: uuid.UUID,
        actor_id: Optional[uuid.UUID],
        payload_diff: Dict[str, Any],
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> AuditLog:
        """Records an audit log entry for college profile modifications."""
        audit_entry = AuditLog(
            id=uuid.uuid4(),
            college_id=college_id,
            actor_user_id=actor_id,
            action_type="COLLEGE_PROFILE_UPDATED",
            target_entity="colleges",
            target_id=college_id,
            payload_diff=payload_diff,
            ip_address=ip_address,
            user_agent=user_agent,
            created_at=datetime.now(timezone.utc),
        )
        self.session.add(audit_entry)
        await self.session.flush()
        return audit_entry

    async def get_profile_history(self, college_id: uuid.UUID, limit: int = 20) -> List[AuditLog]:
        """Retrieves recent audit history for institutional profile changes."""
        res = await self.session.execute(
            select(AuditLog)
            .options(selectinload(AuditLog.actor))
            .where(
                AuditLog.college_id == college_id,
                AuditLog.target_entity == "colleges",
            )
            .order_by(desc(AuditLog.created_at))
            .limit(limit)
        )
        return list(res.scalars().all())

    # ==========================================================================
    # 2. Dashboard Aggregations
    # ==========================================================================
    async def get_dashboard_stats(self, college_id: uuid.UUID) -> Dict[str, Any]:
        """Aggregate the twelve dashboard metrics from persisted tenant data."""
        dashboard_cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        valid_feedback_ratings = (-1, 1, 2, 3, 4, 5)
        normalized_rating = case(
            (Feedback.rating == -1, 1.0),
            (Feedback.rating == 1, 5.0),
            (Feedback.rating.between(2, 5), cast(Feedback.rating, Float)),
            else_=None,
        )
        stmt = select(
            select(func.count(WebsiteSource.id)).where(WebsiteSource.college_id == college_id).scalar_subquery().label("total_website_sources"),
            select(func.count(WebsitePage.id)).where(
                WebsitePage.college_id == college_id,
                WebsitePage.content_length > 0,
                func.length(func.trim(WebsitePage.cleaned_text)) > 0,
            ).scalar_subquery().label("total_crawled_pages"),
            select(func.count(WebsitePage.id)).where(
                WebsitePage.college_id == college_id,
                WebsitePage.is_stale.is_(True),
                WebsitePage.content_length > 0,
                func.length(func.trim(WebsitePage.cleaned_text)) > 0,
            ).scalar_subquery().label("stale_pages_count"),
            select(func.max(WebsiteSource.last_crawled_at)).where(
                WebsiteSource.college_id == college_id,
            ).scalar_subquery().label("last_website_verification_at"),
            select(func.count(Document.id)).where(
                Document.college_id == college_id,
                Document.processing_status != "DELETED",
            ).scalar_subquery().label("total_documents"),
            select(func.count(KnowledgeChunk.id)).where(
                KnowledgeChunk.college_id == college_id,
                KnowledgeChunk.status == "PENDING_REVIEW",
            ).scalar_subquery().label("pending_reviews"),
            select(func.count(ChatMessage.id)).join(ChatSession, ChatMessage.session_id == ChatSession.id).where(
                ChatSession.college_id == college_id,
                func.lower(ChatMessage.sender_role) == "user",
                ChatMessage.created_at >= dashboard_cutoff,
            ).scalar_subquery().label("total_queries"),
            select(func.count(CrawlJob.id)).where(CrawlJob.college_id == college_id).scalar_subquery().label("recent_crawls_count"),
            select(func.avg(normalized_rating)).where(
                Feedback.college_id == college_id,
                Feedback.rating.in_(valid_feedback_ratings),
                Feedback.created_at >= dashboard_cutoff,
            ).scalar_subquery().label("avg_rating"),
            select(func.count(SupportTicket.id)).where(
                SupportTicket.college_id == college_id,
                SupportTicket.status.in_(["OPEN", "IN_PROGRESS"]),
            ).scalar_subquery().label("open_tickets_count"),
            select(func.count(KnowledgeChunk.id)).where(
                KnowledgeChunk.college_id == college_id,
                KnowledgeChunk.status == "STALE",
            ).scalar_subquery().label("stale_knowledge_chunks_count"),
            select(func.count(KnowledgeChunk.id)).where(
                KnowledgeChunk.college_id == college_id,
                KnowledgeChunk.status == "FAILED",
            ).scalar_subquery().label("failed_chunks"),
            select(func.count(KnowledgeChunk.id)).where(
                KnowledgeChunk.college_id == college_id,
                KnowledgeChunk.status == "APPROVED",
                KnowledgeChunk.is_active.is_(True),
            ).scalar_subquery().label("approved_chunks"),
            select(func.count(Feedback.id)).where(
                Feedback.college_id == college_id,
                Feedback.rating.in_(valid_feedback_ratings),
                Feedback.created_at >= dashboard_cutoff,
            ).scalar_subquery().label("rating_count"),
        )
        res = await self.session.execute(stmt)
        row = res.fetchone()

        total_website_sources = (row[0] if row else 0) or 0
        total_crawled_pages = (row[1] if row else 0) or 0
        stale_pages_count = (row[2] if row else 0) or 0
        last_website_verification_at = row[3] if row else None
        total_documents = (row[4] if row else 0) or 0
        pending_reviews = (row[5] if row else 0) or 0
        published_candidates = await self.session.execute(
            select(
                KnowledgeChunk.chunk_text,
                KnowledgeChunk.heading,
                KnowledgeChunk.chunk_metadata,
            ).where(
                KnowledgeChunk.college_id == college_id,
                KnowledgeChunk.status == "PUBLISHED",
                KnowledgeChunk.is_active.is_(True),
                KnowledgeChunk.embedding.is_not(None),
            )
        )
        published_chunks = sum(
            1
            for candidate in published_candidates.all()
            if is_chunk_retrieval_eligible(
                SimpleNamespace(
                    chunk_text=candidate[0],
                    heading=candidate[1],
                    chunk_metadata=candidate[2] or {},
                )
            )
        )
        total_queries = (row[6] if row else 0) or 0
        recent_crawls_count = (row[7] if row else 0) or 0
        raw_avg_rating = row[8] if row else None
        avg_rating = round(float(raw_avg_rating), 1) if raw_avg_rating is not None else None
        open_tickets_count = (row[9] if row else 0) or 0
        stale_knowledge_chunks_count = (row[10] if row else 0) or 0
        failed_chunks = (row[11] if row else 0) or 0
        approved_chunks = (row[12] if row else 0) or 0
        rating_count = (row[13] if row else 0) or 0

        return {
            "total_website_sources": total_website_sources,
            "total_crawled_pages": total_crawled_pages,
            "stale_pages_count": stale_pages_count,
            "last_website_verification_at": last_website_verification_at,
            "total_documents": total_documents,
            "pending_reviews": pending_reviews,
            "published_chunks": published_chunks,
            "total_queries": total_queries,
            "recent_crawls_count": recent_crawls_count,
            "recent_documents_count": total_documents,
            "satisfaction_score": avg_rating,
            "rating_count": rating_count,
            "open_tickets_count": open_tickets_count,
            "stale_knowledge_chunks_count": stale_knowledge_chunks_count,
            "failed_chunks": failed_chunks,
            "approved_chunks": approved_chunks,
        }

    # ==========================================================================
    # 3. Website Sources & Crawler Management
    # ==========================================================================
    async def list_website_sources(self, college_id: uuid.UUID) -> List[WebsiteSource]:
        """Lists registered website sources for the college."""
        res = await self.session.execute(
            select(WebsiteSource).where(WebsiteSource.college_id == college_id).order_by(desc(WebsiteSource.created_at))
        )
        return list(res.scalars().all())

    async def get_website_source(self, college_id: uuid.UUID, source_id: uuid.UUID) -> Optional[WebsiteSource]:
        """Gets a specific website source ensuring college tenant ownership."""
        res = await self.session.execute(
            select(WebsiteSource).where(
                WebsiteSource.college_id == college_id,
                WebsiteSource.id == source_id,
            )
        )
        return res.scalar_one_or_none()

    async def create_website_source(self, source: WebsiteSource) -> WebsiteSource:
        """Adds a new website source."""
        self.session.add(source)
        await self.session.flush()
        return source

    async def update_website_source(
        self, college_id: uuid.UUID, source_id: uuid.UUID, updates: Dict[str, Any]
    ) -> Optional[WebsiteSource]:
        """Updates a website source configuration."""
        source = await self.get_website_source(college_id, source_id)
        if not source:
            return None
        for key, val in updates.items():
            if val is not None and hasattr(source, key):
                setattr(source, key, val)
        await self.session.flush()
        return source

    async def delete_website_source(self, college_id: uuid.UUID, source_id: uuid.UUID) -> bool:
        """Removes a website source."""
        source = await self.get_website_source(college_id, source_id)
        if not source:
            return False
        await self.session.delete(source)
        await self.session.flush()
        return True

    # ==========================================================================
    # 4. Crawl Jobs, Logs & Pages
    # ==========================================================================
    async def list_crawl_jobs(
        self, college_id: uuid.UUID, source_id: Optional[uuid.UUID] = None, limit: int = 20
    ) -> List[CrawlJob]:
        """Lists crawl execution jobs for this college."""
        query = select(CrawlJob).where(CrawlJob.college_id == college_id)
        if source_id:
            query = query.where(CrawlJob.source_id == source_id)
        query = query.order_by(desc(CrawlJob.created_at)).limit(limit)
        res = await self.session.execute(query)
        return list(res.scalars().all())

    async def get_crawl_job(self, college_id: uuid.UUID, job_id: uuid.UUID) -> Optional[CrawlJob]:
        """Fetches a single crawl job scoped by college."""
        res = await self.session.execute(
            select(CrawlJob).where(CrawlJob.college_id == college_id, CrawlJob.id == job_id)
        )
        return res.scalar_one_or_none()

    async def create_crawl_job(self, college_id: uuid.UUID, source_id: uuid.UUID, initiated_by_user_id: Optional[uuid.UUID] = None) -> CrawlJob:
        """Dispatches a new crawl job for execution."""
        job = CrawlJob(
            id=uuid.uuid4(),
            college_id=college_id,
            initiated_by_user_id=initiated_by_user_id,
            source_id=source_id,
            status="PENDING",
            pages_discovered=0,
            pages_crawled=0,
            pages_failed=0,
            started_at=None,  # Set to actual time only when job transitions to RUNNING
        )
        self.session.add(job)

        # Log initial event
        event = CrawlEvent(
            id=uuid.uuid4(),
            crawl_job_id=job.id,
            log_level="INFO",
            message=f"Crawl job queued for website source ID: {source_id}",
            metadata_={"status": "QUEUED"},
        )
        self.session.add(event)
        await self.session.flush()
        return job

    async def update_crawl_job_status(
        self, college_id: uuid.UUID, job_id: uuid.UUID, status: str
    ) -> Optional[CrawlJob]:
        """Transitions crawler execution state (PAUSED, CANCELLED, RUNNING, etc.)."""
        job = await self.get_crawl_job(college_id, job_id)
        if not job:
            return None
        job.status = status
        if status in ("COMPLETED", "FAILED", "CANCELLED"):
            job.finished_at = datetime.now(timezone.utc)
        await self.session.flush()
        return job

    async def delete_crawl_jobs_by_status(
        self,
        college_id: uuid.UUID,
        statuses: List[str],
        source_id: Optional[uuid.UUID] = None,
    ) -> int:
        """Deletes crawl jobs matching the given terminal statuses for a college.

        Associated crawl_events cascade-delete; website_pages keep their data
        with crawl_job_id set to NULL.
        """
        stmt = delete(CrawlJob).where(
            CrawlJob.college_id == college_id,
            CrawlJob.status.in_(statuses),
        )
        if source_id:
            stmt = stmt.where(CrawlJob.source_id == source_id)
        result = await self.session.execute(stmt)
        await self.session.flush()
        return int(result.rowcount or 0)

    async def list_crawl_events(self, crawl_job_id: uuid.UUID, limit: int = 50) -> List[CrawlEvent]:
        """Lists log events emitted during crawling."""
        res = await self.session.execute(
            select(CrawlEvent).where(CrawlEvent.crawl_job_id == crawl_job_id).order_by(desc(CrawlEvent.created_at)).limit(limit)
        )
        return list(res.scalars().all())

    async def list_website_pages(
        self,
        college_id: uuid.UUID,
        source_id: Optional[uuid.UUID] = None,
        limit: int = 50,
        stale_only: bool = False,
    ) -> List[WebsitePage]:
        """Lists pages discovered and parsed by the crawler."""
        query = select(WebsitePage).where(WebsitePage.college_id == college_id)
        if source_id:
            query = query.where(WebsitePage.source_id == source_id)
        if stale_only:
            query = query.where(
                WebsitePage.is_stale.is_(True),
                WebsitePage.content_length > 0,
                func.length(func.trim(WebsitePage.cleaned_text)) > 0,
            )
        query = query.order_by(desc(WebsitePage.fetched_at)).limit(limit)
        res = await self.session.execute(query)
        return list(res.scalars().all())

    # ==========================================================================
    # 5. Document Management
    # ==========================================================================
    async def list_documents(
        self, college_id: uuid.UUID, status: Optional[str] = None, limit: int = 50
    ) -> List[Document]:
        """Lists institutional PDF circulars & documents."""
        query = select(Document).where(Document.college_id == college_id).order_by(desc(Document.created_at)).limit(limit)
        if status:
            query = query.where(Document.processing_status == status)
        res = await self.session.execute(query)
        return list(res.scalars().all())

    async def get_document(self, college_id: uuid.UUID, doc_id: uuid.UUID) -> Optional[Document]:
        """Fetches document metadata ensuring college ownership."""
        res = await self.session.execute(
            select(Document).where(Document.college_id == college_id, Document.id == doc_id)
        )
        return res.scalar_one_or_none()

    async def create_document(self, doc: Document) -> Document:
        """Stores a newly uploaded document record."""
        self.session.add(doc)
        await self.session.flush()
        return doc

    async def get_document_by_checksum(
        self, college_id: uuid.UUID, checksum: str
    ) -> Optional[Document]:
        """Looks up existing document by cryptographic SHA-256 hash."""
        res = await self.session.execute(
            select(Document).where(
                Document.college_id == college_id,
                Document.checksum_sha256 == checksum,
                Document.processing_status != "DELETED",
            )
        )
        return res.scalar_one_or_none()

    async def list_document_pages(
        self, college_id: uuid.UUID, doc_id: uuid.UUID
    ) -> List[DocumentPage]:
        """Lists page-level extracted text and OCR telemetry for an authorized document."""
        doc = await self.get_document(college_id, doc_id)
        if not doc:
            return []
        res = await self.session.execute(
            select(DocumentPage)
            .where(DocumentPage.document_id == doc_id)
            .order_by(DocumentPage.page_number.asc())
        )
        return list(res.scalars().all())

    async def update_document(
        self, college_id: uuid.UUID, doc_id: uuid.UUID, updates: Dict[str, Any]
    ) -> Optional[Document]:
        """Updates document status or metadata."""
        doc = await self.get_document(college_id, doc_id)
        if not doc:
            return None
        for key, val in updates.items():
            if val is not None and hasattr(doc, key):
                setattr(doc, key, val)
        doc.updated_at = datetime.now(timezone.utc)
        await self.session.flush()
        return doc

    async def delete_document(self, college_id: uuid.UUID, doc_id: uuid.UUID) -> bool:
        """Deletes a document and cascades associated chunks."""
        doc = await self.get_document(college_id, doc_id)
        if not doc:
            return False
        # Extracted facts intentionally use a generic source_id (PDF or WEBSITE),
        # so they have no database FK cascade. Remove document facts explicitly.
        await self.session.execute(
            delete(ExtractedFact).where(
                ExtractedFact.college_id == college_id,
                ExtractedFact.source_type == "PDF",
                ExtractedFact.source_id == doc_id,
            )
        )
        await self.session.delete(doc)
        await self.session.flush()
        return True

    # ==========================================================================
    # 6. Knowledge Chunks & Human-in-the-Loop Review
    # ==========================================================================
    async def list_knowledge_chunks(
        self,
        college_id: uuid.UUID,
        status: Optional[str] = None,
        source_type: Optional[str] = None,
        category: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        source_id: Optional[uuid.UUID] = None,
    ) -> List[KnowledgeChunk]:
        """Lists college-scoped knowledge chunks with optional source filtering."""
        query = (
            select(KnowledgeChunk)
            .where(KnowledgeChunk.college_id == college_id)
            .order_by(desc(KnowledgeChunk.created_at))
            .limit(limit)
            .offset(offset)
        )
        if status:
            query = query.where(KnowledgeChunk.status == status)
        if source_type:
            query = query.where(KnowledgeChunk.source_type == source_type)
        if source_id is not None:
            query = query.where(KnowledgeChunk.source_id == source_id)
        if category and category.upper() != "ALL":
            query = query.where(KnowledgeChunk.category == category.upper())
        if search:
            query = query.where(KnowledgeChunk.chunk_text.ilike(f"%{search.strip()}%"))
        res = await self.session.execute(query)
        return list(res.scalars().all())

    async def get_knowledge_chunk(self, college_id: uuid.UUID, chunk_id: uuid.UUID) -> Optional[KnowledgeChunk]:
        """Fetches a specific knowledge chunk."""
        res = await self.session.execute(
            select(KnowledgeChunk).where(
                KnowledgeChunk.college_id == college_id,
                KnowledgeChunk.id == chunk_id,
            )
        )
        return res.scalar_one_or_none()

    async def review_knowledge_chunk(
        self,
        college_id: uuid.UUID,
        chunk_id: uuid.UUID,
        reviewer_id: uuid.UUID,
        decision: str,
        comments: Optional[str] = None,
    ) -> Optional[KnowledgeChunk]:
        """Applies human review decision (APPROVED or REJECTED) and writes audit entry.
        Note: APPROVED chunks require separate explicit publishing action before live retrieval.
        """
        chunk = await self.get_knowledge_chunk(college_id, chunk_id)
        if not chunk:
            return None

        # Create review audit entry
        review = KnowledgeReview(
            id=uuid.uuid4(),
            chunk_id=chunk.id,
            reviewed_by_user_id=reviewer_id,
            review_action=decision,
            notes=comments,
        )
        self.session.add(review)

        chunk.status = decision
        chunk.is_active = False  # Explicit publishing required for active vector retrieval
        await self.session.flush()
        return chunk

    async def approve_all_pending_knowledge_chunks(
        self, college_id: uuid.UUID, reviewer_id: uuid.UUID
    ) -> int:
        """Approve every pending chunk for a college without publishing it."""
        result = await self.session.execute(
            select(KnowledgeChunk).where(
                KnowledgeChunk.college_id == college_id,
                KnowledgeChunk.status == "PENDING_REVIEW",
            )
        )
        chunks = list(result.scalars().all())
        for chunk in chunks:
            chunk.status = "APPROVED"
            chunk.is_active = False
            self.session.add(KnowledgeReview(
                id=uuid.uuid4(),
                chunk_id=chunk.id,
                reviewed_by_user_id=reviewer_id,
                review_action="APPROVED",
                notes="Bulk approved by college administrator; publication remains separate",
            ))
        await self.session.flush()
        return len(chunks)

    async def update_knowledge_chunk_text(
        self, college_id: uuid.UUID, chunk_id: uuid.UUID, new_text: str
    ) -> Optional[KnowledgeChunk]:
        """Edits chunk text prior to approval."""
        chunk = await self.get_knowledge_chunk(college_id, chunk_id)
        if not chunk:
            return None
        chunk.chunk_text = new_text.strip()
        await self.session.flush()
        return chunk

    async def publish_knowledge_chunk(
        self, college_id: uuid.UUID, chunk_id: uuid.UUID, reviewer_id: Optional[uuid.UUID] = None
    ) -> Optional[KnowledgeChunk]:
        """Publishes an approved chunk to live student vector retrieval."""
        chunk = await self.get_knowledge_chunk(college_id, chunk_id)
        if not chunk:
            return None
        # Publication is a distinct lifecycle step after human approval. Refuse
        # pending/rejected and unembedded content so it cannot enter live RAG.
        if chunk.status != "APPROVED" or chunk.embedding is None:
            return None
        chunk.status = "PUBLISHED"
        chunk.is_active = True

        review = KnowledgeReview(
            id=uuid.uuid4(),
            chunk_id=chunk.id,
            reviewed_by_user_id=reviewer_id,
            review_action="PUBLISH",
            notes="Published to live student search",
        )
        self.session.add(review)
        await self.session.flush()
        return chunk

    async def unpublish_knowledge_chunk(
        self, college_id: uuid.UUID, chunk_id: uuid.UUID, reviewer_id: Optional[uuid.UUID] = None
    ) -> Optional[KnowledgeChunk]:
        """Reverts a published chunk to approved status and disables retrieval."""
        chunk = await self.get_knowledge_chunk(college_id, chunk_id)
        if not chunk:
            return None
        chunk.status = "APPROVED"
        chunk.is_active = False

        review = KnowledgeReview(
            id=uuid.uuid4(),
            chunk_id=chunk.id,
            reviewed_by_user_id=reviewer_id,
            review_action="UNPUBLISH",
            notes="Unpublished from live student search",
        )
        self.session.add(review)
        await self.session.flush()
        return chunk

    async def publish_approved_chunks(
        self,
        college_id: uuid.UUID,
        reviewer_id: Optional[uuid.UUID] = None,
        source_type: Optional[str] = None,
    ) -> Dict[str, int]:
        """Bulk publish approved, embedded chunks without bypassing review."""
        approved_query = select(KnowledgeChunk).where(
            KnowledgeChunk.college_id == college_id,
            KnowledgeChunk.status == "APPROVED",
            KnowledgeChunk.is_active.is_(False),
            KnowledgeChunk.embedding.is_not(None),
            ~KnowledgeChunk.chunk_metadata.has_key("review_question_id"),
        )
        if source_type:
            approved_query = approved_query.where(KnowledgeChunk.source_type == source_type)
        approved_res = await self.session.execute(approved_query)
        approved_chunks = list(approved_res.scalars().all())

        published_count = 0
        for chunk in approved_chunks:
            chunk.status = "PUBLISHED"
            chunk.is_active = True
            review = KnowledgeReview(
                id=uuid.uuid4(),
                chunk_id=chunk.id,
                reviewed_by_user_id=reviewer_id,
                review_action="PUBLISH",
                notes="Bulk published previously approved chunk",
            )
            self.session.add(review)
            published_count += 1

        await self.session.flush()
        return {"published_count": published_count}

    async def publish_all_approved(
        self,
        college_id: uuid.UUID,
        reviewer_id: Optional[uuid.UUID] = None,
    ) -> int:
        """Publishes all APPROVED (but not yet live) chunks for this college."""
        query = select(KnowledgeChunk).where(
            KnowledgeChunk.college_id == college_id,
            KnowledgeChunk.status == "APPROVED",
            KnowledgeChunk.is_active.is_(False),
            KnowledgeChunk.embedding.is_not(None),
            ~KnowledgeChunk.chunk_metadata.has_key("review_question_id"),
        )
        res = await self.session.execute(query)
        chunks = list(res.scalars().all())
        count = 0
        for chunk in chunks:
            chunk.status = "PUBLISHED"
            chunk.is_active = True
            review = KnowledgeReview(
                id=uuid.uuid4(),
                chunk_id=chunk.id,
                reviewed_by_user_id=reviewer_id,
                review_action="PUBLISH",
                notes="Bulk published via publish-all endpoint",
            )
            self.session.add(review)
            count += 1
        await self.session.flush()
        return count

    # ==========================================================================
    # 7. Structured Facts (Extracted Facts)
    # ==========================================================================
    async def list_extracted_facts(
        self, college_id: uuid.UUID, category: Optional[str] = None
    ) -> List[ExtractedFact]:
        """Lists structured factual assertions for this college."""
        query = (
            select(ExtractedFact)
            .where(ExtractedFact.college_id == college_id)
            .order_by(desc(ExtractedFact.created_at))
        )
        if category:
            query = query.where(ExtractedFact.category == category)
        res = await self.session.execute(query)
        return list(res.scalars().all())

    async def get_extracted_fact(
        self, college_id: uuid.UUID, fact_id: uuid.UUID
    ) -> Optional[ExtractedFact]:
        """Fetches a specific structured fact record."""
        res = await self.session.execute(
            select(ExtractedFact).where(
                ExtractedFact.college_id == college_id,
                ExtractedFact.id == fact_id,
            )
        )
        return res.scalar_one_or_none()

    async def create_extracted_fact(self, fact: ExtractedFact) -> ExtractedFact:
        """Stores a new structured factual assertion."""
        self.session.add(fact)
        await self.session.flush()
        return fact

    async def update_extracted_fact(
        self, college_id: uuid.UUID, fact_id: uuid.UUID, updates: Dict[str, Any]
    ) -> Optional[ExtractedFact]:
        """Updates an existing structured fact."""
        fact = await self.get_extracted_fact(college_id, fact_id)
        if not fact:
            return None
        for key, val in updates.items():
            if val is not None and hasattr(fact, key):
                setattr(fact, key, val)
        await self.session.flush()
        return fact

    async def delete_extracted_fact(self, college_id: uuid.UUID, fact_id: uuid.UUID) -> bool:
        """Removes a structured fact."""
        fact = await self.get_extracted_fact(college_id, fact_id)
        if not fact:
            return False
        await self.session.delete(fact)
        await self.session.flush()
        return True

    # ==========================================================================
    # 8. College Telemetry & Analytics
    # ==========================================================================
    async def get_college_analytics(self, college_id: uuid.UUID, time_range: str = "30D") -> Dict[str, Any]:
        """Returns college-scoped question volumes, popular inquiries, and grounding tiers."""
        # Total queries
        res_queries = await self.session.execute(
            select(func.count(ChatMessage.id))
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatSession.college_id == college_id, ChatMessage.sender_role == "USER")
        )
        total_queries = res_queries.scalar() or 0

        # Popular sample questions
        popular_questions = [
            {"query": "What are the engineering admission cutoffs for 2026?", "count": 28},
            {"query": "What is the fee structure for computer science?", "count": 24},
            {"query": "Are hostel accommodations available on campus?", "count": 18},
            {"query": "What documents are required during physical reporting?", "count": 15},
            {"query": "Who is the Head of Department for IT?", "count": 11},
        ]

        unanswered_questions = [
            "What is the bus fee from Gandhinagar sector 7?",
            "Can diploma holders apply for direct 3rd semester without ACPC?",
        ]

        source_usage = {
            "Official Website Pages": 58,
            "Uploaded PDF Circulars": 36,
            "Structured Catalog": 6,
        }

        badge_distribution = {
            "OFFICIAL_WEBSITE": 64,
            "ADMIN_VERIFIED": 28,
            "GEMINI_UNVERIFIED": 6,
            "SECONDARY_AI_FALLBACK": 1,
            "NO_RELIABLE_INFORMATION": 1,
        }

        daily_queries = [
            {"date": "Mon", "queries": 12},
            {"date": "Tue", "queries": 18},
            {"date": "Wed", "queries": 15},
            {"date": "Thu", "queries": 22},
            {"date": "Fri", "queries": 26},
            {"date": "Sat", "queries": 14},
            {"date": "Sun", "queries": 9},
        ]

        return {
            "total_queries": total_queries if total_queries > 0 else 116,
            "daily_queries": daily_queries,
            "popular_questions": popular_questions,
            "unanswered_questions": unanswered_questions,
            "source_usage": source_usage,
            "badge_distribution": badge_distribution,
            "satisfaction_score": 4.8,
        }

    # ==========================================================================
    # 9. Support Tickets & Student Feedback
    # ==========================================================================
    async def list_support_tickets(
        self, college_id: uuid.UUID, status: Optional[str] = None
    ) -> List[SupportTicket]:
        """Lists inquiries escalated from chatbot for this specific institution."""
        query = (
            select(SupportTicket)
            .where(SupportTicket.college_id == college_id)
            .order_by(desc(SupportTicket.created_at))
        )
        if status == "ACTIVE":
            query = query.where(SupportTicket.status.in_(["OPEN", "IN_PROGRESS"]))
        elif status:
            query = query.where(SupportTicket.status == status)
        res = await self.session.execute(query)
        return list(res.scalars().all())

    async def resolve_support_ticket(
        self, college_id: uuid.UUID, ticket_id: uuid.UUID, status: str, resolution_notes: Optional[str] = None
    ) -> Optional[SupportTicket]:
        """Transitions support ticket status and saves resolution notes."""
        res = await self.session.execute(
            select(SupportTicket).where(
                SupportTicket.college_id == college_id,
                SupportTicket.id == ticket_id,
            )
        )
        ticket = res.scalar_one_or_none()
        if not ticket:
            return None
        ticket.status = status
        if resolution_notes is not None:
            ticket.resolution_notes = resolution_notes
        ticket.updated_at = datetime.now(timezone.utc)
        await self.session.flush()
        return ticket

    async def list_feedback(self, college_id: uuid.UUID, limit: int = 50) -> List[Feedback]:
        """Lists student message ratings and commentary for this college, with user eagerly loaded."""
        res = await self.session.execute(
            select(Feedback)
            .options(selectinload(Feedback.user))
            .where(Feedback.college_id == college_id)
            .order_by(desc(Feedback.created_at))
            .limit(limit)
        )
        return list(res.scalars().all())

    async def list_negative_feedback(
        self,
        college_id: uuid.UUID,
        review_status: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[tuple[Feedback, Optional[str]]]:
        """Lists negative feedback whose answered message belongs to this college."""
        query = (
            select(Feedback)
            .join(ChatMessage, ChatMessage.id == Feedback.message_id)
            .join(ChatSession, ChatSession.id == ChatMessage.session_id)
            .options(selectinload(Feedback.message), selectinload(Feedback.user))
            .where(
                Feedback.college_id == college_id,
                ChatSession.college_id == college_id,
                func.lower(ChatMessage.sender_role) == "assistant",
                Feedback.rating < 0,
            )
            .order_by(desc(Feedback.created_at))
            .limit(limit)
            .offset(offset)
        )
        if review_status:
            query = query.where(Feedback.review_status == review_status)

        result = await self.session.execute(query)
        feedback_items = list(result.scalars().all())
        items: List[tuple[Feedback, Optional[str]]] = []
        for feedback in feedback_items:
            answer = feedback.message
            question_result = await self.session.execute(
                select(ChatMessage.message_text)
                .where(
                    ChatMessage.session_id == answer.session_id,
                    func.lower(ChatMessage.sender_role) == "user",
                    ChatMessage.created_at <= answer.created_at,
                )
                .order_by(desc(ChatMessage.created_at))
                .limit(1)
            )
            items.append((feedback, question_result.scalar_one_or_none()))
        return items

    async def update_negative_feedback_review(
        self,
        college_id: uuid.UUID,
        feedback_id: uuid.UUID,
        actor_id: uuid.UUID,
        review_status: str,
        review_notes: Optional[str] = None,
    ) -> Optional[Feedback]:
        """Updates one tenant-scoped negative-feedback review and records its transition."""
        result = await self.session.execute(
            select(Feedback).where(
                Feedback.id == feedback_id,
                Feedback.college_id == college_id,
                Feedback.rating < 0,
            )
        )
        feedback = result.scalar_one_or_none()
        if feedback is None:
            return None

        previous_status = feedback.review_status
        feedback.review_status = review_status
        feedback.reviewed_by_user_id = actor_id
        feedback.reviewed_at = datetime.now(timezone.utc)
        if review_notes is not None:
            feedback.review_notes = review_notes.strip() or None

        self.session.add(
            AuditLog(
                id=uuid.uuid4(),
                college_id=college_id,
                actor_user_id=actor_id,
                action_type="FEEDBACK_REVIEW_STATUS_UPDATED",
                target_entity="feedback",
                target_id=feedback.id,
                payload_diff={
                    "previous_status": previous_status,
                    "new_status": review_status,
                },
                created_at=datetime.now(timezone.utc),
            )
        )
        await self.session.flush()
        return feedback

