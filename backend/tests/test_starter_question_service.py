import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.api.v1 import chat as chat_api
from app.services import starter_question_service


@pytest.mark.asyncio
async def test_starter_questions_are_college_scoped_cached_and_derived_from_approved_topics():
    college_id = uuid.uuid4()
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = SimpleNamespace(
        all=MagicMock(
            return_value=[
                ("Admissions", "ADMISSION"),
                ("Fees and payment", "FEES"),
                ("Campus housing", "HOSTEL"),
            ]
        )
    )
    cache = SimpleNamespace(
        get=AsyncMock(return_value=None),
        set=AsyncMock(),
        aclose=AsyncMock(),
    )

    with patch.object(starter_question_service.Redis, "from_url", return_value=cache):
        questions = await starter_question_service.get_starter_questions(
            session, college_id, "North College", "en"
        )

    assert len(questions) == 3
    assert all("North College" in question for question in questions)
    assert any("Admissions" in question for question in questions)
    cache_key = f"chat:starter-questions:v1:{college_id}:en"
    cache.get.assert_awaited_once_with(cache_key)
    cache.set.assert_awaited_once()
    assert cache.set.await_args.args[0] == cache_key
    assert cache.set.await_args.kwargs["ex"] == starter_question_service._CACHE_TTL_SECONDS
    assert json.loads(cache.set.await_args.args[1]) == questions
    cache.aclose.assert_awaited_once()

    statement = str(session.execute.await_args.args[0].compile(dialect=postgresql.dialect()))
    assert "knowledge_chunks.college_id =" in statement
    assert "knowledge_chunks.status IN" in statement
    assert "knowledge_chunks.is_active IS true" in statement
    assert "knowledge_chunks.embedding IS NOT NULL" in statement


@pytest.mark.asyncio
async def test_cached_starter_questions_do_not_query_another_colleges_knowledge():
    college_id = uuid.uuid4()
    cached_questions = ["One?", "Two?", "Three?"]
    session = AsyncMock(spec=AsyncSession)
    cache = SimpleNamespace(
        get=AsyncMock(return_value=json.dumps(cached_questions)),
        set=AsyncMock(),
        aclose=AsyncMock(),
    )

    with patch.object(starter_question_service.Redis, "from_url", return_value=cache):
        questions = await starter_question_service.get_starter_questions(
            session, college_id, "North College", "gu"
        )

    assert questions == cached_questions
    cache.get.assert_awaited_once_with(
        f"chat:starter-questions:v1:{college_id}:gu"
    )
    session.execute.assert_not_awaited()
    cache.set.assert_not_awaited()


@pytest.mark.asyncio
async def test_starter_questions_return_empty_when_no_approved_topics_exist():
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = SimpleNamespace(all=MagicMock(return_value=[]))
    cache = SimpleNamespace(
        get=AsyncMock(return_value=None),
        set=AsyncMock(),
        aclose=AsyncMock(),
    )

    with patch.object(starter_question_service.Redis, "from_url", return_value=cache):
        questions = await starter_question_service.get_starter_questions(
            session, uuid.uuid4(), "North College", "hi"
        )

    assert questions == []
    cache.set.assert_not_awaited()


@pytest.mark.asyncio
async def test_starter_question_endpoint_sets_tenant_context_and_returns_questions():
    college_id = uuid.uuid4()
    questions = ["પ્રવેશ?", "ફી?", "હોસ્ટેલ?"]
    request = Request(
        {
            "type": "http",
            "headers": [(b"x-college-id", str(college_id).encode())],
        }
    )
    college = SimpleNamespace(id=college_id, name="North College")
    session = AsyncMock(spec=AsyncSession)
    repository = SimpleNamespace(get_by_id=AsyncMock(return_value=college))

    with (
        patch.object(chat_api, "_set_chat_context", new_callable=AsyncMock) as set_context,
        patch.object(chat_api, "CollegeRepository", return_value=repository),
        patch.object(
            chat_api,
            "get_starter_questions",
            new_callable=AsyncMock,
            return_value=questions,
        ) as service,
    ):
        response = await chat_api.get_college_starter_questions(
            request, "gu", None, session
        )

    set_context.assert_awaited_once_with(session, college_id, None)
    service.assert_awaited_once_with(session, college_id, college.name, "gu")
    assert response.success
    assert response.data is not None
    assert response.data.questions == questions


@pytest.mark.asyncio
async def test_starter_question_endpoint_rejects_missing_college():
    college_id = uuid.uuid4()
    request = Request(
        {
            "type": "http",
            "headers": [(b"x-college-id", str(college_id).encode())],
        }
    )
    session = AsyncMock(spec=AsyncSession)
    repository = SimpleNamespace(get_by_id=AsyncMock(return_value=None))

    with (
        patch.object(chat_api, "_set_chat_context", new_callable=AsyncMock),
        patch.object(chat_api, "CollegeRepository", return_value=repository),
        pytest.raises(chat_api.HTTPException) as exception,
    ):
        await chat_api.get_college_starter_questions(request, "en", None, session)

    assert exception.value.status_code == 404
