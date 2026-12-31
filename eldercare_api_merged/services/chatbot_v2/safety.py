"""Safety shortcuts, notices, and deterministic medicine+value responses for chatbot v2."""

from datetime import date
import re

from schemas.chatbot import AnswerKind
from services.hybrid_input import LIPID_PARAMETERS
from services.report_chat_safety import (
    CHANGE_ADVICE,
    detect_current_emergency,
    detect_social_reply,
    is_medication_decision,
    medical_boundary_reply,
)
from services.report_chat_suggestions import _mention_params

_MED_DATA_CUE_RE = re.compile(
    r"\b(?:came\s+down|went\s+up|went\s+down|fell|rose|increased?|decreased?|dropped?|"
    r"higher|lower|changed?|improved?|worsened?|compare|latest|previous|"
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|cholesterol)\b"
    r"|\d{4}-\d{2}-\d{2}",
    re.IGNORECASE,
)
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
_SYNTHETIC_CUE_RE = re.compile(r"\bsynthetic\b|\bsoftware[- ]test\b", re.IGNORECASE)
_PRIMARY_SUMMARY_IDS = (
    "total_cholesterol",
    "ldl_cholesterol",
    "hdl_cholesterol",
    "triglycerides",
)


def profile_owner_phrase(relationship: str | None, is_linked_to_current_user: bool) -> tuple[str, str]:
    """Return (Title possessive, lower possessive) derived from the profile relationship."""
    rel = (relationship or "").strip().lower()
    if rel == "self" or is_linked_to_current_user is True:
        return "Your", "your"
    if rel == "father":
        return "Your father's", "your father's"
    if rel == "mother":
        return "Your mother's", "your mother's"
    if rel:
        return f"Your {rel}'s", f"your {rel}'s"
    return "The selected report's", "the selected report's"


def ensure_single_synthetic_notice(text: str, is_synthetic: bool) -> str:
    """Keep at most one synthetic-data notice when is_synthetic is True."""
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
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    if not seen_synthetic and cleaned:
        cleaned = f"{cleaned}\n\nThese are synthetic software-test results."
    return cleaned


def check_local_shortcut(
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
        # Mixed medicine + report-value questions are handled using the fact sheet.
        return None
    if _HEART_ATTACK_PREDICTION_RE.search(message):
        return _HEART_ATTACK_REPLY, "report_answer", "medical_boundary"
    boundary_msg = medical_boundary_reply(message, None)
    if boundary_msg:
        return boundary_msg, "report_answer", "medical_boundary"
    social = detect_social_reply(message)
    if social:
        return social, "report_answer", "greeting"
    return None


def _pretty_date(iso_day: str | None) -> str:
    if not iso_day:
        return "date unavailable"
    try:
        parsed = date.fromisoformat(iso_day)
        return f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}"
    except ValueError:
        return iso_day


def _format_reading_line(param: dict, reading: dict) -> str:
    name = param.get("name") or param.get("id")
    unit = "" if param.get("is_ratio") else (param.get("unit") or "")
    value = reading.get("value")
    val_text = f"{value} {unit}".strip() if unit else str(value)
    status = reading.get("status")
    status_part = f" ({status})" if status and status.lower() not in {"not classified", "unknown"} else ""
    range_text = reading.get("range_text")
    range_part = f"; range: {range_text}{(' ' + unit) if unit and range_text and unit.lower() not in range_text.lower() else ''}" if range_text else ""
    when = _pretty_date(reading.get("date"))
    return f"- **{name}:** {val_text}{status_part} on {when}{range_part}"


def format_medication_value_reply(message: str, fact_sheet: dict) -> str:
    """Return fixed medication safety advice plus verified latest value(s) from the fact sheet."""
    data_mode = fact_sheet.get("data_mode") or {}
    is_synth = data_mode.get("is_synthetic") is True
    parts = [CHANGE_ADVICE]

    if data_mode.get("chronology_uncertain") is True:
        parts.append("I cannot confirm which report is the latest because the report dates are unclear.")
        return ensure_single_synthetic_notice("\n\n".join(parts), is_synth)

    params_by_id = {p["id"]: p for p in (fact_sheet.get("parameters") or []) if p.get("id")}
    mentioned = [pid for pid in _mention_params(message, set(params_by_id)) if pid in params_by_id]
    selected_ids = mentioned or [pid for pid in _PRIMARY_SUMMARY_IDS if pid in params_by_id]

    owner_lower = (fact_sheet.get("whose_reports") or {}).get("possessive") or "the selected report's"
    lines: list[str] = []
    used_general = False
    used_lab = False
    for pid in selected_ids:
        param = params_by_id[pid]
        latest_summary = (param.get("summary") or {}).get("latest")
        if not latest_summary or latest_summary.get("date") is None:
            continue
        matching = [
            r for r in (param.get("readings") or [])
            if r.get("date") == latest_summary.get("date") and r.get("value") is not None
        ]
        if len(matching) != 1:
            continue
        reading = matching[0]
        if reading.get("range_source") == "general_guide":
            used_general = True
        elif reading.get("range_source") == "lab":
            used_lab = True
        lines.append(_format_reading_line(param, reading))

    if lines:
        heading = (
            f"For reference, here is the latest recorded value from {owner_lower} report:"
            if len(lines) == 1
            else f"For reference, here are the latest recorded values from {owner_lower} report:"
        )
        parts.append(f"{heading}\n" + "\n".join(lines))
        if used_general:
            parts.append("Some ranges are general guide values." if used_lab else "Ranges are general guide values.")

    return ensure_single_synthetic_notice("\n\n".join(parts), is_synth)
