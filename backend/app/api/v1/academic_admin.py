"""College scoped CRUD for catalogue, fees, and approved gallery assets."""
import hashlib
import csv
import io
import logging
import uuid
from datetime import date
from decimal import Decimal
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator
from PIL import Image
from sqlalchemy import func, select

from app.api.v1.college_admin import CollegeTenantContext, get_college_context
from app.models.academic import AcademicChangeHistory, AcademicCourse, AcademicFee, CollegeGalleryImage
from app.models.document import Document
from app.schemas.common import APIResponse
from app.services.storage_service import document_storage_service

router = APIRouter(prefix="/college-admin/academic", tags=["College Academic Catalogue"])
logger = logging.getLogger("college_chatbot.academic_admin")


def _detect_gallery_image(image_bytes: bytes) -> Optional[tuple[str, str]]:
    """Decode and verify an allowed image format, bounding pixel dimensions."""
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            format_info = {"PNG": ("image/png", "png"), "JPEG": ("image/jpeg", "jpg"), "WEBP": ("image/webp", "webp")}
            detected = format_info.get(image.format or "")
            if not detected or image.width * image.height > 30_000_000:
                return None
            image.verify()
            return detected
    except Exception:
        return None


class CourseInput(BaseModel):
    course_name: str = Field(min_length=1, max_length=255)
    course_code: Optional[str] = None
    course_abbreviation: Optional[str] = None
    course_category: str = "OTHER"
    branch_name: Optional[str] = None
    program_level: Optional[str] = None
    duration: Optional[str] = None
    total_semesters: Optional[int] = Field(default=None, ge=1, le=16)
    eligibility: Optional[str] = None
    admission_information: Optional[str] = None
    admission_deadline_name: Optional[str] = Field(default=None, max_length=255)
    admission_deadline: Optional[date] = None
    syllabus_information: Optional[str] = None
    source_document: Optional[uuid.UUID] = None
    source_page: Optional[int] = Field(default=None, ge=1)
    active_status: bool = False
    verification_status: Literal["PENDING", "APPROVED", "VERIFIED", "REJECTED"] = "PENDING"

    @field_validator("course_name")
    @classmethod
    def normalize_course_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Course name cannot be blank")
        return value

    @field_validator("course_category")
    @classmethod
    def normalize_course_category(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Course category cannot be blank")
        return value

    @field_validator("admission_deadline_name", mode="before")
    @classmethod
    def normalize_admission_deadline_name(cls, value):
        if value is None:
            return None
        value = str(value).strip()
        return value or None

    @model_validator(mode="after")
    def validate_admission_deadline(self):
        if bool(self.admission_deadline_name) != bool(self.admission_deadline):
            raise ValueError("Admission deadline name and date must be provided together")
        return self


class FeeInput(BaseModel):
    course_id: uuid.UUID
    semester_number: Optional[int] = Field(default=None, ge=1, le=16)
    fee_amount: Decimal = Field(ge=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    fee_type: Literal["SEMESTER", "ANNUAL", "TUITION", "ADMISSION", "REGISTRATION", "EXAMINATION", "TOTAL", "OTHER"] = "SEMESTER"
    student_category: Optional[Literal["BOYS", "TFW", "GIRLS", "ALL"]] = None
    component_name: Optional[str] = Field(default=None, max_length=120)
    academic_year: Optional[str] = None
    effective_from: Optional[date] = None
    effective_until: Optional[date] = None
    verification_status: Literal["PENDING", "APPROVED", "VERIFIED", "REJECTED"] = "PENDING"
    source_document: Optional[uuid.UUID] = None
    source_page: Optional[int] = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_fee_dates_and_semester(self):
        if self.fee_type == "SEMESTER" and self.semester_number is None:
            raise ValueError("Semester fees require a semester number")
        if self.fee_type == "ANNUAL" and self.semester_number is not None:
            raise ValueError("Annual fees must not specify a semester number")
        if not self.fee_amount.is_finite():
            raise ValueError("Fee amount must be finite")
        if self.effective_from and self.effective_until and self.effective_until < self.effective_from:
            raise ValueError("Fee effective_until must not precede effective_from")
        return self

    @field_validator("currency", mode="before")
    @classmethod
    def normalize_currency(cls, value):
        value = str(value or "INR").strip().upper()
        if len(value) != 3 or not value.isalpha():
            raise ValueError("Currency must be a three-letter code")
        return value

    @field_validator("academic_year", mode="before")
    @classmethod
    def normalize_academic_year(cls, value):
        value = str(value).strip() if value is not None else ""
        return value or None

    @field_validator("student_category", mode="before")
    @classmethod
    def normalize_student_category(cls, value):
        if value is None or not str(value).strip():
            return None
        normalized = str(value).strip().upper().replace(" ", "_")
        aliases = {"GIRL": "GIRLS", "TFW/GIRLS": "TFW", "TFW_AND_GIRLS": "TFW"}
        # Combined TFW/girls schedules should be entered as separate category
        # rows so their provenance and applicability remain unambiguous.
        if normalized in {"TFW/GIRLS", "TFW_AND_GIRLS"}:
            raise ValueError("Enter combined TFW and girls schedules as separate TFW and GIRLS records")
        return aliases.get(normalized, normalized)

    @field_validator("component_name", mode="before")
    @classmethod
    def normalize_component_name(cls, value):
        if value is None:
            return None
        value = str(value).strip()
        return value or None


class ImageInput(BaseModel):
    image_url: HttpUrl
    image_title: str = Field(min_length=1, max_length=255)
    image_description: Optional[str] = None
    image_category: str = "OTHER"
    facility_name: Optional[str] = None
    event_name: Optional[str] = None
    event_date: Optional[date] = None
    source_url: Optional[HttpUrl] = None
    verification_status: Literal["PENDING", "APPROVED", "REJECTED"] = "PENDING"
    is_active: bool = False


def _history(context, entity_type, entity_id, action, data):
    context.session.add(AcademicChangeHistory(
        college_id=context.college.id, entity_type=entity_type, entity_id=entity_id,
        changed_by_user_id=context.user.id, change_action=action, change_data=jsonable_encoder(data),
    ))


def _record_values(row, fields):
    return {field: getattr(row, field) for field in fields}


def _course_fields():
    return tuple(column.name for column in AcademicCourse.__table__.columns if column.name not in {"id", "college_id", "created_at", "updated_at"})


def _fee_fields():
    return tuple(column.name for column in AcademicFee.__table__.columns if column.name not in {"id", "college_id", "created_at", "updated_at"})


async def _check_course_name(context, course_name: str, exclude_id=None):
    stmt = select(AcademicCourse.id).where(
        AcademicCourse.college_id == context.college.id,
        func.lower(AcademicCourse.course_name) == course_name.strip().lower(),
    )
    if exclude_id:
        stmt = stmt.where(AcademicCourse.id != exclude_id)
    if await context.session.scalar(stmt):
        raise HTTPException(status_code=409, detail="A course with this name already exists in this college")


async def _check_fee_conflict(context, payload: FeeInput, exclude_id=None):
    year_filter = AcademicFee.academic_year == payload.academic_year if payload.academic_year else AcademicFee.academic_year.is_(None)
    stmt = select(AcademicFee.id).where(
        AcademicFee.college_id == context.college.id,
        AcademicFee.course_id == payload.course_id,
        AcademicFee.semester_number == payload.semester_number if payload.semester_number is not None else AcademicFee.semester_number.is_(None),
        AcademicFee.fee_type == payload.fee_type,
        AcademicFee.student_category == payload.student_category if payload.student_category is not None else AcademicFee.student_category.is_(None),
        AcademicFee.component_name == payload.component_name if payload.component_name is not None else AcademicFee.component_name.is_(None),
        AcademicFee.effective_from == payload.effective_from if payload.effective_from is not None else AcademicFee.effective_from.is_(None),
        year_filter,
    )
    if exclude_id:
        stmt = stmt.where(AcademicFee.id != exclude_id)
    if await context.session.scalar(stmt):
        raise HTTPException(status_code=409, detail="A fee record already exists for this course, semester, type, and academic year")


def _validate_fee_payload(payload: FeeInput):
    if payload.fee_type == "SEMESTER" and payload.semester_number is None:
        raise HTTPException(status_code=422, detail="Semester fees require a semester number")
    if payload.effective_from and payload.effective_until and payload.effective_until < payload.effective_from:
        raise HTTPException(status_code=422, detail="Fee effective_until must not precede effective_from")


async def _validate_source_document(context, document_id):
    if document_id and not await context.session.scalar(select(Document.id).where(
        Document.id == document_id, Document.college_id == context.college.id
    )):
        raise HTTPException(status_code=404, detail="Source document not found in this college")


@router.get("/courses", response_model=APIResponse[list])
async def list_courses(context: CollegeTenantContext = Depends(get_college_context)):
    rows = (await context.session.execute(select(AcademicCourse).where(
        AcademicCourse.college_id == context.college.id).order_by(AcademicCourse.course_name))).scalars().all()
    return APIResponse(success=True, message="Courses loaded", data=[{c.name: getattr(row, c.name) for c in row.__table__.columns} for row in rows])


@router.post("/courses", response_model=APIResponse[dict])
async def create_course(payload: CourseInput, context: CollegeTenantContext = Depends(get_college_context)):
    await _check_course_name(context, payload.course_name)
    await _validate_source_document(context, payload.source_document)
    values = payload.model_dump()
    values["course_name"] = payload.course_name.strip()
    # New records always enter review as inactive and pending.
    values["verification_status"] = "PENDING"
    values["active_status"] = False
    row = AcademicCourse(college_id=context.college.id, **values)
    context.session.add(row)
    await context.session.flush()
    data = {c.name: getattr(row, c.name) for c in row.__table__.columns}
    _history(context, "COURSE", row.id, "CREATE", {"new": payload.model_dump(mode="json") | {"active_status": False, "verification_status": "PENDING"}})
    await context.session.commit()
    return APIResponse(success=True, message="Course saved", data=data)


@router.patch("/courses/{course_id}", response_model=APIResponse[dict])
async def update_course(course_id: uuid.UUID, payload: CourseInput, context: CollegeTenantContext = Depends(get_college_context)):
    await _check_course_name(context, payload.course_name, exclude_id=course_id)
    await _validate_source_document(context, payload.source_document)
    row = await context.session.scalar(select(AcademicCourse).where(AcademicCourse.id == course_id, AcademicCourse.college_id == context.college.id))
    if not row:
        raise HTTPException(status_code=404, detail="Course not found")
    fields = _course_fields()
    previous = _record_values(row, fields)
    values = payload.model_dump()
    values["course_name"] = payload.course_name.strip()
    for key, value in values.items():
        setattr(row, key, value)
    old_status = previous["verification_status"]
    action = "APPROVE" if payload.verification_status in {"APPROVED", "VERIFIED"} and old_status not in {"APPROVED", "VERIFIED"} else "REJECT" if payload.verification_status == "REJECTED" and old_status != "REJECTED" else "UPDATE"
    _history(context, "COURSE", row.id, action, {"previous": previous, "new": payload.model_dump(mode="json")})
    await context.session.flush()
    data = {c.name: getattr(row, c.name) for c in row.__table__.columns}
    await context.session.commit()
    return APIResponse(success=True, message="Course updated", data=data)


@router.post("/fees", response_model=APIResponse[dict])
async def create_fee(payload: FeeInput, context: CollegeTenantContext = Depends(get_college_context)):
    _validate_fee_payload(payload)
    await _validate_source_document(context, payload.source_document)
    course = await context.session.scalar(select(AcademicCourse).where(AcademicCourse.id == payload.course_id, AcademicCourse.college_id == context.college.id))
    if not course:
        raise HTTPException(status_code=404, detail="Course not found in this college")
    await _check_fee_conflict(context, payload)
    values = payload.model_dump()
    values["verification_status"] = "PENDING"
    row = AcademicFee(college_id=context.college.id, **values)
    context.session.add(row)
    await context.session.flush()
    data = {c.name: getattr(row, c.name) for c in row.__table__.columns}
    _history(context, "FEE", row.id, "CREATE", {"new": payload.model_dump(mode="json") | {"verification_status": "PENDING"}})
    await context.session.commit()
    return APIResponse(success=True, message="Fee schedule saved", data=data)


@router.get("/fees", response_model=APIResponse[list])
async def list_fees(context: CollegeTenantContext = Depends(get_college_context)):
    rows = (await context.session.execute(select(AcademicFee).where(
        AcademicFee.college_id == context.college.id).order_by(AcademicFee.updated_at.desc()))).scalars().all()
    return APIResponse(success=True, message="Fee schedules loaded", data=[{c.name: getattr(row, c.name) for c in row.__table__.columns} for row in rows])


@router.patch("/fees/{fee_id}", response_model=APIResponse[dict])
async def update_fee(fee_id: uuid.UUID, payload: FeeInput, context: CollegeTenantContext = Depends(get_college_context)):
    _validate_fee_payload(payload)
    await _validate_source_document(context, payload.source_document)
    course = await context.session.scalar(select(AcademicCourse).where(
        AcademicCourse.id == payload.course_id, AcademicCourse.college_id == context.college.id
    ))
    if not course:
        raise HTTPException(status_code=404, detail="Course not found in this college")
    row = await context.session.scalar(select(AcademicFee).where(
        AcademicFee.id == fee_id, AcademicFee.college_id == context.college.id
    ))
    if not row:
        raise HTTPException(status_code=404, detail="Fee record not found")
    await _check_fee_conflict(context, payload, exclude_id=fee_id)
    fields = _fee_fields()
    previous = _record_values(row, fields)
    values = payload.model_dump()
    for key, value in values.items():
        setattr(row, key, value)
    action = "APPROVE" if payload.verification_status in {"APPROVED", "VERIFIED"} and previous["verification_status"] not in {"APPROVED", "VERIFIED"} else "REJECT" if payload.verification_status == "REJECTED" and previous["verification_status"] != "REJECTED" else "UPDATE"
    _history(context, "FEE", row.id, action, {"previous": previous, "new": payload.model_dump(mode="json")})
    await context.session.flush()
    data = {c.name: getattr(row, c.name) for c in row.__table__.columns}
    await context.session.commit()
    return APIResponse(success=True, message="Fee record updated", data=data)


@router.get("/history", response_model=APIResponse[list])
async def list_academic_history(
    limit: int = 100,
    entity_type: Optional[str] = None,
    entity_id: Optional[uuid.UUID] = None,
    context: CollegeTenantContext = Depends(get_college_context),
):
    limit = max(1, min(limit, 500))
    stmt = select(AcademicChangeHistory).where(AcademicChangeHistory.college_id == context.college.id)
    if entity_type:
        stmt = stmt.where(AcademicChangeHistory.entity_type == entity_type.upper())
    if entity_id:
        stmt = stmt.where(AcademicChangeHistory.entity_id == entity_id)
    rows = (await context.session.execute(stmt.order_by(AcademicChangeHistory.created_at.desc()).limit(limit))).scalars().all()
    return APIResponse(success=True, message="Academic history loaded", data=[{c.name: getattr(row, c.name) for c in row.__table__.columns} for row in rows])


async def _parse_catalogue_csv(file: UploadFile, context: CollegeTenantContext):
    raw = await file.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Catalogue CSV exceeds 2 MB")
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
        headers = {str(header or "").strip() for header in (reader.fieldnames or [])}
    except (UnicodeDecodeError, csv.Error) as exc:
        raise HTTPException(status_code=422, detail="Catalogue file must be a UTF-8 CSV") from exc
    required = {"college_name", "course_name", "course_category"}
    if not required.issubset(headers):
        raise HTTPException(status_code=422, detail=f"CSV is missing required columns: {', '.join(sorted(required - headers))}")

    groups = {}
    fee_keys = set()
    errors = []
    for line_number, raw_row in enumerate(reader, start=2):
        if line_number > 1001:
            raise HTTPException(status_code=413, detail="Catalogue CSV cannot exceed 1000 data rows")
        row = {str(key or "").strip(): str(value or "").strip() for key, value in raw_row.items()}
        if not any(row.values()):
            continue
        if not row.get("course_name") and not row.get("fee_amount"):
            continue
        if row.get("college_name", "").casefold() != str(context.college.name).casefold():
            errors.append(f"Row {line_number}: college_name must match the authenticated college")
            continue
        try:
            course_data = {
                "course_name": row.get("course_name", ""),
                "course_code": row.get("course_code") or None,
                "course_abbreviation": row.get("course_abbreviation") or None,
                "course_category": row.get("course_category", "OTHER") or "OTHER",
                "branch_name": row.get("branch_name") or None,
                "program_level": row.get("program_level") or None,
                "duration": row.get("duration") or None,
                "total_semesters": int(row["total_semesters"]) if row.get("total_semesters") else None,
                "eligibility": row.get("eligibility") or None,
                "admission_information": row.get("admission_information") or None,
                "syllabus_information": row.get("syllabus_information") or None,
                "source_document": uuid.UUID(row["course_source_document"]) if row.get("course_source_document") else None,
                "source_page": int(row["course_source_page"]) if row.get("course_source_page") else None,
            }
            course_payload = CourseInput(**course_data)
            name_key = course_payload.course_name.strip().casefold()
            if name_key in groups and groups[name_key]["course"].model_dump() != course_payload.model_dump():
                raise ValueError("Rows for the same course contain conflicting course details")
            group = groups.setdefault(name_key, {"course": course_payload, "fees": [], "lines": []})
            group["lines"].append(line_number)

            if row.get("fee_amount"):
                fee_data = {
                    "course_id": uuid.UUID(int=0),
                    "semester_number": int(row["semester_number"]) if row.get("semester_number") else None,
                    "fee_amount": Decimal(row["fee_amount"]),
                    "currency": (row.get("currency") or "INR").upper(),
                    "fee_type": (row.get("fee_type") or "SEMESTER").upper(),
                    "student_category": row.get("student_category") or None,
                    "component_name": row.get("component_name") or None,
                    "academic_year": row.get("academic_year") or None,
                    "effective_from": date.fromisoformat(row["effective_from"]) if row.get("effective_from") else None,
                    "effective_until": date.fromisoformat(row["effective_until"]) if row.get("effective_until") else None,
                    "source_document": uuid.UUID(row["fee_source_document"]) if row.get("fee_source_document") else None,
                    "source_page": int(row["fee_source_page"]) if row.get("fee_source_page") else None,
                }
                fee_payload = FeeInput(**fee_data)
                fee_key = (name_key, fee_payload.semester_number, fee_payload.fee_type, fee_payload.academic_year,
                           fee_payload.student_category, fee_payload.component_name, fee_payload.effective_from)
                if fee_key in fee_keys:
                    raise ValueError("Duplicate course/semester/type/year fee row")
                fee_keys.add(fee_key)
                group["fees"].append(fee_payload)
            elif any(row.get(field) for field in ("semester_number", "fee_type", "academic_year", "currency", "fee_source_document", "fee_source_page")):
                raise ValueError("Fee fields require a fee_amount")
        except (ValueError, TypeError) as exc:
            errors.append(f"Row {line_number}: {str(exc)}")
    if not groups and not errors:
        errors.append("CSV contains no course rows")
    if errors:
        raise HTTPException(status_code=422, detail={"message": "Catalogue CSV validation failed", "errors": errors})

    names = [group["course"].course_name.strip() for group in groups.values()]
    existing_rows = (await context.session.execute(select(AcademicCourse).where(
        AcademicCourse.college_id == context.college.id,
        func.lower(AcademicCourse.course_name).in_([name.casefold() for name in names]),
    ))).scalars().all()
    existing_by_name = {course.course_name.casefold(): course for course in existing_rows}
    for name_key, group in groups.items():
        await _validate_source_document(context, group["course"].source_document)
        for fee_payload in group["fees"]:
            await _validate_source_document(context, fee_payload.source_document)
            course = existing_by_name.get(name_key)
            if course:
                fee_payload.course_id = course.id
                await _check_fee_conflict(context, fee_payload)
    return groups, existing_by_name


@router.post("/import/preview", response_model=APIResponse[dict])
async def preview_academic_import(file: UploadFile = File(...), context: CollegeTenantContext = Depends(get_college_context)):
    groups, existing = await _parse_catalogue_csv(file, context)
    return APIResponse(success=True, message="CSV validation passed; no records were written", data={
        "courses": len(groups), "new_courses": sum(1 for key in groups if key not in existing),
        "fees": sum(len(group["fees"]) for group in groups.values()),
        "records_will_be_created_as": "PENDING",
    })


@router.post("/import", response_model=APIResponse[dict])
async def import_academic_catalogue(file: UploadFile = File(...), context: CollegeTenantContext = Depends(get_college_context)):
    groups, existing = await _parse_catalogue_csv(file, context)
    created_courses = created_fees = 0
    for name_key, group in groups.items():
        course = existing.get(name_key)
        if not course:
            values = group["course"].model_dump()
            values.update(active_status=False, verification_status="PENDING")
            course = AcademicCourse(college_id=context.college.id, **values)
            context.session.add(course)
            await context.session.flush()
            _history(context, "COURSE", course.id, "CREATE", {"new": {**group["course"].model_dump(mode="json"), "active_status": False, "verification_status": "PENDING"}, "source": "CSV_IMPORT"})
            created_courses += 1
        for fee_payload in group["fees"]:
            fee_payload.course_id = course.id
            await _check_fee_conflict(context, fee_payload)
            values = fee_payload.model_dump()
            values.update(verification_status="PENDING")
            fee = AcademicFee(college_id=context.college.id, **values)
            context.session.add(fee)
            await context.session.flush()
            _history(context, "FEE", fee.id, "CREATE", {"new": {**fee_payload.model_dump(mode="json"), "verification_status": "PENDING"}, "source": "CSV_IMPORT"})
            created_fees += 1
    await context.session.commit()
    return APIResponse(success=True, message="Catalogue rows imported as pending review", data={"courses_created": created_courses, "fees_created": created_fees})


@router.get("/images", response_model=APIResponse[list])
async def list_images(context: CollegeTenantContext = Depends(get_college_context)):
    rows = (await context.session.execute(select(CollegeGalleryImage).where(
        CollegeGalleryImage.college_id == context.college.id).order_by(CollegeGalleryImage.created_at.desc()))).scalars().all()
    items = []
    for row in rows:
        item = {c.name: getattr(row, c.name) for c in row.__table__.columns}
        if row.image_url.startswith("/api/v1/colleges/gallery-assets/") and not (
            row.is_active and row.verification_status == "APPROVED"
        ):
            filename = row.image_url.rsplit("/", 1)[-1]
            path = f"assets/{context.college.id}/gallery/{filename}"
            item["image_url"] = await document_storage_service.get_signed_url(
                context.college.id, path
            )
            item["storage_managed"] = True
        elif row.image_url.startswith("/api/v1/colleges/gallery-assets/"):
            item["storage_managed"] = True
        items.append(item)
    return APIResponse(success=True, message="Gallery loaded", data=items)


@router.post("/images/upload", response_model=APIResponse[dict])
async def upload_gallery_image(
    file: UploadFile = File(...),
    image_title: str = Form(..., min_length=1, max_length=255),
    image_category: str = Form("OTHER", max_length=100),
    image_description: Optional[str] = Form(None, max_length=2000),
    event_name: Optional[str] = Form(None, max_length=255),
    event_date: Optional[date] = Form(None),
    context: CollegeTenantContext = Depends(get_college_context),
):
    """Validate, store, and register a gallery/event image for review."""
    image_bytes = await file.read()
    if not image_bytes:
        raise HTTPException(status_code=400, detail="Uploaded image is empty.")
    if len(image_bytes) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Gallery images are limited to 5 MB.")

    detected = _detect_gallery_image(image_bytes)
    if detected is None:
        raise HTTPException(status_code=400, detail="Only PNG, JPEG, and WebP gallery images are allowed.")

    image_id = uuid.uuid4()
    try:
        await document_storage_service.upload_gallery_image(
            context.college.id, image_id, image_bytes, detected[0]
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Gallery image storage is unavailable.") from exc

    filename = f"{image_id}.{detected[1]}"
    image_url = f"/api/v1/colleges/gallery-assets/{context.college.id}/{filename}"
    row = CollegeGalleryImage(
        id=image_id,
        college_id=context.college.id,
        image_url=image_url,
        image_title=image_title.strip(),
        image_description=image_description,
        image_category=image_category.strip().upper() or "OTHER",
        event_name=event_name.strip() if event_name and event_name.strip() else None,
        event_date=event_date,
        verification_status="PENDING",
        is_active=False,
        content_hash=hashlib.sha256(image_bytes).hexdigest(),
    )
    context.session.add(row)
    try:
        await context.session.flush()
        _history(context, "IMAGE", row.id, "CREATE", {
            "image_title": row.image_title,
            "image_category": row.image_category,
            "event_name": row.event_name,
            "storage": "SUPABASE",
        })
        await context.session.commit()
    except Exception:
        await context.session.rollback()
        try:
            await document_storage_service.delete_file(
                context.college.id, f"assets/{context.college.id}/gallery/{filename}"
            )
        except Exception:
            logger.exception("Could not clean up an unreferenced gallery object %s", filename)
        raise

    return APIResponse(success=True, message="Gallery image uploaded for review", data={
        column.name: getattr(row, column.name) for column in row.__table__.columns
    })


@router.post("/images", response_model=APIResponse[dict])
async def create_image(payload: ImageInput, context: CollegeTenantContext = Depends(get_college_context)):
    url = str(payload.image_url)
    digest = hashlib.sha256(url.encode()).hexdigest()
    values = payload.model_dump(exclude={"image_url", "source_url"})
    # Every submitted image starts in review, regardless of client-supplied flags.
    values["verification_status"] = "PENDING"
    values["is_active"] = False
    row = CollegeGalleryImage(college_id=context.college.id, image_url=url,
        source_url=str(payload.source_url) if payload.source_url else None,
        content_hash=digest, **values)
    context.session.add(row)
    await context.session.flush()
    data = {c.name: getattr(row, c.name) for c in row.__table__.columns}
    _history(context, "IMAGE", row.id, "CREATE", payload.model_dump(mode="json"))
    await context.session.commit()
    return APIResponse(success=True, message="Gallery image saved", data=data)


@router.patch("/images/{image_id}", response_model=APIResponse[dict])
async def update_image(image_id: uuid.UUID, payload: ImageInput, context: CollegeTenantContext = Depends(get_college_context)):
    row = await context.session.scalar(select(CollegeGalleryImage).where(
        CollegeGalleryImage.id == image_id, CollegeGalleryImage.college_id == context.college.id))
    if not row:
        raise HTTPException(status_code=404, detail="Image not found")
    storage_managed = row.image_url.startswith("/api/v1/colleges/gallery-assets/")
    if not storage_managed:
        row.image_url = str(payload.image_url)
        row.source_url = str(payload.source_url) if payload.source_url else None
        row.content_hash = hashlib.sha256(row.image_url.encode()).hexdigest()
    previous_status = row.verification_status
    previous_active = row.is_active
    values = payload.model_dump(exclude={"image_url", "source_url"})
    if values["verification_status"] != "APPROVED":
        values["is_active"] = False
    for key, value in values.items():
        setattr(row, key, value)
    action = (
        "APPROVE" if row.verification_status == "APPROVED" and previous_status != "APPROVED"
        else "REJECT" if row.verification_status == "REJECTED" and previous_status != "REJECTED"
        else "UPDATE"
    )
    _history(context, "IMAGE", row.id, action, {
        "previous": {"verification_status": previous_status, "is_active": previous_active},
        "new": payload.model_dump(mode="json"),
    })
    await context.session.flush()
    data = {c.name: getattr(row, c.name) for c in row.__table__.columns}
    await context.session.commit()
    return APIResponse(success=True, message="Image updated", data=data)


@router.put("/images/{image_id}/upload", response_model=APIResponse[dict])
async def replace_gallery_image_file(
    image_id: uuid.UUID,
    file: UploadFile = File(...),
    context: CollegeTenantContext = Depends(get_college_context),
):
    row = await context.session.scalar(select(CollegeGalleryImage).where(
        CollegeGalleryImage.id == image_id,
        CollegeGalleryImage.college_id == context.college.id,
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="Image not found.")
    image_bytes = await file.read()
    if not image_bytes or len(image_bytes) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Image must be non-empty and no larger than 5 MB.")
    detected = _detect_gallery_image(image_bytes)
    if detected is None:
        raise HTTPException(status_code=400, detail="Only PNG, JPEG, and WebP gallery images are allowed.")

    old_path = None
    if row.image_url.startswith(f"/api/v1/colleges/gallery-assets/{context.college.id}/"):
        old_path = f"assets/{context.college.id}/gallery/{row.image_url.rsplit('/', 1)[-1]}"
    new_filename = f"{uuid.uuid4()}.{detected[1]}"
    try:
        new_path = await document_storage_service.upload_gallery_image(
            context.college.id, uuid.UUID(new_filename.rsplit(".", 1)[0]), image_bytes, detected[0]
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Gallery image storage is unavailable.") from exc

    previous_url = row.image_url
    row.image_url = f"/api/v1/colleges/gallery-assets/{context.college.id}/{new_filename}"
    row.content_hash = hashlib.sha256(image_bytes).hexdigest()
    row.verification_status = "PENDING"
    row.is_active = False
    _history(context, "IMAGE", row.id, "REPLACE_FILE", {
        "previous_url": previous_url,
        "new_url": row.image_url,
        "sha256": row.content_hash,
    })
    try:
        await context.session.commit()
    except Exception:
        await context.session.rollback()
        try:
            await document_storage_service.delete_file(context.college.id, new_path)
        except Exception:
            logger.exception("Could not clean up replaced gallery object %s", new_path)
        raise
    if old_path:
        try:
            await document_storage_service.delete_file(context.college.id, old_path)
        except Exception:
            logger.exception("Could not remove replaced gallery object %s", old_path)
    await context.session.refresh(row)
    return APIResponse(success=True, message="Gallery image replaced and returned to review", data={
        column.name: getattr(row, column.name) for column in row.__table__.columns
    })


@router.delete("/images/{image_id}", response_model=APIResponse[dict])
async def delete_gallery_image(
    image_id: uuid.UUID,
    context: CollegeTenantContext = Depends(get_college_context),
):
    row = await context.session.scalar(select(CollegeGalleryImage).where(
        CollegeGalleryImage.id == image_id,
        CollegeGalleryImage.college_id == context.college.id,
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="Image not found.")
    storage_path = None
    if row.image_url.startswith(f"/api/v1/colleges/gallery-assets/{context.college.id}/"):
        storage_path = f"assets/{context.college.id}/gallery/{row.image_url.rsplit('/', 1)[-1]}"
    _history(context, "IMAGE", row.id, "DELETE", {
        "image_url": row.image_url,
        "storage_managed": storage_path is not None,
    })
    await context.session.delete(row)
    await context.session.commit()
    if storage_path:
        try:
            await document_storage_service.delete_file(context.college.id, storage_path)
        except Exception:
            logger.exception("Gallery row deleted but cloud object cleanup failed: %s", storage_path)
    return APIResponse(success=True, message="Gallery image deleted", data={"id": image_id})
