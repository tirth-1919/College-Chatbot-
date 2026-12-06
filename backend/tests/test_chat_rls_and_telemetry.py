"""Phase 2.2 — Chat Message RLS Insert & Telemetry Persistence Tests.

Behavioural tests for the chat-message insert path and AI telemetry
persistence. No real database writes occur — every DB, AI, and RLS call is
mocked, matching the style of the existing backend test suite.

Coverage (mapped to the Phase 2.2 task list):

  1. User message insertion            — test_user_message_insertion_sets_tenant_context_first
  2. Assistant message insertion       — test_assistant_message_insertion_re_establishes_tenant_context
  3. NO_RELIABLE_INFORMATION insertion  — test_no_reliable_information_response_is_persisted
  4. Unauthorized session rejection     — test_unauthorized_nonexistent_session_rejected
  5. Cross-user session rejection       — test_cross_user_session_rejected
  6. Request/session tenant context      — test_send_message_reestablishes_session_tenant_context
  7. Missing tenant identifier rejection — test_no_insert_without_authoritative_tenant_context
  8. Transaction rollback & atomicity   — test_assistant_insert_failure_fails_whole_request
                                          + test_get_db_commits_on_success_rolls_back_on_error
  9. Telemetry event persistence        — test_telemetry_event_inserted_and_flushed
                                          + test_telemetry_persistence_failure_is_observable_not_silent
                                          + test_ai_provider_event_orm_maps_canonical_telemetry_table

RLS enforcement background
--------------------------
The currently deployed database policy is college-scoped. The proposed
Phase 3A.4 patch additionally requires the authenticated user to own the chat
session. These mocked tests verify request context and application ownership
checks; they do not prove the live PostgreSQL policy behavior.

``set_rls_context`` uses transaction-local settings. The isolated database
policy validation is still required before deploying the proposed SQL patch.
"""

import contextlib
import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.api.v1.chat import (
    create_chat_session,
    get_optional_chat_user,
    get_session_history,
    list_chat_sessions,
    send_chat_message,
)
from app.core.config import settings
from app.database import session as db_session_module
from app.models.ai import AIProviderEvent
from app.repositories.chat_repository import ChatRepository
from app.schemas.chat import ChatMessageResponse, CreateSessionRequest, SendMessageRequest

TEST_VISITOR_TOKEN = "test-anonymous-session-capability"


def test_chat_response_does_not_expose_provider_switch_reasons():
    response = ChatMessageResponse.model_construct(
        fallback_reason="GEMINI model error followed by OPENAI failover"
    )

    assert "fallback_reason" not in response.model_dump()


def test_chat_response_hides_internal_evidence_chunk_ids():
    response = ChatMessageResponse.model_validate({
        "id": uuid.uuid4(),
        "session_id": uuid.uuid4(),
        "sender_role": "assistant",
        "message_text": "Verified answer",
        "is_verified": True,
        "answer_source_type": "OFFICIAL_WEBSITE",
        "source_citations": [{
            "title": "Admissions",
            "evidence_chunk_ids": [str(uuid.uuid4())],
        }],
        "token_count": 2,
        "created_at": datetime.now(timezone.utc),
    })

    assert response.source_citations == [{"title": "Admissions"}]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_chat_session(
    college_id, user_id=None, title="New Conversation", language="en", messages=None
):
    """A lightweight stand-in for ChatSession used only to feed the handler."""
    cs = MagicMock()
    cs.college_id = college_id
    cs.user_id = user_id
    cs.visitor_token_hash = (
        hashlib.sha256(TEST_VISITOR_TOKEN.encode("utf-8")).hexdigest()
        if user_id is None else None
    )
    cs.session_title = title
    cs.language = language
    cs.messages = messages or []
    return cs


def make_user(uid, role="STUDENT"):
    u = MagicMock()
    u.id = uid
    u.role = role
    return u


def _rag_result(*, provider="GEMINI", source_type="OFFICIAL_WEBSITE", verified=True):
    return {
        "answer_text": "According to the official college records, ...",
        "is_verified": verified,
        "answer_source_type": source_type,
        "source_citations": [],
        "token_count": 30,
        "model_used": "gemini-1.5-flash",
        "answer_mode": "COLLEGE_KNOWLEDGE",
        "actual_provider": provider,
        "actual_model": "gemini-1.5-flash",
        "fallback_reason": None,
        "attempt_count": 1,
        "request_duration_ms": 450,
    }


_NO_RELIABLE_RAG_RESULT = {
    "answer_text": "I'm temporarily unable to generate a response. All AI providers are unavailable.",
    "is_verified": False,
    "answer_source_type": "NO_RELIABLE_INFORMATION",
    "source_citations": [],
    "token_count": 0,
    "model_used": "none",
    "answer_mode": "UNAVAILABLE",
    "actual_provider": "UNAVAILABLE",
    "actual_model": "none",
    "fallback_reason": "all providers exhausted",
    "attempt_count": 3,
    "request_duration_ms": 900,
}


