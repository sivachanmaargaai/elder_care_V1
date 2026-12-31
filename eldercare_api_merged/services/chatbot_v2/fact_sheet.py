"""Build one compact, de-identified, code-verified fact sheet for all lipid reports."""

from __future__ import annotations

from datetime import date
import re
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from services.chatbot_context import json_text, validate_report_readiness
from services.chatbot_v2.config import MAX_FACT_SHEET_BYTES
from services.chatbot_v2.safety import profile_owner_phrase
from services.hybrid_analysis import run_patient_hybrid_analysis
from services.hybrid_input import LIPID_PARAMETERS
from services.report_chat import build_report_chat_context
from services.report_comparison import boundary
from services.report_readings import (
    _TERMS as READING_TERMS,
    _unit as reading_unit,
    measurement_value,
    reference_text,
    status as reading_status,
)

_SIMPLE_BOUND_RE = re.compile(
    r"^(?:<=|>=|<|>)\s*\d+(?:\.\d+)?\s*(?:mg/dl|mmol/l|g/dl|ratio)?\s*\*?\s*$",
    re.IGNORECASE,
)
_TRAILING_RANGE_UNIT_RE = re.compile(r"\s*(?:mg/dl|mmol/l|g/dl|ratio)\s*$", re.IGNORECASE)
_COMMON_NON_LIPID_TESTS = (
    "glucose",
    "hba1c",
    "thyroid",
    "kidney",
    "liver",
    "cbc",
    "vitamin_d",
    "b12",
)
_PATTERN_LABELS = {
    "mixed changes": "varied between reports",
}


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
    ranges = row.get("laboratory_reference_ranges") or []
    if not ranges or not isinstance(ranges[0], dict):
        return None
    band = ranges[0]
    comp = band.get("comparator")
    low, high = band.get("low"), band.get("high")
    if comp == "<" and high is not None:
        return f"below {measurement_value(high)}"
    if comp == "<=" and high is not None:
        return f"{measurement_value(high)} or below"
    if comp == ">" and low is not None:
        return f"above {measurement_value(low)}"
    if comp == ">=" and low is not None:
        return f"at least {measurement_value(low)}"
    if comp == "between" and low is not None and high is not None:
        return f"{measurement_value(low)}-{measurement_value(high)}"
    return None


def _clean_range_text(txt: str) -> str:
    if txt.startswith("should be "):
        return txt[len("should be "):]
    if txt.startswith("normal range is "):
        return txt[len("normal range is "):]
    return txt


def _range_info(row: dict, cfg_range: str | None, unit: str) -> tuple[str | None, str]:
    """Return (plain_range_text, source) where source is 'lab', 'general_guide', or 'unavailable'."""
    if row.get("laboratory_reference_status") == "reported_range_available":
        txt = reference_text(row, unit)
        if txt != "normal range unavailable":
            return _clean_range_text(txt), "lab"
        structured = _structured_reference_text(row)
        if structured:
            return structured, "lab"
        return None, "unavailable"
    if cfg_range:
        txt = reference_text(
            {"laboratory_reference_status": "reported_range_available", "laboratory_reference_range": cfg_range},
            unit,
        )
        if txt != "normal range unavailable":
            return _clean_range_text(txt), "general_guide"
    return None, "unavailable"


def _cutoff_distance(row: dict, cfg_range: str | None, unit: str) -> str | None:
    """Compute plain distance from a single verified reference cutoff."""
    result: dict | None = None
    if row.get("laboratory_reference_status") == "reported_range_available":
        result = boundary(row)
        if result is None:
            ranges = row.get("laboratory_reference_ranges") or []
            if ranges and isinstance(ranges[0], dict):
                band = ranges[0]
                comp = band.get("comparator")
                limit = band.get("high") if comp in ("<", "<=") else band.get("low") if comp in (">", ">=") else None
                if comp in ("<", "<=", ">", ">=") and limit is not None:
                    result = boundary({
                        "laboratory_reference_status": "reported_range_available",
                        "laboratory_reference_range": f"{comp}{limit}",
                        "value": row.get("value"),
                    })
    elif cfg_range:
        stripped = _TRAILING_RANGE_UNIT_RE.sub("", str(cfg_range)).strip()
        result = boundary({
            "laboratory_reference_status": "reported_range_available",
            "laboratory_reference_range": stripped,
            "value": row.get("value"),
        })
    if result is None:
        return None
    mag = measurement_value(result["magnitude"])
    limit = measurement_value(result["limit"])
    pos = result["position"]
    unit_suffix = f" {unit}" if unit else ""
    if pos == "equal":
        return f"at {limit}{unit_suffix}"
    return f"{mag}{unit_suffix} {pos} {limit}"


