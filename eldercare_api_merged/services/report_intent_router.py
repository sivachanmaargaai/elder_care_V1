"""Select prompt instructions from authorized metadata and recent user topics."""
from dataclasses import dataclass, replace
from calendar import monthrange
from datetime import date, timedelta
import re

from services.hybrid_input import LIPID_PARAMETERS
from services.report_chat_charts import (
    _extract_lookback_days, _extract_month_days, _extract_months, _extract_params,
    _ISO_DATE_RE, _MONTH_RE,
)
from services.report_chat_suggestions import _has_identity_conflict, _reply_asks_clarification

SINGLE, MULTI, GENERAL = "single_report", "multiple_report", "general_medical"


@dataclass(frozen=True)
class ReportIntent:
    intent: str = "fallback"
    modules: frozenset[str] = frozenset()
    scope: str = "unspecified"
    parameters: tuple[str, ...] = ()
    months: tuple[int, ...] = ()
    dates: tuple[str, ...] = ()
    used_history: bool = False
    ambiguous: bool = False
    clarification: str = ""
    reason: str = ""
    metadata: bool = False
    period: str = ""
    requested_count: int = 0


_METADATA = re.compile(
    r"\b(how many (?:\w+ ){0,3}reports?|(?:which|what) (?:months?|dates?)\b|"
    r"which (?:\w+ ){0,4}(?:report|one)\b.*\b(?:latest|first|earliest|last|newest)|"
    r"which (?:is |was )?(?:the |his |my )?(?:latest|first|earliest|newest) report|"
    r"when (?:was|is|did)\b.*(?:test|report|sample)|(?:do you have|have i uploaded)\b.*report)"
)
_CHANGE = re.compile(
    r"\b(compar\w*|versus|vs|trend\w*|improv\w*|wors\w*|better|best|highest|lowest|chang\w*|"
    r"increas\w*|decreas\w*|risen|fallen|dropp\w*|go(?:ne|ing) (?:up|down)|over time|"
    r"every month|history|historical|last (?:\d+|two|three|six) reports?|all (?:\w+ )?reports)\b"
)
_FOLLOW = re.compile(r"\b(it|that|these|this|them|those|simply|more|what about|better|why|again)\b")
_TYPOS = {"cholestrol": "cholesterol", "cholesteroal": "cholesterol", "ldll": "ldl",
          "triglycrides": "triglycerides", "triglicerides": "triglycerides",
          "comapre": "compare", "compair": "compare", "reprot": "report", "latset": "latest"}


_COUNTS = {word: i for i, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}
_WINDOW = re.compile(r"\b(?:last|past|recent)\s+(\d+|" + "|".join(_COUNTS) + r")\s+(reports?|days?|months?|years?)\b")
_YEAR = re.compile(r"(?<![-\d])(?:19|20)\d{2}(?![-\d])")
_ENDS = re.compile(r"\b(?:first|earliest|oldest)\b.*\b(?:latest|last|newest|current)\b")
_RANGE = re.compile(r"\b(?:to|through|until|between|since)\b")
_DOCUMENT = re.compile(r"\bdocument\s+(\d+)\b")


def _period_days(text, days):
    window = _WINDOW.search(text)
    if window:
        n = _COUNTS.get(window[1], 0) if not window[1].isdigit() else int(window[1])
        if not n or not days:
            return [], n
        if window[2].startswith("report"):
            return days[-n:], n
        end = date.fromisoformat(days[-1])
        if window[2].startswith("day"):
            start = end - timedelta(days=min(n, end.toordinal()-1))
        else:
            months = n * (12 if window[2].startswith("year") else 1)
            y, m = divmod(end.year * 12 + end.month - 1 - months, 12)
            start = date(y, m+1, min(end.day, monthrange(y, m+1)[1])) if y > 0 else date.min
        return [d for d in days if d >= start.isoformat()], 0
    if _ENDS.search(text):
        return days[:1] + days[-1:], 0
    dates = _ISO_DATE_RE.findall(text)
    if dates:
        try:
            for d in dates:
                date.fromisoformat(d)
        except ValueError:
            return [], 0
        return [d for d in days if dates[0] <= d and (len(dates) == 1 or d <= dates[-1])], 0
    years = _YEAR.findall(text)
    return [d for d in days if d[:4] in years or
            (years and _RANGE.search(text) and years[0] <= d[:4] <= years[-1])], 0