@contextlib.contextmanager
def _chat_env(*, chat_session, rag_result, college_header=None,
              get_session_returns="SENTINEL", create_side_effect=None,
              assistant_count=1):
    """Patches every DB / AI / RLS dependency of send_chat_message.

    Yields a namespace carrying an ordered call log plus the individual mocks.
    The call log records ("set_rls_context", kwargs) and ("create_message", msg)
    in execution order so tests can assert ordering and authority.
    """
    log = {"calls": []}

    async def _rls(*args, **kwargs):
        log["calls"].append(("set_rls_context", kwargs))

    set_rls_mock = AsyncMock(side_effect=_rls)

    async def _default_persist(message):
        # Real flush() would apply the created_at Python default; emulate it so
        # ChatMessageResponse.model_validate(...) succeeds on the return.
        if getattr(message, "created_at", None) is None:
            message.created_at = datetime.now(timezone.utc)
        return message

    user_create = create_side_effect or _default_persist

    async def create_wrapper(message):
        # Centralised logging: a completed insert is recorded; a raising
    # side_effect propagates without appending, so a failed insert is not
        # counted as persisted.
        result = await user_create(message)
        log["calls"].append(("create_message", message))
        return result

    create_mock = AsyncMock(side_effect=create_wrapper)
    update_mock = AsyncMock(return_value=chat_session)
    gs_returns = chat_session if get_session_returns == "SENTINEL" else get_session_returns
    get_session_mock = AsyncMock(return_value=gs_returns)
    college_mock = MagicMock()
    get_college_mock = AsyncMock(return_value=college_mock)
    record_unanswered_mock = AsyncMock()

    rag_mock = MagicMock()
    rag_mock.answer_question = AsyncMock(return_value=rag_result)

    request = MagicMock()
    request.headers.get.return_value = (
        college_header
        if college_header is not None
        else str(chat_session.college_id) if chat_session is not None else None
    )
    request.state.college_id = (
        chat_session.college_id if chat_session is not None else None
    )

    session = AsyncMock()

    async def _validate_user_college(_service, _user, college_id, **kwargs):
        return SimpleNamespace(id=college_id)

    async def _validate_college(_service, college_id):
        return SimpleNamespace(id=college_id)

    with patch("app.api.v1.chat.set_rls_context", set_rls_mock), \
            patch("app.services.tenant_service.TenantService.validate_user_access_to_college",
                  new=_validate_user_college), \
            patch("app.services.tenant_service.TenantService.get_active_college",
                  new=_validate_college), \
            patch("app.api.v1.chat.ChatRepository.create_message", create_mock), \
            patch("app.api.v1.chat.ChatRepository.record_unanswered_question",
                  record_unanswered_mock), \
            patch("app.api.v1.chat.ChatRepository.count_assistant_messages",
                  new=AsyncMock(return_value=assistant_count)), \
            patch("app.api.v1.chat.ChatRepository.update_session", update_mock), \
            patch("app.api.v1.chat.ChatRepository.get_session", get_session_mock), \
            patch("app.api.v1.chat.CollegeRepository.get_by_id", get_college_mock), \
            patch("app.api.v1.chat.answer_structured_question", new=AsyncMock(return_value=None)), \
            patch("app.api.v1.chat.rag_service", rag_mock), \
            patch("app.api.v1.chat.should_sample_answer_quality", return_value=False):
        yield SimpleNamespace(
            log=log, set_rls=set_rls_mock, create=create_mock, update=update_mock,
            get_session=get_session_mock, get_college=get_college_mock, rag=rag_mock,
            record_unanswered=record_unanswered_mock,
            college=college_mock, request=request, session=session,
        )


def _create_messages(env):
    return [m for tag, m in env.log["calls"] if tag == "create_message"]


def _rls_kwargs(env):
    return [kw for tag, kw in env.log["calls"] if tag == "set_rls_context"]


def _rls_before(env, n=0):
    """kwargs of the set_rls_context call immediately preceding the n-th
    create_message call, or None if there isn't one."""
    calls = env.log["calls"]
    create_indices = [i for i, (tag, _) in enumerate(calls) if tag == "create_message"]
    if n >= len(create_indices):
        return None
    for j in range(create_indices[n] - 1, -1, -1):
        if calls[j][0] == "set_rls_context":
            return calls[j][1]
    return None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("header_college_id", "state_college_id"),
    [
        (None, None),
        (None, "00000000-0000-0000-0000-000000000002"),
        ("not-a-uuid", None),
        ("00000000-0000-0000-0000-000000000001", None),
    ],
)
async def test_chat_session_creation_rejects_missing_invalid_or_mismatched_tenant(
    header_college_id, state_college_id
):
    """Creation must use the same validated tenant context as later session reads."""
    request = MagicMock()
    request.headers.get.return_value = header_college_id
    request.state.college_id = state_college_id

    req = CreateSessionRequest(
        college_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
        session_title="Tenant consistency test",
        language="en",
    )

    with pytest.raises(HTTPException) as exc_info:
        await create_chat_session(
            req,
            request,
            current_user=None,
            session=AsyncMock(),
        )

    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_chat_optional_auth_does_not_downgrade_invalid_bearer_to_anonymous():
    with patch(
        "app.api.v1.chat.get_current_user",
        new=AsyncMock(return_value=None),
    ):
        request = MagicMock()
        request.headers.get.return_value = None
        request.cookies.get.return_value = None
        assert await get_optional_chat_user(request, None, AsyncMock()) is None

        request.headers.get.return_value = "Bearer invalid"
        with pytest.raises(HTTPException) as exc_info:
            await get_optional_chat_user(
                request,
                HTTPAuthorizationCredentials(scheme="Bearer", credentials="invalid"),
                AsyncMock(),
            )

    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_chat_optional_auth_resolves_http_only_access_cookie():
    request = MagicMock()
    request.headers.get.return_value = None
    request.cookies.get.return_value = "cookie-session"
    session = AsyncMock()
    user = make_user(uuid.uuid4())
    resolver = AsyncMock(return_value=user)

    with patch("app.api.v1.chat.get_current_user", new=resolver):
        resolved = await get_optional_chat_user(request, None, session)

    assert resolved is user
    resolver.assert_awaited_once_with(None, session, request)


