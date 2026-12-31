"""Phase 10 security hardening, rate limiting, full auth matrix, and cross-feature tests."""

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
import threading
import time
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import SecretStr
import pytest
from redis.exceptions import RedisError
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.config import Settings
from core.dependencies import get_current_user
from core.rate_limit import _build_redis_key, _match_bucket, configure_rate_limiting
from core.security import create_access_token, hash_password
from database import get_db
from main import create_app
from models import AuthSession, FamilyConnection, User
from models.care import (
    CareAppointment,
    CareEmergencyContact,
    CareHistoryEntry,
    CareMedicine,
    CareSafetySettings,
    CareTask,
)
from models.chatbot import ChatConversation, ChatMessage
from services import abha_links


class _FakeRateRedis:
    """Thread-safe fixed-window Lua mock for core.rate_limit."""

    def __init__(self, fail=False):
        self._mu = threading.Lock()
        self._counts: dict[str, list] = {}
        self.fail = fail
        self.keys_seen: list[str] = []

    def eval(self, script, numkeys, key, window):
        if self.fail:
            raise RedisError("Redis unavailable")
        with self._mu:
            self.keys_seen.append(key)
            now = time.monotonic()
            entry = self._counts.get(key)
            if entry is None or entry[1] <= now:
                entry = [0, now + int(window)]
                self._counts[key] = entry
            entry[0] += 1
            ttl = max(1, int(entry[1] - now))
            return [entry[0], ttl]

    def expire_all(self):
        with self._mu:
            for entry in self._counts.values():
                entry[1] = time.monotonic() - 1


def _test_settings(**overrides):
    base = dict(
        _env_file=None,
        database_url="postgresql://postgres:test-only-placeholder@localhost:5432/elder_care_merge_test",
        secret_key="test-only-placeholder-secret-key-at-least-32-bytes",
        app_env="test",
        redis_key_prefix="p10_test:",
        rate_limit_enabled=True,
        rate_limit_window_seconds=60,
        rate_limit_login_per_window=2,
        rate_limit_send_otp_per_window=2,
        rate_limit_verify_otp_per_window=2,
        rate_limit_reset_password_per_window=2,
        rate_limit_auth_otp_per_window=2,
        rate_limit_chatbot_per_window=2,
        rate_limit_abdm_per_window=2,
        rate_limit_family_per_window=2,
    )
    base.update(overrides)
    return Settings(**base)


def test_final_70_openapi_operations_zero_duplicates():
    app = create_app(_test_settings(rate_limit_enabled=False))
    ops = [
        (m.upper(), p)
        for p, item in app.openapi()["paths"].items()
        for m in item
        if m.lower() in {"get", "post", "put", "patch", "delete"}
    ]
    assert len(ops) == 71
    assert len(ops) == len(set(ops))


def test_all_protected_routes_reject_unauthenticated():
    app = create_app(_test_settings(rate_limit_enabled=False))
    public = {
        ("GET", "/"),
        ("GET", "/health"),
        ("POST", "/api/v1/auth/register"),
        ("POST", "/api/v1/auth/login"),
        ("POST", "/api/v1/auth/login-otp"),
        ("POST", "/api/v1/auth/refresh"),
        ("POST", "/api/v1/auth/logout"),
        ("POST", "/api/v1/auth/send-otp"),
        ("POST", "/api/v1/auth/verify-otp"),
        ("POST", "/api/v1/auth/reset-password"),
    }
    schema = app.openapi()
    with TestClient(app) as client:
        checked = 0
        for path, item in schema["paths"].items():
            resolved = (
                path.replace("{patient_profile_id}", str(uuid4()))
                .replace("{patient_id}", str(uuid4()))
                .replace("{lab_report_id}", str(uuid4()))
                .replace("{conversation_id}", str(uuid4()))
                .replace("{medicine_id}", str(uuid4()))
                .replace("{appointment_id}", str(uuid4()))
                .replace("{task_id}", str(uuid4()))
                .replace("{contact_id}", str(uuid4()))
                .replace("{link_id}", str(uuid4()))
                .replace("{report_id}", str(uuid4()))
                .replace("{action}", "start")
                .replace("{permission}", "overview")
                .replace("{extraction_id}", str(uuid4()))
                .replace("{result_id}", str(uuid4()))
            )
            for method in item:
                m = method.upper()
                if m not in {"GET", "POST", "PUT", "PATCH", "DELETE"} or (m, path) in public:
                    continue
                resp = client.request(m, resolved, json={} if m in {"POST", "PUT", "PATCH"} else None)
                assert resp.status_code == 401, f"{m} {path} returned {resp.status_code}"
                checked += 1
        assert checked == 61


