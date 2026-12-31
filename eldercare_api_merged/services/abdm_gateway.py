"""Sandbox-only ABDM transport. Never return gateway secrets to the app."""
import base64
import logging
import re
from datetime import datetime, timezone
from threading import Lock
from time import monotonic
from uuid import uuid4

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import HTTPException
from redis.exceptions import RedisError

from core.config import settings
from services.otp_service import redis_client

BASE = "https://abhasbx.abdm.gov.in/abha/api/v3/"
SESSION = "https://dev.abdm.gov.in/api/hiecm/gateway/v3/sessions"
logger = logging.getLogger("uvicorn.error.abdm")
_lock = Lock()
_key_lock = Lock()
_token = ""
_until = 0
_keys = {}


def _ns() -> str:
    return str(getattr(settings, "redis_key_prefix", "") or "")


def enabled():
    return settings.app_env.lower() == "development" and settings.abdm_p1_sandbox_enabled


def _request(url, body=None, headers=None, params=None):
    request_headers = {
        "REQUEST-ID": str(uuid4()),
        "TIMESTAMP": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "X-CM-ID": "sbx",
        **(headers or {}),
    }
    request_id = request_headers["REQUEST-ID"]
    operation = url.removeprefix(BASE) if url != SESSION else "sessions"
    logger.info("ABDM request operation=%s request_id=%s", operation, request_id)
    try:
        with httpx.Client(timeout=10, trust_env=False) as client:
            response = client.request("GET" if body is None else "POST", url,
                                      headers=request_headers, json=body, params=params)
        logger.info("ABDM response operation=%s request_id=%s status=%s",
                    operation, request_id, response.status_code)
        if operation in ("phr/app/enrollment/isExists", "phr/app/enrollment/enrol"):
            step = operation.rsplit("/", 1)[-1]
            try:
                redis_client.set(
                    _ns() + "abdm:sbx:last-" + step,
                    f"request_id={request_id} status={response.status_code}",
                    ex=900,
                )
            except RedisError:
                logger.warning("ABDM diagnostic unavailable request_id=%s", request_id)
        if response.status_code == 429:
            raise HTTPException(429, "ABDM rate limit reached. Try again later.")
        if response.status_code in (401, 403):
            raise HTTPException(502, "ABDM authorization failed. Check sandbox access.")
        if response.status_code in (400, 404, 409, 422):
            try:
                error = response.json()
            except ValueError:
                error = response.text[:4096]
            code = str(error.get("code", "")).split(":")[0].strip() if isinstance(error, dict) else ""
            message = {
                "ABDM-1107": "ABDM rejected the authentication scope.",
                "ABDM-1211": "ABDM could not find this account.",
                "ABDM-9999": "Check the identifier or restart the expired transaction.",
            }.get(code, "ABDM rejected the request. Check the details.")
            if operation in ("phr/app/enrollment/enrol", "phr/app/enrollment/isExists") or operation.endswith("/request/otp"):
                # Match known field labels only. Never log or echo the raw response.
                hints = str(error)[:8192]
                match = re.search(r"\bABDM-\d{4}\b", hints)
                safe_code = match.group() if match else "unclassified"
                hints = "".join(c for c in hints.lower() if c.isascii() and c.isalpha())
                field = "unknown"
                for key, label in (
                    ("statecode", "State code"), ("districtcode", "District code"),
                    ("pincode", "PIN code"), ("password", "Password"),
                    ("abhaaddress", "ABHA address"), ("transactionid", "Transaction"),
                    ("firstname", "First name"), ("lastname", "Last name"),
                    ("dateofbirth", "Date of birth"), ("yearofbirth", "Birth year"),
                    ("monthofbirth", "Birth month"), ("dayofbirth", "Birth day"),
                    ("statename", "State"), ("districtname", "District"),
                    ("gender", "Gender"),
                    ("loginid", "Login identifier"), ("scope", "Authentication method"),
                    ("mobile", "Mobile number"), ("txnid", "Transaction"),
                    ("address", "Street address"),
                ):
                    if key in hints:
                        message = f"ABDM rejected the {label}. Check it and try again."
                        field = key
                        break
                logger.info("ABDM validation request_id=%s code=%s field=%s",
                            request_id, safe_code, field)
                reason = "unspecified"
                if "alreadyexists" in hints or "uniqueabhaaddress" in hints:
                    reason = "taken"
                    message = "That address is already registered. Choose another address or sign in."
                elif "invalidabhaaddress" in hints:
                    reason = "invalid-format"
                elif "invalidtransaction" in hints:
                    reason = "expired-transaction"
                    message = "The registration transaction expired. Request a fresh OTP."
                elif "password" in hints:
                    reason = "password"
                try:
                    redis_client.set(
                        _ns() + (
                            "abdm:sbx:last-otp-error" if operation.endswith("/request/otp")
                            else "abdm:sbx:last-availability-error" if operation.endswith("/isExists")
                            else "abdm:sbx:last-enrol-error"
                        ),
                        f"request_id={request_id} code={safe_code} field={field} reason={reason}",
                        ex=900,
                    )
                except RedisError:
                    logger.warning("ABDM diagnostic unavailable request_id=%s", request_id)
                if safe_code != "unclassified":
                    message += f" ({safe_code})"
                if field == "unknown":
                    message += f" Request ID: {request_id}"
            raise HTTPException(400, message)
        response.raise_for_status()
        if not response.content:
            raise HTTPException(502, "ABDM returned an empty response.")
        try:
            return response.json()
        except ValueError:
            if url.endswith("/certificate"):
                return response.text
            raise
    except httpx.TimeoutException:
        raise HTTPException(504, "ABDM timed out. Check the outcome before retrying.") from None
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "ABDM sandbox request failed.") from None


