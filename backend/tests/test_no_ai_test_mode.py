from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.services.ai_provider_service import AIProviderService
from app.services.embedding_service import EmbeddingService


_TEST_DATABASE_URL = (
    "postgresql+asyncpg://college_app_user:test-only-password@127.0.0.1:54322/postgres"
)


def test_ai_provider_calls_can_only_be_disabled_in_test_environment():
    test_settings = Settings(
        ENVIRONMENT="test",
        AI_PROVIDER_CALLS_ENABLED=False,
        DATABASE_URL=_TEST_DATABASE_URL,
        DATABASE_APP_ROLE_URL=_TEST_DATABASE_URL,
    )
    assert test_settings.AI_PROVIDER_CALLS_ENABLED is False

    with pytest.raises(ValidationError, match="only in the isolated test environment"):
        Settings(ENVIRONMENT="development", AI_PROVIDER_CALLS_ENABLED=False)


@pytest.mark.asyncio
async def test_disabled_provider_generation_does_not_attempt_external_models(monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER_CALLS_ENABLED", False)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "valid-looking-gemini-test-key")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "valid-looking-openai-test-key")
    monkeypatch.setattr(settings, "XKIRO_API_KEY", "valid-looking-xkiro-test-key")

    service = AIProviderService()
    gemini = AsyncMock()
    openai = AsyncMock()
    xkiro = AsyncMock()
    monkeypatch.setattr(service, "_attempt_gemini", gemini)
    monkeypatch.setattr(service, "_attempt_openai", openai)
    monkeypatch.setattr(service, "_attempt_xkiro", xkiro)

    result = await service.generate_response(
        prompt="question",
        system_instruction="instructions",
        context_chunks=[],
    )

    assert result["provider"] == "UNAVAILABLE"
    assert result["answer_mode"] == "UNAVAILABLE"
    gemini.assert_not_awaited()
    openai.assert_not_awaited()
    xkiro.assert_not_awaited()


@pytest.mark.asyncio
async def test_provider_attempt_methods_refuse_disabled_mode(monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER_CALLS_ENABLED", False)
    service = AIProviderService()
    arguments = ("prompt", "instructions", [], "model")

    for attempt in (
        service._attempt_gemini,
        service._attempt_openai,
        service._attempt_xkiro,
    ):
        with pytest.raises(RuntimeError, match="External AI provider calls are disabled"):
            await attempt(*arguments)


@pytest.mark.asyncio
async def test_embedding_request_is_blocked_in_disabled_mode(monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER_CALLS_ENABLED", False)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "valid-looking-gemini-test-key")
    service = EmbeddingService()

    with pytest.raises(RuntimeError, match="External AI provider calls are disabled"):
        await service.get_embedding("test text")
