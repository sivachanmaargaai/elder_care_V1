# Elder Care v1

Full-stack **Elder Care Management System** containing the FastAPI backend (`eldercare_api_merged/`) and the Flutter mobile/web frontend (`elder_care_merged/`).

> **Demo / POC Notice:** This repository is intended for local development and internal demonstration. Clinical report standardization, hybrid analysis rules, and AI chatbot interpretations currently target **lipid (cholesterol) reports only**, are **not medically verified**, and are **not intended for clinical or production use**.

---

## Table of Contents

- [Repository Structure](#repository-structure)
- [Tech Stack](#tech-stack)
- [Prerequisites](#prerequisites)
- [1. Clone the Repository](#1-clone-the-repository)
- [2. Backend Setup (`eldercare_api_merged`)](#2-backend-setup-eldercare_api_merged)
  - [2.1 Python Virtual Environment & Dependencies](#21-python-virtual-environment--dependencies)
  - [2.2 PostgreSQL Setup](#22-postgresql-setup)
  - [2.3 Redis Setup](#23-redis-setup)
  - [2.4 Environment Configuration (`.env`)](#24-environment-configuration-env)
  - [2.5 Database Migrations & Admin Setup](#25-database-migrations--admin-setup)
  - [2.6 Start & Verify the Backend Server](#26-start--verify-the-backend-server)
  - [2.7 Backend API Modules](#27-backend-api-modules)
  - [2.8 Testing with Postman & Sample Report](#28-testing-with-postman--sample-report)
  - [2.9 Run Backend Automated Tests](#29-run-backend-automated-tests)
- [3. Frontend Setup (`elder_care_merged`)](#3-frontend-setup-elder_care_merged)
  - [3.1 Install Flutter Dependencies](#31-install-flutter-dependencies)
  - [3.2 Run on Web (Chrome)](#32-run-on-web-chrome)
  - [3.3 Run on Android / iOS / Windows](#33-run-on-android--ios--windows)
  - [3.4 Flutter `--dart-define` Flags](#34-flutter---dart-define-flags)
  - [3.5 Run Flutter Checks & Tests](#35-run-flutter-checks--tests)
  - [3.6 Web Deployment Notes (Vercel)](#36-web-deployment-notes-vercel)
- [Security & Git Hygiene](#security--git-hygiene)
- [Troubleshooting](#troubleshooting)
- [Further Documentation](#further-documentation)

---

## Repository Structure

```text
Elder_Care_v1/
├── .gitignore
├── README.md
├── eldercare_api_merged/      # FastAPI backend, SQLAlchemy, Alembic, analysis engine & tests
│   ├── alembic/               # Database migrations
│   ├── core/                  # Config, security, rate limiting
│   ├── engine/                # Hybrid lipid analysis engine & tests
│   ├── models/                # SQLAlchemy ORM models
│   ├── postman/               # Postman collections, environments & fixtures
│   ├── routes/                # FastAPI routers mounted under /api/v1
│   ├── schemas/               # Pydantic request/response schemas
│   ├── services/              # Auth, lab reports, chatbot v1/v2, ABDM sandbox, care, etc.
│   ├── tests/                 # Backend automated test suite (pytest)
│   ├── .env.example           # Environment variable template (copy to .env)
│   ├── main.py                # FastAPI app entry point
│   ├── requirements.txt       # Runtime dependencies
│   └── requirements-dev.txt   # Runtime + dev/test dependencies
└── elder_care_merged/         # Flutter mobile/web/desktop frontend
    ├── android/ ios/ web/ windows/
    ├── assets/                # Images and onboarding SVGs
    ├── docs/                  # Architecture & integration notes
    ├── lib/                   # Clean-architecture Dart source code
    ├── test/                  # Unit and widget tests
    ├── integration_test/      # End-to-end integration tests
    ├── pubspec.yaml           # Flutter dependencies
    └── vercel.json            # SPA rewrite rules for web hosting
```

---

## Tech Stack

| Layer | Technologies |
|---|---|
| **Backend** | Python 3.12 (3.10+ min), FastAPI, SQLAlchemy, Alembic, Pydantic Settings, Argon2 (`pwdlib`), PyJWT (HS256), OpenAI SDK, pandas/numpy/scipy, Pillow, cryptography, httpx |
| **Database & Cache** | PostgreSQL 15+, Redis 7+ (OTP storage, extraction sessions, rate limiting, distributed chatbot turn lock) |
| **Frontend** | Flutter (Dart SDK `^3.12.2`), `http`, `flutter_secure_storage`, `shared_preferences`, `flutter_svg`, `file_picker`, `image_picker`, `pdfrx`, `url_launcher` |
| **Testing** | `pytest` (backend + engine), `flutter analyze` & `flutter test` (frontend), Postman collections |

---

## Prerequisites

Install the following before running the project:

| Tool | Recommended Version | Purpose |
|---|---|---|
| Git | Latest | Version control |
| Python | `3.12.10` (`3.10+` min) | Backend runtime |
| PostgreSQL | `15+` (or Docker) | Primary relational database |
| Redis | `7+` (or WSL2 / Docker) | OTP, extraction sessions, rate limits, chatbot lock |
| Flutter SDK | Compatible with Dart `^3.12.2` | Frontend web/mobile/desktop builds |
| Docker *(optional)* | Latest | Easy local PostgreSQL & Redis containers |
| OpenAI API Key *(optional)* | — | Needed only for live extraction, AI summaries, and non-shortcut chatbot replies (paid API calls) |

Verify installations:

```powershell
git --version
python --version
pip --version
psql --version
redis-server --version
flutter --version
```

---

## 1. Clone the Repository

```powershell
git clone https://github.com/sivachanmaargaai/elder_care_V1.git
cd elder_care_V1
```

---

## 2. Backend Setup (`eldercare_api_merged`)

Run all backend commands from inside `eldercare_api_merged/`:

```powershell
cd eldercare_api_merged
```

### 2.1 Python Virtual Environment & Dependencies

**Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
```

**Linux / macOS:**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
```

> Use `requirements.txt` if you only need runtime dependencies without `pytest`.

### 2.2 PostgreSQL Setup

Start PostgreSQL locally or with Docker:

```powershell
docker run -d --name eldercare-db -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=elder_care -p 5432:5432 postgres:16
```

If using an existing PostgreSQL instance (via `psql` or pgAdmin), create a dedicated database:

```sql
CREATE DATABASE elder_care;
```

*(Or use an isolated integration DB name such as `elder_care_merge_test`, matching `DATABASE_URL` in `.env`.)*

Connection string format:

```text
postgresql://USERNAME:PASSWORD@HOST:PORT/DATABASE_NAME
```

> URL-encode special characters in passwords (for example, `@` → `%40`).

### 2.3 Redis Setup

Redis is required at runtime for OTP storage/verification, lab-report extraction sessions, rate limiting, and the distributed chatbot turn lock. It is **not** required for the offline mocked `pytest` suite.

- **Docker (recommended on Windows):**
  ```powershell
  docker run -d --name eldercare-redis -p 6379:6379 redis:7
  ```
- **Windows (WSL2):**
  ```bash
  sudo apt update && sudo apt install -y redis-server && sudo service redis-server start
  ```
- **macOS (Homebrew):**
  ```bash
  brew install redis && brew services start redis
  ```
- **Linux (Debian/Ubuntu):**
  ```bash
  sudo apt update && sudo apt install -y redis-server && sudo systemctl enable --now redis-server
  ```

Verify Redis is reachable:

```powershell
redis-cli -h 127.0.0.1 -p 6379 ping
# Expected output: PONG
```

### 2.4 Environment Configuration (`.env`)

Copy `.env.example` to `.env` inside `eldercare_api_merged/`:

**Windows (PowerShell):**

```powershell
Copy-Item .env.example .env
```

**Linux / macOS:**

```bash
cp .env.example .env
```

Generate a secure `SECRET_KEY` (must be at least 32 characters):

```powershell
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

Update `.env` with your local values. Key variables:

| Variable | Description | Notes / Default |
|---|---|---|
| `APP_ENV` | `development`, `test`, `staging`, or `production` | `development` locally |
| `DEBUG` | FastAPI debug mode | `false` by default; keep off outside local dev |
| `CORS_ORIGINS` | Comma-separated exact web origins (no `*`) | Required for deployed web origins; `localhost`/`127.0.0.1` allowed automatically in `development` |
| `DATABASE_URL` | PostgreSQL connection URL | **Required** |
| `SECRET_KEY` | JWT & OTP signing key (≥ 32 chars) | **Required** |
| `REDIS_URL` | Redis connection URL | `redis://localhost:6379/0` |
| `REDIS_KEY_PREFIX` | Optional Redis namespace prefix | Letters, digits, `:`, `_`, `-` only (e.g., `eldercare_merge_test:`) |
| `LAB_REPORT_STORAGE_DIR` | Local folder for confirmed uploads | `./private_uploads` (ignored by Git) |
| `ALLOW_DYNAMIC_SYNTHETIC_POC` | Local opt-in for synthetic DB POC analysis | `false` (effective only when `APP_ENV=development`) |
| `OTP_BYPASS_ENABLED` | Return `debug_otp` without SMS provider | `false` by default; `true` is **only allowed when `APP_ENV=development`** |
| `OPENAI_API_KEY` | OpenAI API key | Needed for live extraction, summaries, and AI chat |
| `OPENAI_LAB_REPORT_MODEL` | Model for `/api/v1/lab-reports/extract` | Verify enabled on your OpenAI account |
| `OPENAI_BLOOD_REPORT_MODEL` | Legacy fallback model | Used if extraction/summary models are unset |
| `OPENAI_SUMMARY_MODEL` | Model for hybrid summary generation | Falls back to lab/blood report model |
| `OPENAI_CHAT_MODEL` | Model for stateless `/api/v1/chat/report-assistant` | Falls back to `OPENAI_SUMMARY_MODEL` |
| `OPENAI_CHATBOT_MODEL` | Model for persistent `/api/v1/chatbot/*` | Code default: `gpt-6-luna` |
| `CHATBOT_TIMEOUT_SECONDS` | OpenAI request timeout (10–180s) | `90` |
| `CHATBOT_V2_ENABLED` | Enables `/api/v1/chatbot-v2/message` | `false` (returns `404` when off) |
| `ABDM_P1_PREVIEW_ENABLED` | Local ABDM preview rehearsal | `false` (only allowed when `APP_ENV=development`, mutually exclusive with sandbox) |
| `ABDM_P1_SANDBOX_ENABLED` | ABDM/ABHA sandbox integration | `false` (only allowed when `APP_ENV=development`; requires `SBX_...` client ID, secret, and ≥ 32-char `ABDM_LINK_KEY`) |
| `RATE_LIMIT_ENABLED` | Redis route-specific rate limiting | `true` |
| `CHATBOT_LOCK_ENABLED` | Distributed Redis chatbot turn lock | `true` |
| `EMERGENCY_NUMBER` | Optional emergency helpline override | Shown in urgent safety responses |

> If enabling `ABDM_P1_SANDBOX_ENABLED=true`, generate `ABDM_LINK_KEY` **once** per environment (`python -c "import secrets; print(secrets.token_urlsafe(48))"`). Replacing it later makes previously encrypted sandbox links unreadable.

### 2.5 Database Migrations & Admin Setup

Apply all Alembic migrations (also seeds the initial active lipid catalog entries):

```powershell
alembic upgrade head
```

Useful Alembic commands:

```powershell
alembic current                                          # Show current revision
alembic history                                          # View migration history
alembic revision --autogenerate -m "describe changes"    # Create new migration after model edits
alembic downgrade -1                                     # Roll back one migration
```

*(Optional)* Promote a registered user to admin for `/api/v1/lab-test-catalog/*` management endpoints:

```sql
UPDATE users SET is_admin = TRUE WHERE email = 'admin@example.com';
```

See [`eldercare_api_merged/ADMIN_SETUP.md`](eldercare_api_merged/ADMIN_SETUP.md) for details.

### 2.6 Start & Verify the Backend Server

```powershell
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Verify the server in your browser:

- Root: `http://localhost:8000/`
- Health check: `http://localhost:8000/health` → `{"status":"healthy","service":"Elder Care API"}`
- Swagger UI: `http://localhost:8000/docs` *(enabled by default in `development`/`test`)*
- ReDoc: `http://localhost:8000/redoc`
- OpenAPI JSON: `http://localhost:8000/openapi.json`

### 2.7 Backend API Modules

All routers are mounted under `/api/v1` in `eldercare_api_merged/main.py`:

- Authentication & OTP (`routes/auth.py`)
- Patient Profiles & Photos (`routes/patient_profiles.py`)
- Lab Reports & Extraction/Confirm (`routes/lab_reports.py`)
- Lab Test Catalog (`routes/lab_test_catalog.py`)
- Lab Verification (`routes/lab_verification.py`)
- Patient Report History & Hybrid AI (`routes/patient_report_history.py`, `routes/ai_features.py`)
- Stateless Report Chat (`routes/report_chat.py`)
- Persistent Chatbot v1 (`routes/chatbot.py`) & optional v2 (`routes/chatbot_v2.py`)
- ABDM / ABHA Sandbox (`routes/abha_p1.py`)
- Care Tab (`routes/care.py`)
- Family Connections (`routes/family_connections.py`)

### 2.8 Testing with Postman & Sample Report

- Postman collections and environments are located in `eldercare_api_merged/postman/`.
- A synthetic lipid report PDF for testing extraction/confirmation is included at `eldercare_api_merged/lipid_profile_sample_6_complete.pdf`.
- See [`eldercare_api_merged/HANDOFF.md`](eldercare_api_merged/HANDOFF.md) and [`eldercare_api_merged/CHATBOT_API.md`](eldercare_api_merged/CHATBOT_API.md) for the step-by-step upload and chatbot API workflows.

### 2.9 Run Backend Automated Tests

Tests run offline using mocked OpenAI / DB / Redis dependencies (`pytest.ini` covers both `tests/` and `engine/tests/`). Create `.env` first or pass placeholder required variables:

**Windows (PowerShell):**

```powershell
$env:DATABASE_URL="postgresql://postgres:test-only-placeholder@localhost:5432/elder_care"
$env:SECRET_KEY="test-only-placeholder-secret-key-at-least-32-bytes"
pytest
```

**Linux / macOS:**

```bash
DATABASE_URL="postgresql://postgres:test-only-placeholder@localhost:5432/elder_care" \
SECRET_KEY="test-only-placeholder-secret-key-at-least-32-bytes" \
pytest
```

---

## 3. Frontend Setup (`elder_care_merged`)

Open a second terminal and run commands from inside `elder_care_merged/`:

```powershell
cd elder_care_merged
```

### 3.1 Install Flutter Dependencies

```powershell
flutter pub get
```

### 3.2 Run on Web (Chrome)

Make sure the FastAPI backend is running on port `8000`, then run:

```powershell
flutter run -d chrome `
  --web-hostname=localhost `
  --web-port=5173 `
  --dart-define=USE_REAL_AUTH=true `
  --dart-define=API_BASE_URL=http://127.0.0.1:8000
```

- Pass only the **server origin** in `API_BASE_URL` (do **not** append `/api/v1`).
- Keep the same host/port (`localhost:5173`) when testing browser session restoration.
- Web secure storage requires `localhost` or `https://`.

### 3.3 Run on Android / iOS / Windows

- **Android Emulator:** use `http://10.0.2.2:8000` so the emulator reaches the host PC's backend:
  ```powershell
  flutter run --dart-define=USE_REAL_AUTH=true --dart-define=API_BASE_URL=http://10.0.2.2:8000
  ```
- **Physical Android/iOS device:** use your computer's LAN IP (same Wi-Fi network), for example:
  ```powershell
  flutter run --dart-define=USE_REAL_AUTH=true --dart-define=API_BASE_URL=http://192.168.1.10:8000
  ```
- **Windows desktop:**
  ```powershell
  flutter run -d windows --dart-define=USE_REAL_AUTH=true --dart-define=API_BASE_URL=http://127.0.0.1:8000
  ```
- **Mock prototype mode:** omit `USE_REAL_AUTH=true` to run with mock data instead of the live API.

### 3.4 Flutter `--dart-define` Flags

Defined in `lib/core/config/api_config.dart` and `lib/features/records/data/repositories/lab_report_api_repository.dart`:

| Flag | Type | Default | Purpose |
|---|---|---|---|
| `USE_REAL_AUTH` | `bool` | `false` | Connect authentication to the real FastAPI backend |
| `API_BASE_URL` | `String` | `""` | Backend origin URL (e.g., `http://127.0.0.1:8000`, without `/api/v1`) |
| `API_CHECK` | `bool` | `false` | Enable the development `/health` connection check |
| `SHOW_DEBUG_OTP` | `bool` | `false` | Display debug OTP UI during local dev when `OTP_BYPASS_ENABLED=true` |
| `CLEAN_DEMO_UI` | `bool` | `false` | Toggle clean demo UI mode |
| `USE_CHATBOT_V2` | `bool` | `false` | Route chat turns to `/api/v1/chatbot-v2/message` (requires `CHATBOT_V2_ENABLED=true` on backend) |

### 3.5 Run Flutter Checks & Tests

```powershell
flutter analyze
flutter test
```

### 3.6 Web Deployment Notes (Vercel)

`elder_care_merged/vercel.json` is configured with SPA rewrites (`/(.*)` → `/index.html`). When deploying:

1. Build with HTTPS backend URL:
   ```powershell
   flutter build web --dart-define=USE_REAL_AUTH=true --dart-define=API_BASE_URL=https://your-api-domain.com
   ```
2. Add the exact deployed frontend origin (no trailing slash, no wildcard `*`) to `CORS_ORIGINS` on the backend.

---

## Security & Git Hygiene

Never commit secrets or local runtime data. `.gitignore` files exclude:

- `.env`, `.env.local`, `.env.development.local`, `.env.*` (keeping `eldercare_api_merged/.env.example`), `*.pem`, `*.key`
- Virtual environments (`.venv/`, `venv/`), Python caches (`__pycache__/`, `.pytest_cache/`)
- Uploads, local models, logs, dumps (`private_uploads/`, `local_models/`, `*.log`, `*.rdb`, `*.dump`, `*.bak`, `*.zip`)
- Flutter caches and build artifacts (`.dart_tool/`, `build/`, `.flutter-plugins-dependencies`)

Always disable `OTP_BYPASS_ENABLED`, `DEBUG`, `ALLOW_DYNAMIC_SYNTHETIC_POC`, and ABDM preview/sandbox flags outside `APP_ENV=development`.

---

## Troubleshooting

| Issue | Solution |
|---|---|
| `DATABASE_URL` / `SECRET_KEY` validation error | Create `.env` in `eldercare_api_merged/` from `.env.example`; ensure `SECRET_KEY` is at least 32 characters. |
| PostgreSQL connection failed | Ensure PostgreSQL is running, DB exists, and special characters in passwords are URL-encoded. |
| Redis connection failed | Start Redis and verify `redis-cli -h 127.0.0.1 -p 6379 ping` returns `PONG`. |
| `OTP_BYPASS_ENABLED=true` rejected | Only permitted when `APP_ENV=development`. |
| `ABDM_P1_SANDBOX_ENABLED` rejected | Requires `APP_ENV=development`, `ABDM_CLIENT_ID` starting with `SBX_`, non-empty `ABDM_CLIENT_SECRET`, ≥ 32-char `ABDM_LINK_KEY`, and `ABDM_P1_PREVIEW_ENABLED=false`. |
| `API_BASE_URL is missing` or format error | Pass `--dart-define=API_BASE_URL=http://127.0.0.1:8000` (origin only, no `/api/v1`). |
| CORS error on Flutter Web | Match `--web-hostname=localhost --web-port=5173` in dev, or add exact origin to backend `CORS_ORIGINS`. |
| Port `8000` already in use | Stop the running process or start `uvicorn` with a different `--port` and update `API_BASE_URL`. |
| Chatbot/extraction fails with OpenAI error | Confirm `OPENAI_API_KEY` is valid and the configured model IDs are enabled on your OpenAI account. |
| `chatbot-v2/message` returns `404` | Set `CHATBOT_V2_ENABLED=true` in backend `.env` and pass `--dart-define=USE_CHATBOT_V2=true` in Flutter. |

---

## Further Documentation

- Backend setup reference: [`eldercare_api_merged/README.md`](eldercare_api_merged/README.md)
- Developer handoff & Postman guide: [`eldercare_api_merged/HANDOFF.md`](eldercare_api_merged/HANDOFF.md)
- Admin & lipid catalog setup: [`eldercare_api_merged/ADMIN_SETUP.md`](eldercare_api_merged/ADMIN_SETUP.md)
- Persistent chatbot API contract: [`eldercare_api_merged/CHATBOT_API.md`](eldercare_api_merged/CHATBOT_API.md)
- Flutter architecture overview: [`elder_care_merged/docs/architecture.md`](elder_care_merged/docs/architecture.md)
- Flutter ↔ Backend auth integration: [`elder_care_merged/docs/backend_integration.md`](elder_care_merged/docs/backend_integration.md)
