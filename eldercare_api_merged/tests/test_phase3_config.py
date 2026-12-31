"""Isolated Phase 3 configuration, security, DI, and preservation tests.

No PostgreSQL, Redis, OpenAI, or ABDM network access is performed.
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import Request
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

from core import dependencies
from core.config import Settings
import database
from main import create_app
from services import extraction_session, hybrid_summary, otp_service


def _settings(**overrides) -> Settings:
    base = {
        "database_url": "postgresql://postgres:test-only-placeholder@localhost:5432/elder_care_merge_test",
        "secret_key": "test-only-placeholder-secret-key-at-least-32-bytes",
        "app_env": "development",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


# ── OTP bypass & APP_ENV validation ───────────────────────────────────────────


def test_otp_bypass_defaults_false_and_allowed_only_in_development():
    default_dev = _settings(app_env="development")
    assert default_dev.otp_bypass_enabled is False

    explicit_dev = _settings(app_env="development", otp_bypass_enabled=True)
    assert explicit_dev.otp_bypass_enabled is True


@pytest.mark.parametrize("env_name", ["staging", "production", "test"])
def test_otp_bypass_rejected_outside_development(env_name):
    with pytest.raises(ValueError, match="OTP_BYPASS_ENABLED"):
        _settings(app_env=env_name, otp_bypass_enabled=True)


@pytest.mark.parametrize("bad_env", ["", "   ", "unknown", "prod", "dev", "local"])
def test_invalid_or_unknown_app_env_rejected(bad_env):
    with pytest.raises(ValueError, match="Invalid APP_ENV"):
        _settings(app_env=bad_env, otp_bypass_enabled=True)
    with pytest.raises(ValueError, match="Invalid APP_ENV"):
        _settings(app_env=bad_env, otp_bypass_enabled=False)


# ── ABDM preview, sandbox & encryption key configuration ──────────────────────


def test_abdm_defaults_disabled_and_missing_creds_do_not_block_startup():
    s = _settings(app_env="production")
    assert s.abdm_p1_preview_enabled is False
    assert s.abdm_p1_sandbox_enabled is False
    assert s.abdm_client_id == ""
    assert s.abdm_client_secret.get_secret_value() == ""
    assert s.abdm_link_key.get_secret_value() == ""


def test_abdm_preview_allowed_only_in_development_without_sandbox():
    assert _settings(app_env="development", abdm_p1_preview_enabled=True).abdm_p1_preview_enabled is True

    for env_name in ("test", "staging", "production"):
        with pytest.raises(ValueError, match="ABDM_P1_PREVIEW_ENABLED"):
            _settings(app_env=env_name, abdm_p1_preview_enabled=True)

    with pytest.raises(ValueError, match="cannot both be true"):
        _settings(
            app_env="development",
            abdm_p1_preview_enabled=True,
            abdm_p1_sandbox_enabled=True,
            abdm_client_id="SBX_TEST_CLIENT",
            abdm_client_secret="test-only-secret",
            abdm_link_key="k" * 32,
        )


def test_abdm_sandbox_fails_safely_when_misconfigured_and_masks_secrets():
    with pytest.raises(ValueError, match="ABDM_CLIENT_ID"):
        _settings(
            app_env="development",
            abdm_p1_sandbox_enabled=True,
            abdm_client_id="NOT_SBX",
            abdm_client_secret="test-only-secret",
            abdm_link_key="k" * 32,
        )

    with pytest.raises(ValueError, match="ABDM_CLIENT_SECRET"):
        _settings(
            app_env="development",
            abdm_p1_sandbox_enabled=True,
            abdm_client_id="SBX_TEST_CLIENT",
            abdm_client_secret="",
            abdm_link_key="k" * 32,
        )

    with pytest.raises(ValueError, match="ABDM_LINK_KEY"):
        _settings(
            app_env="development",
            abdm_p1_sandbox_enabled=True,
            abdm_client_id="SBX_TEST_CLIENT",
            abdm_client_secret="test-only-secret",
            abdm_link_key="short",
        )

    with pytest.raises(ValueError, match="ABDM_LINK_KEY"):
        _settings(app_env="development", abdm_link_key=" " + "k" * 32)

    valid = _settings(
        app_env="development",
        abdm_p1_sandbox_enabled=True,
        abdm_client_id="SBX_TEST_CLIENT",
        abdm_client_secret="test-only-secret-value",
        abdm_link_key="k" * 32,
    )
    rendered = repr(valid)
    assert "test-only-secret-value" not in rendered
    assert ("k" * 32) not in rendered


# ── OpenAI summary model compatibility ────────────────────────────────────────


def test_openai_summary_model_canonical_and_deprecated_alias(monkeypatch, caplog):
    for var in (
        "OPENAI_SUMMARY_MODEL",
        "OPENAI_ANALYSIS_SUMMARY_MODEL",
        "OPENAI_LAB_REPORT_MODEL",
        "OPENAI_BLOOD_REPORT_MODEL",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setenv("OPENAI_SUMMARY_MODEL", "canonical-model")
    monkeypatch.setenv("OPENAI_ANALYSIS_SUMMARY_MODEL", "legacy-alias-model")
    assert hybrid_summary._resolve_summary_model() == "canonical-model"

    monkeypatch.delenv("OPENAI_SUMMARY_MODEL")
    with caplog.at_level("WARNING"):
        assert hybrid_summary._resolve_summary_model() == "legacy-alias-model"
    assert "OPENAI_ANALYSIS_SUMMARY_MODEL" in caplog.text

    monkeypatch.delenv("OPENAI_ANALYSIS_SUMMARY_MODEL")
    monkeypatch.setenv("OPENAI_LAB_REPORT_MODEL", "lab-model")
    assert hybrid_summary._resolve_summary_model() == "lab-model"

    monkeypatch.delenv("OPENAI_LAB_REPORT_MODEL")
    monkeypatch.setenv("OPENAI_BLOOD_REPORT_MODEL", "blood-model")
    assert hybrid_summary._resolve_summary_model() == "blood-model"

    monkeypatch.delenv("OPENAI_BLOOD_REPORT_MODEL")
    assert hybrid_summary._resolve_summary_model() == "gpt-6"


# ── Database, Redis prefix & auth dependency ──────────────────────────────────


def test_database_engine_hides_parameters():
    assert database.engine.hide_parameters is True


def test_redis_key_prefix_validation_and_namespacing(monkeypatch):
    with pytest.raises(ValueError, match="REDIS_KEY_PREFIX"):
        _settings(redis_key_prefix="bad prefix*")

    monkeypatch.setattr(otp_service.settings, "redis_key_prefix", "")
    assert otp_service._otp_key("+919000000000", "login") == "otp:login:+919000000000"
    assert extraction_session._session_key(uuid4()).startswith("eldercare:lab_extraction:")

    monkeypatch.setattr(otp_service.settings, "redis_key_prefix", "eldercare_merge_test:")
    assert otp_service._otp_key("+919000000000", "login") == "eldercare_merge_test:otp:login:+919000000000"
    assert otp_service._cooldown_key("+919000000000", "login") == "eldercare_merge_test:otp:cooldown:login:+919000000000"
    assert otp_service._verification_key("abc") == "eldercare_merge_test:phone-verification:abc"
    assert extraction_session._session_key(uuid4()).startswith("eldercare_merge_test:eldercare:lab_extraction:")


def test_get_current_user_attaches_auth_session_id(monkeypatch):
    session_id = uuid4()
    fake_user = SimpleNamespace(id=42, is_active=True)
    monkeypatch.setattr(
        dependencies,
        "decode_access_token",
        lambda token: {"type": "access", "sub": "42", "sid": str(session_id)},
    )
    monkeypatch.setattr(
        dependencies,
        "get_authenticated_user",
        lambda db, user_id, session_id: fake_user,
    )
    req = Request({"type": "http", "method": "GET", "path": "/", "headers": []})
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="fake-token")
    result = dependencies.get_current_user(request=req, credentials=creds, db=object())
    assert result is fake_user
    assert req.state.auth_session_id == session_id


# ── Security headers & API docs exposure ──────────────────────────────────────


def test_security_headers_and_docs_per_environment():
    dev_client = TestClient(create_app(_settings(app_env="development")))
    dev_res = dev_client.get("/health")
    assert dev_res.status_code == 200
    assert dev_res.headers["x-content-type-options"] == "nosniff"
    assert dev_res.headers["x-frame-options"] == "DENY"
    assert dev_res.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "strict-transport-security" not in dev_res.headers
    assert dev_res.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert dev_client.get("/openapi.json").status_code == 200

    prod_client = TestClient(create_app(_settings(app_env="production")))
    prod_res = prod_client.get("/health")
    assert prod_res.status_code == 200
    assert prod_res.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"
    assert prod_client.get("/openapi.json").status_code == 404
    assert prod_client.get("/docs").status_code == 404


# ── Chatbot, hybrid engine & added dependency preservation ────────────────────


def _iter_operations(app):
    """Expand FastAPI 0.168 _IncludedRouter wrappers to detect duplicate routes."""
    ops = []
    for route in app.routes:
        if type(route).__name__ == "_IncludedRouter":
            outer_prefix = getattr(getattr(route, "include_context", None), "prefix", "") or ""
            for sub in route.original_router.routes:
                sub_path = getattr(sub, "path", "")
                full_path = (outer_prefix.rstrip("/") + "/" + sub_path.lstrip("/")).rstrip("/") or "/"
                for method in getattr(sub, "methods", None) or set():
                    if method not in {"HEAD", "OPTIONS"}:
                        ops.append((method, full_path))
        else:
            path = getattr(route, "path", "").rstrip("/") or "/"
            for method in getattr(route, "methods", None) or set():
                if method not in {"HEAD", "OPTIONS"}:
                    ops.append((method, path))
    return ops


def test_canonical_chatbot_legacy_route_no_duplicates_and_new_deps_import():
    import cryptography  # noqa: F401
    import httpx  # noqa: F401
    import PIL  # noqa: F401
    from engine.hybrid_analysis import engine as hybrid_engine  # noqa: F401

    app = create_app(_settings(app_env="development"))
    seen = set()
    dups = []
    for key in _iter_operations(app):
        if key in seen:
            dups.append(key)
        seen.add(key)

    assert dups == []
    # Cross-check against generated OpenAPI schema (canonical routes preserved; grows cleanly across phases).
    openapi_ops = {
        (method.upper(), path.rstrip("/") or "/")
        for path, item in app.openapi()["paths"].items()
        for method in item
        if method.lower() in {"get", "post", "put", "patch", "delete"}
    }
    assert len(openapi_ops) >= 36
    assert openapi_ops <= seen
    assert ("POST", "/api/v1/chatbot/conversations") in openapi_ops
    assert ("GET", "/api/v1/chatbot/conversations") in openapi_ops
    assert ("GET", "/api/v1/chatbot/conversations/{conversation_id}/messages") in openapi_ops
    assert ("DELETE", "/api/v1/chatbot/conversations/{conversation_id}") in openapi_ops
    assert ("POST", "/api/v1/chatbot/message") in openapi_ops
    assert ("POST", "/api/v1/chat/report-assistant") in openapi_ops


@pytest.mark.parametrize("env_name", ["test", "staging", "production"])
def test_non_dev_envs_do_not_inherit_localhost_cors_but_honor_explicit_origins(env_name):
    client = TestClient(
        create_app(_settings(app_env=env_name, cors_origins="https://portal.example.com"))
    )
    dev_origin = client.options(
        "/api/v1/auth/login",
        headers={
            "Origin": "http://localhost:54321",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert "access-control-allow-origin" not in dev_origin.headers

    explicit = client.options(
        "/api/v1/auth/login",
        headers={
            "Origin": "https://portal.example.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert explicit.status_code == 200
    assert explicit.headers.get("access-control-allow-origin") == "https://portal.example.com"


def test_abdm_link_key_matches_backend_b_hmac_fernet_derivation():
    """Backend B derives Fernet keys via HMAC-SHA256 from any >=32-char UTF-8 root string.

    Requiring raw 44-char Fernet Base64 would break existing valid root keys such as
    secrets.token_urlsafe(48). Verify round-trip compatibility here.
    """
    import base64
    import hmac
    from cryptography.fernet import Fernet

    for root in (
        "non-base64-root-key-with-dashes-and-length-ok",
        "k" * 32,
    ):
        s = _settings(app_env="development", abdm_link_key=root)
        derived = hmac.digest(
            s.abdm_link_key.get_secret_value().encode(),
            b"abdm:sbx:link:v1:encryption",
            "sha256",
        )
        cipher = Fernet(base64.urlsafe_b64encode(derived))
        token = cipher.encrypt(b"synthetic-test-payload")
        assert cipher.decrypt(token) == b"synthetic-test-payload"
