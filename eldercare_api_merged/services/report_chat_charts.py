"""Deterministic, validated chart-data builder for Report Assistant."""

from collections.abc import Sequence
from datetime import date, timedelta
import re
from typing import Any

from schemas.report_chat import (
    ChartPoint,
    ChartReference,
    ChartSeries,
    LLMChartRequest,
    ReportChatChart,
)
from services.hybrid_summary import RATIO_PARAMETERS
from services.report_chat_suggestions import _has_identity_conflict, _reply_asks_clarification

_MAX_SERIES = 3
_DEFAULT_PRIMARY_ORDER = (
    "ldl_cholesterol",
    "hdl_cholesterol",
    "triglycerides",
    "total_cholesterol",
)

_PARAM_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "ldl_hdl_ratio",
        "LDL/HDL Ratio",
        re.compile(r"\bldl\s*/\s*hdl\b|\bldl\s+to\s+hdl\b", re.IGNORECASE),
    ),
    (
        "total_cholesterol_hdl_ratio",
        "TC/HDL Ratio",
        re.compile(
            r"\b(?:tc|total\s+chol(?:esterol)?)\s*/\s*hdl\b"
            r"|\btotal\s+chol(?:esterol)?\s+to\s+hdl\b",
            re.IGNORECASE,
        ),
    ),
    (
        "non_hdl_cholesterol",
        "Non-HDL",
        re.compile(r"\bnon[- ]?hdl\b", re.IGNORECASE),
    ),
    (
        "total_cholesterol",
        "Total Cholesterol",
        re.compile(r"\btotal\s+cholesterol\b|\btotal\s+chol\b", re.IGNORECASE),
    ),
    (
        "ldl_cholesterol",
        "LDL",
        re.compile(r"\bldl(?:\s+cholesterol)?\b", re.IGNORECASE),
    ),
    (
        "hdl_cholesterol",
        "HDL",
        re.compile(r"\bhdl(?:\s+cholesterol)?\b", re.IGNORECASE),
    ),
    (
        "triglycerides",
        "Triglycerides",
        re.compile(r"\btriglycerides?\b", re.IGNORECASE),
    ),
)
_SHORT_LABEL = {pid: label for pid, label, _ in _PARAM_PATTERNS}

_MONTH_MAP = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_REPORT_LABEL_RE = re.compile(r"\b(?:document|report|doc)\s+\d+\b|\br\d+\b", re.IGNORECASE)
_MONTH_DAY_RE = re.compile(
    r"\b(" + "|".join(_MONTH_MAP.keys()) + r")\s+(\d{1,2})\b"
    r"|\b(\d{1,2})\s+(" + "|".join(_MONTH_MAP.keys()) + r")\b",
    re.IGNORECASE,
)
_MONTH_RE = re.compile(
    r"\b(" + "|".join(_MONTH_MAP.keys()) + r")\b",
    re.IGNORECASE,
)
_LOOKBACK_RE = re.compile(
    r"\blast\s+(\d+|one|two|three|four|five|six|twelve)\s+(month|months|week|weeks|year|years)\b",
    re.IGNORECASE,
)
_WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "twelve": 12}

