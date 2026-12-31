import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from core.config import Settings, settings
from core.rate_limit import configure_rate_limiting
from routes.auth import router as auth_router
from routes.ai_features import router as ai_features_router
from routes.lab_test_catalog import router as lab_test_catalog_router
from routes.patient_profiles import router as patient_profiles_router
from routes.lab_reports import router as lab_reports_router
from routes.patient_report_history import router as patient_report_history_router
from routes.lab_verification import router as lab_verification_router
from routes.report_chat import router as report_chat_router
from routes.chatbot import router as chatbot_router
from routes.chatbot_v2 import router as chatbot_v2_router
from routes.abha_p1 import router as abha_p1_router
from routes.care import router as care_router
from routes.family_connections import router as family_router


_DEV_CORS_ORIGINS = ["http://localhost:3000", "http://localhost:5173"]
_DEV_CORS_ORIGIN_REGEX = r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
_API_DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})
_logger = logging.getLogger("uvicorn.error")


def configure_security_headers(target_app: FastAPI, app_settings: Settings) -> None:
    """Attach baseline security headers without enabling HSTS on local HTTP."""
    enable_hsts = app_settings.app_env in {"staging", "production"}

    @target_app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        if request.url.path not in _API_DOCS_PATHS:
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'none'; frame-ancestors 'none'",
            )
        if request.url.path.startswith("/api/v1/"):
            response.headers.setdefault("Cache-Control", "private, no-store")
        if enable_hsts:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response


def configure_cors(target_app: FastAPI, app_settings: Settings) -> None:
    """Register CORS middleware for local dev or explicitly configured web origins."""
    configured = app_settings.parsed_cors_origins
    is_dev = app_settings.app_env.strip().lower() == "development"
    if is_dev:
        allow_origins = list(dict.fromkeys(_DEV_CORS_ORIGINS + configured))
        origin_regex = _DEV_CORS_ORIGIN_REGEX
    elif configured:
        allow_origins = configured
        origin_regex = None
    else:
        return

    target_app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_origin_regex=origin_regex,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["Retry-After"],
    )


def create_app(app_settings: Settings = settings) -> FastAPI:
    if app_settings.debug and app_settings.app_env in {"staging", "production"}:
        _logger.warning(
            "DEBUG=true is enabled in APP_ENV=%s; disable DEBUG outside local development.",
            app_settings.app_env,
        )
    expose_docs = app_settings.should_expose_api_docs
    application = FastAPI(
        title=app_settings.app_name,
        description=app_settings.app_description,
        version=app_settings.app_version,
        debug=app_settings.debug,
        docs_url="/docs" if expose_docs else None,
        redoc_url="/redoc" if expose_docs else None,
        openapi_url="/openapi.json" if expose_docs else None,
    )
    configure_security_headers(application, app_settings)
    configure_cors(application, app_settings)
    configure_rate_limiting(application, app_settings)

    application.include_router(auth_router, prefix="/api/v1")
    application.include_router(ai_features_router, prefix="/api/v1")
    application.include_router(lab_test_catalog_router, prefix="/api/v1")
    application.include_router(patient_profiles_router, prefix="/api/v1")
    application.include_router(lab_reports_router, prefix="/api/v1")
    application.include_router(patient_report_history_router, prefix="/api/v1")
    application.include_router(lab_verification_router, prefix="/api/v1")
    application.include_router(report_chat_router, prefix="/api/v1")
    application.include_router(chatbot_router, prefix="/api/v1")
    application.include_router(chatbot_v2_router, prefix="/api/v1")
    application.include_router(abha_p1_router, prefix="/api/v1")
    application.include_router(care_router, prefix="/api/v1")
    application.include_router(family_router, prefix="/api/v1")

    @application.get("/", tags=["Health"])
    def root():
        return {
            "message": f"Welcome to {app_settings.app_name}",
            "environment": app_settings.app_env,
            "status": "running",
        }

    @application.get("/health", tags=["Health"])
    def health_check():
        return {"status": "healthy", "service": app_settings.app_name}

    return application


app = create_app()
