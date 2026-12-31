"""Owner-scoped chatbot conversations, single-call generation, checks, and persistence."""

import asyncio
import logging
import os
import re
import time
from dataclasses import replace
from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import UUID

from fastapi import HTTPException
from openai import APIError, AsyncOpenAI
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from core.config import settings
from models import CareGroup, PatientProfile
from models.chatbot import ChatConversation, ChatMessage
from schemas.chatbot import (
    AnswerKind, ChatEvidence, ChatMessageRequest, ChatMessageResponse,
    ChatTurnResponse, ConversationCreate, ConversationResponse,
)
from schemas.report_chat import LLMReportChatOutput
from services import chatbot_context
from services.chatbot_lock import conversation_turn_lock
from services.chatbot_context import (
    MAX_HISTORY_MESSAGES, bounded_history, json_text, validate_report_readiness,
)
from services.hybrid_input import LIPID_PARAMETERS
from services.model_request import parse_with_retry
from services.report_chat import _compose_tasks, build_report_chat_context, reported_values_answer
from services.report_chat_charts import _extract_lookback_days
from services.report_chat_prompts.builder import build_chatbot_system_prompt
from services.report_chat_prompts.output_contract import OUT_OF_SCOPE_REPLY
from services.report_chat_safety import (
    CHANGE_ADVICE,
    detect_current_emergency,
    detect_social_reply,
    is_medication_decision,
    medical_boundary_reply,
)
from services.report_chat_suggestions import _has_identity_conflict, _mention_params, _reply_asks_clarification
from services.report_chat_validation import validate_report_chat_output
from services.report_comparison import apply_scope, boundary, change, model_context, number as cmp_number
from services.report_intent_router import (
    GENERAL,
    SINGLE,
    report_inventory,
    requested_tasks,
    resolve_report_intent,
)
from services.report_readings import (
    _TERMS as READING_TERMS,
    _unit as reading_unit,
    format_readings,
    measurement_value,
    reference_text,
    status as reading_status,
)


logger = logging.getLogger("uvicorn.error")


def _owned_conversations(user_id: int):
    return (
        select(ChatConversation)
        .join(PatientProfile, ChatConversation.patient_profile_id == PatientProfile.id)
        .join(CareGroup, PatientProfile.care_group_id == CareGroup.id)
        .where(ChatConversation.user_id == user_id, CareGroup.owner_user_id == user_id)
    )


def _get_conversation(db: Session, user_id: int, conversation_id: UUID, *, lock=False):
    query = _owned_conversations(user_id).where(ChatConversation.id == conversation_id)
    if lock:
        query = query.with_for_update(of=ChatConversation).execution_options(populate_existing=True)
    conversation = db.scalar(query)
    if conversation is None:
        raise HTTPException(404, "Chat conversation not found.")
    return conversation


def create_conversation(db: Session, user_id: int, request: ConversationCreate):
    patient = db.scalar(
        select(PatientProfile.id)
        .join(CareGroup, PatientProfile.care_group_id == CareGroup.id)
        .where(PatientProfile.id == request.patient_profile_id, CareGroup.owner_user_id == user_id)
    )
    if patient is None:
        raise HTTPException(404, "Patient profile not found.")
    conversation = ChatConversation(user_id=user_id, **request.model_dump())
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    return ConversationResponse.model_validate(conversation)


def list_conversations(db: Session, user_id: int, patient_profile_id, limit: int, offset: int):
    query = _owned_conversations(user_id)
    if patient_profile_id is not None:
        query = query.where(ChatConversation.patient_profile_id == patient_profile_id)
    conversations = db.scalars(
        query.order_by(ChatConversation.updated_at.desc(), ChatConversation.id)
        .offset(offset).limit(limit)
    ).all()
    return [ConversationResponse.model_validate(item) for item in conversations]


def list_messages(db: Session, user_id: int, conversation_id: UUID, limit: int, offset: int):
    _get_conversation(db, user_id, conversation_id)
    messages = db.scalars(
        select(ChatMessage).where(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.sequence).offset(offset).limit(limit)
    ).all()
    return [ChatMessageResponse.model_validate(item) for item in messages]


def delete_conversation(db: Session, user_id: int, conversation_id: UUID):
    conversation = _get_conversation(db, user_id, conversation_id, lock=True)
    db.delete(conversation)
    db.commit()


def _prepare_conversation(db: Session, user_id: int, request: ChatMessageRequest):
    """Verify conversation & patient ownership and load bounded saved history."""
    try:
        conversation = _get_conversation(db, user_id, request.conversation_id)
        if conversation.patient_profile_id != request.patient_profile_id:
            raise HTTPException(404, "Chat conversation not found for this patient.")
        patient_row = db.execute(
            select(PatientProfile.relationship_type, PatientProfile.linked_user_id)
            .join(CareGroup, PatientProfile.care_group_id == CareGroup.id)
            .where(
                PatientProfile.id == request.patient_profile_id,
                CareGroup.owner_user_id == user_id,
            )
        ).first()
        raw_rel = patient_row[0] if patient_row is not None else None
        rel = raw_rel.strip().lower() if isinstance(raw_rel, str) and raw_rel.strip() else None
        linked_uid = patient_row[1] if patient_row is not None else None
        profile_context = {
            "relationship": rel,
            "is_linked_to_current_user": bool(linked_uid is not None and linked_uid == user_id),
        }
        poc = conversation.poc
        turn_count = conversation.turn_count
        messages = db.scalars(
            select(ChatMessage).where(ChatMessage.conversation_id == conversation.id)
            .order_by(ChatMessage.sequence.desc()).limit(MAX_HISTORY_MESSAGES)
        ).all()
        history = bounded_history(reversed(messages))
        return poc, turn_count, history, profile_context
    finally:
        # Release the read transaction and connection before waiting on the model.
        db.rollback()


_SIMPLE_BOUND_RE = re.compile(r"^(?:<=|>=|<|>)\s*\d+(?:\.\d+)?\s*(?:mg/dl|mmol/l|g/dl|ratio)?\s*\*?\s*$", re.IGNORECASE)


def _attach_structured_lab_ranges(context: dict, report: dict) -> None:
    """Copy structured laboratory_reference_ranges from engine output and normalize messy prefixes."""
    by_key: dict[tuple[str, str, str], list[dict]] = {}
    for param in report.get("parameter_analysis") or []:
        pid = param.get("parameter")
        if not pid:
            continue
        for row in param.get("historical_readings") or []:
            ranges = row.get("laboratory_reference_ranges")
            if row.get("date") and isinstance(ranges, list) and ranges:
                key = (pid, str(row["date"]), str(row.get("value")))
                by_key[key] = ranges
    for param in context.get("parameters") or []:
        pid = param.get("parameter")
        for row in param.get("all_readings") or []:
            val = row.get("value")
            if val is None:
                continue
            ranges = by_key.get((pid, str(row.get("date")), str(val)))
            if ranges is None:
                try:
                    ranges = by_key.get((pid, str(row.get("date")), str(float(val))))
                except (TypeError, ValueError):
                    ranges = None
            if ranges:
                row["laboratory_reference_ranges"] = ranges
                if (
                    row.get("laboratory_reference_status") == "reported_range_available"
                    and isinstance(ranges[0], dict)
                ):
                    raw_text = row.get("laboratory_reference_range")
                    if not (isinstance(raw_text, str) and _SIMPLE_BOUND_RE.fullmatch(raw_text.strip())):
                        band = ranges[0]
                        comp = band.get("comparator")
                        limit = (
                            band.get("high") if comp in ("<", "<=")
                            else band.get("low") if comp in (">", ">=")
                            else None
                        )
                        if comp in ("<", "<=", ">", ">=") and limit is not None:
                            row.setdefault("laboratory_reference_range_raw", raw_text)
                            row["laboratory_reference_range"] = f"{comp} {measurement_value(limit)}"


def _structured_reference_text(row: dict) -> str | None:
    """Format the engine's structured comparator/low/high when raw text cannot be parsed."""
    ranges = row.get("laboratory_reference_ranges") or []
    if not ranges or not isinstance(ranges[0], dict):
        return None
    band = ranges[0]
    comp = band.get("comparator")
    low, high = band.get("low"), band.get("high")
    if comp == "<" and high is not None:
        return f"should be below {measurement_value(high)}"
    if comp == "<=" and high is not None:
        return f"should be {measurement_value(high)} or below"
    if comp == ">" and low is not None:
        return f"should be above {measurement_value(low)}"
    if comp == ">=" and low is not None:
        return f"should be at least {measurement_value(low)}"
    if comp == "between" and low is not None and high is not None:
        return f"normal range is {measurement_value(low)}–{measurement_value(high)}"
    return None


def _chatbot_reference_text(row: dict, unit: str) -> str:
    """Use shared reference_text, falling back to structured engine comparator/limit."""
    txt = reference_text(row, unit)
    if txt != "normal range unavailable":
        return txt
    if row.get("laboratory_reference_status") == "reported_range_available":
        structured = _structured_reference_text(row)
        if structured:
            return structured
    return txt


def _load_chat_context(
    db: Session,
    user_id: int,
    patient_profile_id: UUID,
    *,
    poc: bool,
    profile_context: dict,
    selected_day: date | None = None,
) -> dict:
    try:
        kwargs = {
            "db": db,
            "current_user_id": user_id,
            "patient_profile_id": patient_profile_id,
            "poc": poc,
        }
        if selected_day is not None:
            kwargs["start_date"] = selected_day
            kwargs["end_date"] = selected_day
        report = chatbot_context.run_patient_hybrid_analysis(**kwargs)
        validate_report_readiness(report, poc=poc)
        ctx = build_report_chat_context(report, profile_context=profile_context)
        _attach_structured_lab_ranges(ctx, report)
        return ctx
    finally:
        db.rollback()


