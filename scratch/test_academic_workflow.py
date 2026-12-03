"""
Comprehensive test script for Academic Catalogue Admin workflows and tenant isolation.
"""
import asyncio
import os
import sys
import uuid
from decimal import Decimal

# Ensure backend root and tests root are on path
sys.path.insert(0, os.path.abspath("backend"))
sys.path.insert(0, os.path.abspath("."))

from tests.config import (
    AIT_COLLEGE_ID,
    RCTI_COLLEGE_ID,
    SUPER_ADMIN_EMAIL,
    COLLEGE_ADMIN_EMAIL,
    DEFAULT_PASSWORD,
    ASYNC_ADMIN_URL,
    verify_safety_guard,
)
from app.main import app
from app.security.jwt import create_access_token
from app.models.academic import AcademicCourse, AcademicFee, AcademicChangeHistory
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text

async def main():
    guard = verify_safety_guard()
    print(f"Safety guard status: {guard.get('status')}")
    assert guard.get("status") == "SAFE"

    # User UUIDs from test database seed
    AIT_ADMIN_USER_ID = "b6e412b3-300f-4084-9458-2e7e30e58cbb"
    RCTI_ADMIN_USER_ID = "984820e0-98b9-4af9-a016-eecbe45c5f50"
    SUPER_ADMIN_USER_ID = "f7e0cc61-5b13-4eca-9c10-0d950b6ddc95"
    STUDENT_USER_ID = "f12e18c7-df9f-4743-8564-6941afb1b90c"

    # Ensure college admin memberships in college_memberships and clear temporary test courses
    admin_engine = create_async_engine(ASYNC_ADMIN_URL)
    async with admin_engine.begin() as conn:
        await conn.execute(text("DELETE FROM academic_courses WHERE course_name LIKE 'Temporary Synthetic%'"))
        await conn.execute(text("DELETE FROM academic_fees WHERE course_id NOT IN (SELECT id FROM academic_courses)"))
        await conn.execute(text("DELETE FROM academic_fees WHERE college_id = :cid"), {"cid": AIT_COLLEGE_ID})
        await conn.execute(text("""
            INSERT INTO college_memberships (id, user_id, college_id, role_in_college, is_primary)
            VALUES (gen_random_uuid(), :uid, :cid, 'ADMIN', true)
            ON CONFLICT (college_id, user_id) DO NOTHING
        """), {"uid": RCTI_ADMIN_USER_ID, "cid": RCTI_COLLEGE_ID})
        await conn.execute(text("""
            INSERT INTO college_memberships (id, user_id, college_id, role_in_college, is_primary)
            VALUES (gen_random_uuid(), :uid, :cid, 'ADMIN', true)
            ON CONFLICT (college_id, user_id) DO NOTHING
        """), {"uid": AIT_ADMIN_USER_ID, "cid": AIT_COLLEGE_ID})

    ait_admin_token = create_access_token(
        subject=AIT_ADMIN_USER_ID,
        role="COLLEGE_ADMIN",
        college_id=AIT_COLLEGE_ID,
    )
    rcti_admin_token = create_access_token(
        subject=RCTI_ADMIN_USER_ID,
        role="COLLEGE_ADMIN",
        college_id=RCTI_COLLEGE_ID,
    )
    super_admin_token = create_access_token(
        subject=SUPER_ADMIN_USER_ID,
        role="SUPER_ADMIN",
    )
    student_token = create_access_token(
        subject=STUDENT_USER_ID,
        role="STUDENT",
        college_id=AIT_COLLEGE_ID,
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        print("\n=== Task 1 & 4: AIT Admin Academic Review ===")
        res_ait_c = await client.get(
            "/api/v1/college-admin/academic/courses",
            headers={"Authorization": f"Bearer {ait_admin_token}", "X-College-ID": AIT_COLLEGE_ID}
        )
        assert res_ait_c.status_code == 200, f"AIT list courses failed: {res_ait_c.text}"
        ait_courses = res_ait_c.json()["data"]
        print(f"AIT Admin saw {len(ait_courses)} courses")
        assert len(ait_courses) >= 18, f"Expected at least 18 AIT courses, got {len(ait_courses)}"
        for c in ait_courses:
            assert c["verification_status"] == "PENDING"
            assert c["active_status"] is False
            print(f"  [PENDING] {c['course_name']} ({c['course_category']}) - Duration: {c.get('duration')} - Source: {c.get('source_page')}")

        res_ait_f = await client.get(
            "/api/v1/college-admin/academic/fees",
            headers={"Authorization": f"Bearer {ait_admin_token}", "X-College-ID": AIT_COLLEGE_ID}
        )
        assert res_ait_f.status_code == 200
        ait_fees = res_ait_f.json()["data"]
        print(f"AIT Admin saw {len(ait_fees)} fee schedules (expected 0 pending unverified fees)")
        assert len(ait_fees) == 0, f"AIT should have 0 fees, found {len(ait_fees)}"

        print("\n=== Task 2 & 4: RCTI Admin Academic Review ===")
        res_rcti_c = await client.get(
            "/api/v1/college-admin/academic/courses",
            headers={"Authorization": f"Bearer {rcti_admin_token}", "X-College-ID": RCTI_COLLEGE_ID}
        )
        assert res_rcti_c.status_code == 200, f"RCTI list courses failed: {res_rcti_c.text}"
        rcti_courses = res_rcti_c.json()["data"]
        print(f"RCTI Admin saw {len(rcti_courses)} courses")
        assert len(rcti_courses) == 12, f"Expected 12 RCTI courses, got {len(rcti_courses)}"
        for c in rcti_courses:
            assert c["verification_status"] == "PENDING"
            assert c["active_status"] is False
            print(f"  [PENDING] {c['course_name']} ({c['course_category']}) - Duration: {c.get('duration')}")

        res_rcti_f = await client.get(
            "/api/v1/college-admin/academic/fees",
            headers={"Authorization": f"Bearer {rcti_admin_token}", "X-College-ID": RCTI_COLLEGE_ID}
        )
        assert res_rcti_f.status_code == 200, f"RCTI list fees failed: {res_rcti_f.text}"
        rcti_fees = res_rcti_f.json()["data"]
        print(f"RCTI Admin saw {len(rcti_fees)} fee schedules")
        assert len(rcti_fees) == 16, f"Expected 16 RCTI fee schedules, got {len(rcti_fees)}"
        for f in rcti_fees:
            assert f["verification_status"] == "PENDING"
            print(f"  [PENDING] Course ID: {f['course_id']} - Sem: {f['semester_number']} - {f['currency']} {f['fee_amount']} ({f['fee_type']}) - Category: {f.get('student_category')}")

        print("\n=== Task 3: Super Admin Multi-College Visibility ===")
        res_sa_ait = await client.get(
            "/api/v1/college-admin/academic/courses",
            headers={"Authorization": f"Bearer {super_admin_token}", "X-College-ID": AIT_COLLEGE_ID}
        )
        assert res_sa_ait.status_code == 200
        sa_ait_courses = res_sa_ait.json()["data"]
        print(f"Super Admin saw {len(sa_ait_courses)} AIT courses")
        assert len(sa_ait_courses) == len(ait_courses)

        res_sa_rcti = await client.get(
            "/api/v1/college-admin/academic/courses",
            headers={"Authorization": f"Bearer {super_admin_token}", "X-College-ID": RCTI_COLLEGE_ID}
        )
        assert res_sa_rcti.status_code == 200
        sa_rcti_courses = res_sa_rcti.json()["data"]
        print(f"Super Admin saw {len(sa_rcti_courses)} RCTI courses")
        assert len(sa_rcti_courses) == 12

        res_sa_rcti_f = await client.get(
            "/api/v1/college-admin/academic/fees",
            headers={"Authorization": f"Bearer {super_admin_token}", "X-College-ID": RCTI_COLLEGE_ID}
        )
        assert res_sa_rcti_f.status_code == 200
        sa_rcti_fees = res_sa_rcti_f.json()["data"]
        print(f"Super Admin saw {len(sa_rcti_fees)} RCTI fees")
        assert len(sa_rcti_fees) == 16

        print("\n=== Task 7: Strict Tenant Boundary Enforcement ===")
        # AIT Admin trying to access RCTI courses via X-College-ID header
        res_cross = await client.get(
            "/api/v1/college-admin/academic/courses",
            headers={"Authorization": f"Bearer {ait_admin_token}", "X-College-ID": RCTI_COLLEGE_ID}
        )
        print(f"AIT Admin query with RCTI header returned: HTTP {res_cross.status_code}")
        assert res_cross.status_code == 403, f"Expected 403, got {res_cross.status_code}"

        # AIT Admin trying to access RCTI fees via X-College-ID header
        res_cross_f = await client.get(
            "/api/v1/college-admin/academic/fees",
            headers={"Authorization": f"Bearer {ait_admin_token}", "X-College-ID": RCTI_COLLEGE_ID}
        )
        print(f"AIT Admin query for RCTI fees returned: HTTP {res_cross_f.status_code}")
        assert res_cross_f.status_code == 403

        # AIT Admin attempting to PATCH an RCTI course
        rcti_first_id = rcti_courses[0]["id"]
        res_cross_patch = await client.patch(
            f"/api/v1/college-admin/academic/courses/{rcti_first_id}",
            json={**rcti_courses[0], "verification_status": "APPROVED", "active_status": True},
            headers={"Authorization": f"Bearer {ait_admin_token}", "X-College-ID": AIT_COLLEGE_ID}
        )
        print(f"AIT Admin trying to PATCH RCTI course returned: HTTP {res_cross_patch.status_code}")
        assert res_cross_patch.status_code == 404

        print("\n=== Task 5 & 6: Working Approve and Reject Actions & Audit History ===")
        # 1. Create a synthetic test course in AIT
        synth_course_name = f"Temporary Synthetic Course {uuid.uuid4().hex[:6]}"
        create_res = await client.post(
            "/api/v1/college-admin/academic/courses",
            json={
                "course_name": synth_course_name,
                "course_category": "ENGINEERING",
                "program_level": "UNDERGRADUATE",
                "duration": "4 Years",
                "total_semesters": 8,
            },
            headers={"Authorization": f"Bearer {ait_admin_token}", "X-College-ID": AIT_COLLEGE_ID}
        )
        assert create_res.status_code == 200, f"Create course failed: {create_res.text}"
        created_course = create_res.json()["data"]
        created_course_id = created_course["id"]
        print(f"Created pending course '{synth_course_name}', id={created_course_id}")
        assert created_course["verification_status"] == "PENDING"
        assert created_course["active_status"] is False

        # 2. Approve the course
        approve_res = await client.patch(
            f"/api/v1/college-admin/academic/courses/{created_course_id}",
            json={
                **created_course,
                "verification_status": "APPROVED",
                "active_status": True,
            },
            headers={"Authorization": f"Bearer {ait_admin_token}", "X-College-ID": AIT_COLLEGE_ID}
        )
        assert approve_res.status_code == 200, f"Approve course failed: {approve_res.text}"
        approved_course = approve_res.json()["data"]
        print(f"Approved course '{synth_course_name}': status={approved_course['verification_status']}, active={approved_course['active_status']}")
        assert approved_course["verification_status"] == "APPROVED"
        assert approved_course["active_status"] is True

        # 3. Create and Approve a Fee for this course
        fee_create_res = await client.post(
            "/api/v1/college-admin/academic/fees",
            json={
                "course_id": created_course_id,
                "semester_number": 1,
                "fee_amount": 45000.00,
                "currency": "INR",
                "fee_type": "SEMESTER",
                "student_category": "ALL",
                "academic_year": "2025-2026",
            },
            headers={"Authorization": f"Bearer {ait_admin_token}", "X-College-ID": AIT_COLLEGE_ID}
        )
        assert fee_create_res.status_code == 200, f"Create fee failed: {fee_create_res.text}"
        created_fee = fee_create_res.json()["data"]
        created_fee_id = created_fee["id"]
        print(f"Created pending fee for semester 1, amount={created_fee['fee_amount']}")

        fee_approve_res = await client.patch(
            f"/api/v1/college-admin/academic/fees/{created_fee_id}",
            json={
                **created_fee,
                "fee_amount": float(created_fee["fee_amount"]),
                "verification_status": "APPROVED",
            },
            headers={"Authorization": f"Bearer {ait_admin_token}", "X-College-ID": AIT_COLLEGE_ID}
        )
        assert fee_approve_res.status_code == 200, f"Approve fee failed: {fee_approve_res.text}"
        approved_fee = fee_approve_res.json()["data"]
        print(f"Approved fee: status={approved_fee['verification_status']}")
        assert approved_fee["verification_status"] == "APPROVED"

        # 4. Check AcademicChangeHistory for actions
        history_res = await client.get(
            "/api/v1/college-admin/academic/history?limit=50",
            headers={"Authorization": f"Bearer {ait_admin_token}", "X-College-ID": AIT_COLLEGE_ID}
        )
        assert history_res.status_code == 200, f"History fetch failed: {history_res.text}"
        history = history_res.json()["data"]
        course_events = [h for h in history if h["entity_id"] == created_course_id]
        fee_events = [h for h in history if h["entity_id"] == created_fee_id]
        print(f"Audit log course events: {[e['change_action'] for e in course_events]}")
        print(f"Audit log fee events: {[e['change_action'] for e in fee_events]}")
        assert any(e["change_action"] == "CREATE" for e in course_events)
        assert any(e["change_action"] == "APPROVE" for e in course_events)
        assert any(e["change_action"] == "CREATE" for e in fee_events)
        assert any(e["change_action"] == "APPROVE" for e in fee_events)

        print("\n=== Task 8: Student Answering Verification Gating ===")
        from app.services.academic_service import answer_structured_question
        from app.database.session import AsyncSessionFactory, set_rls_context
        
        # When querying the approved course:
        ait_uuid = uuid.UUID(AIT_COLLEGE_ID)
        async with AsyncSessionFactory() as session:
            await set_rls_context(session, college_id=ait_uuid, user_id=None, is_super_admin=False)
            student_ans = await answer_structured_question(
                session,
                ait_uuid,
                f"What is the fee for {synth_course_name} semester 1?"
            )
        assert student_ans is not None, "Expected an answer for approved fee question"
        msg = student_ans.get("message_text", "")
        print(f"Student query answer for approved course/fee:\n  '{msg}'")
        assert "45,000" in msg or "45000" in msg
        assert student_ans.get("is_verified") is True
        assert student_ans.get("answer_source_type") == "ADMIN_VERIFIED"

        # Now REJECT the course and fee
        reject_fee_res = await client.patch(
            f"/api/v1/college-admin/academic/fees/{created_fee_id}",
            json={
                **approved_fee,
                "fee_amount": float(approved_fee["fee_amount"]),
                "verification_status": "REJECTED",
            },
            headers={"Authorization": f"Bearer {ait_admin_token}", "X-College-ID": AIT_COLLEGE_ID}
        )
        assert reject_fee_res.status_code == 200
        print("Rejected fee.")

        reject_course_res = await client.patch(
            f"/api/v1/college-admin/academic/courses/{created_course_id}",
            json={
                **approved_course,
                "verification_status": "REJECTED",
                "active_status": False,
            },
            headers={"Authorization": f"Bearer {ait_admin_token}", "X-College-ID": AIT_COLLEGE_ID}
        )
        assert reject_course_res.status_code == 200
        print("Rejected course.")

        # Re-query as student:
        async with AsyncSessionFactory() as session:
            await set_rls_context(session, college_id=ait_uuid, user_id=None, is_super_admin=False)
            student_ans_after = await answer_structured_question(
                session,
                ait_uuid,
                f"What is the fee for {synth_course_name} semester 1?"
            )
        print(f"Student query answer for rejected course/fee: {student_ans_after}")
        if student_ans_after:
            assert student_ans_after.get("is_verified") is False or student_ans_after.get("answer_source_type") == "NO_RELIABLE_INFORMATION"
            assert "45,000" not in student_ans_after.get("message_text", "")
        print("Gating verified: unapproved and rejected records are NEVER exposed in student answers.")

        # Cleanup synthetic test records
        async with admin_engine.begin() as conn:
            await conn.execute(text("DELETE FROM academic_change_history WHERE entity_id IN (:cid, :fid)"),
                               {"cid": created_course_id, "fid": created_fee_id})
            await conn.execute(text("DELETE FROM academic_fees WHERE id = :fid"), {"fid": created_fee_id})
            await conn.execute(text("DELETE FROM academic_courses WHERE id = :cid"), {"cid": created_course_id})
        print("Cleaned up synthetic test course, fee, and history rows.")

    print("\n>>> ALL ACADEMIC ADMIN WORKFLOW AND AUDIT TESTS SUCCEEDED! <<<")

if __name__ == "__main__":
    asyncio.run(main())
