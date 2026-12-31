"""Short-lived, encrypted ABDM sandbox state scoped to one patient and session family."""
import base64
import hashlib
import hmac
import json
from contextlib import contextmanager

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from redis.exceptions import RedisError

from core.config import settings
from services.otp_service import redis_client

TTL = 300
MAX_ATTEMPTS = 5


def _ns() -> str:
    return str(getattr(settings, "redis_key_prefix", "") or "")


def _key(label):
    return hmac.digest(settings.secret_key.encode(), b"abdm:sbx:v1:" + label, "sha256")


def _cipher():
    return Fernet(base64.urlsafe_b64encode(_key(b"encryption")))


def _prefix(scope):
    digest = hmac.new(_key(b"scope"), ":".join(map(str, scope)).encode(), hashlib.sha256)
    return _ns() + "abdm:sbx:v1:" + digest.hexdigest()


def _encode(prefix, state):
    return _cipher().encrypt(json.dumps({"scope": prefix, "state": state}).encode()).decode()


def _decode(prefix, value):
    if not value:
        return {}
    try:
        record = json.loads(_cipher().decrypt(value.encode()))
        if record["scope"] != prefix:
            raise ValueError
        return record["state"]
    except (InvalidToken, ValueError, KeyError, TypeError):
        raise HTTPException(503, "Invalid sandbox state. Start again.") from None


@contextmanager
def locked(scope):
    prefix = _prefix(scope)
    lock = redis_client.lock(prefix + ":lock", timeout=90, blocking=False)
    try:
        if not lock.acquire():
            raise HTTPException(409, "Another request is running for this profile.")
        try:
            yield prefix
        finally:
            lock.release()
    except RedisError:
        raise HTTPException(503, "Sandbox state unavailable. Check Redis.") from None


def load(prefix):
    return _decode(prefix, redis_client.get(prefix + ":state"))


def save(prefix, state, ttl=TTL):
    redis_client.set(prefix + ":state", _encode(prefix, state), ex=ttl)


def reserve_otp(prefix):
    if not redis_client.set(prefix + ":cooldown", "1", ex=60, nx=True):
        raise HTTPException(429, "Wait 60 seconds before requesting another OTP.")


def consume_attempt(prefix, state):
    state["attempts"] += 1
    remaining = redis_client.ttl(prefix + ":state")
    if remaining <= 0:
        raise HTTPException(404, "Challenge expired.")
    if state["attempts"] >= MAX_ATTEMPTS:
        redis_client.delete(prefix + ":state")
    else:
        save(prefix, state, remaining)


def _address_key(address):
    digest = hmac.new(_key(b"address"), address.strip().lower().encode(), hashlib.sha256)
    return _ns() + "abdm:sbx:v1:address:" + digest.hexdigest()


def link(prefix, result, ttl):
    address_key = _address_key(result["address"])
    saved = redis_client.eval("""
        if redis.call('exists', KEYS[1]) == 1 then return 0 end
        redis.call('set', KEYS[1], ARGV[1], 'EX', ARGV[3])
        redis.call('set', KEYS[2], ARGV[2], 'EX', ARGV[3])
        return 1
    """, 2, address_key, prefix + ":state", prefix, _encode(prefix, {"result": result}), ttl)
    if not saved:
        raise HTTPException(409, "Address already linked to another profile.")


def clear(prefix, state):
    if "result" in state:
        key = _address_key(state["result"]["address"])
        redis_client.eval("""
            if redis.call('get', KEYS[1]) == ARGV[1] then redis.call('del', KEYS[1]) end
        """, 1, key, prefix)
    redis_client.delete(prefix + ":state")
