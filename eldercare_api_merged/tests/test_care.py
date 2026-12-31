"""Tests for patient-scoped Care tab CRUD, history auto-logging, isolation & cascade delete."""

from datetime import datetime, timedelta, timezone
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
from models.care import (
    CareAppointment,
    CareEmergencyContact,
    CareHistoryEntry,
    CareMedicine,
    CareSafetySettings,
    CareTask,
)


@pytest.fixture()
def care_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_conn, _):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, full_name VARCHAR, email VARCHAR, phone_number VARCHAR, password_hash VARCHAR)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE care_groups (id CHAR(32) PRIMARY KEY, owner_user_id INTEGER, name VARCHAR, FOREIGN KEY(owner_user_id) REFERENCES users(id) ON DELETE CASCADE)"
            )
        )
        conn.execute(
            text(
                """CREATE TABLE patient_profiles (
                    id CHAR(32) PRIMARY KEY,
                    care_group_id CHAR(32),
                    linked_user_id INTEGER,
                    relationship VARCHAR,
                    full_name VARCHAR,
                    photo BLOB,
                    date_of_birth DATE,
                    gender VARCHAR,
                    blood_group VARCHAR,
                    allergies TEXT,
                    medical_conditions TEXT,
                    abha_number VARCHAR,
                    abha_verified BOOLEAN DEFAULT 0,
                    abha_sbx_linked_at DATETIME,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(care_group_id) REFERENCES care_groups(id) ON DELETE CASCADE
                )"""
            )
        )

    for model in (
        CareMedicine,
        CareAppointment,
        CareTask,
        CareEmergencyContact,
        CareSafetySettings,
        CareHistoryEntry,
    ):
        model.__table__.create(engine)

    db = Session(engine)
    owner = SimpleNamespace(
        id=1,
        full_name="Arjun Sharma",
        email="arjun@example.com",
        phone_number="+919000000001",
    )
    other = SimpleNamespace(
        id=2,
        full_name="Other Caregiver",
        email="other@example.com",
        phone_number="+919000000002",
    )
    owner_group_id = uuid4()
    other_group_id = uuid4()
    father_id = uuid4()
    other_patient_id = uuid4()

    db.execute(
        text(
            "INSERT INTO users (id, full_name, email, phone_number, password_hash) VALUES (:id, :n, :e, :p, :h)"
        ),
        [
            {"id": 1, "n": owner.full_name, "e": owner.email, "p": owner.phone_number, "h": "hashed"},
            {"id": 2, "n": other.full_name, "e": other.email, "p": other.phone_number, "h": "hashed"},
        ],
    )
    db.execute(
        text("INSERT INTO care_groups (id, owner_user_id, name) VALUES (:id, :uid, :n)"),
        [
            {"id": owner_group_id.hex, "uid": 1, "n": "Arjun Family"},
            {"id": other_group_id.hex, "uid": 2, "n": "Other Family"},
        ],
    )
    db.execute(
        text("INSERT INTO patient_profiles (id, care_group_id, full_name, relationship) VALUES (:id, :gid, :n, :r)"),
        [
            {"id": father_id.hex, "gid": owner_group_id.hex, "n": "Rajesh Sharma", "r": "father"},
            {"id": other_patient_id.hex, "gid": other_group_id.hex, "n": "Private Patient", "r": "mother"},
        ],
    )
    db.commit()

    father = SimpleNamespace(id=father_id)
    other_patient = SimpleNamespace(id=other_patient_id)

    app = create_app()
    current = {"user": owner}

    app.dependency_overrides[get_db] = lambda: (yield db)
    app.dependency_overrides[get_current_user] = lambda: current["user"]

    client = TestClient(app)
    yield client, db, father, other_patient, other, current

    db.close()
    engine.dispose()


