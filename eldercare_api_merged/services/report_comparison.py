"""Descriptive arithmetic over one authorized report-chat snapshot. No clinical inference."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from itertools import pairwise, groupby
from statistics import mean, median
import re

from services.hybrid_input import LIPID_PARAMETERS


def number(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def order_issue(rows):
    days = [r.get("date") for r in rows]
    try:
        for day in days:
            date.fromisoformat(day)
    except (TypeError, ValueError):
        return "missing_or_invalid_date"
    # The claim protocol can bind dates but cannot bind two times on one day.
    if len(set(days)) != len(days):
        return "ambiguous_date"
    for row in rows:
        basis = row.get("date_basis")
        if basis and row.get(basis) and row[basis] != row["date"]:
            return "conflicting_dates"
    return None


def change(earlier, later):
    base = number(earlier["value"])
    delta = number(later["value"]) - base
    return dict(from_date=earlier["date"], to_date=later["date"],
                signed=str(delta), magnitude=str(abs(delta)),
                direction="increased" if delta > 0 else "decreased" if delta < 0 else "unchanged",
                percent=str(round(delta * 100 / abs(base), 2)) if base else None)


def boundary(row):
    if row.get("laboratory_reference_status") != "reported_range_available":
        return None
    match = re.fullmatch(r"\s*(<=|>=|<|>)\s*(\d+(?:\.\d+)?)\s*\*?\s*", row.get("laboratory_reference_range") or "")
    value = number(row.get("value"))
    if not match or value is None:
        return None
    op, limit = match.groups()
    delta = value - Decimal(limit)
    return dict(operator=op, limit=limit, magnitude=str(abs(delta)),
                position="above" if delta > 0 else "below" if delta < 0 else "equal",
                within={"<": delta < 0, ">": delta > 0, "<=": delta <= 0, ">=": delta >= 0}[op])


def describe(param, days, allowed):
    all_rows = param["all_readings"]
    selected = set(days)
    rows = sorted((r for r in all_rows if r.get("date") in selected), key=lambda r: r["date"])
    info = dict(available=False, dates=days, observations=len(rows), eligible=0, missing_dates=sorted(set(days) - {r["date"] for r in rows}))
    reason = order_issue(all_rows)
    labels = [r["report_label"] for r in rows if r.get("report_label")]
    owners = {r["patient_profile_id"] for r in all_rows if r.get("patient_profile_id")}
    unit = "Ratio" if param.get("is_dimensionless_ratio") else "mg/dL"
    if not allowed or param["parameter"] not in LIPID_PARAMETERS or len(owners) > 1 or any(
            r.get("comparison_allowed") is False for r in rows):
        reason = "descriptive_comparison_restricted"
    elif not reason:
        if len(labels) != len(set(labels)):
            reason = "duplicate_report"
        elif any(number(r.get("value")) is None for r in rows):
            reason = "missing_value"
        elif param.get("unit") != unit or any(r.get("unit") != unit for r in rows):
            reason = "unknown_or_incompatible_units"
        elif len(rows) < 2:
            reason = "missing_previous_observation"
    if reason:
        return dict(info, reason=reason)
    steps = [change(a, b) for a, b in pairwise(rows)]
    directions = [step["direction"] for step in steps]
    runs = [d for d, group in groupby(directions)]
    pattern = runs[0] + " at each observation" if len(runs) == 1 else (
        " then ".join(runs) if len(runs) == 2 else "mixed changes")
    values = [number(r["value"]) for r in rows]
    def extrema(target):
        return [r["date"] for r in rows if number(r["value"]) == target]
    info.update(available=True, eligible=len(rows), mean=str(round(mean(values), 2)),
                median=str(median(values)), direction_changes=len(runs)-1,
                step_counts={d: directions.count(d) for d in sorted(set(directions))}, reason=None, pattern=pattern, consecutive=steps,
                first=rows[0]["date"], previous=rows[-2]["date"], latest=rows[-1]["date"],
                minimum=str(min(values)), maximum=str(max(values)),
                minimum_dates=extrema(min(values)), maximum_dates=extrema(max(values)),
                overall=change(rows[0], rows[-1]), recent=steps[-1])
    return info


def apply_scope(ctx, route=None, message="", lookback=None):
    days = sorted(b["date"] for b in ctx["reports_by_date"] if b["date"] != "unknown_date")
    if route and days:
        if route.requested_count > len(days):
            ctx["coverage_note"] = f"Only {len(days)} reports are available for this request."
        if route.scope == "selected_reports":
            selected = set(route.dates)
            if len(selected) == 1 and not route.period:
                if "since" in message.lower():
                    selected.update(d for d in days if d >= min(selected))
                else:
                    selected.add(days[-1])
            days = [d for d in days if d in selected]
        elif route.scope == "latest_two_reports":
            if len(route.parameters) == 1:
                available = {r.get("date") for p in ctx["parameters"] if p["parameter"] in route.parameters
                             for r in p["all_readings"]}
                days = [d for d in days if d in available]
            days = days[-2:]
        if lookback and days and not route.period:
            cutoff = date.fromisoformat(days[-1]) - timedelta(days=lookback)
            days = [d for d in days if date.fromisoformat(d) >= cutoff]
    ctx["comparison_dates"] = days
    selected = set(days)
    allowed = ctx["descriptive_allowed"] and not ctx["latest_report_status"].get("chronology_uncertain")
    for p in ctx["parameters"]:
        p.pop("laboratory_boundary_distance", None)
        facts = describe(p, days, allowed)
        p["descriptive"] = facts
        ordered = sorted((r for r in p["all_readings"] if r["date"] in selected), key=lambda r: r["date"])
        if allowed and ordered and ordered[-1]["date"] == days[-1] and facts["reason"] in (None, "missing_previous_observation"):
            p["laboratory_boundary_distance"] = boundary(ordered[-1])
        if facts["available"] and p["chronological_status"] == "unavailable":
            # Only the chat projection receives descriptive deltas. Preserve engine status.
            for key in ("overall", "recent"):
                p[key + "_change"] = dict(absolute=facts[key]["signed"], percent=facts[key]["percent"],
                                         source="reported observations")
            for key in ("first", "previous", "latest"):
                row = next(r for r in ordered if r["date"] == facts[key])
                p[key] = {k: row.get(k) for k in ("date", "value", "classification")}


def comparison_lines(ctx, ids):
    params = {p["parameter"]: p for p in ctx["parameters"]}
    selected_ids = list(dict.fromkeys(ids or ctx.get("requested_parameters") or params))
    lines = []
    for pid in selected_ids:
        p = params.get(pid)
        if not p:
            return None
        facts = p.get("descriptive", {})
        if not facts.get("available") and facts.get("reason") != "missing_previous_observation":
            return None
        readings = {r["date"]: r for r in p["all_readings"]}
        items = []
        for day in facts["dates"]:
            row = readings.get(day)
            value = row["value"] if row else "unavailable"
            items.append(f"{date.fromisoformat(day):%b %d, %Y} — {value}")
        unit = "" if p.get("is_dimensionless_ratio") else f" ({p['unit']})"
        delta_note = ""
        if len(selected_ids) == 1 and len(facts["dates"]) == 2 and facts.get("available") and facts.get("overall"):
            overall = facts["overall"]
            unit_suffix = "" if p.get("is_dimensionless_ratio") else f" {p['unit']}"
            if overall["direction"] == "decreased":
                delta_note = f", down {overall['magnitude']}{unit_suffix}"
            elif overall["direction"] == "increased":
                delta_note = f", up {overall['magnitude']}{unit_suffix}"
            else:
                delta_note = ", unchanged"
        if len(selected_ids) > 1 and facts.get("available") and not facts["missing_dates"]:
            pattern = facts["pattern"]
            if pattern == "mixed changes":
                pattern = "varied between tests"
            delta_note = f" ({pattern})"
        lines.append(f"- **{p['display_name']}**{unit} " + " → ".join(items) + delta_note)
    return "\n".join(lines) or None


def model_context(ctx):
    """Project only the model input. Charts and validation retain full evidence."""
    if ctx["analysis_period"]["total_reports"] <= 1 or ctx["latest_report_status"]["chronology_uncertain"]:
        return ctx
    scope = ctx.get("requested_scope")
    current = scope == "latest_report" and not ctx["latest_report_status"]["chronology_uncertain"]
    days = [ctx["latest_report_status"]["date"]] if current else ctx["comparison_dates"]
    selected = set(days)
    requested = ctx.get("requested_parameters")
    result = {k: v for k, v in ctx.items() if k not in (
        "reports_by_date", "cached_summary_notes", "last_3_months_snapshot", "parameters",
        "focus_areas", "combined_findings", "doctor_discussion_topics", "overall_summary",
        "comparison_dates", "latest_report_status", "requested_dates")}
    result["latest_report_status"] = {k: v for k, v in ctx["latest_report_status"].items()
                                      if k in ("date", "chronology_uncertain", "report_label", "missing_parameters")}
    result["selected_date_count"] = len(days)
    full_period = selected == {b["date"] for b in ctx["reports_by_date"]}
    result["parameters"] = []
    if not scope:
        result["focus_areas"] = ctx.get("focus_areas")
    # Keep a short panel for cross-parameter context, summarize long histories by size.
    compact = sum(len(str(r)) for p in ctx["parameters"] for r in p["all_readings"]
                  if r.get("date") in selected) > 16000
    if not compact:
        result["requested_dates"] = ctx.get("requested_dates", ())
    result["comparison_dates"] = days if not compact else dict(start=days[0], end=days[-1])
    for p in ctx["parameters"]:
        if requested and p["parameter"] not in requested and (current or compact or not full_period or not ctx.get("requested_dates")):
            continue
        if requested and p["parameter"] not in requested:
            result["parameters"].append(dict(parameter=p["parameter"], unit=p["unit"],
                all_readings=[{k: r.get(k) for k in ("date", "value", "date_basis", "report_label")}
                              for r in p["all_readings"] if r["date"] in selected]))
            continue
        item = {k: v for k, v in p.items() if k in (
            "parameter", "display_name", "plain_description", "unit", "is_dimensionless_ratio",
            "laboratory_boundary_distance", "higher_is_better", "chronological_status")}
        rows = [r for r in p["all_readings"] if r["date"] in selected]
        if not current:
            facts = dict(p["descriptive"])
            facts.pop("dates", None)
            if compact:
                facts.pop("consecutive", None)
                keep = {facts.get(k) for k in ("first", "previous", "latest")}
                for key in ("minimum_dates", "maximum_dates", "missing_dates"):
                    dates = facts.get(key, [])
                    if dates:
                        facts[key + "_count"] = len(dates)
                        facts[key] = list(dict.fromkeys([dates[0], dates[-1]]))
                        keep.update(facts[key])
                item["coverage"] = "Full selected-period statistics. Rows show endpoints, previous and representative extrema only."
                rows = [r for r in rows if r["date"] in keep] if facts["available"] else rows[-1:]
            item["descriptive"] = facts
        item["all_readings"] = [{k: v for k, v in r.items() if k in (
            "date", "date_basis", "report_label", "value", "unit", "classification",
            "laboratory_reference_range", "laboratory_reference_status", "reported_status",
            "warnings", "result_origin", "critical_verified")} for r in rows]
        result["parameters"].append(item)
    return result
