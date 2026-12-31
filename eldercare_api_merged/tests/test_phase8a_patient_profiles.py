"""Phase 8A patient profile CRUD, photo, validation, ownership, and R-03 guard tests."""

import base64
from datetime import date, timedelta
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.dependencies import get_current_user
from database import get_db
from main import create_app


def _png_base64(size=(600, 400), color="teal"):
    buf = BytesIO()
    img = Image.new("RGB", size, color)
    img.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


@pytest.fixture
def profile_api():
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _fk(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    p1_id, p2_id = uuid4(), uuid4()
    g1_id, g2_id = uuid4(), uuid4()
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, full_name VARCHAR, email VARCHAR, phone_number VARCHAR, password_hash VARCHAR)"
        ))
        conn.execute(text(
            "CREATE TABLE care_groups (id CHAR(32) PRIMARY KEY, owner_user_id INTEGER, care_type VARCHAR, onboarding_completed_at DATETIME, created_at DATETIME DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(owner_user_id) REFERENCES users(id) ON DELETE CASCADE)"
        ))
        conn.execute(text(
            """CREATE TABLE patient_profiles (
                id CHAR(32) PRIMARY KEY,
                care_group_id CHAR(32) NOT NULL,
                linked_user_id INTEGER,
                relationship VARCHAR(40) NOT NULL,
                full_name VARCHAR(150) NOT NULL,
                photo BLOB,
                date_of_birth DATE,
                gender VARCHAR(30),
                blood_group VARCHAR(5),
                allergies JSON DEFAULT '[]' NOT NULL,
                medical_conditions JSON DEFAULT '[]' NOT NULL,
                abha_number VARCHAR(14),
                abha_verified BOOLEAN DEFAULT 0 NOT NULL,
                abha_sbx_fingerprint VARCHAR(64) UNIQUE,
                abha_sbx_ciphertext BLOB,
                abha_sbx_linked_at DATETIME,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                UNIQUE(care_group_id, relationship, full_name),
                FOREIGN KEY(care_group_id) REFERENCES care_groups(id) ON DELETE CASCADE
            )"""
        ))
        conn.execute(text(
            """CREATE TABLE lab_reports (
                id CHAR(32) PRIMARY KEY,
                patient_profile_id CHAR(32) NOT NULL,
                extraction_id CHAR(32),
                confirmed_extraction_snapshot JSON,
                historical_extraction_evidence JSON,
                extracted_patient_context JSON,
                source_verified BOOLEAN DEFAULT 0 NOT NULL,
                date_verified BOOLEAN DEFAULT 0 NOT NULL,
                patient_identity_verified BOOLEAN DEFAULT 0 NOT NULL,
                is_synthetic BOOLEAN,
                verified_at DATETIME,
                verified_by INTEGER,
                verification_notes TEXT,
                verification_fingerprint VARCHAR(64),
                file_sha256 VARCHAR(64),
                report_name VARCHAR(200) NOT NULL,
                report_type VARCHAR(30) NOT NULL,
                laboratory_name VARCHAR(200),
                report_date DATE,
                specimen VARCHAR(120),
                specimen_collection_date DATE,
                specimen_collection_time TIME,
                fasting_status VARCHAR(20) DEFAULT 'UNKNOWN' NOT NULL,
                fasting_duration_hours NUMERIC,
                original_filename VARCHAR(255) NOT NULL,
                storage_key TEXT NOT NULL UNIQUE,
                mime_type VARCHAR(100) NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                FOREIGN KEY(patient_profile_id) REFERENCES patient_profiles(id) ON DELETE CASCADE
            )"""
        ))
        conn.execute(text(
            """CREATE TABLE lab_verification_audit (
                id CHAR(32) PRIMARY KEY,
                lab_report_id CHAR(32) NOT NULL,
                reviewer_user_id INTEGER NOT NULL,
                action VARCHAR(50) NOT NULL,
                fingerprint VARCHAR(64) NOT NULL,
                details JSON NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
            )"""
        ))
        conn.execute(
            text("INSERT INTO users (id, full_name, email, phone_number, password_hash) VALUES (1,'Owner One','o1@example.com','+919000000011','x'), (2,'Owner Two','o2@example.com','+919000000012','x')")
        )
        conn.execute(
            text("INSERT INTO care_groups (id, owner_user_id, care_type) VALUES (:g1, 1, 'myself_and_family'), (:g2, 2, 'myself')"),
            {"g1": g1_id.hex, "g2": g2_id.hex},
        )
        conn.execute(
            text("""INSERT INTO patient_profiles (id, care_group_id, linked_user_id, relationship, full_name, abha_sbx_fingerprint, abha_sbx_ciphertext, abha_sbx_linked_at)
                    VALUES (:p1, :g1, 1, 'self', 'Owner One', :fp, :ct, CURRENT_TIMESTAMP),
                           (:p2, :g2, 2, 'self', 'Owner Two', NULL, NULL, NULL)"""),
            {"p1": p1_id.hex, "g1": g1_id.hex, "fp": "f" * 64, "ct": b"secret-ciphertext", "p2": p2_id.hex, "g2": g2_id.hex},
        )

    state = {"user": 1}

    def _get_db():
        with Session(engine, expire_on_commit=False) as db:
            yield db

    app = create_app()
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=state["user"])
    with TestClient(app) as client:
        yield client, str(p1_id), str(p2_id), state, engine, app
    engine.dispose()


