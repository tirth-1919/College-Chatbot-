"""College-scoped starter questions derived from approved knowledge."""

import json
import logging
import re
import uuid
from typing import Optional

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.knowledge import KnowledgeChunk

logger = logging.getLogger("college_chatbot.starter_questions")

_CACHE_TTL_SECONDS = 300
_STARTER_TEMPLATES = {
    "en": (
        "What does {college} say about {topic}?",
        "Where can I find {topic} information from {college}?",
        "Can you summarize the {topic} information available from {college}?",
    ),
    "hi": (
        "{college} में {topic} के बारे में क्या जानकारी दी गई है?",
        "{college} की {topic} संबंधी जानकारी कहाँ मिलेगी?",
        "{college} के {topic} की जानकारी का सार बताइए।",
    ),
    "gu": (
        "{college}માં {topic} વિશે કઈ માહિતી ઉપલબ્ધ છે?",
        "{college}ની {topic} સંબંધિત માહિતી ક્યાં મળશે?",
        "{college}ની {topic} અંગેની માહિતીનો સાર જણાવો.",
    ),
    "hinglish": (
        "{college} mein {topic} ke baare mein kya jaankari hai?",
        "{college} ki {topic} details kahaan milengi?",
        "{college} se {topic} ki jaankari ka short summary batao.",
    ),
}


def _topic_from_chunk(heading: Optional[str], category: Optional[str]) -> Optional[str]:
    topic = (heading or "").strip()
    if not topic:
        category_name = (category or "").strip().replace("_", " ")
        if category_name.upper() in {"", "OTHER", "GENERAL"}:
            return None
        topic = category_name.title()
    topic = re.sub(r"\s+", " ", topic).strip(" .:-")
    if len(topic) < 3 or len(topic) > 80:
        return None
    return topic


def _build_starter_questions(
    college_name: str,
    language: str,
    chunks: list[tuple[Optional[str], Optional[str]]],
) -> list[str]:
    topics: list[str] = []
    seen: set[str] = set()
    for heading, category in chunks:
        topic = _topic_from_chunk(heading, category)
        if topic and topic.casefold() not in seen:
            topics.append(topic)
            seen.add(topic.casefold())

    if not topics:
        return []

    templates = _STARTER_TEMPLATES.get(language, _STARTER_TEMPLATES["en"])
    clean_college_name = re.sub(r"\s+", " ", college_name).strip()
    return [
        template.format(college=clean_college_name, topic=topics[index % len(topics)])
        for index, template in enumerate(templates)
    ]


def _cached_questions(payload: str) -> Optional[list[str]]:
    try:
        value = json.loads(payload)
    except json.JSONDecodeError:
        logger.warning("Ignoring malformed starter-question cache entry.")
        return None
    if (
        isinstance(value, list)
        and len(value) == 3
        and all(isinstance(item, str) and item.strip() for item in value)
    ):
        return value
    logger.warning("Ignoring invalid starter-question cache entry.")
    return None


async def get_starter_questions(
    session: AsyncSession,
    college_id: uuid.UUID,
    college_name: str,
    language: str,
) -> list[str]:
    """Return three localized questions based only on live tenant knowledge."""
    normalized_language = language if language in _STARTER_TEMPLATES else "en"
    cache_key = f"chat:starter-questions:v1:{college_id}:{normalized_language}"
    cache = Redis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=0.25,
        socket_timeout=0.5,
    )
    try:
        try:
            cached = await cache.get(cache_key)
        except RedisError as exc:
            logger.warning(
                "Starter-question cache read failed; using database data (%s).",
                type(exc).__name__,
            )
            cached = None
        if cached:
            questions = _cached_questions(cached)
            if questions is not None:
                return questions

        result = await session.execute(
            select(KnowledgeChunk.heading, KnowledgeChunk.category)
            .where(
                KnowledgeChunk.college_id == college_id,
                KnowledgeChunk.status.in_(["APPROVED", "PUBLISHED"]),
                KnowledgeChunk.is_active.is_(True),
                KnowledgeChunk.embedding.is_not(None),
            )
            .order_by(KnowledgeChunk.updated_at.desc())
            .limit(100)
        )
        chunks: list[tuple[Optional[str], Optional[str]]] = []
        for row in result.all():
            heading, category = row
            chunks.append((heading, category))
        questions = _build_starter_questions(
            college_name,
            normalized_language,
            chunks,
        )
        if questions:
            try:
                await cache.set(
                    cache_key,
                    json.dumps(questions, ensure_ascii=False),
                    ex=_CACHE_TTL_SECONDS,
                )
            except RedisError as exc:
                logger.warning(
                    "Starter-question cache write failed (%s).",
                    type(exc).__name__,
                )
        return questions
    finally:
        try:
            await cache.aclose()
        except RedisError as exc:
            logger.warning(
                "Starter-question cache close failed (%s).",
                type(exc).__name__,
            )
