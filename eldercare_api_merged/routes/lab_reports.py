from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from core.config import settings
from core.dependencies import get_current_user
from database import get_db
from models import CareGroup, LabReport, LabResultRecord, PatientProfile
from models.lab_verification_audit import LabVerificationAudit
from models.user import User
from schemas.lab_reports import (
    LabReportDetail,
    LabReportListItem,
    LabReportUpdateRequest,
    LabTestResultResponse,
)
from services.lab_report_storage import delete_lab_report_file
from services.verification_fingerprint import is_verification_current

router = APIRouter(prefix="/lab-reports", tags=["Lab Reports"])


def _owned_report_query(user_id: int):
    return (
        select(LabReport)
        .join(
            PatientProfile,
            LabReport.patient_profile_id == PatientProfile.id,
        )
        .join(
            CareGroup,
            PatientProfile.care_group_id == CareGroup.id,
        )
        .where(CareGroup.owner_user_id == user_id)
    )


def _is_verified_or_fingerprinted(report: LabReport) -> bool:
    if (
        report.source_verified
        or report.date_verified
        or report.patient_identity_verified
        or report.verified_at is not None
        or report.verification_fingerprint is not None
    ):
        return True
    try:
        return bool(is_verification_current(report))
    except (ValueError, OSError, TypeError):
        return False


@router.get("/", response_model=list[LabReportListItem])
def get_lab_reports(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    patient_profile_id: UUID | None = None,
    report_type: str | None = Query(default=None, max_length=30),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    query = _owned_report_query(current_user.id)

    if patient_profile_id:
        query = query.where(
            LabReport.patient_profile_id == patient_profile_id
        )

    if report_type:
        query = query.where(
            LabReport.report_type == report_type.strip().lower()
        )

    reports = db.scalars(
        query.order_by(
            LabReport.report_date.desc().nullslast(),
            LabReport.created_at.desc(),
            LabReport.id.desc(),
        )
        .limit(limit)
        .offset(offset)
    ).all()

    return reports


@router.get("/{lab_report_id}", response_model=LabReportDetail)
def get_lab_report(
    lab_report_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    report = db.scalars(
        _owned_report_query(current_user.id).where(
            LabReport.id == lab_report_id
        )
    ).first()

    if report is None:
        raise HTTPException(
            status_code=404,
            detail="Laboratory report not found.",
        )

    return report


@router.get(
    "/{lab_report_id}/tests",
    response_model=list[LabTestResultResponse],
)
def get_lab_report_tests(
    lab_report_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    report = db.scalars(
        _owned_report_query(current_user.id).where(
            LabReport.id == lab_report_id
        )
    ).first()

    if report is None:
        raise HTTPException(
            status_code=404,
            detail="Laboratory report not found.",
        )

    results = db.scalars(
        select(LabResultRecord)
        .where(LabResultRecord.lab_report_id == lab_report_id)
        .order_by(LabResultRecord.test_name.asc())
    ).all()

    return results


@router.get("/{lab_report_id}/file")
def get_lab_report_file(
    lab_report_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    report = db.scalars(
        _owned_report_query(current_user.id).where(
            LabReport.id == lab_report_id
        )
    ).first()
    if report is None:
        raise HTTPException(status_code=404, detail="Laboratory report not found.")

    root = Path(settings.lab_report_storage_dir).resolve()
    file_path = (root / report.storage_key).resolve()
    if root not in file_path.parents or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Original document file not found.")

    safe_filename = report.original_filename.replace("\r", "").replace("\n", "")
    return FileResponse(
        path=str(file_path),
        media_type=report.mime_type,
        filename=safe_filename,
        # R-12: Prevent shared/browser caches from retaining private lab reports.
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.patch("/{lab_report_id}", response_model=LabReportDetail)
def update_lab_report(
    lab_report_id: UUID,
    payload: LabReportUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    report = db.scalars(
        _owned_report_query(current_user.id)
        .where(LabReport.id == lab_report_id)
        .options(selectinload(LabReport.results))
        .with_for_update(of=LabReport)
    ).first()
    if report is None:
        raise HTTPException(status_code=404, detail="Laboratory report not found.")

    # R-15 conservative policy: reject edits that would invalidate clinical
    # verification or leave stale analysis/chatbot evidence until an approved
    # re-verification workflow exists.
    if _is_verified_or_fingerprinted(report):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Verified laboratory reports cannot be edited directly because "
                "changes invalidate verification and existing analysis."
            ),
        )

    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="No report fields were provided.")

    if "report_name" in changes and changes["report_name"] is not None:
        cleaned = " ".join(changes["report_name"].split())
        if not cleaned:
            raise HTTPException(status_code=422, detail="Report name cannot be empty.")
        changes["report_name"] = cleaned
    if "report_type" in changes and changes["report_type"] is not None:
        changes["report_type"] = changes["report_type"].strip().lower()
    if "laboratory_name" in changes and changes["laboratory_name"] is not None:
        changes["laboratory_name"] = " ".join(changes["laboratory_name"].split()) or None

    for field, value in changes.items():
        setattr(report, field, value)

    try:
        db.commit()
        db.refresh(report)
    except Exception:
        db.rollback()
        raise
    return report


@router.delete("/{lab_report_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_lab_report(
    lab_report_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    report = db.scalars(
        _owned_report_query(current_user.id)
        .where(LabReport.id == lab_report_id)
        .options(selectinload(LabReport.results))
        .with_for_update(of=LabReport)
    ).first()
    if report is None:
        raise HTTPException(status_code=404, detail="Laboratory report not found.")

    has_audit = (
        db.scalar(
            select(LabVerificationAudit.id)
            .where(LabVerificationAudit.lab_report_id == report.id)
            .limit(1)
        )
        is not None
    )
    # R-03 conservative policy: never silently destroy clinical verification
    # status or LabVerificationAudit rows until a retention policy is approved.
    if _is_verified_or_fingerprinted(report) or has_audit:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Cannot delete a verified laboratory report or a report with "
                "verification audit history."
            ),
        )

    storage_key = report.storage_key
    try:
        db.delete(report)
        db.commit()
    except Exception:
        db.rollback()
        raise

    delete_lab_report_file(storage_key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