def _build_report_map(context: dict) -> tuple[list[dict[str, Any]], dict[tuple[str | None, str | None], str]]:
    """Build de-identified Report 1..N metadata ordered chronologically."""
    latest_status = context.get("latest_report_status") or {}
    latest_day = latest_status.get("date")
    latest_orig_label = latest_status.get("report_label")
    chronology_uncertain = latest_status.get("chronology_uncertain") is True

    entries: list[tuple[str, str, str | None, list[str]]] = []
    seen_keys: set[tuple[str | None, str | None]] = set()
    by_bucket_key: dict[tuple[str | None, str | None], dict[str, Any]] = {}

    for bucket in context.get("reports_by_date") or []:
        b_date = bucket.get("date") or "unknown_date"
        grouped: dict[str | None, dict[str, Any]] = {}
        for item in bucket.get("readings") or []:
            pid = item.get("parameter")
            if pid not in LIPID_PARAMETERS:
                continue
            orig_label = item.get("report_label")
            info = grouped.setdefault(orig_label, {"date_basis": item.get("date_basis"), "params": []})
            if pid not in info["params"]:
                info["params"].append(pid)
        for orig_label, info in sorted(grouped.items(), key=lambda kv: str(kv[0] or "")):
            key = (b_date, orig_label)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            entries.append((b_date, orig_label or "", info.get("date_basis"), info["params"]))
            by_bucket_key[key] = {"orig_label": orig_label}

    # Ensure any parameter reading missing from reports_by_date is still indexed.
    for param in context.get("parameters") or []:
        pid = param.get("parameter")
        if pid not in LIPID_PARAMETERS:
            continue
        for row in param.get("all_readings") or []:
            r_date = row.get("date") or "unknown_date"
            orig_label = row.get("report_label")
            key = (r_date, orig_label)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            entries.append((r_date, orig_label or "", row.get("date_basis"), [pid]))
            by_bucket_key[key] = {"orig_label": orig_label}

    entries.sort(key=lambda item: (item[0] == "unknown_date", item[0], item[1]))
    reports: list[dict[str, Any]] = []
    label_map: dict[tuple[str | None, str | None], str] = {}
    for idx, (r_date, orig_label_str, date_basis, params_present) in enumerate(entries, 1):
        orig_label = orig_label_str or None
        label = f"Report {idx}"
        label_map[(r_date, orig_label)] = label
        entry: dict[str, Any] = {
            "label": label,
            "date": None if r_date == "unknown_date" else r_date,
            "date_basis": date_basis,
            "parameters_present": params_present,
        }
        if (
            not chronology_uncertain
            and latest_day
            and r_date == latest_day
            and (not latest_orig_label or orig_label == latest_orig_label)
        ):
            entry["is_latest"] = True
        reports.append(entry)
    return reports, label_map


def _reading_status_label(row: dict, *, parameter_id: str | None = None) -> str:
    _, flag = reading_status(row)
    cls = str(row.get("classification") or "").strip().replace("_", " ")
    # HDL meeting the reference threshold should always display "Acceptable".
    if (
        parameter_id == "hdl_cholesterol"
        and flag in {"Within range", "Normal", "Acceptable"}
    ):
        return "Acceptable"
    if flag and flag not in {"Not classified", "Check the lab flag"}:
        return flag
    if cls and cls.lower() not in {"not evaluable", "unclassified", "unknown"}:
        return cls.capitalize()
    return flag


def _format_pattern(raw_pattern: str | None) -> str | None:
    if not raw_pattern:
        return None
    if raw_pattern in _PATTERN_LABELS:
        return _PATTERN_LABELS[raw_pattern]
    if raw_pattern.endswith(" at each observation"):
        return raw_pattern.replace(" at each observation", " at every report")
    return raw_pattern


def _build_delta(raw_delta: dict | None) -> dict[str, Any] | None:
    if not isinstance(raw_delta, dict):
        return None
    out: dict[str, Any] = {}
    for key in ("from_date", "to_date", "direction", "signed", "magnitude", "percent"):
        if raw_delta.get(key) is not None:
            out[key] = raw_delta[key]
    return out or None


