"""Unit coverage for tenant-scoped academic admin workflows (no DB writes)."""
from datetime import date
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
import uuid
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException, UploadFile

from app.api.v1.academic_admin import (
    CourseInput,
    FeeInput,
    ImageInput,
    create_course,
    create_fee,
    create_image,
    update_course,
    update_fee,
    update_image,
    preview_academic_import,
    import_academic_catalogue,
    list_academic_history,
)
from app.models.academic import AcademicChangeHistory, AcademicCourse, AcademicFee, CollegeGalleryImage


def _context(*scalar_results):
    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=list(scalar_results)),
        add=Mock(), flush=AsyncMock(), commit=AsyncMock(), refresh=AsyncMock(),
    )
    return SimpleNamespace(
        session=session,
        college=SimpleNamespace(id=tenant_id),
        user=SimpleNamespace(id=user_id),
    )


class _EmptyScalars:
    def all(self):
        return []


class _EmptyResult:
    def scalars(self):
        return _EmptyScalars()


def _course_payload(**overrides):
    data = {"course_name": "BCA Information Systems", "course_category": "COMPUTER_APPLICATIONS"}
    data.update(overrides)
    return CourseInput(**data)


def _fee_payload(course_id, **overrides):
    data = {
        "course_id": course_id, "semester_number": 1, "fee_amount": Decimal("51000.00"),
        "currency": "INR", "fee_type": "SEMESTER", "academic_year": "2025-2026",
        "verification_status": "PENDING", "source_page": 2,
    }
    data.update(overrides)
    return FeeInput(**data)


@pytest.mark.asyncio
async def test_course_create_forces_pending_inactive_and_writes_tenant_history():
    context = _context(None)
    # Caller-supplied approval is not accepted as a shortcut around review.
    result = await create_course(_course_payload(verification_status="APPROVED", active_status=True), context)

    course = next(item for item in context.session.add.call_args_list[0].args if isinstance(item, AcademicCourse))
    history = next(item for item in context.session.add.call_args_list[1].args if isinstance(item, AcademicChangeHistory))
    assert result.success
    assert course.college_id == context.college.id
    assert course.verification_status == "PENDING" and course.active_status is False
    assert history.college_id == context.college.id
    assert history.changed_by_user_id == context.user.id
    assert history.change_action == "CREATE"


@pytest.mark.asyncio
async def test_course_duplicate_name_is_rejected():
    context = _context(uuid.uuid4())
    with pytest.raises(HTTPException) as error:
        await create_course(_course_payload(course_name="  bca information systems "), context)
    assert error.value.status_code == 409
    context.session.add.assert_not_called()


@pytest.mark.asyncio
async def test_course_rejection_is_audited_with_previous_and_new_status():
    course = AcademicCourse(
        id=uuid.uuid4(), college_id=uuid.uuid4(), course_name="BCA Information Systems",
        course_category="COMPUTER_APPLICATIONS", active_status=True, verification_status="APPROVED",
    )
    context = _context(None, course)
    await update_course(course.id, _course_payload(verification_status="REJECTED"), context)
    history = next(item for item in context.session.add.call_args.args if isinstance(item, AcademicChangeHistory))

    assert course.verification_status == "REJECTED"
    assert course.active_status is False
    assert history.change_action == "REJECT"
    assert history.change_data["previous"]["verification_status"] == "APPROVED"
    assert history.change_data["new"]["verification_status"] == "REJECTED"


@pytest.mark.asyncio
async def test_course_approval_activates_record_and_is_audited():
    course = AcademicCourse(
        id=uuid.uuid4(), college_id=uuid.uuid4(), course_name="BCA Information Systems",
        course_category="COMPUTER_APPLICATIONS", active_status=False, verification_status="PENDING",
    )
    context = _context(None, course)
    await update_course(course.id, _course_payload(verification_status="APPROVED", active_status=True), context)
    history = next(item for item in context.session.add.call_args.args if isinstance(item, AcademicChangeHistory))

    assert course.verification_status == "APPROVED" and course.active_status is True
    assert history.change_action == "APPROVE"
    assert history.change_data["previous"]["verification_status"] == "PENDING"


@pytest.mark.asyncio
async def test_fee_create_forces_pending_and_binds_tenant_course():
    course_id = uuid.uuid4()
    course = SimpleNamespace(id=course_id, college_id=uuid.uuid4())
    context = _context(course, None)
    result = await create_fee(_fee_payload(course_id, verification_status="APPROVED"), context)
    fee = next(item for item in context.session.add.call_args_list[0].args if isinstance(item, AcademicFee))
    history = next(item for item in context.session.add.call_args_list[1].args if isinstance(item, AcademicChangeHistory))

    assert result.success
    assert fee.college_id == context.college.id
    assert fee.verification_status == "PENDING"
    assert history.entity_type == "FEE" and history.change_action == "CREATE"
    assert history.change_data["new"]["verification_status"] == "PENDING"


