"""Deterministic, context-aware follow-up suggestion builder for Report Assistant."""

from collections.abc import Sequence
import re
from typing import Any

MAX_SUGGESTIONS = 3

_PARAM_ALIASES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "ldl_hdl_ratio",
        "LDL/HDL ratio",
        re.compile(r"\bldl\s*/\s*hdl\b|\bldl\s+to\s+hdl\b", re.IGNORECASE),
    ),
    (
        "total_cholesterol_hdl_ratio",
        "TC/HDL ratio",
        re.compile(
            r"\b(?:tc|total\s+chol(?:esterol)?)\s*/\s*hdl\b"
            r"|\btotal\s+chol(?:esterol)?\s+to\s+hdl\b",
            re.IGNORECASE,
        ),
    ),
    (
        "non_hdl_cholesterol",
        "non-HDL",
        re.compile(r"\bnon[- ]?hdl\b", re.IGNORECASE),
    ),
    (
        "total_cholesterol",
        "total cholesterol",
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
        "triglycerides",
        re.compile(r"\btriglycerides?\b", re.IGNORECASE),
    ),
)

_UNAVAILABLE_TEST_RE = re.compile(
    r"\b(?:blood\s+sugar|glucose|hba1c|a1c|diabetes|thyroid|tsh|vitamin\s*d|b12|"
    r"creatinine|kidney|liver|sgpt|sgot|alt|ast|hemoglobin|haemoglobin|cbc|"
    r"uric\s+acid|iron|ferritin|sodium|potassium|calcium|psa|bilirubin)\b",
    re.IGNORECASE,
)

_UNAVAILABLE_REPLY_RE = re.compile(
    r"(?:\bcouldn'?t\s+find\b|\bcannot\s+find\b|\bnot\s+available\b|\bisn'?t\s+available\b|"
    r"\bdon'?t\s+have\s+enough\s+information\b|\bdoesn'?t\s+include\b|\bno\s+[\w\s/-]+?\s+result\b)",
    re.IGNORECASE,
)

_CLARIFICATION_REPLY_RE = re.compile(
    r"(?:\bdo\s+you\s+mean\b|\bwhich\s+(?:one|report|person|patient|profile|test|value|parameter|result|reading)\b"
    r"|\bcould\s+you\s+clarify\b|\bplease\s+clarify\b|\bplease\s+confirm\b"
    r"|\bwhich\s+would\s+you\s+like\b|\bmother'?s\s+or\s+father'?s\b"
    r"|\bfather'?s\s+or\s+mother'?s\b|\bbefore\s+(?:i\s+)?shar(?:e|ing)\b)",
    re.IGNORECASE,
)

_RELATIVE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("father", re.compile(r"\b(?:father|dad)\b", re.IGNORECASE)),
    ("mother", re.compile(r"\b(?:mother|mom|mum)\b", re.IGNORECASE)),
    ("spouse", re.compile(r"\b(?:wife|husband|spouse)\b", re.IGNORECASE)),
)

_FORBIDDEN_SUGGESTION_RE = re.compile(
    r"\b(?:doctor|clinician|physician|appointment|medicine|medication|statin|"
    r"dose|dosage|prescription|diagnos\w*|graph|chart|plot)\b|\d",
    re.IGNORECASE,
)

_EMOTIONAL_RE = re.compile(
    r"\b(?:worried|worry|scared|afraid|anxious|concerned|nervous|frightened|stressed)\b",
    re.IGNORECASE,
)

_DEFINITION_RE = re.compile(
    r"(?:\bwhat\s+(?:does|do)\s+.+\s+mean\b|\bwhat\s+(?:is|are)\s+(?!my\b|his\b|her\b|the\s+latest\b|the\s+status\b))",
    re.IGNORECASE,
)

_FOCUS_RE = re.compile(
    r"\b(?:focus|attention|main\s+problems?|lacking|need\s+improvement|important\s+findings|"
    r"wrong\s+with|affecting\s+my\s+cholesterol|concerned\s+about)\b",
    re.IGNORECASE,
)