def build_fact_sheet_from_context(context: dict) -> dict[str, Any]:
    """Build a compact, de-identified fact sheet from an already-authorized report-chat context.

    Uses the exact same descriptive_allowed / chronology_uncertain / param['descriptive']
    gates as /api/v1/chatbot/message. Never bypasses comparison safety checks.
    """
    profile = context.get("profile_context") or {}
    rel = profile.get("relationship")
    is_linked = profile.get("is_linked_to_current_user") is True
    _, possessive = profile_owner_phrase(rel, is_linked)
    owner_note = (
        f"If the user says 'my' or 'I', answer for {possessive} reports (never as the user's own)."
        if rel and rel != "self" and not is_linked
        else "Answer directly for this user's own reports."
    )

    latest_status = context.get("latest_report_status") or {}
    chronology_uncertain = latest_status.get("chronology_uncertain") is True
    descriptive_allowed = context.get("descriptive_allowed") is True
    is_synthetic = context.get("is_synthetic") is True

    reports, label_map = _build_report_map(context)
    limitations: list[str] = []
    if chronology_uncertain:
        limitations.append("Report chronology is uncertain; latest report and changes between reports are withheld.")
    if not descriptive_allowed:
        limitations.append("Changes between reports are not allowed for this report set.")

    general_guide_params: list[str] = []
    blocked_change_params: list[str] = []
    parameters: list[dict[str, Any]] = []

    for param in context.get("parameters") or []:
        pid = param.get("parameter")
        if pid not in LIPID_PARAMETERS:
            continue
        is_ratio = bool(param.get("is_dimensionless_ratio"))
        unit = "" if is_ratio else str(param.get("unit") or "").strip()
        cfg_range = param.get("configured_desirable_range")
        name = READING_TERMS[pid][0] if pid in READING_TERMS else (param.get("display_name") or pid)
        desc = param.get("descriptive") or {}
        comparison_allowed = bool(desc.get("available") is True)

        sorted_rows = sorted(
            (r for r in (param.get("all_readings") or []) if isinstance(r, dict)),
            key=lambda r: (r.get("date") is None, r.get("date") or "", str(r.get("report_label") or "")),
        )
        readings: list[dict[str, Any]] = []
        used_general_for_param = False
        for row in sorted_rows:
            r_date = row.get("date")
            r_key = (r_date or "unknown_date", row.get("report_label"))
            r_label = label_map.get(r_key)
            range_text, range_source = _range_info(row, cfg_range, unit)
            if range_source == "general_guide":
                used_general_for_param = True
            item: dict[str, Any] = {
                "report": r_label,
                "date": r_date,
                "date_basis": row.get("date_basis"),
                "value": row.get("value"),
                "status": _reading_status_label(row, parameter_id=pid),
                "range_text": range_text,
                "range_source": range_source,
            }
            if descriptive_allowed and row.get("comparison_allowed") is not False:
                cutoff = _cutoff_distance(row, cfg_range, unit)
                if cutoff is not None:
                    item["cutoff_distance"] = cutoff
            readings.append(item)

        if used_general_for_param:
            general_guide_params.append(name)

        summary: dict[str, Any] = {
            "comparison_allowed": comparison_allowed,
        }
        latest_day = latest_status.get("date")
        latest_orig_label = latest_status.get("report_label")
        if not chronology_uncertain and latest_day:
            latest_matches = [
                r for r in sorted_rows
                if r.get("date") == latest_day
                and (not latest_orig_label or r.get("report_label") == latest_orig_label)
                and r.get("value") is not None
            ]
            if len(latest_matches) == 1:
                summary["latest"] = {
                    "date": latest_day,
                    "value": latest_matches[0].get("value"),
                    "status": _reading_status_label(latest_matches[0], parameter_id=pid),
                }

        if comparison_allowed:
            summary["lowest"] = {
                "value": desc.get("minimum"),
                "dates": list(desc.get("minimum_dates") or []),
            }
            summary["highest"] = {
                "value": desc.get("maximum"),
                "dates": list(desc.get("maximum_dates") or []),
            }
            summary["mean"] = desc.get("mean")
            summary["median"] = desc.get("median")
            prev_to_latest = _build_delta(desc.get("recent"))
            first_to_latest = _build_delta(desc.get("overall"))
            if prev_to_latest is not None:
                summary["change_previous_to_latest"] = prev_to_latest
            if first_to_latest is not None:
                summary["change_first_to_latest"] = first_to_latest
            steps = []
            for step in desc.get("consecutive") or []:
                d = _build_delta(step)
                if d is not None:
                    steps.append({k: d[k] for k in ("from_date", "to_date", "direction", "magnitude") if k in d})
            if steps:
                summary["step_by_step_changes"] = steps
            pattern = _format_pattern(desc.get("pattern"))
            if pattern:
                summary["pattern"] = pattern
        else:
            reason = desc.get("reason")
            if reason:
                summary["comparison_unavailable_reason"] = reason
            if len(sorted_rows) >= 2:
                blocked_change_params.append(f"{name} ({reason})" if reason else name)

        parameters.append({
            "id": pid,
            "name": name,
            "plain_meaning": param.get("plain_description") or "",
            "unit": unit or None,
            "is_ratio": is_ratio,
            "higher_is_better": param.get("higher_is_better"),
            "readings": readings,
            "summary": summary,
        })

    if general_guide_params:
        limitations.append(
            "General guide ranges are used for some readings in: " + ", ".join(general_guide_params) + "."
        )
    if blocked_change_params:
        limitations.append(
            "Comparisons withheld for: " + ", ".join(blocked_change_params) + "."
        )

    data_mode: dict[str, Any] = {
        "is_synthetic": is_synthetic,
        "notice": "These are synthetic software-test results." if is_synthetic else None,
        "descriptive_comparison_allowed": descriptive_allowed,
        "chronology_uncertain": chronology_uncertain,
        "available_report_count": len(reports),
    }
    if context.get("reported_values_only") is True:
        data_mode["reported_values_only"] = True

    fact_sheet: dict[str, Any] = {
        "whose_reports": {
            "relationship": rel,
            "possessive": possessive,
            "note": owner_note,
        },
        "data_mode": data_mode,
        "reports": reports,
        "missing_tests_not_in_reports": list(_COMMON_NON_LIPID_TESTS),
        "parameters": parameters,
        "limitations": limitations,
        "truncated": False,
    }

    return _enforce_size_limit(fact_sheet)


