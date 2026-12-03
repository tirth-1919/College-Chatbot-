"""Versioned additive prompt-injection detection phrases."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, UUIDPrimaryKeyMixin, utc_now


class PromptInjectionPatternVersion(Base, UUIDPrimaryKeyMixin):
    """An immutable revision of a centrally managed literal detection phrase."""

    __tablename__ = "prompt_injection_pattern_versions"
    __table_args__ = (
        UniqueConstraint(
            "pattern_key",
            "version",
            name="uq_prompt_injection_pattern_version",
        ),
        Index(
            "ix_prompt_injection_pattern_latest",
            "pattern_key",
            "version",
        ),
    )

    pattern_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    pattern_text: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
