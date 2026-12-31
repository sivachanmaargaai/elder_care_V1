"""Persistent sandbox association only. A saved link is not an ABDM session."""
import base64
import hmac
import json
from datetime import datetime, timezone

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from core.config import settings
from models.care_group import CareGroup
from models.patient_profile import PatientProfile


def _key(purpose):
    root = settings.abdm_link_key.get_secret_value()
    if len(root) < 32:
        raise HTTPException(503, "Configure the backend sandbox link key.")
    return hmac.digest(root.encode(), b"abdm:sbx:link:v1:" + purpose, "sha256")


def _cipher():
    return Fernet(base64.urlsafe_b64encode(_key(b"encryption")))


def _fingerprint(address):
    return hmac.digest(_key(b"lookup"), address.strip().lower().encode(), "sha256").hex()


def _owned(db, scope, *, lock=False):
    query = (select(PatientProfile)
             .join(CareGroup, CareGroup.id == PatientProfile.care_group_id)
             .where(PatientProfile.id == scope[1], CareGroup.owner_user_id == scope[0])
             .execution_options(populate_existing=True))
    if lock:
        query = query.with_for_update(of=PatientProfile)
    patient = db.scalar(query)
    if patient is None:
        raise HTTPException(404, "Patient profile not found.")
    return patient


def _address(patient):
    try:
        data = json.loads(_cipher().decrypt(patient.abha_sbx_ciphertext))
        address = data["address"]
        if (data["patient"] != str(patient.id)
                or not hmac.compare_digest(_fingerprint(address), patient.abha_sbx_fingerprint)):
            raise ValueError
        return address
    except (InvalidToken, ValueError, TypeError, KeyError):
        raise HTTPException(503, "Unable to read the saved sandbox link.") from None


def status(db, scope, active):
    patient = _owned(db, scope)
    if patient.abha_sbx_linked_at is None:
        return None
    address = _address(patient)
    local, domain = address.rsplit("@", 1)
    masked = "***" + (local[-4:] if len(local) > 4 else "") + "@" + domain
    return {"stage": "linked", "sandbox_only": True, "address": masked,
            "session_active": bool(active and active.get("address") == address),
            "linked_at": patient.abha_sbx_linked_at.isoformat()}


def save(db, scope, address):
    address = address.strip().lower()
    if not address.endswith("@sbx") or address.count("@") != 1 or len(address) <= 4:
        raise HTTPException(422, "Expected an ABDM sandbox address.")
    try:
        patient = _owned(db, scope, lock=True)
        if patient.abha_sbx_linked_at is not None:
            if _address(patient) != address:
                raise HTTPException(409, "This parent already has a different sandbox link.")
        else:
            patient.abha_sbx_fingerprint = _fingerprint(address)
            patient.abha_sbx_ciphertext = _cipher().encrypt(json.dumps({
                "patient": str(patient.id), "address": address,
            }).encode())
            patient.abha_sbx_linked_at = datetime.now(timezone.utc)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This sandbox address is already linked.") from None
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "Could not save the sandbox link.") from None
    except HTTPException:
        db.rollback()
        raise


def unlink(db, scope):
    try:
        patient = _owned(db, scope, lock=True)
        patient.abha_sbx_ciphertext = None
        patient.abha_sbx_fingerprint = None
        patient.abha_sbx_linked_at = None
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "Could not unlink this sandbox address.") from None
    except HTTPException:
        db.rollback()
        raise
