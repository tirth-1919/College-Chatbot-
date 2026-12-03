"""Focused tests for explicitly sourced, college-scoped admission deadlines."""
from datetime import date, timedelta
from types import SimpleNamespace
import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from app.api.v1.academic_admin import CourseInput
from app.api.v1.colleges import list_admission_deadlines
from app.models.academic import AcademicCourse


class _Scalars:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return _Scalars(self.rows)


def test_course_deadline_name_and_date_must_be_provided_together():
    with pytest.raises(ValidationError, match="provided together"):
        CourseInput(
            course_name="Computer Engineering",
            admission_deadline_name="Application close",
        )

    with pytest.raises(ValidationError, match="provided together"):
        CourseInput(
            course_name="Computer Engineering",
            admission_deadline=date.today() + timedelta(days=30),
        )

    payload = CourseInput(
        course_name="Computer Engineering",
        admission_deadline_name="  Application close  ",
        admission_deadline=date.today() + timedelta(days=30),
    )
    assert payload.admission_deadline_name == "Application close"


@pytest.mark.asyncio
async def test_public_deadline_feed_is_college_scoped_and_approval_gated(monkeypatch):
    college_id = uuid.uuid4()
    course = AcademicCourse(
        id=uuid.uuid4(),
        college_id=college_id,
        course_name="Computer Engineering",
        course_category="ENGINEERING",
        admission_deadline_name="Application close",
        admission_deadline=date.today() + timedelta(days=30),
        active_status=True,
        verification_status="APPROVED",
    )
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(id=college_id)),
        execute=AsyncMock(return_value=_Result([course])),
    )
    set_context = AsyncMock()
    monkeypatch.setattr("app.api.v1.colleges.set_rls_context", set_context)

    response = await list_admission_deadlines(
        college_id=college_id,
        current_user=None,
        session=session,
    )

    set_context.assert_awaited_once_with(
        session,
        college_id=college_id,
        user_id=None,
        is_super_admin=False,
    )
    statement = session.execute.call_args.args[0]
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "academic_courses.college_id" in sql
    assert "academic_courses.active_status" in sql
    assert "academic_courses.verification_status" in sql
    assert "academic_courses.admission_deadline >=" in sql
    assert response.success
    assert response.data[0].name == "Application close"
    assert response.data[0].course_name == "Computer Engineering"


@pytest.mark.asyncio
async def test_deadline_feed_rejects_unapproved_college_before_course_query(monkeypatch):
    college_id = uuid.uuid4()
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=None),
        execute=AsyncMock(),
    )
    monkeypatch.setattr(
        "app.api.v1.colleges.set_rls_context",
        AsyncMock(),
    )

    with pytest.raises(HTTPException) as error:
        await list_admission_deadlines(
            college_id=college_id,
            current_user=None,
            session=session,
        )

    assert error.value.status_code == 404
    session.execute.assert_not_awaited()
