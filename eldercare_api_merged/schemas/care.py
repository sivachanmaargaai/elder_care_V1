"""Strict Pydantic v2 schemas for patient-scoped Care tab endpoints."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

MedicineStatus = Literal["pending", "taken", "skipped"]
CareHistoryType = Literal["medicine", "task", "appointment", "sos"]


class MedicineCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    dosage: str = Field(default="", max_length=120)
    time_label: str = Field(default="9:00 AM", min_length=1, max_length=40)


class MedicineUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    dosage: str | None = Field(default=None, max_length=120)
    time_label: str | None = Field(default=None, min_length=1, max_length=40)
    status: MedicineStatus | None = None


class MedicineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    patient_profile_id: UUID
    name: str
    dosage: str
    time_label: str
    status: MedicineStatus
    created_at: datetime
    updated_at: datetime


class AppointmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doctor_name: str = Field(min_length=1, max_length=120)
    hospital: str = Field(default="Clinic", min_length=1, max_length=160)
    scheduled_at: datetime
    reminder_enabled: bool = True
    reminder_lead: str = Field(default="1 hour before", max_length=40)


class AppointmentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doctor_name: str | None = Field(default=None, min_length=1, max_length=120)
    hospital: str | None = Field(default=None, min_length=1, max_length=160)
    scheduled_at: datetime | None = None
    reminder_enabled: bool | None = None
    reminder_lead: str | None = Field(default=None, max_length=40)


class AppointmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    patient_profile_id: UUID
    doctor_name: str
    hospital: str
    scheduled_at: datetime
    reminder_enabled: bool
    reminder_lead: str
    created_at: datetime
    updated_at: datetime


class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    category: str = Field(default="water", min_length=1, max_length=30)
    target: str = Field(default="", max_length=120)


class TaskUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=120)
    category: str | None = Field(default=None, min_length=1, max_length=30)
    target: str | None = Field(default=None, max_length=120)
    completed: bool | None = None


class TaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    patient_profile_id: UUID
    title: str
    category: str
    target: str
    completed: bool
    created_at: datetime
    updated_at: datetime


class EmergencyContactCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    relation: str = Field(default="Family", min_length=1, max_length=60)
    phone: str = Field(min_length=6, max_length=30)


class EmergencyContactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    patient_profile_id: UUID
    name: str
    relation: str
    phone: str
    created_at: datetime
    updated_at: datetime


class SafetySettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    location_consent: bool | None = None
    safe_radius_meters: float | None = Field(default=None, ge=100.0, le=5000.0)
    safe_zone_label: str | None = Field(default=None, min_length=1, max_length=120)


class SafetySettingsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    location_consent: bool = False
    safe_radius_meters: float = 500.0
    safe_zone_label: str = "Home safe area"


class CareHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    entry_type: CareHistoryType
    title: str
    detail: str
    badge: str
    recorded_at: datetime


class CareOverviewResponse(BaseModel):
    patient_profile_id: UUID
    medicines: list[MedicineResponse]
    appointments: list[AppointmentResponse]
    tasks: list[TaskResponse]
    emergency_contacts: list[EmergencyContactResponse]
    safety_settings: SafetySettingsResponse
    history: list[CareHistoryResponse]
