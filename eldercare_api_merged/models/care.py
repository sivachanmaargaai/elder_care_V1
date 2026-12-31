"""Patient-scoped Care tab models: medicines, appointments, tasks, contacts, safety & history."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class CareMedicine(Base):
    __tablename__ = "care_medicines"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'taken', 'skipped')",
            name="ck_care_medicines_status",
        ),
        Index("ix_care_medicines_patient", "patient_profile_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    patient_profile_id: Mapped[UUID] = mapped_column(
        ForeignKey("patient_profiles.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    dosage: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    time_label: Mapped[str] = mapped_column(String(40), nullable=False, default="9:00 AM")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class CareAppointment(Base):
    __tablename__ = "care_appointments"
    __table_args__ = (
        Index("ix_care_appointments_patient_date", "patient_profile_id", "scheduled_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    patient_profile_id: Mapped[UUID] = mapped_column(
        ForeignKey("patient_profiles.id", ondelete="CASCADE"), nullable=False
    )
    doctor_name: Mapped[str] = mapped_column(String(120), nullable=False)
    hospital: Mapped[str] = mapped_column(String(160), nullable=False, default="Clinic")
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reminder_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    reminder_lead: Mapped[str] = mapped_column(
        String(40), nullable=False, default="1 hour before", server_default="1 hour before"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class CareTask(Base):
    __tablename__ = "care_tasks"
    __table_args__ = (Index("ix_care_tasks_patient", "patient_profile_id"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    patient_profile_id: Mapped[UUID] = mapped_column(
        ForeignKey("patient_profiles.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False, default="water")
    target: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    completed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class CareEmergencyContact(Base):
    __tablename__ = "care_emergency_contacts"
    __table_args__ = (
        Index("ix_care_emergency_contacts_patient", "patient_profile_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    patient_profile_id: Mapped[UUID] = mapped_column(
        ForeignKey("patient_profiles.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    relation: Mapped[str] = mapped_column(String(60), nullable=False, default="Family")
    phone: Mapped[str] = mapped_column(String(30), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class CareSafetySettings(Base):
    __tablename__ = "care_safety_settings"

    patient_profile_id: Mapped[UUID] = mapped_column(
        ForeignKey("patient_profiles.id", ondelete="CASCADE"), primary_key=True
    )
    location_consent: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    safe_radius_meters: Mapped[float] = mapped_column(
        Float, nullable=False, default=500.0, server_default=text("500")
    )
    safe_zone_label: Mapped[str] = mapped_column(
        String(120), nullable=False, default="Home safe area", server_default="Home safe area"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class CareHistoryEntry(Base):
    __tablename__ = "care_history_entries"
    __table_args__ = (
        CheckConstraint(
            "entry_type IN ('medicine', 'task', 'appointment', 'sos')",
            name="ck_care_history_type",
        ),
        Index("ix_care_history_patient_time", "patient_profile_id", "recorded_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    patient_profile_id: Mapped[UUID] = mapped_column(
        ForeignKey("patient_profiles.id", ondelete="CASCADE"), nullable=False
    )
    entry_type: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    badge: Mapped[str] = mapped_column(String(32), nullable=False, default="Logged")
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