_PREVIOUS_ITEM_REF_RE = re.compile(r"\b(?:one|it|that|this|previous|earlier|prior)\b", re.IGNORECASE)
_EXPLICIT_REPORT_NOUN_RE = re.compile(r"\breports?\b", re.IGNORECASE)
_LATEST_TWO_CUE_RE = re.compile(
    r"\b(?:since|from|compared?\s+(?:to|with)|vs\.?)\s+"
    r"(?:(?:my|his|her|the|our)\s+)?(?:last|previous|prior)\s+report\b"
    r"|\b(?:last|previous|prior)\s+report\b",
    re.IGNORECASE,
)
_FULL_HISTORY_CUE_RE = re.compile(
    r"\b(?:all|every|history|historical|full|across\s+all|over\s+time|trend|trends|"
    r"average|median|minimum|maximum|highest|lowest)\b",
    re.IGNORECASE,
)
_BROAD_TREND_CUE_RE = re.compile(
    r"\b(?:getting\s+(?:better|worse)|improv(?:e|ed|ing)|worsen(?:ed|ing)?|"
    r"overall\s+(?:trend|change|picture|progress)|"
    r"how\s+(?:is|has)\s+(?:my|his|her|the)\s+cholesterol\s+(?:doing|going|changed))\b",
    re.IGNORECASE,
)
_EXPLICIT_MONTH_RE = re.compile(
    r"\b(?:january|february|march|april|may|june|july|august|september|october|november|december|"
    r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\b"
    r"|\d{4}-\d{2}-\d{2}",
    re.IGNORECASE,
)
_TARGET_RANGE_Q_RE = re.compile(
    r"\b(?:what\s+should\s+(?:it|they|this|that)\s+be"
    r"|what\s+is\s+(?:the\s+)?(?:normal|target|ideal|desirable|healthy)\s+(?:range|level|value)"
    r"|normal\s+range)\b",
    re.IGNORECASE,
)
_HIGH_ONLY_Q_RE = re.compile(
    r"\b(?:which|what)\s+(?:results?|readings?|values?|tests?|parameters?)\s+"
    r"(?:are|is|were|was)\s+(?:still\s+)?(?:high|above(?:\s+the)?\s+(?:range|normal|limit)|elevated|borderline\s+high)\b",
    re.IGNORECASE,
)
_CHANGE_SINCE_RE = re.compile(
    r"\b(?:how\s+much|change[ds]?|come\s+down|gone\s+down|went\s+down|gone\s+up|went\s+up|"
    r"drop(?:ped)?|fell|risen|rose|increas(?:ed|e)|decreas(?:ed|e)|improv(?:ed|e)|compar(?:e|ed))\b"
    r".{0,40}\bsince\b"
    r"|\bsince\s+(?:january|february|march|april|may|june|july|august|september|october|november|december|"
    r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|\d{4}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)
_EMOTIONAL_SERIOUS_RE = re.compile(
    r"\b(?:scared|afraid|worried|anxious|terrified|frightened|freaking\s+out|panic(?:king)?)\b"
    r".{0,40}\b(?:serious|bad|dangerous|okay|ok|worry|worried)?\b"
    r"|\bis\s+(?:this|it|that)\s+(?:serious|dangerous|very\s+bad)\b",
    re.IGNORECASE,
)
_BOILERPLATE_COMPARE_INTRO_RE = re.compile(
    r"\b(?:are|is)\s+(?:shown|listed|displayed|compared)\s+(?:here|below)\b",
    re.IGNORECASE,
)
_PLAIN_GLOSS = {
    "ldl_cholesterol": "LDL is often called bad cholesterol, as too much can build up in blood vessels. Please discuss this with your doctor.",
    "hdl_cholesterol": "HDL is often called good cholesterol, as it helps carry extra cholesterol away. Please discuss this with your doctor.",
    "non_hdl_cholesterol": "Non-HDL is all the other cholesterol besides HDL, including kinds that can build up in blood vessels. Please discuss this with your doctor.",
    "total_cholesterol": "Total cholesterol counts all cholesterol in your blood together. Please discuss this with your doctor.",
    "triglycerides": "Triglycerides are a type of fat found in the blood. Please discuss this with your doctor.",
}


def _carry_prior_parameter(message: str, route, context: dict, history_objs: list[SimpleNamespace]):
    """Keep the single parameter from the prior user turn for follow-ups like 'the previous one' or 'what should it be?'."""
    if route.parameters:
        return route
    if route.scope == "previous_report":
        if not _PREVIOUS_ITEM_REF_RE.search(message) or _EXPLICIT_REPORT_NOUN_RE.search(message):
            return route
    elif _TARGET_RANGE_Q_RE.search(message) and not _EXPLICIT_REPORT_NOUN_RE.search(message):
        pass
    else:
        return route
    available_ids = {p["parameter"] for p in (context.get("parameters") or []) if p.get("parameter")}
    for turn in reversed(history_objs):
        if turn.role != "user":
            continue
        if _has_identity_conflict(turn.content, context, require_confirmed=True):
            break
        found = _mention_params(turn.content, available_ids)
        if len(found) == 1:
            return replace(route, parameters=(found[0],), used_history=True)
    return route


def _refine_comparison_scope(message: str, route, context: dict | None = None):
    """Route broad progress, 'since <month>', target-range, worry, and latest-two questions cleanly."""
    latest_day = ((context or {}).get("latest_report_status") or {}).get("date")
    if (
        _TARGET_RANGE_Q_RE.search(message)
        and not _EXPLICIT_MONTH_RE.search(message)
        and route.scope in {"specific_report", "previous_report"}
    ):
        return replace(route, scope="latest_report", dates=(), months=(), used_history=False)
    if (
        _EMOTIONAL_SERIOUS_RE.search(message)
        and not _mention_params(message, set(LIPID_PARAMETERS))
    ):
        return replace(
            route,
            scope="latest_report",
            parameters=(),
            dates=(),
            months=(),
            used_history=False,
            modules=frozenset({SINGLE}),
        )
    if (
        route.scope == "specific_report"
        and len(route.dates) == 1
        and _CHANGE_SINCE_RE.search(message)
        and latest_day
        and route.dates[0] < latest_day
    ):
        return replace(
            route,
            intent="comparison",
            scope="selected_reports",
            dates=(route.dates[0], latest_day),
            modules=route.modules | {"multiple_report"},
        )
    if "multiple_report" not in route.modules:
        return route
    if (
        _BROAD_TREND_CUE_RE.search(message)
        and not _LATEST_TWO_CUE_RE.search(message)
        and not _EXPLICIT_MONTH_RE.search(message)
    ):
        return replace(
            route,
            scope="all_reports",
            dates=(),
            months=(),
            period="",
            used_history=False,
        )
    if route.scope != "all_reports":
        return route
    if route.dates or route.period:
        return route
    if _LATEST_TWO_CUE_RE.search(message) and not _FULL_HISTORY_CUE_RE.search(message):
        return replace(route, scope="latest_two_reports")
    return route


_TRAILING_RANGE_UNIT_RE = re.compile(r"\s*(?:mg/dl|mmol/l|g/dl|ratio)\s*$", re.IGNORECASE)


def _cutoff_difference(row: dict, cfg_range: str | None) -> dict | None:
    """Calculate distance from the single verified reference cutoff in code."""
    if row.get("laboratory_reference_status") == "reported_range_available":
        result = boundary(row)
        if result is not None:
            return {**result, "source": "laboratory_reference_range"}
        # Fallback to structured comparator/limit from engine output when raw text is messy.
        ranges = row.get("laboratory_reference_ranges") or []
        if ranges and isinstance(ranges[0], dict):
            band = ranges[0]
            comp = band.get("comparator")
            limit = band.get("high") if comp in ("<", "<=") else band.get("low") if comp in (">", ">=") else None
            if comp in ("<", "<=", ">", ">=") and limit is not None:
                fallback = boundary({
                    "laboratory_reference_status": "reported_range_available",
                    "laboratory_reference_range": f"{comp}{limit}",
                    "value": row.get("value"),
                })
                if fallback is not None:
                    return {**fallback, "source": "laboratory_reference_range"}
        return None
    if not cfg_range:
        return None
    stripped = _TRAILING_RANGE_UNIT_RE.sub("", str(cfg_range)).strip()
    result = boundary({
        "laboratory_reference_status": "reported_range_available",
        "laboratory_reference_range": stripped,
        "value": row.get("value"),
    })
    if result is not None:
        return {**result, "source": "app_reference_range"}
    return None


def _reading_change(earlier: dict, later: dict, *, param: dict, full_context: dict) -> dict | None:
    """Calculate exact change between two compatible readings using shared logic."""
    if full_context.get("descriptive_allowed") is False:
        return None
    if (full_context.get("latest_report_status") or {}).get("chronology_uncertain"):
        return None
    d_old, d_new = earlier.get("date"), later.get("date")
    if not d_old or not d_new or d_old >= d_new:
        return None
    if cmp_number(earlier.get("value")) is None or cmp_number(later.get("value")) is None:
        return None
    expected_unit = "Ratio" if param.get("is_dimensionless_ratio") else (param.get("unit") or later.get("unit"))
    if not expected_unit or earlier.get("unit") != expected_unit or later.get("unit") != expected_unit:
        return None
    return change(earlier, later)


