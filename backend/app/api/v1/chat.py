"""Student AI Chatbot & Conversation History API Router.

Handles chat session lifecycle, messaging turns, citation grounding, and feedback ratings.
"""

import hashlib
import hmac
import logging
import secrets
import uuid
from datetime import datetime, timezone
from typing import List, Literal, Optional
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Security, status, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from app.database.session import get_db, set_chat_visitor_token, set_rls_context
from app.models.college import College
from app.models.user import User
from app.models.chat import ChatSession, ChatMessage
from app.models.feedback_support import Feedback
from app.repositories.chat_repository import ChatRepository
from app.repositories.college_repository import CollegeRepository
from app.services.rag_service import rag_service
from app.services.academic_service import answer_structured_question
from app.services.session_title_service import generate_session_title
from app.services.starter_question_service import get_starter_questions
from app.services.unanswered_question_service import unanswered_question_key
from app.services.question_similarity_service import find_similar_previous_questions
from app.services.conversation_reuse_service import (
    find_reusable_prior_answer,
    reusable_evidence_ids,
)
from app.services.answer_quality_service import should_sample_answer_quality
from app.tasks.answer_quality_tasks import evaluate_answer_quality_task
from app.tasks.conversation_summary_tasks import generate_conversation_summary_task
from app.schemas.chat import (
    CreateSessionRequest,
    RenameSessionRequest,
    SwitchCollegeRequest,
    SendMessageRequest,
    ChatMessageResponse,
    ChatSessionResponse,
    ChatSessionSummaryResponse,
    SavedChatAnswerResponse,
    SimilarQuestionRequest,
    SimilarConversationSuggestionResponse,
    FeedbackRequest,
    FeedbackResponse,
    StarterQuestionsResponse,
)
from app.schemas.common import APIResponse
from app.dependencies.auth import bearer_scheme, get_current_user
from app.services.tenant_service import TenantService
from app.middleware.rate_limit import rate_limit
from app.core.config import settings

logger = logging.getLogger("college_chatbot.api.chat")


async def get_optional_chat_user(
    request: Request,
    auth_credentials: Optional[HTTPAuthorizationCredentials] = Security(bearer_scheme),
    session: AsyncSession = Depends(get_db),
) -> Optional[User]:
    """Treat requests without credentials as anonymous, but never downgrade bad credentials."""
    has_authorization = bool(request.headers.get("Authorization"))
    has_access_cookie = bool(request.cookies.get("access_token"))
    if not has_authorization and not has_access_cookie:
        return None

    if has_authorization and (
        not auth_credentials or not auth_credentials.credentials
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid chat access credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user = await get_current_user(auth_credentials, session, request)
    except HTTPException as exc:
        if exc.status_code not in {
            status.HTTP_401_UNAUTHORIZED,
            status.HTTP_403_FORBIDDEN,
            status.HTTP_404_NOT_FOUND,
        }:
            raise
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid, expired, or inactive chat access token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid, expired, or inactive chat access token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def _assert_session_ownership(
    chat_session: ChatSession,
    current_user: Optional[User],
    visitor_token: Optional[str] = None,
) -> None:
    """Hides sessions that the requester is not authorized to access.

    Anonymous requests need the per-session visitor capability token.
    SUPER_ADMIN bypasses ownership only after authentication has verified the account role.
    """
    if current_user is None:
        if (
            chat_session.user_id is None
            and visitor_token
            and chat_session.visitor_token_hash
            and hmac.compare_digest(
                hashlib.sha256(visitor_token.encode("utf-8")).hexdigest(),
                chat_session.visitor_token_hash,
            )
        ):
            return
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chat session not found.",
        )
    if current_user.role == "SUPER_ADMIN":
        return
    if chat_session.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chat session not found.",
        )


def _assert_session_college(chat_session: ChatSession, college_id: uuid.UUID) -> None:
    if chat_session.college_id != college_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chat session not found.",
        )


