"""Chat & Feedback Database Repository.

Encapsulates data access logic for ChatSession, ChatMessage, and Feedback entities.
"""

import logging
import uuid
from datetime import datetime
from typing import List, Optional
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.chat import ChatSession, ChatMessage, SavedChatAnswer
from app.models.feedback_support import Feedback
from app.models.knowledge import KnowledgeChunk, UnansweredQuestionOccurrence

logger = logging.getLogger("college_chatbot.repositories.chat")


class ChatRepository:
    """Data access repository for chat conversations and ratings."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def create_session(
        self,
        chat_session: ChatSession,
        *,
        actor_role: Optional[str] = None,
        membership_verified: bool = False,
    ) -> ChatSession:
        """Persists a new conversational session."""
        connection_before = await self.session.connection()
        sync_session = self.session.sync_session
        transaction_before = sync_session.get_transaction()
        checkpoint = (
            await self.session.execute(
                text(
                    """
                    /* chat_session_rls_context_checkpoint */
                    SELECT
                        public.current_app_tenant() AS resolved_tenant_id,
                        public.current_app_user_id() AS resolved_user_id,
                        pg_backend_pid() AS database_backend_pid,
                        NULLIF(
                            current_setting('app.chat_visitor_token', true),
                            ''
                        ) IS NOT NULL AS visitor_context_present,
                        CASE
                            WHEN :visitor_token_hash = '' THEN
                                NULLIF(
                                    current_setting('app.chat_visitor_token', true),
                                    ''
                                ) IS NULL
                            WHEN NULLIF(
                                current_setting('app.chat_visitor_token', true),
                                ''
                            ) IS NULL THEN false
                            ELSE public.digest(
                                convert_to(
                                    current_setting('app.chat_visitor_token', true),
                                    'UTF8'
                                ),
                                'sha256'
                            ) = decode(:visitor_token_hash, 'hex')
                        END AS visitor_hash_matches
                    """
                ),
                {"visitor_token_hash": chat_session.visitor_token_hash or ""},
            )
        ).mappings().one()
        connection_after = await self.session.connection()
        transaction_after = sync_session.get_transaction()
        resolved_tenant_id = checkpoint["resolved_tenant_id"]
        tenant_context_valid = (
            resolved_tenant_id == chat_session.college_id
            and checkpoint["resolved_user_id"] == chat_session.user_id
        )
        connection_continuity = (
            connection_before.sync_connection is connection_after.sync_connection
        )
        transaction_continuity = (
            transaction_before is not None
            and transaction_before is transaction_after
            and sync_session.in_transaction()
        )
        authenticated_user_present = chat_session.user_id is not None
        resolved_role = actor_role or (
            "UNKNOWN" if authenticated_user_present else "ANONYMOUS"
        )
        membership_status = (
            "VERIFIED"
            if membership_verified
            else "NOT_REQUIRED"
            if not authenticated_user_present or resolved_role == "SUPER_ADMIN"
            else "UNVERIFIED"
        )
        logger.info(
            "tenant_context=%s resolved_tenant_id=%s visitor_context=%s "
            "visitor_hash=%s authenticated_user_id_present=%s authenticated_role=%s "
            "selected_tenant_id=%s membership_status=%s tenant_context_set=%s "
            "resolved_user_id=%s db_connection_continuity=%s "
            "db_transaction_continuity=%s db_backend_pid=%s expected_insert_branch=%s",
            "VALID" if tenant_context_valid else "INVALID",
            resolved_tenant_id or "null",
            "PRESENT" if checkpoint["visitor_context_present"] else "MISSING",
            "MATCH" if checkpoint["visitor_hash_matches"] else "MISMATCH",
            authenticated_user_present,
            resolved_role,
            chat_session.college_id,
            membership_status,
            "YES" if tenant_context_valid else "NO",
            checkpoint["resolved_user_id"] or "null",
            "SAME" if connection_continuity else "CHANGED",
            "SAME" if transaction_continuity else "CHANGED",
            checkpoint["database_backend_pid"],
            "AUTHENTICATED_USER" if authenticated_user_present else "ANONYMOUS_VISITOR",
        )
        self.session.add(chat_session)
        await self.session.flush()
        return chat_session

    async def get_session(self, session_id: uuid.UUID) -> Optional[ChatSession]:
        """Fetches a chat session with eager-loaded messages."""
        result = await self.session.execute(
            select(ChatSession)
            .options(selectinload(ChatSession.messages))
            .where(ChatSession.id == session_id, ChatSession.is_active.is_(True))
        )
        return result.scalar_one_or_none()

    async def get_session_summary(self, session_id: uuid.UUID) -> Optional[ChatSession]:
        """Fetches session metadata without loading its message history."""
        result = await self.session.execute(
            select(ChatSession).where(
                ChatSession.id == session_id,
                ChatSession.is_active.is_(True),
            )
        )
        return result.scalar_one_or_none()

    async def list_user_sessions(
        self,
        user_id: uuid.UUID,
        college_id: Optional[uuid.UUID] = None,
        limit: int = 50,
        archived_only: bool = False,
    ) -> List[ChatSession]:
        """Lists chat sessions belonging to a specific user."""
        query = (
            select(ChatSession)
            .where(ChatSession.user_id == user_id, ChatSession.is_active.is_(True))
            .order_by(ChatSession.updated_at.desc())
            .limit(limit)
        )
        query = query.where(
            ChatSession.archived_at.is_not(None)
            if archived_only
            else ChatSession.archived_at.is_(None)
        )
        if college_id:
            query = query.where(ChatSession.college_id == college_id)

        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def list_previous_user_questions(
        self,
        user_id: uuid.UUID,
        college_id: uuid.UUID,
        exclude_session_id: uuid.UUID,
        limit: int = 2000,
    ) -> list[tuple[str, uuid.UUID, datetime, str, Optional[datetime]]]:
        """Return recent user questions from this student's own college history."""
        result = await self.session.execute(
            select(
                ChatMessage.message_text,
                ChatMessage.session_id,
                ChatMessage.created_at,
                ChatSession.session_title,
                ChatSession.archived_at,
            )
            .join(ChatSession, ChatSession.id == ChatMessage.session_id)
            .where(
                ChatSession.user_id == user_id,
                ChatSession.college_id == college_id,
                ChatSession.is_active.is_(True),
                ChatSession.id != exclude_session_id,
                ChatMessage.sender_role == "user",
            )
            .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
            .limit(limit)
        )
        return list(result.tuples().all())

    async def list_current_knowledge_evidence_ids(
        self,
        college_id: uuid.UUID,
        evidence_ids: set[uuid.UUID],
    ) -> set[uuid.UUID]:
        """Return evidence that is still active and published in this college."""
        if not evidence_ids:
            return set()
        result = await self.session.execute(
            select(KnowledgeChunk.id).where(
                KnowledgeChunk.id.in_(evidence_ids),
                KnowledgeChunk.college_id == college_id,
                KnowledgeChunk.status == "PUBLISHED",
                KnowledgeChunk.is_active.is_(True),
            )
        )
        return set(result.scalars().all())

    async def archive_inactive_sessions_for_college(
        self,
        college_id: uuid.UUID,
        inactive_before: datetime,
    ) -> int:
        """Archive inactive sessions while the caller is scoped to one college."""
        recent_message = (
            select(ChatMessage.id)
            .where(
                ChatMessage.session_id == ChatSession.id,
                ChatMessage.created_at >= inactive_before,
            )
            .exists()
        )
        result = await self.session.execute(
            update(ChatSession)
            .where(
                ChatSession.college_id == college_id,
                ChatSession.is_active.is_(True),
                ChatSession.archived_at.is_(None),
                ChatSession.updated_at < inactive_before,
                ~recent_message,
            )
            .values(archived_at=func.now())
            .returning(ChatSession.id)
        )
        return len(result.scalars().all())

    async def archive_expired_anonymous_sessions_for_college(
        self,
        college_id: uuid.UUID,
        inactive_before: datetime,
    ) -> int:
        """Archive expired anonymous sessions without deleting their history."""
        recent_message = (
            select(ChatMessage.id)
            .where(
                ChatMessage.session_id == ChatSession.id,
                ChatMessage.created_at >= inactive_before,
            )
            .exists()
        )
        result = await self.session.execute(
            update(ChatSession)
            .where(
                ChatSession.college_id == college_id,
                ChatSession.user_id.is_(None),
                ChatSession.is_active.is_(True),
                ChatSession.archived_at.is_(None),
                ChatSession.updated_at < inactive_before,
                ~recent_message,
            )
            .values(archived_at=func.now())
            .returning(ChatSession.id)
        )
        return len(result.scalars().all())

    async def update_session(self, chat_session: ChatSession) -> ChatSession:
        """Flushes session title or metadata updates."""
        await self.session.flush()
        return chat_session

    async def count_assistant_messages(self, session_id: uuid.UUID) -> int:
        result = await self.session.execute(
            select(func.count(ChatMessage.id)).where(
                ChatMessage.session_id == session_id,
                ChatMessage.sender_role == "assistant",
            )
        )
        return int(result.scalar_one())

    async def save_conversation_summary(
        self,
        session_id: uuid.UUID,
        message_count: int,
        summary: str,
    ) -> bool:
        result = await self.session.execute(
            update(ChatSession)
            .where(
                ChatSession.id == session_id,
                ChatSession.summary_message_count < message_count,
            )
            .values(
                conversation_summary=summary,
                summary_message_count=message_count,
            )
            .returning(ChatSession.id)
        )
        return result.scalar_one_or_none() is not None

    async def create_message(self, message: ChatMessage) -> ChatMessage:
        """Persists a user or assistant message turn."""
        self.session.add(message)
        await self.session.flush()
        await self.session.execute(
            update(ChatSession)
            .where(ChatSession.id == message.session_id)
            .values(
                updated_at=func.greatest(ChatSession.updated_at, message.created_at),
                archived_at=None,
            )
        )
        return message

    async def record_unanswered_question(
        self,
        *,
        college_id: uuid.UUID,
        session_id: uuid.UUID,
        message_id: uuid.UUID,
        question_key: str,
        question_text: str,
    ) -> UnansweredQuestionOccurrence:
        occurrence = UnansweredQuestionOccurrence(
            college_id=college_id,
            session_id=session_id,
            message_id=message_id,
            question_key=question_key,
            question_text=question_text,
        )
        self.session.add(occurrence)
        await self.session.flush()
        return occurrence

    async def get_message(self, message_id: uuid.UUID) -> Optional[ChatMessage]:
        """Fetches a specific message by UUID."""
        result = await self.session.execute(
            select(ChatMessage).where(ChatMessage.id == message_id)
        )
        return result.scalar_one_or_none()

    async def list_saved_message_ids(
        self,
        user_id: uuid.UUID,
        college_id: uuid.UUID,
        session_id: uuid.UUID,
    ) -> set[uuid.UUID]:
        result = await self.session.execute(
            select(SavedChatAnswer.message_id)
            .join(ChatMessage, ChatMessage.id == SavedChatAnswer.message_id)
            .where(
                SavedChatAnswer.user_id == user_id,
                SavedChatAnswer.college_id == college_id,
                ChatMessage.session_id == session_id,
            )
        )
        return set(result.scalars().all())

    async def save_answer(
        self,
        user_id: uuid.UUID,
        college_id: uuid.UUID,
        message_id: uuid.UUID,
    ) -> SavedChatAnswer:
        statement = (
            pg_insert(SavedChatAnswer)
            .values(
                user_id=user_id,
                college_id=college_id,
                message_id=message_id,
            )
            .on_conflict_do_nothing(
                constraint="uq_saved_chat_answer_user_message"
            )
            .returning(SavedChatAnswer)
        )
        result = await self.session.execute(statement)
        saved_answer = result.scalar_one_or_none()
        if saved_answer is not None:
            return saved_answer

        result = await self.session.execute(
            select(SavedChatAnswer).where(
                SavedChatAnswer.user_id == user_id,
                SavedChatAnswer.college_id == college_id,
                SavedChatAnswer.message_id == message_id,
            )
        )
        saved_answer = result.scalar_one_or_none()
        if saved_answer is None:
            raise RuntimeError("Saved answer could not be loaded after insert.")
        return saved_answer

    async def unsave_answer(
        self,
        user_id: uuid.UUID,
        college_id: uuid.UUID,
        message_id: uuid.UUID,
    ) -> None:
        await self.session.execute(
            delete(SavedChatAnswer).where(
                SavedChatAnswer.user_id == user_id,
                SavedChatAnswer.college_id == college_id,
                SavedChatAnswer.message_id == message_id,
            )
        )

    async def list_saved_answers(
        self,
        user_id: uuid.UUID,
        college_id: uuid.UUID,
        limit: int = 100,
    ) -> list[tuple[SavedChatAnswer, ChatMessage]]:
        result = await self.session.execute(
            select(SavedChatAnswer, ChatMessage)
            .join(ChatMessage, ChatMessage.id == SavedChatAnswer.message_id)
            .where(
                SavedChatAnswer.user_id == user_id,
                SavedChatAnswer.college_id == college_id,
            )
            .order_by(SavedChatAnswer.created_at.desc())
            .limit(limit)
        )
        return list(result.tuples().all())

    async def create_feedback(self, feedback: Feedback) -> Feedback:
        """Persists a user feedback rating."""
        self.session.add(feedback)
        await self.session.flush()
        return feedback