def test_rate_limiter_buckets_headers_spoof_protection_and_redis_failure():
    s = _test_settings()
    for method, path, bucket in [
        ("POST", "/api/v1/auth/login", "login"),
        ("POST", "/api/v1/auth/login-otp", "login_otp"),
        ("POST", "/api/v1/auth/send-otp", "send_otp"),
        ("POST", "/api/v1/auth/verify-otp", "verify_otp"),
        ("POST", "/api/v1/auth/reset-password", "reset_password"),
        ("POST", "/api/v1/chatbot/message", "chatbot_message"),
        ("POST", "/api/v1/chatbot-v2/message", "chatbot_message"),
        ("POST", f"/api/v1/auth/patient-profiles/{uuid4()}/abha/p1/start", "abdm"),
        ("POST", f"/api/v1/auth/patient-profiles/{uuid4()}/abha/p1/sandbox/start", "abdm"),
        ("POST", "/api/v1/family-connections", "family"),
        ("POST", f"/api/v1/family-connections/{uuid4()}/verify", "family"),
    ]:
        matched = _match_bucket(method, path, s)
        assert matched is not None and matched[0] == bucket
    assert _match_bucket("GET", "/health", s) is None

    # Enforce per-IP limit and ignore spoofed X-Forwarded-For from untrusted peer
    fake = _FakeRateRedis()
    app = FastAPI()
    configure_rate_limiting(app, s, redis_client=fake)

    @app.post("/api/v1/auth/login")
    def _login():
        return {"ok": True}

    @app.post("/api/v1/chatbot/message")
    def _chat():
        return {"ok": True}

    with TestClient(app) as client:
        assert client.post("/api/v1/auth/login", headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
        assert client.post("/api/v1/auth/login", headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 200
        r3 = client.post("/api/v1/auth/login", headers={"X-Forwarded-For": "3.3.3.3"})
        assert r3.status_code == 429
        assert int(r3.headers["retry-after"]) >= 1
        assert r3.headers["cache-control"] == "private, no-store"
        # Redis keys use prefix and SHA-256 digest (no raw IP stored)
        assert all(k.startswith("p10_test:rl:") for k in fake.keys_seen)
        assert not any("1.1.1.1" in k or "testclient" in k for k in fake.keys_seen)

        # Window expiry resets bucket
        fake.expire_all()
        assert client.post("/api/v1/auth/login").status_code == 200

        # Concurrent requests respect limit atomically
        fake.expire_all()
        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(lambda _: client.post("/api/v1/auth/login").status_code, range(4)))
        assert statuses.count(200) == 2 and statuses.count(429) == 2

    # Trusted proxy allows distinct forwarded IPs
    fake_tp = _FakeRateRedis()
    app_tp = FastAPI()
    configure_rate_limiting(app_tp, _test_settings(trusted_proxies="testclient"), redis_client=fake_tp)

    @app_tp.post("/api/v1/auth/login")
    def _login_tp():
        return {"ok": True}

    with TestClient(app_tp) as client:
        assert client.post("/api/v1/auth/login", headers={"X-Forwarded-For": "10.0.0.1"}).status_code == 200
        assert client.post("/api/v1/auth/login", headers={"X-Forwarded-For": "10.0.0.1"}).status_code == 200
        assert client.post("/api/v1/auth/login", headers={"X-Forwarded-For": "10.0.0.1"}).status_code == 429
        assert client.post("/api/v1/auth/login", headers={"X-Forwarded-For": "10.0.0.2"}).status_code == 200

    # RedisError: fail-open default vs fail-closed=True -> 503
    for fail_closed, expected in [(False, 200), (True, 503)]:
        app_err = FastAPI()
        configure_rate_limiting(app_err, _test_settings(rate_limit_fail_closed=fail_closed), redis_client=_FakeRateRedis(fail=True))

        @app_err.post("/api/v1/auth/login")
        def _login_err():
            return {"ok": True}

        with TestClient(app_err) as client:
            assert client.post("/api/v1/auth/login").status_code == expected


def test_security_headers_cache_control_hsts_and_docs_exposure():
    dev_app = create_app(_test_settings(app_env="development", rate_limit_enabled=False))
    prod_app = create_app(_test_settings(app_env="production", rate_limit_enabled=False))

    with TestClient(dev_app) as client:
        r = client.get("/health")
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert "strict-transport-security" not in r.headers
        assert client.get("/docs").status_code == 200
        api_r = client.get("/api/v1/auth/me")
        assert api_r.headers["cache-control"] == "private, no-store"

    with TestClient(prod_app) as client:
        r = client.get("/health")
        assert "max-age=31536000" in r.headers["strict-transport-security"]
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_cross_feature_synthetic_workflow(monkeypatch):
    monkeypatch.setattr(abha_links.settings, "abdm_link_key", SecretStr("synthetic-abdm-link-key-at-least-32-chars"))
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    User.__table__.create(engine)
    AuthSession.__table__.create(engine)
    FamilyConnection.__table__.create(engine)
    ChatConversation.__table__.create(engine)
    ChatMessage.__table__.create(engine)
    for model in (CareMedicine, CareAppointment, CareTask, CareEmergencyContact, CareSafetySettings, CareHistoryEntry):
        model.__table__.create(engine)

    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE care_groups (id CHAR(32) PRIMARY KEY, owner_user_id INTEGER, care_type VARCHAR, onboarding_completed_at DATETIME, created_at DATETIME DEFAULT CURRENT_TIMESTAMP)"))
        conn.execute(text(
            """CREATE TABLE patient_profiles (
                id CHAR(32) PRIMARY KEY, care_group_id CHAR(32) NOT NULL, linked_user_id INTEGER,
                relationship VARCHAR(40) NOT NULL, full_name VARCHAR(150) NOT NULL, photo BLOB,
                date_of_birth DATE, gender VARCHAR(30), blood_group VARCHAR(5),
                allergies JSON DEFAULT '[]' NOT NULL, medical_conditions JSON DEFAULT '[]' NOT NULL,
                abha_number VARCHAR(14), abha_verified BOOLEAN DEFAULT 0 NOT NULL,
                abha_sbx_fingerprint VARCHAR(64) UNIQUE, abha_sbx_ciphertext BLOB,
                abha_sbx_linked_at DATETIME,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
            )"""
        ))

    g_owner, g_cg = uuid4(), uuid4()
    p_owner, p_cg = uuid4(), uuid4()
    with Session(engine, expire_on_commit=False) as db:
        u_owner = User(id=1, full_name="Older Owner", email="owner@example.com", phone_number="+919000000201", hashed_password=hash_password("StrongPass!123"), is_active=True)
        u_cg = User(id=2, full_name="Care User", email="care@example.com", phone_number="+919000000202", hashed_password=hash_password("StrongPass!123"), is_active=True)
        db.add_all([u_owner, u_cg])
        db.flush()
        db.execute(text("INSERT INTO care_groups (id, owner_user_id, care_type) VALUES (:g1, 1, 'myself'), (:g2, 2, 'myself')"), {"g1": g_owner.hex, "g2": g_cg.hex})
        db.execute(
            text("INSERT INTO patient_profiles (id, care_group_id, linked_user_id, relationship, full_name, blood_group) VALUES (:p1, :g1, 1, 'self', 'Older Owner', 'O+'), (:p2, :g2, 2, 'self', 'Care User', 'A+')"),
            {"p1": p_owner.hex, "g1": g_owner.hex, "p2": p_cg.hex, "g2": g_cg.hex},
        )
        # Mocked encrypted ABHA link on owner profile
        abha_links.save(db, (1, p_owner), "ownerflow@sbx")
        db.commit()

    actor = [u_owner]
    app = create_app(_test_settings(rate_limit_enabled=False))
    app.dependency_overrides[get_current_user] = lambda: actor[0]
    app.dependency_overrides[get_db] = lambda: (yield from _session_gen(engine))

    buf = BytesIO()
    Image.new("RGB", (600, 600), "green").save(buf, "PNG")
    photo_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    with TestClient(app) as client:
        # 1. Owner profile photo update + Care Tab medicine + Chatbot conversation
        upd = client.patch(f"/api/v1/auth/patient-profiles/{p_owner}", json={"photo_base64": photo_b64, "allergies": ["Dust"]})
        assert upd.status_code == 200 and upd.json()["photo_base64"] is not None
        assert "abha_sbx_ciphertext" not in upd.json()
        assert client.post(f"/api/v1/care/{p_owner}/medicines", json={"name": "Atorvastatin", "dosage": "10 mg"}).status_code == 201
        conv = client.post("/api/v1/chatbot/conversations", json={"patient_profile_id": str(p_owner), "poc": True})
        assert conv.status_code == 201

        # 2. Invite Care User -> owner verifies & grants emergency only
        actor[0] = u_cg
        inv = client.post("/api/v1/family-connections", json={"phone": u_owner.phone_number, "permissions": ["emergency", "history"]})
        assert inv.status_code == 201
        link_id, code = inv.json()["id"], inv.json()["code"]
        actor[0] = u_owner
        assert client.post(f"/api/v1/family-connections/{link_id}/verify", json={"code": code}).status_code == 200
        assert client.post(f"/api/v1/family-connections/{link_id}/decision", json={"action": "approve", "permissions": ["emergency"]}).status_code == 200

        # 3. Caregiver accesses emergency ONLY; denied history, chatbot, care, patient-report-history
        actor[0] = u_cg
        emg = client.get(f"/api/v1/family-connections/{link_id}/shared/emergency")
        assert emg.status_code == 200 and emg.json()["blood_group"] == "O+"
        assert client.get(f"/api/v1/family-connections/{link_id}/shared/history").status_code == 403
        assert client.post("/api/v1/chatbot/conversations", json={"patient_profile_id": str(p_owner)}).status_code == 404
        assert client.get(f"/api/v1/care/{p_owner}").status_code == 404
        assert client.get(f"/api/v1/patient-report-history?patient_profile_id={p_owner}").status_code == 404

        # 4. Owner revokes -> caregiver loses access, owner retains full access
        actor[0] = u_owner
        assert client.post(f"/api/v1/family-connections/{link_id}/decision", json={"action": "revoke"}).status_code == 200
        assert client.get(f"/api/v1/care/{p_owner}").status_code == 200
        assert client.get(f"/api/v1/chatbot/conversations/{conv.json()['id']}/messages").status_code == 200
        actor[0] = u_cg
        assert client.get(f"/api/v1/family-connections/{link_id}/shared/emergency").status_code == 403

    engine.dispose()


def _session_gen(engine):
    with Session(engine, expire_on_commit=False) as db:
        yield db