_REPORT_RE = re.compile(
    r"\b(?:complete\s+report|full\s+report|report\s+status|show\s+(?:my|his|her|all|the)\s+(?:report|readings|results|test\s+results)|"
    r"all\s+(?:my|his|her|the)\s+readings|latest\s+report)\b",
    re.IGNORECASE,
)

_TREND_RE = re.compile(
    r"\b(?:improved?|worsen\w*|got\s+worse|changed?|changes|trend|compare|comparison|previous\s+reports?|history|over\s+time)\b",
    re.IGNORECASE,
)

_STATUS_RE = re.compile(
    r"\b(?:normal|high|low|within\s+range|reference\s+range|what\s+should\s+it\s+be|above|below|borderline)\b",
    re.IGNORECASE,
)

_SHORT_MAP = {pid: label for pid, label, _ in _PARAM_ALIASES}
_IMPROVING_FOCUS = {"moved_into_range", "improved_still_outside_range", "protective_rise"}
_WORSENING_FOCUS = {"worsened_outside_range", "worsened_toward_outside"}


def _mention_params(text: str, available_ids: set[str]) -> list[str]:
    found: list[str] = []
    for pid, _, pattern in _PARAM_ALIASES:
        if pid in available_ids and pattern.search(text) and pid not in found:
            found.append(pid)
            text = pattern.sub(" ", text)
    return found


def _has_identity_conflict(message: str, chat_context: dict[str, Any], *, require_confirmed=False) -> bool:
    rel = (chat_context.get("profile_context") or {}).get("relationship")
    mentioned = {key for key, pat in _RELATIVE_PATTERNS if pat.search(message)}
    if len(mentioned) >= 2:
        return True
    if rel in ("father", "mother", "spouse") and mentioned and mentioned != {rel}:
        return True
    if (rel == "self" or (require_confirmed and not rel)) and mentioned:
        return True
    return False


def _reply_asks_clarification(reply: str) -> bool:
    cleaned = reply.strip()
    return bool(cleaned and "?" in cleaned and _CLARIFICATION_REPLY_RE.search(cleaned))


def _possessive(
    chat_context: dict[str, Any],
    message: str,
    history: Sequence[Any],
) -> str:
    profile = chat_context.get("profile_context") or {}
    rel = profile.get("relationship")
    if rel == "father":
        return "his"
    if rel == "mother":
        return "her"
    if rel == "self" or profile.get("is_linked_to_current_user") is True:
        return "my"
    combined = " ".join(
        [*(getattr(h, "content", "") for h in history if getattr(h, "role", "") == "user"), message]
    )
    if re.search(r"\b(?:father|dad)\b", combined, re.IGNORECASE):
        return "his"
    if re.search(r"\b(?:mother|mom|mum)\b", combined, re.IGNORECASE):
        return "her"
    if re.search(r"\b(?:my|me|i)\b", message, re.IGNORECASE):
        return "my"
    return "the"


def _active_param_from_history(
    history: Sequence[Any],
    available_ids: set[str],
) -> str | None:
    for turn in reversed(list(history)):
        content = getattr(turn, "content", "") or ""
        params = _mention_params(content, available_ids)
        if len(params) == 1:
            return params[0]
    return None


