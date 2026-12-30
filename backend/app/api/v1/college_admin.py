"""College Administrator Scoped API Router.

Enforces strict tenant boundary access, ensuring that college administrators
can only inspect, crawl, upload, review, and configure their assigned institution.
"""

import os
import hashlib
import logging
import re
import uuid
from pathlib import Path
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body, Depends, File, Form, Header, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response
from sqlalchemy import select, desc, func, or_, text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import settings
from app.database.session import get_db, set_rls_context
from app.models.college import College
from app.models.user import User
from app.models.website import WebsiteSource, CrawlJob, CrawlEvent, WebsitePage
from app.models.document import Document, DocumentPage, DocumentParagraph
from app.models.knowledge import (
    KnowledgeChunk, KnowledgeReview, ExtractedFact,
    UnansweredQuestionReview, UnansweredQuestionReviewHistory,
    UnansweredQuestionOccurrence,
)
from app.repositories.college_admin_repository import CollegeAdminRepository
from app.repositories.college_repository import CollegeRepository
from app.repositories.membership_repository import MembershipRepository
from app.repositories.registration_repository import (
    OnboardingProgressNotProvisionedError,
    RegistrationRepository,
)
from app.dependencies.auth import get_current_user, require_role
from app.services.url_validator import (
    validate_url_security,
    is_url_in_college_domain,
    normalize_url,
    SSRFProtectionError,
    DomainBoundaryError,
)
from app.services.document_service import document_service
from app.services.durable_jobs import lock_document_workflow
from app.services.storage_service import document_storage_service
from app.services.pdf_validator import PDFValidationError, PDFPasswordProtectedError
from app.tasks.document_tasks import dispatch_document_processing
from app.tasks.knowledge_tasks import (
    dispatch_website_knowledge_processing,
    dispatch_document_knowledge_processing,
)
from app.services.knowledge_service import knowledge_service
from app.services.knowledge_service import _is_valid_embedding
from app.services.analytics_service import analytics_service
from app.services.embedding_service import embedding_service
from app.services.rag_service import rag_service
from app.services.unanswered_question_service import (
    unanswered_question_key as _unanswered_question_key,
)
from app.services.faq_drafting_service import (
    FaqDraftEmbeddingUnavailable,
    faq_drafting_service,
)
from app.schemas.common import APIResponse
from app.schemas.registration import (
    CollegeOnboardingProgressResponse,
    CollegeOnboardingProgressUpdate,
)
from app.schemas.college_admin import (
    CollegeProfileResponse,
    CollegeProfileUpdateRequest,
    CollegeDraftSaveRequest,
    CollegeProfileHistoryItemResponse,
    ProfileAssetUploadResponse,
    CollegeDashboardStats,
    CollegeAdminDashboardResponse,
    WebsiteSourceCreateRequest,
    WebsiteSourceUpdateRequest,
    WebsiteSourceResponse,
    CrawlJobResponse,
    CrawlEventResponse,
    WebsitePageResponse,
    DocumentDetailResponse,
    DocumentPageResponse,
    DocumentStatusResponse,
    DocumentSignedUrlResponse,
    KnowledgeChunkResponse,
    KnowledgeReviewDecisionRequest,
    BulkKnowledgeReviewRequest,
    BulkKnowledgePublishRequest,
    KnowledgeProcessTriggerRequest,
    KnowledgeChunkTextUpdate,
    UnansweredQuestionStatusRequest,
    UnansweredQuestionAnswerRequest,
    AutoFaqDraftRequest,
    ExtractedFactCreateRequest,
    ExtractedFactUpdateRequest,
    ExtractedFactResponse,
    CollegeAnalyticsResponse,
    CollegeSupportTicketResponse,
    CollegeSupportTicketResolution,
    CollegeFeedbackResponse,
    CollegeFeedbackReviewRequest,
    CollegeNotificationItem,
)

router = APIRouter(prefix="/college-admin", tags=["College Administration Workspace"])
logger = logging.getLogger(__name__)


async def _document_is_ready_for_approval(
    session: AsyncSession, college_id: uuid.UUID, doc: Document
) -> tuple[bool, str, list[KnowledgeChunk]]:
    """Validate persisted extraction and vector indexing before publication."""
    pages_result = await session.execute(
        select(DocumentPage)
        .where(
            DocumentPage.document_id == doc.id,
            DocumentPage.college_id == college_id,
        )
        .order_by(DocumentPage.page_number)
    )
    pages = list(pages_result.scalars().all())
    if doc.total_pages < 1 or len(pages) != doc.total_pages:
        return False, (
            f"Expected {doc.total_pages} extracted pages, found {len(pages)}. "
            "Document processing must finish before approval."
        ), []

    expected_paragraphs = {
        page.id: [
            paragraph.strip()
            for paragraph in re.split(r"\n\s*\n", page.extracted_text or "")
            if paragraph.strip()
        ]
        for page in pages
    }
    paragraph_result = await session.execute(
        select(DocumentParagraph)
        .where(
            DocumentParagraph.document_id == doc.id,
            DocumentParagraph.page_id.in_(list(expected_paragraphs)),
        )
        .order_by(DocumentParagraph.page_id, DocumentParagraph.paragraph_index)
    )
    paragraphs_by_page: dict[uuid.UUID, list[str]] = {
        page_id: [] for page_id in expected_paragraphs
    }
    for paragraph in paragraph_result.scalars().all():
        paragraphs_by_page.setdefault(paragraph.page_id, []).append(paragraph.paragraph_text)
    if any(paragraphs_by_page[page_id] != expected for page_id, expected in expected_paragraphs.items()):
        return False, "Persisted paragraph records do not match extracted page text.", []

    chunk_result = await session.execute(
        select(KnowledgeChunk).where(
            KnowledgeChunk.college_id == college_id,
            KnowledgeChunk.source_type == "PDF",
            KnowledgeChunk.source_id == doc.id,
        )
    )
    chunks = list(chunk_result.scalars().all())
    if not chunks:
        return False, "No indexed knowledge chunks exist for this document.", []
    invalid = [
        chunk for chunk in chunks
        if chunk.status not in {"PENDING_REVIEW", "APPROVED"}
        or not _is_valid_embedding(chunk.embedding)
    ]
    if invalid:
        return False, (
            f"{len(invalid)} knowledge chunk(s) are not review-ready or do not "
            f"have a valid {embedding_service.DIMENSION}-dimensional embedding."
        ), []
    return True, "", chunks


def _require_celery_workers() -> None:
    if not settings.CELERY_PUBLISHING_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="This operation requires a configured worker service; background processing is disabled.",
        )


async def _write_unanswered_history(
    session: AsyncSession,
    review: UnansweredQuestionReview,
    actor_id: uuid.UUID,
    action: str,
    previous_status: Optional[str],
    details: Optional[dict] = None,
) -> None:
    session.add(UnansweredQuestionReviewHistory(
        college_id=review.college_id,
        review_id=review.id,
        changed_by_user_id=actor_id,
        action=action,
        previous_status=previous_status,
        new_status=review.status,
        details=details or {},
    ))


async def _sync_question_review_from_published_chunk(
    session: AsyncSession, chunk: KnowledgeChunk, actor_id: uuid.UUID
) -> None:
    question_review_id = (chunk.chunk_metadata or {}).get("review_question_id")
    if not question_review_id:
        return
    review = await session.scalar(select(UnansweredQuestionReview).where(
        UnansweredQuestionReview.id == uuid.UUID(str(question_review_id)),
        UnansweredQuestionReview.college_id == chunk.college_id,
    ))
    if not review or review.status == "RESOLVED":
        return
    previous = review.status
    review.status = "RESOLVED"
    review.reviewed_by_user_id = actor_id
    review.answer_chunk_id = chunk.id
    await _write_unanswered_history(session, review, actor_id, "ANSWER_PUBLISHED", previous, {"answer_chunk_id": str(chunk.id)})


async def _sync_question_review_from_rejected_chunk(
    session: AsyncSession, chunk: KnowledgeChunk, actor_id: uuid.UUID, notes: Optional[str] = None
) -> None:
    question_review_id = (chunk.chunk_metadata or {}).get("review_question_id")
    if not question_review_id:
        return
    review = await session.scalar(select(UnansweredQuestionReview).where(
        UnansweredQuestionReview.id == uuid.UUID(str(question_review_id)),
        UnansweredQuestionReview.college_id == chunk.college_id,
    ))
    if not review or review.status != "ANSWER_PROPOSED":
        return
    previous = review.status
    review.status = "IN_REVIEW"
    review.answer_chunk_id = None
    review.reviewed_by_user_id = actor_id
    review.updated_at = datetime.now(timezone.utc)
    await _write_unanswered_history(
        session, review, actor_id, "ANSWER_REJECTED", previous,
        {"answer_chunk_id": str(chunk.id), "comments": notes},
    )


# ==============================================================================
# TENANT RESOLUTION & ISOLATION DEPENDENCY
# ==============================================================================

class CollegeTenantContext:
    """Bundles the verified college, the RLS-configured session, and the acting user.

    Use this as the single dependency for all college-admin route handlers to
    guarantee that the PostgreSQL RLS GUCs are set on the **same** session that
    executes data queries. This avoids the dependency-resolution-order race
    between ``get_current_user`` (which resets ``college_id`` to None) and
    ``get_authorized_college`` (which sets the real college_id).
    """
    __slots__ = ("college", "session", "user")

    def __init__(self, college: "College", session: "AsyncSession", user: "User") -> None:
        self.college = college
        self.session = session
        self.user = user