_EXPLICIT_GRAPH_RE = re.compile(r"\b(?:graph|chart|plot|visuali[sz]e|diagram)\b", re.IGNORECASE)
_FOLLOWUP_EXPLAIN_RE = re.compile(
    r"\b(?:explain\s+(?:that|this|the)\s+(?:graph|chart|plot)|why\s+did\s+it\s+(?:go|drop|rise|change))\b",
    re.IGNORECASE,
)
_TREND_RE = re.compile(
    r"\b(?:changed?\s+over\s+time|over\s+time|trend|trends|progression|changes\s+over|last\s+(?:\d+|one|two|three|four|five|six|twelve)\s+(?:month|months|week|weeks|year|years))\b",
    re.IGNORECASE,
)
_COMPARE_REPORTS_RE = re.compile(r"\bcompare\b", re.IGNORECASE)
_RANGE_COMPARE_RE = re.compile(
    r"\b(?:how\s+far|from\s+the\s+(?:recommended|normal|desirable|reference)\s+range|"
    r"compares?\s+with\s+the\s+(?:normal|recommended|desirable|reference)\s+range|"
    r"vs\.?\s+(?:normal|recommended|reference)|against\s+(?:the\s+)?(?:normal|recommended|reference))\b",
    re.IGNORECASE,
)
_NO_CHART_RE = re.compile(
    r"^(?:what\s+is\s+(?:my|his|her)?\s*(?:ldl|hdl|triglycerides?|total\s+cholesterol|non[- ]?hdl)"
    r"|what\s+does\s+.+\s+mean|explain\s+(?:this|it)\s+simply|should\s+i\s+worry"
    r"|how\s+is\s+(?:my|his|her)\s+cholesterol|show\s+(?:my|his|her)\s+(?:complete\s+)?report"
    r"|what\s+is\s+(?:my|his|her)\s+report\s+status)\b",
    re.IGNORECASE,
)
_BOUND_RE = re.compile(r"^\s*(<=|>=|<|>)\s*([0-9]+(?:\.[0-9]+)?)\*?(?:\s+(.*))?$")


def _extract_params(text: str, available_ids: set[str]) -> list[str]:
    found: list[str] = []
    for pid, _, pat in _PARAM_PATTERNS:
        if pid in available_ids and pat.search(text) and pid not in found:
            found.append(pid)
    return found


def _extract_months(text: str) -> list[int]:
    months: list[int] = []
    for match in _MONTH_RE.finditer(text):
        m = _MONTH_MAP[match.group(1).lower()]
        if m not in months:
            months.append(m)
    return months


def _extract_lookback_days(text: str) -> int | None:
    match = _LOOKBACK_RE.search(text)
    if not match:
        return None
    raw_n, unit = match.group(1).lower(), match.group(2).lower()
    n = int(raw_n) if raw_n.isdigit() else _WORD_NUM.get(raw_n)
    if not n or n <= 0:
        return None
    if unit.startswith("week"):
        return n * 7
    if unit.startswith("year"):
        return n * 365
    return n * 30


def _short_date_basis(basis: str | None) -> str | None:
    if not basis:
        return None
    low = basis.lower()
    if "collection" in low:
        return "collection"
    if "report" in low:
        return "report"
    if "test" in low:
        return "test"
    return basis


def _parse_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    if not text:
        return None
    num_part = text.split()[0]
    try:
        return float(num_part)
    except ValueError:
        return None


def _format_display_num(value: float, raw_text: Any = None) -> str:
    if isinstance(raw_text, str):
        first = raw_text.strip().split()[0]
        try:
            float(first)
            return first
        except ValueError:
            pass
    if value.is_integer():
        return str(int(value))
    return f"{value:g}"


def _parse_reference(
    raw_text: str | None,
    *,
    source: str,
    unit: str | None,
    is_ratio: bool,
    higher_is_better: bool | None,
) -> ChartReference | None:
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None
    match = _BOUND_RE.match(raw_text.strip())
    if not match:
        return None
    op, num_str, trailing = match.groups()
    try:
        num = float(num_str)
    except ValueError:
        return None
    unit_suffix = ""
    if not is_ratio:
        t = (trailing or "").strip()
        if t and not re.fullmatch(r"ratio", t, flags=re.IGNORECASE):
            unit_suffix = t
        elif unit and not re.fullmatch(r"ratio", unit.strip(), flags=re.IGNORECASE):
            unit_suffix = unit.strip()
    with_unit = f"{num_str} {unit_suffix}".strip()
    if op == "<":
        display = f"Below {with_unit}"
    elif op == "<=":
        display = f"{with_unit} or below"
    elif op == ">":
        display = f"Above {with_unit}"
    else:
        display = f"{with_unit} or above"
    return ChartReference(
        source="laboratory" if source == "laboratory" else "general_desirable",
        comparator=op,  # type: ignore[arg-type]
        value=num,
        display=display,
        higher_is_better=higher_is_better,
    )