def _enforce_size_limit(fact_sheet: dict[str, Any]) -> dict[str, Any]:
    if len(json_text(fact_sheet).encode("utf-8")) <= MAX_FACT_SHEET_BYTES:
        return fact_sheet

    # Preserve first, previous, latest, lowest, and highest readings per parameter.
    for param in fact_sheet.get("parameters") or []:
        rows = param.get("readings") or []
        if len(rows) <= 4:
            continue
        summary = param.get("summary") or {}
        keep_dates: set[str] = set()
        for key in ("lowest", "highest"):
            ext = summary.get(key) or {}
            keep_dates.update(d for d in (ext.get("dates") or []) if d)
        latest = summary.get("latest") or {}
        if latest.get("date"):
            keep_dates.add(latest["date"])
        kept = [
            row for idx, row in enumerate(rows)
            if idx in (0, len(rows) - 2, len(rows) - 1) or (row.get("date") in keep_dates)
        ]
        param["readings"] = kept
        summary.pop("step_by_step_changes", None)

    fact_sheet["truncated"] = True
    fact_sheet["limitations"].append(
        "Older middle readings were omitted to keep the fact sheet compact; summary stats cover all eligible readings."
    )
    if len(json_text(fact_sheet).encode("utf-8")) > MAX_FACT_SHEET_BYTES:
        raise HTTPException(413, "The lipid fact sheet is too large for a single chatbot v2 request.")
    return fact_sheet


def build_fact_sheet_from_report(report: dict, *, poc: bool, profile_context: dict) -> dict[str, Any]:
    """Validate report readiness and build a de-identified fact sheet from raw engine output."""
    validate_report_readiness(report, poc=poc)
    context = build_report_chat_context(report, profile_context=profile_context)
    _attach_structured_lab_ranges(context, report)
    return build_fact_sheet_from_context(context)


def load_fact_sheet(
    db: Session,
    user_id: int,
    patient_profile_id: UUID,
    *,
    poc: bool,
    profile_context: dict,
    context_holder: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run the hybrid engine for the authorized patient and return the compact fact sheet."""
    try:
        report = run_patient_hybrid_analysis(
            db=db,
            current_user_id=user_id,
            patient_profile_id=patient_profile_id,
            poc=poc,
        )
        validate_report_readiness(report, poc=poc)
        context = build_report_chat_context(report, profile_context=profile_context)
        _attach_structured_lab_ranges(context, report)
        if context_holder is not None:
            context_holder.append(context)
        return build_fact_sheet_from_context(context)
    finally:
        db.rollback()