def test_care_full_crud_and_history_logging(care_env):
    client, _db, father, _other_patient, _other, _current = care_env
    base = f"/api/v1/care/{father.id}"

    res = client.get(base)
    assert res.status_code == 200
    body = res.json()
    assert body["medicines"] == []
    assert body["safety_settings"]["safe_radius_meters"] == 500.0

    med_res = client.post(
        f"{base}/medicines",
        json={"name": "Amlodipine", "dosage": "5 mg", "time_label": "8:30 AM"},
    )
    assert med_res.status_code == 201
    med_id = med_res.json()["id"]

    patch_med = client.patch(f"{base}/medicines/{med_id}", json={"status": "taken"})
    assert patch_med.status_code == 200
    assert patch_med.json()["status"] == "taken"

    # Invalid enum and missing record checks
    assert client.patch(f"{base}/medicines/{med_id}", json={"status": "bogus"}).status_code == 422
    assert client.delete(f"{base}/medicines/{uuid4()}").status_code == 404

    when = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    apt_res = client.post(
        f"{base}/appointments",
        json={
            "doctor_name": "Dr. Ramesh Kumar",
            "hospital": "City Care Hospital",
            "scheduled_at": when,
            "reminder_enabled": True,
        },
    )
    assert apt_res.status_code == 201
    apt_id = apt_res.json()["id"]

    apt_patch = client.patch(
        f"{base}/appointments/{apt_id}",
        json={"reminder_enabled": False},
    )
    assert apt_patch.status_code == 200
    assert apt_patch.json()["reminder_enabled"] is False

    task_res = client.post(
        f"{base}/tasks",
        json={"title": "Morning walk", "category": "walk", "target": "20 min"},
    )
    assert task_res.status_code == 201
    task_id = task_res.json()["id"]

    task_patch = client.patch(f"{base}/tasks/{task_id}", json={"completed": True})
    assert task_patch.status_code == 200
    assert task_patch.json()["completed"] is True

    emg_res = client.post(
        f"{base}/emergency-contacts",
        json={"name": "Karthik Sharma", "relation": "Son", "phone": "+919000000011"},
    )
    assert emg_res.status_code == 201
    emg_id = emg_res.json()["id"]

    safe_res = client.patch(
        f"{base}/safety-settings",
        json={"location_consent": True, "safe_radius_meters": 750},
    )
    assert safe_res.status_code == 200
    assert safe_res.json()["location_consent"] is True
    assert safe_res.json()["safe_radius_meters"] == 750

    sos_res = client.post(f"{base}/sos-preview")
    assert sos_res.status_code == 201
    assert sos_res.json()["badge"] == "SOS Preview"
    assert "1 contact(s)" in sos_res.json()["detail"]

    overview = client.get(base).json()
    assert len(overview["medicines"]) == 1
    assert len(overview["appointments"]) == 1
    assert len(overview["tasks"]) == 1
    assert len(overview["emergency_contacts"]) == 1
    assert len(overview["history"]) == 4

    assert client.delete(f"{base}/medicines/{med_id}").status_code == 204
    assert client.delete(f"{base}/appointments/{apt_id}").status_code == 204
    assert client.delete(f"{base}/tasks/{task_id}").status_code == 204
    assert client.delete(f"{base}/emergency-contacts/{emg_id}").status_code == 204


def test_care_patient_isolation_and_validation(care_env):
    client, _db, father, other_patient, _other, _current = care_env

    assert client.get(f"/api/v1/care/{other_patient.id}").status_code == 404
    assert (
        client.post(
            f"/api/v1/care/{other_patient.id}/medicines",
            json={"name": "Test", "dosage": "1", "time_label": "9 AM"},
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/care/{father.id}/safety-settings",
            json={"safe_radius_meters": 50},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/v1/care/{father.id}/medicines",
            json={"name": "Test", "unexpected": True},
        ).status_code
        == 422
    )


def test_care_records_cascade_on_profile_delete(care_env):
    client, db, father, _other_patient, _other, _current = care_env
    base = f"/api/v1/care/{father.id}"

    client.post(f"{base}/medicines", json={"name": "Metformin"})
    client.post(
        f"{base}/appointments",
        json={
            "doctor_name": "Dr. Rao",
            "scheduled_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    client.post(f"{base}/tasks", json={"title": "Walk"})
    client.post(
        f"{base}/emergency-contacts",
        json={"name": "Ananya", "phone": "+919000000099"},
    )
    client.patch(f"{base}/safety-settings", json={"location_consent": True})

    db.execute(
        text("DELETE FROM patient_profiles WHERE id = :id"),
        {"id": father.id.hex},
    )
    db.commit()

    assert db.query(CareMedicine).count() == 0
    assert db.query(CareAppointment).count() == 0
    assert db.query(CareTask).count() == 0
    assert db.query(CareEmergencyContact).count() == 0
    assert db.query(CareSafetySettings).count() == 0
    assert db.query(CareHistoryEntry).count() == 0


def test_care_openapi_count_and_requires_auth():
    app = create_app()
    ops = [
        (m.upper(), p)
        for p, item in app.openapi()["paths"].items()
        for m in item
        if m.lower() in {"get", "post", "put", "patch", "delete"}
    ]
    care_ops = [op for op in ops if "/care/" in op[1]]
    assert len(care_ops) == 14
    assert len(ops) == len(set(ops))
    assert len(ops) >= 63
    with TestClient(app) as client:
        assert client.get(f"/api/v1/care/{uuid4()}").status_code == 401
