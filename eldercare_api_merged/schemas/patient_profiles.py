from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from schemas.auth import Gender, PatientProfileCreate


def _clean_name_list(values: list[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()

    for item in values:
        item = " ".join(item.split())
        if not item:
            continue

        key = item.casefold()
        if key not in seen:
            seen.add(key)
            cleaned.append(item[:120])

    return cleaned


class PatientProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    date_of_birth: date | None = None
    gender: Gender | None = None
    blood_group: str | None = Field(default=None, max_length=5)
    abha_number: str | None = Field(default=None, min_length=14, max_length=14)
    allergies: list[str] | None = Field(default=None, max_length=30)
    medical_conditions: list[str] | None = Field(default=None, max_length=30)
    photo_base64: str | None = None

    @field_validator("full_name")
    @classmethod
    def normalize_name(cls, value):
        if value is None:
            raise ValueError("Full name cannot be empty.")
        value = " ".join(value.split())
        if len(value) < 2:
            raise ValueError("Patient name must contain at least 2 characters.")
        return value

    @field_validator("date_of_birth")
    @classmethod
    def validate_birth_date(cls, value):
        if value is not None and not date(1900, 1, 1) <= value <= date.today():
            raise ValueError("Enter a valid date of birth.")
        return value

    @field_validator("blood_group")
    @classmethod
    def validate_blood_group(cls, value):
        if value is None or not value.strip():
            return None
        value = value.strip().upper()
        if value not in {"A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"}:
            raise ValueError("Enter a valid blood group.")
        return value

    @field_validator("abha_number")
    @classmethod
    def validate_abha(cls, value):
        if value is None or not value.strip():
            return None
        value = value.strip()
        if not value.isdigit() or len(value) != 14:
            raise ValueError("ABHA number must contain exactly 14 digits.")
        return value

    @field_validator("allergies", "medical_conditions")
    @classmethod
    def normalize_name_lists(cls, values):
        if values is None:
            return []
        return _clean_name_list(values)


class AddPatientProfileRequest(PatientProfileCreate):
    model_config = ConfigDict(extra="forbid")

    date_of_birth: date
    gender: Gender
    photo_base64: str | None = None

    @field_validator("date_of_birth")
    @classmethod
    def validate_birth_date(cls, value: date):
        if value < date(1900, 1, 1) or value > date.today():
            raise ValueError("Enter a valid date of birth.")
        return value


class PatientProfileResponse(BaseModel):
    id: UUID
    care_group_id: UUID
    relationship_type: str
    full_name: str
    date_of_birth: date | None
    gender: str | None
    blood_group: str | None
    abha_number: str | None
    abha_verified: bool
    photo_base64: str | None = None
    medical_conditions: list[str] = Field(default_factory=list)
    allergies: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
