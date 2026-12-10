"""Colleges & Tenant Management API Router."""

import uuid
from pathlib import Path
from datetime import date, datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database.session import get_db, set_rls_context
from app.models.academic import AcademicCourse, CollegeGalleryImage
from app.models.college import College
from app.models.user import User
from app.repositories.college_repository import CollegeRepository
from app.repositories.membership_repository import MembershipRepository
from app.repositories.registration_repository import RegistrationRepository
from app.schemas.college import (
    CollegeCreateRequest,
    CollegeUpdateRequest,
    CollegeResponse,
    CollegeOnboardingRequest,
    CollegeOnboardingResponse,
)
from app.schemas.common import APIResponse
from app.dependencies.auth import get_current_user, get_optional_current_user, require_super_admin
from app.schemas.registration import PublicRegistrationStatusResponse
from app.middleware.rate_limit import rate_limit
from app.services.storage_service import document_storage_service
from app.services.tenant_service import TenantService

router = APIRouter(prefix="/colleges", tags=["Colleges & Tenants"])


class AdmissionDeadlineItem(BaseModel):
    """A college-approved upcoming admissions deadline."""

    id: uuid.UUID
    name: str
    deadline_date: date
    course_name: str
    source_document: Optional[uuid.UUID] = None
    source_page: Optional[int] = None


GENERIC_DOMAINS = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com",
    "protonmail.com", "aol.com", "mail.com", "zoho.com", "yandex.com"
}


@router.post(
    "/onboarding/register",
    response_model=APIResponse[CollegeOnboardingResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Public institutional registration submission",
    dependencies=[Depends(rate_limit(max_requests=5, window_seconds=3600))],
)
async def submit_college_onboarding(
    req: CollegeOnboardingRequest,
    session: AsyncSession = Depends(get_db),
):
    """Stores a pending application; admin access is withheld until invitation acceptance."""
    domain = req.official_domain.lower().strip().removeprefix("www.")
    if domain in GENERIC_DOMAINS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Official college domain must be an institutional domain, not a public email provider.",
        )

    reg = await RegistrationRepository(session).create_registration(
        college_name=req.name,
        slug=req.slug,
        official_domain=domain,
        official_email=req.contact_email,
        contact_person_name=req.admin_name,
        contact_person_email=req.admin_email,
        contact_phone=req.contact_phone,
        address=req.address,
        city=req.city,
        state=req.state,
        country=req.country or "India",
        accreditation_details=req.accreditation_details,
        website_url=req.website_url,
        logo_url=req.logo_url,
        initial_admin_name=req.admin_name,
        initial_admin_email=req.admin_email,
        initial_admin_designation=req.admin_designation or "College Administrator",
    )

    return APIResponse(
        success=True,
        message="Your college onboarding application has been submitted successfully and is queued for verification.",
        data=CollegeOnboardingResponse(
            success=True,
            message="Application submitted for Super Admin review",
            college_id=reg.college_id,
            college_name=reg.college_name,
            college_slug=reg.slug,
            official_domain=reg.official_domain,
            admin_email=reg.initial_admin_email,
            status=reg.status,
            tracking_code=reg.tracking_code,
            submitted_at=reg.created_at,
        ),
    )


@router.get(
    "/onboarding/status",
    response_model=APIResponse[PublicRegistrationStatusResponse],
    summary="Public registration status tracker using its private tracking code",
    dependencies=[Depends(rate_limit(max_requests=10, window_seconds=60))],
)
async def check_onboarding_status(
    query: str = Query(..., min_length=12, max_length=80, description="Private registration tracking code"),
    session: AsyncSession = Depends(get_db),
):
    """Returns the minimal registration status only to a tracking-code holder."""
    reg = await RegistrationRepository(session).get_by_tracking_code(query)
    if not reg:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No registration application found for that tracking code.",
        )
    return APIResponse(
        success=True,
        message=f"Registration status is {reg.status}",
        data=PublicRegistrationStatusResponse.model_validate(reg),
    )