async def get_authorized_college(
    x_college_id: Optional[str] = Header(None, alias="X-College-ID"),
    current_user: User = Depends(require_role("COLLEGE_ADMIN", "SUPER_ADMIN")),
    session: AsyncSession = Depends(get_db),
) -> College:
    """Resolves and enforces authorized college tenant context.

    Rules:
    - COLLEGE_ADMIN: Must have a valid CollegeMembership. If X-College-ID is passed,
      it must strictly match their assigned college. Cannot access any other college.
    - SUPER_ADMIN: Can pass X-College-ID to manage any college tenant, or defaults to first active college.

    After resolving the college, refreshes the signed transaction-local RLS
    context so PostgreSQL policies trust the verified tenant and identity.
    """
    membership_repo = MembershipRepository(session)
    college_repo = CollegeRepository(session)

    if current_user.role == "COLLEGE_ADMIN":
        membership = await membership_repo.get_by_user_id(current_user.id)
        membership_college_id = membership.college_id if membership else None

        if not membership_college_id and x_college_id:
            try:
                requested_id = uuid.UUID(x_college_id)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid X-College-ID header format.",
                ) from exc
            if await membership_repo.user_belongs_to_college(
                current_user.id, requested_id
            ):
                membership_college_id = requested_id

        if not membership_college_id and not x_college_id:
            for candidate in await college_repo.list_colleges(
                only_approved=True,
                limit=1000,
            ):
                if await membership_repo.user_belongs_to_college(
                    current_user.id, candidate.id
                ):
                    membership_college_id = candidate.id
                    break

        if not membership_college_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access Denied: You do not have an active college administration assignment.",
            )

        if x_college_id:
            try:
                requested_id = uuid.UUID(x_college_id)
                if requested_id != membership_college_id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Cross-tenant access violation: You are not authorized for this college institution.",
                    )
            except ValueError:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid X-College-ID header format.",
                )

        college = await college_repo.get_by_id(membership_college_id)
        if not college:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Assigned college tenant not found.",
            )

        await set_rls_context(
            session,
            college_id=membership_college_id,
            user_id=current_user.id,
            is_super_admin=False,
        )
        return college

    # SUPER_ADMIN handling
    if x_college_id:
        try:
            target_id = uuid.UUID(x_college_id)
            college = await college_repo.get_by_id(target_id)
            if college:
                await set_rls_context(
                    session,
                    college_id=target_id,
                    user_id=current_user.id,
                    is_super_admin=True,
                )
                return college
        except ValueError:
            pass

    colleges = await college_repo.list_colleges(only_approved=False)
    if not colleges:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No college tenants found on platform.",
        )
    await set_rls_context(
        session,
        college_id=colleges[0].id,
        user_id=current_user.id,
        is_super_admin=True,
    )
    return colleges[0]


async def get_college_context(
    college: College = Depends(get_authorized_college),
    current_user: User = Depends(require_role("COLLEGE_ADMIN", "SUPER_ADMIN")),
    session: AsyncSession = Depends(get_db),
) -> CollegeTenantContext:
    """Unified dependency that guarantees RLS is set on the route handler's session.

    ``get_authorized_college`` sets the RLS GUCs on its own resolved session.
    ``get_current_user`` (called inside ``require_role``) also calls
    ``set_rls_context`` but only sets ``college_id=None``, which can overwrite
    the college context depending on FastAPI's dependency resolution order.

    This dependency resolves AFTER both of the above and explicitly re-sets the
    full RLS context (college_id, user_id, is_super_admin) on the shared session
    so that all repository queries in the route handler run with the correct tenant.
    """
    is_super = current_user.role == "SUPER_ADMIN"
    await set_rls_context(
        session,
        college_id=college.id,
        user_id=current_user.id,
        is_super_admin=is_super,
    )
    return CollegeTenantContext(college=college, session=session, user=current_user)


# ==============================================================================
# 1. INSTITUTIONAL DASHBOARD OVERVIEW
# ==============================================================================

