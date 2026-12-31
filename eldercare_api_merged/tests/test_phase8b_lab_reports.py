"""Phase 8B lab report file access (R-12), edit guard (R-15), and audit guard (R-03) tests."""

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.dependencies import get_current_user
from database import get_db
from main import create_app
from routes import lab_reports as lab_reports_route


@pytest.fixture
def lab_api(tmp_path, monkeypatch):
    monkeypatch.setattr(lab_reports_route.settings, "lab_report_storage_dir", str(tmp_path))
    storage_dir = tmp_path / "lab-reports"
    storage_dir.mkdir()
    unverified_file = storage_dir / "unverified.pdf"
    unverified_file.write_bytes(b"%PDF-1.4 synthetic")
    outside_file = tmp_path.parent / f"outside_{uuid4().hex}.pdf"
    outside_file.write_bytes(b"SECRET_OUTSIDE")

    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _fk(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    g1, g2 = uuid4(), uuid4()
    p1, p2 = uuid4(), uuid4()
    r_unv, r_ver, r_missing, r_trav, r_other = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    audit_id = uuid4()

    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE care_groups (id CHAR(32) PRIMARY KEY, owner_user_id INTEGER)"))
        conn.execute(text("CREATE TABLE patient_profiles (id CHAR(32) PRIMARY KEY, care_group_id CHAR(32))"))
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
            """CREATE TABLE lab_results (
                id CHAR(32) PRIMARY KEY,
                lab_report_id CHAR(32) NOT NULL,
                test_name VARCHAR(200) NOT NULL,
                standard_test_name VARCHAR(200),
                standardization_status VARCHAR(30) DEFAULT 'unmapped' NOT NULL,
                standardization_method VARCHAR(50),
                standardization_review_status VARCHAR(20) DEFAULT 'pending' NOT NULL,
                result_origin VARCHAR(40),
                reference_range_verified BOOLEAN DEFAULT 0 NOT NULL,
                standardization_reviewed_at DATETIME,
                standardization_reviewed_by INTEGER,
                lab_test_catalog_id CHAR(32),
                test_date DATE,
                value_numeric NUMERIC,
                value_text TEXT,
                unit VARCHAR(50),
                reference_ranges JSON DEFAULT '[]' NOT NULL,
                status VARCHAR(30) DEFAULT 'unknown' NOT NULL,
                abnormal_flag VARCHAR(30),
                components JSON DEFAULT '[]' NOT NULL,
                specimen VARCHAR(120),
                method VARCHAR(120),
                source_page INTEGER,
                original_text TEXT,
                extraction_confidence NUMERIC,
                review_status VARCHAR(20) DEFAULT 'pending' NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                FOREIGN KEY(lab_report_id) REFERENCES lab_reports(id) ON DELETE CASCADE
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
        conn.execute(text("INSERT INTO users VALUES (1), (2)"))
        conn.execute(text("INSERT INTO care_groups VALUES (:g1, 1), (:g2, 2)"), {"g1": g1.hex, "g2": g2.hex})
        conn.execute(text("INSERT INTO patient_profiles VALUES (:p1, :g1), (:p2, :g2)"), {"p1": p1.hex, "g1": g1.hex, "p2": p2.hex, "g2": g2.hex})
        conn.execute(text(
            """INSERT INTO lab_reports (id, patient_profile_id, report_name, report_type, original_filename, storage_key, mime_type, source_verified, file_sha256)
               VALUES (:ru, :p1, 'Unverified Lipid', 'lipid', 'unv.pdf', 'lab-reports/unverified.pdf', 'application/pdf', 0, 'a'),
                      (:rv, :p1, 'Verified Lipid', 'lipid', 'ver.pdf', 'lab-reports/verified.pdf', 'application/pdf', 1, 'b'),
                      (:rm, :p1, 'Missing File', 'lipid', 'miss.pdf', 'lab-reports/missing.pdf', 'application/pdf', 0, 'c'),
                      (:rt, :p1, 'Traversal', 'lipid', 'trav.pdf', :trav, 'application/pdf', 0, 'd'),
                      (:ro, :p2, 'Other User', 'lipid', 'other.pdf', 'lab-reports/other.pdf', 'application/pdf', 0, 'e')"""
        ), {
            "ru": r_unv.hex, "rv": r_ver.hex, "rm": r_missing.hex, "rt": r_trav.hex, "ro": r_other.hex,
            "p1": p1.hex, "p2": p2.hex, "trav": f"../{outside_file.name}",
        })
        conn.execute(text(
            """INSERT INTO lab_verification_audit (id, lab_report_id, reviewer_user_id, action, fingerprint, details)
               VALUES (:aid, :rv, 1, 'confirm_source', :fp, '{}')"""
        ), {"aid": audit_id.hex, "rv": r_ver.hex, "fp": "f" * 64})

    state = {"user": 1}

    def _get_db():
        with Session(engine, expire_on_commit=False) as db:
            yield db

    app = create_app()
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=state["user"])
    try:
        with TestClient(app) as client:
            yield client, {
                "unverified": str(r_unv),
                "verified": str(r_ver),
                "missing": str(r_missing),
                "traversal": str(r_trav),
                "other": str(r_other),
                "audit_hex": audit_id.hex,
                "unverified_file": unverified_file,
                "engine": engine,
                "app": app,
            }
    finally:
        engine.dispose()
        outside_file.unlink(missing_ok=True)


def test_lab_reports_openapi_count_and_no_duplicates(lab_api):
    _, ctx = lab_api
    ops = [
        (m.upper(), p)
        for p, item in ctx["app"].openapi()["paths"].items()
        for m in item
        if m.lower() in {"get", "post", "put", "patch", "delete"}
    ]
    assert len(ops) >= 43
    assert len(ops) == len(set(ops))
    for op in [
        ("GET", "/api/v1/lab-reports/{lab_report_id}/file"),
        ("PATCH", "/api/v1/lab-reports/{lab_report_id}"),
        ("DELETE", "/api/v1/lab-reports/{lab_report_id}"),
    ]:
        assert op in ops


def test_file_access_cache_headers_isolation_and_path_traversal(lab_api):
    client, ctx = lab_api
    ok = client.get(f"/api/v1/lab-reports/{ctx['unverified']}/file")
    assert ok.status_code == 200
    assert ok.content == b"%PDF-1.4 synthetic"
    assert ok.headers["cache-control"] == "private, no-store"
    assert ok.headers["x-content-type-options"] == "nosniff"
    assert client.get(f"/api/v1/lab-reports/{ctx['other']}/file").status_code == 404
    assert client.get(f"/api/v1/lab-reports/{ctx['missing']}/file").status_code == 404
    assert client.get(f"/api/v1/lab-reports/{ctx['traversal']}/file").status_code == 404


def test_patch_edit_unverified_allowed_and_verified_blocked_r15(lab_api):
    client, ctx = lab_api
    upd = client.patch(
        f"/api/v1/lab-reports/{ctx['unverified']}",
        json={"report_name": "  Lipid   Panel  ", "report_type": "LIPID", "laboratory_name": " Lab A "},
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["report_name"] == "Lipid Panel"
    assert upd.json()["report_type"] == "lipid"
    assert upd.json()["laboratory_name"] == "Lab A"

    assert client.patch(f"/api/v1/lab-reports/{ctx['unverified']}", json={}).status_code == 400
    assert client.patch(f"/api/v1/lab-reports/{ctx['unverified']}", json={"report_name": "   "}).status_code == 422
    assert client.patch(f"/api/v1/lab-reports/{ctx['unverified']}", json={"unknown": 1}).status_code == 422
    assert client.patch(f"/api/v1/lab-reports/{ctx['other']}", json={"report_name": "Nope"}).status_code == 404

    # R-15: Verified report edit blocked
    assert client.patch(
        f"/api/v1/lab-reports/{ctx['verified']}",
        json={"report_name": "Tampered"},
    ).status_code == 409


def test_delete_unverified_allowed_and_audited_blocked_r03(lab_api):
    client, ctx = lab_api
    # Cross-patient blocked
    assert client.delete(f"/api/v1/lab-reports/{ctx['other']}").status_code == 404

    # R-03: Verified/audited report deletion blocked & audit row preserved
    assert client.delete(f"/api/v1/lab-reports/{ctx['verified']}").status_code == 409
    with ctx["engine"].connect() as conn:
        assert conn.execute(
            text("SELECT COUNT(*) FROM lab_verification_audit WHERE id = :id"),
            {"id": ctx["audit_hex"]},
        ).scalar() == 1

    # Eligible unverified report with zero audit rows -> deleted + file unlinked
    assert ctx["unverified_file"].exists()
    assert client.delete(f"/api/v1/lab-reports/{ctx['unverified']}").status_code == 204
    assert not ctx["unverified_file"].exists()