@pytest.mark.asyncio
async def test_chat_optional_auth_rejects_invalid_access_cookie():
    request = MagicMock()
    request.headers.get.return_value = None
    request.cookies.get.return_value = "expired-cookie"
    resolver = AsyncMock(
        side_effect=HTTPException(status_code=401, detail="Invalid access token.")
    )

    with patch("app.api.v1.chat.get_current_user", new=resolver):
        with pytest.raises(HTTPException) as exc_info:
            await get_optional_chat_user(request, None, AsyncMock())

    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_chat_optional_auth_rejects_non_bearer_authorization_header():
    request = MagicMock()
    request.headers.get.return_value = "Basic invalid"
    request.cookies.get.return_value = None
    with pytest.raises(HTTPException) as exc_info:
        await get_optional_chat_user(request, None, AsyncMock())

    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_commit", [False, True])
async def test_chat_session_creation_returns_only_after_commit(fail_commit):
    college_id = uuid.uuid4()
    request = MagicMock()
    request.headers.get.return_value = str(college_id)
    req = CreateSessionRequest(college_id=college_id, session_title="Commit test")
    session = AsyncMock()
    persisted_ids = []
    if fail_commit:
        session.commit.side_effect = RuntimeError("commit failed")

    async def persist(chat_session, **kwargs):
        now = datetime.now(timezone.utc)
        chat_session.created_at = now
        chat_session.updated_at = now
        persisted_ids.append(chat_session.id)
        return chat_session

    with patch(
        "app.api.v1.chat.TenantService.get_active_college",
        new=AsyncMock(return_value=SimpleNamespace(id=college_id)),
    ), patch(
        "app.api.v1.chat._set_chat_context",
        new=AsyncMock(return_value=(SimpleNamespace(id=college_id), False)),
    ), patch(
        "app.api.v1.chat.ChatRepository.create_session",
        new=AsyncMock(side_effect=persist),
    ):
        if fail_commit:
            with pytest.raises(RuntimeError, match="commit failed"):
                await create_chat_session(req, request, None, session)
        else:
            response = await create_chat_session(req, request, None, session)
            assert response.data.id == persisted_ids[0]
            assert response.data.college_id == college_id
            assert response.data.visitor_token

    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_anonymous_session_creation_sets_tenant_and_visitor_context_before_insert():
    college_id = uuid.UUID("11111111-1111-1111-1111-111111111111")
    request = MagicMock()
    request.headers.get.return_value = str(college_id)
    req = CreateSessionRequest(college_id=college_id)
    session = AsyncMock()
    events = []
    persisted_sessions = []

    async def record_tenant_context(*args, **kwargs):
        events.append("tenant_context")

    async def record_visitor_context(*args, **kwargs):
        events.append("visitor_context")

    async def persist_chat_session(chat_session, **kwargs):
        events.append("insert")
        persisted_sessions.append(chat_session)
        now = datetime.now(timezone.utc)
        chat_session.created_at = now
        chat_session.updated_at = now
        return chat_session

    with (
        patch(
            "app.api.v1.chat.TenantService.get_active_college",
            new=AsyncMock(return_value=SimpleNamespace(id=college_id)),
        ),
        patch(
            "app.api.v1.chat.set_rls_context",
            new=AsyncMock(side_effect=record_tenant_context),
        ) as set_tenant_context,
        patch(
            "app.api.v1.chat.set_chat_visitor_token",
            new=AsyncMock(side_effect=record_visitor_context),
        ) as set_visitor_context,
        patch(
            "app.api.v1.chat.ChatRepository.create_session",
            new=AsyncMock(side_effect=persist_chat_session),
        ),
    ):
        response = await create_chat_session(req, request, None, session)

    created = persisted_sessions[0]
    assert events == ["tenant_context", "visitor_context", "insert"]
    assert set_tenant_context.await_args.kwargs == {
        "college_id": college_id,
        "user_id": None,
        "is_super_admin": False,
    }
    visitor_token = set_visitor_context.await_args.args[1]
    assert visitor_token == response.data.visitor_token
    assert created.user_id is None
    assert created.visitor_token_hash == hashlib.sha256(
        visitor_token.encode("utf-8")
    ).hexdigest()


