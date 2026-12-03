"""In-Memory Sliding Window Rate Limiting Engine.

Defends sensitive authentication, chat, and support endpoints against brute force,
credential stuffing, denial of service (DoS), and resource abuse.
"""

import hashlib
import time
from collections import defaultdict
from typing import Callable, Dict, List
from fastapi import HTTPException, Request, status
from redis.asyncio import Redis
from redis.exceptions import RedisError
from app.core.config import settings
from app.core.logging import logger

ABUSE_VIOLATION_THRESHOLD = 3
ABUSE_VIOLATION_WINDOW_SECONDS = 300
TEMPORARY_BLOCK_SECONDS = 300

_RATE_LIMIT_SCRIPT = """
local blocked_ttl = redis.call('TTL', KEYS[2])
if blocked_ttl > 0 then
    return {-1, blocked_ttl}
end

redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, ARGV[1])
local request_count = redis.call('ZCARD', KEYS[1])
if request_count >= tonumber(ARGV[2]) then
    local violations = redis.call('INCR', KEYS[3])
    if violations == 1 then
        redis.call('EXPIRE', KEYS[3], tonumber(ARGV[4]))
    end
    if violations >= tonumber(ARGV[5]) then
        redis.call('SET', KEYS[2], '1', 'EX', tonumber(ARGV[6]))
        return {-1, tonumber(ARGV[6])}
    end
    return {0, tonumber(ARGV[3])}
end

redis.call('ZADD', KEYS[1], ARGV[7], ARGV[8])
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[3]))
return {1, 0}
"""


class InMemoryRateLimiter:
    """Sliding-window rate limiter tracking requests per IP per action bucket."""

    def __init__(self):
        # Maps bucket_key -> list of Unix timestamps
        self._records: Dict[str, List[float]] = defaultdict(list)

    def is_allowed(self, client_key: str, max_requests: int, window_seconds: int = 60) -> bool:
        """Determines if a request from client_key should be allowed under sliding window."""
        now = time.time()
        cutoff = now - window_seconds

        # Prune timestamps older than window
        timestamps = self._records[client_key]
        self._records[client_key] = [ts for ts in timestamps if ts > cutoff]

        if len(self._records[client_key]) >= max_requests:
            return False

        self._records[client_key].append(now)
        return True

    def reset(self):
        """Clears all stored rate limit records (useful for test isolation)."""
        self._records.clear()


# Global singleton instance
rate_limiter = InMemoryRateLimiter()


def _redis_client_for_request(request: Request) -> Redis:
    client = getattr(request.app.state, "rate_limit_redis", None)
    if client is None:
        client = Redis.from_url(settings.CELERY_BROKER_URL, decode_responses=True)
        request.app.state.rate_limit_redis = client
    return client


async def close_rate_limit_redis(app) -> None:
    client = getattr(app.state, "rate_limit_redis", None)
    if client is not None:
        await client.aclose()
        app.state.rate_limit_redis = None


def get_client_ip(request: Request) -> str:
    """Use the ASGI peer address; never trust a client-supplied forwarded header.

    When deployed behind a proxy, configure the ASGI server to accept forwarded
    headers only from explicitly trusted proxy addresses. The resulting peer
    address is then safe to use here.
    """
    if request.client and request.client.host:
        return request.client.host
    return "127.0.0.1"


def rate_limit(max_requests: int = 60, window_seconds: int = 60) -> Callable:
    """Enforce a shared Redis sliding window and temporary repeat-abuse blocks."""

    async def dependency(request: Request):
        client_ip = get_client_ip(request)
        route_path = request.url.path
        bucket_digest = hashlib.sha256(f"{client_ip}:{route_path}".encode("utf-8")).hexdigest()
        base_key = f"rate-limit:{{{bucket_digest}}}"
        now_ms = int(time.time() * 1000)
        try:
            result = await _redis_client_for_request(request).eval(
                _RATE_LIMIT_SCRIPT,
                3,
                f"{base_key}:window",
                f"{base_key}:block",
                f"{base_key}:violations",
                now_ms - window_seconds * 1000,
                max_requests,
                window_seconds,
                ABUSE_VIOLATION_WINDOW_SECONDS,
                ABUSE_VIOLATION_THRESHOLD,
                TEMPORARY_BLOCK_SECONDS,
                now_ms,
                f"{now_ms}:{time.perf_counter_ns()}",
            )
        except RedisError as exc:
            logger.error(
                "Shared rate-limit store unavailable for route %s: %s",
                route_path,
                type(exc).__name__,
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Rate limiting is temporarily unavailable. Please retry shortly.",
                headers={"Retry-After": "30"},
            ) from exc

        state = int(result[0])
        allowed = state == 1
        blocked = state == -1
        retry_after = max(1, int(result[1]))
        if not allowed:
            logger.warning(
                "Rate limit exceeded for route %s client_hash=%s retry_after=%s",
                route_path,
                bucket_digest[:12],
                retry_after,
            )
            if blocked:
                logger.error(
                    "Temporary rate-limit abuse block activated for route %s client_hash=%s",
                    route_path,
                    bucket_digest[:12],
                )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded. Maximum {max_requests} requests allowed per {window_seconds} seconds. Please wait before retrying.",
                headers={"Retry-After": str(retry_after)},
            )

    return dependency

