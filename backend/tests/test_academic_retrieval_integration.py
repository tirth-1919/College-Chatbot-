"""Database-backed integration checks for tenant-scoped course and fee answers.

All seed rows use unique identifiers, are written only to the validated local
test database, and are removed in a finally block. Reads run through the same
least-privilege application session and RLS context as the API.
"""
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.database.session import AsyncSessionFactory, set_rls_context
from app.services.academic_service import answer_structured_question
from tests.config import (
    ASYNC_ADMIN_URL,
    AIT_COLLEGE_ID,
    RCTI_COLLEGE_ID,
    assert_disposable_loopback_target,
    verify_safety_guard,
)


@pytest.mark.asyncio
async def test_structured_academic_answers_use_local_records_and_respect_tenant_rls():
    assert verify_safety_guard().get("status") == "SAFE"
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")

    ait_id, rcti_id = uuid.UUID(AIT_COLLEGE_ID), uuid.UUID(RCTI_COLLEGE_ID)
    suffix = uuid.uuid4().hex[:10]
    bca_name = f"Bachelor of Computer Applications Integration {suffix}"
    mca_name = f"Master of Computer Applications Integration {suffix}"
    other_bca_name = f"BCA Applied Computing Integration {suffix}"
    category_course_name = f"BCA Category Fee Integration {suffix}"
    ait_bca, ait_mca, ait_ambiguous, ait_category = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    rcti_bca = uuid.uuid4()
    fee_rows = [uuid.uuid4() for _ in range(9)]
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)

    try:
        async with admin_engine.begin() as conn:
            for course_id, tenant_id, name, abbreviation in (
                (ait_bca, ait_id, bca_name, "BCA"),
                (ait_mca, ait_id, mca_name, "MCA"),
                (ait_ambiguous, ait_id, other_bca_name, "BCA"),
                (ait_category, ait_id, category_course_name, "BCA-CAT"),
                (rcti_bca, rcti_id, bca_name, "BCA"),
            ):
                await conn.execute(text("""
                    INSERT INTO academic_courses
                        (id, college_id, course_name, course_abbreviation, course_category,
                         active_status, verification_status)
                    VALUES (:id, :college_id, :course_name, :abbreviation, 'UNDERGRADUATE', true, 'APPROVED')
                """), {"id": course_id, "college_id": tenant_id, "course_name": name,
                      "abbreviation": abbreviation})

            fee_data = (
                (fee_rows[0], ait_id, ait_bca, 1, 51001, "SEMESTER", "2025-2026", "APPROVED", 2),
                (fee_rows[1], ait_id, ait_bca, 2, 52002, "SEMESTER", "2025-2026", "VERIFIED", 3),
                (fee_rows[2], ait_id, ait_bca, None, 63003, "TUITION", "2025-2026", "APPROVED", 4),
                (fee_rows[3], ait_id, ait_mca, 1, 74004, "SEMESTER", "2025-2026", "APPROVED", 5),
                (fee_rows[4], rcti_id, rcti_bca, 1, 99009, "SEMESTER", "2025-2026", "APPROVED", 6),
                (fee_rows[5], ait_id, ait_bca, 3, 88008, "SEMESTER", "2025-2026", "PENDING", 7),
                (fee_rows[6], ait_id, ait_bca, 1, 41000, "SEMESTER", "2024-2025", "APPROVED", 8),
                (fee_rows[7], ait_id, ait_category, 1, 150, "SEMESTER", "2025-2026", "APPROVED", 9),
                (fee_rows[8], ait_id, ait_category, 1, 100, "SEMESTER", "2025-2026", "APPROVED", 10),
            )
            for row_id, tenant_id, course_id, semester, amount, fee_type, year, status, page in fee_data:
                await conn.execute(text("""
                    INSERT INTO academic_fees
                        (id, college_id, course_id, semester_number, fee_amount, fee_type,
                         academic_year, verification_status, source_page, student_category, component_name)
                    VALUES (:id, :college_id, :course_id, :semester, :amount, :fee_type,
                            :year, :status, :page, :category, :component)
                """), {"id": row_id, "college_id": tenant_id, "course_id": course_id,
                      "semester": semester, "amount": amount, "fee_type": fee_type,
                      "year": year, "status": status, "page": page,
                      "category": "BOYS" if row_id == fee_rows[7] else "GIRLS" if row_id == fee_rows[8] else None,
                      "component": "Enrollment" if row_id in fee_rows[7:] else None})

        async with AsyncSessionFactory() as session:
            async with session.begin():
                await set_rls_context(session, college_id=ait_id, user_id=None, is_super_admin=False)

                listing = await answer_structured_question(
                    session, ait_id, "Which courses are available?"
                )
                assert bca_name in listing["message_text"]
                assert mca_name in listing["message_text"]
                assert other_bca_name in listing["message_text"]
                assert listing["is_verified"] is True
                assert listing["answer_source_type"] == "ADMIN_VERIFIED"
                assert {citation["title"] for citation in listing["source_citations"]} >= {
                    bca_name, mca_name, other_bca_name
                }

                sem1 = await answer_structured_question(session, ait_id, f"{bca_name} semester 1 fee 2025-2026")
                sem2 = await answer_structured_question(session, ait_id, f"{bca_name} semester 2 fee 2025-2026")
                tuition = await answer_structured_question(session, ait_id, f"{bca_name} tuition fee 2025-2026")
                assert "₹51,001.00" in sem1["message_text"] and "2025-2026" in sem1["message_text"]
                assert "₹52,002.00" in sem2["message_text"] and "Fee type: Semester" in sem2["message_text"]
                assert "₹63,003.00" in tuition["message_text"] and "Fee type: Tuition" in tuition["message_text"]
                for result in (sem1, sem2, tuition):
                    assert result["is_verified"] is True
                    assert result["answer_source_type"] == "ADMIN_VERIFIED"
                    assert result["source_citations"]
                    assert result["source_citations"][0]["source_type"] == "ADMIN_VERIFIED"
                assert sem1["source_citations"][0]["page_number"] == 2
                prior_year = await answer_structured_question(
                    session, ait_id, f"{bca_name} semester 1 fee 2024-2025"
                )
                assert "₹41,000.00" in prior_year["message_text"]
                assert "2024-2025" in prior_year["message_text"]
                unavailable_year = await answer_structured_question(
                    session, ait_id, f"{bca_name} semester 1 fee 2023-2024"
                )
                assert unavailable_year["is_verified"] is False
                assert "₹51,001.00" not in unavailable_year["message_text"]

                mca_fee = await answer_structured_question(session, ait_id, f"{mca_name} semester 1 fee")
                assert "₹74,004.00" in mca_fee["message_text"]

                boys_fee = await answer_structured_question(
                    session, ait_id, f"{category_course_name} semester 1 boys fee 2025-2026"
                )
                assert boys_fee["is_verified"] is True
                assert "Category: Boys" in boys_fee["message_text"]
                assert "Enrollment" in boys_fee["message_text"]
                assert "₹150.00" in boys_fee["message_text"]
                no_category = await answer_structured_question(
                    session, ait_id, f"{category_course_name} semester 1 fee 2025-2026"
                )
                assert no_category["is_verified"] is False
                assert "Which student category" in no_category["message_text"]

                unavailable = await answer_structured_question(session, ait_id, f"{bca_name} semester 3 fee")
                assert unavailable["is_verified"] is False
                assert unavailable["answer_source_type"] == "NO_RELIABLE_INFORMATION"
                assert "₹88,008" not in unavailable["message_text"]
                assert unavailable["source_citations"] == []

                missing_semester = await answer_structured_question(session, ait_id, f"{mca_name} fee")
                assert missing_semester["is_verified"] is False
                assert "Which semester or fee type" in missing_semester["message_text"]

                ambiguous = await answer_structured_question(session, ait_id, "BCA semester 1 fee")
                assert ambiguous["is_verified"] is False
                assert "more than one matching course" in ambiguous["message_text"]
                assert "won't guess a fee amount" in ambiguous["message_text"]

                missing_course = await answer_structured_question(
                    session, ait_id, "Bachelor of Robotics semester 1 fee"
                )
                assert missing_course["is_verified"] is False
                assert "can't provide a verified amount" in missing_course["message_text"]

                # Same course label in RCTI must remain invisible under AIT's RLS context.
                from app.models.academic import AcademicCourse
                from sqlalchemy import select
                cross_tenant = (await session.execute(select(AcademicCourse).where(
                    AcademicCourse.id == rcti_bca
                ))).scalar_one_or_none()
                assert cross_tenant is None

            async with session.begin():
                await set_rls_context(session, college_id=rcti_id, user_id=None, is_super_admin=False)
                rcti_answer = await answer_structured_question(
                    session, rcti_id, f"{bca_name} semester 1 fee 2025-2026"
                )
                assert "₹99,009.00" in rcti_answer["message_text"]
                assert rcti_answer["is_verified"] is True
                assert "₹51,001.00" not in rcti_answer["message_text"]
    finally:
        async with admin_engine.begin() as conn:
            await conn.execute(text("DELETE FROM academic_fees WHERE id = ANY(:ids)"), {"ids": fee_rows})
            await conn.execute(text("DELETE FROM academic_courses WHERE id = ANY(:ids)"), {
                "ids": [ait_bca, ait_mca, ait_ambiguous, ait_category, rcti_bca]
            })
        await admin_engine.dispose()