def _requested_college_id(request: Request) -> uuid.UUID:
    raw_college_id = request.headers.get("X-College-ID")
    if not raw_college_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Header 'X-College-ID' is required for chat session access.",
        )
    try:
        return uuid.UUID(str(raw_college_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Header 'X-College-ID' must be a valid UUID.",
        ) from exc


async def _set_chat_context(
    session: AsyncSession,
    college_id: uuid.UUID,
    current_user: Optional[User],
    visitor_token: Optional[str] = None,
) -> tuple[College, bool]:
    tenant_service = TenantService(session)
    if current_user:
        college = await tenant_service.validate_user_access_to_college(
            current_user,
            college_id,
            allow_public_student_access=current_user.role == "STUDENT",
        )
        membership_verified = current_user.role == "COLLEGE_ADMIN"
    else:
        college = await tenant_service.get_active_college(college_id)
        membership_verified = False
    await set_rls_context(
        session,
        college_id=college.id,
        user_id=current_user.id if current_user else None,
        is_super_admin=bool(current_user and current_user.role == "SUPER_ADMIN"),
    )
    await set_chat_visitor_token(session, visitor_token)
    return college, membership_verified


router = APIRouter(prefix="/chat", tags=["Student AI Chatbot"])


@router.get(
    "/starter-questions",
    response_model=APIResponse[StarterQuestionsResponse],
    summary="Get college-specific starter questions",
)
async def get_college_starter_questions(
    request: Request,
    language: Literal["en", "hi", "gu", "hinglish"] = Query("en"),
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
):
    """Return localized prompts derived from the selected college's approved knowledge."""
    college_id = _requested_college_id(request)
    await _set_chat_context(session, college_id, current_user)
    college = await CollegeRepository(session).get_by_id(college_id)
    if not college:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Active and approved college institution required for suggestions.",
        )
    questions = await get_starter_questions(
        session,
        college_id,
        college.name,
        language,
    )
    return APIResponse(
        success=True,
        message="College-specific starter questions retrieved.",
        data=StarterQuestionsResponse(questions=questions),
    )


@router.post(
    "/sessions/{session_id}/similar-questions",
    response_model=APIResponse[List[SimilarConversationSuggestionResponse]],
    summary="Find similar questions in the signed-in student's history",
    dependencies=[Depends(rate_limit(max_requests=20, window_seconds=60))],
)
async def find_similar_chat_questions(
    session_id: uuid.UUID,
    req: SimilarQuestionRequest,
    request: Request,
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
):
    if current_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in to search your previous conversations.",
        )
    if current_user.role != "STUDENT":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only students can search their previous conversations.",
        )

    college_id = _requested_college_id(request)
    await _set_chat_context(session, college_id, current_user, None)
    repository = ChatRepository(session)
    current_session = await repository.get_session_summary(session_id)
    if current_session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found.")
    _assert_session_college(current_session, college_id)
    _assert_session_ownership(current_session, current_user)

    previous_questions = await repository.list_previous_user_questions(
        current_user.id,
        college_id,
        session_id,
    )
    suggestions = find_similar_previous_questions(req.question, previous_questions)
    return APIResponse(
        success=True,
        message="Similar questions retrieved from your previous conversations",
        data=[
            SimilarConversationSuggestionResponse.model_validate(suggestion)
            for suggestion in suggestions
        ],
    )


@router.post(
    "/sessions",
    response_model=APIResponse[ChatSessionResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create a new chat conversation session",
)
async def create_chat_session(
    req: CreateSessionRequest,
    request: Request,
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
):
    """Initializes a new conversational session linked to a college institution."""
    request_college_id = _requested_college_id(request)
    if request_college_id != req.college_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Header 'X-College-ID' must match the requested college_id.",
        )

    chat_repo = ChatRepository(session)
    visitor_token = secrets.token_urlsafe(32) if current_user is None else None
    college, membership_verified = await _set_chat_context(
        session, req.college_id, current_user, visitor_token
    )

    chat_session = ChatSession(
        id=uuid.uuid4(),
        college_id=college.id,
        user_id=current_user.id if current_user else None,
        visitor_token_hash=(
            hashlib.sha256(visitor_token.encode("utf-8")).hexdigest()
            if visitor_token else None
        ),
        session_title=req.session_title or "New Conversation",
        language=req.language,
        is_active=True,
    )

    created = await chat_repo.create_session(
        chat_session,
        actor_role=current_user.role if current_user else None,
        membership_verified=membership_verified,
    )
    response_data = ChatSessionResponse.model_validate(created)
    response_data.visitor_token = visitor_token
    # Commit before returning 201 so deferred commit errors cannot be reported
    # as a successful session creation by the HTTP access logger.
    await session.commit()
    return APIResponse(
        success=True,
        message="Chat session created successfully",
        data=response_data,
    )