@pytest.mark.asyncio
async def test_fee_update_approval_and_previous_new_history_are_recorded():
    course_id = uuid.uuid4()
    course = SimpleNamespace(id=course_id, college_id=uuid.uuid4())
    fee = AcademicFee(
        id=uuid.uuid4(), college_id=course.college_id, course_id=course_id,
        semester_number=1, fee_amount=Decimal("48000.00"), currency="INR", fee_type="SEMESTER",
        academic_year="2025-2026", verification_status="PENDING", source_page=1,
    )
    context = _context(course, fee, None)
    await update_fee(fee.id, _fee_payload(course_id, fee_amount=Decimal("51000.00"), verification_status="APPROVED"), context)
    history = next(item for item in context.session.add.call_args.args if isinstance(item, AcademicChangeHistory))

    assert fee.fee_amount == Decimal("51000.00")
    assert fee.verification_status == "APPROVED"
    assert history.change_action == "APPROVE"
    assert history.change_data["previous"]["fee_amount"] == Decimal("48000.00")
    assert history.change_data["new"]["fee_amount"] == "51000.00"


@pytest.mark.asyncio
async def test_fee_rejection_is_audited_and_changes_publication_status():
    course_id = uuid.uuid4()
    course = SimpleNamespace(id=course_id, college_id=uuid.uuid4())
    fee = AcademicFee(
        id=uuid.uuid4(), college_id=course.college_id, course_id=course_id,
        semester_number=1, fee_amount=Decimal("48000.00"), currency="INR", fee_type="SEMESTER",
        academic_year="2025-2026", verification_status="APPROVED",
    )
    context = _context(course, fee, None)
    await update_fee(fee.id, _fee_payload(course_id, verification_status="REJECTED"), context)
    history = next(item for item in context.session.add.call_args.args if isinstance(item, AcademicChangeHistory))

    assert fee.verification_status == "REJECTED"
    assert history.change_action == "REJECT"
    assert history.change_data["previous"]["verification_status"] == "APPROVED"
    assert history.change_data["new"]["verification_status"] == "REJECTED"


@pytest.mark.asyncio
async def test_fee_update_rejects_duplicate_schedule():
    course_id = uuid.uuid4()
    course = SimpleNamespace(id=course_id, college_id=uuid.uuid4())
    fee = AcademicFee(
        id=uuid.uuid4(), college_id=course.college_id, course_id=course_id,
        semester_number=1, fee_amount=Decimal("48000.00"), currency="INR", fee_type="SEMESTER",
        academic_year="2025-2026", verification_status="PENDING",
    )
    context = _context(course, fee, uuid.uuid4())
    with pytest.raises(HTTPException) as error:
        await update_fee(fee.id, _fee_payload(course_id), context)
    assert error.value.status_code == 409
    context.session.commit.assert_not_awaited()


def test_semester_fee_without_semester_is_rejected():
    with pytest.raises(ValueError):
        _fee_payload(uuid.uuid4(), semester_number=None)


def test_fee_date_range_and_status_are_validated():
    with pytest.raises(ValueError):
        _fee_payload(uuid.uuid4(), fee_type="SEMESTER", effective_from=date(2026, 9, 1), effective_until=date(2026, 1, 1))
    with pytest.raises(ValueError):
        _fee_payload(uuid.uuid4(), verification_status="PUBLISHED")
    with pytest.raises(ValueError):
        _course_payload(course_name="   ")


def test_category_and_component_fee_fields_validate_and_normalize():
    payload = _fee_payload(uuid.uuid4(), student_category="boys", component_name="  Library  ")
    assert payload.student_category == "BOYS"
    assert payload.component_name == "Library"
    annual = _fee_payload(uuid.uuid4(), fee_type="ANNUAL", semester_number=None)
    assert annual.fee_type == "ANNUAL"
    with pytest.raises(ValueError):
        _fee_payload(uuid.uuid4(), fee_type="ANNUAL", semester_number=1)
    with pytest.raises(ValueError):
        _fee_payload(uuid.uuid4(), student_category="TFW and girls")


@pytest.mark.asyncio
async def test_history_read_is_scoped_to_authenticated_college():
    context = _context()
    context.session.execute = AsyncMock(return_value=_EmptyResult())
    result = await list_academic_history(limit=1000, context=context)
    statement = context.session.execute.call_args.args[0]

    assert result.success
    assert result.data == []
    assert "academic_change_history.college_id" in str(statement)
    assert statement._limit_clause.value == 500