def _build_latest_reading_summary(row: dict, param: dict, cfg_range: str | None) -> dict:
    """Compact verified summary of the latest reading for previous-report follow-ups."""
    summary = {
        k: row[k]
        for k in (
            "date", "date_basis", "report_label", "value", "unit",
            "classification", "reported_status", "laboratory_reference_status",
        )
        if k in row
    }
    if row.get("laboratory_reference_status") == "reported_range_available":
        if row.get("laboratory_reference_range") is not None:
            summary["laboratory_reference_range"] = row["laboratory_reference_range"]
        summary["label_range_source"] = "laboratory_reference_range"
    else:
        summary["label_range_source"] = "app_reference_range"
        if cfg_range:
            summary["app_reference_range"] = cfg_range
    cutoff = _cutoff_difference(row, cfg_range)
    if cutoff is not None:
        summary["cutoff_difference"] = cutoff
    return summary


def _attach_previous_comparison(
    scoped: dict,
    full_context: dict,
    prev_day: str,
    wanted_params: tuple[str, ...] | list[str],
) -> None:
    """Attach full-history latest_reading and change_to_latest onto a previous-report reload."""
    latest_status = full_context.get("latest_report_status") or {}
    latest_day = latest_status.get("date")
    latest_label = latest_status.get("report_label")
    if not latest_day or latest_status.get("chronology_uncertain") or prev_day >= latest_day:
        return
    full_by_id = {
        p["parameter"]: p for p in (full_context.get("parameters") or []) if p.get("parameter")
    }
    wanted = set(wanted_params) if wanted_params else set(full_by_id)
    for param in scoped.get("parameters") or []:
        pid = param.get("parameter")
        if not pid or pid not in wanted or pid not in full_by_id:
            continue
        full_param = full_by_id[pid]
        prev_rows = [r for r in (param.get("all_readings") or []) if r.get("date") == prev_day]
        latest_rows = [
            r for r in (full_param.get("all_readings") or [])
            if r.get("date") == latest_day and (not latest_label or r.get("report_label") == latest_label)
        ]
        if len(prev_rows) != 1 or len(latest_rows) != 1:
            continue
        prev_row, latest_row = prev_rows[0], latest_rows[0]
        cfg_range = full_param.get("configured_desirable_range") or param.get("configured_desirable_range")
        param["latest_reading"] = _build_latest_reading_summary(latest_row, full_param, cfg_range)
        delta = _reading_change(prev_row, latest_row, param=full_param, full_context=full_context)
        if delta is not None:
            param["change_to_latest"] = delta


def _sanitize_ranges_for_model(projected: dict, full_context: dict) -> dict:
    """Never expose an unusable lab range to the model; state one verified source per row."""
    full_by_id = {
        p["parameter"]: p for p in (full_context.get("parameters") or []) if p.get("parameter")
    }
    is_latest_scope = projected.get("requested_scope") == "latest_report"
    params = projected.get("parameters")
    if not isinstance(params, list):
        return projected
    cleaned_params = []
    for p in params:
        pid = p.get("parameter")
        full_param = full_by_id.get(pid) or {}
        cfg_range = p.get("configured_desirable_range") or full_param.get("configured_desirable_range")
        rows = p.get("all_readings")
        if not isinstance(rows, list):
            cleaned_params.append(p)
            continue
        cleaned_rows = []
        for row in rows:
            item = dict(row)
            if item.get("laboratory_reference_status") == "reported_range_available":
                item["label_range_source"] = "laboratory_reference_range"
            else:
                item.pop("laboratory_reference_range", None)
                item["label_range_source"] = "app_reference_range"
                if cfg_range:
                    item["app_reference_range"] = cfg_range
            cutoff = _cutoff_difference(item, cfg_range)
            if cutoff is not None:
                item["cutoff_difference"] = cutoff
            cleaned_rows.append(item)
        updated = {**p, "all_readings": cleaned_rows}
        if is_latest_scope and len(cleaned_rows) == 1 and full_param:
            latest_row = cleaned_rows[0]
            latest_date = latest_row.get("date")
            earlier_rows = sorted(
                (r for r in (full_param.get("all_readings") or []) if r.get("date") and latest_date and r["date"] < latest_date),
                key=lambda r: r["date"],
            )
            if earlier_rows:
                delta = _reading_change(
                    earlier_rows[-1], latest_row, param=full_param, full_context=full_context,
                )
                if delta is not None:
                    updated["change_from_previous"] = delta
        cleaned_params.append(updated)
    return {**projected, "parameters": cleaned_params}


def _project_context_for_model(context: dict, route) -> dict:
    """Send only the report fields and observations the routed question needs."""
    if route.scope == "general_knowledge":
        wanted = set(route.parameters)
        params = [
            {
                key: p[key]
                for key in ("parameter", "display_name", "plain_description", "is_dimensionless_ratio")
                if key in p
            }
            for p in context.get("parameters", [])
            if not wanted or p.get("parameter") in wanted
        ]
        return {
            "is_synthetic": context.get("is_synthetic", False),
            "profile_context": context.get("profile_context"),
            "requested_scope": route.scope,
            "requested_parameters": list(route.parameters),
            "parameters": params,
        }
    if route.scope in {"specific_report", "previous_report"} and route.parameters:
        wanted = set(route.parameters)
        params = []
        for p in context.get("parameters", []):
            if p.get("parameter") not in wanted:
                continue
            item = {
                k: v for k, v in p.items()
                if k in (
                    "parameter", "display_name", "plain_description", "unit",
                    "is_dimensionless_ratio", "higher_is_better",
                    "configured_desirable_range", "all_readings",
                    "latest_reading", "change_to_latest", "change_from_previous",
                )
            }
            params.append(item)
        latest = context.get("latest_report_status") or {}
        projected = {
            "is_synthetic": context.get("is_synthetic", False),
            "profile_context": context.get("profile_context"),
            "available_report_count": context.get("available_report_count"),
            "latest_report_status": {
                k: v for k, v in latest.items()
                if k in ("date", "chronology_uncertain", "report_label", "missing_parameters")
            },
            "requested_scope": route.scope,
            "requested_parameters": list(route.parameters),
            "scope_guidance": context.get("scope_guidance"),
            "parameters": params,
        }
        return _sanitize_ranges_for_model(projected, context)
    return _sanitize_ranges_for_model(model_context(context), context)


_PHANTOM_BELOW_RE = re.compile(
    r"\b(?:reading|result|value|list|summary|table|comparison)s?\b.{0,40}"
    r"\b(?:shown\s+below|listed\s+below|displayed\s+below|provided\s+below|"
    r"shown\s+here|listed\s+here|below(?=[.!]?$))\b(?!\s*\d)"
    r"|\b(?:chart|graph)\b.{0,30}\b(?:below|shows?|attached|included)\b"
    r"|\b(?:here\s+is|see)\s+(?:the|a)\s+(?:chart|graph)\b",
    re.IGNORECASE,
)
_TECHNICAL_PHRASE_RE = re.compile(
    r"\bmissing\s+(?:its\s+|a\s+|the\s+)?units?\b"
    r"|\bunits?\s+(?:is|are|was|were)\s+(?:missing|unknown|unavailable|incompatible|mismatched)\b"
    r"|\b(?:unknown|incompatible|mismatched)\s+units?\b"
    r"|\bunit\s+(?:does|did)\s+not\s+match\b"
    r"|\bdifferent\s+unit\b"
    r"|\bdid\s+not\s+include\s+a\s+unit\b"
    r"|\bapp(?:'s|\u2019s)?\s+(?:reference|desirable|general)\b"
    r"|\blab(?:oratory)?(?:'s|\u2019s)?\s+range\s+(?:could\s+not\s+be\s+used|was\s+not\s+used|is\s+missing|is\s+unavailable|missing|unavailable|used\s+a\s+different)\b"
    r"|\b(?:unit_unknown|unit_incompatible|app_reference_range|reported_range_available|laboratory_reference_status|label_range_source|configured_desirable_range|configured_reference_range|cutoff_difference)\b"
    r"|\binternal\s+checks?\b",
    re.IGNORECASE,
)
_SHORT_GUIDE_NAMES = {
    "total_cholesterol": "Total Cholesterol",
    "ldl_cholesterol": "LDL",
    "hdl_cholesterol": "HDL",
    "triglycerides": "Triglycerides",
    "non_hdl_cholesterol": "Non-HDL",
    "total_cholesterol_hdl_ratio": "TC/HDL Ratio",
    "ldl_hdl_ratio": "LDL/HDL Ratio",
}