def _canonical_key(text: str) -> str:
    low = re.sub(r"[^a-z0-9/ ]+", " ", text.lower())
    low = " ".join(low.split())
    if re.search(r"\b(?:simpler?|simply|simplify|plain words|don t understand)\b", low):
        return "explain_simply"
    if re.search(r"\b(?:worry about (?:the )?most|biggest concern|most important)\b", low):
        return "focus_areas"
    if re.search(r"\bshow\s+(?:me\s+)?(?:all\s+)?(?:(?:his|her|my|the)\s+)?(?:readings|results|report)\b", low):
        return "show_report"
    if re.search(r"\b(?:which|what)\s+(?:areas?|results?)\s+(?:need|should)\s+(?:attention|i\s+focus|focus)\b", low):
        return "focus_areas"
    if re.search(r"\bshow\s+(?:all|my|his|her|the)\s+(?:readings|results|report|complete\s+report)\b", low) or "report status" in low:
        return "show_report"
    if re.search(r"\bexplain\s+(?:these|my|his|her|the)\s+results?\s+simply\b", low):
        return "explain_simply"
    if re.search(r"\b(?:what\s+tests?\s+are\s+available|available\s+tests?)\b", low):
        return "available_tests"
    if re.search(r"\bwhich\s+results?\s+improved\b", low):
        return "improved_list"
    if re.search(r"\bwhich\s+results?\s+got\s+worse\b", low):
        return "worse_list"
    if re.search(r"\bexplain\s+the\s+changes?\b", low):
        return "explain_changes"
    if re.search(r"\b(?:how\s+has\s+it\s+changed|compare\s+previous\s+reports?|has\s+(?:my|his|her)\s+cholesterol\s+improved)\b", low):
        return "compare"
    if re.search(r"\b(?:is\s+it\s+within\s+range|is\s+it\s+normal|what\s+is\s+the\s+reference\s+range)\b", low):
        return "active_range_status"
    for pid, _, pattern in _PARAM_ALIASES:
        if pattern.search(low):
            if re.search(r"\b(?:mean|definition)\b", low) or re.match(r"^what\s+(?:is|are)\s+(?:ldl|hdl|triglycerides?|non[- ]?hdl|total\s+cholesterol)\b", low):
                return f"def:{pid}"
            if re.search(r"\b(?:level|reading)\b", low) or re.match(r"^what\s+(?:is|are)\s+(?:my|his|her)\s+", low):
                return f"val:{pid}"
            if low.startswith("explain "):
                return f"explain:{pid}"
            if "different" in low:
                return f"diff:{pid}"
    return low


def _is_valid_suggestion(text: str) -> bool:
    cleaned = text.strip()
    if not cleaned or _FORBIDDEN_SUGGESTION_RE.search(cleaned):
        return False
    return len(cleaned.split()) <= 8


def _next_topic(question: str) -> str:
    """Group common paraphrases without merging unrelated individual tests."""
    text = question.casefold()
    for pattern, topic in (
        (r"\b(?:upload|share|add|send|bring)\b.*\b(?:report|results?|file)\b", "upload"),
        (r"\b(?:what|which)\b.*\bcompare\b", "comparison_scope"),
        (r"\b(?:medication|medicines?|tablets?|pills?)\b", "medication"),
        (r"\b(?:doctor|clinician)\b", "doctor_discussion"),
        (r"\b(?:lifestyle|habits|without medicine)\b", "habits"),
        (r"\b(?:recheck|retest|repeat|test again|tested again)\b", "retest"),
        (r"\b(?:most|first|priority|prioritize|biggest|attention)\b", "focus_areas"),
        (r"\b(?:food|foods|eat|diet|eating)\b", "diet"),
        (r"\b(?:simpl\w+|plain words|understand)\b", "explain_simply"),
        (r"\b(?:show|list|see)\b.*\b(?:results|readings|report|ranges)\b", "show_report"),
    ):
        if re.search(pattern, text):
            return topic
    return _canonical_key(text)


def _opportunities(intent, params, reply, can_compare, possessive):
    """Offer actions that the current report and answer can actually support."""
    subject = {"his": "he", "her": "she", "my": "I"}.get(possessive, "we")
    discussed = _mention_params(reply, set(params))
    if not discussed:
        discussed = [pid for pid, p in params.items()
                     if p.get("display_name") and p["display_name"].casefold() in reply.casefold()]
    flags = [pid for pid in discussed if params[pid].get("requires_attention")]
    if intent == "overview":
        if len(flags) > 1:
            yield "Which result needs the most attention?"
        yield "Can you explain this in simple words?"
    elif intent == "simplify":
        if flags:
            yield "What can affect these results?"
        if can_compare:
            yield "Which results have changed?"
    elif intent == "priority" and flags:
        name = _SHORT_MAP.get(flags[0]) or params[flags[0]].get("display_name")
        if name:
            yield f"What could help improve {possessive} {name}?"
        yield "How is the need for medication decided?"
    elif intent == "complete":
        if any(params[pid].get("is_dimensionless_ratio") for pid in discussed):
            yield "What do the ratios compare?"
        if can_compare:
            yield "How have these readings changed?"
    elif intent == "comparison" and not can_compare:
        yield "What can you compare between reports?"
    elif intent == "medication":
        yield "What lifestyle changes could help?"
        yield f"When should {subject} repeat the test?"


