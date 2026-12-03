import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from app.api.v1.chat import find_similar_chat_questions
from app.repositories.chat_repository import ChatRepository
from app.services.question_similarity_service import (
    find_similar_previous_questions,
    question_similarity,
)


def test_question_similarity_matches_topic_with_different_question_wording():
    score = question_similarity(
        "When is the admission deadline?",
        "What is the deadline for admission?",
    )

    assert score >= 0.60


def test_question_similarity_handles_hindi_and_gujarati_punctuation_and_stopwords():
    gujarati_score = question_similarity(
        "પ્રવેશની સમયમર્યાદા ક્યારે છે?",
        "પ્રવેશ માટે સમયમર્યાદા શું છે?",
    )
    hindi_score = question_similarity(
        "प्रवेश की अंतिम तिथि कब है?",
        "प्रवेश की अंतिम तारीख क्या है?",
    )

    assert gujarati_score >= 0.60
    assert hindi_score >= 0.60


def test_question_similarity_rejects_short_or_unrelated_questions():
    assert question_similarity("fees", "fees structure") == 0.0
    assert question_similarity(
        "How can I apply for admission?",
        "What are the campus bus timings?",
    ) == 0.0


def test_suggestions_keep_best_match_per_session_and_include_archived_state():
    session_id = uuid.uuid4()
    archived_at = datetime.now(timezone.utc) - timedelta(days=1)
    created_at = datetime.now(timezone.utc)
    previous = [
        ("When is the admission deadline?", session_id, created_at, "Admissions", archived_at),
        ("What is the deadline for admission?", session_id, created_at, "Admissions", archived_at),
    ]

    suggestions = find_similar_previous_questions(
        "When is the admission deadline?",
        previous,
    )

    assert len(suggestions) == 1
    assert suggestions[0]["session_id"] == session_id
    assert suggestions[0]["archived_at"] == archived_at
    assert suggestions[0]["matched_question"] == previous[0][0]


def _request(college_id: uuid.UUID):
    request = MagicMock()
    request.headers.get.return_value = str(college_id)
    return request


@pytest.mark.asyncio
async def test_similar_question_endpoint_requires_a_student():
    request = _request(uuid.uuid4())
    with pytest.raises(HTTPException) as anonymous_error:
        await find_similar_chat_questions(
            uuid.uuid4(),
            SimpleNamespace(question="admission deadline please"),
            request,
            None,
            AsyncMock(),
        )
    assert anonymous_error.value.status_code == 401

    with pytest.raises(HTTPException) as admin_error:
        await find_similar_chat_questions(
            uuid.uuid4(),
            SimpleNamespace(question="admission deadline please"),
            request,
            SimpleNamespace(id=uuid.uuid4(), role="COLLEGE_ADMIN"),
            AsyncMock(),
        )
    assert admin_error.value.status_code == 403


@pytest.mark.asyncio
async def test_similar_question_endpoint_uses_only_owned_college_history():
    user_id, college_id, current_session_id, previous_session_id = (
        uuid.uuid4() for _ in range(4)
    )
    user = SimpleNamespace(id=user_id, role="STUDENT")
    current_session = SimpleNamespace(
        id=current_session_id,
        user_id=user_id,
        college_id=college_id,
    )
    archived_at = datetime.now(timezone.utc) - timedelta(days=1)
    repository = SimpleNamespace(
        get_session_summary=AsyncMock(return_value=current_session),
        list_previous_user_questions=AsyncMock(return_value=[
            (
                "When does the admission deadline end?",
                previous_session_id,
                datetime.now(timezone.utc),
                "Admission details",
                archived_at,
            )
        ]),
    )
    with (
        patch("app.api.v1.chat._set_chat_context", new=AsyncMock()),
        patch("app.api.v1.chat.ChatRepository", return_value=repository),
    ):
        response = await find_similar_chat_questions(
            current_session_id,
            SimpleNamespace(question="What is the admission deadline?"),
            _request(college_id),
            user,
            AsyncMock(),
        )

    repository.list_previous_user_questions.assert_awaited_once_with(
        user_id,
        college_id,
        current_session_id,
    )
    assert response.data[0].session_id == previous_session_id
    assert response.data[0].archived_at == archived_at


