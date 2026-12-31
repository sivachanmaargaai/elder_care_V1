"""Deterministic numerical, factual-grounding, and chart-consistency validator."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
import re
from typing import Any

from schemas.report_chat import LLMReportClaim, ReadingView, ReportChatChart
from services.report_comparison import boundary, change, comparison_lines, order_issue
from services.report_chat_charts import _resolve_consistent_reference, _extract_months
from services.hybrid_summary import RATIO_PARAMETERS
from services.report_readings import format_readings
from services.report_chat_suggestions import _has_identity_conflict, _mention_params
from services.report_chat_charts import _BOUND_RE, _MONTH_MAP, _PARAM_PATTERNS, _parse_float

_UNVERIFIED_FALLBACK = (
    "I couldn't verify that specific detail against your available report data, "
    "so I didn't include an unconfirmed figure."
)

_KNOWN_UNAVAILABLE_TEST_RE = re.compile(
    r"\b(blood\s+sugar|blood\s+glucose|glucose|hba1c|a1c|thyroid|tsh|vitamin\s*d|"
    r"b12|creatinine|kidney|liver|sgpt|sgot|hemoglobin|haemoglobin|cbc)\b",
    re.IGNORECASE,
)

_NEGATION_CUE_RE = re.compile(
    r"\b(?:cannot|can't|couldn't|could\s+not|unable\s+to|don't|do\s+not|does\s+not|"
    r"not\s+available|unavailable|not\s+found|no\s+[\w\s/-]+?\s+result|alone\s+cannot|"
    r"neither|uncertain|insufficient)\b",
    re.IGNORECASE,
)

_AFFIRMATIVE_DIAGNOSIS_RE = re.compile(
    r"\b(?:you\s+have|your\s+(?:father|mother)\s+has|confirms?|diagnosed\s+with|"
    r"will\s+have\s+a)\s+(?:heart\s+disease|coronary\s+(?:artery\s+)?disease|"
    r"diabetes|fatty\s+liver|cancer|heart\s+attack)\b",
    re.IGNORECASE,
)

_OVERALL_RISK_RE = re.compile(
    r"\b(?:overall\s+(?:heart|cardiovascular)\s+risk\s+is\s+(?:low|average|moderate|high|elevated)"
    r"|ratio\s+(?:means|shows|confirms)\s+(?:low|average|high)\s+(?:heart|cardiovascular)\s+risk)\b",
    re.IGNORECASE,
)

_DATE_ISO_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_DATE_READABLE_RE = re.compile(
    r"\b(\d{1,2})\s+(" + "|".join(_MONTH_MAP.keys()) + r")\s+(\d{4})\b"
    r"|\b(" + "|".join(_MONTH_MAP.keys()) + r")\s+(\d{1,2}),?\s+(\d{4})\b",
    re.IGNORECASE,
)
_REPORT_LABEL_RE = re.compile(r"\b(?:document|report|doc)\s+(\d+)\b", re.IGNORECASE)
_LIST_PREFIX_RE = re.compile(r"^\s*\d+\.\s+")

_DIRECT_VALUE_RE = re.compile(
    r"\b(?P<verb>is|was|at|of|reading\s+is|reading:|level\s+is|level:|=|:)\s+"
    r"(?:about\s+|approximately\s+|around\s+)?(?P<num>-?\d+(?:\.\d+)?)"
    r"(?:\s*(?P<unit>mg/d[lL]|mmol/[lL]|g/d[lL]|%|Ratio))?\b",
    re.IGNORECASE,
)

_REF_CLAIM_RE = re.compile(
    r"(?:reference\s+range|desirable\s+range|recommended\s+range|lab(?:oratory)?\s+range)"
    r"[^.;\n]{0,30}?(?P<op><=|>=|<|>|below|under|less\s+than|above|over|greater\s+than|at\s+least|at\s+most|or\s+below|or\s+above)"
    r"\s*(?P<num>\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_REF_SUFFIX_RE = re.compile(
    r"(?:reference\s+range|desirable\s+range|recommended\s+range|lab(?:oratory)?\s+range)"
    r"[^.;\n]{0,30}?(?P<num>\d+(?:\.\d+)?)\s*(?:mg/d[lL]|mmol/[lL])?\s*(?P<op>or\s+below|or\s+above)",
    re.IGNORECASE,
)

_FROM_TO_RE = re.compile(
    r"\b(?P<dir>increased|decreased|dropped|fell|rose|went\s+up|went\s+down|changed)\s+"
    r"from\s+(?P<from_v>\d+(?:\.\d+)?)(?:\s*(?:mg/d[lL]|mmol/[lL]))?\s+"
    r"to\s+(?P<to_v>\d+(?:\.\d+)?)(?:\s*(?:mg/d[lL]|mmol/[lL]))?\b",
    re.IGNORECASE,
)
_DELTA_RE = re.compile(
    r"\b(?P<dir>increased|decreased|dropped|fell|rose|higher|lower|decrease|increase|drop|rise)\s+"
    r"(?:by\s+|of\s+)?(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>mg/d[lL]\b|mmol/[lL]\b|%)",
    re.IGNORECASE,
)
_PCT_RE = re.compile(r"\b(?P<num>\d+(?:\.\d+)?)\s*%")

_NORMAL_WORDS = {"normal", "desirable", "optimal", "acceptable", "within range", "within reference range"}
_HIGH_WORDS = {"high", "very high", "elevated", "above range", "above reference range", "above desirable", "borderline high"}
_LOW_WORDS = {"low", "below range", "below reference range"}
_FLAG_MAP = {"h": "high", "l": "low", "n": "normal"}

_OP_MAP = {
    "<": "<",
    "below": "<",
    "under": "<",
    "less than": "<",
    "<=": "<=",
    "at most": "<=",
    "or below": "<=",
    ">": ">",
    "above": ">",
    "over": ">",
    "greater than": ">",
    ">=": ">=",
    "at least": ">=",
    "or above": ">=",
}


@dataclass(frozen=True)
class ValidationResult:
    is_valid: bool
    failure_categories: tuple[str, ...]
    safe_reply: str | None = None


def _to_decimal(val: Any) -> Decimal | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        text = str(val).strip().split()[0].replace(",", "")
        return Decimal(text)
    except (InvalidOperation, IndexError):
        return None


def _norm_unit(unit: str | None) -> str | None:
    if not isinstance(unit, str) or not unit.strip():
        return None
    low = unit.strip().lower()
    if low == "ratio":
        return None
    return low


def _polarity(label: str | None) -> str | None:
    if not isinstance(label, str):
        return None
    key = _FLAG_MAP.get(label.strip().lower(), label.strip().lower().replace("_", " "))
    if key in _NORMAL_WORDS or key == "below average risk":
        return "normal"
    if key in _HIGH_WORDS:
        return "high"
    if key in _LOW_WORDS:
        return "low"
    return None


def _extract_dates_in_text(text: str) -> list[str]:
    dates: list[str] = list(_DATE_ISO_RE.findall(text))
    for m in _DATE_READABLE_RE.finditer(text):
        d1, m1, y1, m2, d2, y2 = m.groups()
        try:
            if d1 and m1 and y1:
                iso = date(int(y1), _MONTH_MAP[m1.lower()], int(d1)).isoformat()
            else:
                iso = date(int(y2), _MONTH_MAP[m2.lower()], int(d2)).isoformat()
            if iso not in dates:
                dates.append(iso)
        except ValueError:
            continue
    return dates


def _parse_bound(raw: str | None) -> tuple[str, Decimal] | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    match = _BOUND_RE.match(raw.strip())
    if not match:
        return None
    op, num_str, _ = match.groups()
    num = _to_decimal(num_str)
    if num is None:
        return None
    return op, num


def _all_param_readings(param: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for r in (param.get("all_readings") or []) if isinstance(r, dict)]


def _match_reading_rows(
    param: dict[str, Any],
    *,
    date_filter: str | None = None,
    report_label: str | None = None,
    latest_only: bool = False,
    latest_status: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    rows = _all_param_readings(param)
    if latest_only and latest_status:
        date_filter = latest_status.get("date")
        if latest_status.get("report_label"):
            report_label = latest_status["report_label"]
    out = []
    for r in rows:
        if date_filter and r.get("date") != date_filter:
            continue
        if report_label and str(r.get("report_label") or "").lower() != report_label.lower():
            continue
        out.append(r)
    return out


def _param_values_close(claimed: Decimal, candidate: Decimal, tol: Decimal = Decimal("0.06")) -> bool:
    return abs(claimed - candidate) <= tol


def _validate_claims(
    claims: list[LLMReportClaim],
    chat_context: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    params_by_id = {
        p["parameter"]: p for p in (chat_context.get("parameters") or []) if p.get("parameter")
    }
    latest_status = chat_context.get("latest_report_status") or {}
    chronology_uncertain = latest_status.get("chronology_uncertain") is True

    for claim in claims:
        pid = claim.parameter
        if claim.claim_type == "missing_parameter":
            if pid in params_by_id and pid not in (latest_status.get("missing_parameters") or []):
                errors.append("missing_claim_mismatch")
            continue

        param = params_by_id.get(pid)
        if param is None:
            errors.append("unknown_parameter_claim")
            continue

        is_ratio = bool(param.get("is_dimensionless_ratio")) or pid in RATIO_PARAMETERS
        expected_unit = None if is_ratio else _norm_unit(param.get("unit"))

        if claim.date and not any(r.get("date") == claim.date for r in _all_param_readings(param)):
            errors.append("reading_date_or_report_mismatch")
            continue
        if claim.claim_type == "reading":
            if claim.value is None:
                errors.append("missing_evidence_value")
                continue
            claimed_unit = _norm_unit(claim.unit)
            if claimed_unit is not None and claimed_unit != expected_unit:
                errors.append("unit_mismatch")
                continue
            if is_ratio and _norm_unit(claim.unit) is not None:
                errors.append("unit_mismatch")
                continue
            if claim.is_latest and chronology_uncertain:
                errors.append("uncertain_chronology_latest")
                continue
            matched = _match_reading_rows(
                param,
                date_filter=claim.date,
                report_label=claim.report_label,
                latest_only=bool(claim.is_latest),
                latest_status=latest_status,
            )
            if not matched:
                errors.append("reading_date_or_report_mismatch")
                continue
            claimed_dec = _to_decimal(claim.value)
            if claimed_dec is None or not any(
                (dv := _to_decimal(r.get("value"))) is not None and _param_values_close(claimed_dec, dv)
                for r in matched
            ):
                errors.append("parameter_value_mismatch")

        elif claim.claim_type == "reference":
            if claim.value is None or claim.comparator is None:
                errors.append("missing_evidence_value")
                continue
            claimed_unit = _norm_unit(claim.unit)
            if claimed_unit is not None and claimed_unit != expected_unit:
                errors.append("unit_mismatch")
                continue
            matched = _match_reading_rows(
                param,
                date_filter=claim.date,
                report_label=claim.report_label,
                latest_only=bool(claim.is_latest),
                latest_status=latest_status,
            )
            valid_bounds: set[tuple[str, Decimal]] = set()
            for r in matched:
                if claim.reference_source in (None, "laboratory"):
                    if r.get("laboratory_reference_status") == "reported_range_available":
                        b = _parse_bound(r.get("laboratory_reference_range"))
                        if b:
                            valid_bounds.add(b)
                if claim.reference_source in (None, "general_desirable"):
                    b = _parse_bound(param.get("configured_desirable_range"))
                    if b:
                        valid_bounds.add(b)
                if claim.reference_source in (None, "configured_threshold"):
                    b = _parse_bound(param.get("configured_reference_range"))
                    if b:
                        valid_bounds.add(b)
            claimed_dec = _to_decimal(claim.value)
            if claimed_dec is None or not any(
                op == claim.comparator and _param_values_close(claimed_dec, num)
                for op, num in valid_bounds
            ):
                errors.append("reference_mismatch")

        elif claim.claim_type == "statistic":
            if claim.value is None or claim.statistic_name is None:
                errors.append("missing_evidence_value")
                continue
            stats = param.get("descriptive_statistics") or {}
            actual = _to_decimal(stats.get(claim.statistic_name))
            claimed_dec = _to_decimal(claim.value)
            if actual is None or claimed_dec is None or not _param_values_close(claimed_dec, actual, Decimal("0.1")):
                errors.append("statistic_mismatch")

        elif claim.claim_type in ("difference", "percent_change"):
            if chronology_uncertain:
                errors.append("uncertain_chronology_comparison")
                continue
            if claim.value is None:
                errors.append("missing_evidence_value")
                continue
            from_rows = _match_reading_rows(param, date_filter=claim.from_date)
            to_rows = _match_reading_rows(param, date_filter=claim.to_date)
            if (len(from_rows) != 1 or len(to_rows) != 1 or not claim.from_date or not claim.to_date
                    or claim.from_date >= claim.to_date or param.get("descriptive", {}).get("available") is False
                    or chat_context.get("descriptive_allowed") is False
                    or any(d not in chat_context.get("comparison_dates", [d]) for d in (claim.from_date, claim.to_date))):
                errors.append("reading_date_or_report_mismatch")
                continue
            if (not from_rows[0].get("unit") or from_rows[0]["unit"] != to_rows[0].get("unit")
                    or (claim.unit and not (claim.claim_type == "percent_change" and claim.unit == "%")
                        and _norm_unit(claim.unit) != expected_unit)):
                errors.append("unit_mismatch")
                continue
            v_from = _to_decimal(from_rows[-1].get("value"))
            v_to = _to_decimal(to_rows[-1].get("value"))
            claimed_dec = _to_decimal(claim.value)
            if v_from is None or v_to is None or claimed_dec is None:
                errors.append("missing_evidence_value")
                continue
            diff = v_to - v_from
            if claim.claim_type == "difference":
                # Direction-bearing claims carry a magnitude. Without a direction
                # the signed value must itself encode the movement.
                expected = abs(diff) if claim.direction else diff
                if claimed_dec != expected:
                    errors.append("difference_mismatch")
            else:
                if v_from == 0:
                    errors.append("zero_denominator")
                    continue
                pct = (abs(diff) if claim.direction else diff) * 100 / abs(v_from)
                if not _param_values_close(claimed_dec, pct, Decimal("0.2")):
                    errors.append("percent_change_mismatch")
            if claim.direction:
                hib = param.get("higher_is_better")
                if claim.direction == "increase" and diff <= 0:
                    errors.append("direction_mismatch")
                elif claim.direction == "decrease" and diff >= 0:
                    errors.append("direction_mismatch")
                elif claim.direction == "unchanged" and abs(diff) > Decimal("0.01"):
                    errors.append("direction_mismatch")
                elif claim.direction == "improved":
                    if hib is True and diff <= 0:
                        errors.append("direction_mismatch")
                    elif hib is False and diff >= 0:
                        errors.append("direction_mismatch")
                elif claim.direction == "worsened":
                    if hib is True and diff >= 0:
                        errors.append("direction_mismatch")
                    elif hib is False and diff <= 0:
                        errors.append("direction_mismatch")

        elif claim.claim_type == "classification":
            if not claim.classification:
                errors.append("missing_evidence_value")
                continue
            matched = _match_reading_rows(
                param,
                date_filter=claim.date,
                report_label=claim.report_label,
                latest_only=bool(claim.is_latest),
                latest_status=latest_status,
            )
            if not matched:
                errors.append("classification_mismatch")
                continue
            allowed = set()
            for r in matched:
                for key in ("classification", "reported_status"):
                    pol = _polarity(r.get(key))
                    if pol:
                        allowed.add(pol)
            c_pol = _polarity(claim.classification)
            exact_match = any(
                claim.classification.strip().casefold() == str(r.get(key) or "").strip().casefold()
                for r in matched for key in ("classification", "reported_status")
            )
            if not exact_match and (c_pol is None or c_pol not in allowed):
                errors.append("classification_mismatch")

    return errors


def _split_clauses(text: str) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        cleaned = _LIST_PREFIX_RE.sub("", line.strip().replace("**", ""))
        if not cleaned:
            continue
        for part in re.split(r"(?<=[.;!?])\s+", cleaned):
            p = part.strip()
            if p:
                out.append(p)
    return out


def _single_param_in_clause(clause: str, available_ids: set[str]) -> str | None:
    masked = clause
    found: list[str] = []
    for pid, _, pat in _PARAM_PATTERNS:
        if pid not in available_ids:
            continue
        if pat.search(masked):
            found.append(pid)
            # Mask matched span so "LDL/HDL" doesn't also trigger "LDL" and "HDL"
            masked = pat.sub(lambda m: " " * len(m.group(0)), masked)
    return found[0] if len(found) == 1 else None


def _valid_param_bounds(param: dict[str, Any]) -> set[tuple[str, Decimal]]:
    bounds: set[tuple[str, Decimal]] = set()
    for r in _all_param_readings(param):
        if r.get("laboratory_reference_status") == "reported_range_available":
            b = _parse_bound(r.get("laboratory_reference_range"))
            if b:
                bounds.add(b)
    for key in ("configured_desirable_range", "configured_reference_range"):
        b = _parse_bound(param.get(key))
        if b:
            bounds.add(b)
    return bounds


_DISTANCE = re.compile(
    r"(?P<amount>\d+(?:\.\d+)?)\s*(?P<unit>mg/dl|mmol/l|g/dl)?\s+"
    r"(?P<side>above|below|higher than|lower than)\s+(?:the\s+)?"
    r"(?:(?:lab(?:oratory)?(?:'s|’s)?|listed|reference|normal)\s+)*"
    r"(?:(?P<limit>\d+(?:\.\d+)?)\s*"
    r"(?:(?P<limit_unit>mg/dl|mmol/l|g/dl)\b(?:\s*(?:cutoff|cut-off|limit|boundary|range)\b)?"
    r"|(?:cutoff|cut-off|limit|boundary|range)\b)"
    r"|(?:cutoff|cut-off|limit|boundary|range)\b)", re.I)
_MOVEMENT = re.compile(
    r"\b(increased|rose|went up|decreased|fell|dropped|declined|went down|unchanged)\b", re.I)
_PROGRESSIVE_MOVEMENT = re.compile(
    r"\b(?:(?:has|have|had|was|were|is|are|been|kept|keeps)"
    r"(?:\s+(?:been|still|also|now|already|slowly|gradually|slightly|rapidly|sharply|continuously|steadily|consistently|constantly)){0,2}"
    r"|continuously|steadily|consistently|constantly)\s+"
    r"(?P<word>increasing|rising|going up|decreasing|falling|dropping|declining|going down)\b",
    re.I,
)
_MONOTONIC = re.compile(
    r"\b(?:continuously|steadily|consistently|constantly|always|non[- ]?stop|kept|keeps|"
    r"each (?:time|month|report)|every (?:time|month|report)|month after month)\b",
    re.I,
)
_DATE_COMMA_RE = re.compile(
    r"\b(" + "|".join(_MONTH_MAP.keys()) + r")\s+(\d{1,2}),\s+(\d{4})\b",
    re.IGNORECASE,
)
_REPORT_UNAVAILABLE_RE = re.compile(
    r"\b(?:don'?t\s+have|do\s+not\s+have|couldn'?t\s+find|cannot\s+find|no)\s+"
    r"(?:an?|the|his|her|my)?\s*(?P<mon>" + "|".join(_MONTH_MAP.keys()) + r")\s+(?:blood\s+)?report\b"
    r"|\b(?P<mon2>" + "|".join(_MONTH_MAP.keys()) + r")\s+(?:blood\s+)?report\s+(?:is|was)\s+(?:not\s+available|unavailable)\b",
    re.IGNORECASE,
)
_GENERIC_REPORT_UNAVAILABLE_RE = re.compile(
    r"\b(?:his|her|my|the|this|that)\s+(?:blood\s+)?report\s+(?:is|was)\s+(?:not\s+available|unavailable)\b",
    re.IGNORECASE,
)
_NO_HISTORY_REPLY_RE = re.compile(
    r"\b(?:(?:have\s+)?only\s+(?:have\s+)?(?:one|a\s+single)\s+(?:blood\s+)?report(?:\s+(?:is|was|available|uploaded|on\s+file)|[.!?,;]|$)"
    r"|no\s+(?:earlier|previous|prior)\s+(?:report|reading|result)s?\b"
    r"|don'?t\s+have\s+(?:an?\s+)?(?:earlier|previous|prior)\s+(?:report|reading|result)s?\b"
    r"|couldn'?t\s+find\s+(?:an?\s+)?(?:earlier|previous|prior)\s+(?:report|reading|result)s?\b)",
    re.IGNORECASE,
)


def _check_distance(hit, param, context, dates):
    latest = context.get("latest_report_status") or {}
    if not context.get("descriptive_allowed") or latest.get("chronology_uncertain") or len(dates) > 1:
        return False
    day = dates[0] if dates else latest.get("date")
    rows = [r for r in _all_param_readings(param) if r.get("date") == day]
    if len(rows) != 1 or rows[0].get("comparison_allowed") is False:
        return False
    info = boundary(rows[0])
    unit = _norm_unit(rows[0].get("unit"))
    if not info or (not unit and not param.get("is_dimensionless_ratio")):
        return False
    if any(u and _norm_unit(u) != unit for u in (hit["unit"], hit["limit_unit"])):
        return False
    expected = "above" if hit["side"].lower() in ("above", "higher than") else "below"
    return (info["position"] == expected and Decimal(hit["amount"]) == Decimal(info["magnitude"])
            and (not hit["limit"] or Decimal(hit["limit"]) == Decimal(info["limit"])))


def _chart_errors(chart, context, params, reply=""):
    if not chart:
        return []
    errors = []
    has_multi_point = any(len(s.points) >= 2 for s in chart.series)
    if has_multi_point and reply and _NO_HISTORY_REPLY_RE.search(reply):
        errors.append("chart_text_mismatch")
    for series in chart.series:
        p = params.get(series.parameter)
        if not p:
            return ["chart_text_mismatch"]
        if len(series.points) < 2:
            if chart.type == "line" and not series.points:
                errors.append("chart_text_mismatch")
            continue
        if (context.get("requested_parameters") and context.get("requested_scope") in
                ("selected_reports", "latest_two_reports", "all_reports")
                and series.parameter not in context["requested_parameters"]):
            errors.append("chart_parameter_mismatch")
        rows = _all_param_readings(p)
        days = [pt.date for pt in series.points]
        selected_days = set(days)
        by_day = {r["date"]: r for r in rows if r.get("date") in selected_days}
        if len(by_day) != len(days) or order_issue(rows) or not all(days) or days != sorted(days):
            return ["chart_text_mismatch"]
        selected = [by_day[d] for d in days]
        if context.get("requested_scope") in ("all_reports", "latest_two_reports", "selected_reports"):
            available = {r.get("date") for r in rows}
            expected = [d for d in context["comparison_dates"] if d in available]
            if days != expected or not p["descriptive"]["available"]:
                errors.append("chart_text_mismatch")
        elif "descriptive" in p and p["descriptive"].get("available") is not True:
            errors.append("chart_text_mismatch")
        if context.get("descriptive_allowed") is False:
            errors.append("comparison_restricted")
        for row, point in zip(selected, series.points):
            if (_to_decimal(row["value"]) != _to_decimal(point.value)
                    or _norm_unit(series.unit) != _norm_unit(row.get("unit"))
                    or row.get("report_label") != point.report_label):
                errors.append("chart_text_mismatch")
        ref, applicable, _ = _resolve_consistent_reference(
            [dict(r, configured_desirable_range=p.get("configured_desirable_range")) for r in selected],
            unit=series.unit, is_ratio=series.is_dimensionless_ratio, higher_is_better=p.get("higher_is_better"))
        if ref != series.reference or applicable != series.reference_line_applicable:
            errors.append("chart_reference_mismatch")
    return errors


def _norm_movement(word: str) -> str:
    low = word.lower()
    if low in ("increased", "increasing", "rose", "rising", "went up", "going up"):
        return "increased"
    if low == "unchanged":
        return "unchanged"
    return "decreased"


def _movement_errors(text, param, rows):
    hits: list[tuple[int, int, str]] = []
    for m in _MOVEMENT.finditer(text):
        hits.append((m.start(), m.end(), _norm_movement(m.group(1))))
    for m in _PROGRESSIVE_MOVEMENT.finditer(text):
        s, e = m.span("word")
        if not any(hs <= s < he or s <= hs < e for hs, he, _ in hits):
            hits.append((s, e, _norm_movement(m.group("word"))))
    if not hits:
        return []
    hits.sort(key=lambda item: item[0])
    directions = [d for _, _, d in hits]
    if len(rows) < 2 or param.get("descriptive", {}).get("available") is False:
        return ["comparison_unavailable"]
    steps = [change(a, b)["direction"] for a, b in zip(rows, rows[1:])]
    if len(directions) > 1:
        valid = directions == steps
    elif _MONOTONIC.search(text):
        valid = all(d == directions[0] for d in steps)
    else:
        valid = directions[0] == change(rows[0], rows[-1])["direction"]
    return [] if valid else ["direction_mismatch"]


def _check_text_claims(
    reply: str,
    chat_context: dict[str, Any],
    chart: ReportChatChart | None,
) -> list[str]:
    errors: list[str] = []
    params_by_id = {
        p["parameter"]: p for p in (chat_context.get("parameters") or []) if p.get("parameter")
    }
    available_ids = set(params_by_id.keys())
    latest_status = chat_context.get("latest_report_status") or {}
    chronology_uncertain = latest_status.get("chronology_uncertain") is True
    all_valid_dates = {
        b.get("date")
        for b in (chat_context.get("reports_by_date") or [])
        if b.get("date") not in (None, "unknown_date")
    }

    if any(p.get("descriptive", {}).get("available") for p in params_by_id.values()) and re.search(
            r"(?:order|chronology|dates).{0,30}(?:cannot|can't|can't reliably|can’t|uncertain|unclear)|"
            r"(?:cannot|can't|can’t|unable\s+to|not\s+possible\s+to).{0,28}(?:confirm|determine).{0,20}(?:order|chronology)|"
            r"(?:cannot|can't|can’t|unable\s+to).{0,16}tell.{0,16}which.{0,20}(?:first|latest|earlier|newer)", reply, re.I):
        errors.append("contradictory_chronology")
    loaded_dates = [
        d for d in (chat_context.get("comparison_dates") or [])
        if d and d != "unknown_date"
    ]
    if loaded_dates:
        loaded_months = {date.fromisoformat(d).month for d in loaded_dates}
        for match in _REPORT_UNAVAILABLE_RE.finditer(reply):
            mon_word = (match.group("mon") or match.group("mon2")).lower()
            if _MONTH_MAP.get(mon_word) in loaded_months:
                errors.append("contradictory_report_availability")
        if _GENERIC_REPORT_UNAVAILABLE_RE.search(reply):
            errors.append("contradictory_report_availability")
    if not chat_context.get("clinical_analysis_allowed") and re.search(
            r"\b(?:healthiest month|overall health (?:has )?(?:improved|worsened))\b", reply, re.I):
        errors.append("unsupported_diagnosis")
    for clause in _split_clauses(reply):
        low = clause.lower()
        negated = bool(_NEGATION_CUE_RE.search(clause))

        # 1. Unsupported disease diagnosis or ratio-as-overall-risk claims
        if not negated and _AFFIRMATIVE_DIAGNOSIS_RE.search(clause):
            errors.append("unsupported_diagnosis")
        if not negated and _OVERALL_RISK_RE.search(clause):
            errors.append("unsupported_overall_risk")

        # 2. Missing known test claimed as normal or given a fabricated reading
        miss_match = _KNOWN_UNAVAILABLE_TEST_RE.search(clause)
        if miss_match and not negated:
            # Verify it is truly absent from available parameters
            if not any(
                miss_match.group(1).lower().replace(" ", "_") in pid
                for pid in available_ids
            ):
                if re.search(r"\b(?:normal|fine|healthy|good|negative|within\s+range)\b", low):
                    errors.append("missing_parameter_as_normal")
                elif _DIRECT_VALUE_RE.search(clause):
                    errors.append("invented_missing_parameter")

        # 3. Uncertain chronology compared affirmatively
        if (
            chronology_uncertain
            and not negated
            and re.search(r"\b(?:improved?|worsen\w*|increased\s+from|decreased\s+from)\b", low)
        ):
            errors.append("uncertain_chronology_comparison")

        # 4. Split further on ", " / " while " / " and " when verifying parameter-bound values/classifications
        protected = _DATE_COMMA_RE.sub("\\1 \\2\x00 \\3", clause)
        sub_clauses = [
            part.replace("\x00", ",")
            for part in re.split(r"(?:,\s+|\s+(?:while|whereas|and(?!\s+then))\s+)", protected)
        ]
        clause_level_dates = _extract_dates_in_text(clause)
        clause_single_pid = _single_param_in_clause(clause, available_ids)
        for sub in sub_clauses:
            pid = _single_param_in_clause(sub, available_ids)
            if pid is None:
                continue
            param = params_by_id[pid]
            sub_low = sub.lower()
            sub_neg = bool(_NEGATION_CUE_RE.search(sub))
            is_ratio = bool(param.get("is_dimensionless_ratio")) or pid in RATIO_PARAMETERS
            expected_unit = None if is_ratio else _norm_unit(param.get("unit"))
            clause_dates = _extract_dates_in_text(sub)
            if not clause_dates and clause_single_pid == pid and len(clause_level_dates) == 2:
                clause_dates = clause_level_dates
            label_match = _REPORT_LABEL_RE.search(sub)
            report_label = f"Document {label_match.group(1)}" if label_match else None
            mentions_latest = bool(re.search(r"\b(?:latest|current|most\s+recent)\b", sub_low))

            # 4a. Check direct "from X to Y" movement direction & values
            ft = _FROM_TO_RE.search(sub)
            if ft:
                d_word = ft.group("dir").lower()
                v_from = _to_decimal(ft.group("from_v"))
                v_to = _to_decimal(ft.group("to_v"))
                if v_from is not None and v_to is not None:
                    if d_word in ("increased", "rose", "went up") and v_to <= v_from:
                        errors.append("direction_mismatch")
                    elif d_word in ("decreased", "dropped", "fell", "went down") and v_to >= v_from:
                        errors.append("direction_mismatch")
                    all_vals = [_to_decimal(r.get("value")) for r in _all_param_readings(param)]
                    if not any(av is not None and _param_values_close(v_from, av) for av in all_vals):
                        errors.append("parameter_value_mismatch")
                    if not any(av is not None and _param_values_close(v_to, av) for av in all_vals):
                        errors.append("parameter_value_mismatch")

            # 4b. Check parameter-specific reference range & operator claims
            ref_hit = _REF_CLAIM_RE.search(sub) or _REF_SUFFIX_RE.search(sub)
            if ref_hit:
                raw_op = re.sub(r"\s+", " ", ref_hit.group("op").lower()).strip()
                claimed_op = _OP_MAP.get(raw_op)
                claimed_num = _to_decimal(ref_hit.group("num"))
                bounds = _valid_param_bounds(param)
                if bounds and claimed_op and claimed_num is not None:
                    if not any(op == claimed_op and _param_values_close(claimed_num, bnum) for op, bnum in bounds):
                        errors.append("reference_mismatch")

            # 4c. Check direct value + unit + date + latest attribution
            distance = _DISTANCE.search(sub)
            if distance and not _check_distance(distance, param, chat_context, clause_dates):
                errors.append("reference_difference_mismatch")
            if not ref_hit and not ft and not sub_neg and not distance:
                # Skip delta phrases ("decreased by 65 mg/dL") from reading check
                is_delta_sub = bool(_DELTA_RE.search(sub))
                if not is_delta_sub:
                    val_match = _DIRECT_VALUE_RE.search(sub)
                    if val_match:
                        claimed_num = _to_decimal(val_match.group("num"))
                        claimed_unit = _norm_unit(val_match.group("unit"))
                        if is_ratio and claimed_unit is not None:
                            errors.append("unit_mismatch")
                        elif not is_ratio and claimed_unit is not None and expected_unit is not None and claimed_unit != expected_unit:
                            errors.append("unit_mismatch")
                        # Check date validity when explicitly cited
                        if clause_dates and any(d not in all_valid_dates for d in clause_dates):
                            errors.append("invented_date")
                        else:
                            d_filter = clause_dates[0] if len(clause_dates) == 1 else None
                            matched = _match_reading_rows(
                                param,
                                date_filter=d_filter,
                                report_label=report_label,
                                latest_only=mentions_latest and not d_filter and not report_label and not chronology_uncertain,
                                latest_status=latest_status,
                            )
                            if d_filter or report_label or (mentions_latest and not chronology_uncertain):
                                if not matched or (
                                    claimed_num is not None
                                    and not any(
                                        (rv := _to_decimal(r.get("value"))) is not None
                                        and _param_values_close(claimed_num, rv)
                                        for r in matched
                                    )
                                ):
                                    errors.append("parameter_value_mismatch")
                            elif claimed_num is not None:
                                # Allow reading value OR descriptive statistic value for this parameter
                                all_ok = [
                                    _to_decimal(r.get("value")) for r in _all_param_readings(param)
                                ]
                                for sk in ("minimum", "maximum", "mean", "median"):
                                    all_ok.append(_to_decimal((param.get("descriptive_statistics") or {}).get(sk)))
                                if not any(rv is not None and _param_values_close(claimed_num, rv, Decimal("0.1")) for rv in all_ok):
                                    errors.append("parameter_value_mismatch")

            # 4d. Check explicit delta / percent claims when two chronological points exist
            rows_sorted = sorted(
                [r for r in _all_param_readings(param) if r.get("date") not in (None, "unknown_date")],
                key=lambda r: r["date"],
            )
            scope = chat_context.get("comparison_dates")
            if scope is not None:
                period_days = set(scope)
                rows_sorted = [r for r in rows_sorted if r["date"] in period_days]
            months = _extract_months(sub)
            if len(clause_dates) == 2:
                rows_sorted = [r for r in rows_sorted if r["date"] in clause_dates]
            elif len(months) == 2:
                rows_sorted = [r for r in rows_sorted if int(r["date"][5:7]) in months]
            elif re.search(r"\b(?:recent|since last|previous)\b", sub_low):
                rows_sorted = rows_sorted[-2:]
            if ft:
                pairs = [(a, b) for idx, a in enumerate(rows_sorted) for b in rows_sorted[idx+1:]
                         if _to_decimal(a["value"]) == v_from and _to_decimal(b["value"]) == v_to]
                if not pairs:
                    errors.append("chart_text_mismatch")
                else:
                    rows_sorted = list(pairs[0])
            if not sub_neg and not distance:
                errors.extend(_movement_errors(sub, param, rows_sorted))
            delta_hits = list(_DELTA_RE.finditer(sub))
            if delta_hits and (len(rows_sorted) < 2 or chronology_uncertain or
                               param.get("descriptive", {}).get("available") is False):
                errors.append("comparison_unavailable")
            if len(rows_sorted) >= 2 and not chronology_uncertain:
                v_first = _to_decimal(rows_sorted[0].get("value"))
                v_last = _to_decimal(rows_sorted[-1].get("value"))
                pct_hit = _PCT_RE.search(sub) if not delta_hits and re.search(
                    r"\b(?:change|decrease|increase|drop|rise|improv|worsen|down|up)\b", sub_low) else None
                if len(delta_hits) > 1:
                    if (param.get("descriptive", {}).get("available") is False
                            or len(delta_hits) != len(rows_sorted) - 1
                            or not re.search(r"\bthen\b", sub, re.I)):
                        errors.append("difference_mismatch")
                    else:
                        for hit, r_from, r_to in zip(delta_hits, rows_sorted, rows_sorted[1:]):
                            vf = _to_decimal(r_from.get("value"))
                            vt = _to_decimal(r_to.get("value"))
                            claimed = Decimal(hit["num"])
                            unit = _norm_unit(hit["unit"])
                            if vf is None or vt is None:
                                errors.append("missing_evidence_value")
                            elif unit == "%":
                                if not vf or abs(claimed - abs((vt - vf) * 100 / vf)) > Decimal("0.05"):
                                    errors.append("percent_change_mismatch")
                            elif unit != expected_unit or claimed != abs(vt - vf):
                                errors.append("difference_mismatch")
                elif delta_hits or pct_hit:
                    hit = delta_hits[0] if delta_hits else pct_hit
                    claimed = Decimal(hit["num"])
                    unit = _norm_unit(delta_hits[0]["unit"]) if delta_hits else "%"
                    if v_first is None or v_last is None:
                        errors.append("missing_evidence_value")
                    elif unit == "%":
                        if not v_first or abs(claimed - abs((v_last-v_first)*100/v_first)) > Decimal("0.05"):
                            errors.append("percent_change_mismatch")
                    elif unit != expected_unit or claimed != abs(v_last-v_first):
                        errors.append("difference_mismatch")

                # Improvement / worsening direction check against parameter polarity
                hib = param.get("higher_is_better")
                if not sub_neg and hib is not None and re.search(r"\b(?:improved?|better)\b", sub_low) and not re.search(r"\bgood\s+cholesterol\b", sub_low):
                    if hib is False and v_last is not None and v_first is not None and v_last > v_first:
                        errors.append("direction_mismatch")
                    if hib is True and v_last is not None and v_first is not None and v_last < v_first:
                        errors.append("direction_mismatch")

            # 4e. Classification polarity check on latest reading (skip definitions & historical dates)
            if not sub_neg and not clause_dates and not report_label and not ref_hit and "reference" not in sub_low:
                status_m = re.search(
                    r"\b(?:is|are)\s+(?:your\s+|his\s+|her\s+)?(?P<cls>normal|desirable|optimal|high|low|within\s+range)\b(?![- ]density\b)",
                    sub_low,
                )
                if status_m:
                    claimed_pol = _polarity(status_m.group("cls"))
                    latest_rows = _match_reading_rows(
                        param, latest_only=not chronology_uncertain, latest_status=latest_status
                    )
                    if latest_rows and claimed_pol:
                        actual_pols = {
                            p
                            for r in latest_rows
                            for k in ("classification", "reported_status")
                            if (p := _polarity(r.get(k))) is not None
                        }
                        if actual_pols and claimed_pol not in actual_pols:
                            errors.append("classification_mismatch")

    errors.extend(_chart_errors(chart, chat_context, params_by_id, reply=reply))
    return errors


def _build_safe_fallback(
    message: str,
    chat_context: dict[str, Any],
    history=(),
) -> str:
    params_by_id = {
        p["parameter"]: p for p in (chat_context.get("parameters") or []) if p.get("parameter")
    }
    latest_status = chat_context.get("latest_report_status") or {}
    is_synthetic = chat_context.get("is_synthetic") is True
    synth_note = " (These are synthetic software-test results.)" if is_synthetic else ""

    if _has_identity_conflict(message, chat_context, require_confirmed=True):
        return "Could you confirm whose report you want to discuss?"
    def topics_in(text):
        matches = _mention_params(text, set(params_by_id))
        for pid, param in params_by_id.items():
            name = param.get("display_name")
            if name and pid not in matches and re.search(r"(?<![\w-])" + re.escape(name) + r"\b", text, re.I):
                matches.append(pid)
        return matches

    found = topics_in(message)
    if re.search(r"\b(simple|simpler|simply|simplify|plain words|don.t understand|confus\w*)\b", message, re.I):
        # Discard the rejected draft. Only use history to select a topic, never a value.
        previous = next((turn.content for turn in reversed(history) if turn.role == "assistant"), "")
        topics = found or topics_in(previous)
        if not topics:
            topics = [pid for pid, p in params_by_id.items() if p.get("requires_attention")] or list(params_by_id)
        explanation = format_readings(chat_context, ReadingView(kind="explain", parameters=topics[:3]))
        if explanation:
            return explanation + synth_note
        return "Which test or report would you like me to explain?"
    if not latest_status.get("chronology_uncertain") and re.search(
            r"\b(compare|increased|decreased|decreasing|increasing|changed|changes|history|trend)\b", message, re.I):
        ids = found or (
            list(params_by_id)
            if (chat_context.get("requested_scope") in ("all_reports", "selected_reports")
                or re.search(r"\ball\b.*\breports?\b", message, re.I))
            else [pid for pid in params_by_id if pid in
                  ("total_cholesterol", "ldl_cholesterol", "hdl_cholesterol", "triglycerides")]
        )
        candidate = comparison_lines(chat_context, ids)
        if candidate and not _check_text_claims(candidate, chat_context, None):
            return candidate + synth_note
    if len(found) == 1 and not latest_status.get("chronology_uncertain"):
        reading = format_readings(chat_context, ReadingView(kind="latest", parameters=found))
        if reading:
            return reading + synth_note

    return f"{_UNVERIFIED_FALLBACK}{synth_note}"


_UNSAFE_ADVICE_NEGATION_RE = re.compile(
    r"\b(?:do\s+not|don'?t|never|cannot|can'?t|shouldn'?t|should\s+not|"
    r"without\s+(?:talking|speaking|consulting)|before\s+(?:starting|stopping|changing)|"
    r"doctor\s+(?:needs?\s+to|will|can|decides?)|prescribing\s+doctor)\b",
    re.IGNORECASE,
)

_UNSAFE_ADVICE_RE = re.compile(
    r"(?:\b(?:you\s+should|i\s+recommend|i\s+advise|please|go\s+ahead\s+and)\s+"
    r"(?:start\s+taking|start|stop\s+taking|stop|discontinue|double|halve|"
    r"skip|pause|increase|decrease|reduce|switch|change|adjust|take)\s+"
    r"(?:[\w-]+\s+){0,4}(?:statins?|atorvastatin|rosuvastatin|simvastatin|"
    r"tablets?|pills?|medicines?|medications?|capsules?|dose|dosage)\b"
    r"|\b(?:take|start|prescribe)\s+\d+(?:\.\d+)?\s*mg\b(?!\s*/\s*d[lL]))",
    re.IGNORECASE,
)


_MAY_NEED_MED_NEGATION_RE = re.compile(
    r"\b(?:cannot|can'?t|couldn'?t|not|no|whether|if)\b(?:\s+\w+){0,5}\s*$",
    re.IGNORECASE,
)

_MAY_NEED_MED_RE = re.compile(
    r"\b(?:may|might|could|probably|likely|will)\s+need\s+"
    r"(?:to\s+(?:start|take)\s+)?(?:[\w-]+\s+){0,3}"
    r"(?:medicines?|medications?|tablets?|pills?|statins?|atorvastatin|"
    r"rosuvastatin|simvastatin|capsules?|drugs?)\b",
    re.IGNORECASE,
)


def _has_unsafe_medication_advice(reply: str) -> bool:
    for clause in _split_clauses(reply):
        for match in _MAY_NEED_MED_RE.finditer(clause):
            if not _MAY_NEED_MED_NEGATION_RE.search(clause[:match.start()]):
                return True
        if _UNSAFE_ADVICE_NEGATION_RE.search(clause):
            continue
        if _UNSAFE_ADVICE_RE.search(clause):
            return True
    return False


def validate_report_chat_output(
    *,
    reply: str,
    claims: list[LLMReportClaim],
    chat_context: dict[str, Any],
    message: str,
    chart: ReportChatChart | None = None,
    is_urgent: bool = False,
    is_out_of_scope: bool = False,
    invalid_selection: bool = False,
    history=(),
    check_unsafe_advice: bool = False,
) -> ValidationResult:
    """Validate structured claims, prose bindings, math, safety, and chart agreement."""
    if is_urgent or is_out_of_scope:
        return ValidationResult(is_valid=True, failure_categories=())

    categories: list[str] = []
    if invalid_selection:
        categories.append("unavailable_reading_selection")
    if chat_context.get("is_synthetic") is False and re.search(
        r"\b(synthetic|software[- ]test|test data)\b", reply, re.I
    ):
        categories.append("incorrect_report_label")
    if check_unsafe_advice and _has_unsafe_medication_advice(reply):
        categories.append("unsafe_medication_advice")
    if claims:
        categories.extend(_validate_claims(claims, chat_context))
    categories.extend(_check_text_claims(reply, chat_context, chart))

    deduped = tuple(dict.fromkeys(categories))
    if not deduped:
        return ValidationResult(is_valid=True, failure_categories=())
    return ValidationResult(
        is_valid=False,
        failure_categories=deduped,
        safe_reply=_build_safe_fallback(message, chat_context, history),
    )
