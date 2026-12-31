import base64
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, undefer

from core.dependencies import get_current_user
from database import get_db
from models import CareGroup, PatientProfile
from models.lab_report import LabReport
from models.lab_verification_audit import LabVerificationAudit
from models.user import User
from schemas.patient_profiles import (
    AddPatientProfileRequest,
    PatientProfileResponse,
    PatientProfileUpdate,
)
from services.lab_report_storage import delete_lab_report_file
from services.profile_photo import normalize_profile_photo

router = APIRouter(prefix="/auth/patient-profiles", tags=["Patient Profiles"])


def _owned_profile_query(user_id: int, profile_id: UUID | None = None):
    query = (
        select(PatientProfile)
        .options(undefer(PatientProfile.photo))
        .join(CareGroup, PatientProfile.care_group_id == CareGroup.id)
        .where(CareGroup.owner_user_id == user_id)
    )
    if profile_id is not None:
        query = query.where(PatientProfile.id == profile_id)
    return query


def _serialize(profile: PatientProfile) -> PatientProfileResponse:
    return PatientProfileResponse(
        id=profile.id,
        care_group_id=profile.care_group_id,
        relationship_type=profile.relationship_type,
        full_name=profile.full_name,
        date_of_birth=profile.date_of_birth,
        gender=profile.gender,
        blood_group=profile.blood_group,
        abha_number=profile.abha_number,
        abha_verified=profile.abha_verified,
        photo_base64=(
            base64.b64encode(profile.photo).decode("ascii") if profile.photo else None
        ),
        medical_conditions=profile.medical_conditions or [],
        allergies=profile.allergies or [],
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


@router.get("/", response_model=list[PatientProfileResponse])
def list_patient_profiles(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    profiles = db.scalars(
        _owned_profile_query(current_user.id).order_by(PatientProfile.created_at.asc())
    ).all()
    return [_serialize(profile) for profile in profiles]


@router.post(
    "/",
    response_model=PatientProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_patient_profile(
    payload: AddPatientProfileRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    care_group = db.scalars(
        select(CareGroup)
        .where(CareGroup.owner_user_id == current_user.id)
        .order_by(CareGroup.created_at.asc())
        .limit(1)
        .with_for_update()
    ).first()

    if care_group is None:
        raise HTTPException(
            status_code=404,
            detail="Care group not found.",
        )

    existing = db.scalars(
        select(PatientProfile).where(
            PatientProfile.care_group_id == care_group.id,
            PatientProfile.relationship_type == payload.relationship.value,
        )
    ).all()

    for profile in existing:
        if (
            payload.relationship.value == "self"
            or profile.full_name.casefold() == payload.full_name.casefold()
        ):
            raise HTTPException(
                status_code=409,
                detail="This profile already exists.",
            )

    profile = PatientProfile(
        care_group_id=care_group.id,
        linked_user_id=(
            current_user.id if payload.relationship.value == "self" else None
        ),
        full_name=payload.full_name,
        photo=normalize_profile_photo(payload.photo_base64),
        relationship_type=payload.relationship.value,
        date_of_birth=payload.date_of_birth,
        gender=payload.gender.value,
        blood_group=payload.blood_group,
        medical_conditions=payload.medical_conditions,
        allergies=payload.allergies,
        abha_number=payload.abha_number,
        abha_verified=False,
    )

    try:
        db.add(profile)
        db.commit()
        db.refresh(profile)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Unable to create a duplicate profile.",
        ) from exc

    return _serialize(profile)


@router.patch("/{patient_profile_id}", response_model=PatientProfileResponse)
def update_patient_profile(
    patient_profile_id: UUID,
    payload: PatientProfileUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    profile = db.scalars(
        _owned_profile_query(current_user.id, patient_profile_id)
    ).first()
    if profile is None:
        raise HTTPException(status_code=404, detail="Patient profile not found.")

    changes = payload.model_dump(exclude_unset=True, mode="python")
    if "photo_base64" in changes:
        changes["photo"] = normalize_profile_photo(changes.pop("photo_base64"))
    if changes.get("gender") is not None:
        changes["gender"] = changes["gender"].value
    if not changes:
        raise HTTPException(status_code=400, detail="No profile fields were provided.")

    if "abha_number" in changes and changes["abha_number"] != profile.abha_number:
        profile.abha_verified = False

    for field, value in changes.items():
        setattr(profile, field, value)

    try:
        db.commit()
        db.refresh(profile)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "A profile with these details already exists.") from exc
    except Exception:
        db.rollback()
        raise

    return _serialize(profile)


@router.delete("/{patient_profile_id}", status_code=204)
def delete_patient_profile(
    patient_profile_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    profile = db.scalar(
        _owned_profile_query(current_user.id, patient_profile_id)
        .with_for_update(of=PatientProfile)
    )
    if profile is None:
        raise HTTPException(404, "Patient profile not found.")

    reports = db.execute(
        select(
            LabReport.id,
            LabReport.storage_key,
            LabReport.source_verified,
            LabReport.date_verified,
            LabReport.verified_at,
        ).where(LabReport.patient_profile_id == profile.id)
    ).all()

    if reports:
        report_ids = [report.id for report in reports]
        has_verified = any(
            report.source_verified
            or report.date_verified
            or report.verified_at is not None
            for report in reports
        )
        has_audit = (
            db.scalar(
                select(LabVerificationAudit.id)
                .where(LabVerificationAudit.lab_report_id.in_(report_ids))
                .limit(1)
            )
            is not None
        )
        # R-03 conservative policy: never silently destroy clinical verification
        # history or LabVerificationAudit rows until a retention policy is approved.
        if has_verified or has_audit:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Cannot delete this patient profile because it contains verified "
                    "laboratory reports or verification audit history."
                ),
            )

    try:
        db.delete(profile)
        db.commit()
    except Exception:
        db.rollback()
        raise

    for report in reports:
        delete_lab_report_file(report.storage_key)

    return Response(status_code=204)