@pytest.mark.asyncio
async def test_authenticated_session_creation_uses_user_and_validated_tenant_context():
    college_id = uuid.UUID("11111111-1111-1111-1111-111111111111")
    user = make_user(uuid.uuid4())
    user.college_id = None
    request = MagicMock()
    request.headers.get.return_value = str(college_id)
    req = CreateSessionRequest(college_id=college_id)
    session = AsyncMock()
    persisted = []

    async def persist_chat_session(chat_session, **kwargs):
        now = datetime.now(timezone.utc)
        chat_session.created_at = now
        chat_session.updated_at = now
        persisted.append(chat_session)
        return chat_session

    with (
        patch(
            "app.api.v1.chat.TenantService.validate_user_access_to_college",
            new=AsyncMock(return_value=SimpleNamespace(id=college_id)),
        ) as validate_access,
        patch("app.api.v1.chat.set_rls_context", new_callable=AsyncMock) as set_rls,
        patch("app.api.v1.chat.set_chat_visitor_token", new_callable=AsyncMock) as set_visitor,
        patch(
            "app.api.v1.chat.ChatRepository.create_session",
            new=AsyncMock(side_effect=persist_chat_session),
        ) as create_session,
    ):
        response = await create_chat_session(req, request, user, session)

    assert response.data.user_id == user.id
    assert response.data.visitor_token is None
    assert persisted[0].user_id == user.id
    assert persisted[0].college_id == college_id
    set_rls.assert_awaited_once_with(
        session,
        college_id=college_id,
        user_id=user.id,
        is_super_admin=False,
    )
    set_visitor.assert_awaited_once_with(session, None)
    validate_access.assert_awaited_once_with(
        user, college_id, allow_public_student_access=True
    )
    assert create_session.await_args.kwargs == {
        "actor_role": "STUDENT",
        "membership_verified": False,
    }


@pytest.mark.asyncio
async def test_unassigned_student_can_create_public_chat_session():
    college_id = uuid.uuid4()
    user = make_user(uuid.uuid4())
    user.college_id = None
    request = MagicMock()
    request.headers.get.return_value = str(college_id)
    req = CreateSessionRequest(college_id=college_id)
    session = AsyncMock()
    persisted = []

    async def persist_chat_session(chat_session, **kwargs):
        now = datetime.now(timezone.utc)
        chat_session.created_at = now
        chat_session.updated_at = now
        persisted.append(chat_session)
        return chat_session

    with (
        patch(
            "app.api.v1.chat.TenantService.validate_user_access_to_college",
            new=AsyncMock(return_value=SimpleNamespace(id=college_id)),
        ) as validate_access,
        patch("app.api.v1.chat.set_rls_context", new_callable=AsyncMock),
        patch("app.api.v1.chat.set_chat_visitor_token", new_callable=AsyncMock),
        patch(
            "app.api.v1.chat.ChatRepository.create_session",
            new=AsyncMock(side_effect=persist_chat_session),
        ) as create_session,
    ):
        response = await create_chat_session(req, request, user, session)

    assert response.data.user_id == user.id
    assert response.data.college_id == college_id
    assert persisted[0].user_id == user.id
    validate_access.assert_awaited_once_with(
        user, college_id, allow_public_student_access=True
    )
    assert create_session.await_args.kwargs == {
        "actor_role": "STUDENT",
        "membership_verified": False,
    }


@pytest.mark.asyncio
async def test_chat_repository_checkpoint_logs_safe_authenticated_context(caplog):
    college_id = uuid.uuid4()
    user_id = uuid.uuid4()
    visitor_hash = hashlib.sha256(TEST_VISITOR_TOKEN.encode("utf-8")).hexdigest()
    chat_session = MagicMock()
    chat_session.college_id = college_id
    chat_session.user_id = user_id
    chat_session.visitor_token_hash = visitor_hash
    connection = MagicMock()
    transaction = object()
    result = MagicMock()
    result.mappings.return_value.one.return_value = {
        "resolved_tenant_id": college_id,
        "resolved_user_id": user_id,
        "database_backend_pid": 123,
        "visitor_context_present": False,
        "visitor_hash_matches": True,
    }
    session = AsyncMock()
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.connection = AsyncMock(return_value=connection)
    session.sync_session = MagicMock()
    session.sync_session.get_transaction.return_value = transaction
    session.sync_session.in_transaction.return_value = True
    session.execute = AsyncMock(return_value=result)

    caplog.set_level(logging.INFO, logger="college_chatbot.repositories.chat")
    await ChatRepository(session).create_session(
        chat_session,
        actor_role="STUDENT",
        membership_verified=True,
    )

    assert (
        f"tenant_context=VALID resolved_tenant_id={college_id} "
        "visitor_context=MISSING visitor_hash=MATCH"
    ) in caplog.text
    assert "authenticated_user_id_present=True" in caplog.text
    assert "authenticated_role=STUDENT" in caplog.text
    assert f"selected_tenant_id={college_id}" in caplog.text
    assert "membership_status=VERIFIED" in caplog.text
    assert "tenant_context_set=YES" in caplog.text
    assert f"resolved_user_id={user_id}" in caplog.text
    assert "db_connection_continuity=SAME" in caplog.text
    assert "db_transaction_continuity=SAME" in caplog.text
    assert "expected_insert_branch=AUTHENTICATED_USER" in caplog.text
    assert TEST_VISITOR_TOKEN not in caplog.text
    assert visitor_hash not in caplog.text