def _classify(message, prior):
    text = re.sub(r"\b\w+\b", lambda m: _TYPOS.get(m[0], m[0]), message.lower())
    text = re.sub(r"\bgood cholesterol\b", "hdl", text)
    text = re.sub(r"\bbad cholesterol\b", "ldl", text)
    ids = list(_extract_params(text, set(LIPID_PARAMETERS)))
    if any(pid.endswith("_ratio") for pid in ids):
        ids = [pid for pid in ids if pid.endswith("_ratio")]
    if "non_hdl_cholesterol" in ids and not re.search(r"(?<!non-)(?<!non )\bhdl\b", text):
        ids = [pid for pid in ids if pid != "hdl_cholesterol"]
    if not ids and re.search(r"\bcholesterol\b", text):
        ids.append("total_cholesterol")
    calendar_text = re.sub(r"\bmay (i|we|he|she|it|this|be)\b", r"\1", text)
    months = tuple(dict.fromkeys(m for token in _MONTH_RE.findall(calendar_text)
                                 for m in _extract_months(token)))
    iso = tuple(dict.fromkeys(_ISO_DATE_RE.findall(text)))
    latest = bool(re.search(r"\b(latest|current|now|today|newest)\b", text))
    previous = bool(re.search(r"\b(previous|prior|last time|last report|first report)\b", text))
    meta = bool(_METADATA.search(text)) and not _CHANGE.search(text)
    report = bool(ids or re.search(r"\b(readings?|values?|normal|abnormal|results?|range|"
                                    r"everything (?:ok|okay)|blood test|reports?|high|low)\b", text))
    period = text if (_WINDOW.search(text) or _ENDS.search(text) or _DOCUMENT.search(text)
                      or (_YEAR.search(text) and not months and not iso)
                      or (iso and not text.startswith("compare ") and _RANGE.search(text) and (len(iso) > 1 or "since" in text))) else ""
    change_text = re.sub(r"\b(?:help|how\s+to|ways?\s+to)\s+improv\w*\b", "", text)
    change = bool(period or re.search(
                      r"\b(?:average(?!\s+risk\b)|median|minimum|maximum|all readings over time|"
                      r"all (?:(?:my|his|her|the|their) )?(?:historical|previous|prior|earlier|past|"
                      r"ldl|hdl|triglycerides?|non[- ]?hdl) readings)\b", text)
                  or _CHANGE.search(change_text) or _extract_lookback_days(text)
                  or len(months) + len(iso) > 1 or (previous and latest))
    explain = bool(
        re.search(r"\b(explain|why|means?|simple|simply|important|definition|matters?)\b", text)
        or (ids and re.search(
            r"\b(?:what (?:is|are|does)\s+(?!my\b|his\b|her\b|the\b|our\b|their\b|this\b|that\b)|define\b)",
            text,
        ) and re.search(r"\b(?:and|also|plus)\b", text))
    )
    personal = bool(re.search(
        r"\b(my|mine|his|her|our|he|she|him|father|mother|report|results?|levels?|readings?|values?|"
        r"limit|range|reference|latest|current)\b",
        text,
    ))
    definition = bool(ids and not personal and not change and not months and not iso and
                      (explain or re.search(r"\b(what is|what are|what's|define)\b", text)))
    mixed_meta = bool(re.search(r"\b(and|also|plus)\b.*\b(show|what|explain|compare|give|tell)\b", text))
    if meta and not mixed_meta and not ids and not re.search(r"\b(medicine|pain|symptoms?|dose|diagnos\w*)\b", text):
        return ReportIntent("metadata", scope="report_metadata", months=months, dates=iso,
                            metadata=True, reason="document inventory")
    if definition:
        return ReportIntent("general", frozenset([GENERAL]), "general_knowledge", tuple(ids),
                            reason="definition without personal request")

    used = False
    follow = (
        _FOLLOW.search(text)
        or (ids and re.match(
            r"(?:what|how) (?:is|are|about)\b|"
            r"and (?:his |her |my |the )?(?:ldl|hdl|triglycerides?|non[- ]?hdl|total cholesterol|tc/hdl|ldl/hdl)\b",
            text,
        ))
        or (prior and prior.scope in ("selected_reports", "all_reports", "latest_two_reports")
            and re.search(r"\bwhich (?:report|one|month)\b", text))
    )
    if prior and prior.clarification and follow and not (latest or previous or months or iso):
        return replace(prior, used_history=True)
    if prior and follow and not (period or latest or previous or months or iso):
        if not ids and prior.parameters:
            ids = list(prior.parameters)
            used = True
        if prior.scope in ("specific_report", "selected_reports", "all_reports",
                           "previous_report", "latest_two_reports"):
            months, iso, period = prior.months, prior.dates, prior.period
            change |= MULTI in prior.modules
            used = True
    elif (prior and change and re.search(r"\b(?:it|that|this|them|with)\b", text)
          and not period and not latest and not previous
          and len(months) + len(iso) == 1):
        if prior.scope in ("specific_report", "previous_report") and len(prior.dates) == 1:
            prior_date = prior.dates[0]
            if prior_date in iso or (months and date.fromisoformat(prior_date).month in months):
                return ReportIntent(
                    ambiguous=True,
                    reason="same report reference",
                    clarification="Which two reports would you like to compare?",
                )
            iso = (prior_date,) + iso
            if not ids and prior.parameters:
                ids = list(prior.parameters)
            used = True
        elif prior.scope == "selected_reports" and len(prior.dates) > 1 and re.search(r"\b(?:it|that|this)\b", text):
            return ReportIntent(
                ambiguous=True,
                reason="ambiguous report reference",
                clarification="Which report would you like to compare with that date?",
            )
    if not (period or report or used or months or iso or previous or meta or
            (change and re.search(r"\b(month|reports?|he|she|his|her|my|lipid|history|over time)\b", text))):
        return ReportIntent(ambiguous=True, reason="insufficient report cues")

    tasks = set()
    if change:
        tasks.add(MULTI)
        if period:
            scope = "all_reports"
        elif months or iso:
            scope = "selected_reports"
        elif used and prior.scope == "all_reports":
            scope = "all_reports"
        elif re.search(r"\b(?:since last|last time|previous|latest two|last two)\b", text):
            scope = "latest_two_reports"
        elif re.search(
            r"\b(all|every|history|historical|average(?!\s+risk\b)|median|minimum|maximum|over time|trend|"
            r"months?|best|worst|lowest|highest|last \w+ reports|increasing|decreasing|rising|falling|"
            r"dropping|declining|going up|going down|improving|worsening|chang\w*|increas\w*|decreas\w*|"
            r"risen|fallen|dropp\w*|gone (?:up|down))\b",
            text,
        ):
            scope = "all_reports"
        else:
            scope = "latest_two_reports"
        if re.search(r"\b(show|give|list)\b.*\b(latest|current)\b.*\b(and|also)\b", text):
            tasks.add(SINGLE)
    else:
        tasks.add(SINGLE)
        scope = "specific_report" if months or iso else "previous_report" if previous else "latest_report"
    if change and ids == ["total_cholesterol"] and "total" not in text and "cholesterol" in text:
        ids = []
    if explain:
        tasks.add(GENERAL)
    intent = "mixed" if len(tasks) > 1 or meta else "comparison" if change else "single"
    return ReportIntent(intent, frozenset(tasks), scope, tuple(ids), months, iso, used,
                        reason="recent user topic" if used else "explicit question", metadata=meta, period=period)