def test_profile_openapi_count_and_no_abha_sbx_exposure(profile_api):
    client, _, _, _, _, app = profile_api
    ops = [
        (m.upper(), p)
        for p, item in app.openapi()["paths"].items()
        for m in item
        if m.lower() in {"get", "post", "put", "patch", "delete"}
    ]
    assert len(ops) >= 40
    assert len(ops) == len(set(ops))
    assert ("POST", "/api/v1/auth/patient-profiles/") in ops
    assert ("DELETE", "/api/v1/auth/patient-profiles/{patient_profile_id}") in ops

    rows = client.get("/api/v1/auth/patient-profiles/").json()
    assert len(rows) == 1
    for key in ("abha_sbx_fingerprint", "abha_sbx_ciphertext", "abha_sbx_linked_at"):
        assert key not in rows[0]


def test_profile_create_update_validation_and_photo(profile_api):
    client, p1_id, p2_id, _, _, _ = profile_api
    created = client.post(
        "/api/v1/auth/patient-profiles/",
        json={
            "relationship": "father",
            "full_name": "Father Synthetic",
            "date_of_birth": "1955-05-05",
            "gender": "male",
            "allergies": ["Peanuts", "peanuts"],
            "photo_base64": _png_base64(),
        },
    )
    assert created.status_code == 201, created.text
    fid = created.json()["id"]
    assert created.json()["allergies"] == ["Peanuts"]
    assert created.json()["photo_base64"] is not None

    # Valid update + allergies null -> [] + photo removal
    upd = client.patch(
        f"/api/v1/auth/patient-profiles/{fid}",
        json={"allergies": None, "photo_base64": None, "blood_group": "o+"},
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["allergies"] == []
    assert upd.json()["blood_group"] == "O+"
    assert upd.json()["photo_base64"] is None

    # Validation rejections
    assert client.patch(f"/api/v1/auth/patient-profiles/{fid}", json={"gender": "invalid"}).status_code == 422
    assert client.patch(
        f"/api/v1/auth/patient-profiles/{fid}",
        json={"date_of_birth": (date.today() + timedelta(days=2)).isoformat()},
    ).status_code == 422
    assert client.patch(f"/api/v1/auth/patient-profiles/{fid}", json={"date_of_birth": "1899-12-31"}).status_code == 422
    assert client.patch(f"/api/v1/auth/patient-profiles/{fid}", json={"full_name": None}).status_code == 422
    assert client.patch(f"/api/v1/auth/patient-profiles/{fid}", json={"extra_field": 1}).status_code == 422
    assert client.patch(f"/api/v1/auth/patient-profiles/{fid}", json={"photo_base64": "bad!"}).status_code == 422

    # Cross-patient isolation & owner update
    assert client.patch(f"/api/v1/auth/patient-profiles/{p2_id}", json={"full_name": "Nope"}).status_code == 404
    assert client.delete(f"/api/v1/auth/patient-profiles/{p2_id}").status_code == 404
    assert client.patch(f"/api/v1/auth/patient-profiles/{p1_id}", json={"full_name": "Owner One Updated"}).status_code == 200


def test_profile_delete_preserves_audit_and_verified_reports_r03(profile_api):
    client, _, _, _, engine, _ = profile_api
    # Clean profile with zero reports -> deletable
    p_clean = client.post(
        "/api/v1/auth/patient-profiles/",
        json={"relationship": "mother", "full_name": "Clean Profile", "date_of_birth": "1958-01-01", "gender": "female"},
    ).json()["id"]
    assert client.delete(f"/api/v1/auth/patient-profiles/{p_clean}").status_code == 204

    # Audited profile with verified report + LabVerificationAudit -> 409 and audit intact
    p_audited = client.post(
        "/api/v1/auth/patient-profiles/",
        json={"relationship": "spouse", "full_name": "Audited Profile", "date_of_birth": "1980-01-01", "gender": "female"},
    ).json()["id"]
    rep_id, audit_id = uuid4(), uuid4()
    with engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO lab_reports (id, patient_profile_id, report_name, report_type, original_filename, file_sha256, storage_key, mime_type, source_verified)
                    VALUES (:rid, :pid, 'Lipid', 'lipid', 'lipid.pdf', :sha, 'lab-reports/nonexistent.pdf', 'application/pdf', 1)"""),
            {"rid": rep_id.hex, "pid": p_audited.replace("-", ""), "sha": "a" * 64},
        )
        conn.execute(
            text("""INSERT INTO lab_verification_audit (id, lab_report_id, reviewer_user_id, action, fingerprint, details)
                    VALUES (:aid, :rid, 1, 'confirm_source', :fp, '{}')"""),
            {"aid": audit_id.hex, "rid": rep_id.hex, "fp": "b" * 64},
        )

    resp = client.delete(f"/api/v1/auth/patient-profiles/{p_audited}")
    assert resp.status_code == 409
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM lab_verification_audit WHERE id = :id"), {"id": audit_id.hex}).scalar() == 1
        assert conn.execute(text("SELECT COUNT(*) FROM lab_reports WHERE id = :id"), {"id": rep_id.hex}).scalar() == 1
