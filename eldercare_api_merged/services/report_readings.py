"""Render measurements from the authorized report only. No model-supplied values."""
import re
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation

from schemas.report_chat import ReadingView
from services.report_comparison import comparison_lines

# Terminology, independent of question wording and patient results.
# https://medlineplus.gov/cholesterol.html
_TERMS = {
    "ldl_cholesterol": ("Bad Cholesterol (LDL)", "Too much LDL can lead to buildup inside blood vessels."),
    "hdl_cholesterol": ("Good Cholesterol (HDL)", "HDL helps carry extra cholesterol back to the liver for removal."),
    "total_cholesterol_hdl_ratio": ("Total Cholesterol/HDL Ratio", "This compares total cholesterol with good cholesterol."),
    "ldl_hdl_ratio": ("LDL/HDL Ratio", "This compares bad cholesterol with good cholesterol."),
}


def plain_description(pid, fallback):
    return _TERMS[pid][1] if pid in _TERMS else fallback


def status(row):
    lab = str(row.get("reported_status") or "").lower().strip().replace("_", " ")
    label = lab if lab not in ("", "unknown", "unavailable", "not reported") else (
        str(row.get("classification") or "").lower().replace("_", " ")
    )
    if label in ("borderline", "borderline high", "borderline low"):
        return "🟡", label.capitalize()
    if label in ("h", "high", "very high", "above reference range", "elevated", "above range"):
        return "🔴", "Very high" if label == "very high" else "High"
    if label in ("l", "low", "below reference range", "below range"):
        return "🟠", "Low"
    if label in ("n", "normal", "within range", "within reference range"):
        return "🟢", "Within range"
    if label in ("optimal", "desirable", "acceptable"):
        return "🟢", label.capitalize()
    if label in ("critical", "critical high", "critical low"):
        if row.get("critical_verified") is True:
            return "⚠️", label.capitalize()
        return "", "Check the lab flag"
    if label in ("above desirable", "near optimal", "abnormal"):
        return "", label.capitalize()
    return "", "Not classified"


_NUM = r"-?\d+(?:\.\d+)?"


def reference_text(row, unit):
    if row.get("laboratory_reference_status") != "reported_range_available":
        return "normal range unavailable"
    text = str(row.get("laboratory_reference_range") or "").strip().rstrip("*").strip()
    if unit:
        text = re.sub(r"\s*" + re.escape(unit) + r"$", "", text, flags=re.I).strip()
    elif text.lower().endswith("ratio"):
        text = text[:-5].strip()
    text = text.replace("≤", "<=").replace("≥", ">=")
    interval = re.fullmatch(rf"({_NUM})\s*(?:-|–|to)\s*({_NUM})", text, re.I)
    if interval:
        return f"normal range is {interval[1]}–{interval[2]}"
    parts = []
    for part in re.split(r"\s+and\s+", text, flags=re.I):
        match = re.fullmatch(rf"(<=|>=|<|>)\s*({_NUM})", part)
        if not match:
            return "normal range unavailable"
        op, n = match.groups()
        parts.append({"<": f"below {n}", ">": f"above {n}",
                      ">=": f"at least {n}", "<=": f"{n} or below"}[op])
    return "should be " + " and ".join(parts)


def _unit(param, row):
    if param.get("is_dimensionless_ratio"):
        return ""
    return str(row.get("unit") or param.get("unit") or "").strip()


def measurement_value(value):
    # Do not round away precision of small measurements or retain integer float padding.
    text = str(value)
    return text[:-2] if text.endswith(".0") else text


def _measurement(param, row, shared):
    unit = _unit(param, row)
    try:
        value = Decimal(str(row.get("value")))
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    suffix = f" {unit}" if unit and not shared else ""
    _, label = status(row)
    number = measurement_value(format(value, "f"))
    reference = reference_text(row, unit)
    # Retain the text flag if the displayed comparison alone cannot express it.
    directional = (
        (label == "High" and reference.startswith("should be below "))
        or (label == "Low" and reference.startswith(("should be above ", "should be at least ")))
    )
    note = "" if directional else f" · {label}"
    return f"{number}{suffix} ({reference}){note}"