def _join_plain_list(items: list[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return f"{', '.join(items[:-1])}, and {items[-1]}"


def _range_note_summary(context: dict) -> tuple[str, ...]:
    """Internal non-PHI summary of parameters using general guide ranges (for logs only)."""
    notes: list[str] = []
    latest_day = (context.get("latest_report_status") or {}).get("date")
    for p in context.get("parameters") or []:
        pid = p.get("parameter")
        if not pid:
            continue
        for r in p.get("all_readings") or []:
            if latest_day and r.get("date") != latest_day:
                continue
            status = r.get("laboratory_reference_status")
            if status and status != "reported_range_available":
                notes.append(f"{pid}:{status}")
                break
    return tuple(notes)
_MED_DATA_CUE_RE = re.compile(
    r"\b(?:came\s+down|went\s+up|went\s+down|fell|rose|increased?|decreased?|dropped?|"
    r"higher|lower|changed?|improved?|worsened?|compare|latest|previous|"
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|cholesterol)\b"
    r"|\d{4}-\d{2}-\d{2}",
    re.IGNORECASE,
)


def _profile_owner_phrase(context: dict) -> tuple[str, str]:
    """Return (Title possessive, lower possessive) from profile_context, never hardcoded."""
    profile = context.get("profile_context") or {}
    rel = (profile.get("relationship") or "").strip().lower()
    if rel == "self" or profile.get("is_linked_to_current_user") is True:
        return "Your", "your"
    if rel == "father":
        return "Your father's", "your father's"
    if rel == "mother":
        return "Your mother's", "your mother's"
    if rel:
        return f"Your {rel}'s", f"your {rel}'s"
    return "The selected report's", "the selected report's"


_SYNTHETIC_CUE_RE = re.compile(r"\bsynthetic\b|\bsoftware[- ]test\b", re.IGNORECASE)
_HEART_ATTACK_PREDICTION_RE = re.compile(
    r"\b(?:will|would|am|could|can)\s+(?:i|he|she|we|they|my\s+(?:father|mother|dad|mom|husband|wife|spouse|parent))\s+"
    r"(?:going\s+to\s+)?(?:get|have|suffer)\s+(?:a\s+)?heart\s+attack\b"
    r"|\bchances?\s+of\s+(?:a\s+)?heart\s+attack\b",
    re.IGNORECASE,
)
_HEART_ATTACK_REPLY = (
    "Cholesterol results alone cannot predict whether someone will have a heart attack. "
    "A doctor can check overall risk using medical history, blood pressure, lifestyle, and other factors."
)
_DISTANCE_QUESTION_RE = re.compile(
    r"\b(?:how\s+far|how\s+much\s+(?:above|below|over|under|higher|lower)|distance)\b"
    r".{0,40}\b(?:limit|cutoff|cut-off|range|normal|target|threshold)\b"
    r"|\bfrom\s+the\s+(?:limit|cutoff|cut-off|range)\b",
    re.IGNORECASE,
)
_RANGE_IS_SHOULD_BE_RE = re.compile(
    r"\b((?:lab(?:'s|\u2019s)?|its|the|reported)\s+range\s+is)\s+should\s+be\s+",
    re.IGNORECASE,
)
_DOUBLE_HIGH_BORDERLINE_RE = re.compile(
    r"\bhigh\s*\(\s*borderline\s+high\s*\)",
    re.IGNORECASE,
)
_GENERIC_COMPARE_INTRO_RE = re.compile(
    r"^here\s+(?:is|are)\s+(?:how|what)\b",
    re.IGNORECASE,
)


def _clean_chatbot_reply(text: str) -> str:
    """Fix minor model phrasing glitches without altering facts."""
    cleaned = _RANGE_IS_SHOULD_BE_RE.sub(r"\1 ", text)
    cleaned = _DOUBLE_HIGH_BORDERLINE_RE.sub("borderline high", cleaned)
    return cleaned


def _profile_guidance(context: dict) -> str | None:
    profile = context.get("profile_context") or {}
    rel = (profile.get("relationship") or "").strip().lower()
    if not rel or rel == "self" or profile.get("is_linked_to_current_user") is True:
        return None
    poss = f"your {rel}'s"
    return (
        f"Selected profile relationship is '{rel}'. When the user says 'my' or 'I', "
        f"answer directly from this profile using '{poss}' (never as the logged-in user's own result). "
        f"Do NOT ask 'is this for you or your {rel}?' unless the user clearly contrasts their own separate report."
    )


def _preserve_original_report_label(scoped: dict, original_context: dict, day: str) -> str | None:
    """Restore the full-history report_label on a single-day reload so Document N stays consistent."""
    original_label = None
    for bucket in original_context.get("reports_by_date") or []:
        if bucket.get("date") == day:
            labels = sorted({r.get("report_label") for r in (bucket.get("readings") or []) if r.get("report_label")})
            if len(labels) == 1:
                original_label = labels[0]
            break
    if not original_label:
        return None
    latest = scoped.get("latest_report_status")
    if isinstance(latest, dict):
        latest["report_label"] = original_label
    for param in scoped.get("parameters") or []:
        for row in param.get("all_readings") or []:
            if row.get("date") == day:
                row["report_label"] = original_label
    for bucket in scoped.get("reports_by_date") or []:
        if bucket.get("date") == day:
            for row in bucket.get("readings") or []:
                row["report_label"] = original_label
    return original_label


def _ensure_single_synthetic_notice(text: str, is_synthetic: bool) -> str:
    """Keep at most one synthetic-data notice per answer (and add one if missing when synthetic)."""
    if not is_synthetic:
        return text
    lines = text.splitlines()
    kept: list[str] = []
    seen_synthetic = False
    for line in lines:
        stripped = line.strip()
        is_standalone_notice = bool(
            stripped
            and _SYNTHETIC_CUE_RE.search(stripped)
            and re.fullmatch(
                r"\(?these are synthetic software[- ]test results[^)]*\)?\.?",
                stripped,
                re.IGNORECASE,
            )
        )
        if is_standalone_notice:
            if seen_synthetic:
                continue
            seen_synthetic = True
        elif _SYNTHETIC_CUE_RE.search(stripped):
            seen_synthetic = True
        kept.append(line)
    # Collapse excess blank lines created when removing a duplicate notice.
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    if not seen_synthetic and cleaned:
        cleaned = f"{cleaned}\n\nThese are synthetic software-test results."
    return cleaned


def _format_latest_two_comparison(context: dict, ids: list[str] | tuple[str, ...] = ()) -> str | None:
    """Plain-language latest-two comparison listing all changed results without robotic labels."""
    days = sorted(context.get("comparison_dates") or [])
    if len(days) != 2:
        return None
    d_old, d_new = days[0], days[1]
    old_parsed = date.fromisoformat(d_old)
    new_parsed = date.fromisoformat(d_new)
    old_label = f"{old_parsed.strftime('%B')} {old_parsed.day}, {old_parsed.year}"
    new_label = f"{new_parsed.strftime('%B')} {new_parsed.day}, {new_parsed.year}"
    params_by_id = {p["parameter"]: p for p in (context.get("parameters") or []) if p.get("parameter")}
    selected_ids = list(dict.fromkeys(ids)) if ids else list(params_by_id)
    _, owner_lower = _profile_owner_phrase(context)
    lines = []
    for pid in selected_ids:
        param = params_by_id.get(pid)
        if not param:
            continue
        facts = param.get("descriptive") or {}
        if not facts.get("available"):
            continue
        rows = {r.get("date"): r for r in (param.get("all_readings") or [])}
        r_old, r_new = rows.get(d_old), rows.get(d_new)
        if not r_old or not r_new or r_old.get("value") is None or r_new.get("value") is None:
            continue
        unit = reading_unit(param, r_new)
        unit_suffix = f" {unit}" if unit else ""
        v_old = measurement_value(r_old["value"])
        v_new = measurement_value(r_new["value"])
        name = READING_TERMS[pid][0] if pid in READING_TERMS else (param.get("display_name") or pid)
        direction = (facts.get("overall") or {}).get("direction")
        if direction == "increased":
            lines.append(f"- **{name}:** went up from {v_old} to {v_new}{unit_suffix}.")
        elif direction == "decreased":
            lines.append(f"- **{name}:** went down from {v_old} to {v_new}{unit_suffix}.")
        else:
            lines.append(f"- **{name}:** stayed the same at {v_new}{unit_suffix}.")
    if not lines:
        return None
    header = f"Here is what changed in {owner_lower} results from {old_label} to {new_label}."
    footer = "One change alone does not show the full picture."
    parts = [header, "\n".join(lines), footer]
    if context.get("is_synthetic") is True:
        parts.append("These are synthetic software-test results.")
    return "\n\n".join(parts)


def _format_chatbot_comparison(context: dict, ids: list[str] | tuple[str, ...] = ()) -> str | None:
    """Plain-language comparison without false 'at each observation' claims on non-monotonic histories."""
    scope = context.get("requested_scope")
    days = sorted(context.get("comparison_dates") or [])
    if len(days) < 2:
        return None
    if scope == "latest_two_reports" and len(days) == 2:
        return _format_latest_two_comparison(context, ids)

    params_by_id = {p["parameter"]: p for p in (context.get("parameters") or []) if p.get("parameter")}
    selected_ids = list(dict.fromkeys(ids)) if ids else list(params_by_id)
    if not selected_ids:
        return None
    d_old, d_new = days[0], days[-1]
    old_parsed, new_parsed = date.fromisoformat(d_old), date.fromisoformat(d_new)
    old_label = f"{old_parsed.strftime('%B')} {old_parsed.day}, {old_parsed.year}"
    new_label = f"{new_parsed.strftime('%B')} {new_parsed.day}, {new_parsed.year}"
    _, owner_lower = _profile_owner_phrase(context)

    if scope == "selected_reports" and len(days) == 2:
        lines = []
        for pid in selected_ids:
            param = params_by_id.get(pid)
            if not param:
                continue
            facts = param.get("descriptive") or {}
            if not facts.get("available"):
                continue
            rows = {r.get("date"): r for r in (param.get("all_readings") or [])}
            r_old, r_new = rows.get(d_old), rows.get(d_new)
            if not r_old or not r_new or r_old.get("value") is None or r_new.get("value") is None:
                continue
            delta = change(r_old, r_new)
            unit = reading_unit(param, r_new)
            unit_suffix = f" {unit}" if unit else ""
            v_old = measurement_value(r_old["value"])
            v_new = measurement_value(r_new["value"])
            name = READING_TERMS[pid][0] if pid in READING_TERMS else (param.get("display_name") or pid)
            mag = measurement_value(delta["magnitude"])
            if len(selected_ids) == 1:
                if delta["direction"] == "increased":
                    lines.append(f"- **{name}:** went up from {v_old} to {v_new}{unit_suffix} (up {mag}{unit_suffix}).")
                elif delta["direction"] == "decreased":
                    lines.append(f"- **{name}:** went down from {v_old} to {v_new}{unit_suffix} (down {mag}{unit_suffix}).")
                else:
                    lines.append(f"- **{name}:** stayed the same at {v_new}{unit_suffix}.")
            elif delta["direction"] == "increased":
                lines.append(f"- **{name}:** went up from {v_old} to {v_new}{unit_suffix}.")
            elif delta["direction"] == "decreased":
                lines.append(f"- **{name}:** went down from {v_old} to {v_new}{unit_suffix}.")
            else:
                lines.append(f"- **{name}:** stayed the same at {v_new}{unit_suffix}.")
        if not lines:
            return None
        header = f"Here is what changed in {owner_lower} results from {old_label} to {new_label}."
        parts = [header, "\n".join(lines)]
        if context.get("is_synthetic") is True:
            parts.append("These are synthetic software-test results.")
        return "\n\n".join(parts)

    if scope == "all_reports" and len(selected_ids) > 1:
        lines = []
        any_fluctuated = False
        for pid in selected_ids:
            param = params_by_id.get(pid)
            if not param:
                continue
            facts = param.get("descriptive") or {}
            if not facts.get("available"):
                continue
            rows_sorted = sorted(
                (r for r in (param.get("all_readings") or []) if r.get("date") in days and r.get("value") is not None),
                key=lambda r: r["date"],
            )
            if len(rows_sorted) < 2:
                continue
            r_old, r_new = rows_sorted[0], rows_sorted[-1]
            overall = change(r_old, r_new)
            step_dirs = {
                change(rows_sorted[i], rows_sorted[i + 1])["direction"]
                for i in range(len(rows_sorted) - 1)
            }
            is_monotonic = (
                len(step_dirs) == 1
                and overall["direction"] in step_dirs
                and overall["direction"] in ("increased", "decreased")
            )
            unit = reading_unit(param, r_new)
            unit_suffix = f" {unit}" if unit else ""
            v_old = measurement_value(r_old["value"])
            v_new = measurement_value(r_new["value"])
            name = READING_TERMS[pid][0] if pid in READING_TERMS else (param.get("display_name") or pid)
            if overall["direction"] == "increased":
                move = f"went up from {v_old} to {v_new}{unit_suffix}"
            elif overall["direction"] == "decreased":
                move = f"went down from {v_old} to {v_new}{unit_suffix}"
            else:
                move = f"stayed at {v_new}{unit_suffix}"
            if len(rows_sorted) > 2 and not is_monotonic:
                any_fluctuated = True
                lines.append(f"- **{name}:** {move} (varied in between).")
            elif len(rows_sorted) > 2 and is_monotonic:
                verb = "went up" if overall["direction"] == "increased" else "went down"
                lines.append(f"- **{name}:** {move} ({verb} at every report).")
            else:
                lines.append(f"- **{name}:** {move}.")
        if not lines:
            return None
        header = (
            f"Overall, across all {len(days)} reports from {old_label} to {new_label}, "
            f"here is how {owner_lower} results changed."
        )
        if any_fluctuated:
            footer = "Some results went up and down in between, so one change alone does not show the full picture."
        else:
            footer = "One change alone does not show the full picture."
        parts = [header, "\n".join(lines), footer]
        if context.get("is_synthetic") is True:
            parts.append("These are synthetic software-test results.")
        return "\n\n".join(parts)

    return None


def _is_above_range_row(param: dict, row: dict) -> bool:
    icon, lab_flag = reading_status(row)
    cls = str(row.get("classification") or "").strip().lower().replace("_", " ")
    if lab_flag.lower() in {"high", "very high", "above reference range", "borderline high"}:
        return True
    if cls in {"high", "very high", "borderline high", "above reference range", "above desirable"}:
        return True
    cutoff = _cutoff_difference(row, param.get("configured_desirable_range"))
    if cutoff is not None and cutoff.get("position") == "above" and cutoff.get("within") is False:
        return True
    return False


def _is_out_of_range_row(param: dict, row: dict) -> bool:
    if _is_above_range_row(param, row):
        return True
    _, lab_flag = reading_status(row)
    cls = str(row.get("classification") or "").strip().lower().replace("_", " ")
    if lab_flag.lower() in {"low", "below reference range", "borderline low"}:
        return True
    if cls in {"low", "below reference range", "borderline low"}:
        return True
    return bool(row.get("requires_attention"))


def _plain_worry_summary(context: dict) -> str | None:
    """Calm, caring summary of ALL latest out-of-range results with no diagnosis or false reassurance."""
    latest = context.get("latest_report_status") or {}
    day = latest.get("date")
    label = latest.get("report_label")
    if latest.get("chronology_uncertain") or not day:
        return None
    flagged = []
    for param in context.get("parameters") or []:
        rows = [
            r for r in (param.get("all_readings") or [])
            if r.get("date") == day and (not label or r.get("report_label") == label)
        ]
        if len(rows) == 1 and rows[0].get("value") is not None and _is_out_of_range_row(param, rows[0]):
            flagged.append((param, rows[0]))
    if not flagged:
        return None
    parsed_day = date.fromisoformat(day)
    date_text = f"{parsed_day.strftime('%B')} {parsed_day.day}, {parsed_day.year}"
    _, owner_lower = _profile_owner_phrase(context)
    has_ratios = any(p.get("is_dimensionless_ratio") for p, _ in flagged)
    measured_units = {reading_unit(p, r) for p, r in flagged if not p.get("is_dimensionless_ratio")}
    shared = len(measured_units) == 1 and "" not in measured_units
    used_lab = False
    used_general = False
    lines = []
    for param, row in flagged:
        pid = param["parameter"]
        unit = reading_unit(param, row)
        val = measurement_value(row["value"])
        val_text = f"{val} {unit}".strip() if (unit and not shared) else val
        icon, _ = reading_status(row)
        name = READING_TERMS[pid][0] if pid in READING_TERMS else (param.get("display_name") or pid)
        if row.get("laboratory_reference_status") == "reported_range_available":
            used_lab = True
            ref_txt = _chatbot_reference_text(row, unit)
            lines.append(f"- {icon} **{name}:** {val_text} ({ref_txt})".strip())
        else:
            cfg_raw = param.get("configured_desirable_range")
            app_ref = reference_text(
                {"laboratory_reference_status": "reported_range_available", "laboratory_reference_range": cfg_raw},
                unit,
            ) if cfg_raw else "normal range unavailable"
            if app_ref != "normal range unavailable":
                used_general = True
                lines.append(f"- {icon} **{name}:** {val_text} ({app_ref})".strip())
            else:
                lines.append(f"- {icon} **{name}:** {val_text}".strip())
    parts = [
        "It is understandable to feel worried when you see results outside the normal range.",
        f"On {owner_lower} latest report from {date_text}, these results are outside the normal range:",
        "\n".join(lines),
    ]
    if shared:
        u = next(iter(measured_units))
        parts.append(f"*Values are in {u}. Ratios have no units.*" if has_ratios else f"*All values are in {u}.*")
    if used_general:
        parts.append("Some ranges are general guide values." if used_lab else "Ranges are general guide values.")
    parts.append(
        "A blood test alone cannot show how serious this is. Please discuss these results with a doctor, "
        "who can consider overall health and advise on next steps."
    )
    if context.get("is_synthetic") is True:
        parts.append("These are synthetic software-test results.")
    return "\n\n".join(parts)


def _format_chatbot_readings(context: dict, view, *, question: str = "") -> str | None:
    """Example 2 bullet formatting for summaries/'show all'; short prose for one value."""
    if view.kind == "compare" and context.get("requested_scope") in (
        "latest_two_reports", "selected_reports", "all_reports",
    ):
        custom_cmp = _format_chatbot_comparison(context, view.parameters)
        if custom_cmp:
            return custom_cmp
    if view.kind not in ("latest", "all", "summary"):
        return format_readings(context, view)
    latest = context.get("latest_report_status") or {}
    day = latest.get("date")
    label = latest.get("report_label")
    if latest.get("chronology_uncertain") or not day:
        return None
    params = {p["parameter"]: p for p in (context.get("parameters") or []) if p.get("parameter")}
    ids = list(params) if view.kind in ("all", "summary") else list(dict.fromkeys(view.parameters))
    selected = []
    any_missing_lab = False
    for pid in ids:
        param = params.get(pid)
        if param is None:
            return None
        rows = [
            r for r in (param.get("all_readings") or [])
            if r.get("date") == day and (not label or r.get("report_label") == label)
        ]
        if not rows and view.kind in ("all", "summary"):
            continue
        if len(rows) != 1 or rows[0].get("value") is None:
            return None
        if rows[0].get("laboratory_reference_status") != "reported_range_available":
            any_missing_lab = True
        selected.append((param, rows[0]))
    if not selected:
        return None
    high_only = bool(question and _HIGH_ONLY_Q_RE.search(question))
    worry_only = bool(question and _EMOTIONAL_SERIOUS_RE.search(question) and not _mention_params(question, set(params)))
    if worry_only and view.kind in ("all", "summary", "latest"):
        selected = [(p, r) for p, r in selected if _is_out_of_range_row(p, r)] or selected
    elif high_only and view.kind in ("all", "summary"):
        selected = [(p, r) for p, r in selected if _is_above_range_row(p, r)]
        if not selected:
            return None
    if view.kind == "latest" and len(selected) == 1 and not worry_only:
        # Short prose for a single value (no bullet list).
        return _plain_detailed_fallback(
            question, context, history_objs=[], route=None, forced_pid=selected[0][0]["parameter"],
        )
    needs_structured_ref = any(
        row.get("laboratory_reference_status") == "reported_range_available"
        and reference_text(row, reading_unit(param, row)) == "normal range unavailable"
        and _structured_reference_text(row) is not None
        for param, row in selected
    )
    if not any_missing_lab and not needs_structured_ref and not high_only and not worry_only:
        return format_readings(context, view)

    # Example 2 bullets with icons, plain bounds, and one shared unit line.
    if view.kind == "summary":
        # Keep primary findings (skip routine calculated ratios unless critical).
        primary = [
            pair for pair in selected
            if not pair[0].get("is_dimensionless_ratio")
            or any("critical" in str(pair[1].get(k, "")).lower() for k in ("reported_status", "classification"))
        ]
        selected = primary or selected
    has_ratios = any(p.get("is_dimensionless_ratio") for p, _ in selected)
    measured_units = {reading_unit(p, r) for p, r in selected if not p.get("is_dimensionless_ratio")}
    shared = len(measured_units) == 1 and "" not in measured_units
    lines = []
    counts: dict[str, int] = {}
    used_lab = False
    general_names: list[str] = []
    for param, row in selected:
        pid = param["parameter"]
        unit = reading_unit(param, row)
        val = measurement_value(row["value"])
        val_text = f"{val} {unit}".strip() if (unit and not shared) else val
        icon, lab_flag = reading_status(row)
        name = READING_TERMS[pid][0] if pid in READING_TERMS else (param.get("display_name") or pid)
        short_name = _SHORT_GUIDE_NAMES.get(pid, name)
        if row.get("laboratory_reference_status") == "reported_range_available":
            used_lab = True
            ref_txt = _chatbot_reference_text(row, unit)
            lbl = lab_flag
            lines.append(f"- {icon} **{name}:** {val_text} ({ref_txt})".strip())
        else:
            cfg_raw = param.get("configured_desirable_range")
            cls_label = str(row.get("classification") or "").strip()
            lbl = cls_label if cls_label and cls_label.lower() not in {"not_evaluable", "unclassified", "unknown"} else lab_flag
            if cfg_raw:
                app_ref = reference_text(
                    {"laboratory_reference_status": "reported_range_available", "laboratory_reference_range": cfg_raw},
                    unit,
                )
                if app_ref != "normal range unavailable":
                    general_names.append(short_name)
                    lines.append(f"- {icon} **{name}:** {val_text} ({app_ref})".strip())
                else:
                    lines.append(f"- {icon} **{name}:** {val_text}".strip())
            else:
                lines.append(f"- {icon} **{name}:** {val_text}".strip())
        counts[lbl.lower()] = counts.get(lbl.lower(), 0) + 1
    parts = ["\n".join(lines)]
    if shared:
        shared_unit = next(iter(measured_units))
        if has_ratios:
            parts.append(f"*Values are in {shared_unit}. Ratios have no units.*")
        else:
            parts.append(f"*All values are in {shared_unit}.*")
    if view.kind == "all" and counts and not high_only and not worry_only:
        parts.append(", ".join(f"{cnt} {name}" for name, cnt in counts.items()) + ".")
    if general_names:
        parts.append("Some ranges are general guide values." if used_lab else "Ranges are general guide values.")
    return "\n\n".join(parts)


def _history_objects(history: list[dict]) -> list[SimpleNamespace]:
    return [SimpleNamespace(role=item["role"], content=item["content"]) for item in history]


_DATE_BASIS_WORDS = {
    "sample_collection_date": "sample collected",
    "report_date": "report dated",
    "test_date": "test dated",
}


_ASK_HIGH_RE = re.compile(
    r"^\s*(?:is|are|was|were)\b.*\b(?:high|too\s+high|elevated|above(?:\s+the)?\s+(?:range|normal|limit))\b",
    re.IGNORECASE,
)
_ASK_LOW_RE = re.compile(
    r"^\s*(?:is|are|was|were)\b.*\b(?:low|too\s+low|below(?:\s+the)?\s+(?:range|normal|limit))\b",
    re.IGNORECASE,
)
_ASK_NORMAL_RE = re.compile(
    r"^\s*(?:is|are|was|were)\b.*\b(?:normal|okay|ok|good|fine|within(?:\s+the)?\s+(?:normal\s+)?range|in(?:\s+the)?\s+(?:normal\s+)?range|desirable|acceptable)\b",
    re.IGNORECASE,
)


def _status_bucket_and_phrase(raw_status: str) -> tuple[str, str]:
    s = raw_status.strip().lower().replace("_", " ")
    if not s or s in {"not evaluable", "unclassified", "unknown", "unavailable", "not reported", "check the lab flag", "not classified"}:
        return "unknown", ""
    if s in {"very high", "high", "elevated"}:
        return "high", s
    if s in {"above reference range", "above range"}:
        return "high", "above the reference range"
    if s in {"borderline high", "borderline low", "borderline", "above desirable", "near optimal"}:
        return "borderline", s
    if s == "low":
        return "low", "low"
    if s in {"below reference range", "below range"}:
        return "low", "below the reference range"
    if s in {"normal", "within range", "within reference range"}:
        return "normal", "normal"
    if s in {"desirable", "acceptable", "optimal", "below average risk"}:
        return "normal", s
    return "other", s


def _plain_lead_sentence(question: str, owner_title: str, owner_lower: str, short_name: str, bucket: str, phrase: str) -> str:
    if bucket == "unknown" or not phrase:
        return ""
    if _ASK_HIGH_RE.search(question):
        answer = "Yes" if bucket == "high" else "No"
        return f"{answer}, {owner_lower} {short_name} is {phrase}."
    if _ASK_LOW_RE.search(question):
        answer = "Yes" if bucket == "low" else "No"
        return f"{answer}, {owner_lower} {short_name} is {phrase}."
    if _ASK_NORMAL_RE.search(question):
        answer = "Yes" if bucket == "normal" else "No"
        return f"{answer}, {owner_lower} {short_name} is {phrase}."
    return f"{owner_title} {short_name} is {phrase}."


def _plain_detailed_fallback(
    question: str,
    context: dict,
    *,
    history_objs: list[SimpleNamespace],
    route=None,
    forced_pid: str | None = None,
) -> str | None:
    """Build a plain-word verified fallback showing value, unit, date, and range bound."""
    latest = context.get("latest_report_status") or {}
    day = latest.get("date")
    if latest.get("chronology_uncertain") or not day:
        return None
    params_by_id = {
        p["parameter"]: p for p in (context.get("parameters") or []) if p.get("parameter")
    }
    if forced_pid:
        found = [forced_pid]
    else:
        found = _mention_params(question, set(params_by_id))
        if not found and route is not None and len(route.parameters) == 1:
            found = [route.parameters[0]]
    if len(found) != 1 or found[0] not in params_by_id:
        return None
    param = params_by_id[found[0]]
    label = latest.get("report_label")
    rows = [
        r for r in (param.get("all_readings") or [])
        if r.get("date") == day and (not label or r.get("report_label") == label)
    ]
    if len(rows) != 1 or rows[0].get("value") is None:
        return None
    row = rows[0]
    unit = reading_unit(param, row)
    value = measurement_value(row["value"])
    value_text = f"{value} {unit}".strip() if unit else value
    parsed_day = date.fromisoformat(day)
    date_text = f"{parsed_day.strftime('%B')} {parsed_day.day}, {parsed_day.year}"
    name = param.get("display_name") or found[0]
    short_name = _SHORT_GUIDE_NAMES.get(found[0], name)
    owner_title, owner_lower = _profile_owner_phrase(context)
    unit_suffix = f" {unit}" if unit else ""

    used_general_guide = False
    bound_text = ""
    cfg_raw = param.get("configured_desirable_range")
    if row.get("laboratory_reference_status") == "reported_range_available":
        lab_ref = _chatbot_reference_text(row, unit)
        if lab_ref != "normal range unavailable":
            bound_text = f"{lab_ref}{unit_suffix}"
        _, lab_flag = reading_status(row)
        raw_status = lab_flag
    else:
        cls_label = str(row.get("classification") or "").strip()
        _, lab_flag = reading_status(row)
        raw_status = cls_label if cls_label and cls_label.lower() not in {"not_evaluable", "unclassified", "unknown"} else lab_flag
        if cfg_raw:
            app_ref = reference_text(
                {"laboratory_reference_status": "reported_range_available", "laboratory_reference_range": cfg_raw},
                unit,
            )
            if app_ref != "normal range unavailable":
                used_general_guide = True
                bound_text = f"{app_ref}{unit_suffix}"

    bucket, phrase = _status_bucket_and_phrase(raw_status)
    lead = _plain_lead_sentence(question, owner_title, owner_lower, short_name, bucket, phrase)
    bound_part = f" ({bound_text})" if bound_text else ""
    distance_part = ""
    if _DISTANCE_QUESTION_RE.search(question):
        cutoff = _cutoff_difference(row, cfg_raw)
        if cutoff is not None and cutoff.get("position") in ("above", "below", "equal"):
            mag = measurement_value(cutoff["magnitude"])
            if cutoff["position"] == "equal":
                distance_part = " — right at the limit"
            else:
                distance_part = f" — {mag}{unit_suffix} {cutoff['position']} the limit"
    if lead:
        lines = [f"{lead} It was {value_text} on {date_text}{bound_part}{distance_part}."]
    else:
        lines = [f"{owner_title} {short_name} was {value_text} on {date_text}{bound_part}{distance_part}."]

    gloss = _PLAIN_GLOSS.get(found[0])
    if gloss:
        lines.append(gloss)

    if used_general_guide:
        lines.append("Ranges are general guide values.")

    if context.get("is_synthetic") is True:
        lines.append("These are synthetic software-test results.")
    candidate = "\n".join(lines)
    checked = validate_report_chat_output(
        reply=candidate,
        claims=[],
        chat_context=context,
        message=question,
        history=history_objs,
        check_unsafe_advice=True,
    )
    return candidate if checked.is_valid else None


def _check_local_shortcut(
    message: str,
    *,
    user_phone_number: str | None = None,
) -> tuple[str, AnswerKind, str] | None:
    """Return (reply, answer_kind, question_type) without loading reports or calling a model."""
    emergency = detect_current_emergency(
        message,
        user_phone_number=user_phone_number,
        treat_i_had_as_current=True,
    )
    if emergency:
        return emergency, "urgent", "emergency"
    if is_medication_decision(message):
        has_data_question = bool(
            _mention_params(message, set(LIPID_PARAMETERS)) or _MED_DATA_CUE_RE.search(message)
        )
        if not has_data_question:
            return CHANGE_ADVICE, "report_answer", "medication_change"
        return None
    if _HEART_ATTACK_PREDICTION_RE.search(message):
        return _HEART_ATTACK_REPLY, "report_answer", "medical_boundary"
    boundary = medical_boundary_reply(message, None)
    if boundary:
        return boundary, "report_answer", "medical_boundary"
    social = detect_social_reply(message)
    if social:
        return social, "report_answer", "greeting"
    return None


def _client() -> AsyncOpenAI:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise HTTPException(503, "Chatbot model credentials are not configured.")
    return AsyncOpenAI(api_key=api_key, timeout=settings.chatbot_timeout_seconds, max_retries=0)


async def _parse_with_usage(client, *, prompt, payload, response_type, max_output_tokens):
    result = await parse_with_retry(
        client,
        budget=settings.chatbot_timeout_seconds,
        first_timeout=min(45, settings.chatbot_timeout_seconds),
        model=settings.openai_chatbot_model,
        store=False,
        reasoning={"effort": "low"},
        max_output_tokens=max_output_tokens,
        input=[{"role": "developer", "content": prompt},
               {"role": "user", "content": json_text(payload)}],
        text_format=response_type,
    )
    parsed = getattr(result, "output_parsed", None)
    if not isinstance(parsed, response_type):
        raise HTTPException(502, "The chatbot returned an incomplete or unavailable response.")
    usage = getattr(result, "usage", None)
    return parsed, getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None)


