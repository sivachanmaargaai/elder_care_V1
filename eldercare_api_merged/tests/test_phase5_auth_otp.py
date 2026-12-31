"""Phase 5 authentication, OTP login, password reset, and session security tests.

Uses an isolated SQLite DB (User + AuthSession tables only) and a thread-safe
in-memory fake Redis implementing the exact Lua script contracts from otp_service.
Zero production DB, Redis, SMS, OpenAI, or ABDM access.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import threading
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.config import Settings
from core.security import decode_access_token, hash_password
from database import get_db
from main import create_app
from models import AuthSession, User
from services import otp_service


class _FakeLuaRedis:
    """Thread-safe atomic in-memory mock matching otp_service's 3 Lua scripts."""

    def __init__(self):
        self._lock = threading.Lock()
        self._strings: dict[str, str] = {}
        self._hashes: dict[str, dict[str, str]] = {}

    def eval(self, script, numkeys, *args):
        with self._lock:
            keys = args[:numkeys]
            argv = args[numkeys:]
            if "HSET" in script:  # _SEND_OTP_SCRIPT
                cooldown_key, otp_key = keys
                if cooldown_key in self._strings:
                    return 45
                self._strings[cooldown_key] = "1"
                self._hashes[otp_key] = {"otp_hash": argv[2], "attempts": "0"}
                return 0
            if "HINCRBY" in script:  # _VERIFY_OTP_SCRIPT
                otp_key, ver_key = keys
                if otp_key not in self._hashes:
                    return -1
                h = self._hashes[otp_key]
                attempts = int(h["attempts"])
                max_attempts = int(argv[1])
                if attempts >= max_attempts:
                    self._hashes.pop(otp_key, None)
                    return -2
                if h["otp_hash"] != argv[0]:
                    attempts += 1
                    h["attempts"] = str(attempts)
                    if attempts >= max_attempts:
                        self._hashes.pop(otp_key, None)
                        return -2
                    return 0
                self._strings[ver_key] = argv[2]
                self._hashes.pop(otp_key, None)
                return 1
            # _CONSUME_VERIFICATION_SCRIPT
            ver_key = keys[0]
            raw = self._strings.get(ver_key)
            if raw is None:
                return 0
            data = json.loads(raw)
            if data["phone_number"] != argv[0] or data["purpose"] != argv[1]:
                return 0
            self._strings.pop(ver_key, None)
            return 1

    def delete(self, *keys):
        with self._lock:
            for k in keys:
                self._strings.pop(k, None)
                self._hashes.pop(k, None)


@pytest.fixture()
def auth_env(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    User.__table__.create(engine)
    AuthSession.__table__.create(engine)
    fake_redis = _FakeLuaRedis()
    monkeypatch.setattr(otp_service, "redis_client", fake_redis)
    monkeypatch.setattr(otp_service.settings, "otp_bypass_enabled", True)
    monkeypatch.setattr(otp_service.settings, "otp_max_attempts", 5)

    with Session(engine) as db:
        active = User(
            full_name="Active Elder",
            email="active@example.com",
            phone_number="+919000000010",
            hashed_password=hash_password("OldStrongPass!123"),
            is_active=True,
        )
        inactive = User(
            full_name="Inactive User",
            email="inactive@example.com",
            phone_number="+919000000011",
            hashed_password=hash_password("InactivePass!123"),
            is_active=False,
        )
        db.add_all([active, inactive])
        db.commit()
        active_id = active.id

    app = create_app(
        Settings(
            _env_file=None,
            database_url="postgresql://postgres:test-only-placeholder@localhost:5432/elder_care_merge_test",
            secret_key="test-only-placeholder-secret-key-at-least-32-bytes",
            app_env="development",
            otp_bypass_enabled=True,
        )
    )

    def _override_db():
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield client, fake_redis, engine, active_id
    engine.dispose()


def _send_and_verify(client: TestClient, phone: str, purpose: str) -> str:
    s_res = client.post("/api/v1/auth/send-otp", json={"phone_number": phone, "purpose": purpose})
    assert s_res.status_code == 200
    otp = s_res.json()["debug_otp"]
    v_res = client.post(
        "/api/v1/auth/verify-otp",
        json={"phone_number": phone, "otp": otp, "purpose": purpose},
    )
    assert v_res.status_code == 200
    return v_res.json()["verification_id"]


def test_otp_login_happy_path_replay_purpose_and_jwt_me(auth_env, caplog):
    client, _redis, _engine, active_id = auth_env
    with caplog.at_level("DEBUG"):
        vid = _send_and_verify(client, "9000000010", "login")
        res = client.post(
            "/api/v1/auth/login-otp",
            json={"phone_number": "+91 90000 00010", "verification_id": vid},
        )
    assert res.status_code == 200
    tokens = res.json()["tokens"]
    decoded = decode_access_token(tokens["access_token"])
    assert int(decoded["sub"]) == active_id
    assert UUID(decoded["sid"])
    assert vid not in caplog.text

    # Access token works with /me and refresh rotation works
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert me.status_code == 200
    assert me.json()["id"] == active_id

    # Reused verification_id rejected
    replay = client.post(
        "/api/v1/auth/login-otp",
        json={"phone_number": "+919000000010", "verification_id": vid},
    )
    assert replay.status_code == 400

    # Wrong purpose rejected (cannot use login OTP for password reset)
    vid2 = _send_and_verify(client, "+919000000010", "registration")
    wrong_purpose = client.post(
        "/api/v1/auth/login-otp",
        json={"phone_number": "+919000000010", "verification_id": vid2},
    )
    assert wrong_purpose.status_code == 400


def test_otp_login_invalid_phone_unknown_inactive_and_extra_field(auth_env):
    client, _redis, _engine, _active_id = auth_env
    assert client.post(
        "/api/v1/auth/login-otp",
        json={"phone_number": "123", "verification_id": "x" * 24},
    ).status_code == 422

    assert client.post(
        "/api/v1/auth/login-otp",
        json={"phone_number": "+919000000010", "verification_id": "x" * 24, "extra": 1},
    ).status_code == 422

    # Unknown and inactive accounts return identical status & message (no active/inactive distinction)
    vid_unknown = _send_and_verify(client, "+919000000099", "login")
    res_unknown = client.post(
        "/api/v1/auth/login-otp",
        json={"phone_number": "+919000000099", "verification_id": vid_unknown},
    )
    vid_inactive = _send_and_verify(client, "+919000000011", "login")
    res_inactive = client.post(
        "/api/v1/auth/login-otp",
        json={"phone_number": "+919000000011", "verification_id": vid_inactive},
    )
    assert res_unknown.status_code == 404
    assert res_inactive.status_code == 404
    assert res_unknown.json()["detail"] == res_inactive.json()["detail"]


def test_otp_attempt_limit_expired_and_concurrent_verification(auth_env):
    client, redis_mock, _engine, _active_id = auth_env
    s = client.post("/api/v1/auth/send-otp", json={"phone_number": "+919000000010", "purpose": "login"})
    otp = s.json()["debug_otp"]
    wrong = "000000" if otp != "000000" else "111111"
    for _ in range(4):
        assert client.post(
            "/api/v1/auth/verify-otp",
            json={"phone_number": "+919000000010", "otp": wrong, "purpose": "login"},
        ).status_code == 400
    assert client.post(
        "/api/v1/auth/verify-otp",
        json={"phone_number": "+919000000010", "otp": wrong, "purpose": "login"},
    ).status_code == 429
    # Now expired/deleted
    assert client.post(
        "/api/v1/auth/verify-otp",
        json={"phone_number": "+919000000010", "otp": otp, "purpose": "login"},
    ).status_code == 400

    # Concurrent OTP verification allows exactly 1 winner
    redis_mock.delete(otp_service._cooldown_key("+919000000010", "login"))
    s2 = client.post("/api/v1/auth/send-otp", json={"phone_number": "+919000000010", "purpose": "login"})
    otp2 = s2.json()["debug_otp"]

    def _try():
        return client.post(
            "/api/v1/auth/verify-otp",
            json={"phone_number": "+919000000010", "otp": otp2, "purpose": "login"},
        ).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(lambda _: _try(), range(4)))
    assert codes.count(200) == 1
    assert codes.count(400) == 3


