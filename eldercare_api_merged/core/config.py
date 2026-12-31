from functools import lru_cache
import json
import re
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


ALLOWED_APP_ENVS = frozenset({"development", "test", "staging", "production"})
_REDIS_PREFIX_RE = re.compile(r"^[A-Za-z0-9:_-]+$")


def parse_cors_origins(raw: str | list[str] | None) -> list[str]:
    """Parse and validate explicit CORS origins (no wildcards)."""
    if raw is None:
        return []
    if isinstance(raw, list):
        candidates = raw
    else:
        text = raw.strip()
        if not text:
            return []
        if text.startswith("["):
            loaded = json.loads(text)
            if not isinstance(loaded, list) or not all(
                isinstance(item, str) for item in loaded
            ):
                raise ValueError("CORS_ORIGINS JSON must be a list of origin strings.")
            candidates = loaded
        else:
            candidates = text.split(",")

    origins: list[str] = []
    seen: set[str] = set()
    for entry in candidates:
        cleaned = entry.strip().rstrip("/")
        if not cleaned:
            continue
        if cleaned == "*" or "*" in cleaned:
            raise ValueError("Wildcard CORS origins are not allowed.")
        parsed = urlsplit(cleaned)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                f"Invalid CORS origin {entry!r}; use scheme://host[:port] with no path."
            )
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in seen:
            seen.add(origin)
            origins.append(origin)
    return origins


