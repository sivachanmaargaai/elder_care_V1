"""Patient-scoped CRUD API for the Care tab (medicines, appointments, tasks, contacts, safety & history)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.dependencies import get_current_user
from database import get_db
from models import CareGroup, PatientProfile
from models.care import (
    CareAppointment,
    CareEmergencyContact,
    CareHistoryEntry,
    CareMedicine,
    CareSafetySettings,
    CareTask,
)
from models.user import User
from schemas.care import (
    AppointmentCreate,
    AppointmentResponse,
    AppointmentUpdate,
    CareHistoryResponse,
    CareOverviewResponse,
    EmergencyContactCreate,
    EmergencyContactResponse,
    MedicineCreate,
    MedicineResponse,
    MedicineUpdate,
    SafetySettingsResponse,
    SafetySettingsUpdate,
    TaskCreate,
    TaskResponse,
    TaskUpdate,
)

router = APIRouter(prefix="/care/{patient_profile_id}", tags=["Care"])

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _require_owned_profile(
    db: Session, user_id: int, patient_profile_id: UUID
) -> PatientProfile:
    profile = db.scalar(
        select(PatientProfile)
        .join(CareGroup, PatientProfile.care_group_id == CareGroup.id)
        .where(
            CareGroup.owner_user_id == user_id,
            PatientProfile.id == patient_profile_id,
        )
    )
    if profile is None:
        raise HTTPException(status_code=404, detail="Patient profile not found.")
    return profile


def _record_history(
    db: Session,
    patient_profile_id: UUID,
    *,
    entry_type: str,
    title: str,
    detail: str,
    badge: str,
) -> CareHistoryEntry:
    entry = CareHistoryEntry(
        patient_profile_id=patient_profile_id,
        entry_type=entry_type,
        title=title[:180],
        detail=detail,
        badge=badge[:32],
    )
    db.add(entry)
    return entry


def _clean_text(value: str) -> str:
    return " ".join(value.split())


@router.get("", response_model=CareOverviewResponse)
def get_care_overview(
    patient_profile_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)

    medicines = db.scalars(
        select(CareMedicine)
        .where(CareMedicine.patient_profile_id == patient_profile_id)
        .order_by(CareMedicine.created_at.desc())
    ).all()
    appointments = db.scalars(
        select(CareAppointment)
        .where(CareAppointment.patient_profile_id == patient_profile_id)
        .order_by(CareAppointment.scheduled_at.asc())
    ).all()
    tasks = db.scalars(
        select(CareTask)
        .where(CareTask.patient_profile_id == patient_profile_id)
        .order_by(CareTask.created_at.asc())
    ).all()
    contacts = db.scalars(
        select(CareEmergencyContact)
        .where(CareEmergencyContact.patient_profile_id == patient_profile_id)
        .order_by(CareEmergencyContact.created_at.asc())
    ).all()
    safety = db.get(CareSafetySettings, patient_profile_id)
    history = db.scalars(
        select(CareHistoryEntry)
        .where(CareHistoryEntry.patient_profile_id == patient_profile_id)
        .order_by(CareHistoryEntry.recorded_at.desc())
        .limit(100)
    ).all()

    return CareOverviewResponse(
        patient_profile_id=patient_profile_id,
        medicines=list(medicines),
        appointments=list(appointments),
        tasks=list(tasks),
        emergency_contacts=list(contacts),
        safety_settings=(
            SafetySettingsResponse.model_validate(safety)
            if safety is not None
            else SafetySettingsResponse()
        ),
        history=list(history),
    )


@router.post(
    "/medicines",
    response_model=MedicineResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_medicine(
    patient_profile_id: UUID,
    payload: MedicineCreate,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)
    name = _clean_text(payload.name)
    if not name:
        raise HTTPException(422, "Medicine name cannot be empty.")

    medicine = CareMedicine(
        patient_profile_id=patient_profile_id,
        name=name,
        dosage=_clean_text(payload.dosage),
        time_label=_clean_text(payload.time_label) or "9:00 AM",
    )
    db.add(medicine)
    db.commit()
    db.refresh(medicine)
    return medicine


@router.patch("/medicines/{medicine_id}", response_model=MedicineResponse)
def update_medicine(
    patient_profile_id: UUID,
    medicine_id: UUID,
    payload: MedicineUpdate,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)
    medicine = db.scalar(
        select(CareMedicine).where(
            CareMedicine.id == medicine_id,
            CareMedicine.patient_profile_id == patient_profile_id,
        )
    )
    if medicine is None:
        raise HTTPException(404, "Medicine reminder not found.")

    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(400, "No fields provided to update.")

    previous_status = medicine.status
    for field, value in changes.items():
        if isinstance(value, str):
            value = _clean_text(value)
        setattr(medicine, field, value)

    if (
        "status" in changes
        and medicine.status != previous_status
        and medicine.status in {"taken", "skipped"}
    ):
        badge = "Taken" if medicine.status == "taken" else "Skipped"
        detail_dosage = f" ({medicine.dosage})" if medicine.dosage else ""
        _record_history(
            db,
            patient_profile_id,
            entry_type="medicine",
            title=f"{medicine.name}{detail_dosage}",
            detail=f"Marked as {badge} at {medicine.time_label}",
            badge=badge,
        )

    db.commit()
    db.refresh(medicine)
    return medicine


@router.delete("/medicines/{medicine_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_medicine(
    patient_profile_id: UUID,
    medicine_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)
    medicine = db.scalar(
        select(CareMedicine).where(
            CareMedicine.id == medicine_id,
            CareMedicine.patient_profile_id == patient_profile_id,
        )
    )
    if medicine is None:
        raise HTTPException(404, "Medicine reminder not found.")
    db.delete(medicine)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/appointments",
    response_model=AppointmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_appointment(
    patient_profile_id: UUID,
    payload: AppointmentCreate,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)
    doctor_name = _clean_text(payload.doctor_name)
    if not doctor_name:
        raise HTTPException(422, "Doctor name cannot be empty.")
    hospital = _clean_text(payload.hospital) or "Clinic"

    appointment = CareAppointment(
        patient_profile_id=patient_profile_id,
        doctor_name=doctor_name,
        hospital=hospital,
        scheduled_at=payload.scheduled_at,
        reminder_enabled=payload.reminder_enabled,
        reminder_lead=_clean_text(payload.reminder_lead) or "1 hour before",
    )
    db.add(appointment)
    _record_history(
        db,
        patient_profile_id,
        entry_type="appointment",
        title=f"{doctor_name} · {hospital}",
        detail=(
            f"Scheduled with {appointment.reminder_lead} reminder"
            if payload.reminder_enabled
            else "Scheduled without reminder"
        ),
        badge="Scheduled",
    )
    db.commit()
    db.refresh(appointment)
    return appointment


@router.patch("/appointments/{appointment_id}", response_model=AppointmentResponse)
def update_appointment(
    patient_profile_id: UUID,
    appointment_id: UUID,
    payload: AppointmentUpdate,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)
    appointment = db.scalar(
        select(CareAppointment).where(
            CareAppointment.id == appointment_id,
            CareAppointment.patient_profile_id == patient_profile_id,
        )
    )
    if appointment is None:
        raise HTTPException(404, "Appointment not found.")

    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(400, "No fields provided to update.")

    for field, value in changes.items():
        if isinstance(value, str):
            value = _clean_text(value)
        setattr(appointment, field, value)

    db.commit()
    db.refresh(appointment)
    return appointment


@router.delete("/appointments/{appointment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_appointment(
    patient_profile_id: UUID,
    appointment_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)
    appointment = db.scalar(
        select(CareAppointment).where(
            CareAppointment.id == appointment_id,
            CareAppointment.patient_profile_id == patient_profile_id,
        )
    )
    if appointment is None:
        raise HTTPException(404, "Appointment not found.")
    db.delete(appointment)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/tasks",
    response_model=TaskResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_task(
    patient_profile_id: UUID,
    payload: TaskCreate,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)
    title = _clean_text(payload.title)
    if not title:
        raise HTTPException(422, "Task title cannot be empty.")

    task = CareTask(
        patient_profile_id=patient_profile_id,
        title=title,
        category=_clean_text(payload.category).lower() or "water",
        target=_clean_text(payload.target),
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


@router.patch("/tasks/{task_id}", response_model=TaskResponse)
def update_task(
    patient_profile_id: UUID,
    task_id: UUID,
    payload: TaskUpdate,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)
    task = db.scalar(
        select(CareTask).where(
            CareTask.id == task_id,
            CareTask.patient_profile_id == patient_profile_id,
        )
    )
    if task is None:
        raise HTTPException(404, "Care task not found.")

    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(400, "No fields provided to update.")

    was_completed = task.completed
    for field, value in changes.items():
        if isinstance(value, str):
            value = _clean_text(value)
        setattr(task, field, value)

    if "completed" in changes and task.completed and not was_completed:
        detail = f"{task.target} · Completed" if task.target else "Completed"
        _record_history(
            db,
            patient_profile_id,
            entry_type="task",
            title=task.title,
            detail=detail,
            badge="Completed",
        )

    db.commit()
    db.refresh(task)
    return task


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(
    patient_profile_id: UUID,
    task_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)
    task = db.scalar(
        select(CareTask).where(
            CareTask.id == task_id,
            CareTask.patient_profile_id == patient_profile_id,
        )
    )
    if task is None:
        raise HTTPException(404, "Care task not found.")
    db.delete(task)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/emergency-contacts",
    response_model=EmergencyContactResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_emergency_contact(
    patient_profile_id: UUID,
    payload: EmergencyContactCreate,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)
    name = _clean_text(payload.name)
    phone = _clean_text(payload.phone)
    if not name or not phone:
        raise HTTPException(422, "Contact name and phone number are required.")

    contact = CareEmergencyContact(
        patient_profile_id=patient_profile_id,
        name=name,
        relation=_clean_text(payload.relation) or "Family",
        phone=phone,
    )
    db.add(contact)
    db.commit()
    db.refresh(contact)
    return contact


@router.delete(
    "/emergency-contacts/{contact_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_emergency_contact(
    patient_profile_id: UUID,
    contact_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)
    contact = db.scalar(
        select(CareEmergencyContact).where(
            CareEmergencyContact.id == contact_id,
            CareEmergencyContact.patient_profile_id == patient_profile_id,
        )
    )
    if contact is None:
        raise HTTPException(404, "Emergency contact not found.")
    db.delete(contact)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/safety-settings", response_model=SafetySettingsResponse)
def update_safety_settings(
    patient_profile_id: UUID,
    payload: SafetySettingsUpdate,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(400, "No safety settings provided.")

    settings_row = db.get(CareSafetySettings, patient_profile_id)
    if settings_row is None:
        settings_row = CareSafetySettings(patient_profile_id=patient_profile_id)
        db.add(settings_row)

    for field, value in changes.items():
        if isinstance(value, str):
            value = _clean_text(value)
        setattr(settings_row, field, value)

    db.commit()
    db.refresh(settings_row)
    return SafetySettingsResponse.model_validate(settings_row)


@router.post(
    "/sos-preview",
    response_model=CareHistoryResponse,
    status_code=status.HTTP_201_CREATED,
)
def log_sos_preview(
    patient_profile_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
):
    _require_owned_profile(db, current_user.id, patient_profile_id)
    contact_count = db.scalar(
        select(func.count(CareEmergencyContact.id)).where(
            CareEmergencyContact.patient_profile_id == patient_profile_id
        )
    ) or 0
    entry = _record_history(
        db,
        patient_profile_id,
        entry_type="sos",
        title="SOS alert preview triggered",
        detail=(
            f"{contact_count} contact(s) configured "
            "(preview logged — live SMS/call dispatch is not connected yet)"
        ),
        badge="SOS Preview",
    )
    db.commit()
    db.refresh(entry)
    return entry
