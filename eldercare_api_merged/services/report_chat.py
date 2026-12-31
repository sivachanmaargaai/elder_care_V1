"""Strictly report-scoped AI assistant backed by verified Hybrid Engine outputs."""

import hashlib
import json
import logging
import os
import re
import time
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from dotenv import load_dotenv
from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool
from openai import APITimeoutError, AsyncOpenAI, BadRequestError
from sqlalchemy import select
from sqlalchemy.orm import Session

from engine.hybrid_analysis.schemas import FinalAnalyticalReport
from models import CareGroup, PatientProfile
from schemas.report_chat import (
    ChatHistoryMessage,
    LLMReportChatOutput,
    ReadingView,
    ReportChatRequest,
    ReportChatResponse,
)
from services.hybrid_analysis import run_patient_hybrid_analysis
from services.hybrid_summary import (
    HIGHER_IS_BETTER,
    PLAIN_LANGUAGE_GLOSSARY,
    RATIO_PARAMETERS,
    SUMMARY_MODEL,
    _format_measurement,
    _format_num,
    _latest_summary_reading,
    _summary_cache,
    build_summary_llm_context,
)
from services.model_request import parse_with_retry
from services.report_chat_charts import build_report_chart, _extract_lookback_days
from services.report_comparison import apply_scope, model_context, comparison_lines, number
from services.report_intent_router import resolve_report_intent, report_inventory, requested_tasks
from services.report_chat_prompts.builder import build_report_chat_system_prompt
from services.report_chat_prompts.output_contract import OUT_OF_SCOPE_REPLY
from services.report_readings import format_readings, measurement_value, plain_description, status as reading_status, reference_text
from services.report_chat_safety import (
    CHANGE_ADVICE as _CHANGE_ADVICE,
    DIABETES_TESTS as _DIABETES_TESTS,
    DIAGNOSIS_REPLY,
    MEDICATION_REPLY,
    detect_current_emergency as _detect_current_emergency,
    detect_social_reply as _detect_social_reply,
    is_medication_decision as _medication_decision,
    medical_boundary_reply as _medical_boundary_reply,
)
from services.report_chat_suggestions import (
    _has_identity_conflict,
    _reply_asks_clarification,
    build_context_aware_suggestions,
)
from services.report_chat_validation import validate_report_chat_output

load_dotenv()

logger = logging.getLogger("uvicorn.error")

CHAT_MODEL = os.getenv("OPENAI_CHAT_MODEL", SUMMARY_MODEL)
CHAT_TEMPERATURE = 0.1
OPENAI_CHAT_TIMEOUT = 60

_FUTURE_ATTACK = re.compile(
    r"\bheart attacks?\b", re.I)
_PREDICTION = re.compile(
    r"\b(?:will|going to|likely|chances?|odds|predict\w*|risk|future|could|expect)\b", re.I)
_CONFIRM_VALUE = re.compile(
    r"\b(?:right|correct|confirm|verify|true|really|was|is|were|reading of)\b", re.I)

_MISSING_GLUCOSE = (
    "The available lipid reports do not include blood sugar (blood glucose), "
    "which measures glucose at the time of testing. HbA1c is a separate test "
    "of average blood sugar over time and is also unavailable."
)


def _compose_tasks(ctx, route, tasks, payload, draft=None):
    """Render independent, checked sections. Never let a rejected draft erase safety advice."""
    message = payload.message
    medication = "medication" in tasks
    sections = [_CHANGE_ADVICE] if medication else []
    if _has_identity_conflict(message, ctx, require_confirmed=True):
        sections.append("Could you confirm whose report you want to discuss?")
        return ReportChatResponse(reply="\n\n".join(sections), is_out_of_scope=False)

    def valid(text, chart=None, claims=()):
        return validate_report_chat_output(
            reply=text, claims=list(claims), chat_context=ctx, message=message,
            history=payload.history, chart=chart).is_valid

    def add(text):
        if text and valid(text):
            sections.append(text)
            return True
        return False

    ids = list(route.parameters)
    params = {p["parameter"]: p for p in ctx["parameters"]}
    latest = ctx["latest_report_status"]
    uncertain = latest.get("chronology_uncertain")
    days = sorted(ctx.get("comparison_dates") or [])
    compare = "compare" in tasks
    if medication and "direction" not in tasks and len(route.dates) < 2:
        # "Change the dose" is not a request for the change in LDL.
        compare = bool(re.search(r"\b(?:compare|versus|trend|since|improved|worsened)\b", message, re.I))
    missing = bool(route.clarification)
    if missing:
        sections.append(route.clarification)
    if "inventory" in tasks and not missing:
        if not add(report_inventory(ctx, route)):
            sections.append("I couldn't verify the report inventory.")
    if "definition" in tasks:
        for pid in ids:
            meaning = (params.get(pid) or {}).get("plain_description", "")
            if pid == "ldl_cholesterol":
                meaning = "LDL carries cholesterol in the blood. " + meaning
            if not add(meaning):
                sections.append("A definition for that test is unavailable.")
    if "education" in tasks and draft and "judgment" not in tasks:
        text = draft.reply.strip()
        if (not draft.is_out_of_scope and not re.search(r"\d|below|chart|graph", text, re.I)
                and valid(text, claims=draft.claims)):
            sections.append(text)
        elif "definition" not in tasks:
            sections.append("The reports alone cannot establish a cause.")
    if "judgment" in tasks:
        sections.append("These tests alone can't tell which month was healthier. "
                        "They measure different blood fats, which can move in different directions.")
    if "glucose" in tasks and not _DIABETES_TESTS.intersection(params):
        sections.append(_MISSING_GLUCOSE)

    show_latest = bool(re.search(r"\b(?:latest|current|newest)\b", message, re.I))
    if compare and not missing and not uncertain:
        if "direction" in tasks and len(route.dates) <= 1 and not route.period:
            # A movement in a named month is relative to its predecessor, never a later upload.
            end = route.dates[0] if route.dates else latest.get("date")
            days = sorted(b["date"] for b in ctx["reports_by_date"]
                          if b.get("date") and end and b["date"] <= end)[-2:]
        elif len(route.dates) == 2 and "verify" in tasks:
            days = sorted(route.dates)
        ctx = {**ctx, "requested_scope": "selected_reports", "requested_parameters": ids,
               "parameters": [dict(p) for p in ctx["parameters"]]}
        apply_scope(ctx, replace(route, scope="selected_reports", dates=tuple(days), period="selected"))
        params = {p["parameter"]: p for p in ctx["parameters"]}

    day = (days[-1] if compare and days and not missing else
           route.dates[0] if len(route.dates) == 1 and not missing else latest.get("date"))
    available = not uncertain and day and (not missing or show_latest)
    compared = set()
    if compare and available and not missing and len(days) >= 2:
        selected = ids or list(params)
        # Summarize a shared extreme only when every scoped test supports it.
        if "judgment" in tasks and not ids and len(selected) > 1 and "hdl_cholesterol" in selected:
            extremes = [params[pid].get("descriptive", {}).get(
                "maximum_dates" if pid == "hdl_cholesterol" else "minimum_dates") for pid in selected]
            if (all(x and x == extremes[0] and len(x) == 1 for x in extremes)
                    and all(not params[pid]["descriptive"]["missing_dates"] for pid in selected)):
                when = date.fromisoformat(extremes[0][0])
                label = when.strftime("%B" if len({d[:4] for d in days}) == 1 else "%B %Y")
                counts = ("zero", "one", "two", "three", "four", "five", "six")
                count = counts[len(selected)-1] if len(selected) <= len(counts) else str(len(selected)-1)
                summary = (f"{label} had the lowest values for {count} measurements and the highest HDL. "
                           "These readings alone cannot establish overall health.")
                if add(summary):
                    compared.update(selected)
        for pid in selected:
            if pid in compared:
                continue
            param = params.get(pid, {})
            facts = param.get("descriptive", {})
            if not facts.get("available"):
                continue
            if "judgment" in tasks and not ids:
                if pid not in ("total_cholesterol", "ldl_cholesterol", "hdl_cholesterol", "triglycerides"):
                    continue
                key = "maximum_dates" if pid == "hdl_cholesterol" else "minimum_dates"
                label = "highest" if key == "maximum_dates" else "lowest"
                dates = ", ".join(date.fromisoformat(d).strftime("%B %Y") for d in facts[key][:2])
                line = f"{param['display_name']} reached its {label} reading in {dates}."
            else:
                line = comparison_lines(ctx, [pid])
            if add(line):
                compared.add(pid)
        if compared and ids and compared != set(ids):
            sections.append("Some requested tests lack comparable readings.")
        if not compared:
            sections.append("I can't verify a change across those reports.")
        elif len(compared) == 1 and "direction" in tasks:
            actual = params[next(iter(compared))]["descriptive"]["overall"]["direction"]
            assumed = ("decreased" if re.search(r"\b(?:down|fell|fallen|decreased|dropped)\b", message, re.I)
                       else "increased")
            if actual != assumed:
                sections.insert(int(medication), "The recorded change differs from that assumption.")
    elif compare and not missing:
        sections.append("I need two readings with clear dates to verify a change.")

    if uncertain and ids:
        sections.append("I can't verify which reading is latest.")
    if available:
        for pid in ids:
            param = params.get(pid, {})
            rows = [r for r in param.get("all_readings", []) if r.get("date") == day]
            if len(rows) != 1 or number(rows[0].get("value")) is None:
                sections.append("I couldn't verify that reading for the requested date.")
                continue
            row = rows[0]
            if "verify" in tasks:
                values = re.findall(r"\b\d{1,3}(?:\.\d+)?\b", re.sub(r"\d{4}-\d\d-\d\d", "", message))
                if len(values) == 1 and len(ids) == 1 and not re.search(r"\b(?:mmol|days?|years?)\b", message, re.I):
                    # Bind the value to the month in the assertion, not the end of the comparison.
                    clause = re.split(r"\b(?:since|versus|compared|compare|and|but)\b", message, flags=re.I)[0]
                    named = [d for d in days if re.search(
                        rf"\b{date.fromisoformat(d):%b}[a-z]*\b", clause, re.I) or d in clause]
                    target = named[0] if len(named) == 1 else day
                    asserted = [r for r in param["all_readings"] if r.get("date") == target]
                    if len(asserted) == 1 and number(asserted[0].get("value")) is not None:
                        match = number(values[0]) == number(asserted[0]["value"])
                        relation = "matches" if match else "differs from"
                        sections.append(f"That value {relation} the {date.fromisoformat(target):%B} report.")
            if pid not in compared:
                snapshot = {**ctx, "latest_report_status": {"date": day}}
                block = format_readings(snapshot, ReadingView(kind="latest", parameters=[pid]))
                if not block or not add(f"{date.fromisoformat(day):%B %d, %Y}\n{block}"):
                    sections.append("I couldn't verify that reading.")
            if tasks & {"interpret", "reference"}:
                flag = reading_status(row)[1]
                info = f"{param['display_name']} is marked {flag.lower()}."
                if pid in compared:
                    info += " The result " + reference_text(row, param.get("unit")) + "."
                add(info)
            if "calculate" in tasks:
                if not add(_distance_line_if_needed(message, ctx, [pid], "")):
                    sections.append("I can't verify the difference from the lab limit.")
    if ctx.get("is_synthetic") and available:
        sections.append("Synthetic software-test results.")
    chart = None
    if "chart" in tasks:
        if available and not missing:
            try:
                chart = build_report_chart(ctx, message=message, reply="\n\n".join(sections),
                                           history=payload.history, llm_chart_request=None)
                if chart and not valid("\n\n".join(sections), chart):
                    chart = None
            except Exception:
                logger.warning("REPORT_CHAT_MULTI_CHART_FAILED")
        if not chart:
            sections.append("I couldn't verify enough data for that chart.")
    if compared and re.search(r"\b(?:improved|better|worsened)\b", message, re.I) and "judgment" not in tasks:
        sections.append("A change in this reading alone doesn't establish overall improvement.")
    reply = "\n\n".join(dict.fromkeys(sections)) or "Which report should I use?"
    if not valid(reply, chart):
        # Check the assembled text too. Retain each independent part that still validates.
        chart = None
        kept = []
        for part in dict.fromkeys(sections):
            if valid("\n\n".join([*kept, part])):
                kept.append(part)
        if len(kept) < len(dict.fromkeys(sections)):
            kept.append("I couldn't verify every requested detail.")
        reply = "\n\n".join(kept) or (_CHANGE_ADVICE if medication else "I couldn't verify those details.")
    return ReportChatResponse(reply=reply, chart=chart, is_out_of_scope=False)


