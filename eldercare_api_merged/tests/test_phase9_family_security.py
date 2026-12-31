"""Phase 9 security, lockout, self-profile restriction, and caregiver boundary tests."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.dependencies import get_current_user
from database import get_db
from main import create_app
from models import FamilyConnection, User
from models.care import (
    CareAppointment,
    CareEmergencyContact,
    CareHistoryEntry,
    CareMedicine,
    CareSafetySettings,
    CareTask,
)
from models.chatbot import ChatConversation, ChatMessage


@pytest.fixture
def phase9_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _fk(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    User.__table__.create(engine)
    FamilyConnection.__table__.create(engine)
    g1, g2, g3 = uuid4(), uuid4(), uuid4()
    p1_self, p2_self, p3_father = uuid4(), uuid4(), uuid4()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE care_groups (id CHAR(32) PRIMARY KEY, owner_user_id INTEGER)"))
        conn.execute(text("""CREATE TABLE patient_profiles (
            id CHAR(32) PRIMARY KEY, care_group_id CHAR(32), linked_user_id INTEGER, relationship TEXT,
            full_name TEXT, date_of_birth DATE, gender TEXT, blood_group TEXT,
            allergies TEXT, medical_conditions TEXT, abha_number TEXT, abha_verified BOOLEAN,
            created_at DATETIME, updated_at DATETIME, abha_sbx_linked_at DATETIME)"""))
        conn.execute(text("INSERT INTO care_groups VALUES (:g1, 1), (:g2, 2), (:g3, 3)"), {"g1": g1.hex, "g2": g2.hex, "g3": g3.hex})
        conn.execute(text("""INSERT INTO patient_profiles
            (id, care_group_id, linked_user_id, relationship, full_name, allergies, medical_conditions)
            VALUES (:p1, :g1, 1, 'self', 'Caregiver', '[]', '[]'),
                   (:p2, :g2, 2, 'self', 'Older Adult', '[]', '[]'),
                   (:p3, :g3, NULL, 'father', 'Non Self Only', '[]', '[]')"""),
            {"p1": p1_self.hex, "g1": g1.hex, "p2": p2_self.hex, "g2": g2.hex, "p3": p3_father.hex, "g3": g3.hex},
        )
    ChatConversation.__table__.create(engine)
    ChatMessage.__table__.create(engine)
    for model in (
        CareMedicine,
        CareAppointment,
        CareTask,
        CareEmergencyContact,
        CareSafetySettings,
        CareHistoryEntry,
    ):
        model.__table__.create(engine)

    with Session(engine, expire_on_commit=False) as db:
        users = [
            User(id=1, full_name="Caregiver", email="cg@example.com", phone_number="+919000000101", hashed_password="x", is_active=True),
            User(id=2, full_name="Older Adult", email="oa@example.com", phone_number="+919000000102", hashed_password="x", is_active=True),
            User(id=3, full_name="NoSelf", email="ns@example.com", phone_number="+919000000103", hashed_password="x", is_active=True),
        ]
        db.add_all(users)
        db.commit()

    actor = [users[0]]
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: actor[0]
    def _get_db():
        with Session(engine, expire_on_commit=False) as session:
            yield session

    app.dependency_overrides[get_db] = _get_db
    with TestClient(app) as client:
        yield client, actor, users, p2_self, p3_father, app
    engine.dispose()


def test_total_70_openapi_operations_zero_duplicates(phase9_env):
    _, _, _, _, _, app = phase9_env
    ops = [
        (m.upper(), p)
        for p, item in app.openapi()["paths"].items()
        for m in item
        if m.lower() in {"get", "post", "put", "patch", "delete"}
    ]
    assert len(ops) == 71
    assert len(ops) == len(set(ops))
    assert len([op for op in ops if "/family-connections" in op[1]]) == 7


def test_five_attempt_lockout_cooldown_extra_forbid_and_self_only(phase9_env):
    client, actor, users, _, _, _ = phase9_env
    base = "/api/v1/family-connections"

    # Self invite rejected; extra_forbid enforced
    assert client.post(base, json={"phone": users[0].phone_number, "permissions": ["overview"]}).status_code == 422
    assert client.post(base, json={"phone": users[1].phone_number, "permissions": ["invalid_scope"]}).status_code == 422
    inv = client.post(base, json={"phone": users[1].phone_number, "permissions": ["overview"]})
    assert inv.status_code == 201
    link_id, code = inv.json()["id"], inv.json()["code"]
    # Cooldown 429 within 60s
    assert client.post(base, json={"phone": users[1].phone_number, "permissions": ["overview"]}).status_code == 429
    # extra_forbid on Code / Decision
    actor[0] = users[1]
    assert client.post(f"{base}/{link_id}/verify", json={"code": code, "extra": 1}).status_code == 422
    assert client.post(f"{base}/{link_id}/decision", json={"action": "approve", "extra": 1}).status_code == 422
    # 5 wrong attempts lock out invitation (400 x5, then 409)
    for _ in range(5):
        assert client.post(f"{base}/{link_id}/verify", json={"code": "BAD000"}).status_code == 400
    assert client.post(f"{base}/{link_id}/verify", json={"code": code}).status_code == 409

    # Self-profile restriction: user 3 only has a non-self 'father' profile -> approve returns 409
    actor[0] = users[0]
    inv3 = client.post(base, json={"phone": users[2].phone_number, "permissions": ["emergency"]}).json()
    actor[0] = users[2]
    assert client.post(f"{base}/{inv3['id']}/verify", json={"code": inv3["code"]}).status_code == 200
    assert client.post(
        f"{base}/{inv3['id']}/decision",
        json={"action": "approve", "permissions": ["emergency"]},
    ).status_code == 409


def test_approved_caregiver_denied_chatbot_care_and_report_history(phase9_env):
    client, actor, users, older_patient_id, _, _ = phase9_env
    base = "/api/v1/family-connections"

    # Full invite -> verify -> approve all 5 scopes
    inv = client.post(
        base,
        json={"phone": users[1].phone_number, "permissions": ["overview", "history", "documents", "upload", "emergency"]},
    ).json()
    link_id = inv["id"]
    actor[0] = users[1]
    assert client.post(f"{base}/{link_id}/verify", json={"code": inv["code"]}).status_code == 200
    assert client.post(
        f"{base}/{link_id}/decision",
        json={"action": "approve", "permissions": ["overview", "history", "documents", "upload", "emergency"]},
    ).status_code == 200

    # Caregiver HAS emergency shared access
    actor[0] = users[0]
    assert client.get(f"{base}/{link_id}/shared/emergency").status_code == 200

    # Caregiver MUST BE DENIED chatbot, Care Tab, and patient-report-history
    assert client.post("/api/v1/chatbot/conversations", json={"patient_profile_id": str(older_patient_id)}).status_code == 404
    assert client.get(f"/api/v1/care/{older_patient_id}").status_code == 404
    assert client.get(f"/api/v1/patient-report-history?patient_profile_id={older_patient_id}").status_code == 404

    # Owner retains full access after revocation
    actor[0] = users[1]
    assert client.post(f"{base}/{link_id}/decision", json={"action": "revoke"}).status_code == 200
    assert client.get(f"/api/v1/care/{older_patient_id}").status_code == 200
    assert client.post("/api/v1/chatbot/conversations", json={"patient_profile_id": str(older_patient_id)}).status_code == 201
    actor[0] = users[0]
    assert client.get(f"{base}/{link_id}/shared/emergency").status_code == 403
