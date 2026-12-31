# Elder Care API — Developer Handoff Guide

> **Demo / POC notice:** This repository is a **local internal demo**. It supports **lipid (cholesterol) reports only**, is **not medically verified**, and is **not for clinical or production use**.

---

## 1. Repository Layout

- `elder_care_POC/eldercare_api/` — FastAPI backend, SQLAlchemy models, Alembic migrations, hybrid lipid analysis engine (`engine/`), Postman collections (`postman/`), automated tests (`tests/`, `engine/tests/`), and synthetic sample PDF (`lipid_profile_sample_6_complete.pdf`).
- `elder_care_POC/elder_care/` — Companion Flutter mobile/web app (no build/cache folders included).

All commands below assume your working directory is `elder_care_POC/eldercare_api/`.

---

## 2. Prerequisites & Setup

### Python version

- Tested with **Python `3.12.10`** (`README.md` lists 3.10+ minimum; use **3.12.10** to match the pinned packages).

### Create a virtual environment and install dependencies

**Windows (PowerShell):**

```powershell
cd elder_care_POC\eldercare_api
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
```

**Linux / macOS:**

```bash
cd elder_care_POC/eldercare_api
python3.12 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
```

- `requirements.txt` contains pinned runtime dependencies matching the original environment.
- `requirements-dev.txt` installs `-r requirements.txt` plus `pytest==9.2.0` for running the test suite.
- The standalone analysis engine also ships its own `engine/requirements.txt` and `engine/requirements-dev.txt`.

---

## 3. Install & Start Redis

Redis is required for **OTP storage / verification** and **lab-report extraction sessions** (it is **not** required to run the mocked `pytest` suite).

- **Windows:** Install Redis using **WSL2** (`sudo apt update && sudo apt install -y redis-server && sudo service redis-server start`), **Docker** (`docker run -d --name eldercare-redis -p 6379:6379 redis:7`), or a Windows Redis build (e.g., `redis-server --bind 127.0.0.1`).
- **macOS (Homebrew):** `brew install redis && brew services start redis`
- **Linux (Debian/Ubuntu):** `sudo apt update && sudo apt install -y redis-server && sudo systemctl enable --now redis-server`

Verify Redis is reachable:

```bash
redis-cli -h 127.0.0.1 -p 6379 ping
# Expected: PONG
```

The default URL is `redis://localhost:6379/0` (`REDIS_URL` in `.env`).

---

## 4. Install & Configure PostgreSQL

- **Windows / macOS:** Install PostgreSQL 15+ from postgresql.org (or Docker: `docker run -d --name eldercare-db -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=elder_care -p 5432:5432 postgres:16`).
- **Linux (Debian/Ubuntu):** `sudo apt update && sudo apt install -y postgresql postgresql-contrib && sudo systemctl enable --now postgresql`