_DISTANCE_REQUEST_RE = re.compile(
    r"\b(?:how\s+far|how\s+much\s+(?:above|below|higher|lower|over|under))\b",
    re.IGNORECASE,
)


def _distance_line_if_needed(
    message: str,
    chat_context: dict[str, Any],
    param_ids: tuple[str, ...] | list[str],
    existing_reply: str,
) -> str:
    if not _DISTANCE_REQUEST_RE.search(message):
        return ""
    latest = chat_context.get("latest_report_status") or {}
    if latest.get("chronology_uncertain") or not chat_context.get("descriptive_allowed"):
        return ""
    ids = list(dict.fromkeys(param_ids))
    if len(ids) != 1:
        return ""
    param = next((p for p in (chat_context.get("parameters") or []) if p.get("parameter") == ids[0]), None)
    if not param:
        return ""
    info = param.get("laboratory_boundary_distance")
    if not info:
        return ""
    mag = info["magnitude"]
    limit = info["limit"]
    position = info["position"]
    unit = "" if param.get("is_dimensionless_ratio") else str(param.get("unit") or "").strip()
    unit_suffix = f" {unit}" if unit else ""
    if position != "equal" and re.search(
        rf"\b{re.escape(mag)}\s*(?:{re.escape(unit)}\s+)?{re.escape(position)}\b",
        existing_reply,
        re.IGNORECASE,
    ):
        return ""
    if position == "equal" and re.search(r"\b(?:matches|equal to|at)\b.*" + re.escape(limit), existing_reply, re.IGNORECASE):
        return ""
    comp_dates = chat_context.get("comparison_dates") or []
    target_day = comp_dates[-1] if comp_dates else latest.get("date")
    rows = [r for r in (param.get("all_readings") or []) if r.get("date") == target_day]
    if len(rows) != 1 or rows[0].get("value") is None:
        return ""
    val = measurement_value(rows[0]["value"])
    if position == "equal":
        return f"{val} matches the {limit}{unit_suffix} limit."
    return f"{val} is {mag}{unit_suffix} {position} the {limit}{unit_suffix} limit."

CHAT_SYSTEM_INSTRUCTIONS = build_report_chat_system_prompt()


def _client() -> AsyncOpenAI:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise HTTPException(
            status_code=503,
            detail="OPENAI_API_KEY is not configured.",
        )
    return AsyncOpenAI(
        api_key=api_key,
        timeout=float(OPENAI_CHAT_TIMEOUT),
        max_retries=0,
    )