async def _parse(client, *, prompt, payload, response_type, max_output_tokens):
    parsed, _, _ = await _parse_with_usage(
        client,
        prompt=prompt,
        payload=payload,
        response_type=response_type,
        max_output_tokens=max_output_tokens,
    )
    return parsed


def _answer_kind_for(output: LLMReportChatOutput) -> AnswerKind:
    if output.is_urgent:
        return "urgent"
    if output.is_out_of_scope:
        return "out_of_scope"
    if output.intent == "clarify":
        return "clarification"
    if output.intent == "missing":
        return "unavailable"
    return "report_answer"


def _claims_to_evidence(output: LLMReportChatOutput) -> list[ChatEvidence]:
    return [
        ChatEvidence(
            path=f"/claims/{claim.parameter}/{claim.claim_type}",
            value=claim.model_dump(mode="json", exclude_none=True),
        )
        for claim in output.claims
    ]


def _log_turn(
    *,
    question_type: str,
    modules: tuple[str, ...] | list[str] | frozenset[str] = (),
    failed_checks: tuple[str, ...] | list[str],
    elapsed_ms: int,
    input_tokens: int | None,
    output_tokens: int | None,
    fallback: bool,
    range_notes: tuple[str, ...] = (),
) -> None:
    """Log operational metadata only — never report values or message text."""
    logger.info(
        "CHATBOT_TURN question_type=%s modules=%s failed_checks=%s elapsed_ms=%d input_tokens=%s output_tokens=%s fallback=%s range_notes=%s",
        question_type,
        ",".join(sorted(modules)) or "none",
        ",".join(failed_checks) or "none",
        elapsed_ms,
        input_tokens if input_tokens is not None else "n/a",
        output_tokens if output_tokens is not None else "n/a",
        fallback,
        ",".join(range_notes) or "none",
    )


