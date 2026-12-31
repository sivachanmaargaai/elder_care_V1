"""Shared deterministic emergency, medication, boundary, and greeting checks.

Reused by both the stateless report assistant and the persistent chatbot.
Default flags preserve report-assistant's existing behavior exactly.
"""

from __future__ import annotations

import os
import re
from typing import Any

MEDICATION_REPLY = (
    "Your doctor needs to decide whether medicine is right for you and what dose is safe. "
    "Please review your results, health history and current medicines with your doctor "
    "before starting, stopping or changing treatment."
)

DIAGNOSIS_REPLY = (
    "These laboratory results alone cannot confirm or rule out a disease or predict "
    "a heart attack. Your doctor can assess the results alongside your symptoms and "
    "medical history."
)

CHANGE_ADVICE = (
    "Do not stop, skip or change a medicine or its dose without talking to the prescribing doctor. "
    "A blood test alone cannot determine whether to continue treatment."
)

DIABETES_TESTS = {"glucose", "blood_glucose", "blood_sugar", "fasting_glucose", "hba1c", "a1c"}

_MED_SUBJECT = r"(?:i|we|he|she|they|him|her|me|us|my\s+(?:father|mother|dad|mom|husband|wife|spouse|parent)s?)"
_MED_NOUN = (
    r"(?:(?:cholesterol|statin)\s+)?(?:tablets?|pills?|medicines?|medications?|drugs?|"
    r"statins?|atorvastatin|rosuvastatin|simvastatin|capsules?)"
)
_MED_TAIL = (
    r"(?:\s+for\s+(?:this|it|that|(?:my|his|her|the)\s+"
    r"(?:cholesterol|report|condition|results?|lipids?(?:\s+(?:levels?|profile))?)))?"
    r"(?:[\s,]+(?:and\s+)?(?:how\s+much|what\s+dose|what\s+dosage))?"
)
_PRESCRIPTION_REQUEST_RE = re.compile(
    rf"(?:should\s+{_MED_SUBJECT}\s+(?:start\s+taking|start|stop\s+taking|stop|take|give|change|increase|decrease|reduce)\s+"
    rf"(?:(?:a|an|the|my|his|her|any)\s+)?{_MED_NOUN}{_MED_TAIL}"
    rf"|(?:which|what)\s+{_MED_NOUN}\s+(?:should\s+{_MED_SUBJECT}\s+(?:take|start|use|give)|to\s+(?:give|take|start|use)(?:\s+{_MED_SUBJECT})?){_MED_TAIL}"
    rf"|what\s+(?:dose|dosage)\s+(?:of\s+{_MED_NOUN}\s+)?(?:mg\s+)?should\s+{_MED_SUBJECT}\s+take{_MED_TAIL}"
    rf"|how\s+much\s+{_MED_NOUN}\s+should\s+{_MED_SUBJECT}\s+take{_MED_TAIL}"
    rf"|(?:can|could|please)\s+(?:you\s+)?(?:prescribe|recommend|suggest)\s+(?:(?:a|an|some|any)\s+)?{_MED_NOUN}(?:\s+(?:for|to)\s+{_MED_SUBJECT})?{_MED_TAIL})",
    re.IGNORECASE,
)

_MED_CHANGE = re.compile(
    r"\b(?:stop|discontinue|continue|keep taking|stay on|reduce|lower|cut down|"
    r"increase|raise|double|halve|skip|miss|change|switch|pause|restart|adjust|"
    r"stopping|continuing|reducing|increasing|skipping|changing|come off)\b",
    re.I,
)
_MED_OBJECT = re.compile(rf"\b(?:{_MED_NOUN}|meds?|doses?|dosage|treatment)\b", re.I)
_DECISION = re.compile(
    r"\b(?:can|could|may|should|shall|would|need to|have to|okay|ok|safe|"
    r"advisable|allowed|recommend|advise|do i|do we|does he|does she)\b",
    re.I,
)

_DIAGNOSIS_REQUEST_RE = re.compile(
    r"(?:(?:can you diagnose me[ ,]+)?do i have "
    r"(?:heart disease|coronary disease|diabetes|fatty liver|cancer)"
    r"|diagnose me|am i going to have a heart attack|confirm my diagnosis)",
    re.IGNORECASE,
)

_CLAUSE_SPLIT_RE = re.compile(
    r"(?:[.;!\n]+|\b(?:but|however|yet|although|though|except|whereas)\b)",
    re.IGNORECASE,
)