def _lookup_cached_summary(
    *,
    analysis_report: dict[str, Any],
    current_user_id: int,
    patient_profile_id: UUID,
    poc: bool,
) -> dict[str, Any] | None:
    scope = (current_user_id, patient_profile_id, None, None, None, poc)
    digest = hashlib.sha256(
        json.dumps(
            analysis_report,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).digest()
    key = (scope, SUMMARY_MODEL, digest)
    cached = _summary_cache.get(key)
    if not cached or cached[0] <= time.monotonic():
        return None
    summary_response = cached[1]
    summary = getattr(summary_response, "summary", None)
    if summary is None:
        return None
    return {
        "headline": summary.headline,
        "overall_overview": summary.overall_overview,
        "questions_for_doctor": list(summary.questions_for_doctor or []),
    }


def _resolve_latest_label_on_date(
    readings: list[dict[str, Any]],
) -> tuple[str | None, list[str], bool]:
    labels = sorted({r["report_label"] for r in readings if r.get("report_label")})
    if len(labels) <= 1:
        return (labels[0] if labels else None), labels, False

    times_by_label: dict[str, set[str | None]] = {label: set() for label in labels}
    for r in readings:
        lbl = r.get("report_label")
        if lbl in times_by_label:
            times_by_label[lbl].add(r.get("sample_collection_time"))

    label_times: list[tuple[str, str]] = []
    for label, times in times_by_label.items():
        if len(times) != 1:
            return None, labels, True
        t = next(iter(times))
        if not t:
            return None, labels, True
        label_times.append((t, label))

    if len({t for t, _ in label_times}) != len(labels):
        return None, labels, True
    winner = max(label_times, key=lambda pair: pair[0])[1]
    return winner, labels, False


_DERIVED_LIPID_PARAMETERS = {
    "non_hdl_cholesterol",
    "total_cholesterol_hdl_ratio",
    "ldl_hdl_ratio",
}
_NORMAL_STATUS_LABELS = {
    "normal",
    "desirable",
    "optimal",
    "acceptable",
    "within reference range",
    "below average risk",
    "n",
}
_ABNORMAL_STATUS_LABELS = {
    "high",
    "very high",
    "borderline high",
    "above desirable",
    "near optimal",
    "low",
    "above reference range",
    "below reference range",
    "abnormal",
    "elevated",
    "average risk",
    "above average risk",
    "h",
    "l",
}
_NOT_EVALUABLE_LABELS = {
    "not_evaluable",
    "unclassified",
    "unknown",
    "unavailable",
    "pending",
}
_RAW_FLAG_MAP = {"h": "High", "l": "Low", "n": "Normal"}
_COMPARISON_TOKEN_RE = re.compile(r"^\s*(<=|>=|<|>)\s*([0-9]+(?:\.[0-9]+)?)\*?(?:\s+(.*))?$")


def _humanize_status_label(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    mapped = _RAW_FLAG_MAP.get(cleaned.lower())
    if mapped:
        return mapped
    return cleaned.replace("_", " ")


def _status_polarity(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    key = raw.strip().lower().replace("_", " ")
    if key in _NORMAL_STATUS_LABELS:
        return "normal"
    if key in _ABNORMAL_STATUS_LABELS:
        return "abnormal"
    return None


def _format_single_bound(expr: str, *, unit: str | None, is_ratio: bool) -> str:
    match = _COMPARISON_TOKEN_RE.match(expr.strip())
    if not match:
        cleaned = expr.strip().rstrip("*")
        if is_ratio:
            cleaned = re.sub(r"\s*ratio\b", "", cleaned, flags=re.IGNORECASE).strip()
            cleaned = re.sub(r"\s*mg/d[lL]\b", "", cleaned).strip()
        return cleaned
    op, num, trailing = match.groups()
    unit_text = ""
    if not is_ratio:
        t = (trailing or "").strip()
        if t and not re.fullmatch(r"ratio", t, flags=re.IGNORECASE):
            unit_text = t
        elif unit and not re.fullmatch(r"ratio", unit.strip(), flags=re.IGNORECASE):
            unit_text = unit.strip()
    num_with_unit = f"{num} {unit_text}".strip()
    if op == "<":
        return f"Below {num_with_unit}"
    if op == "<=":
        return f"{num_with_unit} or below"
    if op == ">":
        return f"Above {num_with_unit}"
    return f"{num_with_unit} or above"


def _format_reference_range_plain(
    raw_range: str | None,
    *,
    unit: str | None,
    is_ratio: bool,
) -> str | None:
    if not isinstance(raw_range, str) or not raw_range.strip():
        return None
    text = raw_range.strip()
    if not re.search(r"\band\b", text, flags=re.IGNORECASE):
        return _format_single_bound(text, unit=unit, is_ratio=is_ratio)

    parts = [p.strip() for p in re.split(r"\band\b", text, flags=re.IGNORECASE) if p.strip()]
    inferred_unit = unit
    if not is_ratio and parts:
        last_match = _COMPARISON_TOKEN_RE.match(parts[-1])
        if last_match and last_match.group(3):
            inferred_unit = last_match.group(3).strip()
    translated = [
        _format_single_bound(part, unit=inferred_unit, is_ratio=is_ratio)
        for part in parts
    ]
    if len(translated) >= 2:
        first = translated[0]
        rest = [t[0].lower() + t[1:] if t else t for t in translated[1:]]
        return " and ".join([first, *rest])
    return translated[0] if translated else None


def _resolve_focus_reference_range(
    row: dict[str, Any],
    *,
    param_unit: str | None,
    is_ratio: bool,
) -> dict[str, Any]:
    lab_status = row.get("laboratory_reference_status")
    lab_text = row.get("laboratory_reference_range")
    lab_list = row.get("laboratory_reference_ranges") or []
    desirable = row.get("configured_desirable_range")

    if lab_status == "reported_range_available" and isinstance(lab_text, str) and lab_text.strip():
        lab_unit = None
        if not is_ratio:
            if lab_list and isinstance(lab_list[0], dict) and lab_list[0].get("unit"):
                lab_unit = str(lab_list[0]["unit"]).strip()
            else:
                lab_unit = param_unit
        formatted = _format_reference_range_plain(lab_text, unit=lab_unit, is_ratio=is_ratio)
        if formatted:
            return {
                "source": "laboratory_reference_range",
                "label": "Laboratory reference range",
                "text": formatted,
                "reliable": True,
            }

    note: str | None = None
    if lab_status == "unit_unknown":
        note = "The laboratory's printed range did not include a unit, so it was not assumed."
    elif lab_status == "unit_incompatible":
        note = "The laboratory's printed range used an incompatible unit, so it was not used."

    if isinstance(desirable, str) and desirable.strip():
        formatted_des = _format_reference_range_plain(
            desirable, unit=param_unit, is_ratio=is_ratio
        )
        if formatted_des:
            result: dict[str, Any] = {
                "source": "general_desirable_range",
                "label": "General desirable range",
                "text": formatted_des,
                "reliable": True,
            }
            if note:
                result["note"] = note
            return result

    fallback: dict[str, Any] = {
        "source": "unavailable",
        "label": "Reference range unavailable.",
        "text": "Reference range unavailable.",
        "reliable": False,
    }
    if note:
        fallback["note"] = note
    return fallback


def _build_focus_areas(
    llm_context: dict[str, Any],
    latest_report_status: dict[str, Any],
) -> dict[str, Any]:
    missing_params = list(latest_report_status.get("missing_parameters") or [])
    if latest_report_status.get("chronology_uncertain"):
        return {
            "status": "chronology_uncertain",
            "report_label": None,
            "date": latest_report_status.get("date"),
            "missing_parameters": missing_params,
            "primary_focus_items": [],
            "related_derived_items": [],
            "all_flagged_parameters": [],
            "combined_findings": [],
            "not_evaluable_parameters": [],
        }

    latest_date = latest_report_status.get("date")
    latest_label = latest_report_status.get("report_label")
    primary_items: list[dict[str, Any]] = []
    derived_items: list[dict[str, Any]] = []
    not_evaluable: list[dict[str, Any]] = []
    selected_param_ids: set[str] = set()
    evaluated_count = 0

    for entry in llm_context.get("parameter_analysis") or []:
        if not isinstance(entry, dict) or not entry.get("parameter"):
            continue
        param_id = entry["parameter"]
        display_name = entry.get("display_name") or param_id
        is_ratio = param_id in RATIO_PARAMETERS
        unit = entry.get("unit")
        is_derived_param = param_id in _DERIVED_LIPID_PARAMETERS
        plain_desc = PLAIN_LANGUAGE_GLOSSARY.get(
            param_id, entry.get("description") or display_name
        )
        matching_rows = [
            row
            for row in (entry.get("historical_readings") or [])
            if isinstance(row, dict)
            and row.get("date") == latest_date
            and (latest_label is None or row.get("report_label") == latest_label)
        ]
        if not matching_rows:
            continue
        selected_param_ids.add(param_id)
        row = matching_rows[-1]
        raw_cls = row.get("classification")
        cls_status = row.get("classification_status")
        cls_str = str(raw_cls).strip().lower() if raw_cls is not None else ""
        cls_status_str = str(cls_status).strip().lower() if cls_status is not None else ""
        value_display = _format_measurement(row.get("value"), unit, is_ratio=is_ratio) or str(
            row.get("value")
        )

        if (
            raw_cls is None
            or cls_str in _NOT_EVALUABLE_LABELS
            or cls_status_str in _NOT_EVALUABLE_LABELS
        ):
            not_evaluable.append(
                {
                    "parameter": param_id,
                    "display_name": display_name,
                    "value": value_display,
                    "status": "Not classified",
                }
            )
            continue

        evaluated_count += 1
        lab_status_raw = row.get("reported_status")
        lab_status_label = _humanize_status_label(lab_status_raw)
        eng_polarity = _status_polarity(raw_cls)
        lab_polarity = _status_polarity(lab_status_raw)
        has_conflict = (
            (eng_polarity is not None and lab_polarity is not None and eng_polarity != lab_polarity)
            or (row.get("requires_attention") is False and lab_polarity == "abnormal")
            or (row.get("requires_attention") is True and lab_polarity == "normal")
        )
        is_flagged = row.get("requires_attention") is True or has_conflict
        if not is_flagged:
            continue

        is_derived = is_derived_param or row.get("result_origin") == "reported_calculation"
        item: dict[str, Any] = {
            "parameter": param_id,
            "display_name": display_name,
            "value": value_display,
            "is_dimensionless_ratio": is_ratio,
            "is_derived": is_derived,
            "status": str(raw_cls),
            "reference_range": _resolve_focus_reference_range(
                row, param_unit=unit, is_ratio=is_ratio
            ),
            "plain_description": plain_desc,
        }
        if lab_status_label:
            item["lab_reported_status"] = lab_status_label
        if has_conflict:
            item["classification_conflict"] = True
        if row.get("attention_reason"):
            item["attention_reason"] = row["attention_reason"]
        if is_derived:
            derived_items.append(item)
        else:
            primary_items.append(item)

    combined_latest: list[dict[str, Any]] = []
    for row in (llm_context.get("combined_abnormalities") or {}).get("latest_report") or []:
        params = list(row.get("participating_parameters") or []) if isinstance(row, dict) else []
        if (
            isinstance(row, dict)
            and row.get("date") == latest_date
            and row.get("evaluation_status") == "matched"
            and row.get("finding")
            and params
            and all(p in selected_param_ids for p in params)
        ):
            combined_latest.append(
                {
                    "parameters": params,
                    "finding": row["finding"],
                }
            )

    all_flagged = [it["display_name"] for it in primary_items] + [
        it["display_name"] for it in derived_items
    ]
    if all_flagged:
        status = "findings_identified"
    elif evaluated_count == 0 or not_evaluable:
        status = "insufficient_data"
    else:
        status = "no_flagged_findings"

    return {
        "status": status,
        "report_label": latest_label,
        "date": latest_date,
        "missing_parameters": missing_params,
        "primary_focus_items": primary_items,
        "related_derived_items": derived_items,
        "all_flagged_parameters": all_flagged,
        "combined_findings": combined_latest,
        "not_evaluable_parameters": not_evaluable,
    }


def _build_reports_by_date(
    llm_context: dict[str, Any],
) -> list[dict[str, Any]]:
    by_date: dict[str, dict[str, Any]] = {}
    for entry in llm_context.get("parameter_analysis") or []:
        if not isinstance(entry, dict) or not entry.get("parameter"):
            continue
        param_id = entry["parameter"]
        display_name = entry.get("display_name") or param_id
        is_ratio = param_id in RATIO_PARAMETERS
        unit = entry.get("unit")
        for row in entry.get("historical_readings") or []:
            if not isinstance(row, dict):
                continue
            day = row.get("date") or "unknown_date"
            bucket = by_date.setdefault(
                day,
                {
                    "date": day,
                    "readings": [],
                    "combined_flags": [],
                },
            )
            item: dict[str, Any] = {
                "parameter": param_id,
                "report_label": row.get("report_label"),
                "display_name": display_name,
                "value": _format_measurement(
                    row.get("value"), unit, is_ratio=is_ratio
                )
                or str(row.get("value")),
                "is_dimensionless_ratio": is_ratio,
                "classification": row.get("classification")
                or row.get("classification_status"),
                "requires_attention": row.get("requires_attention"),
            }
            for opt_key in (
                "classification_status",
                "date_basis",
                "report_date",
                "sample_collection_date",
                "sample_collection_time",
                "laboratory_reference_range",
                "laboratory_reference_status",
                "reported_status",
                "configured_desirable_range",
                "configured_reference_range",
            ):
                if row.get(opt_key) is not None and row.get(opt_key) != "":
                    item[opt_key] = row[opt_key]
            bucket["readings"].append(item)

    combined = llm_context.get("combined_abnormalities") or {}
    for row in combined.get("historical_matched") or []:
        if not isinstance(row, dict):
            continue
        day = row.get("date")
        if day and day in by_date:
            by_date[day]["combined_flags"].append(
                {
                    "rule_id": row.get("rule_id"),
                    "label": row.get("label"),
                    "parameters": list(row.get("parameters") or []),
                }
            )

    ordered_dates = sorted(
        by_date.keys(),
        key=lambda d: (d == "unknown_date", d),
    )
    has_unknown_date = "unknown_date" in by_date
    reports: list[dict[str, Any]] = []
    for index, day in enumerate(ordered_dates, start=1):
        entry = by_date[day]
        labels = sorted(
            {r["report_label"] for r in entry["readings"] if r.get("report_label")}
        )
        if len(labels) > 1:
            entry["has_multiple_reports"] = True
            entry["report_labels"] = labels
        is_last = index == len(ordered_dates)
        _, _, same_day_uncertain = _resolve_latest_label_on_date(entry["readings"])
        is_latest = (
            is_last
            and day != "unknown_date"
            and not has_unknown_date
            and not same_day_uncertain
        )
        reports.append(
            {
                "report_sequence": index,
                "is_first_report": index == 1 and not has_unknown_date and day != "unknown_date",
                "is_latest_report": is_latest,
                **entry,
            }
        )
    return reports


def _missing_param_ids(global_missing_parameters: list[Any]) -> list[str]:
    ids: list[str] = []
    for entry in global_missing_parameters:
        pid = entry.get("parameter") if isinstance(entry, dict) else entry
        if isinstance(pid, str) and pid and pid not in ids:
            ids.append(pid)
    return ids


def _build_latest_report_status(
    reports_by_date: list[dict[str, Any]],
    parameters: list[dict[str, Any]],
    global_missing_parameters: list[Any],
    analysis_period: dict[str, Any] | None,
) -> dict[str, Any]:
    global_missing_ids = _missing_param_ids(global_missing_parameters)
    has_unknown = any(bucket.get("date") == "unknown_date" for bucket in reports_by_date)
    dated_buckets = [b for b in reports_by_date if b.get("date") != "unknown_date"]
    period_latest_date = (analysis_period or {}).get("latest_report_date")

    if not dated_buckets:
        return {
            "chronology_uncertain": True,
            "report_label": None,
            "date": None,
            "date_basis": None,
            "missing_parameters": global_missing_ids,
        }

    latest_bucket = dated_buckets[-1]
    latest_date = latest_bucket.get("date")
    winner_label, labels, same_day_uncertain = _resolve_latest_label_on_date(
        latest_bucket.get("readings") or []
    )
    chronology_uncertain = (
        has_unknown or same_day_uncertain or period_latest_date is None
    )

    if chronology_uncertain:
        status: dict[str, Any] = {
            "chronology_uncertain": True,
            "report_label": None,
            "date": latest_date if not has_unknown else None,
            "date_basis": None,
            "missing_parameters": global_missing_ids,
        }
        if len(labels) > 1 and not has_unknown:
            status["distinct_report_labels_on_latest_date"] = labels
        return status

    selected_readings = [
        r
        for r in (latest_bucket.get("readings") or [])
        if winner_label is None or r.get("report_label") == winner_label
    ]
    date_bases = {r.get("date_basis") for r in selected_readings if r.get("date_basis")}
    report_dates = {
        r.get("report_date") for r in selected_readings if r.get("report_date")
    }
    collection_dates = {
        r.get("sample_collection_date")
        for r in selected_readings
        if r.get("sample_collection_date")
    }
    present_params = {r.get("parameter") for r in selected_readings if r.get("parameter")}
    missing_from_latest: list[str] = []
    for p in parameters:
        pid = p.get("parameter")
        if pid and pid not in present_params and pid not in missing_from_latest:
            missing_from_latest.append(pid)
    for pid in global_missing_ids:
        if pid not in present_params and pid not in missing_from_latest:
            missing_from_latest.append(pid)

    status = {
        "chronology_uncertain": False,
        "report_label": winner_label,
        "date": latest_date,
        "date_basis": next(iter(date_bases)) if len(date_bases) == 1 else None,
        "missing_parameters": missing_from_latest,
    }
    if len(report_dates) == 1:
        status["report_date"] = next(iter(report_dates))
    if len(collection_dates) == 1:
        status["sample_collection_date"] = next(iter(collection_dates))
    if len(labels) > 1:
        status["distinct_report_labels_on_latest_date"] = labels
    return status


def _build_last_3_months_snapshot(
    db: Session,
    *,
    current_user_id: int,
    patient_profile_id: UUID,
    latest_report_date_str: str | None,
    all_total_reports: int,
    poc: bool,
) -> dict[str, Any] | None:
    if not latest_report_date_str:
        return None
    try:
        latest_day = date.fromisoformat(latest_report_date_str)
    except ValueError:
        return None

    start_day = latest_day - timedelta(days=90)
    window_report = run_patient_hybrid_analysis(
        db=db,
        current_user_id=current_user_id,
        patient_profile_id=patient_profile_id,
        start_date=start_day,
        end_date=latest_day,
        poc=poc,
    )
    window_ctx = window_report.get("llm_context") or {}
    window_period = window_ctx.get("analysis_period") or {}
    window_total = window_period.get("total_reports") or 0
    if (
        window_total == 0
        or window_total == all_total_reports
        or window_report.get("analysis_status") not in ("completed", "partial")
    ):
        return None

    compact = build_summary_llm_context(window_ctx)
    param_trends = []
    for param in compact.get("parameters") or []:
        param_trends.append(
            {
                "parameter": param["parameter"],
                "display_name": param["display_name"],
                "first": param.get("first"),
                "latest": param.get("latest"),
                "overall_change": param.get("overall_change"),
                "overall_direction": param.get("overall_direction"),
                "trend_pattern": param.get("trend_pattern"),
            }
        )
    return {
        "window_label": "Last 3 months (90 days ending at latest report date)",
        "start_date": start_day.isoformat(),
        "end_date": latest_day.isoformat(),
        "reports_in_window": window_total,
        "overall_summary": compact.get("overall_summary"),
        "parameters": param_trends,
    }


def _build_doctor_topics(compact_context: dict[str, Any]) -> list[str]:
    topics: list[str] = []
    for param in compact_context.get("parameters") or []:
        if param.get("requires_attention") is True:
            latest = param.get("latest") or {}
            unit = param.get("unit")
            is_ratio = bool(param.get("is_dimensionless_ratio"))
            val = _format_measurement(latest.get("value"), unit, is_ratio=is_ratio)
            cls_label = latest.get("classification") or "flagged"
            topics.append(
                f"Review {param['display_name']} ({val or 'latest reading'}, {cls_label}) "
                f"relative to your personal health history."
            )
    for group in compact_context.get("combined_findings") or []:
        if group.get("latest_evaluation_status") == "matched":
            names = ", ".join(group.get("parameter_display_names") or [])
            if names:
                topics.append(
                    f"Ask how the combined pattern involving {names} affects follow-up testing."
                )
    if not topics:
        topics.append(
            "Confirm when your next routine lab check should be scheduled based on your overall health."
        )
    return topics[:4]


def build_report_chat_context(
    analysis_report: dict[str, Any],
    *,
    last_3_months_snapshot: dict[str, Any] | None = None,
    cached_summary: dict[str, Any] | None = None,
    profile_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build de-identified grounded context preserving every report date & statistic."""
    llm_context = analysis_report.get("llm_context") or {}
    compact = build_summary_llm_context(llm_context)
    raw_by_param = {
        entry["parameter"]: entry
        for entry in (llm_context.get("parameter_analysis") or [])
        if isinstance(entry, dict) and entry.get("parameter")
    }
    compact_by_param = {
        entry["parameter"]: entry
        for entry in (compact.get("parameters") or [])
        if isinstance(entry, dict) and entry.get("parameter")
    }

    parameters: list[dict[str, Any]] = []
    for param_id, raw in raw_by_param.items():
        total = raw.get("total_readings") or 0
        if total == 0:
            continue
        is_ratio = param_id in RATIO_PARAMETERS
        unit = raw.get("unit")
        comp = compact_by_param.get(param_id) or {}
        raw_timeline = sorted(
            [row for row in (raw.get("historical_readings") or []) if isinstance(row, dict)],
            key=lambda row: row.get("date") or "",
        )
        all_readings = []
        for row in raw_timeline:
            reading_item: dict[str, Any] = {
                "date": row.get("date"),
                "date_basis": row.get("date_basis"),
                "report_label": row.get("report_label"),
                "report_date": row.get("report_date"),
                "sample_collection_date": row.get("sample_collection_date"),
                "sample_collection_time": row.get("sample_collection_time"),
                "value": measurement_value(row["value"]) if row.get("value") is not None else None,
                "unit": row.get("unit"),
                "comparison_allowed": row.get("comparison_allowed") is not False,
                "test_date": row.get("test_date"),
                "critical_verified": (
                    row.get("critical_verified") is True
                    and (analysis_report.get("data_quality") or {}).get("clinical_analysis_allowed") is True
                ),
                "result_origin": row.get("result_origin"),
                "classification": row.get("classification")
                or row.get("classification_status"),
                "classification_status": row.get("classification_status"),
                "requires_attention": row.get("requires_attention"),
            }
            if row.get("applicability_reason"):
                reading_item["applicability_reason"] = row["applicability_reason"]
            if row.get("rule_context"):
                reading_item["rule_context"] = row["rule_context"]
            if row.get("laboratory_reference_range"):
                reading_item["laboratory_reference_range"] = row["laboratory_reference_range"]
            if row.get("laboratory_reference_status"):
                reading_item["laboratory_reference_status"] = row["laboratory_reference_status"]
            if row.get("reported_status"):
                reading_item["reported_status"] = row["reported_status"]
            if row.get("warnings"):
                reading_item["warnings"] = list(row["warnings"])
            all_readings.append(reading_item)

        stats_raw = raw.get("descriptive_statistics") or {}
        parameters.append(
            {
                "parameter": param_id,
                "display_name": raw.get("display_name") or param_id,
                "description": raw.get("description"),
                "plain_description": plain_description(
                    param_id, comp.get("plain_description")
                    or PLAIN_LANGUAGE_GLOSSARY.get(param_id, raw.get("description") or ""),
                ),
                "unit": unit,
                "is_dimensionless_ratio": is_ratio,
                "higher_is_better": HIGHER_IS_BETTER.get(
                    param_id, raw.get("direction_toward_preferred_range") == "Increasing"
                ),
                "requires_attention": raw.get("requires_attention"),
                "current_classification": raw.get("current_classification")
                or raw.get("classification_status"),
                "configured_desirable_range": raw.get("configured_desirable_range"),
                "configured_reference_range": raw.get("configured_reference_range"),
                "total_readings": total,
                "supplied_observations": raw.get("supplied_observations"),
                "excluded_observations": raw.get("excluded_observations"),
                "availability_status": raw.get("availability_status"),
                "chronological_status": raw.get("chronological_status"),
                "duration_days": raw.get("duration_days"),
                "rate_per_30_days": raw.get("rate_per_30_days"),
                "overall_direction": raw.get("overall_direction"),
                "trend_pattern": raw.get("trend_pattern"),
                "story_focus": comp.get("story_focus"),
                "first": comp.get("first"),
                "previous": comp.get("previous"),
                "latest": comp.get("latest")
                or {
                    "value": _format_num(_latest_summary_reading(raw), is_ratio=is_ratio),
                    "date": raw.get("latest_reading_date"),
                    "classification": raw.get("current_classification")
                    or raw.get("classification_status"),
                },
                "recent_change": comp.get("recent_change"),
                "overall_change": comp.get("overall_change"),
                "descriptive_statistics": {
                    "minimum": _format_num(stats_raw.get("minimum"), is_ratio=is_ratio),
                    "maximum": _format_num(stats_raw.get("maximum"), is_ratio=is_ratio),
                    "mean": _format_num(stats_raw.get("mean"), is_ratio=is_ratio),
                    "median": _format_num(stats_raw.get("median"), is_ratio=is_ratio),
                },
                "all_readings": all_readings,
                "limitations": comp.get("limitations") or [],
            }
        )

    doctor_questions = (
        cached_summary.get("questions_for_doctor")
        if cached_summary and cached_summary.get("questions_for_doctor")
        else _build_doctor_topics(compact)
    )

    reports_by_date = _build_reports_by_date(llm_context)
    global_missing_parameters = compact.get("missing_parameters") or []
    latest_report_status = _build_latest_report_status(
        reports_by_date,
        parameters,
        global_missing_parameters,
        compact.get("analysis_period"),
    )
    focus_areas = _build_focus_areas(llm_context, latest_report_status)

    payload: dict[str, Any] = {
        "is_synthetic": llm_context.get("is_synthetic") is True,
        "analysis_period": compact.get("analysis_period"),
        "patient_context": compact.get("patient_context"),
        "profile_context": (
            {
                "relationship": profile_context.get("relationship"),
                "is_linked_to_current_user": profile_context.get(
                    "is_linked_to_current_user"
                ),
            }
            if profile_context is not None
            else {"relationship": None, "is_linked_to_current_user": None}
        ),
        "overall_summary": compact.get("overall_summary"),
        "parameters": parameters,
        "missing_parameters": global_missing_parameters,
        "latest_report_status": latest_report_status,
        "focus_areas": focus_areas,
        "reports_by_date": reports_by_date,
        "combined_findings": compact.get("combined_findings") or [],
        "doctor_discussion_topics": doctor_questions,
        "warnings": list(llm_context.get("warnings") or []),
        "limitations": list(llm_context.get("limitations") or []),
    }
    if last_3_months_snapshot is not None:
        payload["last_3_months_snapshot"] = last_3_months_snapshot
    if cached_summary:
        payload["cached_summary_notes"] = {
            "headline": cached_summary.get("headline"),
            "overall_overview": cached_summary.get("overall_overview"),
        }
    quality = analysis_report.get("data_quality") or {}
    status = quality.get("analytical_validation_status")
    # Only vetted report-chat sources and the existing simple arithmetic scope.
    payload["descriptive_allowed"] = (
        quality.get("calculation_validation_status") == "validated"
        and not quality.get("verification_errors")
        and quality.get("descriptive_comparison_allowed") is not False
        and ((status == "validated_for_report_display" and llm_context.get("ready_for_report_chat") is True)
             or (status == "validated_for_poc" and llm_context.get("ready_for_synthetic_llm_test") is True)
             or (status == "validated" and quality.get("clinical_analysis_allowed") is True))
    )
    payload["clinical_analysis_allowed"] = quality.get("clinical_analysis_allowed") is True
    if status == "validated_for_report_display" and llm_context.get("reported_values_only") is True:
        payload["reported_values_only"] = True
    apply_scope(payload)
    return payload


def reported_values_answer(context, route, tasks) -> tuple[str, str]:
    """Answer from selected report rows, with no model call or clinical inference."""
    if route.clarification:
        return route.clarification, "clarification"
    if route.intent == "metadata":
        return report_inventory(context, route), "report_answer"
    if "glucose" in tasks:
        return _MISSING_GLUCOSE, "unavailable"
    if route.ambiguous or route.scope == "unspecified":
        return "Which lab reading or report date would you like to review?", "clarification"

    parameters = {p["parameter"]: p for p in context["parameters"]}
    ids = route.parameters or tuple(parameters)
    if any(pid not in parameters for pid in ids):
        return "That reading is unavailable in these reports.", "unavailable"
    if route.scope == "general_knowledge":
        return "\n".join(
            f"**{parameters[pid]['display_name']}** — {parameters[pid]['description']}"
            for pid in ids
        ), "report_answer"
    latest = context["latest_report_status"]
    if latest.get("chronology_uncertain"):
        return "Which exact report date would you like to review?", "clarification"

    if "compare" in tasks:
        answer = comparison_lines(context, ids)
        if not answer:
            return "I couldn't compare those readings. Which report date should I show?", "clarification"
    else:
        day = route.dates[0] if route.dates else latest.get("date")
        if not day or (route.scope == "previous_report" and not route.dates):
            return "I couldn't identify that report date.", "unavailable"
        lines = [f"**Reported readings for {date.fromisoformat(day):%b %d, %Y}**"]
        for pid in ids:
            parameter = parameters[pid]
            rows = [r for r in parameter["all_readings"] if r["date"] == day]
            if len(rows) > 1:
                return "Which report on that date would you like to review?", "clarification"
            value = "Unavailable"
            if rows:
                row = rows[0]
                value = str(row["value"])
                if not parameter["is_dimensionless_ratio"]:
                    value += f" {row['unit']}"
                if "reference" in tasks and row.get("laboratory_reference_status") == "reported_range_available":
                    value += f" (lab reference: {row['laboratory_reference_range']})"
            lines.append(f"- **{parameter['display_name']}** — {value}")
        answer = "\n".join(lines)
    if tasks & {"interpret", "judgment", "education", "calculate", "reference"}:
        answer += "\n\nThese are the recorded values. A clinician can interpret them in context."
    return answer, "report_answer"


def build_suggested_questions(
    chat_context: dict[str, Any],
    *,
    message: str = "",
    reply: str = "",
    history: list[ChatHistoryMessage] | tuple[ChatHistoryMessage, ...] = (),
    is_out_of_scope: bool = False,
    is_urgent: bool = False,
    is_boundary_refusal: bool = False,
) -> list[str]:
    """Generate 0–3 short, context-aware follow-up suggestions without extra LLM calls."""
    return build_context_aware_suggestions(
        chat_context,
        message=message,
        reply=reply,
        history=history,
        is_out_of_scope=is_out_of_scope,
        is_urgent=is_urgent,
        is_boundary_refusal=is_boundary_refusal,
    )


def _load_authorized_profile_context(
    db: Session | None,
    *,
    current_user_id: int,
    patient_profile_id: UUID,
) -> dict[str, Any]:
    """Verify ownership and return non-identifying relationship metadata only."""
    if db is None:
        return {"relationship": None, "is_linked_to_current_user": None}
    patient = db.scalar(
        select(PatientProfile)
        .join(CareGroup, PatientProfile.care_group_id == CareGroup.id)
        .where(
            PatientProfile.id == patient_profile_id,
            CareGroup.owner_user_id == current_user_id,
        )
    )
    if patient is None:
        raise HTTPException(
            status_code=404,
            detail="Patient profile not found.",
        )
    raw_rel = getattr(patient, "relationship_type", None)
    rel = raw_rel.strip().lower() if isinstance(raw_rel, str) and raw_rel.strip() else None
    linked_uid = getattr(patient, "linked_user_id", None)
    return {
        "relationship": rel,
        "is_linked_to_current_user": bool(
            linked_uid is not None and linked_uid == current_user_id
        ),
    }


def _ensure_patient_owned(
    db: Session | None,
    *,
    current_user_id: int,
    patient_profile_id: UUID,
) -> None:
    """Verify patient profile ownership without retrieving laboratory reports."""
    _load_authorized_profile_context(
        db,
        current_user_id=current_user_id,
        patient_profile_id=patient_profile_id,
    )


async def _call_chat_llm(
    *,
    chat_context: dict[str, Any],
    message: str,
    history: list[ChatHistoryMessage],
    modules: frozenset[str] | None = None,
) -> LLMReportChatOutput:
    client = _client()
    context_json = json.dumps(chat_context, ensure_ascii=False, separators=(",", ":"))
    system_prompt = (
        f"{build_report_chat_system_prompt(modules)}\n\n"
        f"REPORT_CONTEXT (JSON):\n{context_json}"
    )

    input_messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for item in history[-6:]:
        input_messages.append({"role": item.role, "content": item.content})
    input_messages.append({"role": "user", "content": message})

    request_kwargs: dict[str, Any] = {
        "model": CHAT_MODEL,
        "input": input_messages,
        "text_format": LLMReportChatOutput,
        "temperature": CHAT_TEMPERATURE,
    }

    started = time.monotonic()
    try:
        try:
            response = await parse_with_retry(
                client,
                budget=OPENAI_CHAT_TIMEOUT,
                first_timeout=35,
                **request_kwargs,
            )
        except BadRequestError as exc:
            if "temperature" not in str(exc).casefold():
                logger.warning(
                    "REPORT_CHAT_BAD_REQUEST model=%s status=%s error=%s",
                    CHAT_MODEL,
                    getattr(exc, "status_code", None),
                    str(exc)[:300],
                )
                raise
            logger.warning(
                "REPORT_CHAT_TEMPERATURE_OMITTED model=%s error=%s",
                CHAT_MODEL,
                exc,
            )
            request_kwargs.pop("temperature", None)
            response = await parse_with_retry(
                client,
                budget=OPENAI_CHAT_TIMEOUT,
                first_timeout=35,
                **request_kwargs,
            )
    except HTTPException:
        raise
    except (TimeoutError, APITimeoutError) as exc:
        logger.warning("REPORT_CHAT_TIMEOUT model=%s", CHAT_MODEL)
        raise HTTPException(
            status_code=504,
            detail="Report assistant timed out. Please try again.",
        ) from exc
    except Exception as exc:
        logger.exception("REPORT_CHAT_FAILED model=%s", CHAT_MODEL)
        raise HTTPException(
            status_code=502,
            detail="Unable to generate a response right now. Please try again.",
        ) from exc

    elapsed_ms = int((time.monotonic() - started) * 1000)
    usage = getattr(response, "usage", None)
    in_tok = getattr(usage, "input_tokens", None)
    out_tok = getattr(usage, "output_tokens", None)
    parsed = getattr(response, "output_parsed", None)
    if parsed is None:
        raw_text = getattr(response, "output_text", None)
        if raw_text:
            try:
                parsed = LLMReportChatOutput.model_validate_json(raw_text)
            except Exception as exc:
                logger.warning(
                    "REPORT_CHAT_PARSE_FAILED model=%s elapsed_ms=%s error=%s",
                    CHAT_MODEL,
                    elapsed_ms,
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=502,
                    detail="Report assistant returned an invalid structured response.",
                ) from exc
        else:
            logger.warning(
                "REPORT_CHAT_EMPTY_OUTPUT model=%s elapsed_ms=%s",
                CHAT_MODEL,
                elapsed_ms,
            )
            raise HTTPException(
                status_code=502,
                detail="Report assistant returned an empty response.",
            )
    logger.info(
        "REPORT_CHAT_LLM_DIAG model=%s elapsed_ms=%s input_tokens=%s output_tokens=%s claims=%s chart_req=%s",
        CHAT_MODEL,
        elapsed_ms,
        in_tok,
        out_tok,
        len(parsed.claims),
        parsed.chart_request.kind,
    )
    return parsed


def load_patient_chat_context(
    db: Session,
    *,
    current_user_id: int,
    patient_profile_id: UUID,
    poc: bool = False,
    selected_day: date | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Fetch owner-authorized PostgreSQL reports, run Hybrid Engine, and build chat context."""
    profile_context = _load_authorized_profile_context(
        db,
        current_user_id=current_user_id,
        patient_profile_id=patient_profile_id,
    )
    analysis_report = run_patient_hybrid_analysis(
        db=db,
        current_user_id=current_user_id,
        patient_profile_id=patient_profile_id,
        poc=poc,
        start_date=selected_day, end_date=selected_day,
    )
    FinalAnalyticalReport.model_validate(analysis_report)

    analysis_ctx = analysis_report.get("analysis_context") or {}
    if (analysis_ctx.get("total_reports") or 0) == 0:
        raise HTTPException(
            status_code=404,
            detail=(
                "I couldn't find any available blood reports for this profile. "
                "You can upload a report to ask about your results."
            ),
        )

    llm_context = analysis_report.get("llm_context") or {}
    ready_synthetic = llm_context.get("ready_for_synthetic_llm_test") is True
    ready_patient = llm_context.get("ready_for_patient_facing_llm") is True
    analysis_status = analysis_report.get("analysis_status", "blocked")
    if analysis_status in ("blocked", "invalid", "not_configured") or not (
        ready_synthetic or ready_patient or llm_context.get("ready_for_report_chat") is True
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Your report is available, but its results haven't been verified "
                "for interpretation yet."
            ),
        )

    latest_date_str = (llm_context.get("analysis_period") or {}).get("latest_report_date")
    last_3_months = None if selected_day else _build_last_3_months_snapshot(
        db,
        current_user_id=current_user_id,
        patient_profile_id=patient_profile_id,
        latest_report_date_str=latest_date_str,
        all_total_reports=analysis_ctx.get("total_reports") or 0,
        poc=poc,
    )
    cached_summary = _lookup_cached_summary(
        analysis_report=analysis_report,
        current_user_id=current_user_id,
        patient_profile_id=patient_profile_id,
        poc=poc,
    )

    chat_context = build_report_chat_context(
        analysis_report,
        last_3_months_snapshot=last_3_months,
        cached_summary=cached_summary,
        profile_context=profile_context,
    )
    suggestions = build_suggested_questions(chat_context)
    return chat_context, suggestions


def _optional_closing(intent: str, reply: str, closing: str) -> str:
    """Omit only a repeated, generic doctor/history note, never specific advice."""
    if intent not in {"overview", "priority", "simplify"} or not closing:
        return closing
    referrals = {"doctor", "clinician"}
    if not referrals.intersection(re.findall(r"\w+", reply.casefold())):
        return closing
    # Restrict removal to neutral language. Any test, symptom, action, negation,
    # number, question or other detail keeps the entire closing intact.
    words = set(re.findall(r"\w+", closing.casefold()))
    generic = {
        "he", "she", "his", "her", "you", "your", "their", "doctor", "clinician",
        "can", "interpret", "understand", "review", "consider", "put", "in", "context",
        "with", "alongside", "health", "medical", "history", "this", "these", "the",
        "result", "results", "report", "findings",
    }
    if words & referrals and "history" in words and words <= generic and "?" not in closing:
        return ""
    return closing


async def ask_report_assistant(
    *,
    db: Session,
    current_user_id: int,
    payload: ReportChatRequest,
    user_phone_number: str | None = None,
) -> ReportChatResponse:
    """Handle one strictly report-scoped chat turn for an authenticated patient profile."""
    emergency_reply = _detect_current_emergency(
        payload.message,
        user_phone_number=user_phone_number,
    )
    if emergency_reply:
        await run_in_threadpool(
            _ensure_patient_owned,
            db,
            current_user_id=current_user_id,
            patient_profile_id=payload.patient_profile_id,
        )
        if db is not None:
            await run_in_threadpool(db.close)
        return ReportChatResponse(
            reply=emergency_reply,
            suggested_questions=[],
            is_out_of_scope=False,
            is_urgent=True,
        )

    social_reply = _detect_social_reply(payload.message)
    if social_reply:
        await run_in_threadpool(
            _ensure_patient_owned,
            db,
            current_user_id=current_user_id,
            patient_profile_id=payload.patient_profile_id,
        )
        if db is not None:
            await run_in_threadpool(db.close)
        return ReportChatResponse(
            reply=social_reply,
            suggested_questions=[],
            is_out_of_scope=False,
        )

    options = dict(current_user_id=current_user_id, patient_profile_id=payload.patient_profile_id,
                   poc=payload.poc)
    try:
        chat_context, _ = await run_in_threadpool(load_patient_chat_context, db, **options)
        route = resolve_report_intent(payload.message, chat_context, payload.history)
        tasks = requested_tasks(payload.message, route, medication=_medication_decision(payload.message))
        if "medication" in tasks:
            if len(tasks) == 1:
                return ReportChatResponse(reply=_CHANGE_ADVICE, is_out_of_scope=False)
            return _compose_tasks(chat_context, route, tasks, payload)
        boundary_reply = _medical_boundary_reply(payload.message, chat_context)
        if boundary_reply:
            return ReportChatResponse(reply=boundary_reply, is_out_of_scope=False)

        if chat_context.get("reported_values_only"):
            if "compare" in tasks:
                apply_scope(chat_context, route, payload.message, _extract_lookback_days(payload.message))
            reply, kind = reported_values_answer(chat_context, route, tasks)
            return ReportChatResponse(reply=reply, is_out_of_scope=kind == "out_of_scope")

        available_count = chat_context["analysis_period"]["total_reports"]
        if route.clarification and tasks & {"definition", "chart", "glucose"}:
            return _compose_tasks(chat_context, route, tasks, payload)
        if route.clarification:
            return ReportChatResponse(reply=route.clarification, is_out_of_scope=False)
        if "direction" in tasks and route.scope == "specific_report" and route.dates:
            route = replace(route, scope="selected_reports", modules=route.modules | {"multiple_report"})
        if route.scope in {"specific_report", "previous_report"} and route.dates:
            # Reuse the authorized date filter for the entire pipeline, including
            # deterministic reading blocks, validation, charts and fallbacks.
            day = route.dates[0]
            try:
                chat_context, _ = await run_in_threadpool(
                    load_patient_chat_context, db, selected_day=date.fromisoformat(day), **options)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                return ReportChatResponse(reply="I couldn't locate that report.", is_out_of_scope=False)
            if (chat_context["analysis_period"]["total_reports"] != 1
                    or chat_context["latest_report_status"]["date"] != day
                    or chat_context["latest_report_status"]["chronology_uncertain"]):
                return ReportChatResponse(reply="Which exact report do you mean?", is_out_of_scope=False)
    finally:
        if db is not None:
            await run_in_threadpool(db.close)

    chat_context["available_report_count"] = available_count
    if route.scope in {"specific_report", "previous_report"} and route.dates:
        chat_context["scope_guidance"] = (
            "The analysis period counts selected reports only. Use available_report_count "
            "for the full inventory. Correct mistaken values directly.")
    if route.intent == "metadata":
        # Use the ordinary validation path without asking the model for measurements.
        llm_output = LLMReportChatOutput(
            reply=report_inventory(chat_context, route), is_out_of_scope=False, follow_ups=[])
    else:
        if route.modules:
            chat_context = {**chat_context, "requested_scope": route.scope,
                            "requested_dates": route.dates, "requested_parameters": route.parameters,
                            "include_report_inventory": route.metadata}
        if "multiple_report" in route.modules:
            apply_scope(chat_context, route, payload.message, _extract_lookback_days(payload.message))
            chat_context["comparison_guidance"] = (
                "Use descriptive facts only within comparison_dates. Signed change is later minus earlier. "
                "For difference claims use magnitude with direction, or signed change without direction. "
                "Describe consecutive observations including reversals and missing dates. "
                "Do not infer clinical improvement, causes, health rankings or events between samples. "
                "Do not repeat prior-turn full-report summaries or server-rendered comparison lines, "
                "and never claim a loaded report is unavailable."
            )
        if _DISTANCE_REQUEST_RE.search(payload.message):
            chat_context["answer_guidance"] = (
                "State the parameter's plain meaning if asked, and do not contradict or repeat "
                "the server-rendered reading or laboratory_boundary_distance line."
            )
        if len(tasks) > 1:
            chat_context["requested_tasks"] = sorted(tasks)
        llm_output = await _call_chat_llm(
            chat_context=model_context(chat_context), message=payload.message,
            history=payload.history, modules=route.modules,
        )
    if llm_output.is_urgent:
        return ReportChatResponse(
            reply=llm_output.reply.strip(),
            suggested_questions=[],
            is_out_of_scope=False,
            is_urgent=True,
        )
    if _FUTURE_ATTACK.search(payload.message) and _PREDICTION.search(payload.message):
        return ReportChatResponse(
            reply="A cholesterol report alone cannot predict whether a heart attack will happen. "
                  "A doctor can review the results alongside blood pressure, smoking history "
                  "and other health factors to assess overall risk.",
            suggested_questions=["What should I ask the doctor about these results?"],
            is_out_of_scope=False)
    message = payload.message
    mixed_definition = ("definition" in tasks and re.search(
        r"\b(?:and|also|so|but|then|because|whether|plus|mine|meaning|means?|interpret)\b|[;?].+\w", message, re.I))
    if (("compare" in tasks and tasks & {"chart", "definition", "verify", "judgment", "glucose"})
            or ("reference" in tasks and "compare" in tasks and len(route.dates) >= 2)
            or ("direction" in tasks and len(route.dates) == 1 and not route.period)
            or ("reading" in tasks and mixed_definition and "calculate" not in tasks)
            or ("reading" in tasks and "inventory" in tasks)):
        return _compose_tasks(chat_context, route, tasks, payload, llm_output)
    missing_glucose = (
        re.search(r"\b(?:blood sugar|blood glucose|glucose|hba1c|a1c)\b", message, re.I)
        and not any(p["parameter"] in _DIABETES_TESTS for p in chat_context["parameters"])
        and not re.search(r"\b(?:diabetes|diagnos\w*)\b", message, re.I)
        and route.scope not in {"all_reports", "selected_reports", "latest_two_reports"}
    )
    suppress_suggestions = False
    if missing_glucose:
        suppress_suggestions = not validate_report_chat_output(
            reply=llm_output.reply, claims=llm_output.claims, chat_context=chat_context, message=message
        ).is_valid
        ids = list(route.parameters)
        llm_output = LLMReportChatOutput(
            reply=_MISSING_GLUCOSE,
            intent="mixed" if ids else "missing", is_out_of_scope=False,
            reading_view=ReadingView(kind="latest" if ids else "none", parameters=ids))
    if llm_output.is_out_of_scope:
        return ReportChatResponse(
            reply=OUT_OF_SCOPE_REPLY,
            suggested_questions=[],
            is_out_of_scope=True,
        )

    # Build complete report facts independently of the model's choice of reading view.
    if not missing_glucose and len(route.parameters) == 1 and route.scope in {"latest_report", "specific_report", "previous_report"}:
        pid = route.parameters[0]
        param = next((p for p in chat_context["parameters"] if p["parameter"] == pid), None)
        day = chat_context["latest_report_status"].get("date")
        distance = (_DISTANCE_REQUEST_RE.search(message)
                    and re.search(r"\b(?:define|explain|what is|what are|what does|meaning|definition)\b", message, re.I))
        without_dates = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "", message)
        confirm = (_CONFIRM_VALUE.search(message) and re.search(r"\b\d{1,3}(?:\.\d+)?\b", without_dates)
                   and not re.search(r"\b(?:ratio|limit|range|above|below|higher|lower|risk)\b", message, re.I))
        if param and day and (distance or confirm) and not chat_context["latest_report_status"].get("chronology_uncertain"):
            lead = f"Recorded on {date.fromisoformat(day):%B %d, %Y}"
            if distance:
                lead = param.get("plain_description") or lead
                if pid == "ldl_cholesterol":
                    lead = "LDL carries cholesterol in the blood. " + lead
            elif confirm:
                # Bind only a single explicit measurement, never a calendar day or a dose.
                values = re.findall(r"\b\d{1,3}(?:\.\d+)?\b", without_dates)
                rows = [r for r in param["all_readings"] if r.get("date") == day]
                if (len(values) == len(rows) == 1 and rows[0].get("value") is not None
                        and re.search(r"\b(?:right|correct|really|confirm|verify|true)\b", message, re.I)
                        and not re.search(r"\b(?:mmol|mg(?!/dl)|days?|months?|years?)\b", message, re.I)
                        and not re.search(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{1,2}\b", message, re.I)
                        and Decimal(values[0]) != Decimal(str(rows[0]["value"]))):
                    lead = "That value differs from the report. " + lead
            if chat_context.get("is_synthetic"):
                lead += " (Synthetic software-test results.)"
            llm_output = LLMReportChatOutput(reply=lead, is_out_of_scope=False,
                reading_view=ReadingView(kind="latest", parameters=[pid]), follow_ups=[])

    view = llm_output.reading_view
    intent = llm_output.intent
    period = chat_context.get("analysis_period") or {}
    latest = chat_context.get("latest_report_status") or {}
    # Never expand a clarification, a mixed query or an uncertain date into a disclosure.
    missing_previous = (
        intent == "comparison" or (route.scope == "previous_report" and not route.dates)
    ) and available_count == 1
    if missing_previous or intent == "clarify" or _reply_asks_clarification(llm_output.reply):
        view = view.model_copy(update={"kind": "none", "parameters": []})
    elif not latest.get("chronology_uncertain"):
        if intent == "overview":
            view = view.model_copy(update={"kind": "summary"})
        elif intent == "complete":
            view = view.model_copy(update={"kind": "all"})
    if ("multiple_report" in route.modules and not missing_previous and intent != "clarify"
            and (period.get("total_reports") or 0) > 1
            and not latest.get("chronology_uncertain") and not _reply_asks_clarification(llm_output.reply)
            and (view.kind in ("latest", "all", "summary", "compare")
                 or re.search(r"\bcompare\b", payload.message, re.I) and route.scope == "all_reports" and not route.parameters
                 or re.search(r"\b(?:list|show|give|display)\b.*\b(?:reports|readings|values)\b", payload.message, re.I))):
        compare_ids = (
            []
            if route.scope in ("all_reports", "selected_reports") and not route.parameters
            else list(route.parameters or view.parameters)
        )
        view = view.model_copy(update={"kind": "compare", "parameters": compare_ids})
    block = format_readings(chat_context, view)
    if view.kind != "none" and _has_identity_conflict(payload.message, chat_context, require_confirmed=True):
        return ReportChatResponse(
            reply="Could you confirm whose report you want to discuss?",
            is_out_of_scope=False,
        )
    closing = _optional_closing(intent, llm_output.reply, view.closing.strip())
    partial_reply = "\n\n".join(
        part for part in (chat_context.get("coverage_note"), llm_output.reply.strip(), block, closing) if part
    )
    distance_line = ""
    if not missing_previous and intent != "clarify" and not _reply_asks_clarification(llm_output.reply):
        distance_line = _distance_line_if_needed(
            payload.message, chat_context, route.parameters or view.parameters, partial_reply
        )
    final_reply = "\n\n".join(
        part for part in (chat_context.get("coverage_note"), llm_output.reply.strip(), block, distance_line, closing) if part
    )
    chart = None
    try:
        chart = None if missing_glucose or missing_previous or route.intent == "metadata" else build_report_chart(
            chat_context,
            message=payload.message,
            reply=final_reply,
            history=payload.history,
            llm_chart_request=llm_output.chart_request,
        )
    except Exception:
        logger.warning("REPORT_CHAT_CHART_FAILED patient_profile_id=%s", payload.patient_profile_id)
        chart = None

    absent = (not block and re.search(r"\b(?:reading|result|value)s?\b.*\b(?:shown below|listed below|displayed below|provided below|shown here|listed here|below(?=[.!]?$))\b(?!\s*\d)", final_reply, re.I)
              or not chart and re.search(r"\b(?:chart|graph)\b.*\b(?:below|shows?|attached|included)\b|\b(?:here is|see) (?:the |a )?(?:chart|graph)\b", final_reply, re.I)
              or available_count > 1 and re.search(r"\bonly (?:one|1) report(?: (?:is )?available)?\b", final_reply, re.I))
    validation = validate_report_chat_output(
        reply=final_reply,
        claims=llm_output.claims,
        invalid_selection=block is None or bool(absent),
        history=payload.history,
        chat_context=chat_context,
        message=payload.message,
        chart=chart,
        is_urgent=llm_output.is_urgent,
        is_out_of_scope=llm_output.is_out_of_scope,
    )
    logger.info(
        "REPORT_CHAT_CHART_DIAG chart_type=%s is_urgent=%s",
        chart.type if chart is not None else "none",
        llm_output.is_urgent,
    )
    if not validation.is_valid:
        # Log ONLY anonymized failure categories (no patient data, text, or identifiers).
        logger.warning(
            "REPORT_CHAT_VALIDATION_FAILED categories=%s",
            list(validation.failure_categories),
        )
        safe_reply = validation.safe_reply
        # For a complete/summary request, discard every word and claim from a
        # rejected draft. Only revalidate the report-derived block on its own.
        if block and intent in {"complete", "overview"} and view.kind in {"all", "summary"}:
            label = "Synthetic software-test results" if chat_context.get("is_synthetic") else "Latest readings"
            candidate = f"{label}\n\n{block}"
            checked = validate_report_chat_output(
                reply=candidate, claims=[], chat_context=chat_context,
                message=payload.message, history=payload.history,
            )
            if checked.is_valid:
                safe_reply = candidate
        return ReportChatResponse(
            reply=safe_reply,
            suggested_questions=[],
            is_out_of_scope=False,
            is_urgent=False,
            chart=None,
        )

    contextual_suggestions = [] if suppress_suggestions or route.intent == "metadata" else build_context_aware_suggestions(
        proposed=llm_output.follow_ups,
        intent=intent,
        chat_context=chat_context,
        message=payload.message,
        reply=final_reply,
        history=payload.history,
    )
    return ReportChatResponse(
        reply=final_reply,
        suggested_questions=contextual_suggestions,
        is_out_of_scope=False,
        is_urgent=False,
        chart=chart,
    )