@pytest.mark.asyncio
async def test_chat_history_rejects_a_session_from_another_tenant():
    ait_id = uuid.uuid4()
    rcti_session = make_chat_session(college_id=uuid.uuid4(), user_id=None)

    with _chat_env(
        chat_session=rcti_session,
        rag_result=_rag_result(),
        college_header=str(ait_id),
    ) as env:
        with pytest.raises(HTTPException) as exc_info:
            await get_session_history(
                uuid.uuid4(),
                env.request,
                None,
                env.session,
                visitor_token=TEST_VISITOR_TOKEN,
            )

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_chat_session_list_requires_matching_header_and_query_tenant():
    request = MagicMock()
    request.headers.get.return_value = str(uuid.uuid4())

    with pytest.raises(HTTPException) as exc_info:
        await list_chat_sessions(
            request,
            college_id=uuid.uuid4(),
            current_user=make_user(uuid.uuid4()),
            session=AsyncMock(),
        )

    assert exc_info.value.status_code == 400


# ---------------------------------------------------------------------------
# 1. User message insertion
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_user_message_insertion_sets_tenant_context_first():
    """The user message is inserted only after an authoritative tenant context
    (from the DB-fetched chat_sessions row) has been set."""
    college_id = uuid.uuid4()
    chat_session = make_chat_session(college_id=college_id, user_id=None)

    with _chat_env(chat_session=chat_session, rag_result=_rag_result()) as env:
        req = SendMessageRequest(message_text="What is the tuition fee?")
        await send_chat_message(
            uuid.uuid4(), req, env.request, None, env.session,
            visitor_token=TEST_VISITOR_TOKEN,
        )

    creates = _create_messages(env)
    assert len(creates) == 2
    user_msg = creates[0]
    assert user_msg.sender_role == "user"
    assert user_msg.message_text == "What is the tuition fee?"
    assert user_msg.answer_source_type == "NO_RELIABLE_INFORMATION"

    ctx = _rls_before(env, 0)
    assert ctx is not None, "user message inserted without a preceding set_rls_context"
    assert ctx["college_id"] == college_id          # authoritative, DB-fetched
    assert ctx["user_id"] is None                    # anonymous session


# ---------------------------------------------------------------------------
# 2. Assistant message insertion
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_assistant_message_insertion_re_establishes_tenant_context():
    """Tenant context is re-established immediately before the assistant
    insert, so the WITH CHECK on p_chat_messages_tenant passes even though the
    long-running RAG call sat between the two inserts."""
    college_id = uuid.uuid4()
    user_id = uuid.uuid4()
    chat_session = make_chat_session(college_id=college_id, user_id=user_id)

    with _chat_env(chat_session=chat_session, rag_result=_rag_result()) as env:
        req = SendMessageRequest(message_text="Admission process?")
        await send_chat_message(uuid.uuid4(), req, env.request,
                                 make_user(user_id, "STUDENT"), env.session)

    creates = _create_messages(env)
    assistant_msg = creates[1]
    assert assistant_msg.sender_role == "assistant"
    assert assistant_msg.actual_provider == "GEMINI"
    assert assistant_msg.answer_source_type == "OFFICIAL_WEBSITE"

    ctx = _rls_before(env, 1)
    assert ctx is not None, "assistant message inserted without a preceding set_rls_context"
    assert ctx["college_id"] == college_id
    assert ctx["user_id"] == user_id


@pytest.mark.asyncio
async def test_send_reuses_prior_answer_only_after_current_evidence_check():
    college_id = uuid.uuid4()
    user_id = uuid.uuid4()
    evidence_id = uuid.uuid4()
    prior_time = datetime.now(timezone.utc)
    prior_question = SimpleNamespace(
        id=uuid.uuid4(),
        sender_role="user",
        message_text="When is the admission deadline?",
        created_at=prior_time,
    )
    prior_answer = SimpleNamespace(
        id=uuid.uuid4(),
        sender_role="assistant",
        message_text="The verified deadline is listed on the admissions page.",
        created_at=prior_time + timedelta(seconds=1),
        is_verified=True,
        answer_source_type="OFFICIAL_WEBSITE",
        source_citations=[{
            "title": "Admissions",
            "evidence_chunk_ids": [str(evidence_id)],
        }],
        token_count=12,
        model_used="gemini-1.5-flash",
        actual_model="gemini-1.5-flash",
    )
    chat_session = make_chat_session(
        college_id=college_id,
        user_id=user_id,
        messages=[prior_question, prior_answer],
    )

    with _chat_env(chat_session=chat_session, rag_result=_rag_result()) as env, patch(
        "app.api.v1.chat.ChatRepository.list_current_knowledge_evidence_ids",
        new=AsyncMock(return_value={evidence_id}),
    ) as evidence_check:
        response = await send_chat_message(
            uuid.uuid4(),
            SendMessageRequest(message_text="What is the deadline for admission?"),
            env.request,
            make_user(user_id, "STUDENT"),
            env.session,
        )

    assistant_msg = _create_messages(env)[1]
    evidence_check.assert_awaited_once_with(college_id, {evidence_id})
    env.rag.answer_question.assert_not_awaited()
    env.record_unanswered.assert_not_awaited()
    assert assistant_msg.message_text == prior_answer.message_text
    assert assistant_msg.answer_mode == "REUSED_VERIFIED"
    assert assistant_msg.actual_provider == "VERIFIED_REUSE"
    assert response.data.answer_mode == "REUSED_VERIFIED"
    assert "evidence_chunk_ids" not in response.data.source_citations[0]