@pytest.mark.asyncio
async def test_gallery_create_forces_pending_inactive_even_if_client_requests_approval():
    context = _context()
    payload = ImageInput(
        image_url="https://example.edu/library.jpg", image_title="Library",
        verification_status="APPROVED", is_active=True,
    )

    result = await create_image(payload, context)

    image = next(item for item in context.session.add.call_args_list[0].args if isinstance(item, CollegeGalleryImage))
    history = next(item for item in context.session.add.call_args_list[1].args if isinstance(item, AcademicChangeHistory))
    assert result.success
    assert image.college_id == context.college.id
    assert image.verification_status == "PENDING" and image.is_active is False
    assert history.change_action == "CREATE"


@pytest.mark.asyncio
async def test_gallery_rejection_disables_publication_and_records_status_transition():
    context = _context()
    image = CollegeGalleryImage(
        id=uuid.uuid4(), college_id=context.college.id, image_url="https://example.edu/library.jpg",
        source_url="https://example.edu/library.jpg", image_title="Library", image_description=None,
        image_category="LIBRARY", facility_name=None, event_name=None, event_date=None,
        verification_status="APPROVED", is_active=True, content_hash=None,
    )
    context.session.scalar.side_effect = None
    context.session.scalar.return_value = image
    payload = ImageInput(
        image_url="https://example.edu/library.jpg", image_title="Library",
        verification_status="REJECTED", is_active=True,
    )

    await update_image(image.id, payload, context)

    history = context.session.add.call_args.args[0]
    assert image.verification_status == "REJECTED" and image.is_active is False
    assert history.change_action == "REJECT"
    assert history.change_data["previous"] == {"verification_status": "APPROVED", "is_active": True}


@pytest.mark.asyncio
async def test_csv_preview_validates_tenant_and_reports_pending_import_without_writes():
    context = _context()
    context.college.name = "Ahmedabad Institute of Technology"
    context.session.execute = AsyncMock(return_value=_EmptyResult())
    csv_text = (
        "college_key,college_name,course_name,course_category,semester_number,fee_type,fee_amount,academic_year\n"
        "AIT,Ahmedabad Institute of Technology,BCA Example,COMPUTER_APPLICATIONS,1,SEMESTER,0,2025-2026\n"
    )
    upload = UploadFile(filename="catalogue.csv", file=BytesIO(csv_text.encode("utf-8")))
    result = await preview_academic_import(upload, context)

    assert result.success
    assert result.data == {"courses": 1, "new_courses": 1, "fees": 1, "records_will_be_created_as": "PENDING"}
    context.session.add.assert_not_called()
    context.session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_csv_preview_rejects_rows_for_another_college():
    context = _context()
    context.college.name = "Ahmedabad Institute of Technology"
    csv_text = "college_name,course_name,course_category\nRCTI,Course X,OTHER\n"
    upload = UploadFile(filename="catalogue.csv", file=BytesIO(csv_text.encode("utf-8")))

    with pytest.raises(HTTPException) as error:
        await preview_academic_import(upload, context)
    assert error.value.status_code == 422
    assert "authenticated college" in str(error.value.detail)
    context.session.add.assert_not_called()


@pytest.mark.asyncio
async def test_csv_import_creates_only_pending_tenant_records_and_history():
    from app.models.academic import AcademicCourse

    context = _context()
    context.college.name = "Ahmedabad Institute of Technology"
    context.session.execute = AsyncMock(return_value=_EmptyResult())
    context.session.scalar = AsyncMock(return_value=None)

    async def assign_inserted_ids():
        for call in context.session.add.call_args_list:
            record = call.args[0]
            if isinstance(record, AcademicCourse) and not record.id:
                record.id = uuid.uuid4()

    context.session.flush.side_effect = assign_inserted_ids
    csv_text = (
        "college_name,course_name,course_category,semester_number,fee_type,fee_amount,academic_year\n"
        "Ahmedabad Institute of Technology,BCA Imported,COMPUTER_APPLICATIONS,1,SEMESTER,0,2025-2026\n"
    )
    upload = UploadFile(filename="catalogue.csv", file=BytesIO(csv_text.encode("utf-8")))
    result = await import_academic_catalogue(upload, context)

    records = [call.args[0] for call in context.session.add.call_args_list]
    course = next(record for record in records if isinstance(record, AcademicCourse))
    fee = next(record for record in records if isinstance(record, AcademicFee))
    history = [record for record in records if isinstance(record, AcademicChangeHistory)]
    assert result.data == {"courses_created": 1, "fees_created": 1}
    assert course.college_id == context.college.id and course.active_status is False
    assert course.verification_status == "PENDING"
    assert fee.college_id == context.college.id and fee.course_id == course.id
    assert fee.verification_status == "PENDING"
    assert [entry.change_action for entry in history] == ["CREATE", "CREATE"]
    context.session.commit.assert_awaited_once()