@router.get(
    "/sessions",
    response_model=APIResponse[List[ChatSessionResponse]],
    summary="List student conversation history",
)
async def list_chat_sessions(
    request: Request,
    college_id: Optional[uuid.UUID] = Query(None, description="Optional filter by college"),
    archived_only: bool = Query(False, description="Return archived conversations only"),
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
):
    """Returns the selected active or archived conversation history view."""
    requested_college_id = _requested_college_id(request)
    if college_id is not None and college_id != requested_college_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Query college_id must match the X-College-ID header.",
        )
    await _set_chat_context(session, requested_college_id, current_user)
    if not current_user:
        return APIResponse(
            success=True,
            message="Anonymous visitor sessions managed locally",
            data=[],
        )
    chat_repo = ChatRepository(session)
    sessions = await chat_repo.list_user_sessions(
        current_user.id,
        college_id=requested_college_id,
        archived_only=archived_only,
    )
    return APIResponse(
        success=True,
        message=f"Retrieved {len(sessions)} chat sessions",
        data=[ChatSessionResponse.model_validate(s) for s in sessions],
    )


@router.post(
    "/sessions/{session_id}/restore",
    response_model=APIResponse[ChatSessionResponse],
    summary="Restore an archived conversation",
)
async def restore_chat_session(
    session_id: uuid.UUID,
    request: Request,
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
    visitor_token: Optional[str] = Header(None, alias="X-Chat-Visitor-Token"),
):
    """Restores an archived conversation without changing its messages."""
    requested_college_id = _requested_college_id(request)
    await _set_chat_context(session, requested_college_id, current_user, visitor_token)
    chat_repo = ChatRepository(session)
    chat_session = await chat_repo.get_session(session_id)
    if not chat_session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found.")
    _assert_session_college(chat_session, requested_college_id)
    _assert_session_ownership(chat_session, current_user, visitor_token)

    chat_session.archived_at = None
    chat_session.updated_at = datetime.now(timezone.utc)
    restored = await chat_repo.update_session(chat_session)
    return APIResponse(
        success=True,
        message="Conversation restored",
        data=ChatSessionResponse.model_validate(restored),
    )


@router.get(
    "/sessions/{session_id}",
    response_model=APIResponse[ChatSessionResponse],
    summary="Retrieve session message history",
)
async def get_session_history(
    session_id: uuid.UUID,
    request: Request,
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
    visitor_token: Optional[str] = Header(None, alias="X-Chat-Visitor-Token"),
):
    """Fetches a specific conversation session along with all turn-by-turn messages."""
    requested_college_id = _requested_college_id(request)
    await _set_chat_context(session, requested_college_id, current_user, visitor_token)
    chat_repo = ChatRepository(session)
    chat_session = await chat_repo.get_session(session_id)
    if not chat_session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found.")
    _assert_session_college(chat_session, requested_college_id)
    _assert_session_ownership(chat_session, current_user, visitor_token)

    response_data = ChatSessionResponse.model_validate(chat_session)
    if current_user and response_data.messages:
        saved_message_ids = await chat_repo.list_saved_message_ids(
            current_user.id,
            chat_session.college_id,
            chat_session.id,
        )
        for message in response_data.messages:
            message.is_saved = message.id in saved_message_ids

    return APIResponse(
        success=True,
        message="Chat session history retrieved",
        data=response_data,
    )