@pytest.mark.asyncio
async def test_send_generates_a_new_answer_when_prior_evidence_is_stale():
    college_id = uuid.uuid4()
    user_id = uuid.uuid4()
    evidence_id = uuid.uuid4()
    prior_time = datetime.now(timezone.utc)
    prior_question = SimpleNamespace(
        id=uuid.uuid4(),
        sender_role="user",
        message_text="When is the admission deadline?",
        created_at=prior_time,
    )
    prior_answer = SimpleNamespace(
        id=uuid.uuid4(),
        sender_role="assistant",
        message_text="Old admissions answer.",
        created_at=prior_time + timedelta(seconds=1),
        is_verified=True,
        answer_source_type="OFFICIAL_WEBSITE",
        source_citations=[{
            "title": "Admissions",
            "evidence_chunk_ids": [str(evidence_id)],
        }],
        token_count=4,
        model_used="gemini-1.5-flash",
        actual_model="gemini-1.5-flash",
    )
    chat_session = make_chat_session(
        college_id=college_id,
        user_id=user_id,
        messages=[prior_question, prior_answer],
    )

    with _chat_env(chat_session=chat_session, rag_result=_rag_result()) as env, patch(
        "app.api.v1.chat.ChatRepository.list_current_knowledge_evidence_ids",
        new=AsyncMock(return_value=set()),
    ) as evidence_check:
        response = await send_chat_message(
            uuid.uuid4(),
            SendMessageRequest(message_text="What is the deadline for admission?"),
            env.request,
            make_user(user_id, "STUDENT"),
            env.session,
        )

    evidence_check.assert_awaited_once_with(college_id, {evidence_id})
    env.rag.answer_question.assert_awaited_once()
    assert _create_messages(env)[1].answer_mode == "COLLEGE_KNOWLEDGE"
    assert response.data.message_text != prior_answer.message_text


# ---------------------------------------------------------------------------
# 3. NO_RELIABLE_INFORMATION insertion
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_no_reliable_information_response_is_persisted():
    """When every provider is unavailable the controlled NO_RELIABLE_INFORMATION
    assistant message is still persisted (not dropped), carrying the failover
    metadata so the UI can render the 'no verified information' badge."""
    college_id = uuid.uuid4()
    chat_session = make_chat_session(college_id=college_id, user_id=None)

    with _chat_env(chat_session=chat_session, rag_result=_NO_RELIABLE_RAG_RESULT) as env:
        req = SendMessageRequest(message_text="anything")
        await send_chat_message(
            uuid.uuid4(), req, env.request, None, env.session,
            visitor_token=TEST_VISITOR_TOKEN,
        )

    creates = _create_messages(env)
    assert len(creates) == 2  # user + assistant both persisted
    assistant_msg = creates[1]
    assert assistant_msg.sender_role == "assistant"
    assert assistant_msg.answer_source_type == "NO_RELIABLE_INFORMATION"
    assert assistant_msg.is_verified is False
    env.record_unanswered.assert_awaited_once()
    assert env.record_unanswered.await_args.kwargs["message_id"] == creates[0].id
    assert env.record_unanswered.await_args.kwargs["session_id"] == creates[0].session_id
    assert assistant_msg.actual_provider == "UNAVAILABLE"
    assert assistant_msg.answer_mode == "UNAVAILABLE"
    assert assistant_msg.attempt_count == 3


@pytest.mark.asyncio
async def test_tenth_assistant_message_queues_conversation_summary(monkeypatch):
    monkeypatch.setattr(settings, "CELERY_PUBLISHING_ENABLED", True)
    # This test asserts summary scheduling only; avoid the independent
    # probabilistic answer-quality producer changing the expected dispatch count.
    monkeypatch.setattr("app.api.v1.chat.should_sample_answer_quality", lambda _message_id: False)
    college_id = uuid.uuid4()
    session_id = uuid.uuid4()
    chat_session = make_chat_session(college_id=college_id, user_id=None)
    with (
        _chat_env(
            chat_session=chat_session,
            rag_result=_rag_result(),
            assistant_count=10,
        ) as env,
        patch("app.services.durable_jobs.record_dispatch", new=AsyncMock(return_value=uuid.uuid4())) as record_dispatch,
        patch("app.services.durable_jobs.publish_dispatch", new=AsyncMock(return_value="CELERY")) as publish,
    ):
        await send_chat_message(
            session_id,
            SendMessageRequest(message_text="question"),
            env.request,
            None,
            env.session,
            visitor_token=TEST_VISITOR_TOKEN,
        )

    assert record_dispatch.await_count == 1
    summary_dispatch = next(
        call.kwargs for call in record_dispatch.await_args_list
        if call.kwargs["task_name"] == "app.tasks.conversation_summary_tasks.generate_conversation_summary_task"
    )
    assert summary_dispatch["args"] == [str(college_id), str(session_id), 10]
    assert summary_dispatch["countdown"] == 5
    publish.assert_awaited_once()


