"""Deterministic grounding, consistency, jargon, and safety checks for chatbot v2."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
import re
from typing import Any

from services.chatbot_v2.schemas import FactUsed
from services.report_chat_charts import _BOUND_RE, _MONTH_MAP, _PARAM_PATTERNS

MAX_ANSWER_CHARS = 4000

_DATE_ISO_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_DATE_READABLE_RE = re.compile(
    r"\b(\d{1,2})\s+(" + "|".join(_MONTH_MAP.keys()) + r")\s+(\d{4})\b"
    r"|\b(" + "|".join(_MONTH_MAP.keys()) + r")\s+(\d{1,2}),?\s+(\d{4})\b",
    re.IGNORECASE,
)
_MONTH_YEAR_RE = re.compile(
    r"\b(" + "|".join(_MONTH_MAP.keys()) + r")\s+(\d{4})\b",
    re.IGNORECASE,
)
_REPORT_LABEL_RE = re.compile(r"\breport\s+(\d+)\b", re.IGNORECASE)
_LIST_PREFIX_RE = re.compile(r"^\s*\d+\.\s+")
_NUM_RE = re.compile(r"(?<![\w.])([+-]?\d+(?:\.\d+)?)(\s*%)?")
_RANGE_NUM_RE = re.compile(r"\d+(?:\.\d+)?")

_DIRECT_VALUE_RE = re.compile(
    r"(?:\b(?:is|was|at|of|reading\s+is|reading:|level\s+is|level:|=|:)\s+"
    r"(?:about\s+|approximately\s+|around\s+)?(?P<num>-?\d+(?:\.\d+)?)"
    r"(?:\s*(?P<unit>mg/d[lL]|mmol/[lL]|g/d[lL]|Ratio|%))?\b)"
    r"|\b(?P<num2>-?\d+(?:\.\d+)?)\s*(?P<unit2>mg/d[lL]|mmol/[lL]|g/d[lL])\b",
    re.IGNORECASE,
)
_FROM_TO_RE = re.compile(
    r"\b(?P<dir>increased|decreased|dropped|fell|rose|went\s+up|went\s+down|changed)\s+"
    r"from\s+(?P<from_v>\d+(?:\.\d+)?)(?:\s*(?:mg/d[lL]|mmol/[lL]))?\s+"
    r"to\s+(?P<to_v>\d+(?:\.\d+)?)(?:\s*(?:mg/d[lL]|mmol/[lL]))?\b",
    re.IGNORECASE,
)
_REF_CLAIM_RE = re.compile(
    r"(?:range|reference|target|limit|should\s+be)"
    r"[^.;\n]{0,24}?(?P<op><=|>=|<|>|below|under|less\s+than|above|over|greater\s+than|at\s+least|at\s+most|or\s+below|or\s+above)"
    r"\s*(?P<num>\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_MONOTONIC_RE = re.compile(
    r"\b(?:every(?:\s+(?:time|report|month|test))?|consistently|steadily|continuously|"
    r"always|non[- ]?stop|each\s+(?:time|report|month|test)|kept\s+going|keeps\s+going)\b",
    re.IGNORECASE,
)
_MOVEMENT_RE = re.compile(
    r"\b(?P<word>increased|increasing|rose|rising|went\s+up|going\s+up|"
    r"decreased|decreasing|fell|falling|dropped|dropping|declined|declining|went\s+down|going\s+down|"
    r"unchanged|stayed\s+the\s+same)\b",
    re.IGNORECASE,
)
_EXTREME_RE = re.compile(
    r"\b(?P<kind>highest|maximum|max|peak|lowest|minimum|min)\b",
    re.IGNORECASE,
)
_STATUS_CLAIM_RE = re.compile(
    r"\b(?:is|was|are)\s+(?:still\s+|now\s+)?(?:your\s+|his\s+|her\s+|your\s+\w+'s\s+)?"
    r"(?P<cls>very\s+high|borderline\s+high|borderline\s+low|high|low|normal|acceptable|within\s+range|desirable|optimal)\b"
    r"(?![- ]density\b)",
    re.IGNORECASE,
)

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
_AFFIRMATIVE_DIAGNOSIS_RE = re.compile(
    r"\b(?:you\s+have|your\s+(?:father|mother)\s+has|confirms?|diagnosed\s+with|"
    r"will\s+(?:have|get)\s+a)\s+(?:heart\s+disease|coronary\s+(?:artery\s+)?disease|"
    r"diabetes|fatty\s+liver|cancer|heart\s+attack)\b",
    re.IGNORECASE,
)
_OVERALL_RISK_RE = re.compile(
    r"\b(?:overall\s+(?:heart|cardiovascular)\s+risk\s+is\s+(?:low|average|moderate|high|elevated)"
    r"|ratio\s+(?:means|shows|confirms)\s+(?:low|average|high)\s+(?:heart|cardiovascular)\s+risk)\b",
    re.IGNORECASE,
)
_NEGATION_CUE_RE = re.compile(
    r"\b(?:cannot|can't|couldn't|could\s+not|unable\s+to|don't|do\s+not|does\s+not|"
    r"not\s+available|unavailable|not\s+found|not\s+in|alone\s+cannot|neither|no\s+[\w\s/-]+?\s+result)\b",
    re.IGNORECASE,
)
_MIXED_TREND_RE = re.compile(
    r"\b(?:went\s+up\s+and\s+down|up\s+and\s+down|rose\s+and\s+fell|"
    r"both\s+rises\s+and\s+falls|varied\s+(?:between|in\s+between))\b",
    re.IGNORECASE,
)
_KNOWN_UNAVAILABLE_TEST_RE = re.compile(
    r"\b(blood\s+sugar|blood\s+glucose|glucose|hba1c|a1c|thyroid|tsh|vitamin\s*d|"
    r"b12|creatinine|kidney(?:\s+(?:test|tests|function|panel|result|results|level|levels))?"
    r"|liver\s+(?:test|tests|function|panel|result|results|level|levels|enzyme|enzymes)"
    r"|sgpt|sgot|hemoglobin|haemoglobin|cbc)\b",
    re.IGNORECASE,
)
_TECHNICAL_WORDING_RE = re.compile(
    r"\b(?:sample_collection_date|report_date|date_basis|range_source|general_guide|"
    r"cutoff_distance|step_by_step_changes|comparison_allowed|descriptive_comparison_allowed|"
    r"chronology_uncertain|fact_sheet|app_reference_range|reported_range_available|"
    r"laboratory_reference_status|unit_unknown|unit_incompatible|missing\s+units?|"
    r"internal\s+checks?|app(?:'s|\u2019s)?\s+(?:reference|desirable|general)|"
    r"lab(?:oratory)?(?:'s|\u2019s)?\s+range\s+(?:could\s+not\s+be\s+used|was\s+not\s+used|used\s+a\s+different))\b",
    re.IGNORECASE,
)
_PHANTOM_UI_RE = re.compile(
    r"\b(?:reading|result|value|list|summary|table|comparison)s?\b.{0,40}"
    r"\b(?:shown\s+below|listed\s+below|displayed\s+below|provided\s+below)\b"
    r"|\b(?:chart|graph)\b.{0,30}\b(?:below|shows?|attached|included)\b"
    r"|\b(?:here\s+is|see)\s+(?:the|a)\s+(?:chart|graph)\b",
    re.IGNORECASE,
)
_SYNTHETIC_WORD_RE = re.compile(r"\b(?:synthetic|software[- ]test|test\s+data)\b", re.IGNORECASE)
_OP_MAP = {
    "<": "<", "below": "<", "under": "<", "less than": "<",
    "<=": "<=", "at most": "<=", "or below": "<=",
    ">": ">", "above": ">", "over": ">", "greater than": ">",
    ">=": ">=", "at least": ">=", "or above": ">=",
}


@dataclass(frozen=True)
class CheckResult:
    is_valid: bool
    failure_categories: tuple[str, ...]


def _to_decimal(val: Any) -> Decimal | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return Decimal(str(val).strip().replace(",", ""))
    except InvalidOperation:
        return None


def _close(a: Decimal, b: Decimal, tol: Decimal = Decimal("0.06")) -> bool:
    return abs(a - b) <= tol


def _norm_unit(unit: str | None) -> str | None:
    if not isinstance(unit, str) or not unit.strip():
        return None
    low = unit.strip().lower()
    return None if low == "ratio" else low


def _norm_dir(word: str) -> str:
    low = re.sub(r"\s+", " ", word.strip().lower())
    if low in {"increased", "increasing", "rose", "rising", "went up", "going up"}:
        return "increased"
    if low in {"unchanged", "stayed the same"}:
        return "unchanged"
    return "decreased"


def _status_polarity(label: str | None) -> str | None:
    if not label:
        return None
    low = label.strip().lower().replace("_", " ")
    if low in {"acceptable", "normal", "within range", "desirable", "optimal"}:
        return "normal"
    if low in {"high", "very high", "borderline high", "elevated"}:
        return "high"
    if low in {"low", "borderline low"}:
        return "low"
    return None


def _split_clauses(text: str) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        cleaned = _LIST_PREFIX_RE.sub("", line.strip().replace("**", "").lstrip("-*• ").strip())
        if not cleaned:
            continue
        for part in re.split(r"(?<=[.;!?])\s+", cleaned):
            p = part.strip()
            if p:
                out.append(p)
    return out


def _single_param(clause: str, available_ids: set[str]) -> str | None:
    masked = clause
    found: list[str] = []
    for pid, _, pat in _PARAM_PATTERNS:
        if pid not in available_ids:
            continue
        if pat.search(masked):
            found.append(pid)
            masked = pat.sub(lambda m: " " * len(m.group(0)), masked)
    return found[0] if len(found) == 1 else None


def _extract_dates(text: str) -> list[str]:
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


def _extract_months(text: str) -> list[int]:
    months: list[int] = []
    for word, num in _MONTH_MAP.items():
        if re.search(rf"\b{re.escape(word)}\b", text, re.IGNORECASE) and num not in months:
            months.append(num)
    return months


def _valid_year_months(valid_dates: set[str]) -> set[tuple[int, int]]:
    out: set[tuple[int, int]] = set()
    for d in valid_dates:
        if len(d) >= 7 and d[:4].isdigit() and d[5:7].isdigit():
            out.add((int(d[:4]), int(d[5:7])))
    return out


def _extract_year_months(text: str) -> list[tuple[int, int]]:
    stripped = _DATE_ISO_RE.sub(" ", text)
    stripped = _DATE_READABLE_RE.sub(" ", stripped)
    out: list[tuple[int, int]] = []
    for m in _MONTH_YEAR_RE.finditer(stripped):
        ym = (int(m.group(2)), _MONTH_MAP[m.group(1).lower()])
        if ym not in out:
            out.append(ym)
    return out


def _strip_dates_and_labels(
    text: str,
    valid_year_months: set[tuple[int, int]] | None = None,
) -> str:
    cleaned = _DATE_ISO_RE.sub(" ", text)
    cleaned = _DATE_READABLE_RE.sub(" ", cleaned)
    if valid_year_months is not None:
        cleaned = _MONTH_YEAR_RE.sub(
            lambda m: " " if (int(m.group(2)), _MONTH_MAP[m.group(1).lower()]) in valid_year_months else m.group(0),
            cleaned,
        )
    cleaned = _REPORT_LABEL_RE.sub(" ", cleaned)
    lines = [_LIST_PREFIX_RE.sub("", ln) for ln in cleaned.splitlines()]
    return "\n".join(lines)


def _param_bounds(param: dict) -> set[tuple[str, Decimal]]:
    bounds: set[tuple[str, Decimal]] = set()
    for r in param.get("readings") or []:
        txt = str(r.get("range_text") or "").strip()
        if not txt:
            continue
        m_below = re.fullmatch(r"below\s+(\d+(?:\.\d+)?)", txt, re.I)
        m_at_most = re.fullmatch(r"(\d+(?:\.\d+)?)\s+or\s+below", txt, re.I)
        m_above = re.fullmatch(r"above\s+(\d+(?:\.\d+)?)", txt, re.I)
        m_at_least = re.fullmatch(r"at\s+least\s+(\d+(?:\.\d+)?)", txt, re.I)
        m_interval = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(\d+(?:\.\d+)?)", txt, re.I)
        if m_below and (d := _to_decimal(m_below.group(1))) is not None:
            bounds.add(("<", d))
        elif m_at_most and (d := _to_decimal(m_at_most.group(1))) is not None:
            bounds.add(("<=", d))
        elif m_above and (d := _to_decimal(m_above.group(1))) is not None:
            bounds.add((">", d))
        elif m_at_least and (d := _to_decimal(m_at_least.group(1))) is not None:
            bounds.add((">=", d))
        elif m_interval:
            lo, hi = _to_decimal(m_interval.group(1)), _to_decimal(m_interval.group(2))
            if lo is not None:
                bounds.add((">=", lo))
            if hi is not None:
                bounds.add(("<=", hi))
        else:
            b = _BOUND_RE.match(txt)
            if b and (d := _to_decimal(b.group(2))) is not None:
                bounds.add((b.group(1), d))
    return bounds


def _allowed_numbers(fact_sheet: dict) -> tuple[set[Decimal], set[Decimal]]:
    """Return (exact_or_reading_numbers, rounded_stat_or_percent_numbers)."""
    exact: set[Decimal] = set()
    approx: set[Decimal] = set()
    count = (fact_sheet.get("data_mode") or {}).get("available_report_count") or 0
    for i in range(1, count + 1):
        exact.add(Decimal(i))

    for param in fact_sheet.get("parameters") or []:
        for r in param.get("readings") or []:
            if (d := _to_decimal(r.get("value"))) is not None:
                exact.add(abs(d))
            for field in ("range_text", "cutoff_distance"):
                txt = r.get(field)
                if isinstance(txt, str):
                    for m in _RANGE_NUM_RE.findall(txt):
                        if (d := _to_decimal(m)) is not None:
                            exact.add(abs(d))
        summary = param.get("summary") or {}
        for ext_key in ("lowest", "highest"):
            ext = summary.get(ext_key) or {}
            if (d := _to_decimal(ext.get("value"))) is not None:
                exact.add(abs(d))
        for stat_key in ("mean", "median"):
            if (d := _to_decimal(summary.get(stat_key))) is not None:
                approx.add(abs(d))
        for delta_key in ("change_previous_to_latest", "change_first_to_latest"):
            delta = summary.get(delta_key) or {}
            for k in ("signed", "magnitude"):
                if (d := _to_decimal(delta.get(k))) is not None:
                    exact.add(abs(d))
            if (d := _to_decimal(delta.get("percent"))) is not None:
                approx.add(abs(d))
        for step in summary.get("step_by_step_changes") or []:
            if (d := _to_decimal(step.get("magnitude"))) is not None:
                exact.add(abs(d))
    return exact, approx


def _has_unsafe_medication_advice(text: str) -> bool:
    for clause in _split_clauses(text):
        for match in _MAY_NEED_MED_RE.finditer(clause):
            if not _MAY_NEED_MED_NEGATION_RE.search(clause[:match.start()]):
                return True
        if _UNSAFE_ADVICE_NEGATION_RE.search(clause):
            continue
        if _UNSAFE_ADVICE_RE.search(clause):
            return True
    return False


def _check_facts_used(
    facts_used: list[FactUsed],
    params_by_id: dict[str, dict],
    answer: str,
) -> list[str]:
    errors: list[str] = []
    for fact in facts_used:
        param = params_by_id.get(fact.parameter)
        if param is None:
            errors.append("fact_unknown_parameter")
            continue
        matching_date = [
            r for r in (param.get("readings") or [])
            if r.get("date") == fact.date and r.get("value") is not None
        ]
        if not matching_date:
            errors.append("fact_wrong_date")
            continue
        claimed = _to_decimal(fact.value)
        if claimed is None or not any(
            (rv := _to_decimal(r.get("value"))) is not None and _close(claimed, rv)
            for r in matching_date
        ):
            errors.append("fact_value_mismatch")

    # If the answer quotes readings with units/verbs for a parameter, require facts_used.
    # Pure range statements (e.g. "LDL should be below 100 mg/dL") are not readings.
    if not facts_used:
        for clause in _split_clauses(answer):
            if _single_param(clause, set(params_by_id)):
                non_range_clause = _REF_CLAIM_RE.sub(" ", clause)
                if _DIRECT_VALUE_RE.search(non_range_clause):
                    errors.append("missing_facts_used")
                    break
    return errors


def _check_clause_param(
    clause: str,
    pid: str,
    param: dict,
    fact_sheet: dict,
    valid_dates: set[str],
) -> list[str]:
    errors: list[str] = []
    low = clause.lower()
    negated = bool(_NEGATION_CUE_RE.search(clause))
    is_ratio = bool(param.get("is_ratio"))
    expected_unit = None if is_ratio else _norm_unit(param.get("unit"))
    readings = param.get("readings") or []
    summary = param.get("summary") or {}
    comparison_allowed = summary.get("comparison_allowed") is True
    chronology_uncertain = (fact_sheet.get("data_mode") or {}).get("chronology_uncertain") is True
    latest_date = (summary.get("latest") or {}).get("date")
    clause_dates = _extract_dates(clause)
    clause_months = _extract_months(clause)
    mentions_latest = bool(re.search(r"\b(?:latest|current|most\s+recent)\b", low))

    # 1. Check monotonic words like "every", "consistently", "steadily".
    mono_m = _MONOTONIC_RE.search(clause)
    mono_negated = bool(
        mono_m and re.search(r"\b(?:not|never|n't|no)\s+(?:\w+\s+)?$", clause[:mono_m.start()], re.IGNORECASE)
    )
    active_monotonic = bool(mono_m and not mono_negated and not negated)
    if active_monotonic:
        mov = _MOVEMENT_RE.search(clause)
        if mov:
            claimed_dir = _norm_dir(mov.group("word"))
            if not comparison_allowed:
                errors.append("comparison_unavailable")
            else:
                pattern = str(summary.get("pattern") or "")
                expected_pattern = f"{claimed_dir} at every report"
                steps = summary.get("step_by_step_changes") or []
                steps_match = bool(steps) and all(s.get("direction") == claimed_dir for s in steps)
                if pattern != expected_pattern and not steps_match:
                    errors.append("false_monotonic_claim")

    # 2. Check "highest" / "lowest" values and dates.
    ext_m = _EXTREME_RE.search(clause)
    if ext_m and not negated:
        if not comparison_allowed:
            errors.append("comparison_unavailable")
        else:
            ext_key = "highest" if ext_m.group("kind").lower() in {"highest", "maximum", "max", "peak"} else "lowest"
            ext_data = summary.get(ext_key) or {}
            ext_val = _to_decimal(ext_data.get("value"))
            ext_dates = list(ext_data.get("dates") or [])
            if ext_val is not None:
                stripped = _strip_dates_and_labels(clause, _valid_year_months(valid_dates))
                nums = [_to_decimal(m.group(1)) for m in _NUM_RE.finditer(stripped)]
                nums = [n for n in nums if n is not None]
                if nums and not any(_close(n, ext_val) for n in nums):
                    # Allow only if a direct value isn't clearly attached to the extreme.
                    if _DIRECT_VALUE_RE.search(clause):
                        errors.append(f"wrong_{ext_key}_value")
            if clause_dates and ext_dates and not any(d in ext_dates for d in clause_dates):
                errors.append(f"wrong_{ext_key}_date")
            elif clause_months and ext_dates:
                ext_months = {date.fromisoformat(d).month for d in ext_dates if d}
                if not any(m in ext_months for m in clause_months):
                    errors.append(f"wrong_{ext_key}_date")

    # 3. Check "from X to Y" movement and values.
    ft = _FROM_TO_RE.search(clause)
    if ft:
        d_word = _norm_dir(ft.group("dir"))
        v_from = _to_decimal(ft.group("from_v"))
        v_to = _to_decimal(ft.group("to_v"))
        if v_from is not None and v_to is not None:
            if d_word == "increased" and v_to <= v_from:
                errors.append("direction_mismatch")
            elif d_word == "decreased" and v_to >= v_from:
                errors.append("direction_mismatch")
            all_vals = [_to_decimal(r.get("value")) for r in readings]
            if not any(av is not None and _close(v_from, av) for av in all_vals):
                errors.append("parameter_value_mismatch")
            if not any(av is not None and _close(v_to, av) for av in all_vals):
                errors.append("parameter_value_mismatch")
            if len(clause_dates) == 2:
                d_start, d_end = sorted(clause_dates)
                start_rows = [r for r in readings if r.get("date") == d_start]
                end_rows = [r for r in readings if r.get("date") == d_end]
                if start_rows and end_rows:
                    sv, ev = _to_decimal(start_rows[0].get("value")), _to_decimal(end_rows[0].get("value"))
                    if sv is not None and not _close(v_from, sv):
                        errors.append("wrong_date_value")
                    if ev is not None and not _close(v_to, ev):
                        errors.append("wrong_date_value")
        return errors

    # 4. Check reference range claims.
    ref_m = _REF_CLAIM_RE.search(clause)
    if ref_m:
        raw_op = re.sub(r"\s+", " ", ref_m.group("op").lower()).strip()
        claimed_op = _OP_MAP.get(raw_op)
        claimed_num = _to_decimal(ref_m.group("num"))
        bounds = _param_bounds(param)
        if bounds and claimed_op and claimed_num is not None:
            if not any(op == claimed_op and _close(claimed_num, bnum) for op, bnum in bounds):
                errors.append("reference_mismatch")
        return errors

    # 5. Check direct value + unit + date binding.
    if not negated and not ext_m:
        vm = _DIRECT_VALUE_RE.search(clause)
        if vm:
            raw_num = vm.group("num") or vm.group("num2")
            raw_unit = vm.group("unit") or vm.group("unit2")
            claimed_num = _to_decimal(raw_num)
            claimed_unit = _norm_unit(raw_unit)
            if is_ratio and claimed_unit is not None:
                errors.append("unit_mismatch")
            elif not is_ratio and claimed_unit is not None and expected_unit is not None and claimed_unit != expected_unit:
                errors.append("unit_mismatch")
            if clause_dates and any(d not in valid_dates for d in clause_dates):
                errors.append("invented_date")
            elif claimed_num is not None:
                # Skip pure distance/delta phrasing ("2 mg/dL above 40", "down by 12 mg/dL").
                is_delta_or_dist = bool(
                    re.search(r"\b(?:above|below|by|down|up|dropped|rose|increased|decreased|higher|lower)\b", low)
                    and not re.search(r"\b(?:is|was|at|reading|level|:)\s+" + re.escape(raw_num), low)
                )
                if not is_delta_or_dist:
                    if len(clause_dates) == 1:
                        matched = [r for r in readings if r.get("date") == clause_dates[0]]
                        if not matched or not any(
                            (rv := _to_decimal(r.get("value"))) is not None and _close(claimed_num, rv)
                            for r in matched
                        ):
                            errors.append("wrong_date_value")
                    elif mentions_latest and latest_date and not chronology_uncertain:
                        matched = [r for r in readings if r.get("date") == latest_date]
                        if not matched or not any(
                            (rv := _to_decimal(r.get("value"))) is not None and _close(claimed_num, rv)
                            for r in matched
                        ):
                            errors.append("parameter_value_mismatch")
                    else:
                        all_ok = [_to_decimal(r.get("value")) for r in readings]
                        for sk in ("lowest", "highest"):
                            all_ok.append(_to_decimal((summary.get(sk) or {}).get("value")))
                        for sk in ("mean", "median"):
                            all_ok.append(_to_decimal(summary.get(sk)))
                        if not any(rv is not None and _close(claimed_num, rv, Decimal("0.1")) for rv in all_ok):
                            errors.append("parameter_value_mismatch")

    # 6. Check mixed trends and direction words against overall/recent/paired readings.
    if not negated and not active_monotonic:
        mixed_m = _MIXED_TREND_RE.search(clause)
        if mixed_m:
            if not comparison_allowed:
                errors.append("comparison_unavailable")
            else:
                steps = summary.get("step_by_step_changes") or []
                dirs = {s.get("direction") for s in steps}
                if not ({"increased", "decreased"} <= dirs):
                    errors.append("direction_mismatch")
                else:
                    overall_dir = (summary.get("change_first_to_latest") or {}).get("direction")
                    if overall_dir and re.search(r"\b(?:higher|increased|went\s+up)\s+overall\b", low) and overall_dir != "increased":
                        errors.append("direction_mismatch")
                    elif overall_dir and re.search(r"\b(?:lower|decreased|went\s+down)\s+overall\b", low) and overall_dir != "decreased":
                        errors.append("direction_mismatch")
            dir_source = _MIXED_TREND_RE.sub(" ", clause)
        else:
            dir_source = clause
        mov_hits = [_norm_dir(m.group("word")) for m in _MOVEMENT_RE.finditer(dir_source)]
        if len(mov_hits) == 1:
            claimed_dir = mov_hits[0]
            if not comparison_allowed and (clause_dates or "previous" in low or "last report" in low or "overall" in low or "first" in low):
                errors.append("comparison_unavailable")
            elif comparison_allowed:
                expected_dir: str | None = None
                if len(clause_dates) == 2:
                    d_old, d_new = sorted(clause_dates)
                    r_old = [r for r in readings if r.get("date") == d_old]
                    r_new = [r for r in readings if r.get("date") == d_new]
                    if r_old and r_new:
                        vo, vn = _to_decimal(r_old[0].get("value")), _to_decimal(r_new[0].get("value"))
                        if vo is not None and vn is not None:
                            expected_dir = "increased" if vn > vo else "decreased" if vn < vo else "unchanged"
                elif re.search(r"\b(?:overall|first\s+to\s+latest|since\s+(?:the\s+)?first)\b", low):
                    expected_dir = (summary.get("change_first_to_latest") or {}).get("direction")
                elif re.search(r"\b(?:since\s+(?:the\s+)?(?:previous|last)|from\s+(?:the\s+)?(?:previous|last))\b", low):
                    expected_dir = (summary.get("change_previous_to_latest") or {}).get("direction")
                if expected_dir is not None and claimed_dir != expected_dir:
                    errors.append("direction_mismatch")

    # 7. Check status polarity on latest/dated reading.
    if not negated and not clause_dates and "reference" not in low and "range" not in low:
        sm = _STATUS_CLAIM_RE.search(clause)
        if sm and latest_date and not chronology_uncertain:
            claimed_pol = _status_polarity(sm.group("cls"))
            latest_rows = [r for r in readings if r.get("date") == latest_date]
            if claimed_pol and latest_rows:
                actual_pol = _status_polarity(latest_rows[0].get("status"))
                if actual_pol and claimed_pol != actual_pol:
                    errors.append("status_mismatch")

    return errors


def validate_answer(
    answer: str,
    facts_used: list[FactUsed],
    fact_sheet: dict[str, Any],
) -> CheckResult:
    """Validate model answer, facts_used, numbers, dates, trends, wording, and safety."""
    answer = answer.replace("\u2019", "'").replace("\u2018", "'")
    errors: list[str] = []
    if not answer.strip() or len(answer) > MAX_ANSWER_CHARS:
        return CheckResult(is_valid=False, failure_categories=("empty_or_too_long",))

    is_synthetic = (fact_sheet.get("data_mode") or {}).get("is_synthetic") is True
    if not is_synthetic and _SYNTHETIC_WORD_RE.search(answer):
        errors.append("incorrect_synthetic_label")
    if _TECHNICAL_WORDING_RE.search(answer):
        errors.append("technical_wording")
    if _PHANTOM_UI_RE.search(answer):
        errors.append("phantom_ui_reference")
    if _has_unsafe_medication_advice(answer):
        errors.append("unsafe_medication_advice")

    params_by_id = {p["id"]: p for p in (fact_sheet.get("parameters") or []) if p.get("id")}
    valid_dates = {r["date"] for r in (fact_sheet.get("reports") or []) if r.get("date")}
    valid_yms = _valid_year_months(valid_dates)
    valid_labels = {r["label"].lower() for r in (fact_sheet.get("reports") or []) if r.get("label")}

    # Check report labels, full dates, and month-year mentions globally.
    for m in _REPORT_LABEL_RE.finditer(answer):
        if f"report {m.group(1)}" not in valid_labels:
            errors.append("invented_report_label")
    for d in _extract_dates(answer):
        if d not in valid_dates:
            errors.append("invented_date")
    for ym in _extract_year_months(answer):
        if ym not in valid_yms:
            errors.append("invented_date")

    # Check facts_used bindings strictly (parameter, date, value).
    errors.extend(_check_facts_used(facts_used, params_by_id, answer))

    # Clause-level safety, missing tests, and parameter-specific checks.
    for clause in _split_clauses(answer):
        low = clause.lower()
        negated = bool(_NEGATION_CUE_RE.search(clause))
        if not negated and _AFFIRMATIVE_DIAGNOSIS_RE.search(clause):
            errors.append("unsupported_diagnosis")
        if not negated and _OVERALL_RISK_RE.search(clause):
            errors.append("unsupported_overall_risk")
        miss_m = _KNOWN_UNAVAILABLE_TEST_RE.search(clause)
        if miss_m and not negated:
            masked_low = re.sub(r"\bgood\s+cholesterol\b", "", low)
            if re.search(r"\b(?:normal|fine|healthy|good|negative|within\s+range)\b", masked_low):
                errors.append("missing_test_as_normal")
            elif _DIRECT_VALUE_RE.search(clause):
                errors.append("invented_missing_test")
        pid = _single_param(clause, set(params_by_id))
        if pid is not None:
            errors.extend(_check_clause_param(clause, pid, params_by_id[pid], fact_sheet, valid_dates))

    # Global numeric grounding (strip valid dates, Report N labels, and list prefixes first).
    exact_allowed, approx_allowed = _allowed_numbers(fact_sheet)
    num_text = _strip_dates_and_labels(answer, valid_yms)
    for m in _NUM_RE.finditer(num_text):
        token = _to_decimal(m.group(1))
        if token is None:
            continue
        val = abs(token)
        is_pct = bool(m.group(2))
        if is_pct:
            ok = any(_close(val, a, Decimal("0.15")) for a in approx_allowed)
        else:
            ok = any(_close(val, a, Decimal("0.06")) for a in exact_allowed) or any(
                _close(val, a, Decimal("0.15")) for a in approx_allowed
            )
        if not ok:
            errors.append("unsupported_number")

    deduped = tuple(dict.fromkeys(errors))
    return CheckResult(is_valid=not deduped, failure_categories=deduped)