@router.get(
    "",
    response_model=APIResponse[List[CollegeResponse]],
    summary="List approved colleges (Public directory)",
)
async def list_colleges(
    all_colleges: bool = Query(False, description="Set to true to see pending/suspended colleges (Super Admin only)"),
    current_user: Optional[User] = Depends(get_optional_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Returns a list of approved colleges for students to select from."""
    college_repo = CollegeRepository(session)
    only_approved = True
    college_ids = None

    if all_colleges:
        if not current_user or current_user.role != "SUPER_ADMIN":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Super Administrators can list unapproved colleges.",
            )
        only_approved = False
    elif current_user and current_user.role == "COLLEGE_ADMIN":
        membership = await MembershipRepository(session).get_by_user_id(current_user.id)
        if membership:
            college_ids = [membership.college_id]
    elif current_user and current_user.role == "STUDENT":
        memberships = await MembershipRepository(session).list_by_user_id(current_user.id)
        if memberships:
            college_ids = [membership.college_id for membership in memberships]

    colleges = await college_repo.list_colleges(
        only_approved=only_approved,
        college_ids=college_ids,
    )
    return APIResponse(
        success=True,
        message=f"Retrieved {len(colleges)} colleges",
        data=[CollegeResponse.model_validate(c) for c in colleges],
    )


@router.get(
    "/discover",
    response_model=APIResponse[dict],
    summary="Dynamic college discovery across registered institutions",
    dependencies=[Depends(rate_limit(max_requests=30, window_seconds=60))],
)
async def discover_colleges(
    q: str = Query(..., min_length=2, max_length=160, description="College name, abbreviation, domain, or partial query"),
    session: AsyncSession = Depends(get_db),
):
    """Discover colleges dynamically from the registry without auto-creating tenants."""
    ranked = await CollegeRepository(session).discover_colleges(q, limit=5)
    matches = [
        {
            "id": str(college.id),
            "name": college.name,
            "slug": college.slug,
            "official_domain": college.official_domain,
            "status": college.status,
            "is_active": college.is_active,
            "discovery_state": state,
            "score": score,
        }
        for college, score, state in ranked
    ]
    top_state = matches[0]["discovery_state"] if matches else "NOT_REGISTERED"
    clarification_needed = len(matches) > 1 and (matches[0]["score"] - matches[1]["score"] < 0.12)
    return APIResponse(
        success=True,
        message=f"Found {len(matches)} matching institution(s)",
        data={
            "query": q,
            "discovery_state": top_state,
            "clarification_needed": clarification_needed,
            "matches": matches,
        },
    )


@router.get(
    "/{college_id_or_slug}",
    response_model=APIResponse[CollegeResponse],
    summary="Get single college profile",
)
async def get_college_details(
    college_id_or_slug: str,
    session: AsyncSession = Depends(get_db),
):
    """Retrieves detailed profile information for a college by UUID or slug."""
    college_repo = CollegeRepository(session)

    try:
        college_uuid = uuid.UUID(college_id_or_slug)
        college = await college_repo.get_by_id(college_uuid)
    except ValueError:
        college = await college_repo.get_by_slug(college_id_or_slug)

    if not college:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="College not found.")

    return APIResponse(
        success=True,
        message="College profile retrieved",
        data=CollegeResponse.model_validate(college),
    )


@router.get(
    "/{college_id}/admission-deadlines",
    response_model=APIResponse[List[AdmissionDeadlineItem]],
    summary="List approved upcoming admission deadlines",
    dependencies=[Depends(rate_limit(max_requests=30, window_seconds=60))],
)
async def list_admission_deadlines(
    college_id: uuid.UUID,
    current_user: Optional[User] = Depends(get_optional_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Returns only explicitly entered deadlines from active, approved course records."""
    await set_rls_context(
        session,
        college_id=college_id,
        user_id=current_user.id if current_user else None,
        is_super_admin=bool(current_user and current_user.role == "SUPER_ADMIN"),
    )
    college = await session.scalar(
        select(College).where(
            College.id == college_id,
            College.status == "APPROVED",
            College.is_active.is_(True),
        )
    )
    if college is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="College not found.")

    today = datetime.now(timezone.utc).date()
    courses = (
        await session.execute(
            select(AcademicCourse)
            .where(
                AcademicCourse.college_id == college_id,
                AcademicCourse.active_status.is_(True),
                AcademicCourse.verification_status.in_(("APPROVED", "VERIFIED")),
                AcademicCourse.admission_deadline.is_not(None),
                AcademicCourse.admission_deadline_name.is_not(None),
                AcademicCourse.admission_deadline >= today,
            )
            .order_by(AcademicCourse.admission_deadline)
        )
    ).scalars().all()

    return APIResponse(
        success=True,
        message=f"Retrieved {len(courses)} approved admission deadlines",
        data=[
            AdmissionDeadlineItem(
                id=course.id,
                name=course.admission_deadline_name,
                deadline_date=course.admission_deadline,
                course_name=course.course_name,
                source_document=course.source_document,
                source_page=course.source_page,
            )
            for course in courses
        ],
    )


@router.post(
    "",
    response_model=APIResponse[CollegeResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Register a new college tenant",
)
async def create_college(
    req: CollegeCreateRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Creates a new college onboarding request (PENDING status unless created by Super Admin)."""
    college_repo = CollegeRepository(session)

    existing_slug = await college_repo.get_by_slug(req.slug)
    if existing_slug:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"A college with slug '{req.slug}' already exists.",
        )

    initial_status = "APPROVED" if current_user.role == "SUPER_ADMIN" else "PENDING"

    college = College(
        id=uuid.uuid4(),
        name=req.name.strip(),
        slug=req.slug.lower().strip(),
        official_domain=req.official_domain.lower().strip(),
        logo_url=req.logo_url,
        contact_email=req.contact_email.lower().strip(),
        contact_phone=req.contact_phone,
        status=initial_status,
        is_active=True,
    )

    created_college = await college_repo.create(college)
    if initial_status == "APPROVED":
        await RegistrationRepository(session).provision_onboarding_progress(
            college.id,
            is_approved=True,
            admin_assigned=False,
            step_data={
                "college_name": college.name,
                "domain": college.official_domain,
            },
        )
    return APIResponse(
        success=True,
        message="College tenant registered successfully",
        data=CollegeResponse.model_validate(created_college),
    )


@router.get(
    "/assets/{college_id}/{filename}",
    summary="Serve verified college branding and accreditation assets",
)
async def get_college_asset(
    college_id: uuid.UUID,
    filename: str,
    current_user: Optional[User] = Depends(get_optional_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Serve referenced public branding assets and protect approval documents."""
    # Prevent directory traversal attacks
    safe_filename = Path(filename).name
    if safe_filename != filename or ".." in filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid asset filename.")

    college_result = await session.execute(select(College).where(College.id == college_id))
    college = college_result.scalar_one_or_none()
    if not college:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="College not found.")

    is_approval_document = safe_filename.lower().endswith(".pdf")
    referenced_urls = (
        [college.approval_document_url]
        if is_approval_document
        else [college.logo_url, college.cover_image_url, college.favicon_url]
    )
    if not any(
        value and Path(value.split("?", 1)[0]).name == safe_filename
        for value in referenced_urls
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found.")

    if is_approval_document:
        if current_user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
        if current_user.role != "SUPER_ADMIN":
            if current_user.role != "COLLEGE_ADMIN":
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Approval document access denied.")
            await TenantService(session).validate_user_access_to_college(current_user, college_id)

    try:
        asset_bytes = await document_storage_service.get_profile_asset_bytes(
            college_id=college_id,
            filename=safe_filename,
        )
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found.")
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="College asset storage is unavailable.") from exc

    # Determine media type
    ext = Path(safe_filename).suffix.lower()
    media_types = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".svg": "image/svg+xml",
        ".ico": "image/x-icon",
        ".pdf": "application/pdf",
    }
    media_type = media_types.get(ext, "application/octet-stream")

    response_headers = {"X-Content-Type-Options": "nosniff"}
    if is_approval_document:
        response_headers["Cache-Control"] = "private, no-store"
    return Response(
        content=asset_bytes,
        media_type=media_type,
        headers=response_headers,
    )


@router.get(
    "/gallery-assets/{college_id}/{filename}",
    summary="Serve an approved public college gallery image",
)
async def get_college_gallery_asset(
    college_id: uuid.UUID,
    filename: str,
    session: AsyncSession = Depends(get_db),
):
    safe_filename = Path(filename).name
    if safe_filename != filename or ".." in filename or "\\" in filename:
        raise HTTPException(status_code=400, detail="Invalid asset filename.")

    # Publicly serve only images explicitly approved and published in this tenant.
    await set_rls_context(session, college_id=college_id)
    public_url = f"/api/v1/colleges/gallery-assets/{college_id}/{safe_filename}"
    row = await session.scalar(
        select(CollegeGalleryImage).where(
            CollegeGalleryImage.college_id == college_id,
            CollegeGalleryImage.image_url == public_url,
            CollegeGalleryImage.verification_status == "APPROVED",
            CollegeGalleryImage.is_active.is_(True),
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Published gallery image not found.")

    extension = Path(safe_filename).suffix.lower()
    media_type = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}.get(extension)
    if not media_type:
        raise HTTPException(status_code=404, detail="Published gallery image not found.")
    storage_path = f"assets/{college_id}/gallery/{safe_filename}"
    try:
        image_bytes = await document_storage_service.get_file_bytes(college_id, storage_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Published gallery image not found.") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="Gallery storage is unavailable.") from exc

    return Response(
        content=image_bytes,
        media_type=media_type,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "public, max-age=300"},
    )


@router.patch(
    "/{college_id}",
    response_model=APIResponse[CollegeResponse],
    summary="Update college institutional details (Super Admin or College Admin)",
)
async def update_college(
    college_id: uuid.UUID,
    req: CollegeUpdateRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Updates college institutional profile or operational status."""
    college_repo = CollegeRepository(session)
    college = await college_repo.get_by_id(college_id)
    if not college:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="College not found.")

    update_dict = req.model_dump(exclude_unset=True)

    # Status approval changes require SUPER_ADMIN
    if "status" in update_dict and update_dict["status"] != college.status:
        if current_user.role != "SUPER_ADMIN":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Super Administrators can modify college status.",
            )
        college.status = update_dict.pop("status")

    if "is_active" in update_dict:
        if current_user.role != "SUPER_ADMIN":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Super Administrators can modify active status.",
            )
        college.is_active = update_dict.pop("is_active")

    # Disallow tampering with immutable identifiers
    update_dict.pop("id", None)
    update_dict.pop("slug", None)

    for field, val in update_dict.items():
        if hasattr(college, field):
            setattr(college, field, val)

    updated = await college_repo.update(college)
    return APIResponse(
        success=True,
        message="College details updated",
        data=CollegeResponse.model_validate(updated),
    )