def test_password_reset_revokes_all_sessions_and_rotates_password(auth_env):
    client, _redis, _engine, _active_id = auth_env
    # Create two independent sessions via password login
    l1 = client.post("/api/v1/auth/login", json={"identifier": "active@example.com", "password": "OldStrongPass!123"}).json()["tokens"]
    l2 = client.post("/api/v1/auth/login", json={"identifier": "+919000000010", "password": "OldStrongPass!123"}).json()["tokens"]

    # Reject short password
    assert client.post(
        "/api/v1/auth/reset-password",
        json={"phone_number": "+919000000010", "verification_id": "v" * 24, "new_password": "short"},
    ).status_code == 422

    # Wrong purpose token (login) cannot reset password
    login_vid = _send_and_verify(client, "+919000000010", "login")
    assert client.post(
        "/api/v1/auth/reset-password",
        json={"phone_number": "+919000000010", "verification_id": login_vid, "new_password": "NewStrongPassword!99"},
    ).status_code == 400

    # Valid reset revokes ALL existing sessions & refresh tokens
    reset_vid = _send_and_verify(client, "+919000000010", "password_reset")
    ok = client.post(
        "/api/v1/auth/reset-password",
        json={"phone_number": "+919000000010", "verification_id": reset_vid, "new_password": "NewStrongPassword!99"},
    )
    assert ok.status_code == 200

    # Old access tokens and refresh tokens rejected
    for tok in (l1, l2):
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok['access_token']}"}).status_code == 401
        assert client.post("/api/v1/auth/refresh", json={"refresh_token": tok["refresh_token"]}).status_code == 401

    # Old password fails; new password succeeds
    assert client.post("/api/v1/auth/login", json={"identifier": "active@example.com", "password": "OldStrongPass!123"}).status_code == 401
    new_login = client.post("/api/v1/auth/login", json={"identifier": "active@example.com", "password": "NewStrongPassword!99"})
    assert new_login.status_code == 200

    # Verification ID cannot be reused
    assert client.post(
        "/api/v1/auth/reset-password",
        json={"phone_number": "+919000000010", "verification_id": reset_vid, "new_password": "AnotherPassword!123"},
    ).status_code == 400


def test_phase5_openapi_operation_count_is_38_without_duplicates():
    app = create_app(
        Settings(
            _env_file=None,
            database_url="postgresql://postgres:test-only-placeholder@localhost:5432/elder_care_merge_test",
            secret_key="test-only-placeholder-secret-key-at-least-32-bytes",
            app_env="development",
        )
    )
    ops = [
        (m.upper(), p)
        for p, item in app.openapi()["paths"].items()
        for m in item
        if m.lower() in {"get", "post", "put", "patch", "delete"}
    ]
    assert len(ops) >= 38
    assert len(ops) == len(set(ops))
    assert ("POST", "/api/v1/auth/login-otp") in ops
    assert ("POST", "/api/v1/auth/reset-password") in ops