@router.get(
    "/sessions/{session_id}/summary",
    response_model=APIResponse[ChatSessionSummaryResponse],
    summary="Retrieve the latest conversation summary",
)
async def get_session_summary(
    session_id: uuid.UUID,
    request: Request,
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
    visitor_token: Optional[str] = Header(None, alias="X-Chat-Visitor-Token"),
):
    requested_college_id = _requested_college_id(request)
    await _set_chat_context(session, requested_college_id, current_user, visitor_token)
    chat_session = await ChatRepository(session).get_session_summary(session_id)
    if not chat_session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found.")
    _assert_session_college(chat_session, requested_college_id)
    _assert_session_ownership(chat_session, current_user, visitor_token)
    return APIResponse(
        success=True,
        message="Conversation summary retrieved",
        data=ChatSessionSummaryResponse.model_validate(chat_session),
    )


@router.get(
    "/saved-answers",
    response_model=APIResponse[List[SavedChatAnswerResponse]],
    summary="List saved answers for the current student and college",
)
async def list_saved_chat_answers(
    request: Request,
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
):
    if current_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in to view saved answers.",
        )
    college_id = _requested_college_id(request)
    await _set_chat_context(session, college_id, current_user, None)
    repository = ChatRepository(session)
    saved_rows = await repository.list_saved_answers(current_user.id, college_id)
    answers = [
        SavedChatAnswerResponse(
            created_at=saved_answer.created_at,
            message=ChatMessageResponse.model_validate(message),
        )
        for saved_answer, message in saved_rows
    ]
    for answer in answers:
        answer.message.is_saved = True
    return APIResponse(
        success=True,
        message="Saved answers retrieved",
        data=answers,
    )


@router.post(
    "/messages/{message_id}/saved",
    response_model=APIResponse[bool],
    summary="Save an assistant answer",
)
async def save_chat_answer(
    message_id: uuid.UUID,
    request: Request,
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
):
    if current_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in to save answers.",
        )
    college_id = _requested_college_id(request)
    await _set_chat_context(session, college_id, current_user, None)
    repository = ChatRepository(session)
    message = await repository.get_message(message_id)
    if message is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Answer not found.")
    if message.sender_role != "assistant":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only assistant answers can be saved.",
        )
    chat_session = await repository.get_session_summary(message.session_id)
    if chat_session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation session not found.")
    _assert_session_college(chat_session, college_id)
    _assert_session_ownership(chat_session, current_user, None)
    await repository.save_answer(current_user.id, college_id, message.id)
    return APIResponse(success=True, message="Answer saved", data=True)


@router.delete(
    "/messages/{message_id}/saved",
    response_model=APIResponse[bool],
    summary="Remove a saved assistant answer",
)
async def unsave_chat_answer(
    message_id: uuid.UUID,
    request: Request,
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
):
    if current_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in to manage saved answers.",
        )
    college_id = _requested_college_id(request)
    await _set_chat_context(session, college_id, current_user, None)
    repository = ChatRepository(session)
    message = await repository.get_message(message_id)
    if message is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Answer not found.")
    if message.sender_role != "assistant":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only assistant answers can be saved.",
        )
    chat_session = await repository.get_session_summary(message.session_id)
    if chat_session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation session not found.")
    _assert_session_college(chat_session, college_id)
    _assert_session_ownership(chat_session, current_user, None)
    await repository.unsave_answer(current_user.id, college_id, message.id)
    return APIResponse(success=True, message="Answer removed from saved answers", data=False)


