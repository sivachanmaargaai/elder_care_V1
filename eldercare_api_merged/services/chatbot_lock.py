"""Distributed Redis turn lock for chatbot conversations (R-13).

Prevents concurrent paid LLM calls on the same conversation across workers
without holding database locks across external model requests. Falls back to
the durable database optimistic turn_count guard if Redis is unavailable.
"""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import logging
import secrets
from uuid import UUID

from fastapi import HTTPException
from redis import Redis
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from core.config import settings

logger = logging.getLogger("uvicorn.error")

_RENEW_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[2]))
end
return 0
"""

_RELEASE_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""

_redis_client: Redis | None = None


def get_lock_redis_client() -> Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
        )
    return _redis_client


def _lock_key(conversation_id: UUID) -> str:
    prefix = str(getattr(settings, "redis_key_prefix", "") or "")
    return f"{prefix}chatbot:turn_lock:{conversation_id}"


def _ttl_ms(ttl_seconds: int | None = None) -> int:
    if ttl_seconds is not None:
        return max(1, int(ttl_seconds * 1000))
    configured = getattr(settings, "chatbot_lock_ttl_seconds", None)
    if configured is not None:
        return int(configured) * 1000
    return max(int(settings.chatbot_timeout_seconds) + 30, 120) * 1000


@dataclass(slots=True)
class TurnLockHandle:
    key: str
    token: str
    ttl_ms: int
    active: bool
    client: Redis | None = None


def acquire_turn_lock(
    conversation_id: UUID,
    *,
    redis_client: Redis | None = None,
    ttl_seconds: int | None = None,
) -> TurnLockHandle:
    """Atomically acquire a conversation turn lock or raise 409 on contention."""
    if not getattr(settings, "chatbot_lock_enabled", True) and redis_client is None:
        return TurnLockHandle(key="", token="", ttl_ms=0, active=False, client=None)

    key = _lock_key(conversation_id)
    token = secrets.token_hex(16)
    ttl_ms = _ttl_ms(ttl_seconds)
    client = redis_client if redis_client is not None else get_lock_redis_client()
    try:
        acquired = client.set(key, token, nx=True, px=ttl_ms)
    except RedisError:
        logger.warning("CHATBOT_LOCK_REDIS_UNAVAILABLE action=acquire")
        return TurnLockHandle(key=key, token=token, ttl_ms=ttl_ms, active=False, client=None)

    if not acquired:
        raise HTTPException(
            status_code=409,
            detail="A message is already being processed for this conversation. Please retry.",
        )
    return TurnLockHandle(key=key, token=token, ttl_ms=ttl_ms, active=True, client=client)


def renew_turn_lock(handle: TurnLockHandle) -> bool:
    if not handle.active or handle.client is None:
        return False
    try:
        return bool(handle.client.eval(_RENEW_SCRIPT, 1, handle.key, handle.token, handle.ttl_ms))
    except RedisError:
        logger.warning("CHATBOT_LOCK_REDIS_UNAVAILABLE action=renew")
        return False


def release_turn_lock(handle: TurnLockHandle) -> bool:
    if not handle.active or handle.client is None:
        return False
    try:
        return bool(handle.client.eval(_RELEASE_SCRIPT, 1, handle.key, handle.token))
    except RedisError:
        logger.warning("CHATBOT_LOCK_REDIS_UNAVAILABLE action=release")
        return False
    finally:
        handle.active = False


@asynccontextmanager
async def conversation_turn_lock(
    conversation_id: UUID,
    *,
    redis_client: Redis | None = None,
    ttl_seconds: int | None = None,
    renew_interval_seconds: float | None = None,
):
    """Async context manager with heartbeat renewal and cancellation-safe release."""
    handle = await run_in_threadpool(
        acquire_turn_lock,
        conversation_id,
        redis_client=redis_client,
        ttl_seconds=ttl_seconds,
    )
    renew_task: asyncio.Task | None = None
    if handle.active:
        interval = (
            renew_interval_seconds
            if renew_interval_seconds is not None
            else max(handle.ttl_ms / 3000.0, 1.0)
        )

        async def _heartbeat():
            try:
                while handle.active:
                    await asyncio.sleep(interval)
                    if not handle.active:
                        break
                    renewed = await run_in_threadpool(renew_turn_lock, handle)
                    if not renewed:
                        break
            except asyncio.CancelledError:
                pass

        renew_task = asyncio.create_task(_heartbeat())
    try:
        yield handle
    finally:
        if renew_task is not None:
            renew_task.cancel()
            try:
                await renew_task
            except asyncio.CancelledError:
                pass
        if handle.active:
            await asyncio.shield(run_in_threadpool(release_turn_lock, handle))