@router.get(
    "/dashboard",
    response_model=APIResponse[CollegeAdminDashboardResponse],
    summary="Get aggregated institutional dashboard overview",
)
async def get_dashboard_overview(
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Retrieves college metrics, recent jobs, documents, and pending reviews."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    stats_data = await repo.get_dashboard_stats(college.id)
    crawls = await repo.list_crawl_jobs(college.id, limit=5)
    documents = await repo.list_documents(college.id, limit=5)
    reviews = await repo.list_knowledge_chunks(college.id, status="PENDING_REVIEW", limit=5)
    tickets = await repo.list_support_tickets(college.id, status="OPEN")

    return APIResponse(
        success=True,
        message=f"Dashboard telemetry loaded for {college.name}",
        data=CollegeAdminDashboardResponse(
            college=CollegeProfileResponse.model_validate(college),
            stats=CollegeDashboardStats(**stats_data),
            recent_crawl_jobs=[CrawlJobResponse.model_validate(c) for c in crawls],
            recent_documents=[DocumentDetailResponse.model_validate(d) for d in documents],
            recent_pending_reviews=[KnowledgeChunkResponse.model_validate(r) for r in reviews],
            recent_tickets=[CollegeSupportTicketResponse.model_validate(t) for t in tickets[:5]],
        ),
    )


# ==============================================================================
# 2. COLLEGE PROFILE MANAGEMENT
# ==============================================================================

@router.get(
    "/profile",
    response_model=APIResponse[CollegeProfileResponse],
    summary="Get authorized college institutional profile",
)
async def get_college_profile(
    college: College = Depends(get_authorized_college),
):
    """Fetches institutional profile details for the authenticated college."""
    return APIResponse(
        success=True,
        message="College profile retrieved",
        data=CollegeProfileResponse.model_validate(college),
    )


@router.patch(
    "/profile",
    response_model=APIResponse[CollegeProfileResponse],
    summary="Update permitted institutional profile details",
)
async def update_college_profile(
    req: CollegeProfileUpdateRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Updates permitted details across all institutional metadata sections. Status and slug cannot be altered."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    update_data = req.model_dump(exclude_unset=True)

    # Compute audit diff for tracking history
    payload_diff: Dict[str, Any] = {}
    for key, new_val in update_data.items():
        if hasattr(college, key):
            old_val = getattr(college, key)
            if old_val != new_val:
                payload_diff[key] = {"old": old_val, "new": new_val}

    updated = await repo.update_college(college.id, update_data)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="College not found")

    # Record change in immutable audit log if any fields were modified
    if payload_diff:
        await repo.log_profile_change(
            college_id=college.id,
            actor_id=ctx.user.id if ctx.user else None,
            payload_diff=payload_diff,
        )

    return APIResponse(
        success=True,
        message="College institutional profile updated successfully",
        data=CollegeProfileResponse.model_validate(updated),
    )


@router.post(
    "/profile/draft",
    response_model=APIResponse[Dict[str, Any]],
    summary="Save in-progress institutional profile draft",
)
async def save_profile_draft(
    req: CollegeDraftSaveRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Saves an uncommitted work-in-progress draft of profile updates."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    updated = await repo.save_draft(college.id, req.draft_data)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="College not found")

    return APIResponse(
        success=True,
        message="Profile draft saved successfully",
        data=updated.draft_profile or {},
    )


@router.get(
    "/profile/draft",
    response_model=APIResponse[Optional[Dict[str, Any]]],
    summary="Retrieve current uncommitted profile draft",
)
async def get_profile_draft(
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Fetches the saved profile draft for the authorized college."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    draft = await repo.get_draft(college.id)

    return APIResponse(
        success=True,
        message="Profile draft retrieved",
        data=draft,
    )


@router.delete(
    "/profile/draft",
    response_model=APIResponse[bool],
    summary="Discard saved profile draft",
)
async def discard_profile_draft(
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Discards the saved profile draft without altering the published profile."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    await repo.delete_draft(college.id)

    return APIResponse(
        success=True,
        message="Profile draft discarded successfully",
        data=True,
    )


@router.get(
    "/profile/history",
    response_model=APIResponse[List[CollegeProfileHistoryItemResponse]],
    summary="Get recent profile modification change history",
)
async def get_profile_history(
    limit: int = Query(20, ge=1, le=100),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Returns recent audit logs documenting who made profile changes and what fields were altered."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    logs = await repo.get_profile_history(college.id, limit=limit)

    items: List[CollegeProfileHistoryItemResponse] = []
    for log in logs:
        actor_name = log.actor.full_name if log.actor else "System Administrator"
        actor_email = log.actor.email if log.actor else None
        items.append(
            CollegeProfileHistoryItemResponse(
                id=log.id,
                action_type=log.action_type,
                actor_id=log.actor_user_id,
                actor_name=actor_name,
                actor_email=actor_email,
                payload_diff=log.payload_diff,
                created_at=log.created_at,
            )
        )

    return APIResponse(
        success=True,
        message=f"Retrieved {len(items)} profile change history entries",
        data=items,
    )


@router.post(
    "/profile/upload-image",
    response_model=APIResponse[ProfileAssetUploadResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Secure image/document upload for college branding & accreditation",
)
async def upload_profile_asset(
    file: UploadFile = File(...),
    asset_type: str = Form("logo", description="logo, cover, favicon, or approval_document"),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Validates magic bytes, file size, content-type and saves branding/accreditation assets."""
    college = ctx.college
    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty (0 bytes).",
        )

    if asset_type not in {"logo", "cover", "favicon", "approval_document"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported asset type.",
        )

    # Size limits: 5MB for images, 10MB for approval documents
    is_doc = asset_type == "approval_document"
    max_bytes = 10 * 1024 * 1024 if is_doc else 5 * 1024 * 1024
    if len(file_bytes) > max_bytes:
        max_mb = 10 if is_doc else 5
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File size exceeds the {max_mb} MB limit.",
        )

    # Detect extension and validate magic bytes
    ext = None
    header = file_bytes[:1024]
    mime = (file.content_type or "").lower()

    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = "png"
    elif header.startswith(b"\xff\xd8\xff"):
        ext = "jpg"
    elif header.startswith(b"RIFF") and b"WEBP" in header[:16]:
        ext = "webp"
    elif header.startswith(b"GIF87a") or header.startswith(b"GIF89a"):
        ext = "gif"
    elif header.startswith(b"\x00\x00\x01\x00") or header.startswith(b"\x00\x00\x02\x00"):
        ext = "ico"
    elif b"<svg" in header.lower() and b"</svg>" in file_bytes[-1024:].lower():
        # Prevent stored XSS in SVG uploads
        if b"<script" in file_bytes.lower() or b"javascript:" in file_bytes.lower():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Security policy violation: SVG contains disallowed script tags.",
            )
        ext = "svg"
    elif is_doc and header.startswith(b"%PDF-"):
        ext = "pdf"

    if not ext:
        allowed_desc = "PNG, JPG, WebP, SVG, ICO, or PDF" if is_doc else "PNG, JPG, WebP, SVG, or ICO"
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid file signature. File header does not match permitted formats ({allowed_desc}).",
        )

    asset_filename = f"{asset_type}_{uuid.uuid4().hex[:12]}.{ext}"
    media_types = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "webp": "image/webp",
        "gif": "image/gif",
        "ico": "image/x-icon",
        "svg": "image/svg+xml",
        "pdf": "application/pdf",
    }
    try:
        await document_storage_service.upload_profile_asset(
            college_id=college.id,
            filename=asset_filename,
            file_bytes=file_bytes,
            mime_type=media_types[ext],
        )
    except Exception as exc:
        logger.exception("Failed to store profile asset for college %s", college.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Profile asset storage is unavailable.",
        ) from exc

    # Construct accessible URL path
    asset_url = f"/api/v1/colleges/assets/{college.id}/{asset_filename}"

    return APIResponse(
        success=True,
        message=f"{asset_type.capitalize()} uploaded and verified successfully.",
        data=ProfileAssetUploadResponse(
            asset_url=asset_url,
            asset_type=asset_type,
            file_name=file.filename or asset_filename,
            file_size_bytes=len(file_bytes),
        ),
    )


# ==============================================================================
# 3. WEBSITE SOURCE MANAGEMENT
# ==============================================================================

@router.get(
    "/websites",
    response_model=APIResponse[List[WebsiteSourceResponse]],
    summary="List registered website sources for the college",
)
async def list_website_sources(
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Lists all configured crawler website targets."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    sources = await repo.list_website_sources(college.id)
    return APIResponse(
        success=True,
        message=f"Retrieved {len(sources)} website sources",
        data=[WebsiteSourceResponse.model_validate(s) for s in sources],
    )


@router.post(
    "/websites",
    response_model=APIResponse[WebsiteSourceResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Register a new official website source",
)
async def create_website_source(
    req: WebsiteSourceCreateRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Registers an official website URL for automated crawling."""
    college = ctx.college
    canonical_url = normalize_url(req.base_url)
    # 1. SSRF & Scheme/Port/Host Security Validation
    try:
        validate_url_security(canonical_url)
    except SSRFProtectionError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Security Validation Failure (SSRF Protection): {str(e)}",
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid website URL target: {str(e)}",
        )

    # 2. Strict Tenant Domain Boundary Validation
    if not is_url_in_college_domain(canonical_url, college.official_domain, req.allowed_subdomains):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Domain Boundary Violation: Target URL '{canonical_url}' must belong to the verified "
                f"college domain '{college.official_domain}' or permitted subdomains."
            ),
        )

    existing_sources = (await ctx.session.execute(
        select(WebsiteSource.base_url).where(WebsiteSource.college_id == college.id)
    )).scalars().all()
    if any(normalize_url(url) == canonical_url for url in existing_sources):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A website source with this canonical URL already exists for this college.")

    repo = CollegeAdminRepository(ctx.session)
    source = WebsiteSource(
        id=uuid.uuid4(),
        college_id=college.id,
        base_url=canonical_url,
        allowed_subdomains=req.allowed_subdomains.strip() if req.allowed_subdomains else None,
        max_depth=req.max_depth,
        max_pages=req.max_pages,
        crawl_frequency=req.crawl_frequency,
        is_active=True,
    )
    created = await repo.create_website_source(source)
    return APIResponse(
        success=True,
        message="Website source registered successfully",
        data=WebsiteSourceResponse.model_validate(created),
    )


@router.patch(
    "/websites/{source_id}",
    response_model=APIResponse[WebsiteSourceResponse],
    summary="Update website source crawling parameters",
)
async def update_website_source(
    source_id: uuid.UUID,
    req: WebsiteSourceUpdateRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Updates crawling parameters or active state for a website source."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    updates = req.model_dump(exclude_unset=True)
    source = await repo.get_website_source(college.id, source_id)
    if not source:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Website source not found.")
    if updates.get("base_url"):
        canonical_url = normalize_url(updates["base_url"])
        try:
            validate_url_security(canonical_url)
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid website URL target: {exc}") from exc
        if not is_url_in_college_domain(canonical_url, college.official_domain, updates.get("allowed_subdomains", source.allowed_subdomains)):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Website URL must belong to the verified college domain or permitted subdomains.")
        existing_sources = (await ctx.session.execute(
            select(WebsiteSource.id, WebsiteSource.base_url).where(WebsiteSource.college_id == college.id)
        )).all()
        if any(other_id != source_id and normalize_url(url) == canonical_url for other_id, url in existing_sources):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A website source with this canonical URL already exists for this college.")
        updates["base_url"] = canonical_url
    updated = await repo.update_website_source(college.id, source_id, updates)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Website source not found.")

    return APIResponse(
        success=True,
        message="Website source updated",
        data=WebsiteSourceResponse.model_validate(updated),
    )


@router.delete(
    "/websites/{source_id}",
    response_model=APIResponse[Dict[str, Any]],
    summary="Remove a website source",
)
async def delete_website_source(
    source_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Removes a website source and associated crawl metadata."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    deleted = await repo.delete_website_source(college.id, source_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Website source not found.")

    return APIResponse(success=True, message="Website source removed", data={"id": str(source_id)})


# ==============================================================================
# 4. CRAWLER EXECUTION & MONITORING
# ==============================================================================

@router.post(
    "/crawler/start",
    response_model=APIResponse[CrawlJobResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Trigger a new crawl job for a website source",
)
async def start_crawl_job(
    source_id: uuid.UUID = Query(description="Target website source ID"),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Dispatches an asynchronous crawler execution job."""
    _require_celery_workers()
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    source = await repo.get_website_source(college.id, source_id)
    if not source:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Website source not found.")

    job = await repo.create_crawl_job(college.id, source_id, initiated_by_user_id=ctx.user.id)
    from app.services.durable_jobs import record_dispatch, publish_dispatch
    dispatch_id = await record_dispatch(
        ctx.session, college_id=college.id,
        task_name="app.tasks.crawler_tasks.run_website_crawl_job",
        args=[str(job.id), str(college.id), str(source.id), str(ctx.user.id)],
        queue="crawlers", dedupe_key=f"crawl:{job.id}",
    )
    # Job and dispatch record commit atomically before the worker can receive it.
    await ctx.session.commit()
    mode = await publish_dispatch(dispatch_id)
    if mode == "UNAVAILABLE":
        job.status = "FAILED"
        job.failure_reason = "The durable task queue is unavailable; crawling was not started."
        job.finished_at = datetime.now(timezone.utc)
        await ctx.session.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Crawl job {job.id} was recorded as failed because no worker accepted it.",
        )

    return APIResponse(
        success=True,
        message=f"Crawl job initiated successfully ({mode})",
        data=CrawlJobResponse.model_validate(job),
    )


@router.post(
    "/websites/{source_id}/crawl",
    response_model=APIResponse[CrawlJobResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Trigger crawl execution for specific website source",
)
async def trigger_source_crawl(
    source_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Convenience alias to dispatch crawl on a specific website source."""
    _require_celery_workers()
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    source = await repo.get_website_source(college.id, source_id)
    if not source:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Website source not found.")

    job = await repo.create_crawl_job(college.id, source_id, initiated_by_user_id=ctx.user.id)
    from app.services.durable_jobs import record_dispatch, publish_dispatch
    dispatch_id = await record_dispatch(
        ctx.session, college_id=college.id,
        task_name="app.tasks.crawler_tasks.run_website_crawl_job",
        args=[str(job.id), str(college.id), str(source.id), str(ctx.user.id)],
        queue="crawlers", dedupe_key=f"crawl:{job.id}",
    )
    await ctx.session.commit()
    mode = await publish_dispatch(dispatch_id)
    if mode == "UNAVAILABLE":
        job.status = "FAILED"
        job.failure_reason = "The durable task queue is unavailable; crawling was not started."
        job.finished_at = datetime.now(timezone.utc)
        await ctx.session.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Crawl job {job.id} was recorded as failed because no worker accepted it.",
        )

    return APIResponse(
        success=True,
        message=f"Crawl job initiated successfully ({mode})",
        data=CrawlJobResponse.model_validate(job),
    )


@router.get(
    "/crawler/jobs/{job_id}",
    response_model=APIResponse[CrawlJobResponse],
    summary="Get single crawl job detail and progress",
)
async def get_crawl_job(
    job_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Fetches real-time status and page counts for a crawl job."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    job = await repo.get_crawl_job(college.id, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Crawl job not found.")

    return APIResponse(
        success=True,
        message="Crawl job details retrieved",
        data=CrawlJobResponse.model_validate(job),
    )


@router.post(
    "/crawler/{job_id}/action",
    response_model=APIResponse[CrawlJobResponse],
    summary="Control active crawl job (pause, resume, cancel)",
)
async def control_crawl_job(
    job_id: uuid.UUID,
    action: str = Query(description="PAUSE, RESUME, or CANCEL"),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Updates crawl execution lifecycle state."""
    college = ctx.college
    action_map = {"PAUSE": "PAUSED", "RESUME": "RUNNING", "CANCEL": "CANCELLED"}
    new_status = action_map.get(action.upper())
    if not new_status:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid action.")

    repo = CollegeAdminRepository(ctx.session)
    job = await repo.update_crawl_job_status(college.id, job_id, new_status)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Crawl job not found.")

    return APIResponse(
        success=True,
        message=f"Crawl job transitioned to {new_status}",
        data=CrawlJobResponse.model_validate(job),
    )


@router.get(
    "/crawler/jobs",
    response_model=APIResponse[List[CrawlJobResponse]],
    summary="List crawl jobs for the college",
)
async def list_crawl_jobs(
    source_id: Optional[uuid.UUID] = Query(None),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Lists crawl executions and progress."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    jobs = await repo.list_crawl_jobs(college.id, source_id=source_id)
    return APIResponse(
        success=True,
        message=f"Retrieved {len(jobs)} crawl jobs",
        data=[CrawlJobResponse.model_validate(j) for j in jobs],
    )


@router.delete(
    "/crawler/jobs",
    response_model=APIResponse[Dict[str, int]],
    summary="Delete all FAILED and CANCELLED crawl jobs for the college",
)
async def delete_failed_and_cancelled_crawl_jobs(
    source_id: Optional[uuid.UUID] = Query(None),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Removes terminal FAILED and CANCELLED crawl job history for this tenant."""
    repo = CollegeAdminRepository(ctx.session)
    deleted_count = await repo.delete_crawl_jobs_by_status(
        ctx.college.id,
        statuses=["FAILED", "CANCELLED"],
        source_id=source_id,
    )
    await ctx.session.commit()
    return APIResponse(
        success=True,
        message=f"Removed {deleted_count} failed/cancelled crawl job(s)",
        data={"deleted_count": deleted_count},
    )


@router.get(
    "/crawler/jobs/{job_id}/events",
    response_model=APIResponse[List[CrawlEventResponse]],
    summary="List real-time log events for a crawl job",
)
async def get_crawl_events(
    job_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Retrieves log events emitted during crawling."""
    repo = CollegeAdminRepository(ctx.session)
    job = await repo.get_crawl_job(ctx.college.id, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Crawl job not found.")

    events = await repo.list_crawl_events(job_id)
    return APIResponse(
        success=True,
        message=f"Retrieved {len(events)} log events",
        data=[CrawlEventResponse.model_validate(e) for e in events],
    )


@router.get(
    "/crawler/pages",
    response_model=APIResponse[List[WebsitePageResponse]],
    summary="List extracted pages discovered by crawler",
)
async def list_crawled_pages(
    source_id: Optional[uuid.UUID] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    stale_only: bool = Query(False),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Lists parsed website pages with content hash and extracted text."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    pages = await repo.list_website_pages(
        college.id,
        source_id=source_id,
        limit=limit,
        stale_only=stale_only,
    )
    return APIResponse(
        success=True,
        message=f"Retrieved {len(pages)} crawled pages",
        data=[WebsitePageResponse.model_validate(p) for p in pages],
    )


# ==============================================================================
# 5. PDF DOCUMENT MANAGEMENT
# ==============================================================================

@router.get(
    "/documents",
    response_model=APIResponse[List[DocumentDetailResponse]],
    summary="List uploaded institutional documents",
)
async def list_documents(
    status_filter: Optional[str] = Query(None, description="UPLOADED, QUEUED, PROCESSING, EXTRACTED, PENDING_REVIEW, FAILED"),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Lists PDF documents uploaded for this college."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    docs = await repo.list_documents(college.id, status=status_filter)
    
    # Attach signed download URLs
    resp_items = []
    for d in docs:
        item = DocumentDetailResponse.model_validate(d)
        try:
            item.download_url = await document_storage_service.get_signed_url(college.id, d.storage_path)
        except Exception:
            item.download_url = None
        resp_items.append(item)

    return APIResponse(
        success=True,
        message=f"Retrieved {len(docs)} documents",
        data=resp_items,
    )


@router.post(
    "/documents/upload-file",
    response_model=APIResponse[DocumentDetailResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Upload PDF binary document with magic byte verification & OCR queuing",
)
async def upload_pdf_document(
    file: UploadFile = File(description="PDF binary file"),
    category: str = Form("GENERAL"),
    description: Optional[str] = Form(None),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Secure multipart upload that requires a durable worker for PDF processing."""
    _require_celery_workers()
    college = ctx.college
    current_user = ctx.user
    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty (0 bytes).",
        )

    try:
        doc, is_duplicate = await document_service.register_and_upload(
            college_id=college.id,
            user_id=current_user.id,
            file_bytes=file_bytes,
            original_filename=file.filename or "uploaded.pdf",
            declared_mime_type=file.content_type,
            category=category,
            description=description,
        )
    except PDFPasswordProtectedError as pwd_err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(pwd_err),
        )
    except PDFValidationError as val_err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Security & Validation Error: {str(val_err)}",
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to process document upload: {str(exc)}",
        )

    if not is_duplicate:
        # Dispatch only to the durable worker queue.
        mode = await dispatch_document_processing(doc.id, college.id)
        if mode == "UNAVAILABLE":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Document {doc.id} was stored, but processing could not be queued.",
            )
        msg = f"Document '{doc.original_filename}' uploaded and queued for processing ({mode})."
    else:
        msg = f"Document '{doc.original_filename}' is an identical duplicate (matched cryptographic hash)."

    res_item = DocumentDetailResponse.model_validate(doc)
    # Signed URL is best-effort — a missing object must not crash the upload response.
    try:
        res_item.download_url = await document_storage_service.get_signed_url(college.id, doc.storage_path)
    except Exception:
        res_item.download_url = None

    return APIResponse(
        success=True,
        message=msg,
        data=res_item,
    )


@router.post(
    "/documents/upload",
    status_code=status.HTTP_410_GONE,
    summary="Deprecated — use the binary PDF upload endpoint",
    dependencies=[Depends(get_college_context)],
)
async def register_uploaded_document():
    """Reject metadata-only registration; binary upload owns record creation and dispatch."""
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="This endpoint is no longer supported. Upload the PDF using POST /documents/upload-file.",
    )


@router.get(
    "/documents/{document_id}",
    response_model=APIResponse[DocumentDetailResponse],
    summary="Get document details by ID",
)
async def get_document_details(
    document_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Retrieves document metadata ensuring tenant ownership."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    doc = await repo.get_document(college.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    res_item = DocumentDetailResponse.model_validate(doc)
    try:
        res_item.download_url = await document_storage_service.get_signed_url(college.id, doc.storage_path)
    except Exception:
        res_item.download_url = None

    return APIResponse(
        success=True,
        message="Document details retrieved",
        data=res_item,
    )


@router.get(
    "/documents/{document_id}/pages",
    response_model=APIResponse[List[DocumentPageResponse]],
    summary="List extracted pages and OCR results for a document",
)
async def get_document_pages(
    document_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Returns page-by-page extracted text, tables, and OCR telemetry."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    doc = await repo.get_document(college.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    pages = await repo.list_document_pages(college.id, document_id)
    return APIResponse(
        success=True,
        message=f"Retrieved {len(pages)} extracted pages",
        data=[DocumentPageResponse.model_validate(p) for p in pages],
    )


@router.get(
    "/documents/{document_id}/status",
    response_model=APIResponse[DocumentStatusResponse],
    summary="Get real-time document processing progress",
)
async def get_document_status(
    document_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Lightweight polling endpoint to inspect extraction progress."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    doc = await repo.get_document(college.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    pages = await repo.list_document_pages(college.id, document_id)

    status_data = DocumentStatusResponse(
        id=doc.id,
        college_id=doc.college_id,
        processing_status=doc.processing_status,
        total_pages=doc.total_pages,
        pages_extracted=len(pages),
        ocr_applied=doc.ocr_applied,
        failure_reason=doc.failure_reason,
        updated_at=doc.updated_at or doc.created_at,
    )

    return APIResponse(
        success=True,
        message="Document status retrieved",
        data=status_data,
    )


@router.get(
    "/documents/{document_id}/download-url",
    response_model=APIResponse[DocumentSignedUrlResponse],
    summary="Generate secure signed URL to download private PDF",
)
async def get_document_download_url(
    document_id: uuid.UUID,
    expires_in: int = Query(3600, ge=60, le=3600, description="Expiration in seconds"),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Generates temporary signed download URL for an authorized document."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    doc = await repo.get_document(college.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    url = await document_storage_service.get_signed_url(college.id, doc.storage_path, expires_in=expires_in)

    return APIResponse(
        success=True,
        message="Temporary signed URL generated",
        data=DocumentSignedUrlResponse(
            document_id=doc.id,
            original_filename=doc.original_filename,
            download_url=url,
            expires_in_seconds=expires_in,
        ),
    )


@router.post(
    "/documents/{document_id}/reprocess",
    response_model=APIResponse[DocumentDetailResponse],
    summary="Reprocess or retry a document",
)
@router.post(
    "/documents/{document_id}/retry",
    response_model=APIResponse[DocumentDetailResponse],
    summary="Retry failed document extraction",
)
async def reprocess_document(
    document_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Retries text extraction and OCR pipeline on a document."""
    _require_celery_workers()
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    doc = await repo.get_document(college.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    doc.processing_status = "QUEUED"
    doc.failure_reason = None
    doc.updated_at = datetime.now(timezone.utc)
    from app.services.durable_jobs import record_dispatch, publish_dispatch
    dispatch_id = await record_dispatch(
        ctx.session, college_id=college.id,
        task_name="app.tasks.document_tasks.process_pdf_document_task",
        args=[str(doc.id), str(college.id)], queue="documents",
        dedupe_key=f"pdf-reprocess:{doc.id}:{doc.updated_at.isoformat()}",
    )
    await ctx.session.commit()

    mode = await publish_dispatch(dispatch_id)
    if mode == "UNAVAILABLE":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Document {doc.id} remains failed because processing could not be queued.",
        )

    res_item = DocumentDetailResponse.model_validate(doc)
    try:
        res_item.download_url = await document_storage_service.get_signed_url(college.id, doc.storage_path)
    except Exception:
        res_item.download_url = None

    return APIResponse(
        success=True,
        message=f"Document '{doc.original_filename}' re-queued for processing ({mode}).",
        data=res_item,
    )


@router.post(
    "/documents/{document_id}/approve",
    response_model=APIResponse[DocumentDetailResponse],
    summary="Approve document and publish all its extracted knowledge chunks",
)
async def approve_document(
    document_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Marks document as COMPLETED and approves & publishes its extracted knowledge chunks."""
    college = ctx.college
    if not await lock_document_workflow(
        ctx.session, college.id, document_id, wait=False
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Document work is in progress. Retry approval after processing completes.",
        )
    repo = CollegeAdminRepository(ctx.session)
    doc = await repo.get_document(college.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    active_lease = await ctx.session.scalar(text("""
        SELECT EXISTS (
            SELECT 1 FROM documents
             WHERE id=:document_id AND college_id=:college_id
               AND lease_owner IS NOT NULL AND lease_expires_at > NOW()
        )
    """), {"document_id": str(document_id), "college_id": str(college.id)})
    if active_lease:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Document work is in progress. Retry approval after processing completes.",
        )

    if doc.processing_status != "PENDING_REVIEW":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Document is {doc.processing_status}; only fully indexed documents "
                "in PENDING_REVIEW can be approved."
            ),
        )

    ready, reason, chunks = await _document_is_ready_for_approval(
        ctx.session, college.id, doc
    )
    if not ready:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Document cannot be approved: {reason}",
        )

    doc.processing_status = "COMPLETED"
    doc.failure_reason = None
    doc.lease_owner = None
    doc.lease_expires_at = None
    doc.updated_at = datetime.now(timezone.utc)

    # Explicit admin approval is the only operation that publishes these chunks.
    for chunk in chunks:
        chunk.status = "PUBLISHED"
        chunk.is_active = True
        chunk.updated_at = datetime.now(timezone.utc)

    # Also verify any facts extracted from this document
    facts_stmt = select(ExtractedFact).where(
        ExtractedFact.college_id == college.id,
        ExtractedFact.source_id == document_id,
    )
    f_result = await ctx.session.execute(facts_stmt)
    for fact in f_result.scalars().all():
        fact.verification_status = "ADMIN_VERIFIED"
        fact.updated_at = datetime.now(timezone.utc)

    await ctx.session.commit()

    res_item = DocumentDetailResponse.model_validate(doc)
    try:
        res_item.download_url = await document_storage_service.get_signed_url(college.id, doc.storage_path)
    except Exception:
        res_item.download_url = None

    return APIResponse(
        success=True,
        message=f"Document '{doc.original_filename}' approved and {len(chunks)} knowledge chunks published.",
        data=res_item,
    )


@router.post(
    "/documents/bulk-approve",
    response_model=APIResponse[Dict[str, int]],
    summary="Bulk approve all pending documents and their knowledge chunks",
)
async def bulk_approve_documents(
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Marks all pending documents as COMPLETED and publishes their knowledge chunks."""
    college = ctx.college
    candidate_result = await ctx.session.execute(
        select(Document.id).where(
            Document.college_id == college.id,
            Document.processing_status == "PENDING_REVIEW",
        ).order_by(Document.id)
    )
    candidate_ids = list(candidate_result.scalars().all())
    locked_ids = []
    for candidate_id in candidate_ids:
        if await lock_document_workflow(
            ctx.session, college.id, candidate_id, wait=False
        ):
            locked_ids.append(candidate_id)

    if locked_ids:
        docs_stmt = (
            select(Document)
            .where(
                Document.college_id == college.id,
                Document.id.in_(locked_ids),
                Document.processing_status == "PENDING_REVIEW",
                or_(
                    Document.lease_owner.is_(None),
                    Document.lease_expires_at.is_(None),
                    Document.lease_expires_at <= func.now(),
                ),
            )
            .order_by(Document.id)
            .with_for_update(skip_locked=True)
        )
        result = await ctx.session.execute(docs_stmt)
        docs = result.scalars().all()
    else:
        docs = []

    ready_docs: list[Document] = []
    chunks_by_document: dict[uuid.UUID, list[KnowledgeChunk]] = {}
    skipped_documents = 0
    for doc in docs:
        ready, _reason, chunks = await _document_is_ready_for_approval(
            ctx.session, college.id, doc
        )
        if ready:
            ready_docs.append(doc)
            chunks_by_document[doc.id] = chunks
        else:
            skipped_documents += 1

    doc_ids = [d.id for d in ready_docs]
    chunks_count = 0
    if doc_ids:
        for d in ready_docs:
            d.processing_status = "COMPLETED"
            d.failure_reason = None
            d.lease_owner = None
            d.lease_expires_at = None
            d.updated_at = datetime.now(timezone.utc)
            for chunk in chunks_by_document[d.id]:
                chunk.status = "PUBLISHED"
                chunk.is_active = True
                chunk.updated_at = datetime.now(timezone.utc)
                chunks_count += 1

        facts_stmt = select(ExtractedFact).where(
            ExtractedFact.college_id == college.id,
            ExtractedFact.source_id.in_(doc_ids),
        )
        f_result = await ctx.session.execute(facts_stmt)
        for fact in f_result.scalars().all():
            fact.verification_status = "ADMIN_VERIFIED"
            fact.updated_at = datetime.now(timezone.utc)

    await ctx.session.commit()
    return APIResponse(
        success=True,
        message=(
            f"Approved {len(ready_docs)} documents and published {chunks_count} "
            f"knowledge chunks; skipped {skipped_documents} documents that failed readiness checks."
        ),
        data={
            "approved_documents": len(ready_docs),
            "published_chunks": chunks_count,
            "skipped_documents": skipped_documents,
        },
    )


@router.delete(
    "/documents/{document_id}",
    response_model=APIResponse[Dict[str, Any]],
    summary="Delete a document",
)
async def delete_document(
    document_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Deletes document record and removes binary from private storage."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    doc = await repo.get_document(college.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    storage_path = doc.storage_path
    deleted = await repo.delete_document(college.id, document_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    # Remove storage binary
    await document_storage_service.delete_file(college.id, storage_path)

    return APIResponse(success=True, message="Document permanently removed", data={"id": str(document_id)})


@router.get(
    "/documents/raw/{college_id}/{document_id}.pdf",
    summary="Authorized binary file streaming for tenant documents",
)
async def stream_local_document(
    college_id: uuid.UUID,
    document_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Streams an authorized tenant document binary with PDF Content-Type."""
    if ctx.college.id != college_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-tenant document access denied.",
        )
    repo = CollegeAdminRepository(ctx.session)
    doc = await repo.get_document(ctx.college.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    storage_path = doc.storage_path or f"{ctx.college.id}/{document_id}.pdf"
    try:
        data = await document_storage_service.get_file_bytes(ctx.college.id, storage_path)
        return Response(
            content=data,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f"inline; filename={document_id}.pdf",
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document binary not found.")


# ==============================================================================
# 6. KNOWLEDGE BASE EXPLORER & REVIEW QUEUE
# ==============================================================================

@router.get(
    "/knowledge",
    response_model=APIResponse[List[KnowledgeChunkResponse]],
    summary="Query knowledge base records for this college",
)
async def list_knowledge_chunks(
    status_filter: Optional[str] = Query(None, description="PENDING_REVIEW, APPROVED, PUBLISHED, REJECTED, STALE"),
    source_type: Optional[str] = Query(None, description="OFFICIAL_WEBSITE, WEBSITE, DOCUMENT, or PDF"),
    source_id: Optional[uuid.UUID] = Query(None, description="Filter by the originating document or website source UUID"),
    category: Optional[str] = Query(None, description="Filter by 15 categories (ADMISSIONS, FEES, COURSES, etc.)"),
    search: Optional[str] = Query(None, description="Search keyword in chunk text"),
    limit: int = 50,
    offset: int = 0,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Explores atomic knowledge chunks with source citations and category classification."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    chunks = await repo.list_knowledge_chunks(
        college.id,
        status=status_filter,
        source_type=source_type,
        source_id=source_id,
        category=category,
        search=search,
        limit=limit,
        offset=offset,
    )
    return APIResponse(
        success=True,
        message=f"Retrieved {len(chunks)} knowledge chunks",
        data=[KnowledgeChunkResponse.model_validate(c) for c in chunks],
    )


@router.get(
    "/knowledge/auto-faq-candidates",
    response_model=APIResponse[List[Dict[str, Any]]],
    summary="Find frequently asked questions with verified published answers",
)
async def list_auto_faq_candidates(
    limit: int = Query(20, ge=1, le=100),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    candidates = await faq_drafting_service.list_candidates(
        ctx.session, ctx.college.id, min_occurrences=3, limit=limit
    )
    return APIResponse(
        success=True,
        message=f"Retrieved {len(candidates)} verified FAQ draft candidates",
        data=candidates,
    )


@router.post(
    "/knowledge/auto-faq-drafts",
    response_model=APIResponse[KnowledgeChunkResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Stage an inactive FAQ draft from repeated verified answers",
)
async def create_auto_faq_draft(
    req: AutoFaqDraftRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    candidate = next(
        (
            item
            for item in await faq_drafting_service.list_candidates(
                ctx.session, ctx.college.id, min_occurrences=3, limit=100
            )
            if item["question_key"] == req.question_key
        ),
        None,
    )
    if not candidate:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No current frequently asked verified answer is available for this college.",
        )

    try:
        chunk = await faq_drafting_service.create_pending_draft(
            ctx.session,
            ctx.college.id,
            candidate,
        )
    except FaqDraftEmbeddingUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    if not chunk:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A draft or prior FAQ already exists for this question.",
        )
    await ctx.session.commit()
    return APIResponse(
        success=True,
        message="FAQ draft created as inactive pending review; it is not available to students.",
        data=KnowledgeChunkResponse.model_validate(chunk),
    )


@router.get(
    "/reviews",
    response_model=APIResponse[List[KnowledgeChunkResponse]],
    summary="List knowledge chunks pending human review",
)
async def list_pending_reviews(
    category: Optional[str] = Query(None, description="Optional category filter"),
    limit: int = 50,
    offset: int = 0,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Retrieves items in the human review queue awaiting administrator verification."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    chunks = await repo.list_knowledge_chunks(
        college.id,
        status="PENDING_REVIEW",
        category=category,
        limit=limit,
        offset=offset,
    )
    return APIResponse(
        success=True,
        message=f"Found {len(chunks)} knowledge chunks pending review",
        data=[KnowledgeChunkResponse.model_validate(c) for c in chunks],
    )


@router.post(
    "/reviews/{chunk_id}/decision",
    response_model=APIResponse[KnowledgeChunkResponse],
    summary="Submit human verification decision (APPROVE or REJECT)",
)
async def submit_review_decision(
    chunk_id: uuid.UUID,
    req: KnowledgeReviewDecisionRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Applies administrator approval or rejection to an extracted knowledge chunk.
    Separate publication action is required before chunks become live in vector search.
    """
    college = ctx.college
    current_user = ctx.user
    decision = req.decision.upper().strip()
    if decision not in ("APPROVE", "APPROVED", "REJECT", "REJECTED"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Decision must be either 'APPROVED' or 'REJECTED'.",
        )
    normalized_decision = "APPROVED" if "APPROVE" in decision else "REJECTED"

    repo = CollegeAdminRepository(ctx.session)
    chunk = await repo.review_knowledge_chunk(
        college_id=college.id,
        chunk_id=chunk_id,
        reviewer_id=current_user.id,
        decision=normalized_decision,
        comments=req.comments,
    )
    if not chunk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Knowledge chunk not found.")

    if normalized_decision == "REJECTED":
        await _sync_question_review_from_rejected_chunk(ctx.session, chunk, current_user.id, req.comments)

    await ctx.session.commit()
    return APIResponse(
        success=True,
        message=f"Knowledge chunk marked as {normalized_decision}",
        data=KnowledgeChunkResponse.model_validate(chunk),
    )


@router.post(
    "/reviews/bulk-decision",
    response_model=APIResponse[Dict[str, int]],
    summary="Bulk approve or reject multiple knowledge chunks",
)
async def bulk_review_decisions(
    req: BulkKnowledgeReviewRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Applies human review decisions in batch."""
    college = ctx.college
    current_user = ctx.user
    decision = "APPROVED" if "APPROVE" in req.decision.upper() else "REJECTED"
    repo = CollegeAdminRepository(ctx.session)
    count = 0
    for chunk_id in req.chunk_ids:
        chunk = await repo.review_knowledge_chunk(
            college_id=college.id,
            chunk_id=chunk_id,
            reviewer_id=current_user.id,
            decision=decision,
            comments=req.comments,
        )
        if chunk:
            count += 1
            if decision == "REJECTED":
                await _sync_question_review_from_rejected_chunk(ctx.session, chunk, current_user.id, req.comments)
    await ctx.session.commit()
    return APIResponse(
        success=True,
        message=f"Successfully marked {count} chunks as {decision}",
        data={"processed_count": count},
    )


@router.post(
    "/reviews/approve-all",
    response_model=APIResponse[Dict[str, int]],
    summary="Approve all pending knowledge chunks without publishing",
)
async def approve_all_pending_reviews(
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Approves every pending chunk for this college; publishing remains separate."""
    repo = CollegeAdminRepository(ctx.session)
    approved_count = await repo.approve_all_pending_knowledge_chunks(
        college_id=ctx.college.id,
        reviewer_id=ctx.user.id,
    )
    await ctx.session.commit()
    return APIResponse(
        success=True,
        message=f"Approved {approved_count} pending knowledge chunks; none were published",
        data={"approved_count": approved_count},
    )


@router.patch(
    "/knowledge/{chunk_id}",
    response_model=APIResponse[KnowledgeChunkResponse],
    summary="Edit chunk text prior to approval",
)
async def update_knowledge_chunk(
    chunk_id: uuid.UUID,
    req: KnowledgeChunkTextUpdate,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Corrects or clarifies extracted text before approving."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    chunk = await repo.update_knowledge_chunk_text(college.id, chunk_id, req.chunk_text)
    if not chunk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Knowledge chunk not found.")

    await ctx.session.commit()
    return APIResponse(
        success=True,
        message="Knowledge chunk text updated",
        data=KnowledgeChunkResponse.model_validate(chunk),
    )


@router.get("/unanswered-questions", response_model=APIResponse[List[Dict[str, Any]]])
async def list_unanswered_question_reviews(
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Return live knowledge gaps merged with durable, tenant-scoped review state."""
    college = ctx.college
    records = (await ctx.session.execute(
        select(UnansweredQuestionReview)
        .where(UnansweredQuestionReview.college_id == college.id)
        .order_by(desc(UnansweredQuestionReview.updated_at))
        .limit(500)
    )).scalars().all()
    by_key = {record.question_key: record for record in records}
    occurrences = (await ctx.session.execute(
        select(UnansweredQuestionOccurrence)
        .where(UnansweredQuestionOccurrence.college_id == college.id)
        .order_by(desc(UnansweredQuestionOccurrence.created_at))
        .limit(2000)
    )).scalars().all()
    latest_occurrence_by_key = {}
    for occurrence in occurrences:
        latest_occurrence_by_key.setdefault(occurrence.question_key, occurrence)
    live = await analytics_service.get_unanswered_questions(
        college_id=college.id, limit=500, session=ctx.session
    )
    items: Dict[str, Dict[str, Any]] = {}
    for question in live:
        key = _unanswered_question_key(question.query)
        record = by_key.get(key)
        occurrence = latest_occurrence_by_key.get(key)
        items[key] = {
            "id": str(record.id) if record else None,
            "question_key": key,
            "question_text": question.query,
            "occurrence_count": question.occurrence_count,
            "last_occurred_at": question.last_occurred_at.isoformat(),
            "sample_session_id": str(question.sample_session_id) if question.sample_session_id else None,
            "sample_message_id": str(occurrence.message_id) if occurrence and occurrence.message_id else None,
            "status": record.status if record else "OPEN",
            "answer_chunk_id": str(record.answer_chunk_id) if record and record.answer_chunk_id else None,
        }
    for key, record in by_key.items():
        occurrence = latest_occurrence_by_key.get(key)
        items.setdefault(key, {
            "id": str(record.id), "question_key": key, "question_text": record.question_text,
            "occurrence_count": 0, "last_occurred_at": record.updated_at.isoformat(),
            "sample_session_id": str(occurrence.session_id) if occurrence and occurrence.session_id else None,
            "sample_message_id": str(occurrence.message_id) if occurrence and occurrence.message_id else None,
            "status": record.status,
            "answer_chunk_id": str(record.answer_chunk_id) if record.answer_chunk_id else None,
        })
    result = list(items.values())
    if status_filter:
        normalized = status_filter.upper()
        if normalized not in {"OPEN", "IN_REVIEW", "ANSWER_PROPOSED", "RESOLVED", "DISMISSED"}:
            raise HTTPException(status_code=400, detail="Invalid unanswered question status filter.")
        result = [item for item in result if item["status"] == normalized]
    return APIResponse(success=True, message=f"Retrieved {len(result)} unanswered question reviews", data=result[:limit])


@router.post("/unanswered-questions/reviews", response_model=APIResponse[Dict[str, Any]], status_code=status.HTTP_201_CREATED)
async def start_unanswered_question_review(
    question_text: str = Form(..., min_length=3, max_length=2000),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Persist an admin review only for a currently observed unresolved question."""
    normalized_text = " ".join(question_text.split())
    live = await analytics_service.get_unanswered_questions(college_id=ctx.college.id, limit=500, session=ctx.session)
    matching = next((item for item in live if _unanswered_question_key(item.query) == _unanswered_question_key(normalized_text)), None)
    if not matching:
        raise HTTPException(status_code=404, detail="Unanswered question not found in this college's review queue.")
    key = _unanswered_question_key(matching.query)
    record = await ctx.session.scalar(select(UnansweredQuestionReview).where(
        UnansweredQuestionReview.college_id == ctx.college.id,
        UnansweredQuestionReview.question_key == key,
    ))
    if record:
        return APIResponse(success=True, message="Question review already exists", data={"id": str(record.id), "status": record.status})
    record = UnansweredQuestionReview(
        college_id=ctx.college.id, question_key=key, question_text=matching.query,
        status="IN_REVIEW", reviewed_by_user_id=ctx.user.id,
    )
    ctx.session.add(record)
    await ctx.session.flush()
    await _write_unanswered_history(ctx.session, record, ctx.user.id, "REVIEW_STARTED", None)
    await ctx.session.commit()
    return APIResponse(success=True, message="Question review started", data={"id": str(record.id), "status": record.status})


@router.patch("/unanswered-questions/reviews/{review_id}/status", response_model=APIResponse[Dict[str, Any]])
async def update_unanswered_question_status(
    review_id: uuid.UUID,
    req: UnansweredQuestionStatusRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    record = await ctx.session.scalar(select(UnansweredQuestionReview).where(
        UnansweredQuestionReview.id == review_id,
        UnansweredQuestionReview.college_id == ctx.college.id,
    ))
    if not record:
        raise HTTPException(status_code=404, detail="Unanswered question review not found.")
    if record.status == "RESOLVED":
        raise HTTPException(status_code=409, detail="Published answers must be unpublished before reopening this question.")
    if record.status == "ANSWER_PROPOSED" and req.status != "ANSWER_PROPOSED":
        raise HTTPException(status_code=409, detail="Review or reject the staged answer in the knowledge review queue before changing this question's status.")
    previous = record.status
    record.status = req.status
    record.reviewed_by_user_id = ctx.user.id
    record.updated_at = datetime.now(timezone.utc)
    await _write_unanswered_history(ctx.session, record, ctx.user.id, "STATUS_CHANGED", previous, {"notes": req.notes} if req.notes else {})
    await ctx.session.commit()
    return APIResponse(success=True, message="Question review status updated", data={"id": str(record.id), "status": record.status})


@router.post("/unanswered-questions/reviews/{review_id}/answer", response_model=APIResponse[Dict[str, Any]], status_code=status.HTTP_201_CREATED)
async def propose_unanswered_question_answer(
    review_id: uuid.UUID,
    req: UnansweredQuestionAnswerRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Create an inactive pending FAQ knowledge chunk grounded in published same-college evidence."""
    record = await ctx.session.scalar(select(UnansweredQuestionReview).where(
        UnansweredQuestionReview.id == review_id,
        UnansweredQuestionReview.college_id == ctx.college.id,
    ))
    if not record:
        raise HTTPException(status_code=404, detail="Unanswered question review not found.")
    if record.status != "IN_REVIEW":
        raise HTTPException(status_code=409, detail="Start or reopen review before proposing an answer.")
    sources = (await ctx.session.execute(select(KnowledgeChunk).where(
        KnowledgeChunk.college_id == ctx.college.id,
        KnowledgeChunk.id.in_(req.source_chunk_ids),
        KnowledgeChunk.status == "PUBLISHED",
        KnowledgeChunk.is_active.is_(True),
        KnowledgeChunk.embedding.is_not(None),
    ))).scalars().all()
    if len(sources) != len(req.source_chunk_ids):
        raise HTTPException(status_code=422, detail="Every evidence source must be active, published, embedded, and owned by this college.")
    answer_text = req.answer_text.strip()
    chunk_id = uuid.uuid4()
    try:
        vector = await embedding_service.get_embedding(f"{record.question_text}\n{answer_text}")
    except Exception as exc:
        logger.warning("FAQ answer proposal embedding unavailable for tenant-scoped review %s: %s", review_id, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Answer proposal could not be indexed; retry when the embedding service is available.") from exc
    source_citations = rag_service.build_citations([(source, 1.0) for source in sources], ctx.college)
    chunk = KnowledgeChunk(
        id=chunk_id, college_id=ctx.college.id, source_type="ADMIN_STRUCTURED", source_id=chunk_id,
        category="FAQ", heading=record.question_text[:255],
        content_hash=hashlib.sha256(answer_text.encode("utf-8")).hexdigest(),
        chunk_text=answer_text, embedding=vector, status="PENDING_REVIEW", is_active=False,
        chunk_metadata={
            "source_title": "Administrator drafted answer pending human review",
            "embedding_model": embedding_service.model_name,
            "source_citations": source_citations,
            "review_question_id": str(record.id),
            "evidence_chunk_ids": [str(source.id) for source in sources],
            "answer_authored_by": str(ctx.user.id),
        },
    )
    ctx.session.add(chunk)
    previous = record.status
    record.answer_chunk_id = chunk.id
    record.status = "ANSWER_PROPOSED"
    record.reviewed_by_user_id = ctx.user.id
    record.updated_at = datetime.now(timezone.utc)
    await ctx.session.flush()
    await _write_unanswered_history(
        ctx.session, record, ctx.user.id, "ANSWER_PROPOSED", previous,
        {"answer_chunk_id": str(chunk.id), "evidence_chunk_ids": [str(source.id) for source in sources], "notes": req.notes},
    )
    await ctx.session.commit()
    return APIResponse(success=True, message="Answer proposal staged as pending review; it is not available to students until approved and published.", data={"review_id": str(record.id), "answer_chunk_id": str(chunk.id), "status": record.status, "knowledge_status": chunk.status})


@router.get("/unanswered-questions/reviews/{review_id}/history", response_model=APIResponse[List[Dict[str, Any]]])
async def get_unanswered_question_review_history(
    review_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    record = await ctx.session.scalar(select(UnansweredQuestionReview.id).where(
        UnansweredQuestionReview.id == review_id,
        UnansweredQuestionReview.college_id == ctx.college.id,
    ))
    if not record:
        raise HTTPException(status_code=404, detail="Unanswered question review not found.")
    history = (await ctx.session.execute(select(UnansweredQuestionReviewHistory).where(
        UnansweredQuestionReviewHistory.review_id == review_id,
        UnansweredQuestionReviewHistory.college_id == ctx.college.id,
    ).order_by(UnansweredQuestionReviewHistory.created_at))).scalars().all()
    return APIResponse(success=True, message=f"Retrieved {len(history)} review events", data=[{
        "id": str(item.id), "action": item.action, "previous_status": item.previous_status,
        "new_status": item.new_status, "details": item.details,
        "changed_by_user_id": str(item.changed_by_user_id) if item.changed_by_user_id else None,
        "created_at": item.created_at.isoformat(),
    } for item in history])


@router.post(
    "/knowledge/{chunk_id}/publish",
    response_model=APIResponse[KnowledgeChunkResponse],
    summary="Publish approved chunk to live student vector search",
)
async def publish_knowledge_chunk(
    chunk_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Promotes an approved chunk to live student RAG retrieval."""
    college = ctx.college
    current_user = ctx.user
    repo = CollegeAdminRepository(ctx.session)
    chunk = await repo.publish_knowledge_chunk(college.id, chunk_id, reviewer_id=current_user.id)
    if not chunk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Knowledge chunk not found.")

    await _sync_question_review_from_published_chunk(ctx.session, chunk, current_user.id)
    await ctx.session.commit()
    return APIResponse(
        success=True,
        message="Knowledge chunk published to live student search",
        data=KnowledgeChunkResponse.model_validate(chunk),
    )


@router.post(
    "/knowledge/bulk-publish",
    response_model=APIResponse[Dict[str, int]],
    summary="Publish multiple approved chunks in batch",
)
async def bulk_publish_chunks(
    req: BulkKnowledgePublishRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Publishes a list of approved knowledge chunks to live vector search."""
    college = ctx.college
    current_user = ctx.user
    repo = CollegeAdminRepository(ctx.session)
    count = 0
    for chunk_id in req.chunk_ids:
        chunk = await repo.publish_knowledge_chunk(college.id, chunk_id, reviewer_id=current_user.id)
        if chunk:
            count += 1
            await _sync_question_review_from_published_chunk(ctx.session, chunk, current_user.id)
    await ctx.session.commit()
    return APIResponse(
        success=True,
        message=f"Successfully published {count} knowledge chunks to live search",
        data={"published_count": count},
    )


@router.post(
    "/knowledge/{chunk_id}/unpublish",
    response_model=APIResponse[KnowledgeChunkResponse],
    summary="Unpublish chunk from live student search",
)
async def unpublish_knowledge_chunk(
    chunk_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Reverts a published chunk to inactive approved state."""
    college = ctx.college
    current_user = ctx.user
    repo = CollegeAdminRepository(ctx.session)
    chunk = await repo.unpublish_knowledge_chunk(college.id, chunk_id, reviewer_id=current_user.id)
    if not chunk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Knowledge chunk not found.")

    question_review_id = (chunk.chunk_metadata or {}).get("review_question_id")
    if question_review_id:
        review = await ctx.session.scalar(select(UnansweredQuestionReview).where(
            UnansweredQuestionReview.id == uuid.UUID(str(question_review_id)),
            UnansweredQuestionReview.college_id == college.id,
        ))
        if review:
            previous = review.status
            review.status = "ANSWER_PROPOSED"
            review.updated_at = datetime.now(timezone.utc)
            await _write_unanswered_history(ctx.session, review, current_user.id, "ANSWER_UNPUBLISHED", previous, {"answer_chunk_id": str(chunk.id)})
    await ctx.session.commit()
    return APIResponse(
        success=True,
        message="Knowledge chunk unpublished from live student search",
        data=KnowledgeChunkResponse.model_validate(chunk),
    )


@router.post(
    "/knowledge/publish-all",
    response_model=APIResponse[Dict[str, int]],
    summary="Publish all already-approved knowledge chunks to live student search",
)
async def approve_and_publish_all_chunks(
    ctx: CollegeTenantContext = Depends(get_college_context),
    source_type: Optional[str] = Query(None, description="Filter by source type: DOCUMENT, WEBSITE, etc."),
):
    """Publishes already-approved chunks without bypassing human review.

    Pending and rejected chunks remain unavailable until reviewed individually.
    Optional `source_type` query param (e.g. DOCUMENT, WEBSITE) to filter by source.
    """
    college = ctx.college
    current_user = ctx.user
    repo = CollegeAdminRepository(ctx.session)
    counts = await repo.publish_approved_chunks(
        college_id=college.id,
        reviewer_id=current_user.id,
        source_type=source_type,
    )
    await ctx.session.commit()
    return APIResponse(
        success=True,
        message=f"Published {counts['published_count']} previously approved chunks to live student search",
        data=counts,
    )


@router.post(
    "/knowledge/process",
    response_model=APIResponse[Dict[str, Any]],
    summary="Trigger knowledge extraction pipeline on crawled pages or documents",
)
async def trigger_knowledge_processing(
    req: KnowledgeProcessTriggerRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Triggers chunking, 15-category classification, and embedding generation."""
    college = ctx.college
    source_type = req.source_type.upper().strip()
    if source_type not in ("WEBSITE", "OFFICIAL_WEBSITE", "DOCUMENT", "PDF"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="source_type must be WEBSITE or DOCUMENT",
        )
    _require_celery_workers()
    if source_type in ("WEBSITE", "OFFICIAL_WEBSITE"):
        mode = await dispatch_website_knowledge_processing(
            college_id=college.id,
            page_ids=[req.source_id] if req.source_id else None,
        )
        if mode == "UNAVAILABLE":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Website knowledge processing could not be queued.",
            )
        return APIResponse(
            success=True,
            message="Website knowledge extraction dispatched",
            data={"mode": mode, "source_id": str(req.source_id)},
        )
    elif source_type in ("DOCUMENT", "PDF"):
        mode = await dispatch_document_knowledge_processing(
            college_id=college.id,
            document_id=req.source_id,
        )
        if mode == "UNAVAILABLE":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Document knowledge processing could not be queued.",
            )
        return APIResponse(
            success=True,
            message="Document knowledge extraction dispatched",
            data={"mode": mode, "document_id": str(req.source_id)},
        )


# ==============================================================================
# 7. STRUCTURED COLLEGE INFORMATION (EXTRACTED FACTS)
# ==============================================================================

@router.get(
    "/structured-data",
    response_model=APIResponse[List[ExtractedFactResponse]],
    summary="List structured college facts",
)
async def list_structured_facts(
    category: Optional[str] = Query(None, description="ABOUT, COURSES, ADMISSIONS, DEPARTMENTS, FACILITIES, FAQS"),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Lists structured institutional facts categorized by topic."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    facts = await repo.list_extracted_facts(college.id, category=category)
    return APIResponse(
        success=True,
        message=f"Retrieved {len(facts)} structured facts",
        data=[ExtractedFactResponse.model_validate(f) for f in facts],
    )


@router.post(
    "/structured-data",
    response_model=APIResponse[ExtractedFactResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create a new structured college fact",
)
async def create_structured_fact(
    req: ExtractedFactCreateRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Adds a verified structured factual claim for the college."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    fact = ExtractedFact(
        id=uuid.uuid4(),
        college_id=college.id,
        source_type="ADMIN_STRUCTURED",
        source_id=college.id,
        category=req.category.upper().strip(),
        fact_key=req.fact_key.strip(),
        fact_value=req.fact_value.strip(),
        verification_status="ADMIN_VERIFIED",
    )
    created = await repo.create_extracted_fact(fact)
    return APIResponse(
        success=True,
        message="Structured fact recorded successfully",
        data=ExtractedFactResponse.model_validate(created),
    )


@router.patch(
    "/structured-data/{fact_id}",
    response_model=APIResponse[ExtractedFactResponse],
    summary="Update an existing structured fact",
)
async def update_structured_fact(
    fact_id: uuid.UUID,
    req: ExtractedFactUpdateRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Updates a structured factual entry."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    updated = await repo.update_extracted_fact(college.id, fact_id, req.model_dump(exclude_unset=True))
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Structured fact not found.")

    return APIResponse(
        success=True,
        message="Structured fact updated",
        data=ExtractedFactResponse.model_validate(updated),
    )


@router.delete(
    "/structured-data/{fact_id}",
    response_model=APIResponse[Dict[str, Any]],
    summary="Delete a structured fact",
)
async def delete_structured_fact(
    fact_id: uuid.UUID,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Deletes a structured fact record."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    deleted = await repo.delete_extracted_fact(college.id, fact_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Structured fact not found.")

    return APIResponse(success=True, message="Structured fact removed", data={"id": str(fact_id)})


@router.post(
    "/structured-data/bulk-approve",
    response_model=APIResponse[Dict[str, int]],
    summary="Bulk approve structured college facts",
)
async def bulk_approve_structured_facts(
    fact_ids: Optional[List[uuid.UUID]] = Body(None, embed=True),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Approves all or specified pending structured facts for this college."""
    college = ctx.college
    stmt = select(ExtractedFact).where(
        ExtractedFact.college_id == college.id,
    )
    if fact_ids:
        stmt = stmt.where(ExtractedFact.id.in_(fact_ids))
    else:
        stmt = stmt.where(ExtractedFact.verification_status != "ADMIN_VERIFIED")

    result = await ctx.session.execute(stmt)
    facts = result.scalars().all()
    for fact in facts:
        fact.verification_status = "ADMIN_VERIFIED"
        fact.updated_at = datetime.now(timezone.utc)

    await ctx.session.commit()
    return APIResponse(
        success=True,
        message=f"Successfully approved {len(facts)} structured facts.",
        data={"approved_count": len(facts)},
    )


# ==============================================================================
# 8. INSTITUTIONAL ANALYTICS
# ==============================================================================

@router.get(
    "/analytics",
    response_model=APIResponse[CollegeAnalyticsResponse],
    summary="College student chatbot usage and telemetry",
)
async def get_college_analytics(
    time_range: str = Query("30D", description="TODAY, 7D, 30D, 90D"),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Returns analytics scoped strictly to this college's chatbot interactions."""
    college = ctx.college
    data = await analytics_service.get_college_analytics(
        college_id=college.id,
        time_range=time_range,
        session=ctx.session,
    )
    response_data = CollegeAnalyticsResponse(
        total_queries=data.total_queries,
        daily_queries=data.daily_query_trend,
        popular_questions=[item.model_dump() for item in data.frequent_questions],
        unanswered_questions=[
            f"{item.query} ({item.occurrence_count} asks)"
            for item in data.unanswered_questions
        ],
        source_usage=data.source_distribution,
        badge_distribution=data.source_distribution,
        satisfaction_score=data.satisfaction_score,
    )
    return APIResponse(
        success=True,
        message="College analytics loaded",
        data=response_data,
    )


# ==============================================================================
# 9. STUDENT SUPPORT TICKETS & FEEDBACK
# ==============================================================================

@router.get(
    "/support",
    response_model=APIResponse[List[CollegeSupportTicketResponse]],
    summary="List student support inquiries for this college",
)
async def list_support_tickets(
    status_filter: Optional[str] = Query(None, description="OPEN, IN_PROGRESS, RESOLVED, CLOSED"),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Lists student inquiries escalated when reliable AI answer was unavailable."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    tickets = await repo.list_support_tickets(college.id, status=status_filter)
    return APIResponse(
        success=True,
        message=f"Retrieved {len(tickets)} support tickets",
        data=[CollegeSupportTicketResponse.model_validate(t) for t in tickets],
    )


@router.patch(
    "/support/{ticket_id}",
    response_model=APIResponse[Dict[str, Any]],
    summary="Resolve student support inquiry",
)
async def resolve_support_ticket(
    ticket_id: uuid.UUID,
    req: CollegeSupportTicketResolution,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Updates status and delivers resolution notes for student inquiry."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    ticket = await repo.resolve_support_ticket(college.id, ticket_id, req.status, req.response_notes)
    if not ticket:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Support ticket not found.")

    return APIResponse(
        success=True,
        message=f"Support ticket updated to {req.status}",
        data={"id": str(ticket.id), "status": ticket.status},
    )


@router.get(
    "/feedback",
    response_model=APIResponse[List[CollegeFeedbackResponse]],
    summary="List student rating feedback on chatbot answers",
)
async def list_feedback(
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Returns student ratings and comments on chatbot messages."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    feedbacks = await repo.list_feedback(college.id)
    return APIResponse(
        success=True,
        message=f"Retrieved {len(feedbacks)} feedback records",
        data=[
            CollegeFeedbackResponse(
                id=f.id,
                message_id=f.message_id,
                user_email=f.user.email if f.user else "Anonymous Student",
                rating=f.rating,
                comments=f.comments,
                created_at=f.created_at,
            )
            for f in feedbacks
        ],
    )


@router.get(
    "/feedback/review-queue",
    response_model=APIResponse[List[CollegeFeedbackResponse]],
    summary="List tenant-scoped negative feedback for review",
)
async def list_feedback_review_queue(
    review_status: Optional[str] = Query(
        None,
        pattern="^(OPEN|IN_PROGRESS|RESOLVED|DISMISSED)$",
    ),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Returns negative ratings and their source conversation for the current college."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    feedback_items = await repo.list_negative_feedback(
        college.id,
        review_status=review_status,
        limit=limit,
        offset=offset,
    )
    return APIResponse(
        success=True,
        message=f"Retrieved {len(feedback_items)} negative feedback records",
        data=[
            CollegeFeedbackResponse(
                id=feedback.id,
                message_id=feedback.message_id,
                session_id=feedback.session_id,
                user_email=feedback.user.email if feedback.user else "Anonymous Student",
                rating=feedback.rating,
                category=feedback.category,
                comments=feedback.comments,
                question=question,
                answer=feedback.message.message_text,
                review_status=feedback.review_status,
                reviewed_at=feedback.reviewed_at,
                review_notes=feedback.review_notes,
                created_at=feedback.created_at,
            )
            for feedback, question in feedback_items
        ],
    )


@router.patch(
    "/feedback/{feedback_id}/review",
    response_model=APIResponse[Dict[str, Any]],
    summary="Update a negative-feedback review",
)
async def update_feedback_review(
    feedback_id: uuid.UUID,
    req: CollegeFeedbackReviewRequest,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Updates review state and writes an audit entry for the current college."""
    repo = CollegeAdminRepository(ctx.session)
    feedback = await repo.update_negative_feedback_review(
        ctx.college.id,
        feedback_id,
        ctx.user.id,
        req.status,
        req.review_notes,
    )
    if feedback is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Negative feedback not found.",
        )
    return APIResponse(
        success=True,
        message=f"Feedback review updated to {feedback.review_status}",
        data={
            "id": str(feedback.id),
            "review_status": feedback.review_status,
            "reviewed_at": feedback.reviewed_at,
            "review_notes": feedback.review_notes,
        },
    )


# ==============================================================================
# 10. SYSTEM ALERTS & NOTIFICATIONS
# ==============================================================================

@router.get(
    "/notifications",
    response_model=APIResponse[List[CollegeNotificationItem]],
    summary="List institutional system alerts & notices",
)
async def list_notifications(
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Returns alerts regarding crawler runs, document processing, and pending reviews."""
    college = ctx.college
    repo = CollegeAdminRepository(ctx.session)
    stats = await repo.get_dashboard_stats(college.id)

    notifications: List[CollegeNotificationItem] = []

    if stats["pending_reviews"] > 0:
        notifications.append(
            CollegeNotificationItem(
                id="notif_1",
                title="Knowledge Chunks Awaiting Verification",
                message=f"There are {stats['pending_reviews']} extracted knowledge chunks waiting for your review before they can be published.",
                type="WARNING",
                created_at=datetime.now(timezone.utc),
            )
        )

    if stats["open_tickets_count"] > 0:
        notifications.append(
            CollegeNotificationItem(
                id="notif_2",
                title="Escalated Student Inquiries",
                message=f"{stats['open_tickets_count']} student support inquiries require attention from college staff.",
                type="INFO",
                created_at=datetime.now(timezone.utc),
            )
        )

    notifications.append(
        CollegeNotificationItem(
            id="notif_3",
            title="Institutional Tenant Protected",
            message=f"All queries and documents for '{college.name}' are isolated with Row Level Security (RLS).",
            type="SUCCESS",
            created_at=datetime.now(timezone.utc),
        )
    )

    return APIResponse(
        success=True,
        message="Notifications retrieved",
        data=notifications,
    )


# ==============================================================================
# 11. COLLEGE ONBOARDING PROGRESS WIZARD (PHASE 6)
# ==============================================================================

@router.get(
    "/onboarding",
    response_model=APIResponse[CollegeOnboardingProgressResponse],
    summary="Get multi-step onboarding progression for current college tenant",
)
async def get_onboarding_progress(
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Retrieves current onboarding wizard progression and milestone states."""
    college = ctx.college
    reg_repo = RegistrationRepository(ctx.session)
    prog = await reg_repo.get_onboarding_progress(college.id)

    if prog:
        res_data = CollegeOnboardingProgressResponse.model_validate(prog)
        res_data.college_name = college.name
        res_data.college_slug = college.slug
    else:
        res_data = CollegeOnboardingProgressResponse(
            college_id=college.id,
            college_name=college.name,
            college_slug=college.slug,
            current_step=1,
            is_approved=college.status == "APPROVED",
            admin_assigned=False,
        )

    return APIResponse(
        success=True,
        message="Onboarding progress retrieved",
        data=res_data,
    )


@router.patch(
    "/onboarding",
    response_model=APIResponse[CollegeOnboardingProgressResponse],
    summary="Update onboarding progress step and milestone data",
)
async def update_onboarding_progress(
    req: CollegeOnboardingProgressUpdate,
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Saves completion state for profile, website, or document onboarding steps."""
    college = ctx.college
    reg_repo = RegistrationRepository(ctx.session)
    try:
        prog = await reg_repo.update_onboarding_progress(
            college_id=college.id,
            current_step=req.current_step,
            profile_completed=req.profile_completed,
            website_configured=req.website_configured,
            documents_uploaded=req.documents_uploaded,
            knowledge_ready=req.knowledge_ready,
            step_data=req.step_data,
        )
    except OnboardingProgressNotProvisionedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Onboarding progress has not been provisioned for this college.",
        ) from exc

    res_data = CollegeOnboardingProgressResponse.model_validate(prog)
    res_data.college_name = college.name
    res_data.college_slug = college.slug

    return APIResponse(
        success=True,
        message="Onboarding progress updated successfully",
        data=res_data,
    )


@router.post(
    "/onboarding/complete",
    response_model=APIResponse[CollegeOnboardingProgressResponse],
    summary="Finalize onboarding wizard and mark institution ready for operation",
)
async def complete_onboarding_wizard(
    ctx: CollegeTenantContext = Depends(get_college_context),
):
    """Finalizes onboarding wizard: flags progress as completed and logs telemetry."""
    college = ctx.college
    current_user = ctx.user
    reg_repo = RegistrationRepository(ctx.session)
    try:
        prog = await reg_repo.complete_onboarding(
            college_id=college.id,
            admin_email=current_user.email,
        )
    except OnboardingProgressNotProvisionedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Onboarding progress has not been provisioned for this college.",
        ) from exc

    res_data = CollegeOnboardingProgressResponse.model_validate(prog)
    res_data.college_name = college.name
    res_data.college_slug = college.slug

    return APIResponse(
        success=True,
        message=f"Onboarding successfully completed for {college.name}! Institutional workspace is fully active.",
        data=res_data,
    )


