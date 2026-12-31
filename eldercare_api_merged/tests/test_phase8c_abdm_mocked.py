"""Phase 8C offline mocked ABDM/ABHA sandbox, gateway, crypto, and link-storage tests."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import threading
import time
from uuid import uuid4

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from main import create_app
from services import abdm_gateway, abdm_p1, abha_links


class _FakeLock:
    def __init__(self, store, name):
        self._store = store
        self._name = name
        self._held = False

    def acquire(self):
        with self._store._mu:
            if self._name in self._store._locks:
                return False
            self._store._locks.add(self._name)
            self._held = True
            return True

    def release(self):
        with self._store._mu:
            if self._held:
                self._store._locks.discard(self._name)
                self._held = False


class _FakeAbdmRedis:
    """Thread-safe in-memory Redis implementing exact commands used by abdm_challenges/gateway."""

    def __init__(self):
        self._mu = threading.Lock()
        self._kv: dict[str, tuple[str, float]] = {}
        self._locks: set[str] = set()

    def _alive(self, key):
        item = self._kv.get(key)
        if not item:
            return None
        val, exp = item
        if exp <= time.monotonic():
            self._kv.pop(key, None)
            return None
        return val, exp

    def get(self, key):
        with self._mu:
            item = self._alive(key)
            return item[0] if item else None

    def set(self, key, value, ex=None, nx=False):
        with self._mu:
            if nx and self._alive(key) is not None:
                return False
            exp = time.monotonic() + (ex if ex is not None else 3600)
            self._kv[key] = (value, exp)
            return True

    def delete(self, key):
        with self._mu:
            self._kv.pop(key, None)

    def ttl(self, key):
        with self._mu:
            item = self._alive(key)
            if not item:
                return -2
            return max(1, int(item[1] - time.monotonic()))

    def expire(self, key, seconds):
        with self._mu:
            item = self._alive(key)
            if not item:
                return False
            if seconds <= 0:
                self._kv.pop(key, None)
            else:
                self._kv[key] = (item[0], time.monotonic() + seconds)
            return True

    def lock(self, name, timeout=90, blocking=False):
        return _FakeLock(self, name)

    def eval(self, script, numkeys, *args):
        with self._mu:
            keys = args[:numkeys]
            argv = args[numkeys:]
            if "exists" in script:
                if self._alive(keys[0]) is not None:
                    return 0
                exp = time.monotonic() + int(argv[2])
                self._kv[keys[0]] = (argv[0], exp)
                self._kv[keys[1]] = (argv[1], exp)
                return 1
            item = self._alive(keys[0])
            if item and item[0] == argv[0]:
                self._kv.pop(keys[0], None)
            return 1


def _self_signed_rsa():
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "abdm-mock")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(priv.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(hours=1))
        .sign(priv, hashes.SHA256())
    )
    pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    return priv, pem


@pytest.fixture
def mocked_abdm(monkeypatch):
    fake_redis = _FakeAbdmRedis()
    monkeypatch.setattr(abdm_p1.challenges, "redis_client", fake_redis)
    monkeypatch.setattr(abdm_gateway, "redis_client", fake_redis)
    monkeypatch.setattr(abdm_gateway.settings, "app_env", "development")
    monkeypatch.setattr(abdm_gateway.settings, "abdm_p1_sandbox_enabled", True)
    monkeypatch.setattr(abdm_gateway.settings, "abdm_client_id", "SBX_MOCK_CLIENT")
    monkeypatch.setattr(abdm_gateway.settings, "abdm_client_secret", SecretStr("mock-secret"))
    monkeypatch.setattr(abdm_gateway.settings, "redis_key_prefix", "test_ns:")
    monkeypatch.setattr(abdm_p1.challenges.settings, "redis_key_prefix", "test_ns:")
    monkeypatch.setattr(abdm_gateway, "_token", "")
    monkeypatch.setattr(abdm_gateway, "_until", 0)
    monkeypatch.setattr(abdm_gateway, "_keys", {})
    return fake_redis


def test_abdm_openapi_count_and_no_duplicates():
    app = create_app()
    ops = [
        (m.upper(), p)
        for p, item in app.openapi()["paths"].items()
        for m in item
        if m.lower() in {"get", "post", "put", "patch", "delete"}
    ]
    assert len(ops) >= 49
    assert len(ops) == len(set(ops))
    for path in (
        "/api/v1/auth/patient-profiles/{patient_id}/abha/p1",
        "/api/v1/auth/patient-profiles/{patient_id}/abha/p1/sandbox/{action}",
        "/api/v1/auth/patient-profiles/{patient_id}/abha/p1/start",
        "/api/v1/auth/patient-profiles/{patient_id}/abha/p1/verify",
        "/api/v1/auth/patient-profiles/{patient_id}/abha/p1/complete",
    ):
        assert any(p == path for _, p in ops)


def test_disabled_sandbox_and_missing_credentials(monkeypatch):
    monkeypatch.setattr(abdm_gateway.settings, "abdm_p1_sandbox_enabled", False)
    with pytest.raises(HTTPException) as exc:
        abdm_gateway.gateway_token()
    assert exc.value.status_code == 503
    with pytest.raises(HTTPException) as exc2:
        abdm_p1.handle((1, uuid4(), uuid4()), "status")
    assert exc2.value.status_code == 503


def test_gateway_token_cert_caching_rsa_oaep_sha1_and_errors(mocked_abdm, monkeypatch):
    priv, pem = _self_signed_rsa()
    hits = {"session": 0, "cert": 0}

    def _fake_request(self, method, url, headers=None, json=None, params=None):
        req = httpx.Request(method, url)
        if url == abdm_gateway.SESSION:
            hits["session"] += 1
            return httpx.Response(200, json={"accessToken": "tok-1", "expiresIn": 600, "tokenType": "bearer"}, request=req)
        if url.endswith("public/certificate"):
            hits["cert"] += 1
            return httpx.Response(200, json={"publicKey": pem, "encryptionAlgorithm": "RSA/ECB/OAEPWithSHA-1AndMGF1Padding"}, request=req)
        raise AssertionError(url)

    monkeypatch.setattr(httpx.Client, "request", _fake_request)
    assert abdm_gateway.gateway_token() == "tok-1"
    assert abdm_gateway.gateway_token() == "tok-1"
    assert hits["session"] == 1

    ct_b64 = abdm_gateway.encrypt("123456")
    ct_b64_2 = abdm_gateway.encrypt("654321")
    assert hits["cert"] == 1
    import base64
    plain = priv.decrypt(
        base64.b64decode(ct_b64),
        padding.OAEP(mgf=padding.MGF1(hashes.SHA1()), algorithm=hashes.SHA1(), label=None),
    )
    assert plain == b"123456"
    assert ct_b64_2

    # Timeout -> 504, 429 -> 429, 401 -> 502
    def _timeout(self, *a, **kw):
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(httpx.Client, "request", _timeout)
    with pytest.raises(HTTPException) as exc:
        abdm_gateway._request(abdm_gateway.BASE + "phr/app/login/search", {})
    assert exc.value.status_code == 504

    monkeypatch.setattr(httpx.Client, "request", lambda self, *a, **kw: httpx.Response(429, json={}))
    with pytest.raises(HTTPException) as exc:
        abdm_gateway._request(abdm_gateway.BASE + "phr/app/login/search", {})
    assert exc.value.status_code == 429

    monkeypatch.setattr(httpx.Client, "request", lambda self, *a, **kw: httpx.Response(401, json={}))
    with pytest.raises(HTTPException) as exc:
        abdm_gateway._request(abdm_gateway.BASE + "phr/app/login/search", {})
    assert exc.value.status_code == 502


def test_full_mocked_login_register_replay_expiry_and_redis_prefix(mocked_abdm, monkeypatch):
    monkeypatch.setattr(abdm_gateway, "encrypt", lambda value, abha=False: "enc")
    calls = []

    def _call(path, body=None, **kwargs):
        calls.append(path)
        if path.endswith("request/otp"):
            return {"txnId": "txn-1"}
        if path.endswith("/verify"):
            return {
                "authResult": "success",
                "txnId": "txn-1",
                "users": [{"abhaAddress": "parent@sbx"}] if path.startswith("login") else [],
                "tokens": {"token": "t-tok"},
            }
        if path == "enrollment/suggestion":
            return {"abhaAddressList": ["newparent"]}
        if path == "enrollment/isExists":
            return False
        if path == "enrollment/enrol":
            return {"tokens": {"token": "s-tok"}, "phrDetails": {"abhaAddress": ["newparent@sbx"]}}
        if path == "login/verify/user":
            return {"token": "s-tok", "refreshToken": "r-tok"}
        raise AssertionError(path)

    monkeypatch.setattr(abdm_gateway, "call", _call)
    scope = (1, uuid4(), uuid4())
    prefix = abdm_p1.challenges._prefix(scope)
    assert prefix.startswith("test_ns:abdm:sbx:v1:")

    start = abdm_p1.handle(scope, "start", {"consent": True, "journey": "link", "identifier": "9000000000"})
    form = {"consent": True, "journey": "link", "identifier": "9000000000", "challenge_id": start["challenge_id"], "otp": "123456"}
    # Cooldown 429
    with pytest.raises(HTTPException) as exc:
        abdm_p1.handle(scope, "start", {"consent": True, "journey": "link", "identifier": "9000000000"})
    assert exc.value.status_code == 429
    # Wrong owner 404
    with pytest.raises(HTTPException) as exc:
        abdm_p1.handle((2, scope[1], scope[2]), "verify", form)
    assert exc.value.status_code == 404
    # Verify + replay blocked + complete + reset
    ver = abdm_p1.handle(scope, "verify", form)
    assert ver["addresses"] == ["parent@sbx"]
    with pytest.raises(HTTPException):
        abdm_p1.handle(scope, "verify", form)
    form["address"] = "parent@sbx"
    linked = abdm_p1.handle(scope, "complete", form)
    assert linked == {"stage": "linked", "address": "parent@sbx", "sandbox_only": True}
    # Duplicate link on another profile -> 409
    other = (2, uuid4(), uuid4())
    mocked_abdm.set(abdm_p1.challenges._prefix(other) + ":state", abdm_p1.challenges._encode(abdm_p1.challenges._prefix(other), {
        "id": "c2", "stage": "choose", "addresses": ["parent@sbx"], "method": "mobile", "token": "t-tok", "txn": "txn-1",
    }))
    with pytest.raises(HTTPException) as exc:
        abdm_p1.handle(other, "complete", {"consent": True, "challenge_id": "c2", "address": "parent@sbx"})
    assert exc.value.status_code == 409
    # Reset releases
    abdm_p1.handle(scope, "reset")
    assert abdm_p1.handle(scope, "status") is None


def test_sanitized_gateway_error_never_leaks_secret(mocked_abdm, monkeypatch, caplog):
    monkeypatch.setattr(
        httpx.Client,
        "request",
        lambda self, *a, **kw: httpx.Response(400, json={"password": "SUPER_SECRET_PASSWORD", "code": "ABDM-9999:"}),
    )
    with pytest.raises(HTTPException) as exc:
        abdm_gateway._request(abdm_gateway.BASE + "phr/app/enrollment/enrol", {"password": "SUPER_SECRET_PASSWORD"})
    assert "SUPER_SECRET_PASSWORD" not in exc.value.detail
    assert "SUPER_SECRET_PASSWORD" not in caplog.text
    diag = mocked_abdm.get("test_ns:abdm:sbx:last-enrol-error")
    assert diag and "field=password" in diag and "SUPER_SECRET_PASSWORD" not in diag


def test_abha_links_hmac_fernet_roundtrip_and_invalid_key(monkeypatch):
    monkeypatch.setattr(abha_links.settings, "abdm_link_key", SecretStr("short"))
    with pytest.raises(HTTPException) as exc:
        abha_links._key(b"lookup")
    assert exc.value.status_code == 503

    monkeypatch.setattr(abha_links.settings, "abdm_link_key", SecretStr("a-valid-abdm-link-key-at-least-32-chars-long"))
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    g1, g2, p1, p2 = uuid4(), uuid4(), uuid4(), uuid4()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE care_groups (id CHAR(32) PRIMARY KEY, owner_user_id INTEGER)"))
        conn.execute(text(
            """CREATE TABLE patient_profiles (
                id CHAR(32) PRIMARY KEY, care_group_id CHAR(32), linked_user_id INTEGER,
                relationship VARCHAR(40), full_name VARCHAR(150), photo BLOB, date_of_birth DATE,
                gender VARCHAR(30), blood_group VARCHAR(5), allergies JSON, medical_conditions JSON,
                abha_number VARCHAR(14), abha_verified BOOLEAN DEFAULT 0,
                abha_sbx_fingerprint VARCHAR(64) UNIQUE, abha_sbx_ciphertext BLOB,
                abha_sbx_linked_at DATETIME, created_at DATETIME, updated_at DATETIME
            )"""
        ))
        conn.execute(text("INSERT INTO users VALUES (1), (2)"))
        conn.execute(text("INSERT INTO care_groups VALUES (:g1, 1), (:g2, 2)"), {"g1": g1.hex, "g2": g2.hex})
        conn.execute(text("INSERT INTO patient_profiles (id, care_group_id, relationship, full_name) VALUES (:p1, :g1, 'self', 'A'), (:p2, :g2, 'self', 'B')"), {"p1": p1.hex, "g1": g1.hex, "p2": p2.hex, "g2": g2.hex})

    with Session(engine) as db:
        abha_links.save(db, (1, p1), "eldername@sbx")
        st = abha_links.status(db, (1, p1), {"address": "eldername@sbx"})
        assert st["stage"] == "linked" and st["address"] == "***name@sbx" and st["session_active"] is True
        # Unauthorized access blocked
        with pytest.raises(HTTPException) as exc:
            abha_links.status(db, (2, p1), None)
        assert exc.value.status_code == 404
        # Duplicate fingerprint rejected with 409
        with pytest.raises(HTTPException) as exc:
            abha_links.save(db, (2, p2), "eldername@sbx")
        assert exc.value.status_code == 409
        # Unlink clears all 3 fields
        abha_links.unlink(db, (1, p1))
        assert abha_links.status(db, (1, p1), None) is None
    engine.dispose()
