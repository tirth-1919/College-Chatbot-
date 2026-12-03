"""Persistence checks for rolling summaries in the isolated local database."""

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.database.session import AsyncSessionFactory, set_rls_context
from app.models.chat import ChatSession
from app.repositories.chat_repository import ChatRepository
from tests.config import (
    AIT_COLLEGE_ID,
    ASYNC_ADMIN_URL,
    assert_disposable_loopback_target,
    verify_safety_guard,
)


@pytest.mark.asyncio
async def test_summary_is_saved_tenant_scoped_and_rejects_stale_updates():
    assert verify_safety_guard().get("status") == "SAFE"
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    marker = f"summary-integration-{uuid.uuid4()}"
    session_id = None
    owner_id = None
    previous_summary = None
    previous_count = None

    try:
        async with admin_engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        """
                        SELECT id, user_id, conversation_summary, summary_message_count
                        FROM chat_sessions
                        WHERE college_id = :college_id
                          AND user_id IS NOT NULL
                        ORDER BY updated_at DESC
                        LIMIT 1
                        """
                    ),
                    {"college_id": college_id},
                )
            ).first()
            if row is None:
                pytest.skip("isolated AIT tenant has no signed-in chat-session fixture")
            session_id = row.id
            owner_id = row.user_id
            previous_summary = row.conversation_summary
            previous_count = row.summary_message_count

        async with AsyncSessionFactory() as app_session:
            async with app_session.begin():
                await set_rls_context(
                    app_session,
                    college_id=college_id,
                    user_id=owner_id,
                    is_super_admin=False,
                )
                repository = ChatRepository(app_session)
                assert await repository.save_conversation_summary(
                    session_id,
                    previous_count + 10,
                    marker,
                )
                assert not await repository.save_conversation_summary(
                    session_id,
                    previous_count + 5,
                    "stale summary must not overwrite newer progress",
                )

        async with AsyncSessionFactory() as app_session:
            async with app_session.begin():
                await set_rls_context(
                    app_session,
                    college_id=college_id,
                    user_id=owner_id,
                    is_super_admin=False,
                )
                result = await app_session.execute(
                    select(
                        ChatSession.conversation_summary,
                        ChatSession.summary_message_count,
                    ).where(ChatSession.id == session_id)
                )
                assert result.one() == (marker, previous_count + 10)
    finally:
        if session_id is not None:
            async with admin_engine.begin() as connection:
                await connection.execute(
                    text(
                        """
                        UPDATE chat_sessions
                        SET conversation_summary = :summary,
                            summary_message_count = :message_count
                        WHERE id = :session_id
                        """
                    ),
                    {
                        "summary": previous_summary,
                        "message_count": previous_count,
                        "session_id": session_id,
                    },
                )
        await admin_engine.dispose()