Create the database (if not using Docker's `POSTGRES_DB`):

```sql
CREATE DATABASE elder_care;
```

Connection string format:

```text
postgresql://USERNAME:PASSWORD@HOST:PORT/elder_care
```

> URL-encode special characters in passwords (e.g., `@` → `%40`).

---

## 5. Environment Settings (`.env`)

Copy `.env.example` to `.env` in `elder_care_POC/eldercare_api/` and fill in your local values. Never commit `.env`.

```powershell
Copy-Item .env.example .env
```

Generate a strong `SECRET_KEY` (must be ≥ 32 characters):

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

Key settings (see `core/config.py` and `.env.example` for the full list):

| Variable | Purpose | Notes / Default |
|---|---|---|
| `DATABASE_URL` | PostgreSQL connection URL | Required |
| `SECRET_KEY` | JWT & OTP HMAC signing key | Required, ≥ 32 chars |
| `REDIS_URL` | Redis connection URL | `redis://localhost:6379/0` |
| `APP_ENV` / `DEBUG` | Environment mode / SQL logging | `development` / `True` locally |
| `CORS_ORIGINS` | Comma-separated exact web origins | No wildcards (`*` rejected) |
| `LAB_REPORT_STORAGE_DIR` | Local upload storage path | `./private_uploads` (auto-created) |
| `ALLOW_DYNAMIC_SYNTHETIC_POC` | Allow POC analysis on synthetic DB uploads in local dev | `false` by default; set `true` only for local synthetic testing |
| `OTP_BYPASS_ENABLED` | Return `debug_otp` without SMS | `true` for local dev only (no SMS provider is wired up) |
| `OPENAI_API_KEY` | OpenAI API key | Required for live extraction, summaries, and chatbot (paid calls) |
| `OPENAI_LAB_REPORT_MODEL` | Model for `/lab-reports/extract` | Example: `gpt-6-luna` |
| `OPENAI_BLOOD_REPORT_MODEL` | Legacy fallback for extraction / summary | Example: `gpt-6-luna` |
| `OPENAI_SUMMARY_MODEL` | Model for hybrid summary generation | Falls back to `OPENAI_LAB_REPORT_MODEL`, then `OPENAI_BLOOD_REPORT_MODEL` |
| `OPENAI_CHAT_MODEL` | Model for stateless `/api/v1/chat/report-assistant` | Falls back to `OPENAI_SUMMARY_MODEL` |
| `OPENAI_CHATBOT_MODEL` | Model for persistent `/api/v1/chatbot/*` | Default `gpt-6-luna` |
| `CHATBOT_TIMEOUT_SECONDS` | Per-request OpenAI timeout (10–180s) | Default `90` |
| `EMERGENCY_NUMBER` | Optional emergency helpline override | Used in urgent safety replies |

---

## 6. Database Migration & Admin Setup

Apply all Alembic migrations (this also seeds the initial active lipid catalog entries):

```bash
alembic upgrade head
```

Useful checks:

```bash
alembic current
alembic history
```

Optional — promote a registered user to admin (needed only for `/api/v1/lab-test-catalog/*` management endpoints; see `ADMIN_SETUP.md`):

```sql
UPDATE users SET is_admin = TRUE WHERE email = 'admin@example.com';
```

---

## 7. Run the Backend Server

```bash
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Verify the server:

- Root: `http://localhost:8000/`
- Health check: `http://localhost:8000/health` → `{"status":"healthy","service":"Elder Care API"}`
- Swagger UI: `http://localhost:8000/docs`
- OpenAPI JSON: `http://localhost:8000/openapi.json`

---

## 8. Uploading Test Reports

A synthetic lipid report PDF is included at `elder_care_POC/eldercare_api/lipid_profile_sample_6_complete.pdf` (*"Lab E - Sample Medical Laboratory — SYNTHETIC SAMPLE - FOR SOFTWARE TESTING ONLY"*, fictional patient *Alex Sample*).

Upload flow (requires a valid `Authorization: Bearer <access_token>` and an owned `patient_profile_id`):

1. **`POST /api/v1/lab-reports/extract`** (`multipart/form-data`):
   - `patient_profile_id`: UUID of an owned patient profile
   - `file`: PDF, JPG, or PNG (≤ 10 MB; content magic bytes must match MIME type)
   - `report_type`: optional (defaults to `"unknown"`)
   - Returns `extraction_id` and extracted `LabReportData` without persisting it to PostgreSQL.
   - Calls OpenAI (requires a valid `OPENAI_API_KEY`; incurs API charges).
2. **`POST /api/v1/lab-reports/confirm`** (`multipart/form-data`):
   - `patient_profile_id`: same UUID
   - `extraction_id`: UUID returned by `/extract`
   - `report`: JSON string of the user-reviewed `LabReportData`
   - `file`: the **same** original PDF/JPG/PNG file (checked by SHA-256 against duplicates per patient profile)
   - Persists the report and writes the original file under `LAB_REPORT_STORAGE_DIR/lab-reports/`.

Confirm with `GET /api/v1/lab-reports/` and `GET /api/v1/lab-reports/{lab_report_id}/tests`.

---

## 9. Postman Testing

Import both files from `elder_care_POC/eldercare_api/postman/`:

1. `eldercare_complete_api.postman_collection.json` — covers all 36 live endpoints (38 requests across 9 folders, including SSE streaming).
2. `eldercare_local.postman_environment.json` — local environment targeting `http://127.0.0.1:8000` (contains no secrets).

Additional chatbot collections in `postman/`:
- `Elder_Care_Chatbot_Smoke_5.postman_collection.json`
- `Elder_Care_Chatbot_Final_Test.postman_collection.json`
- `Elder_Care_Chatbot_Evaluation.csv`
- `Elder_Care_Test.postman_environment.json`
- `Raw.json` (synthetic sample extraction JSON)

Recommended order (see `postman/README.md` for full details):
1. **01. Health & OpenAPI**
2. **02. Authentication & OTP** (use **Send OTP → Verify OTP → Register** for a new user with `OTP_BYPASS_ENABLED=true`, or **Login (Password)** for an existing user; run **Logout** last)
3. **03. Patient Profiles** (auto-saves `patient_profile_id`)
4. **04. Lab Reports** (attach `lipid_profile_sample_6_complete.pdf` to both **Extract** and **Confirm**)
5. **05. Laboratory Verification** (reviewer role required for `POST` verification and `GET` audit)
6. **06. Lab Test Catalog** (admin user required)
7. **07. Patient Report History & Hybrid AI**
8. **08. Report Chat (Stateless)** (`POST /api/v1/chat/report-assistant`)
9. **09. Chatbot AI (Persistent DB)** (`POST /api/v1/chatbot/*`)

---

## 10. Using `/api/v1/chatbot/message`

See **`CHATBOT_API.md`** for the complete contract (verified against `routes/chatbot.py`, `schemas/chatbot.py`, `services/chatbot.py`, and `core/config.py`).

Quick workflow:

1. **Create a conversation** — `POST /api/v1/chatbot/conversations`:
   ```json
   {
     "patient_profile_id": "<uuid>",
     "title": "Report chat",
     "poc": true
   }
   ```
   Use `"poc": true` only for authorized **synthetic** test data in local development (alongside `ALLOW_DYNAMIC_SYNTHETIC_POC=true`). Set `"poc": false` for standard mode.

2. **Send a message** — `POST /api/v1/chatbot/message` (or `?stream=true` for buffered SSE):
   ```json
   {
     "patient_profile_id": "<uuid>",
     "conversation_id": "<uuid>",
     "message": "Is my LDL high?"
   }
   ```
   - Send **one turn at a time** per conversation to avoid `409` concurrency conflicts.
   - History is stored in PostgreSQL and loaded automatically by the backend.
   - Check `assistant_message.answer_kind` (`"report_answer"`, `"unavailable"`, `"clarification"`, `"out_of_scope"`, `"urgent"`). Style `"urgent"` prominently as an emergency notice.
   - With `?stream=true`, output is buffered until deterministic validation passes, then emitted as `event: delta` (120-char chunks) followed by `event: done` (full `ChatTurnResponse`).
   - Emergencies, medication-only decisions (without data questions), medical-boundary replies, and social greetings return `200` via local shortcuts even with no saved report and no OpenAI call.

3. **List / delete** — `GET /api/v1/chatbot/conversations`, `GET /api/v1/chatbot/conversations/{conversation_id}/messages`, `DELETE /api/v1/chatbot/conversations/{conversation_id}`.

---

## 11. Running Automated Tests

Tests run offline using mocked OpenAI / DB / Redis dependencies (no paid API calls). Because `core/config.py` validates required settings at import time, either create `.env` first or pass placeholder `DATABASE_URL` and `SECRET_KEY` (≥ 32 characters) values in your shell:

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

`pytest.ini` runs both `tests/` and `engine/tests/` with `pythonpath = . engine`.

---

## 12. Limitations & Important Notes

- **Lipid reports only:** Standardization, hybrid analysis, rules, and chatbot interpretation are implemented for **cholesterol/lipid panels only**. Other report types may be extracted as raw records, not analytically interpreted.
- **No suggested questions or charts in `/api/v1/chatbot/message`:** `suggested_questions` and `chart` are **not** included in the persistent chatbot API response. Do not expect or render those fields.
- **Not medically verified:** All rules, reference text, flags, and AI-generated explanations are **unverified** for clinical decision-making and are not medical advice.
- **Demo / POC only:** Local disk file storage (`./private_uploads`), `OTP_BYPASS_ENABLED=true` (no real SMS provider is implemented), and no production deployment hardening.
- **Paid external calls:** Live report extraction, hybrid summaries, and non-shortcut chatbot queries call the OpenAI API and incur usage costs.
- **Synthetic test data:** All included fixtures (`engine/data/fixtures/*.json`, `engine/data/input/aws_output2_json.json`, `postman/Raw.json`, and `lipid_profile_sample_6_complete.pdf`) are synthetic / fictional QA data.
- **`CHATBOT_API.md` status:** Verified accurate against `routes/chatbot.py`, `schemas/chatbot.py`, `services/chatbot.py`, `core/config.py`, and `main.py` (endpoints, request/response schemas, `answer_kind` values, buffered SSE chunking, error codes, and default model `gpt-6-luna`).
