"""Tenant-isolation checks for sampled answer-quality aggregates."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.database.session import AsyncSessionFactory, set_rls_context
from tests.config import (
    AIT_COLLEGE_ID,
    RCTI_COLLEGE_ID,
    ASYNC_ADMIN_URL,
    assert_disposable_loopback_target,
    verify_safety_guard,
)


@pytest.mark.asyncio
async def test_answer_quality_rows_are_isolated_by_tenant():
    assert verify_safety_guard().get("status") == "SAFE"
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")
    ait_id = uuid.UUID(AIT_COLLEGE_ID)
    rcti_id = uuid.UUID(RCTI_COLLEGE_ID)
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    evaluation_ids = [uuid.uuid4(), uuid.uuid4()]
    inserted = False

    try:
        async with admin_engine.connect() as connection:
            table_exists = await connection.scalar(
                text("SELECT to_regclass('public.answer_quality_evaluations') IS NOT NULL")
            )
            if not table_exists:
                pytest.skip("isolated test DB has not applied migration 036")

            source_rows = []
            for college_id in (ait_id, rcti_id):
                result = await connection.execute(
                    text(
                        """
                        SELECT chat_session.id AS session_id, message.id AS message_id
                        FROM chat_sessions AS chat_session
                        JOIN chat_messages AS message
                          ON message.session_id = chat_session.id
                        WHERE chat_session.college_id = :college_id
                          AND message.sender_role = 'assistant'
                          AND NOT EXISTS (
                              SELECT 1
                              FROM answer_quality_evaluations AS evaluation
                              WHERE evaluation.message_id = message.id
                          )
                        ORDER BY message.created_at DESC
                        LIMIT 1
                        """
                    ),
                    {"college_id": college_id},
                )
                row = result.first()
                if row is None:
                    pytest.skip("isolated tenant is missing an unused assistant message fixture")
                source_rows.append(row)

        async with admin_engine.begin() as connection:
            for evaluation_id, college_id, source in zip(
                evaluation_ids, (ait_id, rcti_id), source_rows
            ):
                await connection.execute(
                    text(
                        """
                        INSERT INTO answer_quality_evaluations (
                            id, college_id, session_id, message_id,
                            relevance_score, completeness_score,
                            evidence_support_score, evaluator_version
                        )
                        VALUES (
                            :id, :college_id, :session_id, :message_id,
                            70, 75, NULL, 'rls-integration-test'
                        )
                        """
                    ),
                    {
                        "id": evaluation_id,
                        "college_id": college_id,
                        "session_id": source.session_id,
                        "message_id": source.message_id,
                    },
                )
            inserted = True

        async with AsyncSessionFactory() as app_session:
            async with app_session.begin():
                await set_rls_context(
                    app_session,
                    college_id=ait_id,
                    user_id=uuid.uuid4(),
                    is_super_admin=False,
                )
                visible = await app_session.execute(
                    text(
                        """
                        SELECT id, college_id
                        FROM answer_quality_evaluations
                        WHERE id IN (CAST(:ait_id AS uuid), CAST(:rcti_id AS uuid))
                        """
                    ),
                    {"ait_id": evaluation_ids[0], "rcti_id": evaluation_ids[1]},
                )
                assert visible.all() == [(evaluation_ids[0], ait_id)]
    finally:
        if inserted:
            async with admin_engine.begin() as connection:
                await connection.execute(
                    text(
                        """
                        DELETE FROM answer_quality_evaluations
                        WHERE id IN (CAST(:ait_id AS uuid), CAST(:rcti_id AS uuid))
                        """
                    ),
                    {"ait_id": evaluation_ids[0], "rcti_id": evaluation_ids[1]},
                )
        await admin_engine.dispose()