# ---------------------------------------------------------------------------
# 4. Unauthorized session rejection
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_unauthorized_nonexistent_session_rejected():
    """A session id that does not exist is rejected with 404 before any insert."""
    with _chat_env(chat_session=None, rag_result=_rag_result(),
                    get_session_returns=None,
                    college_header=str(uuid.uuid4())) as env:
        req = SendMessageRequest(message_text="hi")
        with pytest.raises(HTTPException) as exc:
            await send_chat_message(
                uuid.uuid4(), req, env.request, None, env.session,
                visitor_token=TEST_VISITOR_TOKEN,
            )

    assert exc.value.status_code == 404
    assert _create_messages(env) == []  # nothing persisted


# ---------------------------------------------------------------------------
# 5. Cross-user session rejection
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_cross_user_session_rejected():
    """An authenticated user cannot send to a session owned by another user."""
    college_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    other_id = uuid.uuid4()
    chat_session = make_chat_session(college_id=college_id, user_id=owner_id)

    with _chat_env(chat_session=chat_session, rag_result=_rag_result()) as env:
        req = SendMessageRequest(message_text="hi")
        with pytest.raises(HTTPException) as exc:
            await send_chat_message(uuid.uuid4(), req, env.request,
                                     make_user(other_id, "STUDENT"), env.session)

    assert exc.value.status_code == 404
    # Ownership is checked before any insert, so nothing is persisted.
    assert _create_messages(env) == []


# ---------------------------------------------------------------------------
# 6. AIT-to-RCTI tenant isolation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize(("header_tenant", "session_tenant"), [
    ("00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"),
    ("00000000-0000-0000-0000-000000000002", "00000000-0000-0000-0000-000000000001"),
])
async def test_send_message_rejects_a_session_from_another_tenant(
    header_tenant, session_tenant
):
    """A session cannot be accessed through a different tenant header."""
    requested_id = uuid.UUID(header_tenant)
    chat_session = make_chat_session(college_id=uuid.UUID(session_tenant), user_id=None)

    with _chat_env(chat_session=chat_session, rag_result=_rag_result(),
                    college_header=header_tenant) as env:
        req = SendMessageRequest(message_text="hi")
        with pytest.raises(HTTPException) as exc_info:
            await send_chat_message(
                uuid.uuid4(), req, env.request, None, env.session,
                visitor_token=TEST_VISITOR_TOKEN,
            )

    all_rls = _rls_kwargs(env)
    assert any(kw["college_id"] == requested_id for kw in all_rls)
    assert exc_info.value.status_code == 404
    assert _create_messages(env) == []


# ---------------------------------------------------------------------------
# 7. Missing tenant context rejection (application-layer guarantee)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_no_insert_without_authoritative_tenant_context():
    """A chat operation without a tenant identifier is rejected before access."""
    college_id = uuid.uuid4()
    chat_session = make_chat_session(college_id=college_id, user_id=None)

    with _chat_env(chat_session=chat_session, rag_result=_rag_result()) as env:
        env.request.state.college_id = None
        env.request.headers.get.return_value = None
        req = SendMessageRequest(message_text="hi")
        with pytest.raises(HTTPException) as exc:
            await send_chat_message(
                uuid.uuid4(), req, env.request, None, env.session,
                visitor_token=TEST_VISITOR_TOKEN,
            )

    assert exc.value.status_code == 400
    assert _create_messages(env) == []


# ---------------------------------------------------------------------------
# 8. Transaction rollback and atomicity
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_assistant_insert_failure_fails_whole_request():
    """If the assistant insert fails (e.g. an RLS WITH CHECK violation), the
    exception propagates out of the handler. get_db then rolls back the single
    transaction, so the already-flushed user message is NOT committed in
    isolation — the turn is atomic (both messages persist, or neither does)."""
    college_id = uuid.uuid4()
    chat_session = make_chat_session(college_id=college_id, user_id=None)

    async def boom_on_assistant(message):
        if message.sender_role == "assistant":
            raise RuntimeError("new row violates row-level security policy for table \"chat_messages\"")
        if getattr(message, "created_at", None) is None:
            message.created_at = datetime.now(timezone.utc)
        return message

    with _chat_env(chat_session=chat_session, rag_result=_rag_result(),
                    create_side_effect=boom_on_assistant) as env:
        req = SendMessageRequest(message_text="hi")
        with pytest.raises(RuntimeError):
            await send_chat_message(
                uuid.uuid4(), req, env.request, None, env.session,
                visitor_token=TEST_VISITOR_TOKEN,
            )

    # The user message was flushed, then the assistant insert raised; the whole
    # request fails, so get_db rolls back rather than committing the user row.
    env.create.assert_awaited()
    assert _rls_before(env, 0)["college_id"] == college_id  # context was set before user insert