async def generate_validated_answer(
    context: dict,
    history: list[dict],
    question: str,
    *,
    route=None,
    include_missing_example: bool = False,
    validation_context: dict | None = None,
) -> tuple[str, AnswerKind, list[ChatEvidence], dict]:
    """Run one model call, validate with shared code checks, and fall back safely."""
    started = time.monotonic()
    modules = route.modules if route is not None else None
    question_type = route.intent if route is not None else "fallback"
    prompt = build_chatbot_system_prompt(modules, include_missing_example=include_missing_example)
    prompt_context = (
        _project_context_for_model(context, route)
        if route is not None
        else _sanitize_ranges_for_model(model_context(context), context)
    )
    prof_note = _profile_guidance(context)
    if prof_note:
        prompt_context = {**prompt_context, "profile_guidance": prof_note}
    payload = {
        "REPORT_CONTEXT": prompt_context,
        "conversation_history": history,
        "question": question,
    }
    try:
        async with asyncio.timeout(settings.chatbot_timeout_seconds):
            async with _client() as client:
                parsed, in_tok, out_tok = await _parse_with_usage(
                    client,
                    prompt=prompt,
                    payload=payload,
                    response_type=LLMReportChatOutput,
                    max_output_tokens=3500,
                )
    except TimeoutError as exc:
        raise HTTPException(504, "The chatbot timed out. Please try again.") from exc
    except (APIError, ValidationError) as exc:
        logger.warning("CHATBOT_MODEL_FAILURE type=%s", type(exc).__name__)
        raise HTTPException(502, "The chatbot model is temporarily unavailable.") from exc

    elapsed_ms = int((time.monotonic() - started) * 1000)
    mod_names = tuple(sorted(modules)) if modules else ()

    if parsed.is_urgent:
        return parsed.reply.strip(), "urgent", [], {
            "question_type": "urgent",
            "modules": mod_names,
            "failed_checks": (),
            "elapsed_ms": elapsed_ms,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "fallback": False,
        }

    if parsed.is_out_of_scope:
        return OUT_OF_SCOPE_REPLY, "out_of_scope", [], {
            "question_type": "out_of_scope",
            "modules": mod_names,
            "failed_checks": (),
            "elapsed_ms": elapsed_ms,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "fallback": False,
        }

    history_objs = _history_objects(history)
    view = parsed.reading_view
    period = context.get("analysis_period") or {}
    latest = context.get("latest_report_status") or {}
    if route is not None and route.scope == "general_knowledge":
        view = view.model_copy(update={"kind": "none", "parameters": []})
    elif parsed.intent == "clarify" or _reply_asks_clarification(parsed.reply):
        view = view.model_copy(update={"kind": "none", "parameters": []})
    elif (
        route is not None
        and "multiple_report" in route.modules
        and (period.get("total_reports") or 0) > 1
        and not latest.get("chronology_uncertain")
        and view.kind in ("latest", "all", "summary", "compare")
    ):
        compare_ids = (
            []
            if route.scope in ("all_reports", "selected_reports") and not route.parameters
            else list(route.parameters or view.parameters)
        )
        view = view.model_copy(update={"kind": "compare", "parameters": compare_ids})

    block = _format_chatbot_readings(context, view, question=question)
    closing = view.closing.strip()
    intro = _clean_chatbot_reply(parsed.reply.strip())
    if view.kind == "compare" and block and intro and not re.search(r"\d", intro):
        if (
            block.startswith("Here is what changed in ")
            or block.startswith("Overall, across all ")
            or _BOILERPLATE_COMPARE_INTRO_RE.search(intro)
            or _GENERIC_COMPARE_INTRO_RE.search(intro)
            or re.search(r"^your\b.*\bresults?\s+(?:changed|are\s+compared)\b", intro, re.IGNORECASE)
        ):
            intro = ""
    final_reply = "\n\n".join(
        part for part in (intro, block, _clean_chatbot_reply(closing)) if part
    )
    is_synth = context.get("is_synthetic") is True and (route is None or route.scope != "general_knowledge")
    final_reply = _ensure_single_synthetic_notice(final_reply, is_synth)
    absent = not block and bool(_PHANTOM_BELOW_RE.search(final_reply))
    has_tech_jargon = bool(_TECHNICAL_PHRASE_RE.search(final_reply))
    range_notes = _range_note_summary(context)
    validation = validate_report_chat_output(
        reply=final_reply,
        claims=parsed.claims,
        invalid_selection=(block is None or absent or has_tech_jargon),
        history=history_objs,
        chat_context=validation_context or context,
        message=question,
        is_urgent=parsed.is_urgent,
        is_out_of_scope=parsed.is_out_of_scope,
        check_unsafe_advice=True,
    )
    if not validation.is_valid:
        failed_categories = tuple(validation.failure_categories)
        if has_tech_jargon and "technical_jargon" not in failed_categories:
            failed_categories = (*failed_categories, "technical_jargon")
        safe_reply = validation.safe_reply or "I couldn't verify those details against your available reports."
        if block and parsed.intent in {"complete", "overview"} and view.kind in {"all", "summary"}:
            label = "Synthetic software-test results" if context.get("is_synthetic") else "Latest readings"
            candidate = f"{label}\n\n{block}"
            checked = validate_report_chat_output(
                reply=candidate,
                claims=[],
                chat_context=context,
                message=question,
                history=history_objs,
                check_unsafe_advice=True,
            )
            if checked.is_valid:
                safe_reply = candidate
        elif route is not None and "multiple_report" in route.modules:
            if route.scope == "latest_two_reports":
                plain_two = _format_latest_two_comparison(context, route.parameters)
                if plain_two:
                    checked = validate_report_chat_output(
                        reply=plain_two,
                        claims=[],
                        chat_context=context,
                        message=question,
                        history=history_objs,
                        check_unsafe_advice=True,
                    )
                    if checked.is_valid:
                        safe_reply = plain_two
        elif _EMOTIONAL_SERIOUS_RE.search(question) and not _mention_params(question, set(LIPID_PARAMETERS)):
            worry = _plain_worry_summary(context)
            if worry:
                safe_reply = worry
        else:
            detailed = _plain_detailed_fallback(
                question, context, history_objs=history_objs, route=route,
            )
            if detailed:
                safe_reply = detailed
        return _ensure_single_synthetic_notice(safe_reply, context.get("is_synthetic") is True), "report_answer", [], {
            "question_type": question_type,
            "modules": mod_names,
            "failed_checks": failed_categories,
            "elapsed_ms": elapsed_ms,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "fallback": True,
            "range_notes": range_notes,
        }

    return final_reply, _answer_kind_for(parsed), _claims_to_evidence(parsed), {
        "question_type": question_type,
        "modules": mod_names,
        "failed_checks": (),
        "elapsed_ms": elapsed_ms,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "fallback": False,
        "range_notes": range_notes,
    }


