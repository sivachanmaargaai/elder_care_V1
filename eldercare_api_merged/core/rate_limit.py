"""Route-specific Redis fixed-window rate limiting middleware (Phase 10, R-10)."""

import hashlib
import logging
import re

import jwt
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from redis import Redis
from redis.exceptions import RedisError

from core.config import Settings
from core.security import decode_access_token

logger = logging.getLogger("uvicorn.error")

_FIXED_WINDOW_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
end
local ttl = redis.call('TTL', KEYS[1])
if ttl < 0 then
    ttl = tonumber(ARGV[1])
end
return {current, ttl}
"""

_ABDM_POST_RE = re.compile(
    r"^/api/v1/auth/patient-profiles/[^/]+/abha/p1(?:/(?:start|verify|complete|sandbox/[^/]+))?$"
)
_FAMILY_POST_RE = re.compile(
    r"^/api/v1/family-connections(?:/[^/]+/(?:verify|decision))?$"
)


def _match_bucket(method: str, path: str, s: Settings) -> tuple[str, int, bool] | None:
    """Return (bucket_name, max_requests, prefer_user_id) for sensitive POST routes."""
    if method != "POST":
        return None
    if path == "/api/v1/auth/login":
        return ("login", s.rate_limit_login_per_window, False)
    if path == "/api/v1/auth/login-otp":
        return ("login_otp", s.rate_limit_auth_otp_per_window, False)
    if path == "/api/v1/auth/send-otp":
        return ("send_otp", s.rate_limit_send_otp_per_window, False)
    if path == "/api/v1/auth/verify-otp":
        return ("verify_otp", s.rate_limit_verify_otp_per_window, False)
    if path == "/api/v1/auth/reset-password":
        return ("reset_password", s.rate_limit_reset_password_per_window, False)
    if path in {"/api/v1/chatbot/message", "/api/v1/chatbot-v2/message"}:
        return ("chatbot_message", s.rate_limit_chatbot_per_window, True)
    if _ABDM_POST_RE.fullmatch(path):
        return ("abdm", s.rate_limit_abdm_per_window, True)
    if _FAMILY_POST_RE.fullmatch(path):
        return ("family", s.rate_limit_family_per_window, True)
    return None


def _client_ip(request: Request, trusted_proxies: frozenset[str]) -> str:
    peer = request.client.host if request.client and request.client.host else "unknown"
    if peer in trusted_proxies:
        forwarded = request.headers.get("x-forwarded-for", "")
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    return peer


def _subject_key(request: Request, app_settings: Settings, prefer_user_id: bool) -> str:
    if prefer_user_id:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
            try:
                payload = decode_access_token(token)
                sub = payload.get("sub")
                if sub is not None and str(sub):
                    return f"user:{sub}"
            except (jwt.InvalidTokenError, ValueError, TypeError):
                pass
    return f"ip:{_client_ip(request, app_settings.parsed_trusted_proxies)}"


def _build_redis_key(prefix: str, bucket: str, subject: str) -> str:
    digest = hashlib.sha256(subject.encode("utf-8")).hexdigest()[:32]
    return f"{prefix}rl:{bucket}:{digest}"


def configure_rate_limiting(
    target_app: FastAPI,
    app_settings: Settings,
    redis_client: Redis | None = None,
) -> None:
    """Attach route-specific Redis rate limiting without global throttling."""
    if not app_settings.rate_limit_enabled:
        return

    client = redis_client or Redis.from_url(
        app_settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=1,
        socket_timeout=1,
    )
    window = app_settings.rate_limit_window_seconds

    @target_app.middleware("http")
    async def rate_limit_middleware(request: Request, call_next):
        matched = _match_bucket(request.method.upper(), request.url.path, app_settings)
        if matched is None:
            return await call_next(request)

        bucket, limit, prefer_user = matched
        subject = _subject_key(request, app_settings, prefer_user)
        key = _build_redis_key(app_settings.redis_key_prefix, bucket, subject)
        try:
            count, ttl = client.eval(_FIXED_WINDOW_SCRIPT, 1, key, window)
            count_int = int(count)
            retry_after = max(int(ttl), 1)
        except RedisError:
            logger.warning("RATE_LIMIT_REDIS_UNAVAILABLE bucket=%s", bucket)
            if app_settings.rate_limit_fail_closed:
                return JSONResponse(
                    status_code=503,
                    content={"detail": "Request throttling service temporarily unavailable."},
                    headers={"Cache-Control": "private, no-store"},
                )
            return await call_next(request)

        if count_int > limit:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Please try again later."},
                headers={
                    "Retry-After": str(retry_after),
                    "Cache-Control": "private, no-store",
                },
            )
        return await call_next(request)