@pytest.mark.asyncio
async def test_similar_question_endpoint_rejects_unowned_current_session():
    user_id, college_id, current_session_id = (uuid.uuid4() for _ in range(3))
    repository = SimpleNamespace(
        get_session_summary=AsyncMock(return_value=SimpleNamespace(
            id=current_session_id,
            user_id=uuid.uuid4(),
            college_id=college_id,
        )),
        list_previous_user_questions=AsyncMock(),
    )
    with (
        patch("app.api.v1.chat._set_chat_context", new=AsyncMock()),
        patch("app.api.v1.chat.ChatRepository", return_value=repository),
        pytest.raises(HTTPException) as error,
    ):
        await find_similar_chat_questions(
            current_session_id,
            SimpleNamespace(question="admission deadline please"),
            _request(college_id),
            SimpleNamespace(id=user_id, role="STUDENT"),
            AsyncMock(),
        )

    assert error.value.status_code == 404
    repository.list_previous_user_questions.assert_not_awaited()


@pytest.mark.asyncio
async def test_similar_question_endpoint_rejects_a_session_from_another_college():
    user_id, college_id, other_college_id, current_session_id = (
        uuid.uuid4() for _ in range(4)
    )
    repository = SimpleNamespace(
        get_session_summary=AsyncMock(return_value=SimpleNamespace(
            id=current_session_id,
            user_id=user_id,
            college_id=other_college_id,
        )),
        list_previous_user_questions=AsyncMock(),
    )
    with (
        patch("app.api.v1.chat._set_chat_context", new=AsyncMock()),
        patch("app.api.v1.chat.ChatRepository", return_value=repository),
        pytest.raises(HTTPException) as error,
    ):
        await find_similar_chat_questions(
            current_session_id,
            SimpleNamespace(question="admission deadline please"),
            _request(college_id),
            SimpleNamespace(id=user_id, role="STUDENT"),
            AsyncMock(),
        )

    assert error.value.status_code == 404
    repository.list_previous_user_questions.assert_not_awaited()


@pytest.mark.asyncio
async def test_history_query_is_scoped_to_user_college_and_other_sessions():
    user_id, college_id, current_session_id = (uuid.uuid4() for _ in range(3))
    result = MagicMock()
    result.tuples.return_value.all.return_value = []
    session = SimpleNamespace(execute=AsyncMock(return_value=result))

    await ChatRepository(session).list_previous_user_questions(
        user_id,
        college_id,
        current_session_id,
    )

    statement = session.execute.await_args.args[0]
    compiled = statement.compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert "chat_sessions.user_id =" in sql
    assert "chat_sessions.college_id =" in sql
    assert "chat_sessions.id !=" in sql
    assert "chat_messages.sender_role =" in sql
    assert user_id in compiled.params.values()
    assert college_id in compiled.params.values()
    assert current_session_id in compiled.params.values()


@pytest.mark.asyncio
async def test_evidence_revalidation_query_requires_active_published_same_college_chunks():
    college_id, evidence_id = uuid.uuid4(), uuid.uuid4()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [evidence_id]
    session = SimpleNamespace(execute=AsyncMock(return_value=result))

    current_ids = await ChatRepository(session).list_current_knowledge_evidence_ids(
        college_id,
        {evidence_id},
    )

    statement = session.execute.await_args.args[0]
    compiled = statement.compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert "knowledge_chunks.college_id =" in sql
    assert "knowledge_chunks.status =" in sql
    assert "knowledge_chunks.is_active IS true" in sql
    assert any(
        evidence_id in value if isinstance(value, (list, tuple, set)) else value == evidence_id
        for value in compiled.params.values()
    )
    assert college_id in compiled.params.values()
    assert current_ids == {evidence_id}
