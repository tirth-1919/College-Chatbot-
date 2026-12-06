"""Global Super Administrator Governance API Router.

Endpoints for platform telemetry, AI provider orchestration, audit logs,
cross-tenant ingestion monitoring, tenant registrations, admin management,
support tickets, and system configuration.
"""

import uuid
import asyncio
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, text, select, desc, func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from app.database.session import get_db
from app.models.user import User
from app.models.ai import AIProviderConfig, AIProviderEvent
from app.models.prompt_injection_pattern import PromptInjectionPatternVersion
from app.models.audit import AuditLog
from app.models.system_setting import SystemSetting
from app.models.college import College
from app.models.website import CrawlJob, WebsiteSource
from app.models.document import Document
from app.models.chat import ChatMessage, ChatSession
from app.repositories.super_admin_repository import SuperAdminRepository
from app.repositories.college_repository import CollegeRepository
from app.repositories.registration_repository import RegistrationRepository
from app.models.registration import NotificationLog
from app.schemas.registration import (
    CollegeRegistrationResponse as Phase6RegistrationResponse,
    CollegeRegistrationDetailResponse,
    RegistrationReviewHistoryItem,
    RegistrationReviewDecisionRequest,
    CollegeAdminInviteRequest,
    CollegeAdminInvitationResponse,
    NotificationLogResponse,
)
from app.schemas.super_admin import (
    AIProviderConfigCreate,
    AIProviderConfigUpdate,
    AIProviderConfigResponse,
    AIProviderTestResponse,
    AuditLogResponse,
    UsageAnalyticsResponse,
    JobOverviewResponse,
    PlatformHealthResponse,
    SystemSettingsResponse,
    SystemSettingsUpdate,
    DashboardOverviewResponse,
    DashboardStats,
    RecentCollegeItem,
    CollegeRegistrationResponse,
    RegistrationDecisionRequest,
    CollegeAdminItem,
    AssignCollegeAdminRequest,
    SupportTicketSuperAdminResponse,
    SupportTicketStatusUpdate,
)
from app.schemas.common import APIResponse
from app.dependencies.auth import require_super_admin
from app.core.config import settings
from app.services.ai_provider_service import ai_provider_service, _PermanentFailure
from app.services.provider_health import get_persisted_gemini_health
from app.services.prompt_injection_patterns import normalize_pattern_text
from app.services.storage_service import document_storage_service
from app.services.ocr_service import ocr_engine
from app.tasks.worker_health import get_celery_health

router = APIRouter(prefix="/super-admin", tags=["Global Super Administration"])
logger = logging.getLogger("college_chatbot.super_admin")


class GeminiModelHealthItem(BaseModel):
    provider: str
    model: str
    status: str
    success_count_24h: int
    failure_count_24h: int
    average_latency_ms: Optional[float] = None
    last_checked_at: Optional[datetime] = None


class GeminiModelHealthResponse(BaseModel):
    models: List[GeminiModelHealthItem]
    observation_window_hours: int = 24
    health_source: str = "Observed generation requests; no active probe is sent."


class PromptInjectionPatternCreate(BaseModel):
    pattern_text: str = Field(min_length=3, max_length=200)
    is_active: bool = False


class PromptInjectionPatternUpdate(BaseModel):
    pattern_text: Optional[str] = Field(default=None, min_length=3, max_length=200)
    is_active: Optional[bool] = None


class PromptInjectionPatternVersionResponse(BaseModel):
    id: uuid.UUID
    pattern_key: uuid.UUID
    version: int
    pattern_text: str
    is_active: bool
    created_by: Optional[uuid.UUID]
    created_at: datetime

    model_config = {"from_attributes": True}


class PromptInjectionPatternListResponse(BaseModel):
    patterns: List[PromptInjectionPatternVersionResponse]


def _default_system_settings() -> dict[str, Any]:
    return {
        "allow_college_registration": True,
        "default_language": "en",
        "max_pdf_upload_mb": 50,
        "rate_limit_per_minute": 60,
        "maintenance_mode": False,
        "rag_similarity_threshold": settings.RAG_SIMILARITY_THRESHOLD,
    }