@router.patch(
    "/sessions/{session_id}",
    response_model=APIResponse[ChatSessionResponse],
    summary="Rename conversation title",
)
async def rename_chat_session(
    session_id: uuid.UUID,
    req: RenameSessionRequest,
    request: Request,
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
    visitor_token: Optional[str] = Header(None, alias="X-Chat-Visitor-Token"),
):
    """Allows student to customize the title of a conversation thread."""
    requested_college_id = _requested_college_id(request)
    await _set_chat_context(session, requested_college_id, current_user, visitor_token)
    chat_repo = ChatRepository(session)
    chat_session = await chat_repo.get_session(session_id)
    if not chat_session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found.")
    _assert_session_college(chat_session, requested_college_id)
    _assert_session_ownership(chat_session, current_user, visitor_token)

    chat_session.session_title = req.session_title.strip()
    chat_session.session_title_customized = True
    updated = await chat_repo.update_session(chat_session)

    return APIResponse(
        success=True,
        message="Session title updated",
        data=ChatSessionResponse.model_validate(updated),
    )


@router.post(
    "/sessions/{session_id}/auto-title",
    response_model=APIResponse[ChatSessionResponse],
    summary="Generate a concise title after the first answer",
)
async def auto_title_chat_session(
    session_id: uuid.UUID,
    request: Request,
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
    visitor_token: Optional[str] = Header(None, alias="X-Chat-Visitor-Token"),
):
    """Name an untouched conversation from its first completed question."""
    requested_college_id = _requested_college_id(request)
    await _set_chat_context(session, requested_college_id, current_user, visitor_token)
    chat_repo = ChatRepository(session)
    chat_session = await chat_repo.get_session(session_id)
    if not chat_session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found.")
    _assert_session_college(chat_session, requested_college_id)
    _assert_session_ownership(chat_session, current_user, visitor_token)

    if not chat_session.session_title_customized and chat_session.session_title == "New Conversation":
        first_question = min(
            (message for message in chat_session.messages if message.sender_role == "user"),
            key=lambda message: message.created_at,
            default=None,
        )
        has_answer = any(message.sender_role == "assistant" for message in chat_session.messages)
        if first_question and has_answer:
            chat_session.session_title = generate_session_title(first_question.message_text)
            await chat_repo.update_session(chat_session)

    return APIResponse(
        success=True,
        message="Session title resolved",
        data=ChatSessionResponse.model_validate(chat_session),
    )


@router.post(
    "/sessions/{session_id}/switch-college",
    response_model=APIResponse[ChatSessionResponse],
    summary="Switch active college for a conversation session",
)
async def switch_session_college(
    session_id: uuid.UUID,
    req: SwitchCollegeRequest,
    request: Request,
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
    visitor_token: Optional[str] = Header(None, alias="X-Chat-Visitor-Token"),
):
    """Safely transitions an active conversation to a new registered college institution.
    Preserves tenant isolation and RLS integrity by establishing a tenant-scoped session
    for the target college while honoring student/visitor ownership.
    """
    requested_college_id = _requested_college_id(request)
    await _set_chat_context(session, requested_college_id, current_user, visitor_token)
    chat_repo = ChatRepository(session)
    chat_session = await chat_repo.get_session(session_id)
    if not chat_session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found.")
    _assert_session_college(chat_session, requested_college_id)
    _assert_session_ownership(chat_session, current_user, visitor_token)

    target_college, membership_verified = await _set_chat_context(
        session, req.new_college_id, current_user, visitor_token
    )

    new_session = ChatSession(
        college_id=target_college.id,
        user_id=current_user.id if current_user else None,
        visitor_token_hash=(
            hashlib.sha256(visitor_token.encode("utf-8")).hexdigest()
            if visitor_token else None
        ),
        session_title=chat_session.session_title,
        language=chat_session.language,
        is_active=True,
    )
    created = await chat_repo.create_session(
        new_session,
        actor_role=current_user.role if current_user else None,
        membership_verified=membership_verified,
    )
    response_data = ChatSessionResponse.model_validate(created)
    response_data.visitor_token = visitor_token
    await session.commit()

    return APIResponse(
        success=True,
        message=f"Session switched to {target_college.name}",
        data=response_data,
    )


