from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from core.dependencies import get_current_user
from database import get_db
from models.auth_session import AuthSession
from models.user import User
from routes.patient_profiles import _owned_profile_query
from schemas.abha_p1 import P1Complete, P1Start, P1Verify
from services import abdm_gateway, abdm_p1, abha_p1

router = APIRouter(prefix="/auth/patient-profiles", tags=["ABHA P1"])
CurrentUser = Annotated[User, Depends(get_current_user)]
Db = Annotated[Session, Depends(get_db)]


def _sandbox_scope(db, request, scope):
    session = db.get(AuthSession, request.state.auth_session_id)
    if session is None or session.revoked_at is not None or session.user_id != scope[0]:
        raise HTTPException(401, "Session is no longer valid.")
    return (*scope, session.family_id)


def _scope(db, user, patient_id):
    profile = db.scalar(_owned_profile_query(user.id, patient_id))
    if profile is None:
        raise HTTPException(404, "Patient profile not found.")
    return (user.id, patient_id), profile


@router.get("/{patient_id}/abha/p1")
def p1_status(request: Request, patient_id: UUID, user: CurrentUser, db: Db):
    scope, profile = _scope(db, user, patient_id)
    if abdm_gateway.enabled():
        return {"sandbox_available": True, "sandbox": abdm_p1.handle(_sandbox_scope(db, request, scope), "status", db=db)}
    return {**abha_p1.status(scope), "abha_verified": profile.abha_verified}


@router.post("/{patient_id}/abha/p1/sandbox/{action}")
def p1_sandbox(request: Request, patient_id: UUID, action: str, payload: dict, user: CurrentUser, db: Db):
    scope, _ = _scope(db, user, patient_id)
    if action not in ("start", "verify", "suggest", "complete", "unlink"):
        raise HTTPException(404, "Unknown operation.")
    return abdm_p1.handle(_sandbox_scope(db, request, scope), action, payload, db=db)


@router.post("/{patient_id}/abha/p1/start")
def p1_start(patient_id: UUID, payload: P1Start, user: CurrentUser, db: Db):
    scope, _ = _scope(db, user, patient_id)
    return abha_p1.start(scope, payload.journey, payload.method)


@router.post("/{patient_id}/abha/p1/verify")
def p1_verify(patient_id: UUID, payload: P1Verify, user: CurrentUser, db: Db):
    scope, _ = _scope(db, user, patient_id)
    return abha_p1.verify(scope, payload.challenge_id, payload.otp)


@router.post("/{patient_id}/abha/p1/complete")
def p1_complete(patient_id: UUID, payload: P1Complete, user: CurrentUser, db: Db):
    scope, _ = _scope(db, user, patient_id)
    return abha_p1.complete(scope, payload.challenge_id, payload.address)


@router.delete("/{patient_id}/abha/p1", status_code=204)
def p1_reset(request: Request, patient_id: UUID, user: CurrentUser, db: Db):
    scope, _ = _scope(db, user, patient_id)
    if abdm_gateway.enabled():
        abdm_p1.handle(_sandbox_scope(db, request, scope), "reset", db=db)
    else:
        abha_p1.reset(scope)
    return Response(status_code=204)