def _select(route, message, context):
    buckets = context.get("reports_by_date", [])
    days = {b["date"]: b for b in buckets if b.get("date") not in (None, "unknown_date")}
    selected = []
    missing = "I couldn't find that report. Which available date would you like to review?"
    unclear = "Which exact report date or document do you mean?"
    if re.search(r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b", message):
        return replace(route, ambiguous=True, clarification="Could you give the date with the month written out?")
    if route.period:
        labels = _DOCUMENT.findall(route.period)
        if labels:
            for label in labels:
                matching = [day for day, b in days.items() if any(r.get("report_label") == f"Document {label}" for r in b.get("readings", []))]
                if len(matching) != 1:
                    return replace(route, clarification=missing)
                selected.extend(matching)
            count = 0
        else:
            selected, count = _period_days(route.period, sorted(days))
        if not selected:
            return replace(route, clarification=missing)
        route = replace(route, scope="selected_reports", requested_count=count)
    elif route.scope == "previous_report":
        if len(days) != len(buckets) or any(b.get("has_multiple_reports") for b in buckets):
            return replace(route, ambiguous=True, clarification=unclear)
        if route.dates and route.used_history:
            selected = list(route.dates)
        elif "first report" in message.lower() and days:
            selected = [min(days)]
        elif len(days) >= 2:
            selected = [sorted(days)[-2]]
        else:
            return replace(route, reason="missing prior report")
    elif route.months or route.dates:
        selected = list(route.dates)
        if any(day not in days for day in selected):
            return replace(route, clarification=missing)
        pairs = _extract_month_days(message)
        years = re.findall(r"\b(?:19|20)\d{2}\b", message)
        for month in route.months:
            if route.used_history and any(date.fromisoformat(d).month == month for d in route.dates):
                continue
            matches = [day for day in days if date.fromisoformat(day).month == month
                       and (not any(m == month for m, _ in pairs) or (month, int(day[-2:])) in pairs)
                       and (not years or day[:4] in years)]
            if not matches:
                return replace(route, clarification=missing)
            if len(matches) > 1:
                return replace(route, ambiguous=True, clarification=unclear)
            selected.extend(matches)
    if route.months and len(selected) >= 2 and _RANGE.search(message.lower()) and not message.lower().startswith("compare "):
        selected = sorted(d for d in days if min(selected) <= d <= max(selected))
    if any(days[d].get("has_multiple_reports") for d in selected):
        return replace(route, ambiguous=True, clarification=unclear)
    return replace(route, dates=tuple(dict.fromkeys(selected)))


def resolve_report_intent(message, context, history=()) -> ReportIntent:
    if _has_identity_conflict(message, context, require_confirmed=True):
        if not _has_identity_conflict(message, context) and not _METADATA.search(message.lower()):
            return ReportIntent(ambiguous=True, reason="unconfirmed relationship")
        return ReportIntent(ambiguous=True, reason="identity", clarification="Could you confirm whose report you want to discuss?")
    prior = None
    for turn in history[-6:]:
        if turn.role == "user":
            prior = (None if _has_identity_conflict(turn.content, context, require_confirmed=True)
                     else _select(_classify(turn.content, prior), turn.content, context))
        elif _reply_asks_clarification(turn.content):
            prior = None
    return _select(_classify(message, prior), message, context)


def report_inventory(context, route):
    period = context["analysis_period"]
    count = period["total_reports"]
    latest = context["latest_report_status"]
    parts = [f"I found {count} available report{'s' if count != 1 else ''}."]
    basis = {"sample_collection_date": "Sample collected", "report_date": "Report dated",
             "test_date": "Test performed"}
    for bucket in context["reports_by_date"]:
        day = bucket["date"]
        if route.dates and day not in route.dates:
            continue
        if day == "unknown_date":
            parts.append("A report date is unavailable.")
            continue
        sources = {r.get("date_basis") for r in bucket["readings"]}
        label = basis.get(next(iter(sources)), "Reading date") if len(sources) == 1 else "Reading date"
        suffix = " (latest)" if day == latest["date"] and not latest["chronology_uncertain"] else ""
        if bucket.get("has_multiple_reports"):
            suffix += f" ({len(bucket['report_labels'])} reports on this date)"
        parts.append(f"{label} {date.fromisoformat(day):%B %d, %Y}{suffix}.")
    if latest["chronology_uncertain"]:
        parts.append("I can't confirm which report is latest.")
    if context.get("is_synthetic"):
        parts.append("These are synthetic software-test reports.")
    return "\n".join(parts)


def requested_tasks(message, route, *, medication=False):
    """Collect overlapping responsibilities without changing the conversation route."""
    text = message.lower()
    tasks = set()
    if medication:
        tasks.add("medication")
    if route.metadata or _METADATA.search(text):
        tasks.add("inventory")
    if route.parameters and route.scope != "general_knowledge":
        tasks.add("reading")
    if MULTI in route.modules:
        tasks.add("compare")
    if re.search(r"\b(?:graph|chart|plot|visuali[sz]e)\b", text) and not re.search(
            r"\b(?:no|without|skip|don't show)\s+(?:a |the )?(?:chart|graph)\b", text):
        tasks.add("chart")
    if route.parameters:
        if re.search(r"\b(?:define|definition|meaning|explain|what (?:do|does).{0,35}mean|"
                     r"what (?:is|are) (?:ldl|hdl|triglycerides|cholesterol|non.hdl))\b", text):
            tasks.add("definition")
        if re.search(r"\b(?:high|low|normal|within range|interpret|elevated|too much)\b", text):
            tasks.add("interpret")
        if re.search(r"\b(?:reference|cutoff|limit|range)\b", text):
            tasks.add("reference")
        if re.search(r"\b(?:how far|how much (?:higher|lower|above|below)|distance from)\b", text):
            tasks.add("calculate")
        if re.search(r"\b(?:right|correct|verify|confirm|really|true)\b", text) and re.search(r"\d", text):
            tasks.add("verify")
        if re.search(r"\b(?:came|went|gone|has come) (?:up|down)\b|\b(?:rose|fell|increased|decreased|dropped|risen|fallen)\b", text):
            tasks.update(("direction", "compare"))
    if re.search(r"\b(?:better|best|healthiest)\b", text) and "compare" in tasks:
        tasks.add("judgment")
    if re.search(r"\b(?:why|how to|ways to|what can|what should|why does)\b", text):
        tasks.add("education")
    if re.search(r"\b(?:blood sugar|blood glucose|glucose|hba1c|a1c)\b", text):
        tasks.add("glucose")
    return tasks
