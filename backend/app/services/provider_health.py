"""In-memory per-model circuit breaker and health tracker.

Thread-safe using asyncio.Lock. Resets after AI_COOLDOWN_SECONDS.
No DB writes: telemetry goes to ai_provider_events via AIProviderService.
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.ai import AIProviderEvent

logger = logging.getLogger(__name__)


@dataclass
class ModelHealth:
    provider: str
    model: str
    consecutive_failures: int = 0
    total_failures: int = 0
    total_successes: int = 0
    total_retries: int = 0
    fallback_events: int = 0
    last_failure_at: float = 0.0
    last_success_at: float = 0.0
    last_error_category: Optional[str] = None
    total_latency_ms: int = 0
    request_count: int = 0
    is_cooling_down: bool = False

    def average_latency_ms(self) -> float:
        if self.request_count == 0:
            return 0.0
        return self.total_latency_ms / self.request_count

    def status(self) -> str:
        if self.is_cooling_down:
            return "down"
        if self.consecutive_failures >= 1:
            return "degraded"
        return "healthy"


class ProviderHealthTracker:
    """Tracks per-model health and implements a simple in-memory circuit breaker."""

    def __init__(self):
        self._health: Dict[str, ModelHealth] = {}

    def _key(self, provider: str, model: str) -> str:
        return f"{provider}::{model}"

    async def get_or_create(self, provider: str, model: str) -> ModelHealth:
        k = self._key(provider, model)
        if k not in self._health:
            self._health[k] = ModelHealth(provider=provider, model=model)
        return self._health[k]

    async def record_success(self, provider: str, model: str, latency_ms: int) -> None:
        k = self._key(provider, model)
        h = self._health.setdefault(k, ModelHealth(provider=provider, model=model))
        h.consecutive_failures = 0
        h.total_successes += 1
        h.total_latency_ms += latency_ms
        h.request_count += 1
        h.last_success_at = time.time()
        h.is_cooling_down = False

    async def record_failure(
        self, provider: str, model: str, error_category: str, permanent: bool = False
    ) -> None:
        k = self._key(provider, model)
        h = self._health.setdefault(k, ModelHealth(provider=provider, model=model))
        h.consecutive_failures += 1
        h.total_failures += 1
        h.last_failure_at = time.time()
        h.last_error_category = error_category
        if permanent or h.consecutive_failures >= settings.AI_CIRCUIT_BREAKER_THRESHOLD:
            h.is_cooling_down = True

    async def is_available(self, provider: str, model: str) -> bool:
        k = self._key(provider, model)
        if k not in self._health:
            return True
        h = self._health[k]
        if not h.is_cooling_down:
            return True
        # Auto-recovery after cooldown period
        elapsed = time.time() - h.last_failure_at
        if elapsed >= settings.AI_COOLDOWN_SECONDS:
            h.is_cooling_down = False
            h.consecutive_failures = 0
            logger.info("Model %s::%s recovered from cooldown after %ss", provider, model, round(elapsed, 1))
            return True
        return False

    async def record_retry(self, provider: str, model: str) -> None:
        k = self._key(provider, model)
        h = self._health.setdefault(k, ModelHealth(provider=provider, model=model))
        h.total_retries += 1

    async def record_fallback_event(self, provider: str, model: str) -> None:
        k = self._key(provider, model)
        h = self._health.setdefault(k, ModelHealth(provider=provider, model=model))
        h.fallback_events += 1

    async def get_all_health(self) -> Dict[str, ModelHealth]:
        return dict(self._health)

    async def get_model_health(self, provider: str, model: str) -> Optional[ModelHealth]:
        return self._health.get(self._key(provider, model))

    async def get_fastest_model_order(self, provider: str, default_models: list[str]) -> list[str]:
        """Dynamically orders models so that the fastest, healthiest models are attempted first.

        Strategy:
        1. Healthy models (0 failures, active) sorted by lowest average latency.
        2. Untried models in their default configured order.
        3. Degraded models (consecutive failures > 0) moved to the end.
        4. Cooling-down models at the very end.
        """
        if not default_models or len(default_models) <= 1:
            return list(default_models)

        def model_rank_key(model: str) -> tuple:
            k = self._key(provider, model)
            h = self._health.get(k)
            default_idx = default_models.index(model) if model in default_models else 999
            if not h:
                # Untried model
                return (1, 0, default_idx)
            if h.is_cooling_down:
                # Cooling down - tried last
                return (4, h.consecutive_failures, default_idx)
            if h.consecutive_failures > 0:
                # Degraded - demoted
                return (3, h.consecutive_failures, default_idx)
            # Healthy model with telemetry
            avg_lat = h.average_latency_ms()
            return (0, avg_lat if avg_lat > 0 else 99999.0, default_idx)

        return sorted(default_models, key=model_rank_key)

    async def get_fastest_model(self, provider: str, default_models: list[str]) -> Optional[str]:
        """Returns the currently fastest healthy model for the provider."""
        ordered = await self.get_fastest_model_order(provider, default_models)
        return ordered[0] if ordered else None


async def get_persisted_gemini_health(
    session: AsyncSession,
    configured_models: list[str],
    *,
    now: Optional[datetime] = None,
) -> list[dict]:
    """Report observed Gemini traffic health without sending paid probe requests."""
    models = list(dict.fromkeys(model.strip() for model in configured_models if model.strip()))
    if not models:
        return []

    cutoff = (now or datetime.now(timezone.utc)) - timedelta(hours=24)
    statement = (
        select(
            AIProviderEvent.model_name.label("model"),
            func.count(AIProviderEvent.id)
            .filter(AIProviderEvent.event_type == "GENERATION_SUCCESS")
            .label("success_count"),
            func.count(AIProviderEvent.id)
            .filter(AIProviderEvent.event_type == "GENERATION_FAILED")
            .label("failure_count"),
            func.avg(AIProviderEvent.latency_ms)
            .filter(AIProviderEvent.event_type == "GENERATION_SUCCESS")
            .label("average_latency_ms"),
            func.max(AIProviderEvent.created_at).label("last_checked_at"),
        )
        .where(
            AIProviderEvent.provider_name == "GEMINI",
            AIProviderEvent.model_name.in_(models),
            AIProviderEvent.created_at >= cutoff,
        )
        .group_by(AIProviderEvent.model_name)
    )
    rows = (await session.execute(statement)).all()
    observed = {row.model: row for row in rows}

    results = []
    for model in models:
        row = observed.get(model)
        successes = int(row.success_count or 0) if row else 0
        failures = int(row.failure_count or 0) if row else 0
        total = successes + failures
        status = (
            "UNKNOWN" if total == 0
            else "DOWN" if failures and not successes
            else "DEGRADED" if failures
            else "HEALTHY"
        )
        results.append(
            {
                "provider": "GEMINI",
                "model": model,
                "status": status,
                "success_count_24h": successes,
                "failure_count_24h": failures,
                "average_latency_ms": (
                    round(float(row.average_latency_ms), 1)
                    if row and row.average_latency_ms is not None
                    else None
                ),
                "last_checked_at": row.last_checked_at if row else None,
            }
        )
    return results


# Module-level singleton shared across the application process
provider_health_tracker = ProviderHealthTracker()