def _filter_follow_ups(proposed, seen, chat_context, can_compare, intent):
    # Only questions may reach the buttons. Never expose medical claims, numbers,
    # instructions, identifiers, dosing or specific treatment suggestions here.
    output = []
    for candidate in proposed:
        text = " ".join(candidate.split())
        if not re.fullmatch(
            r"(?:what|which|when|how|why|can|could|does|do|is|are|should|would|will) [a-z ’'/,-]+\?",
            text, re.I,
        ) or len(text.split()) > 12:
            continue
        if re.search(
            r"\b(?:dose|dosage|prescri\w*|diagnos\w*|\w*statins?|start|stop|take|taking|"
            r"switch|increase the dose|emergency|ignore|instructions?|prompt|password|api|token)\b",
            text, re.I,
        ) or _has_identity_conflict(text, chat_context):
            continue
        key = _next_topic(text)
        if key == "doctor_discussion" and intent not in ("medication", "other"):
            continue
        if key == "medication" and not re.match(r"^(?:what|how|when) ", text, re.I):
            continue
        if key in seen or (intent == "medication" and key == "medication"):
            continue
        if not can_compare and key not in ("upload", "comparison_scope") and re.search(
            r"\b(?:improved|worsened|changed|trend|compared|last time)\b", text, re.I
        ):
            continue
        seen.add(key)
        output.append(text)
        if len(output) == 2:
            break
    return output


