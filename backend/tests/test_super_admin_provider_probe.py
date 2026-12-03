import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from app.api.v1.super_admin import test_ai_provider_connectivity as probe_provider_endpoint
from app.api.v1.super_admin import get_usage_analytics
from app.core.config import settings
from app.models.ai import AIProviderEvent


def _context(provider="gemini", model="gemini-test"):
    config = SimpleNamespace(
        id=uuid.uuid4(), provider_name=provider, model_name=model,
        timeout_seconds=3, max_retries=0,
    )
    session = SimpleNamespace(add=Mock())
    return config, session


@pytest.mark.asyncio
async def test_provider_probe_reports_unavailable_without_credentials_and_persists_no_secret():
    config, session = _context()
    with patch("app.api.v1.super_admin.SuperAdminRepository") as repo_type, patch.object(
        settings, "GEMINI_API_KEY", "placeholder-gemini-key"
    ), patch("app.api.v1.super_admin.ai_provider_service._attempt_gemini", new=AsyncMock()) as probe:
        repo_type.return_value.get_ai_config = AsyncMock(return_value=config)
        response = await probe_provider_endpoint(config.id, SimpleNamespace(role="SUPER_ADMIN"), session)

    assert response.success is False
    assert response.data.status == "UNAVAILABLE"
    assert "credentials" in response.message.lower()
    probe.assert_not_awaited()
    event = session.add.call_args.args[0]
    assert isinstance(event, AIProviderEvent)
    assert event.event_type == "PROVIDER_PROBE_FAILED"
    assert "placeholder" not in (event.error_message or "")


@pytest.mark.asyncio
async def test_provider_probe_measures_real_mocked_response_without_disclosing_key():
    config, session = _context()
    secret = "test-secret-never-return-this"
    with patch("app.api.v1.super_admin.SuperAdminRepository") as repo_type, patch.object(
        settings, "GEMINI_API_KEY", secret
    ), patch("app.api.v1.super_admin.ai_provider_service._attempt_gemini", new=AsyncMock(return_value={
        "text": "OK", "prompt_tokens": 5, "completion_tokens": 1,
    })) as probe:
        repo_type.return_value.get_ai_config = AsyncMock(return_value=config)
        response = await probe_provider_endpoint(config.id, SimpleNamespace(role="SUPER_ADMIN"), session)

    assert response.success is True
    assert response.data.status == "SUCCESS"
    assert response.data.latency_ms >= 0
    assert secret not in response.model_dump_json()
    probe.assert_awaited_once()
    event = session.add.call_args.args[0]
    assert event.event_type == "PROVIDER_PROBE_SUCCESS"
    assert event.prompt_tokens == 5 and event.completion_tokens == 1


@pytest.mark.asyncio
async def test_provider_probe_failure_does_not_echo_raw_provider_error_or_secret():
    config, session = _context(provider="openai", model="safe-model")
    secret = "openai-secret-never-return-this"
    failure = RuntimeError(f"request failed with {secret}")
    with patch("app.api.v1.super_admin.SuperAdminRepository") as repo_type, patch.object(
        settings, "OPENAI_API_KEY", secret
    ), patch("app.api.v1.super_admin.ai_provider_service._attempt_openai", new=AsyncMock(side_effect=failure)):
        repo_type.return_value.get_ai_config = AsyncMock(return_value=config)
        response = await probe_provider_endpoint(config.id, SimpleNamespace(role="SUPER_ADMIN"), session)

    assert response.success is False
    assert secret not in response.model_dump_json()
    event = session.add.call_args.args[0]
    assert secret not in (event.error_message or "")
    assert event.error_message == "RuntimeError"


@pytest.mark.asyncio
async def test_empty_usage_analytics_reports_zero_observations_and_unknown_cost():
    row = SimpleNamespace(
        total_queries=0, prompt_tokens=0, completion_tokens=0,
        avg_latency=0.0, fallback_events=0,
    )
    question_result = Mock()
    question_result.scalar.return_value = 0
    top_result = Mock()
    top_result.all.return_value = []
    session = SimpleNamespace(execute=AsyncMock(side_effect=[question_result, top_result]))
    with patch("app.api.v1.super_admin.SuperAdminRepository") as repo_type:
        repo_type.return_value.get_token_analytics = AsyncMock(return_value=row)
        response = await get_usage_analytics(SimpleNamespace(role="SUPER_ADMIN"), session)
    assert response.data.total_queries == 0
    assert response.data.total_tokens == 0
    assert response.data.average_latency_ms == 0
    assert response.data.fallback_rate_percent == 0
    assert response.data.estimated_cost_usd is None
    assert response.data.top_colleges == []

