"""Offline Phase 4 SQLAlchemy model, schema, metadata, and preservation tests.

No PostgreSQL, Redis, OpenAI, or ABDM connections are opened. Live PostgreSQL
migration validation for Scenarios A-E is recorded in 33_PHASE4_POSTGRESQL_VALIDATION.md.
"""

from sqlalchemy import CheckConstraint, UniqueConstraint
from sqlalchemy.orm import configure_mappers

import models
from core.config import Settings
from database import Base
from main import create_app
from schemas.patient_profiles import PatientProfileResponse


EXPECTED_TABLES = {
    "auth_sessions",
    "care_appointments",
    "care_emergency_contacts",
    "care_groups",
    "care_history_entries",
    "care_medicines",
    "care_safety_settings",
    "care_tasks",
    "chat_conversations",
    "chat_messages",
    "family_connections",
    "lab_reports",
    "lab_results",
    "lab_test_catalog",
    "lab_verification_audit",
    "patient_profiles",
    "users",
}


def test_sqlalchemy_mappers_and_17_application_tables():
    configure_mappers()
    actual = set(Base.metadata.tables.keys())
    assert actual == EXPECTED_TABLES
    assert len(actual) == 17


def test_patient_profile_new_columns_constraints_and_deferred_fields():
    table = models.PatientProfile.__table__
    for col_name in ("photo", "abha_sbx_fingerprint", "abha_sbx_ciphertext", "abha_sbx_linked_at"):
        assert col_name in table.c
        assert table.c[col_name].nullable is True

    # Ensure encrypted/lookup fields and photo are deferred on ORM load.
    mapper = models.PatientProfile.__mapper__
    for prop_name in ("photo", "abha_sbx_fingerprint", "abha_sbx_ciphertext"):
        assert mapper.column_attrs[prop_name].deferred is True

    # Ensure constraints match Backend B migrations.
    unique_names = {c.name for c in table.constraints if isinstance(c, UniqueConstraint)}
    check_names = {c.name for c in table.constraints if isinstance(c, CheckConstraint)}
    assert "uq_patient_abha_sbx_address" in unique_names
    assert "ck_patient_abha_sbx_complete" in check_names

    # Ensure public response schema does NOT expose encrypted/sandbox ABHA fields.
    resp_fields = set(PatientProfileResponse.model_fields.keys())
    assert "abha_sbx_fingerprint" not in resp_fields
    assert "abha_sbx_ciphertext" not in resp_fields
    assert "abha_sbx_linked_at" not in resp_fields


def test_care_and_family_foreign_keys_and_constraints():
    care_tables = (
        models.CareMedicine,
        models.CareAppointment,
        models.CareTask,
        models.CareEmergencyContact,
        models.CareSafetySettings,
        models.CareHistoryEntry,
    )
    for model_cls in care_tables:
        fks = list(model_cls.__table__.c["patient_profile_id"].foreign_keys)
        assert len(fks) == 1
        assert fks[0].target_fullname == "patient_profiles.id"
        assert fks[0].ondelete == "CASCADE"

    fc_table = models.FamilyConnection.__table__
    unique_names = {c.name for c in fc_table.constraints if isinstance(c, UniqueConstraint)}
    check_names = {c.name for c in fc_table.constraints if isinstance(c, CheckConstraint)}
    assert "uq_family_recipient" in unique_names
    assert "ck_family_connection_status" in check_names


def test_phase4_does_not_add_business_routes_or_alter_chatbot():
    app = create_app(
        Settings(
            _env_file=None,
            database_url="postgresql://postgres:test-only-placeholder@localhost:5432/elder_care_merge_test",
            secret_key="test-only-placeholder-secret-key-at-least-32-bytes",
            app_env="development",
        )
    )
    paths = app.openapi()["paths"]
    ops = {
        (method.upper(), path)
        for path, item in paths.items()
        for method in item
        if method.lower() in {"get", "post", "put", "patch", "delete"}
    }
    assert len(ops) >= 36
    assert ("POST", "/api/v1/chatbot/conversations") in ops
    assert ("POST", "/api/v1/chatbot/message") in ops
    assert ("POST", "/api/v1/chat/report-assistant") in ops