@router.delete(
    "/sessions/{session_id}",
    response_model=APIResponse[bool],
    summary="Delete conversation session",
)
async def delete_chat_session(
    session_id: uuid.UUID,
    request: Request,
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
    visitor_token: Optional[str] = Header(None, alias="X-Chat-Visitor-Token"),
):
    """Soft-deletes a conversation session from student history."""
    requested_college_id = _requested_college_id(request)
    await _set_chat_context(session, requested_college_id, current_user, visitor_token)
    chat_repo = ChatRepository(session)
    chat_session = await chat_repo.get_session(session_id)
    if not chat_session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found.")
    _assert_session_college(chat_session, requested_college_id)
    _assert_session_ownership(chat_session, current_user, visitor_token)

    chat_session.is_active = False
    await chat_repo.update_session(chat_session)

    return APIResponse(
        success=True,
        message="Chat session deleted successfully",
        data=True,
    )


@router.post(
    "/sessions/{session_id}/messages",
    response_model=APIResponse[ChatMessageResponse],
    summary="Send message and receive grounded AI answer",
    dependencies=[Depends(rate_limit(max_requests=30, window_seconds=60))],
)
async def send_chat_message(
    session_id: uuid.UUID,
    req: SendMessageRequest,
    request: Request,
    # auth is optional — API contract supports anonymous sessions (no breaking change)
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
    visitor_token: Optional[str] = Header(None, alias="X-Chat-Visitor-Token"),
):
    """Submits a user prompt, executes RAG retrieval with tenant isolation, and returns verified AI response."""
    chat_repo = ChatRepository(session)
    college_repo = CollegeRepository(session)

    requested_college_id = _requested_college_id(request)
    await _set_chat_context(session, requested_college_id, current_user, visitor_token)

    chat_session = await chat_repo.get_session(session_id)
    if not chat_session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found.")
    _assert_session_college(chat_session, requested_college_id)

    # Ownership check: authenticated users may only send to their own sessions
    _assert_session_ownership(chat_session, current_user, visitor_token)

    college = await college_repo.get_by_id(chat_session.college_id)
    await set_rls_context(
        session,
        college_id=chat_session.college_id,
        user_id=current_user.id if current_user else None,
        is_super_admin=bool(current_user and current_user.role == "SUPER_ADMIN"),
    )
    await set_chat_visitor_token(session, visitor_token)

    # 1. Record User Message Turn
    user_msg = ChatMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        sender_role="user",
        message_text=req.message_text.strip(),
        is_verified=False,
        answer_source_type="NO_RELIABLE_INFORMATION",
        source_citations=[],
        token_count=len(req.message_text.split()),
        model_used=None,
    )
    await chat_repo.create_message(user_msg)

    # 2. Reuse a prior verified answer only while every supporting chunk remains current.
    lang = req.language or chat_session.language or "en"
    existing_messages = getattr(chat_session, "messages", None)
    prior_answer = (
        find_reusable_prior_answer(existing_messages, req.message_text.strip())
        if isinstance(existing_messages, (list, tuple))
        else None
    )
    evidence_ids = (
        reusable_evidence_ids(prior_answer.source_citations)
        if prior_answer is not None
        else None
    )
    rag_result = None
    if prior_answer is not None and evidence_ids:
        current_evidence_ids = await chat_repo.list_current_knowledge_evidence_ids(
            chat_session.college_id,
            evidence_ids,
        )
        if current_evidence_ids == evidence_ids:
            rag_result = {
                "answer_text": prior_answer.message_text,
                "is_verified": True,
                "answer_source_type": prior_answer.answer_source_type,
                "source_citations": list(prior_answer.source_citations),
                "token_count": prior_answer.token_count,
                "model_used": prior_answer.model_used,
                "answer_mode": "REUSED_VERIFIED",
                "actual_provider": "VERIFIED_REUSE",
                "actual_model": prior_answer.actual_model,
            }

    if rag_result is None:
        structured = await answer_structured_question(
            session, chat_session.college_id, req.message_text.strip(), getattr(chat_session, "session_title", "")
        )
        if structured:
            rag_result = {
                "answer_text": structured["message_text"],
                "is_verified": structured["is_verified"],
                "answer_source_type": structured["answer_source_type"],
                "source_citations": structured["source_citations"],
                "token_count": len(structured["message_text"].split()),
                "model_used": "Structured College Records",
                "actual_provider": "STRUCTURED_DATA",
            }
        else:
            rag_result = await rag_service.answer_question(
                college_id=chat_session.college_id,
                query=req.message_text.strip(),
                session=session,
                language=lang,
                college=college,
                session_id=session_id,
            )

    # Prefer actual_model from richer result dict, fall back to model_used
    model_used = rag_result.get("actual_model") or rag_result.get("model_used")

    # Never persist or return a blank assistant message.
    answer_text = (rag_result.get("answer_text") or "").strip()
    is_verified = bool(rag_result.get("is_verified", False))
    answer_source_type = rag_result.get("answer_source_type", "NO_RELIABLE_INFORMATION")
    actual_provider = rag_result.get("actual_provider", "")
    fallback_reason = rag_result.get("fallback_reason")
    if not answer_text:
        from app.services.multilingual_config import multilingual_config

        answer_text = multilingual_config.get_fallback_message(lang)
        is_verified = False
        answer_source_type = "NO_RELIABLE_INFORMATION"
        actual_provider = "UNAVAILABLE"
        fallback_reason = fallback_reason or "empty_response"

    assistant_msg = ChatMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        sender_role="assistant",
        message_text=answer_text,
        is_verified=is_verified,
        answer_source_type=answer_source_type,
        source_citations=rag_result["source_citations"],
        token_count=rag_result["token_count"],
        model_used=model_used,
        answer_mode=rag_result.get("answer_mode"),
        actual_provider=actual_provider,
        actual_model=rag_result.get("actual_model"),
        fallback_reason=fallback_reason,
        attempt_count=rag_result.get("attempt_count", 0),
        request_duration_ms=rag_result.get("request_duration_ms"),
    )
    # Ensure tenant RLS context is active for the assistant response turn
    await set_rls_context(
        session,
        college_id=chat_session.college_id,
        user_id=current_user.id if current_user else None,
        is_super_admin=bool(current_user and current_user.role == "SUPER_ADMIN"),
    )
    await set_chat_visitor_token(session, visitor_token)
    saved_assistant_msg = await chat_repo.create_message(assistant_msg)

    # Build response — enrich with follow_up_suggestions and detected_language from rag_result
    # (These fields are not persisted in DB but are injected into the response dict)
    response_data = ChatMessageResponse.model_validate(saved_assistant_msg)
    response_data.follow_up_suggestions = rag_result.get("follow_up_suggestions", [])
    response_data.detected_language = rag_result.get("detected_language")
    response_data.evidence_confidence = rag_result.get("evidence_confidence")

    if not saved_assistant_msg.is_verified:
        await chat_repo.record_unanswered_question(
            college_id=chat_session.college_id,
            session_id=session_id,
            message_id=user_msg.id,
            question_key=unanswered_question_key(user_msg.message_text),
            question_text=user_msg.message_text,
        )

    assistant_message_count = await chat_repo.count_assistant_messages(session_id)
    pending_dispatches = []
    if settings.CELERY_PUBLISHING_ENABLED and assistant_message_count >= 10 and assistant_message_count % 10 == 0:
        try:
            from app.services.durable_jobs import record_dispatch
            pending_dispatches.append(await record_dispatch(
                session, college_id=chat_session.college_id,
                task_name="app.tasks.conversation_summary_tasks.generate_conversation_summary_task",
                args=[
                    str(chat_session.college_id),
                    str(session_id),
                    assistant_message_count,
                ],
                queue=None, countdown=5, dedupe_key=f"summary:{session_id}:{assistant_message_count}",
            ))
        except Exception:
            logger.exception(
                "Could not enqueue conversation summary for session %s.",
                session_id,
            )

    if settings.CELERY_PUBLISHING_ENABLED and should_sample_answer_quality(saved_assistant_msg.id):
        try:
            from app.services.durable_jobs import record_dispatch
            pending_dispatches.append(await record_dispatch(
                session, college_id=chat_session.college_id,
                task_name="app.tasks.answer_quality_tasks.evaluate_answer_quality_task",
                args=[
                    str(chat_session.college_id),
                    str(session_id),
                    str(saved_assistant_msg.id),
                ],
                queue=None, countdown=5, dedupe_key=f"answer-quality:{saved_assistant_msg.id}",
            ))
        except Exception:
            logger.exception(
                "Could not enqueue sampled answer-quality evaluation for message %s.",
                saved_assistant_msg.id,
            )

    if pending_dispatches:
        # Chat writes and their asynchronous follow-up intents become visible
        # atomically before either is published to Redis.
        await session.commit()
        from app.services.durable_jobs import publish_dispatch
        for dispatch_id in pending_dispatches:
            await publish_dispatch(dispatch_id)

    return APIResponse(
        success=True,
        message="Assistant response generated with citations",
        data=response_data,
    )