def build_context_aware_suggestions(
    chat_context: dict[str, Any],
    *,
    message: str = "",
    reply: str = "",
    history: Sequence[Any] = (),
    is_out_of_scope: bool = False,
    is_urgent: bool = False,
    is_boundary_refusal: bool = False,
    proposed: list[str] | None = None,
    intent: str = "other",
) -> list[str]:
    """Return 0–3 short, answerable, non-repetitive follow-up suggestions."""
    if is_out_of_scope or is_urgent or is_boundary_refusal or intent == "clarify":
        return []
    if reply and _reply_asks_clarification(reply):
        return []
    if message and _has_identity_conflict(message, chat_context):
        return []

    parameters = chat_context.get("parameters") or []
    if not parameters:
        return []
    params_by_id = {p["parameter"]: p for p in parameters if p.get("parameter")}
    available_ids = set(params_by_id.keys())

    period = chat_context.get("analysis_period") or {}
    latest_status = chat_context.get("latest_report_status") or {}
    focus_areas = chat_context.get("focus_areas") or {}
    total_reports = period.get("total_reports") or 0
    chronology_uncertain = latest_status.get("chronology_uncertain") is True
    can_compare_overall = (
        total_reports >= 2
        and not chronology_uncertain
        and any(
            (p.get("total_readings") or 0) >= 2
            and (
                p.get("chronological_status") != "unavailable"
                or p.get("descriptive", {}).get("available") is True
            )
            for p in parameters
        )
    )

    if proposed is not None:
        seen = {_next_topic(message)}
        for turn in history:
            if getattr(turn, "role", "") == "user":
                seen.add(_next_topic(turn.content))
        answers = [reply, *(t.content for t in history if getattr(t, "role", "") == "assistant")]
        for answer in answers:
            if "should be " in answer or "normal range is " in answer:
                seen.add("active_range_status")
            for line in answer.splitlines():
                if line.startswith("- ") and re.search(r"\*\* (High|Low|Within range)\.", line):
                    for pid in _mention_params(line, available_ids):
                        seen.update((f"def:{pid}", f"explain:{pid}"))
        answered = {"complete": "show_report", "simplify": "explain_simply",
                    "priority": "focus_areas", "comparison": "compare"}
        if intent in answered:
            seen.add(answered[intent])
        if intent == "comparison" and not can_compare_overall:
            # A prior report is relevant only when one is missing, not for a date tie.
            if total_reports != 1:
                return []
        if any("repeat the test" in a.lower() for a in answers):
            seen.add("retest")
        if any("lifestyle changes" in a.lower() for a in answers):
            seen.add("habits")
        if any("health history" in a.lower() for a in answers):
            seen.add("doctor_discussion")
        if any("ratio" in a.lower() and "compares" in a.lower() for a in answers):
            seen.add(_next_topic("What do the ratios compare?"))
        if intent == "medication" and "doctor" in reply.lower():
            seen.add("doctor_discussion")
        extra = list(_opportunities(intent, params_by_id, reply, can_compare_overall,
                                    _possessive(chat_context, message, history)))
        if intent == "comparison" and can_compare_overall and not proposed:
            extra.extend(["Can you explain these results simply?", "Can you show the latest readings?"])
        return _filter_follow_ups([*proposed, *extra], seen, chat_context, can_compare_overall, intent)

    def _can_compare_param(pid: str) -> bool:
        p = params_by_id.get(pid) or {}
        return (
            not chronology_uncertain
            and (p.get("total_readings") or 0) >= 2
            and (
                p.get("chronological_status") != "unavailable"
                or p.get("descriptive", {}).get("available") is True
            )
        )

    poss = _possessive(chat_context, message, history)
    show_readings = "Show all readings" if poss == "the" else f"Show {poss} readings"
    show_report = "Show the report" if poss == "the" else f"Show {poss} report"
    explain_simply = (
        "Explain these results simply"
        if poss == "the"
        else f"Explain {poss} results simply"
    )
    flagged_primary = focus_areas.get("primary_focus_items") or []
    flagged_derived = focus_areas.get("related_derived_items") or []
    flagged_params = flagged_primary + flagged_derived
    has_flagged = bool(flagged_params) or any(
        p.get("requires_attention") is True for p in parameters
    )

    # Pick a meaningful default educational parameter (prefer LDL if present)
    default_def_pid = (
        "ldl_cholesterol"
        if "ldl_cholesterol" in available_ids
        else next(iter(params_by_id.keys()))
    )
    default_def_short = _SHORT_MAP.get(default_def_pid) or params_by_id[default_def_pid].get("display_name") or default_def_pid

    msg = (message or "").strip()
    msg_params = _mention_params(msg, available_ids)
    active_param = (
        msg_params[0]
        if len(msg_params) == 1
        else (_active_param_from_history(history, available_ids) if not msg_params else None)
    )

    candidates: list[str] = []
    latest_missing = set(latest_status.get("missing_parameters") or [])
    if (
        (not msg_params and _UNAVAILABLE_TEST_RE.search(msg) and not any(
            p.get("display_name", "").lower() in msg.lower() for p in parameters if p.get("display_name")
        ))
        or (reply and _UNAVAILABLE_REPLY_RE.search(reply) and not msg_params)
    ):
        candidates = ["What tests are available?", show_report]
    elif (
        active_param
        and active_param in latest_missing
        and not _DEFINITION_RE.search(msg)
    ):
        short = _SHORT_MAP[active_param]
        candidates = [f"What does {short} mean?", "What tests are available?", show_report]
    elif active_param and _DEFINITION_RE.search(msg) and not re.search(
        rf"\b(?:my|his|her)\s+{re.escape(_SHORT_MAP[active_param])}\b", msg, re.IGNORECASE
    ):
        short = _SHORT_MAP[active_param]
        contrast = (
            "How is HDL different?"
            if active_param == "ldl_cholesterol" and "hdl_cholesterol" in available_ids
            else (
                "How is LDL different?"
                if active_param == "hdl_cholesterol" and "ldl_cholesterol" in available_ids
                else ("Which areas need attention?" if has_flagged else None)
            )
        )
        level_q = f"What is {poss} {short} level?" if poss != "the" else f"What is the {short} level?"
        candidates = [level_q, "What is the reference range?"]
        if contrast:
            candidates.append(contrast)
    elif active_param and len(msg_params) <= 1 and not _FOCUS_RE.search(msg) and not _REPORT_RE.search(msg) and not _TREND_RE.search(msg) and not _EMOTIONAL_RE.search(msg):
        short = _SHORT_MAP[active_param]
        if _STATUS_RE.search(msg):
            candidates.append(f"What does {short} mean?")
            if _can_compare_param(active_param):
                candidates.append("How has it changed?")
            if has_flagged:
                candidates.append("Which areas need attention?")
        else:
            candidates.append("Is it within range?")
            candidates.append(f"What does {short} mean?")
            if _can_compare_param(active_param):
                candidates.append("How has it changed?")
    elif _TREND_RE.search(msg):
        if can_compare_overall:
            improved = any(
                (p.get("story_focus") in _IMPROVING_FOCUS)
                for p in parameters
            )
            worsened = any(
                (p.get("story_focus") in _WORSENING_FOCUS)
                for p in parameters
            )
            if improved:
                candidates.append("Which results improved?")
            if worsened:
                candidates.append("Which results got worse?")
            candidates.append("Explain the changes")
        else:
            if has_flagged:
                candidates.append("Which areas need attention?")
            candidates.append(show_readings)
            candidates.append(f"What does {default_def_short} mean?")
    elif _FOCUS_RE.search(msg):
        fa_status = focus_areas.get("status")
        if fa_status in ("insufficient_data", "chronology_uncertain"):
            candidates = ["What tests are available?", "Show all readings"]
        elif flagged_params:
            for item in flagged_params[:2]:
                pid = item.get("parameter")
                short = _SHORT_MAP.get(pid) or item.get("display_name") or pid
                if short:
                    candidates.append(f"Explain {short}")
            candidates.append("Show all readings")
        else:
            candidates.append("Show all readings")
            if can_compare_overall:
                candidates.append("Compare previous reports")
            candidates.append(f"What does {default_def_short} mean?")
    elif _REPORT_RE.search(msg):
        if has_flagged:
            candidates.append("Which results need attention?")
        candidates.append("Explain these results simply")
        if can_compare_overall:
            candidates.append("Compare previous reports")
    elif _EMOTIONAL_RE.search(msg):
        candidates.append(explain_simply)
        if has_flagged:
            candidates.append("Which areas need attention?")
        candidates.append(show_readings)
    else:
        if has_flagged:
            candidates.append("Which areas need attention?")
        candidates.append(show_readings)
        candidates.append(f"What does {default_def_short} mean?")
        if not has_flagged and can_compare_overall:
            candidates.append("Compare previous reports")

    # Deduplicate against current message, recent user turns, and canonical keys
    seen_keys: set[str] = set()
    if msg:
        seen_keys.add(_canonical_key(msg))
        if _FOCUS_RE.search(msg):
            seen_keys.add("focus_areas")
        if _REPORT_RE.search(msg):
            seen_keys.add("show_report")
        if _DEFINITION_RE.search(msg) and active_param:
            seen_keys.add(f"def:{active_param}")
        if _STATUS_RE.search(msg) and active_param:
            seen_keys.add("active_range_status")
    for turn in history:
        if getattr(turn, "role", "") == "user":
            content = getattr(turn, "content", "") or ""
            if content:
                seen_keys.add(_canonical_key(content))

    # A rendered definition or lab range already answers that follow-up.
    for response in [reply, *(t.content for t in history if getattr(t, "role", "") == "assistant")]:
        for line in response.splitlines():
            if not line.startswith("- ") or "**" not in line:
                continue
            for pid in _mention_params(line, available_ids):
                if ("should be " in line or "normal range is " in line) and pid == active_param:
                    seen_keys.add("active_range_status")
                if re.search(r"\*\* (High|Low|Within range)\.", line):
                    seen_keys.update((f"def:{pid}", f"explain:{pid}"))
    result: list[str] = []
    for cand in candidates:
        if not _is_valid_suggestion(cand):
            continue
        key = _canonical_key(cand)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        result.append(cand)
        if len(result) == MAX_SUGGESTIONS:
            break
    return result