def gateway_token():
    global _token, _until
    if not enabled() or not settings.abdm_client_id.startswith("SBX_") or not settings.abdm_client_secret.get_secret_value():
        raise HTTPException(503, "Enable the sandbox and configure ABDM credentials in the backend.")
    with _lock:
        if monotonic() >= _until:
            result = _request(SESSION, {
                "clientId": settings.abdm_client_id,
                "clientSecret": settings.abdm_client_secret.get_secret_value(),
                "grantType": "client_credentials",
            })
            if not isinstance(result, dict) or not isinstance(result.get("accessToken"), str) or not result["accessToken"].strip():
                raise HTTPException(502, "ABDM did not issue a session token.")
            lifetime = result.get("expiresIn")
            if (type(lifetime) is not int or lifetime <= 0
                    or str(result.get("tokenType", "bearer")).lower() != "bearer"):
                raise HTTPException(502, "Invalid ABDM session metadata.")
            _token = result["accessToken"]
            _until = monotonic() + min(1100, max(0, lifetime - 30))
        return _token


def call(path, body=None, *, transaction=None, params=None, abha=False):
    headers = {"Authorization": "Bearer " + gateway_token()}
    if transaction:
        headers["T-token"] = "Bearer " + transaction
    return _request(BASE + ("" if abha else "phr/app/") + path, body, headers, params)


def public_key(abha=False):
    gateway_token()
    with _key_lock:
        cached = _keys.get(abha)
        if cached and cached[0] > monotonic():
            return cached[1]
        raw = call("profile/public/certificate" if abha else "login/public/certificate", abha=abha)
        if isinstance(raw, dict):
            algorithm = raw.get("encryptionAlgorithm") or raw.get("algorithm")
            if algorithm and str(algorithm).upper() != "RSA/ECB/OAEPWITHSHA-1ANDMGF1PADDING":
                raise HTTPException(502, "Unsupported ABDM encryption algorithm.")
            raw = raw.get("publicKey") or raw.get("certificate")
        try:
            data = raw.strip().encode()
            lifetime = 600
            certificate = None
            if b"BEGIN CERTIFICATE" in data:
                certificate = x509.load_pem_x509_certificate(data)
            elif b"BEGIN PUBLIC KEY" in data:
                key = serialization.load_pem_public_key(data)
            else:
                der = base64.b64decode(b"".join(data.split()), validate=True)
                try:
                    certificate = x509.load_der_x509_certificate(der)
                except ValueError:
                    key = serialization.load_der_public_key(der)
            if certificate is not None:
                now = datetime.now(timezone.utc)
                if not certificate.not_valid_before_utc <= now < certificate.not_valid_after_utc:
                    raise ValueError
                lifetime = min(lifetime, (certificate.not_valid_after_utc - now).total_seconds())
                key = certificate.public_key()
            if not isinstance(key, rsa.RSAPublicKey):
                raise ValueError
        except (AttributeError, TypeError, ValueError):
            raise HTTPException(502, "Unrecognized ABDM public certificate.") from None
        _keys[abha] = (monotonic() + lifetime, key)
        return key


def encrypt(value, abha=False):
    key = public_key(abha)
    try:
        encrypted = key.encrypt(value.encode(), padding.OAEP(
            mgf=padding.MGF1(hashes.SHA1()), algorithm=hashes.SHA1(), label=None))
    except ValueError:
        raise HTTPException(422, "Input too long for sandbox encryption.") from None
    return base64.b64encode(encrypted).decode()