def _save_turn(
    db: Session,
    user_id: int,
    request: ChatMessageRequest,
    turn_count: int,
    poc: bool,
    answer: str,
    answer_kind: AnswerKind,
    evidence: list[ChatEvidence],
    is_synthetic: bool | None = None,
    *,
    local_report_answer: bool = False,
) -> ChatTurnResponse:
    try:
        conversation = _get_conversation(db, user_id, request.conversation_id, lock=True)
        if conversation.patient_profile_id != request.patient_profile_id or conversation.poc != poc:
            raise HTTPException(404, "Chat conversation not found for this patient.")
        if conversation.turn_count != turn_count:
            raise HTTPException(409, "The conversation changed. Please retry your message.")
        user_message = ChatMessage(
            conversation_id=conversation.id, sequence=turn_count * 2 + 1,
            role="user", content=request.message, evidence=[],
        )
        assistant_message = ChatMessage(
            conversation_id=conversation.id, sequence=turn_count * 2 + 2,
            role="assistant", content=answer.strip(),
            evidence=[item.model_dump(mode="json") for item in evidence],
            answer_kind=answer_kind,
        )
        conversation.turn_count += 1
        conversation.updated_at = datetime.now(timezone.utc)
        db.add_all([user_message, assistant_message])
        db.flush()
        response = ChatTurnResponse(
            conversation_id=conversation.id,
            model="reported_values" if local_report_answer else settings.openai_chatbot_model,
            synthetic_test_only=poc if is_synthetic is None else is_synthetic,
            user_message=ChatMessageResponse.model_validate(user_message),
            assistant_message=ChatMessageResponse.model_validate(assistant_message),
        )
        db.commit()
        return response
    except Exception:
        db.rollback()
        raise


