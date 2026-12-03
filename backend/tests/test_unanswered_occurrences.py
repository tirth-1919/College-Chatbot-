import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.requests import Request

from app.api.v1 import chat as chat_api
from app.models.chat import ChatSession
from app.models.user import User
from app.schemas.chat import SendMessageRequest
from app.services.unanswered_question_service import unanswered_question_key


def _request(college_id: uuid.UUID) -> Request:
    return Request(
        {
            "type": "http",
            "headers": [(b"x-college-id", str(college_id).encode())],
        }
    )


def _chat_session(user_id: uuid.UUID, college_id: uuid.UUID) -> ChatSession:
    return ChatSession(
        id=uuid.uuid4(),
        college_id=college_id,
        user_id=user_id,
        session_title="Admissions",
        session_title_customized=False,
        language="en",
        is_active=True,
    )


def _user(user_id: uuid.UUID) -> User:
    return User(
        id=user_id,
        email="student@example.test",
        hashed_password="not-a-real-password",
        full_name="Test Student",
        role="STUDENT",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("is_verified", [False, True])
async def test_chat_records_unverified_questions_only(is_verified: bool):
    user_id = uuid.uuid4()
    college_id = uuid.uuid4()
    chat_session = _chat_session(user_id, college_id)
    user = _user(user_id)
    messages = []

    async def save_message(message):
        if message.created_at is None:
            message.created_at = datetime.now(timezone.utc)
        messages.append(message)
        return message

    chat_repository = SimpleNamespace(
        get_session=AsyncMock(return_value=chat_session),
        create_message=AsyncMock(side_effect=save_message),
        record_unanswered_question=AsyncMock(),
        count_assistant_messages=AsyncMock(return_value=1),
    )
    rag_result = {
        "answer_text": "Answer based on the available sources.",
        "is_verified": is_verified,
        "answer_source_type": "ADMIN_VERIFIED" if is_verified else "NO_RELIABLE_INFORMATION",
        "source_citations": [],
        "token_count": 6,
        "model_used": None,
    }

    with (
        patch.object(chat_api, "_requested_college_id", return_value=college_id),
        patch.object(chat_api, "_set_chat_context", new_callable=AsyncMock),
        patch.object(chat_api, "set_rls_context", new_callable=AsyncMock),
        patch.object(chat_api, "set_chat_visitor_token", new_callable=AsyncMock),
        patch.object(chat_api, "ChatRepository", return_value=chat_repository),
        patch.object(
            chat_api,
            "CollegeRepository",
            return_value=SimpleNamespace(get_by_id=AsyncMock(return_value=SimpleNamespace(name="North College"))),
        ),
        patch.object(chat_api, "answer_structured_question", new_callable=AsyncMock, return_value=None),
        patch.object(chat_api.rag_service, "answer_question", new_callable=AsyncMock, return_value=rag_result),
    ):
        response = await chat_api.send_chat_message(
            chat_session.id,
            SendMessageRequest(message_text="How do I apply?", language="en"),
            _request(college_id),
            user,
            AsyncMock(),
            None,
        )

    assert response.success
    assert len(messages) == 2
    if is_verified:
        chat_repository.record_unanswered_question.assert_not_awaited()
    else:
        user_message = messages[0]
        chat_repository.record_unanswered_question.assert_awaited_once_with(
            college_id=college_id,
            session_id=chat_session.id,
            message_id=user_message.id,
            question_key=unanswered_question_key("How do I apply?"),
            question_text="How do I apply?",
        )


@pytest.mark.asyncio
async def test_unanswered_occurrence_repository_records_message_and_tenant():
    from app.repositories.chat_repository import ChatRepository

    database = MagicMock()
    database.flush = AsyncMock()
    session_id = uuid.uuid4()
    college_id = uuid.uuid4()
    message_id = uuid.uuid4()
    repository = ChatRepository(database)

    occurrence = await repository.record_unanswered_question(
        college_id=college_id,
        session_id=session_id,
        message_id=message_id,
        question_key=unanswered_question_key("How do I apply?"),
        question_text="How do I apply?",
    )

    assert occurrence.college_id == college_id
    assert occurrence.session_id == session_id
    assert occurrence.message_id == message_id
    assert occurrence.question_text == "How do I apply?"
    database.add.assert_called_once_with(occurrence)
    database.flush.assert_awaited_once()