def _normalize_unit(unit: str | None, is_ratio: bool) -> str | None:
    if is_ratio:
        return None
    if not isinstance(unit, str) or not unit.strip():
        return None
    cleaned = unit.strip()
    if re.fullmatch(r"ratio", cleaned, flags=re.IGNORECASE):
        return None
    return cleaned


def _resolve_consistent_reference(
    rows: list[dict[str, Any]],
    *,
    unit: str | None,
    is_ratio: bool,
    higher_is_better: bool | None,
) -> tuple[ChartReference | None, bool, str | None]:
    """Return (reference, reference_line_applicable, note).

    `reference_line_applicable` is True ONLY when a single verified laboratory
    reference range covers every displayed reading with compatible units.
    """
    verified_lab_refs: set[tuple[str, float]] = set()
    verified_lab_count = 0
    first_lab_ref: ChartReference | None = None
    for row in rows:
        if row.get("laboratory_reference_status") == "reported_range_available":
            parsed = _parse_reference(
                row.get("laboratory_reference_range"),
                source="laboratory",
                unit=unit,
                is_ratio=is_ratio,
                higher_is_better=higher_is_better,
            )
            if parsed is not None:
                verified_lab_count += 1
                verified_lab_refs.add((parsed.comparator, parsed.value))
                if first_lab_ref is None:
                    first_lab_ref = parsed

    if len(verified_lab_refs) > 1:
        return (
            None,
            False,
            "Reference line omitted because laboratory reference ranges differed across reports.",
        )
    if len(verified_lab_refs) == 1 and first_lab_ref is not None:
        if verified_lab_count == len(rows) and len(rows) > 0:
            return first_lab_ref, True, None
        return (
            first_lab_ref,
            False,
            "Shared reference line hidden because laboratory reference coverage was incomplete or unverified on some displayed reports.",
        )

    # Fallback to consistent general desirable range (never flagged as a shared verified lab line)
    desirable_refs: set[tuple[str, float]] = set()
    first_des_ref: ChartReference | None = None
    for row in rows:
        parsed_des = _parse_reference(
            row.get("configured_desirable_range"),
            source="general_desirable",
            unit=unit,
            is_ratio=is_ratio,
            higher_is_better=higher_is_better,
        )
        if parsed_des is not None:
            desirable_refs.add((parsed_des.comparator, parsed_des.value))
            if first_des_ref is None:
                first_des_ref = parsed_des
    if len(desirable_refs) == 1 and first_des_ref is not None:
        return first_des_ref, False, None
    return None, False, None


def _select_same_unit_params(
    requested: list[str],
    params_by_id: dict[str, dict[str, Any]],
) -> tuple[list[str], str | None, bool]:
    """Select up to 3 parameters sharing a single compatible axis unit."""
    chosen: list[str] = []
    if requested:
        for pid in requested:
            if pid in params_by_id and pid not in chosen:
                chosen.append(pid)
    else:
        for pid in _DEFAULT_PRIMARY_ORDER:
            if pid in params_by_id:
                chosen.append(pid)
        if not chosen:
            chosen = list(params_by_id.keys())

    if not chosen:
        return [], None, False

    first_p = params_by_id[chosen[0]]
    first_is_ratio = bool(first_p.get("is_dimensionless_ratio")) or chosen[0] in RATIO_PARAMETERS
    axis_unit = _normalize_unit(first_p.get("unit"), first_is_ratio)

    compatible: list[str] = []
    for pid in chosen:
        p = params_by_id[pid]
        is_ratio = bool(p.get("is_dimensionless_ratio")) or pid in RATIO_PARAMETERS
        p_unit = _normalize_unit(p.get("unit"), is_ratio)
        if is_ratio == first_is_ratio and p_unit == axis_unit:
            compatible.append(pid)
        if len(compatible) == _MAX_SERIES:
            break
    return compatible, axis_unit, first_is_ratio


