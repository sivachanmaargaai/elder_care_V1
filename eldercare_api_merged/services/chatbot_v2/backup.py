"""Short, simple backup answer built strictly from the fact sheet (no routing)."""

from datetime import date

from services.chatbot_v2.safety import ensure_single_synthetic_notice
from services.report_chat_suggestions import _mention_params

_PRIMARY_IDS = (
    "total_cholesterol",
    "ldl_cholesterol",
    "hdl_cholesterol",
    "triglycerides",
)
_GENERIC_BACKUP = (
    "I couldn't verify an answer from the available lipid reports. "
    "Please check the report values directly or ask a doctor."
)


def _pretty_date(iso_day: str | None) -> str:
    if not iso_day:
        return "date unavailable"
    try:
        parsed = date.fromisoformat(iso_day)
        return f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}"
    except ValueError:
        return iso_day


def build_backup_answer(message: str, fact_sheet: dict) -> str:
    """Return a short plain-language latest-report summary without reusing model text."""
    data_mode = fact_sheet.get("data_mode") or {}
    is_synth = data_mode.get("is_synthetic") is True
    if data_mode.get("chronology_uncertain") is True:
        return ensure_single_synthetic_notice(_GENERIC_BACKUP, is_synth)

    params_by_id = {p["id"]: p for p in (fact_sheet.get("parameters") or []) if p.get("id")}
    mentioned = [pid for pid in _mention_params(message, set(params_by_id)) if pid in params_by_id]
    selected_ids = mentioned or [pid for pid in _PRIMARY_IDS if pid in params_by_id]
    if not selected_ids:
        return ensure_single_synthetic_notice(_GENERIC_BACKUP, is_synth)

    lines: list[str] = []
    latest_date: str | None = None
    used_general = False
    used_lab = False
    for pid in selected_ids:
        param = params_by_id[pid]
        latest = (param.get("summary") or {}).get("latest")
        if not latest or not latest.get("date"):
            continue
        rows = [
            r for r in (param.get("readings") or [])
            if r.get("date") == latest["date"] and r.get("value") is not None
        ]
        if len(rows) != 1:
            continue
        row = rows[0]
        latest_date = latest["date"]
        name = param.get("name") or pid
        unit = "" if param.get("is_ratio") else (param.get("unit") or "")
        val = f"{row['value']} {unit}".strip() if unit else str(row["value"])
        status = row.get("status")
        status_part = f" ({status})" if status and status.lower() not in {"not classified", "unknown"} else ""
        range_text = row.get("range_text")
        if range_text:
            range_part = f" — {range_text}"
            if unit and unit.lower() not in range_text.lower():
                range_part += f" {unit}"
        else:
            range_part = ""
        if row.get("range_source") == "general_guide":
            used_general = True
        elif row.get("range_source") == "lab":
            used_lab = True
        lines.append(f"- {name}: {val}{status_part}{range_part}")

    if not lines:
        return ensure_single_synthetic_notice(_GENERIC_BACKUP, is_synth)

    owner = (fact_sheet.get("whose_reports") or {}).get("possessive") or "the selected report's"
    parts = [
        f"Here are the latest recorded results from {owner} report ({_pretty_date(latest_date)}):",
        "\n".join(lines),
    ]
    if used_general:
        parts.append("Some ranges are general guide values." if used_lab else "Ranges are general guide values.")
    return ensure_single_synthetic_notice("\n\n".join(parts), is_synth)