def _summary_rows(selected, preferred):
    """Include every critical flag, then prioritize primary findings over derived ratios."""
    def critical(item):
        row = item[1][0]
        return any("critical" in str(row.get(k, "")).lower() for k in ("reported_status", "classification"))

    def flagged(item):
        row = item[1][0]
        return row.get("requires_attention") or status(row)[0] in ("🔴", "🟠", "🟡")

    def derived(item):
        param, rows = item
        return param.get("is_dimensionless_ratio") or rows[0].get("result_origin") == "reported_calculation"

    urgent = [item for item in selected if critical(item)]
    remaining = [item for item in selected if not critical(item)]
    findings = [item for item in remaining if flagged(item)]
    candidates = findings or ([] if urgent else remaining)
    primary = [item for item in candidates if not derived(item)]
    choices = primary or candidates
    chosen = [item for item in choices if item[0]["parameter"] in preferred]
    return urgent + (chosen or choices)[:max(0, 4 - len(urgent))]


def format_readings(context: dict, view: ReadingView) -> str | None:
    """None signals an invalid selection. Never backfill a missing current measurement."""
    if view.kind == "none":
        return ""
    latest = context.get("latest_report_status") or {}
    day = latest.get("date")
    label = latest.get("report_label")
    if latest.get("chronology_uncertain") or not day:
        return None
    params = {p["parameter"]: p for p in context["parameters"]}
    ids = list(params) if view.kind in ("all", "summary") else list(dict.fromkeys(view.parameters))
    if view.kind == "compare" and context.get("requested_scope") in (
            "selected_reports", "latest_two_reports", "all_reports"):
        return comparison_lines(context, ids)
    selected = []
    for pid in ids:
        if pid not in params:
            return None
        param = params[pid]
        rows = param.get("all_readings") or []
        current = [r for r in rows if r.get("date") == day and (not label or r.get("report_label") == label)]
        if not current and view.kind in ("all", "summary"):
            continue
        if len(current) != 1 or current[0].get("value") is None:
            return None
        pair = current
        if view.kind == "compare":
            if any(not r.get("date") for r in rows) or sum(r["date"] == day for r in rows) != 1:
                return None
            prior = sorted((r for r in rows if r["date"] < day), key=lambda r: r["date"])
            if not prior or (len(prior) > 1 and prior[-1]["date"] == prior[-2]["date"]):
                return None
            if _unit(param, prior[-1]) != _unit(param, current[0]):
                return None
            pair = [prior[-1], current[0]]
        selected.append((param, pair))
    if view.kind == "summary":
        selected = _summary_rows(selected, view.parameters)
    if not selected:
        return None
    has_ratios = any(p.get("is_dimensionless_ratio") for p, _ in selected)
    measured_units = {_unit(p, r) for p, rows in selected if not p.get("is_dimensionless_ratio") for r in rows}
    shared = len(selected) > 1 and len(measured_units) == 1 and "" not in measured_units
    lines = []
    for param, rows in selected:
        pid = param["parameter"]
        name = _TERMS[pid][0] if pid in _TERMS else param["display_name"]
        if view.kind == "explain":
            icon, flag = status(rows[0])
            meaning = param.get("plain_description") or ""
            lines.append(f"- {icon} **{name}:** {flag}. {meaning}".strip())
            continue
        for row in rows:
            reading = _measurement(param, row, shared)
            if not reading:
                return None
            icon, _ = status(row)
            if view.kind == "compare":
                try:
                    when = date.fromisoformat(row["date"]).strftime("%b %d, %Y")
                except (ValueError, TypeError):
                    return None
                lines.append(f"- {icon} **{name} ({when}):** {reading}")
            else:
                lines.append(f"- {icon} **{name}:** {reading}")
    if shared and view.kind != "explain":
        unit = next(iter(measured_units))
        note = f"Readings are in **{unit}**. Ratios have no units." if has_ratios else f"All readings are in **{unit}**."
        lines.append("\n" + note)
    if view.kind == "all":
        counts = Counter(status(rows[0])[1].lower() for _, rows in selected)
        totals = [f"{count} {flag}" for flag, count in counts.items()]
        lines.append("\n" + ", ".join(totals) + ".")
    return "\n".join(lines)