class Settings(BaseSettings):
    app_name: str = "Elder Care API"
    app_description: str = "API for Elder Care Management System"
    app_version: str = "1.0.0"
    app_env: str = "development"
    debug: bool = False
    cors_origins: str = ""
    api_docs_enabled: bool | None = None
    trusted_proxies: str = ""

    database_url: str = Field(min_length=1)
    secret_key: str = Field(min_length=32)

    access_token_expire_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_idle_days: int = Field(default=7, ge=1, le=30)
    refresh_token_absolute_days: int = Field(default=30, ge=1, le=90)

    jwt_issuer: str = "elder-care-api"
    jwt_audience: str = "elder-care-mobile"


    # Redis
    redis_url: str = "redis://localhost:6379/0"
    redis_key_prefix: str = Field(default="", max_length=64)

    # Confirmed laboratory report files (local storage adapter)
    lab_report_storage_dir: str = "./private_uploads"

    # Local development opt-in for running POC analysis on synthetic DB uploads
    allow_dynamic_synthetic_poc: bool = False

    # Independent patient-report chatbot configuration
    openai_chatbot_model: str = Field(default="gpt-6-luna", min_length=1)
    chatbot_timeout_seconds: int = Field(default=90, ge=10, le=180)
    chatbot_lock_enabled: bool = True
    chatbot_lock_ttl_seconds: int | None = Field(default=None, ge=30, le=600)

    # ABDM / ABHA sandbox configuration (Phase 8 integration; sandbox-only).
    # Preview rehearsal defaults to False and is restricted to development.
    abdm_p1_preview_enabled: bool = False
    abdm_p1_sandbox_enabled: bool = False
    abdm_client_id: str = ""
    abdm_client_secret: SecretStr = SecretStr("")
    abdm_link_key: SecretStr = SecretStr("")

    # OTP (bypass defaults to False and is restricted to APP_ENV=development)
    otp_bypass_enabled: bool = False
    otp_expiry_minutes: int = Field(default=5, ge=1, le=60)
    otp_max_attempts: int = Field(default=5, ge=1, le=10)
    otp_resend_cooldown_seconds: int = Field(default=60, ge=30)
    otp_verification_ttl_seconds: int = Field(default=300, ge=60)

    # Route-specific Redis rate limiting (Phase 10, R-10)
    rate_limit_enabled: bool = True
    rate_limit_fail_closed: bool = False
    rate_limit_window_seconds: int = Field(default=60, ge=10, le=3600)
    rate_limit_login_per_window: int = Field(default=10, ge=1, le=1000)
    rate_limit_auth_otp_per_window: int = Field(default=10, ge=1, le=1000)
    rate_limit_send_otp_per_window: int = Field(default=5, ge=1, le=1000)
    rate_limit_verify_otp_per_window: int = Field(default=15, ge=1, le=1000)
    rate_limit_reset_password_per_window: int = Field(default=5, ge=1, le=1000)
    rate_limit_chatbot_per_window: int = Field(default=20, ge=1, le=1000)
    rate_limit_abdm_per_window: int = Field(default=15, ge=1, le=1000)
    rate_limit_family_per_window: int = Field(default=10, ge=1, le=1000)


    @property
    def otp_expiry_seconds(self) -> int:
        return self.otp_expiry_minutes * 60

    @property
    def parsed_cors_origins(self) -> list[str]:
        return parse_cors_origins(self.cors_origins)

    @property
    def parsed_trusted_proxies(self) -> frozenset[str]:
        return frozenset(
            entry.strip() for entry in self.trusted_proxies.split(",") if entry.strip()
        )

    @property
    def dynamic_synthetic_poc_enabled(self) -> bool:
        return self.app_env == "development" and self.allow_dynamic_synthetic_poc

    @property
    def should_expose_api_docs(self) -> bool:
        if self.api_docs_enabled is not None:
            return self.api_docs_enabled
        return self.app_env in {"development", "test"}

    @field_validator("app_env")
    @classmethod
    def validate_app_env(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in ALLOWED_APP_ENVS:
            allowed = ", ".join(sorted(ALLOWED_APP_ENVS))
            raise ValueError(
                f"Invalid APP_ENV {value!r}; expected one of: {allowed}."
            )
        return normalized

    @field_validator("redis_key_prefix")
    @classmethod
    def validate_redis_key_prefix(cls, value: str) -> str:
        cleaned = value.strip()
        if cleaned and not _REDIS_PREFIX_RE.fullmatch(cleaned):
            raise ValueError(
                "REDIS_KEY_PREFIX may only contain letters, digits, ':', '_', or '-'."
            )
        return cleaned

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, value: str) -> str:
        parse_cors_origins(value)
        return value

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @field_validator("refresh_token_absolute_days")
    @classmethod
    def absolute_expiry_must_cover_idle_expiry(cls, value, info):
        idle_days = info.data.get("refresh_token_idle_days", 7)
        if value < idle_days:
            raise ValueError(
                "REFRESH_TOKEN_ABSOLUTE_DAYS must be >= "
                "REFRESH_TOKEN_IDLE_DAYS"
            )
        return value

    @model_validator(mode="after")
    def validate_security_settings(self) -> "Settings":
        if self.otp_bypass_enabled and self.app_env != "development":
            raise ValueError(
                "OTP_BYPASS_ENABLED=true is only permitted when APP_ENV=development."
            )

        if self.abdm_p1_preview_enabled:
            if self.app_env != "development":
                raise ValueError(
                    "ABDM_P1_PREVIEW_ENABLED=true is only permitted when APP_ENV=development."
                )
            if self.abdm_p1_sandbox_enabled:
                raise ValueError(
                    "ABDM_P1_PREVIEW_ENABLED and ABDM_P1_SANDBOX_ENABLED cannot both be true."
                )

        link_key = self.abdm_link_key.get_secret_value()
        if link_key and (len(link_key) < 32 or link_key != link_key.strip()):
            raise ValueError(
                "ABDM_LINK_KEY must be at least 32 characters without leading or trailing whitespace."
            )

        if self.abdm_p1_sandbox_enabled:
            if self.app_env != "development":
                raise ValueError(
                    "ABDM_P1_SANDBOX_ENABLED=true is only permitted when APP_ENV=development."
                )
            if not self.abdm_client_id.strip().startswith("SBX_"):
                raise ValueError(
                    "ABDM_CLIENT_ID must be configured and start with 'SBX_' when ABDM_P1_SANDBOX_ENABLED=true."
                )
            if not self.abdm_client_secret.get_secret_value().strip():
                raise ValueError(
                    "ABDM_CLIENT_SECRET must be configured when ABDM_P1_SANDBOX_ENABLED=true."
                )
            if len(link_key) < 32:
                raise ValueError(
                    "ABDM_LINK_KEY must be at least 32 characters when ABDM_P1_SANDBOX_ENABLED=true."
                )

        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