async def send_message(
    db: Session,
    user_id: int,
    request: ChatMessageRequest,
    *,
    user_phone_number: str | None = None,
) -> ChatTurnResponse:
    started = time.monotonic()
    poc, turn_count, history, profile_context = await run_in_threadpool(
        _prepare_conversation, db, user_id, request,
    )
    shortcut = _check_local_shortcut(request.message, user_phone_number=user_phone_number)
    if shortcut is not None:
        answer, answer_kind, question_type = shortcut
        _log_turn(
            question_type=question_type,
            failed_checks=(),
            elapsed_ms=int((time.monotonic() - started) * 1000),
            input_tokens=0,
            output_tokens=0,
            fallback=False,
        )
        return await run_in_threadpool(
            _save_turn, db, user_id, request, turn_count, poc, answer, answer_kind, [], poc,
        )

    if is_medication_decision(request.message):
        try:
            context = await run_in_threadpool(
                _load_chat_context,
                db,
                user_id,
                request.patient_profile_id,
                poc=poc,
                profile_context=profile_context,
            )
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            answer = CHANGE_ADVICE
            is_synth = poc
        else:
            history_objs = _history_objects(history)
            route = resolve_report_intent(request.message, context, history_objs)
            tasks = requested_tasks(request.message, route, medication=True)
            fake_payload = SimpleNamespace(message=request.message, history=history_objs)
            composed = _compose_tasks(context, route, tasks, fake_payload)
            answer = composed.reply
            is_synth = context["is_synthetic"]
        _log_turn(
            question_type="medication_change",
            failed_checks=(),
            elapsed_ms=int((time.monotonic() - started) * 1000),
            input_tokens=0,
            output_tokens=0,
            fallback=False,
        )
        return await run_in_threadpool(
            _save_turn,
            db, user_id, request, turn_count, poc,
            answer, "report_answer", [], is_synth,
        )

    async with conversation_turn_lock(request.conversation_id):
        context = await run_in_threadpool(
            _load_chat_context,
            db,
            user_id,
            request.patient_profile_id,
            poc=poc,
            profile_context=profile_context,
        )
        history_objs = _history_objects(history)
        route = resolve_report_intent(request.message, context, history_objs)
        route = _carry_prior_parameter(request.message, route, context, history_objs)
        route = _refine_comparison_scope(request.message, route, context)
        tasks = requested_tasks(request.message, route)

        if context.get("reported_values_only"):
            if "compare" in tasks:
                apply_scope(context, route, request.message, _extract_lookback_days(request.message))
            answer, kind = reported_values_answer(context, route, tasks)
            return await run_in_threadpool(
                _save_turn, db, user_id, request, turn_count, poc, answer, kind, [], False,
                local_report_answer=True,
            )

        if route.clarification:
            _log_turn(
                question_type="clarification",
                failed_checks=(),
                elapsed_ms=int((time.monotonic() - started) * 1000),
                input_tokens=0,
                output_tokens=0,
                fallback=False,
            )
            return await run_in_threadpool(
                _save_turn,
                db, user_id, request, turn_count, poc,
                route.clarification, "clarification", [], context["is_synthetic"],
            )

        if route.intent == "metadata":
            answer = report_inventory(context, route)
            _log_turn(
                question_type="metadata",
                failed_checks=(),
                elapsed_ms=int((time.monotonic() - started) * 1000),
                input_tokens=0,
                output_tokens=0,
                fallback=False,
            )
            return await run_in_threadpool(
                _save_turn,
                db, user_id, request, turn_count, poc,
                answer, "report_answer", [], context["is_synthetic"],
            )

        available_count = (context.get("analysis_period") or {}).get("total_reports", 0)
        if "direction" in tasks and route.scope == "specific_report" and route.dates:
            route = replace(route, scope="selected_reports", modules=route.modules | {"multiple_report"})

        validation_context: dict | None = None
        if route.scope in {"specific_report", "previous_report"} and route.dates:
            day = route.dates[0]
            full_context = context
            try:
                scoped = await run_in_threadpool(
                    _load_chat_context,
                    db,
                    user_id,
                    request.patient_profile_id,
                    poc=poc,
                    profile_context=profile_context,
                    selected_day=date.fromisoformat(day),
                )
            except HTTPException as exc:
                if exc.status_code != 409:
                    raise
                scoped = None
            if (
                scoped is not None
                and (scoped.get("analysis_period") or {}).get("total_reports") == 1
                and (scoped.get("latest_report_status") or {}).get("date") == day
                and not (scoped.get("latest_report_status") or {}).get("chronology_uncertain")
            ):
                original_label = _preserve_original_report_label(scoped, full_context, day)
                if route.scope == "previous_report":
                    _attach_previous_comparison(scoped, full_context, day, route.parameters)
                    validation_context = full_context
                context = scoped
            else:
                _log_turn(
                    question_type="clarification",
                    failed_checks=(),
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    input_tokens=0,
                    output_tokens=0,
                    fallback=False,
                )
                return await run_in_threadpool(
                    _save_turn,
                    db, user_id, request, turn_count, poc,
                    "Which exact report do you mean?", "clarification", [], context["is_synthetic"],
                )
        else:
            original_label = None

        context["available_report_count"] = available_count
        if route.scope == "previous_report" and route.dates:
            label_note = f" ({original_label})" if original_label else ""
            context["scope_guidance"] = (
                f"The supplied reading on {route.dates[0]}{label_note} IS the already-selected previous report "
                "requested by the user. Answer directly with this reading first; do not say a previous reading is unavailable. "
                "Also state latest_reading and change_to_latest when provided (use those precomputed values without recalculating). "
                "Use available_report_count for the total number of reports."
            )
        elif route.scope == "specific_report" and route.dates:
            label_note = f" ({original_label})" if original_label else ""
            context["scope_guidance"] = (
                f"The supplied reading on {route.dates[0]}{label_note} is the selected report requested by the user. "
                "Use available_report_count for the total number of reports. Correct mistaken values directly."
            )
        if route.modules:
            context = {
                **context,
                "requested_scope": route.scope,
                "requested_dates": route.dates,
                "requested_parameters": route.parameters,
                "include_report_inventory": route.metadata,
            }
        if "multiple_report" in route.modules:
            apply_scope(context, route, request.message, _extract_lookback_days(request.message))
        if len(tasks) > 1:
            context["requested_tasks"] = sorted(tasks)
        # Keep single/general compatibility: general definition should not trigger patient reading blocks.
        if route.intent == "general" and route.modules == frozenset({GENERAL}):
            context["requested_scope"] = "general_knowledge"
        elif route.scope == "latest_report" and SINGLE in route.modules:
            context["requested_scope"] = "latest_report"

        answer, answer_kind, evidence, meta = await generate_validated_answer(
            context,
            history,
            request.message,
            route=route,
            include_missing_example=("glucose" in tasks),
            validation_context=validation_context,
        )
        _log_turn(**meta)
        return await run_in_threadpool(
            _save_turn,
            db,
            user_id,
            request,
            turn_count,
            poc,
            answer,
            answer_kind,
            evidence,
            context["is_synthetic"],
        )
