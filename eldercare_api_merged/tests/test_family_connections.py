from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.dependencies import get_current_user
from database import get_db
from models import FamilyConnection, User
from routes.family_connections import router


@pytest.fixture
def family():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    users = [User(id=i, full_name=f"User {i}", phone_number=f"+91900000000{i}", is_active=True)
             for i in range(1, 4)]
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE care_groups (id CHAR(32), owner_user_id INTEGER)"))
        conn.execute(text("""CREATE TABLE patient_profiles (
            id CHAR(32), care_group_id CHAR(32), linked_user_id INTEGER, relationship TEXT,
            full_name TEXT, date_of_birth DATE, gender TEXT, blood_group TEXT,
            allergies TEXT, medical_conditions TEXT, abha_number TEXT, abha_verified BOOLEAN,
            created_at DATETIME, updated_at DATETIME, abha_sbx_linked_at DATETIME)"""))
        for user in users:
            group = uuid4().hex
            conn.execute(text("INSERT INTO care_groups VALUES (:g,:u)"), {"g": group, "u": user.id})
            conn.execute(text("""INSERT INTO patient_profiles
                (id,care_group_id,linked_user_id,relationship,full_name,allergies,medical_conditions)
                VALUES (:id,:g,:u,'self','Test','[]','[]')"""),
                {"id": uuid4().hex, "g": group, "u": user.id})
    User.__table__.create(engine)
    FamilyConnection.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as session:
        for user in users:
            user.email = f"test{user.id}@example.com"
            user.hashed_password = "disabled"
        session.add_all(users)
        session.commit()
    app = FastAPI()
    app.include_router(router)
    actor = [users[0]]
    app.dependency_overrides[get_current_user] = lambda: actor[0]

    def db():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = db
    with TestClient(app) as client:
        yield client, actor, users, engine
    engine.dispose()


def test_invite_grant_revoke(family):
    client, actor, users, _ = family
    base = "/family-connections"
    invite = client.post(base, json={"phone": users[1].phone_number, "permissions": ["history", "emergency"]})
    assert invite.status_code == 201
    data = invite.json()
    path = base + "/" + data["id"]
    assert data["code"] not in client.get(base).text
    assert client.get(path + "/shared/emergency").status_code == 403
    actor[0] = users[2]
    assert client.post(path + "/verify", json={"code": data["code"]}).status_code == 404
    actor[0] = users[1]
    assert client.post(path + "/decision", json={"action": "approve", "permissions": ["history"]}).status_code == 409
    assert client.post(path + "/verify", json={"code": "wrong"}).status_code == 400
    assert client.post(path + "/verify", json={"code": data["code"]}).status_code == 200
    assert client.post(path + "/verify", json={"code": data["code"]}).status_code == 409
    assert client.post(path + "/decision", json={"action": "approve", "permissions": ["upload"]}).status_code == 422
    actor[0] = users[0]
    assert client.get(path + "/shared/emergency").status_code == 403
    actor[0] = users[1]
    assert client.post(path + "/decision", json={"action": "approve", "permissions": ["emergency"]}).status_code == 200
    actor[0] = users[0]
    assert client.get(path + "/shared/emergency").status_code == 200
    assert client.get(path + "/shared/history").status_code == 403
    actor[0] = users[1]
    assert client.post(path + "/decision", json={"action": "revoke"}).status_code == 200
    actor[0] = users[0]
    assert client.get(path + "/shared/emergency").status_code == 403


def test_expiry_and_decline(family):
    client, actor, users, engine = family
    base = "/family-connections"
    data = client.post(base, json={"phone": users[1].phone_number, "permissions": ["documents"]}).json()
    with Session(engine) as db:
        link = db.query(FamilyConnection).one()
        link.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    actor[0] = users[1]
    path = base + "/" + data["id"]
    assert client.post(path + "/verify", json={"code": data["code"]}).status_code == 409
    actor[0] = users[0]
    another = client.post(base, json={"phone": users[1].phone_number, "permissions": ["documents"]}).json()
    actor[0] = users[1]
    assert client.post(path + "/verify", json={"code": another["code"]}).status_code == 200
    assert client.post(path + "/decision", json={"action": "decline"}).json()["status"] == "declined"
    actor[0] = users[0]
    assert client.get(path + "/shared/documents").status_code == 403
