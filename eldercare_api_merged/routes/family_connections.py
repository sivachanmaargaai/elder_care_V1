"""Account-to-account sharing. Local caregiver profiles never grant access."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from pathlib import Path
import secrets
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.config import settings
from core.dependencies import get_current_user
from core.phone import normalize_phone_number
from database import get_db
from models import CareGroup, FamilyConnection, LabReport, PatientProfile, User
from services.ai_features import _read_validated_file
from services.lab_report_storage import delete_lab_report_file, save_lab_report_file

router = APIRouter(prefix="/family-connections", tags=["Family connections"])
Db = Annotated[Session, Depends(get_db)]
Current = Annotated[User, Depends(get_current_user)]
Scope = Literal["overview", "history", "documents", "upload", "emergency"]


class Invitation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone: str = Field(max_length=30)
    permissions: set[Scope] = Field(min_length=1)


class Code(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=30)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "decline", "revoke"]
    permissions: set[Scope] = Field(default_factory=set)


def _digest(value):
    return hmac.new(settings.secret_key.encode(), ("family:v1:" + value).encode(),
                    hashlib.sha256).hexdigest()


def _recipient(user):
    if not user.phone_number:
        raise HTTPException(403, "A verified mobile account is required.")
    try:
        return _digest("phone:" + normalize_phone_number(user.phone_number))
    except ValueError:
        raise HTTPException(403, "A verified mobile account is required.") from None


def _status(link):
    if link.status in ("pending", "review"):
        if link.expires_at.replace(tzinfo=timezone.utc) <= datetime.now(timezone.utc):
            return "expired"
    return link.status


def _scopes(value):
    return value.split(",") if value else []


def _view(db, link, user):
    outgoing = link.caregiver_id == user.id
    status = _status(link)
    other_id = link.recipient_id if outgoing else link.caregiver_id
    other = db.get(User, other_id) if other_id else None
    return {
        "id": link.id, "outgoing": outgoing, "status": status,
        "name": other.full_name if other and (not outgoing or status == "approved") else "Older adult",
        "requested": _scopes(link.requested),
        "granted": _scopes(link.granted) if status == "approved" else [],
        "expires_at": link.expires_at if status in ("pending", "review", "expired") else None,
    }


def _get(db, link_id, *, lock=False):
    query = select(FamilyConnection).where(FamilyConnection.id == link_id)
    if lock:
        query = query.with_for_update()
    link = db.scalar(query)
    if link is None:
        raise HTTPException(404, "Connection not found.")
    return link


def _incoming(db, link_id, user):
    link = _get(db, link_id, lock=True)
    if link.recipient_hash != _recipient(user) or link.recipient_id not in (None, user.id):
        raise HTTPException(404, "Invitation not found.")
    return link


def _self_profile(db, user_id):
    return db.scalar(select(PatientProfile).join(CareGroup).where(
        CareGroup.owner_user_id == user_id, PatientProfile.linked_user_id == user_id,
        PatientProfile.relationship_type == "self",
    ))


@router.get("")
def list_connections(user: Current, db: Db):
    rows = db.scalars(select(FamilyConnection).where(or_(
        FamilyConnection.caregiver_id == user.id,
        FamilyConnection.recipient_hash == _recipient(user),
    )).order_by(FamilyConnection.updated_at.desc()))
    return [_view(db, link, user) for link in rows]


@router.post("", status_code=201)
def invite(data: Invitation, user: Current, db: Db):
    try:
        phone = normalize_phone_number(data.phone)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    recipient = _digest("phone:" + phone)
    if recipient == _recipient(user):
        raise HTTPException(422, "Invite a different mobile account.")
    link = db.scalar(select(FamilyConnection).where(
        FamilyConnection.caregiver_id == user.id,
        FamilyConnection.recipient_hash == recipient,
    ).with_for_update())
    if link and _status(link) == "approved":
        raise HTTPException(409, "Already connected. Ask the older adult to manage permissions.")
    if link and _status(link) == "review":
        raise HTTPException(409, "The older adult is reviewing this invitation.")
    if link and _status(link) == "pending":
        if (datetime.now(timezone.utc) - link.updated_at.replace(tzinfo=timezone.utc)).total_seconds() < 60:
            raise HTTPException(429, "Wait one minute before generating another code.")
    if not link:
        link = FamilyConnection(id=uuid4(), caregiver_id=user.id, recipient_hash=recipient)
        db.add(link)
    code = secrets.token_hex(6).upper()
    link.code_hash = _digest(f"code:{link.id}:{code}")
    link.recipient_id = None
    link.patient_id = None
    link.requested = ",".join(sorted(data.permissions))
    link.granted = ""
    link.attempts = 0
    link.status = "pending"
    link.expires_at = datetime.now(timezone.utc) + timedelta(hours=24)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "An invitation already exists. Refresh connections.") from None
    return {"id": link.id, "code": code, "phone": phone, "expires_at": link.expires_at}


@router.post("/{link_id}/verify")
def verify(link_id: UUID, data: Code, user: Current, db: Db):
    link = _incoming(db, link_id, user)
    if _status(link) != "pending" or not link.code_hash:
        raise HTTPException(409, "This invitation is expired or already used.")
    code = data.code.strip().replace("-", "").upper()
    if not hmac.compare_digest(link.code_hash, _digest(f"code:{link.id}:{code}")):
        link.attempts += 1
        if link.attempts >= 5:
            link.expires_at = datetime.now(timezone.utc)
            link.code_hash = None
        db.commit()
        raise HTTPException(400, "Incorrect code. Check the invitation or request a new code.")
    link.recipient_id = user.id
    link.code_hash = None
    link.status = "review"
    db.commit()
    return _view(db, link, user)


@router.post("/{link_id}/decision")
def decide(link_id: UUID, data: Decision, user: Current, db: Db):
    link = _incoming(db, link_id, user)
    status = _status(link)
    if status not in ("review", "approved") or link.recipient_id != user.id:
        raise HTTPException(409, "Verify the invitation code first.")
    if data.action == "approve":
        if not data.permissions or not data.permissions.issubset(_scopes(link.requested)):
            raise HTTPException(422, "Choose at least one requested permission.")
        profile = _self_profile(db, user.id)
        if profile is None:
            raise HTTPException(409, "Add your own profile under Profile before approving access.")
        link.patient_id = profile.id
        link.granted = ",".join(sorted(data.permissions))
        link.status = "approved"
    else:
        if (data.action == "decline") != (status == "review"):
            raise HTTPException(409, "Refresh the current connection status.")
        link.granted = ""
        link.patient_id = None
        link.status = "declined" if status == "review" else "revoked"
    db.commit()
    return _view(db, link, user)


def _shared(db, link_id, user, permission, *, lock=False):
    link = _get(db, link_id, lock=lock)
    if link.caregiver_id != user.id or link.status != "approved" or permission not in _scopes(link.granted):
        raise HTTPException(403, "This permission has not been granted.")
    recipient = db.get(User, link.recipient_id)
    if not recipient or not recipient.is_active or _recipient(recipient) != link.recipient_hash:
        raise HTTPException(403, "This connection is unavailable.")
    profile = _self_profile(db, recipient.id)
    if not profile or profile.id != link.patient_id:
        raise HTTPException(403, "This profile is unavailable.")
    return profile


@router.get("/{link_id}/shared/{permission}")
def shared(link_id: UUID, permission: Scope, user: Current, db: Db):
    profile = _shared(db, link_id, user, permission)
    if permission == "emergency":
        return {"blood_group": profile.blood_group, "allergies": profile.allergies,
                "conditions": profile.medical_conditions, "updated_at": profile.updated_at}
    if permission == "upload":
        raise HTTPException(405, "Use the document upload action.")
    reports = select(LabReport).where(LabReport.patient_profile_id == profile.id).order_by(
        LabReport.report_date.desc().nulls_last(), LabReport.created_at.desc())
    if permission == "overview":
        reports = reports.limit(1)
    items = []
    for report in db.scalars(reports):
        item = {"name": report.report_name, "date": report.report_date,
                "uploaded_at": report.created_at, "source": report.laboratory_name}
        if permission == "documents":
            item.update(id=report.id, mime_type=report.mime_type)
        else:
            item["readings"] = [
                {"name": reading.test_name, "value": reading.value_numeric if reading.value_numeric is not None else reading.value_text,
                 "unit": reading.unit, "date": reading.test_date}
                for reading in report.results
            ]
        items.append(item)
    return {"reports": items}


@router.get("/{link_id}/documents/{report_id}")
def document(link_id: UUID, report_id: UUID, user: Current, db: Db):
    profile = _shared(db, link_id, user, "documents")
    report = db.scalar(select(LabReport).where(
        LabReport.id == report_id, LabReport.patient_profile_id == profile.id))
    if not report:
        raise HTTPException(404, "Document not found.")
    root = Path(settings.lab_report_storage_dir).resolve()
    path = (root / report.storage_key).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(404, "Document unavailable.")
    return FileResponse(path, media_type=report.mime_type,
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.post("/{link_id}/documents", status_code=201)
async def upload(link_id: UUID, file: UploadFile, user: Current, db: Db):
    _shared(db, link_id, user, "upload")
    content, mime, name = await _read_validated_file(file)
    profile = _shared(db, link_id, user, "upload", lock=True)
    key = save_lab_report_file(content, mime)
    try:
        db.add(LabReport(patient_profile_id=profile.id, report_name=name[:200],
                         report_type="unknown", original_filename=name[:255],
                         file_sha256=hashlib.sha256(content).hexdigest(),
                         storage_key=key, mime_type=mime))
        db.commit()
    except IntegrityError:
        db.rollback()
        delete_lab_report_file(key)
        raise HTTPException(409, "This document is already saved.") from None
    except Exception:
        db.rollback()
        delete_lab_report_file(key)
        raise
    return {"message": "Document saved for the older adult to review."}
