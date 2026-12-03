"""Local-database integration checks for durable unanswered review isolation."""
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.database.session import AsyncSessionFactory, set_rls_context
from tests.config import (
    AIT_COLLEGE_ID,
    COLLEGE_ADMIN_EMAIL,
    RCTI_COLLEGE_ID,
    ASYNC_ADMIN_URL,
    assert_disposable_loopback_target,
    verify_safety_guard,
)
from sqlalchemy.ext.asyncio import create_async_engine


@pytest.mark.asyncio
async def test_unanswered_question_review_tables_enforce_tenant_rls():
    assert verify_safety_guard().get("status") == "SAFE"
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")
    ait_id, rcti_id = uuid.UUID(AIT_COLLEGE_ID), uuid.UUID(RCTI_COLLEGE_ID)
    marker = uuid.uuid4().hex
    ait_key, rcti_key = uuid.uuid4().hex, uuid.uuid4().hex
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        async with admin_engine.connect() as conn:
            admin_id = await conn.scalar(text("select id from users where lower(email)=lower(:email)"), {"email": COLLEGE_ADMIN_EMAIL})
        if not admin_id:
            pytest.skip("isolated college admin fixture account is unavailable")

        async with AsyncSessionFactory() as app_session:
            async with app_session.begin():
                await set_rls_context(app_session, college_id=ait_id, user_id=admin_id, is_super_admin=False)
                await app_session.execute(text("""
                    insert into unanswered_question_reviews (id,college_id,question_key,question_text,status,reviewed_by_user_id)
                    values (:id,:college,:key,:question,'IN_REVIEW',:actor)
                """), {"id": uuid.uuid4(), "college": ait_id, "key": ait_key,
                      "question": f"AIT isolated review {marker}", "actor": admin_id})
                visible = (await app_session.execute(text("select college_id from unanswered_question_reviews where question_key=:key"), {"key": ait_key})).scalars().all()
                assert visible == [ait_id]
                with pytest.raises(DBAPIError):
                    async with app_session.begin_nested():
                        await app_session.execute(text("""
                            insert into unanswered_question_reviews (id,college_id,question_key,question_text,status)
                            values (:id,:college,:key,:question,'OPEN')
                        """), {"id": uuid.uuid4(), "college": rcti_id, "key": rcti_key,
                              "question": f"RCTI forbidden review {marker}"})

        async with admin_engine.begin() as conn:
            await conn.execute(text("delete from unanswered_question_reviews where question_key in (:ait,:rcti)"), {"ait": ait_key, "rcti": rcti_key})
    finally:
        await admin_engine.dispose()