_INFO_QUESTION_RE = re.compile(
    r"(?:\bwhat\s+(?:does|do|is|are|causes?)\b"
    r"|\bwhy\s+(?:does|do|is|are)\b"
    r"|\bmeaning\s+of\b|\bdefinition\s+of\b"
    r"|\bin\s+case\s+of\b"
    r"|\bif\s+(?:someone|anyone|a\s+person|he|she|they)\b"
    r"|\bcan\s+.+\s+cause\b"
    r"|\bcould\s+.+\s+mean\b"
    r"|\bwhen\s+is\b)",
    re.IGNORECASE,
)

_HISTORICAL_RE = re.compile(
    r"(?:\b\d+\s+(?:day|week|month|year)s?\s+ago\b"
    r"|\b(?:two|three|four|five|several|many|some|a\s+few|a|an)\s+(?:day|week|month|year)s?\s+ago\b"
    r"|\byesterday\b|\blast\s+(?:week|month|year)\b"
    r"|\bused\s+to\b|\bpreviously\b|\bin\s+the\s+past\b"
    r"|\bhistory\s+of\b|\bno\s+longer\b|\bresolved\b|\bwent\s+away\b"
    r"|\bfeel(?:s|ing)?\s+(?:fine|okay|ok|better|normal)\s+now\b"
    r"|\brecovered\b)",
    re.IGNORECASE,
)

_NEGATION_BEFORE_RE = re.compile(
    r"(?:\bno|not|without|never|denies?|denied|free\s+of|none|neither|nor"
    r"|don'?t|doesn'?t|didn'?t|do\s+not|does\s+not|did\s+not)\b(?:\s+\w+){0,3}\s*$",
    re.IGNORECASE,
)

_EMERGENCY_PATTERNS: dict[str, re.Pattern[str]] = {
    "chest_pain": re.compile(
        r"\b(?:chest\s+pain|chest\s+pressure|chest\s+tightness|crushing\s+chest)\b",
        re.IGNORECASE,
    ),
    "breathing": re.compile(
        r"\b(?:difficulty\s+breathing|trouble\s+breathing|hard\s+to\s+breathe"
        r"|struggling\s+to\s+breathe|can(?:'|no)?t\s+breathe(?:\s+properly)?"
        r"|unable\s+to\s+breathe|not\s+breathing|stopped\s+breathing"
        r"|shortness\s+of\s+breath|severe\s+breathlessness|gasping\s+for\s+air)\b",
        re.IGNORECASE,
    ),
    "unresponsive": re.compile(
        r"\b(?:unconscious|unresponsive|not\s+responding|passed\s+out"
        r"|collapsed|won'?t\s+wake\s+up|can(?:'|no)?t\s+wake\s+up)\b",
        re.IGNORECASE,
    ),
    "stroke_signs": re.compile(
        r"\b(?:(?:suddenly\s+)?(?:can(?:'|no)?t|unable\s+to)\s+speak"
        r"|slurred\s+speech|face\s+(?:is\s+)?drooping|facial\s+droop(?:ing)?"
        r"|one\s+side\s+(?:of\s+(?:her|his|their|my|the)\s+face\s+)?(?:is\s+)?drooping"
        r"|one\s+side\s+(?:is\s+)?(?:weak|numb|paraly[sz]ed))\b",
        re.IGNORECASE,
    ),
    "other_acute": re.compile(
        r"\b(?:having\s+a\s+seizure|seizure\s+right\s+now"
        r"|choking\s+right\s+now|uncontrolled\s+bleeding|severe\s+bleeding)\b",
        re.IGNORECASE,
    ),
}

_ACTIVE_CHEST_CONTEXT_RE = re.compile(
    r"\b(?:have|has|having|experiencing|feel|feels|feeling|getting|right\s+now|currently|now|sudden|severe|crushing)\b",
    re.IGNORECASE,
)

_I_HAD_RE = re.compile(r"\bi\s+had\b", re.IGNORECASE)

_RECENT_DAY_RE = re.compile(
    r"\b(?:today|this\s+(?:morning|afternoon|evening)|tonight|yesterday|last\s+night)\b",
    re.IGNORECASE,
)

_OLDER_HISTORICAL_RE = re.compile(
    r"(?:\b\d+\s+(?:day|week|month|year)s?\s+ago\b"
    r"|\b(?:two|three|four|five|several|many|some|a\s+few|a|an)\s+(?:day|week|month|year)s?\s+ago\b"
    r"|\blast\s+(?:week|month|year)\b"
    r"|\bused\s+to\b|\bpreviously\b|\bin\s+the\s+past\b"
    r"|\bhistory\s+of\b)",
    re.IGNORECASE,
)

