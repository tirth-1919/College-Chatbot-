import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.database.session import AsyncSessionFactory, set_rls_context
from app.models.chat import ChatMessage, ChatSession, SavedChatAnswer
from app.repositories.chat_repository import ChatRepository
from tests.config import (
    AIT_COLLEGE_ID,
    ASYNC_ADMIN_URL,
    RCTI_COLLEGE_ID,
    assert_disposable_loopback_target,
    verify_safety_guard,
)


@pytest.mark.asyncio
async def test_saved_answers_are_persistent_user_and_tenant_scoped_and_removable():
    assert verify_safety_guard().get("status") == "SAFE"
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    other_college_id = uuid.UUID(RCTI_COLLEGE_ID)
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    session_id, message_id = uuid.uuid4(), uuid.uuid4()
    owner_id = None

    try:
        async with admin_engine.begin() as connection:
            owner_id = await connection.scalar(
                text(
                    """
                    SELECT user_id
                    FROM chat_sessions
                    WHERE college_id = :college_id AND user_id IS NOT NULL
                    ORDER BY updated_at DESC
                    LIMIT 1
                    """
                ),
                {"college_id": college_id},
            )
            if owner_id is None:
                pytest.skip("isolated AIT tenant has no signed-in session fixture")

            now = datetime.now(timezone.utc)
            await connection.execute(
                insert(ChatSession),
                {
                    "id": session_id,
                    "college_id": college_id,
                    "user_id": owner_id,
                    "visitor_token_hash": None,
                    "session_title": "isolated saved-answer RLS check",
                    "session_title_customized": False,
                    "language": "en",
                    "is_active": True,
                    "summary_message_count": 0,
                    "created_at": now,
                    "updated_at": now,
                },
            )
            await connection.execute(
                insert(ChatMessage),
                {
                    "id": message_id,
                    "session_id": session_id,
                    "sender_role": "assistant",
                    "message_text": "Approved local test answer.",
                    "is_verified": True,
                    "answer_source_type": "OFFICIAL_WEBSITE",
                    "source_citations": [],
                    "token_count": 4,
                    "created_at": now,
                },
            )

        async with AsyncSessionFactory() as app_session:
            async with app_session.begin():
                await set_rls_context(
                    app_session,
                    college_id=college_id,
                    user_id=owner_id,
                    is_super_admin=False,
                )
                repository = ChatRepository(app_session)
                saved = await repository.save_answer(owner_id, college_id, message_id)
                duplicate = await repository.save_answer(owner_id, college_id, message_id)
                assert duplicate.id == saved.id
                assert len(await repository.list_saved_answers(owner_id, college_id)) == 1
                assert await repository.list_saved_message_ids(
                    owner_id, college_id, session_id
                ) == {message_id}

        async with AsyncSessionFactory() as app_session:
            async with app_session.begin():
                await set_rls_context(
                    app_session,
                    college_id=college_id,
                    user_id=uuid.uuid4(),
                    is_super_admin=False,
                )
                visible = await app_session.execute(select(SavedChatAnswer))
                assert visible.scalars().all() == []

        async with AsyncSessionFactory() as app_session:
            async with app_session.begin():
                await set_rls_context(
                    app_session,
                    college_id=other_college_id,
                    user_id=owner_id,
                    is_super_admin=False,
                )
                visible = await app_session.execute(select(SavedChatAnswer))
                assert visible.scalars().all() == []

        async with AsyncSessionFactory() as app_session:
            async with app_session.begin():
                await set_rls_context(
                    app_session,
                    college_id=college_id,
                    user_id=owner_id,
                    is_super_admin=False,
                )
                with pytest.raises(DBAPIError):
                    async with app_session.begin_nested():
                        await ChatRepository(app_session).save_answer(
                            uuid.uuid4(), college_id, message_id
                        )
                assert await app_session.scalar(
                    select(func.count()).select_from(SavedChatAnswer)
                ) == 1
                await ChatRepository(app_session).unsave_answer(
                    owner_id, college_id, message_id
                )
                assert await ChatRepository(app_session).list_saved_answers(
                    owner_id, college_id
                ) == []
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM chat_sessions WHERE id = :session_id"),
                {"session_id": session_id},
            )
        await admin_engine.dispose()