def _raw_readings_by_param(
    llm_context: dict[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for entry in llm_context.get("parameter_analysis") or []:
        if not isinstance(entry, dict) or not entry.get("parameter"):
            continue
        rows = [
            row
            for row in (entry.get("historical_readings") or [])
            if isinstance(row, dict)
        ]
        out[entry["parameter"]] = sorted(rows, key=lambda r: r.get("date") or "")
    return out


def _detect_intent(
    message: str,
    llm_request: LLMChartRequest | None,
    available_ids: set[str],
) -> tuple[str, list[str], list[int], int | None]:
    cleaned = message.strip().rstrip("?!.")
    if not cleaned or _FOLLOWUP_EXPLAIN_RE.search(cleaned):
        return "none", [], [], None

    explicit_graph = bool(_EXPLICIT_GRAPH_RE.search(cleaned))
    if not explicit_graph and _NO_CHART_RE.search(cleaned):
        return "none", [], [], None

    msg_params = _extract_params(cleaned, available_ids)
    msg_months = _extract_months(cleaned)
    msg_lookback = _extract_lookback_days(cleaned)

    # Prefer validated semantic LLM hint when non-none and not contradicting explicit suppression
    if llm_request and llm_request.kind != "none":
        llm_params = [p for p in llm_request.parameters if p in available_ids][:_MAX_SERIES]
        params = msg_params[:_MAX_SERIES] or llm_params
        months = msg_months or [m for m in llm_request.months if 1 <= m <= 12][:2]
        lookback = msg_lookback or (llm_request.lookback_months * 30 if llm_request.lookback_months else None)
        return llm_request.kind, params, months, lookback

    if _RANGE_COMPARE_RE.search(cleaned):
        kind = "range_indicator" if len(msg_params) == 1 else "bar"
        return kind, msg_params, [], None
    if _COMPARE_REPORTS_RE.search(cleaned) and (
        len(msg_months) == 2
        or len(_ISO_DATE_RE.findall(cleaned)) >= 2
        or len(_REPORT_LABEL_RE.findall(cleaned)) >= 2
        or "report" in cleaned.lower()
    ):
        return "grouped_bar", msg_params, msg_months, None
    if _TREND_RE.search(cleaned) or msg_lookback is not None:
        return "line", msg_params, [], msg_lookback
    if explicit_graph:
        return "auto", msg_params, msg_months, msg_lookback
    return "none", [], [], None


def _build_synthetic_notes(is_synthetic: bool, extra: list[str] | None = None) -> list[str]:
    notes: list[str] = []
    if is_synthetic:
        notes.append("Synthetic software-test data; not for clinical decisions.")
    for item in extra or []:
        if item and item not in notes:
            notes.append(item)
    return notes


def build_report_chart(
    chat_context: dict[str, Any],
    *,
    raw_llm_context: dict[str, Any] | None = None,
    message: str = "",
    reply: str = "",
    history: Sequence[Any] = (),
    llm_chart_request: LLMChartRequest | None = None,
    is_out_of_scope: bool = False,
    is_urgent: bool = False,
    is_boundary_refusal: bool = False,
) -> ReportChatChart | None:
    """Build a strictly data-grounded, validated chart payload or return None."""
    if is_out_of_scope or is_urgent or is_boundary_refusal:
        return None
    if message and _has_identity_conflict(message, chat_context):
        return None
    if reply and _reply_asks_clarification(reply):
        return None

    parameters = chat_context.get("parameters") or []
    if not parameters:
        return None
    params_by_id = {p["parameter"]: p for p in parameters if p.get("parameter")}
    available_ids = set(params_by_id.keys())
    latest_status = chat_context.get("latest_report_status") or {}
    chronology_uncertain = latest_status.get("chronology_uncertain") is True
    is_synthetic = chat_context.get("is_synthetic") is True

    kind, req_params, req_months, lookback_days = _detect_intent(
        message, llm_chart_request, available_ids
    )
    if kind == "none":
        return None

    # Use raw hybrid historical readings when supplied for unit/reference reliability
    raw_by_param = _raw_readings_by_param(raw_llm_context or {})
    if not raw_by_param:
        for p in parameters:
            pid = p["parameter"]
            rows = []
            for r in p.get("all_readings") or []:
                copied = dict(r)
                copied.setdefault("configured_desirable_range", p.get("configured_desirable_range"))
                copied.setdefault("unit", p.get("unit"))
                rows.append(copied)
            raw_by_param[pid] = rows

    if chat_context.get("requested_scope") in ("selected_reports", "latest_two_reports", "all_reports"):
        req_params = chat_context.get("requested_parameters") or req_params
    selected_pids, axis_unit, is_ratio = _select_same_unit_params(req_params, params_by_id)
    if not selected_pids:
        return None

    notes: list[str] = []
    coverage_note: str | None = None

    # ── Single-parameter or multi-parameter current vs reference ─────────────
    if kind == "range_indicator" or (kind == "bar" and _RANGE_COMPARE_RE.search(message)):
        if chronology_uncertain:
            return None
        latest_date = latest_status.get("date")
        latest_label = latest_status.get("report_label")
        series_list: list[ChartSeries] = []
        for pid in selected_pids:
            p_meta = params_by_id[pid]
            rows = [
                r
                for r in raw_by_param.get(pid, [])
                if r.get("date") == latest_date
                and (latest_label is None or r.get("report_label") == latest_label)
            ]
            if not rows:
                continue
            row = rows[-1]
            # Validate compatible unit on reading itself
            row_unit = _normalize_unit(row.get("unit"), is_ratio)
            if row_unit != axis_unit and row_unit is not None:
                continue
            val = _parse_float(row.get("value"))
            if val is None:
                continue
            ref, ref_applicable, ref_note = _resolve_consistent_reference(
                [row],
                unit=axis_unit,
                is_ratio=is_ratio,
                higher_is_better=p_meta.get("higher_is_better"),
            )
            if ref is None:
                if kind == "range_indicator":
                    return None
                continue
            if ref_note:
                notes.append(ref_note)
            series_list.append(
                ChartSeries(
                    parameter=pid,
                    label=_SHORT_LABEL.get(pid, p_meta.get("display_name") or pid),
                    unit=axis_unit,
                    is_dimensionless_ratio=is_ratio,
                    higher_is_better=p_meta.get("higher_is_better"),
                    reference=ref,
                    reference_line_applicable=ref_applicable,
                    points=[
                        ChartPoint(
                            date=latest_date,
                            label=_SHORT_LABEL.get(pid, pid),
                            value=val,
                            display_value=_format_display_num(val, row.get("value")),
                            report_label=row.get("report_label"),
                            date_basis=_short_date_basis(row.get("date_basis")),
                            status=row.get("classification"),
                        )
                    ],
                )
            )
        if not series_list:
            return None
        if len(series_list) == 1 and kind == "range_indicator":
            title = f"{series_list[0].label} vs reference range"
            chart_type = "range_indicator"
            x_label = "Reference comparison"
            y_label = series_list[0].label
        else:
            title = "Current readings vs reference boundaries"
            chart_type = "bar"
            x_label = "Parameter"
            y_label = f"Value ({axis_unit})" if axis_unit else "Ratio value"
            notes.append("Each parameter is compared against its own reference boundary.")
        return ReportChatChart(
            type=chart_type,  # type: ignore[arg-type]
            title=title,
            unit=axis_unit,
            x_axis_label=x_label,
            y_axis_label=y_label,
            series=series_list,
            is_synthetic=is_synthetic,
            notes=_build_synthetic_notes(is_synthetic, notes),
        )

    # All historical / comparison charts require reliable chronology
    if chronology_uncertain:
        return None

    scope = chat_context.get("requested_scope")
    dates = chat_context.get("comparison_dates") if scope in (
        "selected_reports", "latest_two_reports", "all_reports") else None
    if dates is not None:
        dates = set(dates)
        selected_pids = [pid for pid in selected_pids if
                         params_by_id[pid].get("descriptive", {}).get("available")]
        if not selected_pids:
            return None

    # ── Two-report grouped bar comparison (explicit labels/dates or unambiguous months) ──
    explicit_dates = _ISO_DATE_RE.findall(message)
    explicit_labels = [m.group(0).strip() for m in _REPORT_LABEL_RE.finditer(message)]
    explicit_month_days = _extract_month_days(message)
    if kind == "grouped_bar" and dates is None and (
        len(req_months) == 2
        or len(explicit_dates) == 2
        or len(explicit_labels) == 2
        or len(explicit_month_days) == 2
    ):
        dated_buckets = [
            b
            for b in (chat_context.get("reports_by_date") or [])
            if b.get("date") not in (None, "unknown_date")
        ]
        target_pairs: list[tuple[str, str | None]] = []
        if len(explicit_labels) == 2:
            for lbl in explicit_labels:
                lbl_low = lbl.lower()
                matches = [
                    (b["date"], r.get("report_label"))
                    for b in dated_buckets
                    for r in (b.get("readings") or [])
                    if isinstance(r.get("report_label"), str)
                    and r["report_label"].strip().lower() == lbl_low
                ]
                uniq = list(dict.fromkeys(matches))
                if len(uniq) != 1:
                    return None
                target_pairs.append(uniq[0])
        elif len(explicit_dates) == 2:
            for d_str in explicit_dates:
                matches_b = [
                    b for b in dated_buckets if b["date"] == d_str and not b.get("has_multiple_reports")
                ]
                if len(matches_b) != 1:
                    return None
                lbls = sorted({r.get("report_label") for r in (matches_b[0].get("readings") or []) if r.get("report_label")})
                target_pairs.append((d_str, lbls[0] if len(lbls) == 1 else None))
        elif len(explicit_month_days) == 2:
            for m, day_num in explicit_month_days:
                matches_b = [
                    b
                    for b in dated_buckets
                    if _month_day_of(b["date"]) == (m, day_num) and not b.get("has_multiple_reports")
                ]
                if len(matches_b) != 1:
                    return None
                lbls = sorted({r.get("report_label") for r in (matches_b[0].get("readings") or []) if r.get("report_label")})
                target_pairs.append((matches_b[0]["date"], lbls[0] if len(lbls) == 1 else None))
        else:
            # Ambiguous month with >1 report: require explicit date/label instead of silently choosing latest
            for m in req_months:
                matches_b = [
                    b for b in dated_buckets if _month_of(b["date"]) == m and not b.get("has_multiple_reports")
                ]
                if len(matches_b) != 1:
                    return None
                lbls = sorted({r.get("report_label") for r in (matches_b[0].get("readings") or []) if r.get("report_label")})
                target_pairs.append((matches_b[0]["date"], lbls[0] if len(lbls) == 1 else None))

        if len(target_pairs) != 2 or target_pairs[0] == target_pairs[1]:
            return None
        target_pairs.sort(key=lambda pair: pair[0])
        series_list = []
        for pid in selected_pids:
            p_meta = params_by_id[pid]
            pts: list[ChartPoint] = []
            matched_rows: list[dict[str, Any]] = []
            for d, lbl_filter in target_pairs:
                candidates = [
                    r
                    for r in raw_by_param.get(pid, [])
                    if r.get("date") == d and (lbl_filter is None or r.get("report_label") == lbl_filter)
                ]
                if not candidates:
                    continue
                row = candidates[-1]
                row_unit = _normalize_unit(row.get("unit"), is_ratio)
                if row_unit != axis_unit and row_unit is not None:
                    continue
                val = _parse_float(row.get("value"))
                if val is None:
                    continue
                matched_rows.append(row)
                pts.append(
                    ChartPoint(
                        date=d,
                        label=_month_label(d),
                        value=val,
                        display_value=_format_display_num(val, row.get("value")),
                        report_label=row.get("report_label"),
                        date_basis=_short_date_basis(row.get("date_basis")),
                        status=row.get("classification"),
                    )
                )
            if len(pts) != 2:
                continue
            ref, ref_applicable, ref_note = _resolve_consistent_reference(
                matched_rows,
                unit=axis_unit,
                is_ratio=is_ratio,
                higher_is_better=p_meta.get("higher_is_better"),
            )
            if ref_note:
                notes.append(ref_note)
            series_list.append(
                ChartSeries(
                    parameter=pid,
                    label=_SHORT_LABEL.get(pid, p_meta.get("display_name") or pid),
                    unit=axis_unit,
                    is_dimensionless_ratio=is_ratio,
                    higher_is_better=p_meta.get("higher_is_better"),
                    reference=ref,
                    reference_line_applicable=ref_applicable,
                    points=pts,
                )
            )
        if not series_list:
            return None
        return ReportChatChart(
            type="grouped_bar",
            title=f"{_month_label(target_pairs[0][0])} vs {_month_label(target_pairs[1][0])} comparison",
            unit=axis_unit,
            x_axis_label="Report",
            y_axis_label=f"Value ({axis_unit})" if axis_unit else "Ratio value",
            series=series_list,
            is_synthetic=is_synthetic,
            notes=_build_synthetic_notes(is_synthetic, notes),
        )

    # ── Chronological trend / explicit graph request ─────────────────────────
    latest_date_str = latest_status.get("date")
    cutoff_str: str | None = None
    if dates and lookback_days:
        cutoff_str = min(dates)
    elif lookback_days and latest_date_str:
        try:
            cutoff_str = (date.fromisoformat(latest_date_str) - timedelta(days=lookback_days)).isoformat()
        except ValueError:
            cutoff_str = None

    # Real analyzed single-report dates inside the requested window (never invented)
    all_window_dates = sorted(
        {
            b["date"]
            for b in (chat_context.get("reports_by_date") or [])
            if b.get("date") not in (None, "unknown_date")
            and not b.get("has_multiple_reports")
            and (dates is None or b["date"] in dates)
            and (not cutoff_str or b["date"] >= cutoff_str)
        }
    )
    has_any_gap = False

    series_list = []
    max_points = 0
    total_before_filter = 0
    total_after_filter = 0
    for pid in selected_pids:
        p_meta = params_by_id[pid]
        all_rows = [
            r
            for r in raw_by_param.get(pid, [])
            if r.get("date") not in (None, "unknown_date")
        ]
        # Exclude rows with incompatible unit rather than mixing axes
        unit_ok_rows = []
        for r in all_rows:
            row_unit = _normalize_unit(r.get("unit"), is_ratio)
            if row_unit == axis_unit or row_unit is None:
                unit_ok_rows.append(r)
        total_before_filter = max(total_before_filter, len(unit_ok_rows))
        if cutoff_str:
            filtered = [r for r in unit_ok_rows if r["date"] >= cutoff_str]
        else:
            filtered = unit_ok_rows
        if dates is not None:
            filtered = [r for r in filtered if r["date"] in dates]
        total_after_filter = max(total_after_filter, len(filtered))

        pts = []
        valid_rows = []
        for row in filtered:
            val = _parse_float(row.get("value"))
            if val is None:
                continue
            valid_rows.append(row)
            pts.append(
                ChartPoint(
                    date=row["date"],
                    value=val,
                    display_value=_format_display_num(val, row.get("value")),
                    report_label=row.get("report_label"),
                    date_basis=_short_date_basis(row.get("date_basis")),
                    status=row.get("classification"),
                )
            )
        if not pts:
            continue
        present_dates = {pt.date for pt in pts if pt.date}
        gap_dates: list[str] = []
        if len(present_dates) >= 2:
            min_d = min(present_dates)
            max_d = max(present_dates)
            gap_dates = [
                d for d in all_window_dates if min_d < d < max_d and d not in present_dates
            ]
        if gap_dates:
            has_any_gap = True
        ref, ref_applicable, ref_note = _resolve_consistent_reference(
            valid_rows,
            unit=axis_unit,
            is_ratio=is_ratio,
            higher_is_better=p_meta.get("higher_is_better"),
        )
        if ref_note:
            notes.append(ref_note)
        max_points = max(max_points, len(pts))
        series_list.append(
            ChartSeries(
                parameter=pid,
                label=_SHORT_LABEL.get(pid, p_meta.get("display_name") or pid),
                unit=axis_unit,
                is_dimensionless_ratio=is_ratio,
                higher_is_better=p_meta.get("higher_is_better"),
                gap_dates=gap_dates,
                reference=ref,
                reference_line_applicable=ref_applicable,
                points=pts,
            )
        )
    if dates is not None and len(selected_pids) < len(req_params):
        notes.append("The chart shows only comparable measurements sharing one unit, up to three series.")
    if has_any_gap:
        notes.append(
            "Line breaks indicate analyzed report dates where a measurement was unavailable."
        )

    if not series_list:
        return None

    # Explicit single-reading graph falls back to range_indicator only if reliable reference exists
    if max_points < 2:
        if kind == "auto" and len(series_list) == 1 and series_list[0].reference is not None:
            s = series_list[0]
            return ReportChatChart(
                type="range_indicator",
                title=f"{s.label} vs reference range",
                unit=axis_unit,
                x_axis_label="Reference comparison",
                y_axis_label=s.label,
                series=[s],
                is_synthetic=is_synthetic,
                notes=_build_synthetic_notes(is_synthetic, notes),
            )
        return None

    if cutoff_str and total_after_filter < total_before_filter:
        coverage_note = (
            f"Limited coverage: showing {total_after_filter} of {total_before_filter} "
            "available dated reports inside the requested period."
        )

    if max_points == 2:
        chart_type = "bar" if len(series_list) == 1 else "grouped_bar"
    else:
        chart_type = "line"

    if len(series_list) == 1:
        title = (
            f"{series_list[0].label} comparison"
            if chart_type == "bar"
            else f"{series_list[0].label} trend"
        )
        y_label = (
            f"{series_list[0].label} ({axis_unit})"
            if axis_unit
            else series_list[0].label
        )
    else:
        title = "Cholesterol trend" if chart_type == "line" else "Cholesterol comparison"
        y_label = f"Value ({axis_unit})" if axis_unit else "Ratio value"

    return ReportChatChart(
        type=chart_type,  # type: ignore[arg-type]
        title=title,
        unit=axis_unit,
        x_axis_label="Date",
        y_axis_label=y_label,
        series=series_list,
        is_synthetic=is_synthetic,
        coverage_note=coverage_note,
        notes=_build_synthetic_notes(is_synthetic, notes),
    )


def _month_of(iso_date: str) -> int | None:
    try:
        return date.fromisoformat(iso_date).month
    except ValueError:
        return None


def _month_day_of(iso_date: str) -> tuple[int, int] | None:
    try:
        d = date.fromisoformat(iso_date)
        return d.month, d.day
    except ValueError:
        return None


def _extract_month_days(text: str) -> list[tuple[int, int]]:
    pairs: list[tuple[int, int]] = []
    for m in _MONTH_DAY_RE.finditer(text):
        mon1, day1, day2, mon2 = m.groups()
        if mon1 and day1:
            pair = (_MONTH_MAP[mon1.lower()], int(day1))
        else:
            pair = (_MONTH_MAP[mon2.lower()], int(day2))
        if pair not in pairs:
            pairs.append(pair)
    return pairs


def _month_label(iso_date: str) -> str:
    try:
        return date.fromisoformat(iso_date).strftime("%b %Y")
    except ValueError:
        return iso_date
