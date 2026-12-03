"""Safe runtime matching for Super Admin-managed injection phrases."""

import re
from typing import Optional

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.prompt_injection_pattern import PromptInjectionPatternVersion


def normalize_pattern_text(value: str) -> str:
    """Normalize a literal phrase and reject empty/control-character input."""
    normalized = " ".join(value.split())
    if not 3 <= len(normalized) <= 200:
        raise ValueError("Pattern phrases must contain 3 to 200 non-whitespace characters.")
    if any(ord(character) < 32 or ord(character) == 127 for character in normalized):
        raise ValueError("Pattern phrases cannot contain control characters.")
    return normalized


async def find_managed_injection_match(
    session: AsyncSession,
    query: str,
) -> Optional[str]:
    """Return a matching active literal phrase from each pattern's latest revision."""
    latest = (
        select(
            PromptInjectionPatternVersion.pattern_key.label("pattern_key"),
            func.max(PromptInjectionPatternVersion.version).label("version"),
        )
        .group_by(PromptInjectionPatternVersion.pattern_key)
        .subquery()
    )
    statement = (
        select(PromptInjectionPatternVersion.pattern_text)
        .join(
            latest,
            and_(
                PromptInjectionPatternVersion.pattern_key == latest.c.pattern_key,
                PromptInjectionPatternVersion.version == latest.c.version,
            ),
        )
        .where(PromptInjectionPatternVersion.is_active.is_(True))
    )
    result = await session.execute(statement)
    for phrase in result.scalars().all():
        if re.search(re.escape(phrase), query, re.IGNORECASE):
            return phrase
    return None