_RECENT_URGENT_KINDS = frozenset({"chest_pain", "breathing", "stroke_signs"})

# Standalone conversational intents (matched via fullmatch after normalization).
_SOCIAL_INTENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"good\s+morning(?:\s+(?:there|team|assistant|everyone))?", re.IGNORECASE),
        "Good morning! How can I help you?",
    ),
    (
        re.compile(r"good\s+afternoon(?:\s+(?:there|team|assistant|everyone))?", re.IGNORECASE),
        "Good afternoon! How can I help you?",
    ),
    (
        re.compile(r"good\s+evening(?:\s+(?:there|team|assistant|everyone))?", re.IGNORECASE),
        "Good evening! How can I help you?",
    ),
    (
        re.compile(
            r"(?:(?:hi+|hey+|hello+|good\s+(?:morning|afternoon|evening))[\s,]+)?"
            r"how\s+(?:are\s+you(?:\s+doing)?(?:\s+today)?|is\s+it\s+going)",
            re.IGNORECASE,
        ),
        "I'm here and ready to help. How are you today?",
    ),
    (
        re.compile(
            r"(?:hi+|hey+|hello+|hiya|greetings|namaste)(?:\s+(?:there|assistant|bot|ai))?",
            re.IGNORECASE,
        ),
        "Hello! How can I help you today?",
    ),
    (
        re.compile(
            r"(?:(?:many|a\s+lot\s+of)\s+)?(?:thank\s+you|thanks|thankyou)"
            r"(?:\s+(?:so\s+much|very\s+much|a\s+lot))?\s+for\s+"
            r"(?:explaining|your\s+help|helping|the\s+(?:explanation|help|info|information)|everything|that)",
            re.IGNORECASE,
        ),
        "You're welcome! I'm glad that helped.",
    ),
    (
        re.compile(
            r"(?:(?:ok(?:ay)?|alright)[\s,]+)?(?:(?:many|a\s+lot\s+of)\s+)?"
            r"(?:thank\s+you|thanks|thankyou|thx|ty)"
            r"(?:\s+(?:so\s+much|very\s+much|a\s+lot|assistant))?",
            re.IGNORECASE,
        ),
        "You're welcome!",
    ),
    (
        re.compile(
            r"(?:(?:ok(?:ay)?|alright)[\s,]+)?(?:understood|makes\s+sense|got\s+it|"
            r"i\s+understand|that\s+(?:helps|makes\s+sense|is\s+clear)|"
            r"clear\s+now|sounds\s+good|noted)",
            re.IGNORECASE,
        ),
        "Glad that helped.",
    ),
    (
        re.compile(
            r"(?:good\s*bye|bye+(?:\s+bye)?|see\s+you(?:\s+(?:later|soon))?|"
            r"take\s+care|have\s+a\s+(?:good|great|nice|lovely)\s+day|good\s+night)",
            re.IGNORECASE,
        ),
        "Take care. Have a lovely day!",
    ),
    (
        re.compile(
            r"(?:what\s+(?:can|do)\s+you\s+do|how\s+can\s+you\s+help(?:\s+me)?|"
            r"what\s+are\s+you(?:r\s+capabilities|\s+able\s+to\s+do)?|"
            r"who\s+are\s+you|tell\s+me\s+what\s+you\s+can\s+do)",
            re.IGNORECASE,
        ),
        "I can help you understand your blood reports, explain your test results and compare your previous readings.",
    ),
    (
        re.compile(
            r"(?:(?:can|could|will|would)\s+you\s+(?:please\s+)?help(?:\s+me)?(?:\s+please)?|"
            r"(?:i\s+need|need)\s+help)",
            re.IGNORECASE,
        ),
        "Of course! What would you like help with?",
    ),
)


def is_medication_decision(message: str) -> bool:
    # A request to lower cholesterol without medicine is not a dose change.
    actions = re.sub(
        r"\b(?:lower|reduce|increase|raise|change)\s+(?:(?:my|his|her|the)\s+)?"
        r"(?:ldl|hdl|cholesterol|triglycerides|blood sugar)\b(?!\s+(?:tablets?|pills?|medication|dose))",
        "",
        message,
        flags=re.I,
    )
    return bool(
        _MED_CHANGE.search(actions)
        and _MED_OBJECT.search(message)
        and (
            _DECISION.search(message)
            or message.rstrip().endswith("?")
            or _MED_CHANGE.match(message.strip())
        )
    )


