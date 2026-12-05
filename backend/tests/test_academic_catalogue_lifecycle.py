"""Non-writing tests for academic record publication state handling."""
from decimal import Decimal
from types import SimpleNamespace
import uuid

import pytest

from app.services.academic_service import _requested_semester, answer_structured_question
from app.api.v1.academic_admin import _history
from app.models.academic import AcademicChangeHistory, AcademicCourse, AcademicFee
from app.models.knowledge import ExtractedFact


class _Scalars:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return _Scalars(self.rows)


class _Session:
    def __init__(self, courses, fees=(), facts=()):
        self.courses = courses
        self.fees = fees
        self.facts = facts
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        entity = statement.column_descriptions[0].get("entity")
        if entity is AcademicCourse:
            allowed = ("APPROVED", "VERIFIED")
            rows = [row for row in self.courses if row.verification_status in allowed and row.active_status]
        elif entity is AcademicFee:
            allowed = ("APPROVED", "VERIFIED")
            rows = [row for row in self.fees if row.verification_status in allowed]
        elif entity is ExtractedFact:
            rows = [row for row in self.facts if row.verification_status == "ADMIN_VERIFIED"]
        else:
            rows = []
        return _Result(rows)

    async def scalar(self, statement):
        self.statements.append(statement)
        return "Test College"


def _course(status="APPROVED", active=True):
    return SimpleNamespace(
        id=uuid.uuid4(), college_id=uuid.uuid4(), course_name="BCA Data Systems",
        course_code="BCA-DS", course_abbreviation="BCA", branch_name=None,
        active_status=active, verification_status=status, source_page=1, source_document=None,
        eligibility=None, duration=None, syllabus_information=None,
    )


def _fee(amount, status="APPROVED"):
    return SimpleNamespace(
        id=uuid.uuid4(), course_id=uuid.uuid4(), college_id=uuid.uuid4(),
        semester_number=1, fee_amount=Decimal(amount), currency="INR", fee_type="SEMESTER",
        academic_year="2025-2026", verification_status=status, source_page=3,
        source_document=None, effective_from=None,
        student_category=None, component_name=None, effective_until=None,
    )


@pytest.mark.parametrize("question, expected", [
    ("BCA semester 1 fee", 1),
    ("BCA 2nd semester fee", 2),
    ("Bachelor Integration 0886856537 semester 1 fee", 1),
    ("Bachelor Integration 0886856537 2025 semester fee", None),
    ("BCA semester 17 fee", None),
])
def test_semester_detection_ignores_numeric_course_suffixes_and_invalid_values(question, expected):
    assert _requested_semester(question) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["PENDING", "REJECTED"])
async def test_nonapproved_course_records_are_not_published_as_verified(status):
    session = _Session(courses=[_course(status=status, active=True)])
    answer = await answer_structured_question(session, uuid.uuid4(), "Which courses are available?")

    assert answer["is_verified"] is False
    assert answer["answer_source_type"] == "NO_RELIABLE_INFORMATION"
    assert answer["source_citations"] == []
    assert "No approved courses" in answer["message_text"]
    assert session.statements[0].compile().params["verification_status_1"] == ["APPROVED", "VERIFIED"]


@pytest.mark.asyncio
async def test_approved_course_and_fee_are_published_with_matching_citations():
    course = _course("APPROVED")
    session = _Session(courses=[course], fees=[_fee("42000.00", "APPROVED")])
    answer = await answer_structured_question(session, uuid.uuid4(), "BCA Data Systems semester 1 fee")

    assert answer["is_verified"] is True
    assert answer["answer_source_type"] == "ADMIN_VERIFIED"
    assert "₹42,000.00" in answer["message_text"]
    assert "Approved" in answer["message_text"]
    assert answer["source_citations"][0]["source_type"] == "ADMIN_VERIFIED"
    assert answer["source_citations"][0]["page_number"] == 3
    assert session.statements[1].compile().params["verification_status_1"] == ["APPROVED", "VERIFIED"]


@pytest.mark.asyncio
async def test_rejected_fee_is_not_published_as_verified():
    session = _Session(courses=[_course()], fees=[_fee("99000.00", "REJECTED")])
    answer = await answer_structured_question(session, uuid.uuid4(), "BCA Data Systems semester 1 fee")

    assert answer["is_verified"] is False
    assert answer["answer_source_type"] == "NO_RELIABLE_INFORMATION"
    assert answer["source_citations"] == []
    assert "don't have a verified Semester 1 fee" in answer["message_text"]


@pytest.mark.asyncio
async def test_updated_fee_amount_is_the_amount_returned_by_retrieval():
    session = _Session(courses=[_course()], fees=[_fee("48500.00", "VERIFIED")])
    answer = await answer_structured_question(session, uuid.uuid4(), "BCA Data Systems semester 1 fee")

    assert "₹48,500.00" in answer["message_text"]
    assert "Verified" in answer["message_text"]
    assert answer["is_verified"] is True


@pytest.mark.asyncio
async def test_category_fee_retrieval_displays_matching_category_and_component():
    fee = _fee("150.00")
    fee.student_category = "BOYS"
    fee.component_name = "Enrollment"
    session = _Session(courses=[_course()], fees=[fee])
    answer = await answer_structured_question(session, uuid.uuid4(), "BCA semester 1 fee for boys")
    query = str(session.statements[1])

    assert answer["is_verified"] is True
    assert "Category: Boys" in answer["message_text"]
    assert "Enrollment" in answer["message_text"]
    assert "150.00" in answer["message_text"]
    assert "student_category IN" in query


@pytest.mark.asyncio
async def test_category_sensitive_fee_without_category_requests_clarification():
    boys, girls = _fee("150.00"), _fee("100.00")
    boys.student_category, girls.student_category = "BOYS", "GIRLS"
    session = _Session(courses=[_course()], fees=[boys, girls])
    answer = await answer_structured_question(session, uuid.uuid4(), "BCA semester 1 fee")

    assert answer["is_verified"] is False
    assert "Which student category" in answer["message_text"]


@pytest.mark.asyncio
async def test_annual_fee_type_is_retrieved_without_semester_number():
    fee = _fee("1000.00")
    fee.semester_number, fee.fee_type, fee.component_name = None, "ANNUAL", "Tuition"
    session = _Session(courses=[_course()], fees=[fee])
    answer = await answer_structured_question(session, uuid.uuid4(), "BCA annual fee")

    assert answer["is_verified"] is True
    assert "Annual Fee" in answer["message_text"]


def test_academic_change_history_records_tenant_actor_action_and_payload():
    entries = []
    context = SimpleNamespace(
        session=SimpleNamespace(add=entries.append),
        college=SimpleNamespace(id=uuid.uuid4()),
        user=SimpleNamespace(id=uuid.uuid4()),
    )
    entity_id = uuid.uuid4()
    _history(context, "FEE", entity_id, "UPDATE", {"verification_status": "APPROVED"})

    assert len(entries) == 1
    assert isinstance(entries[0], AcademicChangeHistory)
    assert entries[0].college_id == context.college.id
    assert entries[0].changed_by_user_id == context.user.id
    assert entries[0].entity_id == entity_id
    assert entries[0].change_action == "UPDATE"
    assert entries[0].change_data == {"verification_status": "APPROVED"}