@router.post(
    "/sessions/{session_id}/stream",
    summary="Stream AI answer using Server-Sent Events (SSE)",
    dependencies=[Depends(rate_limit(max_requests=30, window_seconds=60))],
)
async def stream_chat_message(
    session_id: uuid.UUID,
    req: SendMessageRequest,
    request: Request,
    # auth is optional — API contract supports anonymous sessions
    current_user: Optional[User] = Depends(get_optional_chat_user),
    session: AsyncSession = Depends(get_db),
    visitor_token: Optional[str] = Header(None, alias="X-Chat-Visitor-Token"),
):
    """Submits user inquiry and streams tokens via Server-Sent Events (SSE)."""
    requested_college_id = _requested_college_id(request)
    await _set_chat_context(session, requested_college_id, current_user, visitor_token)
    chat_repo = ChatRepository(session)
    college_repo = CollegeRepository(session)

    chat_session = await chat_repo.get_session(session_id)
    if not chat_session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found.")
    _assert_session_college(chat_session, requested_college_id)

    # Ownership check: authenticated users may only stream to their own sessions
    _assert_session_ownership(chat_session, current_user, visitor_token)

    college = await college_repo.get_by_id(chat_session.college_id)

    # Record User Message Turn
    user_msg = ChatMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        sender_role="user",
        message_text=req.message_text.strip(),
        is_verified=False,
        answer_source_type="NO_RELIABLE_INFORMATION",
        source_citations=[],
        token_count=len(req.message_text.split()),
        model_used=None,
    )
    await chat_repo.create_message(user_msg)

    lang = req.language or chat_session.language or "en"
    return StreamingResponse(
        rag_service.stream_answer(
            college_id=chat_session.college_id,
            query=req.message_text.strip(),
            session=session,
            language=lang,
            college=college,
            session_id=session_id,
        ),
        media_type="text/event-stream",
    )


@router.post(
    "/messages/{message_id}/feedback",
    response_model=APIResponse[FeedbackResponse],
    summary="Submit student feedback on answer accuracy",
)
async def submit_message_feedback(
    message_id: uuid.UUID,
    req: FeedbackRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """Records student rating (thumbs up/down or 1-5 rating) and optional feedback commentary."""
    requested_college_id = _requested_college_id(request)
    await _set_chat_context(session, requested_college_id, current_user)
    chat_repo = ChatRepository(session)
    msg = await chat_repo.get_message(message_id)
    if not msg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message turn not found.")

    chat_session = await chat_repo.get_session(msg.session_id)
    if not chat_session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found.")
    _assert_session_college(chat_session, requested_college_id)
    _assert_session_ownership(chat_session, current_user)

    feedback = Feedback(
        id=uuid.uuid4(),
        college_id=chat_session.college_id,
        message_id=message_id,
        user_id=current_user.id if current_user else None,
        rating=req.rating,
        comments=req.comments,
    )
    saved_feedback = await chat_repo.create_feedback(feedback)

    return APIResponse(
        success=True,
        message="Feedback submitted successfully",
        data=FeedbackResponse.model_validate(saved_feedback),
    )