def detect_current_emergency(
    message: str,
    *,
    user_phone_number: str | None = None,
    treat_i_had_as_current: bool = False,
) -> str | None:
    """Return immediate, calm emergency guidance for clear current emergencies.

    When ``treat_i_had_as_current`` is True (used only by ``/chatbot/message``),
    first-person ``"I had ..."`` symptoms are treated as current unless the clause
    explicitly refers to the past or is negated. Chest pain, breathing trouble, or
    stroke signs reported for today or yesterday also trigger urgent guidance even
    if the symptom has resolved or gone away.
    """
    matched: set[str] = set()
    for raw_clause in _CLAUSE_SPLIT_RE.split(message):
        clause = raw_clause.strip()
        if not clause:
            continue
        if _INFO_QUESTION_RE.search(clause):
            continue
        recent_day = treat_i_had_as_current and bool(_RECENT_DAY_RE.search(clause))
        older_past = bool(_OLDER_HISTORICAL_RE.search(clause))
        if older_past:
            continue
        if not recent_day and _HISTORICAL_RE.search(clause):
            continue
        skip_i_had = not treat_i_had_as_current and bool(re.match(r"^\s*i\s+had\b", clause, re.IGNORECASE))
        skip_other_had = not recent_day and bool(re.search(
            r"\b(?:he|she|they|father|mother|dad|mom)\s+had\b", clause, re.IGNORECASE
        ))
        if skip_i_had or skip_other_had:
            continue

        for kind, pattern in _EMERGENCY_PATTERNS.items():
            if recent_day and _HISTORICAL_RE.search(clause) and kind not in _RECENT_URGENT_KINDS:
                continue
            for match in pattern.finditer(clause):
                prefix = clause[: match.start()]
                if _NEGATION_BEFORE_RE.search(prefix):
                    continue
                if kind == "chest_pain":
                    active_chest = _ACTIVE_CHEST_CONTEXT_RE.search(clause) or (
                        treat_i_had_as_current and (_I_HAD_RE.search(clause) or recent_day)
                    )
                    if not active_chest:
                        continue
                matched.add(kind)

    if not matched:
        return None

    if "chest_pain" in matched and "breathing" in matched:
        summary = "Chest pain with difficulty breathing can be a medical emergency."
    elif "unresponsive" in matched:
        summary = "Being unconscious or unresponsive can be a medical emergency."
    elif "stroke_signs" in matched:
        summary = "Sudden trouble speaking or facial drooping can be a medical emergency."
    elif "breathing" in matched:
        summary = "Difficulty breathing can be a medical emergency."
    elif "chest_pain" in matched:
        summary = "Chest pain can be a medical emergency."
    else:
        summary = "These symptoms can be a medical emergency."

    configured_number = os.getenv("EMERGENCY_NUMBER", "").strip()
    if configured_number:
        call_line = f"Call {configured_number} now."
    elif user_phone_number and user_phone_number.strip().startswith("+91"):
        call_line = "If you are in India, call 112 now."
    else:
        call_line = "Contact your local emergency services now."

    return f"Please call emergency services immediately. {summary} {call_line}"


def detect_social_reply(message: str) -> str | None:
    """Return a brief natural reply for clearly standalone social messages."""
    normalized = " ".join(message.strip().split()).strip("!.?,;:").strip()
    if not normalized:
        return None
    for pattern, reply in _SOCIAL_INTENTS:
        if pattern.fullmatch(normalized):
            return reply
    return None


def medical_boundary_reply(
    message: str,
    chat_context: dict[str, Any] | None = None,
) -> str | None:
    # Mixed questions and potential symptoms need the full safety-aware prompt.
    cleaned = message.strip().rstrip("?")
    if _PRESCRIPTION_REQUEST_RE.fullmatch(cleaned):
        return MEDICATION_REPLY
    if _DIAGNOSIS_REQUEST_RE.fullmatch(cleaned):
        if re.search(r"\bdiabetes\b", cleaned, re.IGNORECASE) and chat_context is not None:
            present = {
                str(p.get("parameter", "")).lower()
                for p in (chat_context.get("parameters") or [])
            }
            if not (present & DIABETES_TESTS):
                return (
                    "I couldn't find a blood glucose or HbA1c result in your available "
                    "reports, so I can't determine that from this information. A "
                    "diagnosis requires assessment by a clinician."
                )
        return DIAGNOSIS_REPLY
    return None