def _fake_session_factory(mock_session):
    """AsyncSessionFactory() -> async context manager yielding mock_session."""
    ctx = AsyncMock()
    ctx.__aenter__.return_value = mock_session
    ctx.__aexit__.return_value = False
    return MagicMock(return_value=ctx)


@pytest.mark.asyncio
async def test_get_db_commits_on_success_rolls_back_on_error():
    """get_db commits exactly once on a clean request and rolls back (no commit)
    when the handler raises — the transaction boundary the RLS GUCs live in."""
    # success path
    mock_session = AsyncMock()
    with patch.object(db_session_module, "AsyncSessionFactory", _fake_session_factory(mock_session)):
        gen = db_session_module.get_db()
        assert (await gen.__anext__()) is mock_session
        with pytest.raises(StopAsyncIteration):
            await gen.__anext__()  # resumes past yield -> commit + close
        mock_session.commit.assert_awaited_once()
        mock_session.rollback.assert_not_called()
        mock_session.close.assert_awaited_once()

    # error path
    mock_session2 = AsyncMock()
    with patch.object(db_session_module, "AsyncSessionFactory", _fake_session_factory(mock_session2)):
        gen2 = db_session_module.get_db()
        await gen2.__anext__()
        with pytest.raises(ValueError):
            await gen2.athrow(ValueError, ValueError("assistant insert failed"), None)
        mock_session2.rollback.assert_awaited_once()
        mock_session2.commit.assert_not_called()
        mock_session2.close.assert_awaited_once()


# ---------------------------------------------------------------------------
# 9. Telemetry event persistence
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_telemetry_event_inserted_and_flushed():
    """A successful telemetry write adds a fully-populated AIProviderEvent and
    flushes it, returning True."""
    from app.services.ai_provider_service import AIProviderService

    svc = AIProviderService()
    mock_session = MagicMock()
    mock_session.flush = AsyncMock()

    ok = await svc._log_telemetry(
        session=mock_session, event_type="GENERATION_SUCCESS",
        latency_ms=120, prompt_tokens=10, completion_tokens=20, error_message=None,
    )

    assert ok is True
    mock_session.add.assert_called_once()
    event = mock_session.add.call_args[0][0]
    assert isinstance(event, AIProviderEvent)
    assert event.event_type == "GENERATION_SUCCESS"
    assert event.latency_ms == 120
    assert event.prompt_tokens == 10
    assert event.completion_tokens == 20
    assert event.error_message is None
    assert event.config_id is None  # FK is optional; no provider config bound
    mock_session.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_telemetry_persistence_failure_is_observable_not_silent():
    """A telemetry persistence failure must NOT crash the caller (telemetry is a
    side-channel) but MUST be observable — an ERROR log with detail is emitted
    and the method returns False so the failure is detectable, never silently
    swallowed as a warning."""
    from app.services.ai_provider_service import AIProviderService

    svc_logger = logging.getLogger("app.services.ai_provider_service")
    captured = []

    class _CaptureHandler(logging.Handler):
        def emit(self, record):
            captured.append(record)

    handler = _CaptureHandler(level=logging.ERROR)
    svc_logger.addHandler(handler)
    prev_level = svc_logger.level
    svc_logger.setLevel(logging.ERROR)
    try:
        svc = AIProviderService()
        mock_session = MagicMock()
        mock_session.flush = AsyncMock(side_effect=RuntimeError("connection lost"))

        ok = await svc._log_telemetry(
            session=mock_session, event_type="GENERATION_SUCCESS",
            latency_ms=99, prompt_tokens=4, completion_tokens=6,
        )
    finally:
        svc_logger.removeHandler(handler)
        svc_logger.setLevel(prev_level)

    # Failure is detectable (not silently swallowed)...
    assert ok is False
    mock_session.flush.assert_awaited_once()
    # ...and observable as an ERROR log carrying the event detail.
    assert captured, "telemetry persistence failure must raise an ERROR log, not be silently swallowed"
    assert all(r.levelno == logging.ERROR for r in captured)
    assert any("GENERATION_SUCCESS" in r.getMessage() for r in captured)


def test_ai_provider_event_orm_maps_canonical_telemetry_table():
    """Locks the ORM mapping to the canonical table created by the project's
    migration runner (scripts/migrate_and_seed.py -> database/migrations/008 ->
    'ai_provider_events').

    The consolidated backend/migrations/001_initial_schema.sql creates a
    differently named 'provider_events' table that the runner never applies;
    every analytics / super-admin reader targets ai_provider_events via this
    ORM, so the mapping must NOT be flipped to 'provider_events' (doing so would
    break analytics_service, super_admin_repository, super_admin and the
    existing test_database_models tablename assertion).
    """
    assert AIProviderEvent.__tablename__ == "ai_provider_events"

    cols = {c.name for c in AIProviderEvent.__table__.columns}
    assert cols == {
        "id", "config_id", "event_type", "latency_ms",
        "prompt_tokens", "completion_tokens", "error_message", "created_at",
        "provider_name", "model_name",
    }
    # FK to ai_provider_configs, matching the canonical SQL definition.
    fk = list(AIProviderEvent.__table__.c["config_id"].foreign_keys)[0]
    assert fk.column.table.name == "ai_provider_configs"
