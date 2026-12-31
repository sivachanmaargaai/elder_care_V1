"""Development-only P1 rehearsal with temporary, patient-scoped challenges.

No real ABHA number, Aadhaar, mobile number, password or ABDM token is accepted
or stored here. A live ABDM provider must be integrated and tested separately.
"""

import hmac
import secrets
from collections import OrderedDict
from threading import Lock
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException

from core.config import settings

TTL_SECONDS = 300
PREVIEW_TTL_SECONDS = 86400
MAX_ATTEMPTS = 5
MAX_ENTRIES = 512
_lock = Lock()
_challenges = OrderedDict()
_completed = OrderedDict()
_last_start = OrderedDict()


def preview_enabled():
    return (settings.app_env.strip().lower() == "development"
            and settings.abdm_p1_preview_enabled and not settings.abdm_p1_sandbox_enabled)


def _require_preview():
    if not preview_enabled():
        raise HTTPException(503, "ABDM sandbox integration is pending approval.")


def _purge(now):
    for cache in (_challenges, _completed, _last_start):
        for key, item in list(cache.items()):
            if item["expires"] <= now:
                cache.pop(key, None)
        while len(cache) >= MAX_ENTRIES:
            cache.popitem(last=False)


def status(scope):
    with _lock:
        _purge(monotonic())
        result = _completed.get(scope) if preview_enabled() else None
        return {
            "live_available": False,
            "preview_available": preview_enabled(),
            "preview": result["result"] if result else None,
        }


def start(scope, journey, method):
    _require_preview()
    if journey == "register" and method == "abha_address":
        raise HTTPException(422, "Choose mobile, ABHA number or Aadhaar for registration.")
    now = monotonic()
    with _lock:
        _purge(now)
        if scope in _last_start:
            raise HTTPException(429, "Wait 60 seconds before requesting another preview OTP.")
        for key, existing in list(_challenges.items()):
            if existing["scope"] == scope:
                _challenges.pop(key)
        challenge_id = uuid4()
        otp = f"{secrets.randbelow(1_000_000):06d}"
        _challenges[challenge_id] = {
            "scope": scope, "journey": journey, "method": method,
            "otp": otp, "attempts": 0, "verified": False,
            "expires": now + TTL_SECONDS,
        }
        _last_start[scope] = {"expires": now + 60}
    return {
        "challenge_id": str(challenge_id), "expires_in": TTL_SECONDS,
        "retry_after": 60, "preview_otp": otp, "preview_only": True,
    }


def _challenge(scope, challenge_id):
    item = _challenges.get(challenge_id)
    if item is None or item["scope"] != scope:
        raise HTTPException(404, "Preview challenge not found or expired.")
    return item


def verify(scope, challenge_id, otp):
    _require_preview()
    with _lock:
        _purge(monotonic())
        item = _challenge(scope, challenge_id)
        if item["verified"]:
            return {"addresses": item["addresses"], "preview_only": True}
        item["attempts"] += 1
        if not hmac.compare_digest(item["otp"], otp):
            if item["attempts"] >= MAX_ATTEMPTS:
                _challenges.pop(challenge_id)
            raise HTTPException(400, "Incorrect preview OTP. Please try again.")
        item["verified"] = True
        item.pop("otp")
        # These are explicitly fictional addresses, never sent to ABDM.
        prefix = challenge_id.hex[:8]
        item["addresses"] = [f"preview{prefix}{suffix}@sbx" for suffix in ("a", "b")]
        return {"addresses": item["addresses"], "preview_only": True}


def complete(scope, challenge_id, address):
    _require_preview()
    with _lock:
        now = monotonic()
        _purge(now)
        item = _challenge(scope, challenge_id)
        if not item["verified"] or address not in item["addresses"]:
            raise HTTPException(422, "Verify the preview OTP and choose a suggested address.")
        result = {
            "journey": item["journey"], "method": item["method"],
            "address": address, "preview_only": True, "abha_verified": False,
        }
        _completed[scope] = {"expires": now + PREVIEW_TTL_SECONDS, "result": result}
        _challenges.pop(challenge_id)
        return result


def reset(scope):
    _require_preview()
    with _lock:
        _completed.pop(scope, None)
        _last_start.pop(scope, None)
        for key, item in list(_challenges.items()):
            if item["scope"] == scope:
                _challenges.pop(key)