@router.get(
    "/ai-model-health",
    response_model=APIResponse[GeminiModelHealthResponse],
    summary="Get persisted health telemetry for configured Gemini models",
)
async def get_ai_model_health(
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Expose Gemini health derived from recent answer traffic without paid probes."""
    models = await get_persisted_gemini_health(
        session, settings.gemini_model_list
    )
    return APIResponse(
        success=True,
        message="Gemini model health retrieved",
        data=GeminiModelHealthResponse(
            models=[GeminiModelHealthItem.model_validate(model) for model in models]
        ),
    )


def _latest_pattern_versions_statement():
    latest = (
        select(
            PromptInjectionPatternVersion.pattern_key.label("pattern_key"),
            func.max(PromptInjectionPatternVersion.version).label("version"),
        )
        .group_by(PromptInjectionPatternVersion.pattern_key)
        .subquery()
    )
    return (
        select(PromptInjectionPatternVersion)
        .join(
            latest,
            and_(
                PromptInjectionPatternVersion.pattern_key == latest.c.pattern_key,
                PromptInjectionPatternVersion.version == latest.c.version,
            ),
        )
        .order_by(PromptInjectionPatternVersion.created_at.desc())
    )


def _normalize_pattern_or_422(pattern_text: str) -> str:
    try:
        return normalize_pattern_text(pattern_text)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.get(
    "/prompt-injection-patterns",
    response_model=APIResponse[PromptInjectionPatternListResponse],
    summary="List current managed prompt-injection patterns",
)
async def list_prompt_injection_patterns(
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(_latest_pattern_versions_statement())
    return APIResponse(
        success=True,
        message="Current prompt-injection patterns retrieved",
        data=PromptInjectionPatternListResponse(
            patterns=[
                PromptInjectionPatternVersionResponse.model_validate(row)
                for row in result.scalars().all()
            ]
        ),
    )


@router.get(
    "/prompt-injection-patterns/{pattern_key}/versions",
    response_model=APIResponse[PromptInjectionPatternListResponse],
    summary="List immutable revisions of a managed detection phrase",
)
async def list_prompt_injection_pattern_versions(
    pattern_key: uuid.UUID,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        select(PromptInjectionPatternVersion)
        .where(PromptInjectionPatternVersion.pattern_key == pattern_key)
        .order_by(PromptInjectionPatternVersion.version.desc())
    )
    rows = result.scalars().all()
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Prompt-injection pattern not found.",
        )
    return APIResponse(
        success=True,
        message="Prompt-injection pattern revisions retrieved",
        data=PromptInjectionPatternListResponse(
            patterns=[
                PromptInjectionPatternVersionResponse.model_validate(row)
                for row in rows
            ]
        ),
    )


@router.post(
    "/prompt-injection-patterns",
    response_model=APIResponse[PromptInjectionPatternVersionResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Propose an additive literal prompt-injection detection phrase",
)
async def create_prompt_injection_pattern(
    request: PromptInjectionPatternCreate,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    pattern_key = uuid.uuid4()
    version = PromptInjectionPatternVersion(
        id=uuid.uuid4(),
        pattern_key=pattern_key,
        version=1,
        pattern_text=_normalize_pattern_or_422(request.pattern_text),
        is_active=request.is_active,
        created_by=current_admin.id,
        created_at=datetime.now(timezone.utc),
    )
    session.add(version)
    await session.flush()
    await SuperAdminRepository(session).create_audit_log(
        AuditLog(
            id=uuid.uuid4(),
            actor_user_id=current_admin.id,
            action_type="PROMPT_INJECTION_PATTERN_CREATED",
            target_entity="prompt_injection_pattern_versions",
            target_id=pattern_key,
            payload_diff={
                "version": version.version,
                "pattern_text": version.pattern_text,
                "is_active": version.is_active,
            },
        )
    )
    return APIResponse(
        success=True,
        message="Prompt-injection pattern created",
        data=PromptInjectionPatternVersionResponse.model_validate(version),
    )


@router.patch(
    "/prompt-injection-patterns/{pattern_key}",
    response_model=APIResponse[PromptInjectionPatternVersionResponse],
    summary="Create a new managed pattern revision or change its active state",
)
async def update_prompt_injection_pattern(
    pattern_key: uuid.UUID,
    request: PromptInjectionPatternUpdate,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    if request.pattern_text is None and request.is_active is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Provide pattern_text and/or is_active.",
        )

    result = await session.execute(
        select(PromptInjectionPatternVersion)
        .where(PromptInjectionPatternVersion.pattern_key == pattern_key)
        .order_by(PromptInjectionPatternVersion.version.desc())
        .limit(1)
    )
    previous = result.scalar_one_or_none()
    if previous is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Prompt-injection pattern not found.",
        )

    pattern_text = (
        _normalize_pattern_or_422(request.pattern_text)
        if request.pattern_text is not None
        else previous.pattern_text
    )
    is_active = (
        request.is_active if request.is_active is not None else previous.is_active
    )
    if pattern_text == previous.pattern_text and is_active == previous.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The requested pattern revision contains no changes.",
        )

    revision = PromptInjectionPatternVersion(
        id=uuid.uuid4(),
        pattern_key=pattern_key,
        version=previous.version + 1,
        pattern_text=pattern_text,
        is_active=is_active,
        created_by=current_admin.id,
        created_at=datetime.now(timezone.utc),
    )
    session.add(revision)
    await session.flush()
    await SuperAdminRepository(session).create_audit_log(
        AuditLog(
            id=uuid.uuid4(),
            actor_user_id=current_admin.id,
            action_type="PROMPT_INJECTION_PATTERN_VERSIONED",
            target_entity="prompt_injection_pattern_versions",
            target_id=pattern_key,
            payload_diff={
                "previous_version": previous.version,
                "version": revision.version,
                "previous_pattern_text": previous.pattern_text,
                "pattern_text": revision.pattern_text,
                "previous_is_active": previous.is_active,
                "is_active": revision.is_active,
            },
        )
    )
    return APIResponse(
        success=True,
        message="Prompt-injection pattern revision created",
        data=PromptInjectionPatternVersionResponse.model_validate(revision),
    )


# ==============================================================================
# 1. PLATFORM OVERVIEW & DASHBOARD AGGREGATION
# ==============================================================================

@router.get(
    "/dashboard",
    response_model=APIResponse[DashboardOverviewResponse],
    summary="Get aggregated platform-wide dashboard overview",
)
async def get_dashboard_overview(
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Retrieves all 10 platform metrics, recent college registrations, and audit logs."""
    repo = SuperAdminRepository(session)
    metrics_data = await repo.get_dashboard_metrics()
    try:
        bucket_usage = await asyncio.to_thread(document_storage_service.get_bucket_usage)
    except Exception as exc:
        logger.warning("Supabase Storage usage probe failed: %s", str(exc))
        bucket_usage = None

    supabase_storage_mb = (
        round(bucket_usage["storage_bytes"] / (1024 * 1024), 4)
        if bucket_usage and bucket_usage["storage_bytes"] is not None
        else None
    )
    vector_storage_mb = metrics_data.get("vector_storage_mb")
    metrics_data["supabase_storage_mb"] = supabase_storage_mb
    metrics_data["supabase_object_count"] = bucket_usage["object_count"] if bucket_usage else None
    metrics_data["storage_used_mb"] = (
        round(supabase_storage_mb + vector_storage_mb, 4)
        if supabase_storage_mb is not None and vector_storage_mb is not None
        else None
    )
    recent_colleges = await repo.list_recent_colleges(limit=5)
    audit_logs = await repo.list_audit_logs(limit=5)

    stats = DashboardStats(**metrics_data)
    recent_items = [RecentCollegeItem.model_validate(c) for c in recent_colleges]
    audit_items = [AuditLogResponse.model_validate(a) for a in audit_logs]

    return APIResponse(
        success=True,
        message="Dashboard overview loaded successfully",
        data=DashboardOverviewResponse(
            stats=stats,
            recent_colleges=recent_items,
            recent_audit_logs=audit_items,
            system_status="HEALTHY",
        ),
    )


# ==============================================================================
# 2. COLLEGE REGISTRATIONS & ONBOARDING APPROVALS (PHASE 6)
# ==============================================================================

@router.get(
    "/registrations",
    response_model=APIResponse[List[Phase6RegistrationResponse]],
    summary="List college onboarding applications with status filtering",
)
async def list_pending_registrations(
    status_filter: str = Query("ALL", description="ALL, PENDING, UNDER_REVIEW, APPROVED, REJECTED, ADDITIONAL_INFORMATION_REQUIRED"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Returns college registrations across any of the 5 Phase 6 review lifecycle stages."""
    reg_repo = RegistrationRepository(session)
    registrations = await reg_repo.list_registrations(status=status_filter, limit=limit, offset=offset)
    
    # If no registrations found in dedicated table, fallback to legacy colleges list for backward compatibility
    if not registrations and status_filter in ("ALL", "PENDING", "APPROVED", "REJECTED"):
        legacy_repo = SuperAdminRepository(session)
        legacy_colleges = await legacy_repo.list_registrations(status=status_filter)
        converted = [
            Phase6RegistrationResponse(
                id=c.id,
                college_id=c.id if c.status == "APPROVED" else None,
                college_name=c.name,
                slug=c.slug,
                official_domain=c.official_domain,
                contact_email=c.contact_email,
                contact_phone=c.contact_phone,
                contact_person_name="Designated Registrar",
                contact_person_email=c.contact_email,
                status=c.status,
                tracking_code=f"APP-{c.slug.upper()[:6]}-{str(c.id)[:4].upper()}",
                created_at=c.created_at,
                updated_at=c.updated_at,
            )
            for c in legacy_colleges
        ]
        return APIResponse(
            success=True,
            message=f"Found {len(converted)} registrations with status {status_filter}",
            data=converted,
        )

    return APIResponse(
        success=True,
        message=f"Found {len(registrations)} registrations with status {status_filter}",
        data=[Phase6RegistrationResponse.model_validate(r) for r in registrations],
    )


@router.get(
    "/registrations/{registration_id}",
    response_model=APIResponse[CollegeRegistrationDetailResponse],
    summary="Get full registration details, applicant documents, and review history",
)
async def get_registration_details(
    registration_id: uuid.UUID,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Retrieves full registration information and audit trail of previous reviewer actions."""
    reg_repo = RegistrationRepository(session)
    reg = await reg_repo.get_by_id(registration_id)
    if not reg:
        # Check legacy college
        college_repo = CollegeRepository(session)
        col = await college_repo.get_by_id(registration_id)
        if not col:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Registration application not found.")
        data = CollegeRegistrationDetailResponse(
            id=col.id,
            college_id=col.id,
            college_name=col.name,
            slug=col.slug,
            official_domain=col.official_domain,
            contact_email=col.contact_email,
            contact_phone=col.contact_phone,
            contact_person_name="Designated Registrar",
            contact_person_email=col.contact_email,
            status=col.status,
            tracking_code=f"APP-{col.slug.upper()[:6]}-{str(col.id)[:4].upper()}",
            created_at=col.created_at,
            updated_at=col.updated_at,
        )
        return APIResponse(success=True, message="Registration details retrieved", data=data)

    reviews = await reg_repo.list_reviews_for_registration(reg.id)
    data = CollegeRegistrationDetailResponse.model_validate(reg)
    data.review_history = [RegistrationReviewHistoryItem.model_validate(r) for r in reviews]

    return APIResponse(
        success=True,
        message="Registration details retrieved",
        data=data,
    )


@router.post(
    "/registrations/{registration_id}/approve",
    response_model=APIResponse[Phase6RegistrationResponse],
    summary="Approve college registration and provision institutional tenant",
)
async def approve_college_registration(
    registration_id: uuid.UUID,
    req: RegistrationReviewDecisionRequest = RegistrationReviewDecisionRequest(action="APPROVE"),
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Transactionally approves registration: activates College, links UUID, provisions admin, and starts onboarding."""
    reg_repo = RegistrationRepository(session)
    reg, college = await reg_repo.approve_registration_transactional(
        registration_id=registration_id,
        reviewer_admin_id=current_admin.id,
        comments=req.comments,
    )

    if not reg:
        # Fallback to legacy approval if id belongs to legacy college
        super_repo = SuperAdminRepository(session)
        legacy_col = await super_repo.approve_college(registration_id)
        if not legacy_col:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Registration not found.")
        await reg_repo.provision_onboarding_progress(
            legacy_col.id,
            is_approved=True,
            admin_assigned=True,
        )
        return APIResponse(
            success=True,
            message=f"College '{legacy_col.name}' has been successfully approved",
            data=Phase6RegistrationResponse(
                id=legacy_col.id,
                college_id=legacy_col.id,
                college_name=legacy_col.name,
                slug=legacy_col.slug,
                official_domain=legacy_col.official_domain,
                contact_email=legacy_col.contact_email,
                contact_person_name="Administrator",
                contact_person_email=legacy_col.contact_email,
                status="APPROVED",
                tracking_code=f"APP-{legacy_col.slug.upper()[:6]}",
                created_at=legacy_col.created_at,
                updated_at=legacy_col.updated_at,
            ),
        )

    return APIResponse(
        success=True,
        message=f"College '{reg.college_name}' has been successfully approved and institutional tenant is active.",
        data=Phase6RegistrationResponse.model_validate(reg),
    )


@router.post(
    "/registrations/{registration_id}/reject",
    response_model=APIResponse[Phase6RegistrationResponse],
    summary="Reject or revoke college onboarding application",
)
async def reject_college_registration(
    registration_id: uuid.UUID,
    req: RegistrationReviewDecisionRequest = RegistrationReviewDecisionRequest(action="REJECT"),
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Rejects a college onboarding application with mandatory justification recorded in compliance audit."""
    reg_repo = RegistrationRepository(session)
    reg = await reg_repo.reject_registration(
        registration_id=registration_id,
        reviewer_admin_id=current_admin.id,
        reason=req.comments,
    )

    if not reg:
        # Legacy fallback
        super_repo = SuperAdminRepository(session)
        legacy_col = await super_repo.reject_college(registration_id)
        if not legacy_col:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Registration not found.")
        return APIResponse(
            success=True,
            message=f"College '{legacy_col.name}' onboarding rejected",
            data=Phase6RegistrationResponse(
                id=legacy_col.id,
                college_id=legacy_col.id,
                college_name=legacy_col.name,
                slug=legacy_col.slug,
                official_domain=legacy_col.official_domain,
                contact_email=legacy_col.contact_email,
                contact_person_name="Administrator",
                contact_person_email=legacy_col.contact_email,
                status="REJECTED",
                tracking_code=f"APP-{legacy_col.slug.upper()[:6]}",
                created_at=legacy_col.created_at,
                updated_at=legacy_col.updated_at,
            ),
        )

    return APIResponse(
        success=True,
        message=f"Application for '{reg.college_name}' has been rejected.",
        data=Phase6RegistrationResponse.model_validate(reg),
    )


@router.post(
    "/registrations/{registration_id}/request-information",
    response_model=APIResponse[Phase6RegistrationResponse],
    summary="Request additional compliance or accreditation information from applicant",
)
async def request_additional_information(
    registration_id: uuid.UUID,
    req: RegistrationReviewDecisionRequest,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Transitions registration to ADDITIONAL_INFORMATION_REQUIRED and sends compliance query to applicant."""
    prompt = req.additional_info_prompt or req.comments
    if not prompt or len(prompt.strip()) < 5:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please provide a clear description of the additional information required.",
        )

    reg_repo = RegistrationRepository(session)
    reg = await reg_repo.request_additional_information(
        registration_id=registration_id,
        reviewer_admin_id=current_admin.id,
        prompt=prompt.strip(),
        comments=req.comments,
    )

    if not reg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Registration application not found.")

    return APIResponse(
        success=True,
        message="Additional information has been requested from the applicant.",
        data=Phase6RegistrationResponse.model_validate(reg),
    )


# ==============================================================================
# 3. COLLEGE ADMINISTRATOR MANAGEMENT & INVITATIONS
# ==============================================================================

@router.get(
    "/admins",
    response_model=APIResponse[List[CollegeAdminItem]],
    summary="List all College Administrators across institutions",
)
async def list_college_admins(
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Lists users assigned as college administrators with institutional mappings."""
    repo = SuperAdminRepository(session)
    admins = await repo.list_college_admins()
    return APIResponse(
        success=True,
        message=f"Retrieved {len(admins)} college administrators",
        data=[CollegeAdminItem(**a) for a in admins],
    )


@router.post(
    "/admins/assign",
    response_model=APIResponse[Dict[str, Any]],
    summary="Assign an existing user as an administrator for a college",
)
async def assign_college_admin(
    req: AssignCollegeAdminRequest,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Grants a user administrator privileges for a specific college tenant."""
    repo = SuperAdminRepository(session)
    membership = await repo.assign_college_admin(
        user_id=req.user_id,
        college_id=req.college_id,
        role_in_college=req.role_in_college,
        is_primary=req.is_primary,
    )

    # Write audit log
    await repo.create_audit_log(
        AuditLog(
            id=uuid.uuid4(),
            college_id=req.college_id,
            actor_user_id=current_admin.id,
            action_type="COLLEGE_ADMIN_ASSIGNED",
            target_entity="college_memberships",
            target_id=membership.id,
            payload_diff={"user_id": str(req.user_id), "role": req.role_in_college},
        )
    )

    return APIResponse(
        success=True,
        message="College administrator assigned successfully",
        data={"membership_id": str(membership.id), "user_id": str(req.user_id), "college_id": str(req.college_id)},
    )


@router.post(
    "/colleges/{college_id}/admins/invite",
    response_model=APIResponse[CollegeAdminInvitationResponse],
    summary="Invite a new College Administrator via email invitation token",
)
async def invite_college_admin(
    college_id: uuid.UUID,
    req: CollegeAdminInviteRequest,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Generates a secure, 7-day token invitation and dispatches invitation notification."""
    college_repo = CollegeRepository(session)
    col = await college_repo.get_by_id(college_id)
    if not col:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target college institution not found.")

    reg_repo = RegistrationRepository(session)
    invite = await reg_repo.create_invitation(
        college_id=college_id,
        invited_by_user_id=current_admin.id,
        email=req.email,
        full_name=req.full_name,
        role_in_college=req.role_in_college,
    )

    res_data = CollegeAdminInvitationResponse.model_validate(invite)
    res_data.college_name = col.name

    return APIResponse(
        success=True,
        message=f"Invitation created for {req.email}. Check notification logs for delivery status.",
        data=res_data,
    )


@router.get(
    "/colleges/{college_id}/admins",
    response_model=APIResponse[Dict[str, Any]],
    summary="List assigned administrators and pending invitations for a college",
)
async def get_college_admins_and_invitations(
    college_id: uuid.UUID,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Retrieves both active administrator memberships and outstanding invitations."""
    repo = SuperAdminRepository(session)
    reg_repo = RegistrationRepository(session)
    college_repo = CollegeRepository(session)

    col = await college_repo.get_by_id(college_id)
    college_name = col.name if col else None

    assigned = await repo.list_college_admins(college_id=college_id)
    invitations = await reg_repo.list_invitations(college_id=college_id)

    serialized_invitations = []
    for i in invitations:
        inv_data = CollegeAdminInvitationResponse.model_validate(i)
        if not inv_data.college_name and college_name:
            inv_data.college_name = college_name
        serialized_invitations.append(inv_data)

    return APIResponse(
        success=True,
        message="Retrieved college administrators and invitations",
        data={
            "assigned_admins": [CollegeAdminItem(**a) for a in assigned],
            "pending_invitations": serialized_invitations,
        },
    )


@router.delete(
    "/colleges/{college_id}/invitations/{invitation_id}",
    response_model=APIResponse[bool],
    summary="Revoke an outstanding college administrator invitation",
)
async def revoke_college_admin_invitation(
    college_id: uuid.UUID,
    invitation_id: uuid.UUID,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Revokes a pending administrator invitation token."""
    reg_repo = RegistrationRepository(session)
    revoked = await reg_repo.revoke_invitation(invitation_id)
    if not revoked:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found or not in pending state.")

    return APIResponse(
        success=True,
        message="Invitation has been revoked",
        data=True,
    )


@router.post(
    "/colleges/{college_id}/invitations/{invitation_id}/resend",
    response_model=APIResponse[CollegeAdminInvitationResponse],
    summary="Resend an administrator invitation with renewed 7-day expiration",
)
async def resend_college_admin_invitation(
    college_id: uuid.UUID,
    invitation_id: uuid.UUID,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Renews expiration window and retransmits invitation email."""
    reg_repo = RegistrationRepository(session)
    invite = await reg_repo.resend_invitation(invitation_id)
    if not invite:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found or cannot be resent.")

    return APIResponse(
        success=True,
        message=f"Invitation token rotated for {invite.email}. Check notification logs for delivery status.",
        data=CollegeAdminInvitationResponse.model_validate(invite),
    )


@router.get(
    "/notifications",
    response_model=APIResponse[List[NotificationLogResponse]],
    summary="Audit log of all platform notifications and email deliveries",
)
async def list_notification_logs(
    limit: int = Query(50, ge=1, le=100),
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Compliance audit stream of all onboarding dispatch events."""
    stmt = select(NotificationLog).order_by(desc(NotificationLog.created_at)).limit(limit)
    res = await session.execute(stmt)
    logs = res.scalars().all()
    return APIResponse(
        success=True,
        message=f"Retrieved {len(logs)} notification dispatch logs",
        data=[NotificationLogResponse.model_validate(log) for log in logs],
    )



# ==============================================================================
# 4. STUDENT SUPPORT TICKETS DIRECTORY
# ==============================================================================

@router.get(
    "/support-tickets",
    response_model=APIResponse[List[SupportTicketSuperAdminResponse]],
    summary="List all escalated student support tickets",
)
async def list_support_tickets(
    status_filter: Optional[str] = Query(None, description="OPEN, IN_PROGRESS, RESOLVED, CLOSED"),
    college_id: Optional[uuid.UUID] = Query(None, description="Filter by specific college"),
    limit: int = 50,
    offset: int = 0,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Lists student tickets escalated to college administrators across all institutions."""
    repo = SuperAdminRepository(session)
    tickets = await repo.list_support_tickets(
        status=status_filter,
        college_id=college_id,
        limit=limit,
        offset=offset,
    )
    return APIResponse(
        success=True,
        message=f"Retrieved {len(tickets)} support tickets",
        data=[SupportTicketSuperAdminResponse(**t) for t in tickets],
    )


@router.patch(
    "/support-tickets/{ticket_id}",
    response_model=APIResponse[Dict[str, Any]],
    summary="Update support ticket status",
)
async def update_support_ticket(
    ticket_id: uuid.UUID,
    req: SupportTicketStatusUpdate,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Updates the status of an escalated student ticket."""
    repo = SuperAdminRepository(session)
    ticket = await repo.update_support_ticket_status(ticket_id, req.status)
    if not ticket:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Support ticket not found.")

    return APIResponse(
        success=True,
        message=f"Ticket status updated to {req.status}",
        data={"id": str(ticket.id), "status": ticket.status},
    )


# ==============================================================================
# 5. AI PROVIDER CONFIGURATION & TELEMETRY
# ==============================================================================

@router.get(
    "/ai-providers",
    response_model=APIResponse[List[AIProviderConfigResponse]],
    summary="List all configured AI providers",
)
async def list_ai_providers(
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Retrieves all primary and fallback AI provider configurations."""
    repo = SuperAdminRepository(session)
    configs = await repo.list_ai_configs()
    return APIResponse(
        success=True,
        message=f"Retrieved {len(configs)} AI provider configurations",
        data=[AIProviderConfigResponse.model_validate(c) for c in configs],
    )


@router.post(
    "/ai-providers",
    response_model=APIResponse[AIProviderConfigResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Register a new AI model provider",
)
async def create_ai_provider(
    req: AIProviderConfigCreate,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Adds a new AI provider runtime configuration."""
    repo = SuperAdminRepository(session)
    config = AIProviderConfig(
        id=uuid.uuid4(),
        provider_name=req.provider_name.lower().strip(),
        model_name=req.model_name.strip(),
        is_primary=req.is_primary,
        is_active=req.is_active,
        timeout_seconds=req.timeout_seconds,
        max_retries=req.max_retries,
        temperature=req.temperature,
    )
    created = await repo.create_ai_config(config)

    # Log audit event
    await repo.create_audit_log(
        AuditLog(
            id=uuid.uuid4(),
            actor_user_id=current_admin.id,
            action_type="AI_PROVIDER_CREATED",
            target_entity="ai_provider_configs",
            target_id=created.id,
            payload_diff={"provider": created.provider_name, "model": created.model_name},
        )
    )

    return APIResponse(
        success=True,
        message="AI provider registered successfully",
        data=AIProviderConfigResponse.model_validate(created),
    )


@router.patch(
    "/ai-providers/{config_id}",
    response_model=APIResponse[AIProviderConfigResponse],
    summary="Update AI provider configuration",
)
async def update_ai_provider(
    config_id: uuid.UUID,
    req: AIProviderConfigUpdate,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Updates runtime parameters or toggles primary status of an AI provider."""
    repo = SuperAdminRepository(session)
    config = await repo.get_ai_config(config_id)
    if not config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="AI provider configuration not found.")

    if req.is_primary is not None:
        config.is_primary = req.is_primary
    if req.is_active is not None:
        config.is_active = req.is_active
    if req.timeout_seconds is not None:
        config.timeout_seconds = req.timeout_seconds
    if req.max_retries is not None:
        config.max_retries = req.max_retries
    if req.temperature is not None:
        config.temperature = req.temperature

    updated = await repo.update_ai_config(config)

    # Log audit event
    await repo.create_audit_log(
        AuditLog(
            id=uuid.uuid4(),
            actor_user_id=current_admin.id,
            action_type="AI_PROVIDER_UPDATED",
            target_entity="ai_provider_configs",
            target_id=updated.id,
            payload_diff={"is_primary": updated.is_primary, "is_active": updated.is_active},
        )
    )

    return APIResponse(
        success=True,
        message="AI provider configuration updated",
        data=AIProviderConfigResponse.model_validate(updated),
    )


@router.post(
    "/ai-providers/{config_id}/test",
    response_model=APIResponse[AIProviderTestResponse],
    summary="Test connectivity to an AI provider",
)
async def test_ai_provider_connectivity(
    config_id: uuid.UUID,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Runs one bounded provider-specific generation probe without exposing credentials."""
    repo = SuperAdminRepository(session)
    config = await repo.get_ai_config(config_id)
    if not config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="AI provider configuration not found.")
    provider = config.provider_name.strip().lower()
    model = config.model_name.strip()
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,150}", model):
        raise HTTPException(status_code=422, detail="Configured provider model identifier is invalid.")

    attempts = {
        "gemini": (settings.GEMINI_API_KEY, ai_provider_service._attempt_gemini),
        "openai": (settings.OPENAI_API_KEY or settings.SECONDARY_AI_API_KEY, ai_provider_service._attempt_openai),
        "xkiro": (settings.XKIRO_API_KEY, ai_provider_service._attempt_xkiro),
    }
    configured = attempts.get(provider)
    timeout_seconds = max(1, min(int(config.timeout_seconds or 1), int(settings.AI_TIMEOUT_SECONDS), 30))
    retries = max(0, min(int(config.max_retries or 0), 2))
    start = time.monotonic()
    started_at = datetime.now(timezone.utc)
    result = None
    failure_kind = ""
    if not configured:
        failure_kind = "UNSUPPORTED_PROVIDER"
    elif not configured[0] or "placeholder" in configured[0].lower():
        failure_kind = "CREDENTIALS_UNAVAILABLE"
    else:
        for attempt_number in range(retries + 1):
            try:
                result = await asyncio.wait_for(
                    configured[1](
                        "Reply with the single word OK.",
                        "This is a connectivity probe. Do not provide other content.",
                        [],
                        model,
                    ),
                    timeout=timeout_seconds,
                )
                if not result.get("text", "").strip():
                    failure_kind = "EMPTY_RESPONSE"
                    result = None
                else:
                    break
            except _PermanentFailure:
                failure_kind = "PROVIDER_REJECTED_REQUEST"
                break
            except asyncio.TimeoutError:
                failure_kind = "TIMEOUT"
            except Exception as exc:
                failure_kind = type(exc).__name__[:80]
            if attempt_number < retries:
                await asyncio.sleep(min(0.2 * (attempt_number + 1), 0.5))

    succeeded = result is not None
    latency_ms = int((time.monotonic() - start) * 1000)
    provider_event = AIProviderEvent(
        id=uuid.uuid4(),
        config_id=config.id,
        event_type="PROVIDER_PROBE_SUCCESS" if succeeded else "PROVIDER_PROBE_FAILED",
        latency_ms=latency_ms,
        prompt_tokens=int(result.get("prompt_tokens", 0)) if result else 0,
        completion_tokens=int(result.get("completion_tokens", 0)) if result else 0,
        error_message=None if succeeded else failure_kind,
    )
    session.add(provider_event)

    return APIResponse(
        success=succeeded,
        message=(f"{provider} provider responded successfully." if succeeded else
                 f"{provider} provider probe did not succeed ({failure_kind or 'UNAVAILABLE'})."),
        data=AIProviderTestResponse(
            provider_name=provider,
            model_name=model,
            status="SUCCESS" if succeeded else ("UNAVAILABLE" if failure_kind in {"CREDENTIALS_UNAVAILABLE", "UNSUPPORTED_PROVIDER"} else "FAILED"),
            latency_ms=latency_ms,
            message=("The configured model returned a response." if succeeded else
                     "No provider secret or raw provider response is included in this diagnostic."),
            timestamp=started_at,
        ),
    )


# ==============================================================================
# 6. USAGE ANALYTICS & TOKEN TELEMETRY
# ==============================================================================

@router.get(
    "/analytics",
    response_model=APIResponse[UsageAnalyticsResponse],
    summary="Platform-wide AI usage and token consumption",
)
async def get_usage_analytics(
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Returns platform-wide token counts, query volumes, cost estimates, and tenant breakdown."""
    repo = SuperAdminRepository(session)
    analytics_row = await repo.get_token_analytics()

    total_queries = (await session.execute(
        select(func.count(ChatMessage.id)).where(func.lower(ChatMessage.sender_role) == "user")
    )).scalar() or 0
    prompt_tokens = analytics_row.prompt_tokens if analytics_row else 0
    completion_tokens = analytics_row.completion_tokens if analytics_row else 0
    total_tokens = prompt_tokens + completion_tokens
    top_rows = (await session.execute(
        select(College.name, func.count(ChatMessage.id).label("queries"))
        .join(ChatSession, ChatSession.college_id == College.id)
        .join(ChatMessage, ChatMessage.session_id == ChatSession.id)
        .where(func.lower(ChatMessage.sender_role) == "user")
        .group_by(College.name).order_by(desc("queries")).limit(5)
    )).all()
    total_top_queries = sum(int(row.queries or 0) for row in top_rows)
    top_colleges = [{
        "name": row.name, "queries": int(row.queries or 0),
        "percent": round((int(row.queries or 0) / total_top_queries) * 100, 1) if total_top_queries else 0.0,
    } for row in top_rows]

    return APIResponse(
        success=True,
        message="Platform analytics retrieved",
        data=UsageAnalyticsResponse(
            total_queries=total_queries,
            total_tokens=total_tokens,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            average_latency_ms=float(analytics_row.avg_latency) if analytics_row else 0.0,
            fallback_rate_percent=round((analytics_row.fallback_events / analytics_row.total_queries) * 100, 2)
            if analytics_row and analytics_row.total_queries else 0.0,
            estimated_cost_usd=None,
            top_colleges=top_colleges,
        ),
    )


# ==============================================================================
# 7. IMMUTABLE SECURITY AUDIT STREAM
# ==============================================================================

@router.get(
    "/audit-logs",
    response_model=APIResponse[List[AuditLogResponse]],
    summary="Platform compliance security audit stream",
)
async def get_audit_logs(
    college_id: Optional[uuid.UUID] = Query(None),
    action_type: Optional[str] = Query(None),
    limit: int = 50,
    offset: int = 0,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Queries security audit logs across all colleges and administrative actors."""
    repo = SuperAdminRepository(session)
    logs = await repo.list_audit_logs(college_id=college_id, action_type=action_type, limit=limit, offset=offset)

    return APIResponse(
        success=True,
        message=f"Retrieved {len(logs)} audit records",
        data=[AuditLogResponse.model_validate(l) for l in logs],
    )


# ==============================================================================
# 8. CROSS-TENANT INGESTION & JOB MONITOR
# ==============================================================================

@router.get(
    "/jobs",
    response_model=APIResponse[List[JobOverviewResponse]],
    summary="Monitor background crawler and document parsing jobs",
)
async def list_background_jobs(
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Returns real-time status of Celery background jobs across all tenants."""
    jobs: List[JobOverviewResponse] = []

    # 1. Fetch crawler jobs
    crawl_query = select(CrawlJob, College.name.label("college_name"), WebsiteSource.base_url).join(
        College, CrawlJob.college_id == College.id
    ).join(WebsiteSource, CrawlJob.source_id == WebsiteSource.id).order_by(desc(CrawlJob.created_at)).limit(20)

    crawl_res = await session.execute(crawl_query)
    for job, c_name, b_url in crawl_res.all():
        jobs.append(
            JobOverviewResponse(
                id=job.id,
                college_id=job.college_id,
                college_name=c_name,
                job_type="CRAWLER",
                target_name=b_url,
                status=job.status,
                progress_percent=100 if job.status == "COMPLETED" else 45,
                error_message=job.failure_reason,
                created_at=job.created_at,
            )
        )

    # 2. Fetch document processing jobs
    doc_query = select(Document, College.name.label("college_name")).join(
        College, Document.college_id == College.id
    ).order_by(desc(Document.created_at)).limit(20)

    doc_res = await session.execute(doc_query)
    for doc, c_name in doc_res.all():
        jobs.append(
            JobOverviewResponse(
                id=doc.id,
                college_id=doc.college_id,
                college_name=c_name,
                job_type="DOCUMENT_PROCESSING",
                target_name=doc.original_filename,
                status=doc.processing_status,
                progress_percent=100 if doc.processing_status == "COMPLETED" else 60,
                error_message=None,
                created_at=doc.created_at,
            )
        )

    return APIResponse(
        success=True,
        message=f"Retrieved {len(jobs)} background ingestion jobs",
        data=jobs,
    )


# ==============================================================================
# 9. PLATFORM HEALTH MONITORING
# ==============================================================================

@router.get(
    "/health-metrics",
    response_model=APIResponse[PlatformHealthResponse],
    summary="Real-time infrastructure health probe",
)
async def get_health_metrics(
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Probes PostgreSQL pool, Redis message broker, and Supabase Storage health."""
    db_ok = False
    db_latency_ms = None
    try:
        db_started = time.perf_counter()
        res = await session.execute(text("SELECT 1"))
        db_ok = res.scalar() == 1
        db_latency_ms = round((time.perf_counter() - db_started) * 1000, 2)
    except Exception:
        db_ok = False

    storage_usage = None
    storage_ok = False
    if document_storage_service.is_supabase_configured:
        try:
            storage_ok = await asyncio.to_thread(document_storage_service.check_health)
            storage_usage = await asyncio.to_thread(document_storage_service.get_bucket_usage)
        except Exception as exc:
            logger.warning("Supabase Storage health/usage probe failed: %s", str(exc))

    vector_metrics = None
    if db_ok:
        try:
            result = await session.execute(text("""
                SELECT
                    (SELECT extversion FROM pg_extension WHERE extname = 'vector') AS pgvector_version,
                    count(*) FILTER (WHERE embedding IS NOT NULL) AS vector_count,
                    coalesce(sum(pg_column_size(embedding)) FILTER (WHERE embedding IS NOT NULL), 0) AS vector_bytes,
                    (
                        SELECT count(*) FILTER (WHERE c.relrowsecurity)
                        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'public' AND c.relkind = 'r'
                    ) AS rls_enabled_tables,
                    (
                        SELECT count(*) FILTER (WHERE c.relforcerowsecurity)
                        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'public' AND c.relkind = 'r'
                    ) AS rls_forced_tables,
                    (
                        SELECT count(*)
                        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'public' AND c.relkind = 'r'
                    ) AS public_table_count,
                    (
                        SELECT coalesce(sum(pg_relation_size(indexrelid)), 0)
                        FROM pg_index
                        WHERE indrelid = 'knowledge_chunks'::regclass
                          AND pg_get_indexdef(indexrelid) ILIKE '%embedding%'
                    ) AS index_bytes
                FROM knowledge_chunks
            """))
            vector_metrics = result.mappings().one()
        except Exception as exc:
            logger.warning("pgvector usage probe failed: %s", str(exc))

    celery_health = await asyncio.to_thread(get_celery_health)
    try:
        gemini_health = await get_persisted_gemini_health(session, settings.gemini_model_list)
        observed_models = [item for item in gemini_health if item.get("status") != "UNKNOWN"]
        gemini_observed_status = (
            "NOT VERIFIED" if not observed_models
            else "DEGRADED" if any(item.get("status") != "HEALTHY" for item in observed_models)
            else "HEALTHY"
        )
    except Exception as exc:
        logger.warning("Could not read observed Gemini health: %s", str(exc))
        gemini_health = []
        gemini_observed_status = "NOT VERIFIED"
    smtp_configured = bool(settings.SMTP_HOST and settings.SMTP_FROM_EMAIL)
    vector_bytes = vector_metrics["vector_bytes"] if vector_metrics else None
    vector_index_bytes = vector_metrics["index_bytes"] if vector_metrics else None

    return APIResponse(
        success=True,
        message="System telemetry active",
        data=PlatformHealthResponse(
            status=(
                "HEALTHY"
                if db_ok
                and storage_ok
                and celery_health["redis"] == "CONNECTED"
                and celery_health["worker_status"] in {"CONNECTED", "PROCESSING", "DISABLED"}
                and celery_health["beat_status"] == "CONNECTED"
                else "DEGRADED"
            ),
            database={
                "status": "CONNECTED" if db_ok else "DISCONNECTED",
                "latency_ms": db_latency_ms,
                "rls_enabled_tables": int(vector_metrics["rls_enabled_tables"]) if vector_metrics else None,
                "rls_forced_tables": int(vector_metrics["rls_forced_tables"]) if vector_metrics else None,
                "public_table_count": int(vector_metrics["public_table_count"]) if vector_metrics else None,
                "engine": "PostgreSQL 15+",
                "pgvector": "ENABLED" if vector_metrics and vector_metrics["pgvector_version"] else "UNAVAILABLE",
                "pgvector_version": vector_metrics["pgvector_version"] if vector_metrics else None,
                "vector_count": int(vector_metrics["vector_count"]) if vector_metrics else None,
                "status": "CONNECTED" if db_ok else "DISCONNECTED",
                "vector_storage_mb": round(int(vector_bytes) / (1024 * 1024), 4) if vector_bytes is not None else None,
                "vector_index_storage_mb": round(int(vector_index_bytes) / (1024 * 1024), 4) if vector_index_bytes is not None else None,
            },
            redis_broker={"status": celery_health["redis"]},
            supabase_storage={
                "status": "CONNECTED" if storage_ok else ("NOT CONFIGURED" if not document_storage_service.is_supabase_configured else "DISCONNECTED"),
                "bucket": settings.SUPABASE_STORAGE_BUCKET_DOCS,
                "object_count": storage_usage["object_count"] if storage_usage else None,
                "storage_used_mb": (
                    round(storage_usage["storage_bytes"] / (1024 * 1024), 4)
                    if storage_usage and storage_usage["storage_bytes"] is not None
                    else None
                ),
            },
            celery_workers={
                "status": celery_health["worker_status"],
                "workers_online": celery_health["workers_online"],
                "active_tasks": celery_health["active_tasks"],
                "beat_status": celery_health["beat_status"],
            },
            smtp={"status": "NOT CONFIGURED" if not smtp_configured else "NOT VERIFIED"},
            ocr={
                "status": "NOT VERIFIED" if ocr_engine.is_available else "NOT CONFIGURED",
                "executable_found": ocr_engine.is_available,
            },
            gemini={
                "status": "NOT CONFIGURED" if not settings.GEMINI_API_KEY or settings.GEMINI_API_KEY.startswith("placeholder") else "NOT VERIFIED",
                "configured": bool(settings.GEMINI_API_KEY and not settings.GEMINI_API_KEY.startswith("placeholder")),
                "observed_status": gemini_observed_status,
                "observed_models": gemini_health,
            },
            timestamp=datetime.now(timezone.utc),
        ),
    )


# ==============================================================================
# 10. SYSTEM SETTINGS
# ==============================================================================

@router.get(
    "/settings",
    response_model=APIResponse[SystemSettingsResponse],
    summary="Get global platform settings",
)
async def get_system_settings(
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Retrieves platform-wide configuration toggles."""
    result = await session.execute(
        select(SystemSetting.value).where(SystemSetting.key == "global")
    )
    values = {**_default_system_settings(), **(result.scalar_one_or_none() or {})}
    return APIResponse(
        success=True,
        message="System settings retrieved",
        data=SystemSettingsResponse(**values),
    )


@router.patch(
    "/settings",
    response_model=APIResponse[SystemSettingsResponse],
    summary="Update global platform settings",
)
async def update_system_settings(
    req: SystemSettingsUpdate,
    current_admin: User = Depends(require_super_admin),
    session: AsyncSession = Depends(get_db),
):
    """Updates global platform operational parameters."""
    if (
        req.rag_similarity_threshold is not None
        and req.rag_similarity_threshold != settings.RAG_SIMILARITY_THRESHOLD
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                "RAG similarity threshold is deployment configuration. "
                "Set RAG_SIMILARITY_THRESHOLD in the backend environment and restart the service."
            ),
        )
    repo = SuperAdminRepository(session)

    patch_values = req.model_dump(exclude_unset=True, exclude_none=True)
    if patch_values:
        statement = pg_insert(SystemSetting).values(
            key="global", value=patch_values, updated_by=current_admin.id
        )
        statement = statement.on_conflict_do_update(
            index_elements=[SystemSetting.key],
            set_={
                "value": SystemSetting.value.op("||")(statement.excluded.value),
                "updated_by": statement.excluded.updated_by,
                "updated_at": func.now(),
            },
        )
        await session.execute(statement)
    result = await session.execute(
        select(SystemSetting.value).where(SystemSetting.key == "global")
    )
    values = {**_default_system_settings(), **(result.scalar_one_or_none() or {})}
    # Log audit event
    await repo.create_audit_log(
        AuditLog(
            id=uuid.uuid4(),
            actor_user_id=current_admin.id,
            action_type="SYSTEM_SETTINGS_UPDATED",
            target_entity="system_settings",
            target_id=uuid.uuid4(),
            payload_diff=patch_values,
        )
    )

    return APIResponse(
        success=True,
        message="System settings updated successfully",
        data=SystemSettingsResponse(**values),
    )
