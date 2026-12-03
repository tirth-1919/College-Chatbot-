"""Chat Conversation & Feedback Schemas."""

import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator, model_validator


class CreateSessionRequest(BaseModel):
    """Payload to initiate a new conversational session."""

    college_id: uuid.UUID
    session_title: Optional[str] = "New Conversation"
    language: str = Field(default="en", description="en, hi, or gu")


class RenameSessionRequest(BaseModel):
    """Payload to rename an existing chat session title."""

    session_title: str = Field(min_length=1, max_length=255)


class SwitchCollegeRequest(BaseModel):
    """Payload to switch active college institution for an existing chat session."""

    new_college_id: uuid.UUID


class SendMessageRequest(BaseModel):
    """Payload for submitting a user question to the chatbot."""

    message_text: str = Field(min_length=1)
    language: Optional[str] = None  # Optional: auto-detected on backend if omitted


class SimilarQuestionRequest(BaseModel):
    """Question text to match against the signed-in student's own history."""

    question: str = Field(min_length=4, max_length=2000)


class SimilarConversationSuggestionResponse(BaseModel):
    """A similar prior question in an accessible conversation."""

    session_id: uuid.UUID
    session_title: str
    matched_question: str
    similarity_score: float = Field(ge=0.0, le=1.0)
    created_at: datetime
    archived_at: Optional[datetime] = None


class SourceCitation(BaseModel):
    """Structured citation metadata pointing to official sources."""

    title: str
    source_type: str = "OFFICIAL_WEBSITE"  # OFFICIAL_WEBSITE or PDF
    url: Optional[str] = None
    page_number: Optional[int] = None
    section: Optional[str] = None
    similarity_score: Optional[float] = None


class ChatMessageResponse(BaseModel):
    """Messageturn serialization schema."""

    id: uuid.UUID
    session_id: uuid.UUID
    sender_role: str
    message_text: str
    is_verified: bool
    answer_source_type: str
    source_citations: List[Dict[str, Any]] = []
    token_count: int
    model_used: Optional[str] = None
    created_at: datetime
    # Failover metadata — optional with defaults for backward compatibility
    answer_mode: Optional[str] = None
    evidence_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    actual_provider: Optional[str] = None
    actual_model: Optional[str] = None
    fallback_reason: Optional[str] = Field(default=None, exclude=True)
    attempt_count: int = 0
    request_duration_ms: Optional[int] = None
    # Multilingual & suggestions
    detected_language: Optional[str] = None
    follow_up_suggestions: List[str] = []
    is_saved: bool = False

    @field_validator("source_citations", mode="before")
    @classmethod
    def hide_internal_evidence_ids(cls, citations: Any) -> Any:
        if not isinstance(citations, list):
            return citations
        return [
            {
                key: value
                for key, value in citation.items()
                if key != "evidence_chunk_ids"
            }
            if isinstance(citation, dict)
            else citation
            for citation in citations
        ]

    class Config:
        from_attributes = True


class ChatSessionResponse(BaseModel):
    """Chat session serialization schema."""

    id: uuid.UUID
    college_id: uuid.UUID
    user_id: Optional[uuid.UUID] = None
    session_title: str
    conversation_summary: Optional[str] = None
    summary_message_count: Optional[int] = 0
    language: str
    is_active: bool
    archived_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    messages: Optional[List[ChatMessageResponse]] = None
    visitor_token: Optional[str] = None

    class Config:
        from_attributes = True

    @model_validator(mode="before")
    @classmethod
    def handle_unloaded_relations(cls, data: Any) -> Any:
        if hasattr(data, "__dict__"):
            state = getattr(data, "_sa_instance_state", None)
            if state and "messages" not in state.dict:
                return {
                    "id": getattr(data, "id"),
                    "college_id": getattr(data, "college_id"),
                    "user_id": getattr(data, "user_id", None),
                    "session_title": getattr(data, "session_title"),
                    "conversation_summary": getattr(data, "conversation_summary", None),
                    "summary_message_count": getattr(data, "summary_message_count", 0),
                    "language": getattr(data, "language"),
                    "is_active": getattr(data, "is_active"),
                    "archived_at": getattr(data, "archived_at", None),
                    "created_at": getattr(data, "created_at"),
                    "updated_at": getattr(data, "updated_at"),
                    "messages": None,
                }
        return data


class ChatSessionSummaryResponse(BaseModel):
    """Rolling summary state for a conversation."""

    conversation_summary: Optional[str] = None
    summary_message_count: Optional[int] = 0

    class Config:
        from_attributes = True


class SavedChatAnswerResponse(BaseModel):
    """Saved-answer entry returned to its owning student."""

    created_at: datetime
    message: ChatMessageResponse


class StarterQuestionsResponse(BaseModel):
    """Localized starter prompts for the selected college."""

    questions: List[str] = Field(default_factory=list)


class FeedbackRequest(BaseModel):
    """Payload for submitting student feedback on a response."""

    rating: int = Field(description="1 for thumbs up, -1 for thumbs down, or 1-5 rating")
    comments: Optional[str] = None


class FeedbackResponse(BaseModel):
    """Feedback confirmation schema."""

    id: uuid.UUID
    college_id: uuid.UUID
    message_id: uuid.UUID
    rating: int
    comments: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True

