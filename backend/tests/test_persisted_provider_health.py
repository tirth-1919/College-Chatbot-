from datetime import datetime, timezone
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.ai_provider_service import AIProviderService
from app.services.provider_health import get_persisted_gemini_health
from app.main import app


@pytest.mark.asyncio
async def test_persisted_health_reports_configured_models_and_recent_status():
    last_checked = datetime(2026, 6, 15, 8, tzinfo=timezone.utc)
    rows = [
        SimpleNamespace(
            model="gemini-fast",
            success_count=3,
            failure_count=1,
            average_latency_ms=215.456,
            last_checked_at=last_checked,
        )
    ]
    session = SimpleNamespace(
        execute=AsyncMock(return_value=SimpleNamespace(all=lambda: rows))
    )

    health = await get_persisted_gemini_health(
        cast(AsyncSession, session),
        ["gemini-fast", "gemini-backup", "gemini-fast"],
        now=datetime(2026, 6, 15, 9, tzinfo=timezone.utc),
    )

    assert health == [
        {
            "provider": "GEMINI",
            "model": "gemini-fast",
            "status": "DEGRADED",
            "success_count_24h": 3,
            "failure_count_24h": 1,
            "average_latency_ms": 215.5,
            "last_checked_at": last_checked,
        },
        {
            "provider": "GEMINI",
            "model": "gemini-backup",
            "status": "UNKNOWN",
            "success_count_24h": 0,
            "failure_count_24h": 0,
            "average_latency_ms": None,
            "last_checked_at": None,
        },
    ]
    statement = str(session.execute.await_args.args[0])
    assert "ai_provider_events.provider_name" in statement
    assert "ai_provider_events.model_name" in statement
    assert "ai_provider_events.created_at" in statement


@pytest.mark.asyncio
async def test_provider_telemetry_persists_provider_and_model_without_prompt_text():
    added = []
    session = SimpleNamespace(
        add=added.append,
        flush=AsyncMock(),
    )

    persisted = await AIProviderService()._log_telemetry(
        session=cast(AsyncSession, session),
        event_type="GENERATION_FAILED",
        latency_ms=110,
        prompt_tokens=0,
        completion_tokens=0,
        error_message="Temporary provider error",
        provider_name="GEMINI",
        model_name="gemini-fast",
    )

    assert persisted is True
    assert len(added) == 1
    assert added[0].provider_name == "GEMINI"
    assert added[0].model_name == "gemini-fast"
    assert added[0].event_type == "GENERATION_FAILED"
    assert not hasattr(added[0], "prompt")


@pytest.mark.asyncio
async def test_ai_model_health_endpoint_rejects_unauthenticated_access():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/api/v1/super-admin/ai-model-health")

    assert response.status_code == 401
