from . import common, general_medical, multiple_report, output_contract, safety, single_report


TASKS = frozenset({"single_report", "multiple_report", "general_medical"})

# None marks shared rules, including date provenance, lab vs configured
# ranges, and the limits on personal inferences embedded in task fragments.
_FRAGMENTS = (
    (None, common.ROLE),
    (None, safety.GROUNDING_HEADER),
    (None, common.FACTS),
    (None, safety.MISSING_TESTS),
    (None, single_report.LAB_RANGES),
    (None, multiple_report.DATES_AND_DOCUMENTS),
    (None, safety.EMERGENCY_AND_DIAGNOSIS),
    (None, output_contract.URGENCY),
    (None, safety.PROVENANCE_AND_HISTORY),
    (None, output_contract.SCOPE),
    (None, common.TONE_AND_CONTINUITY),
    (None, output_contract.FOLLOW_UPS_AND_DISPLAY),
    (None, safety.MEDICATION),
    (None, general_medical.PERSONAL_AND_GENERAL),
    (None, common.RESPONSE_DEPTH),
    ('single_report', single_report.PARAMETER_VALUE),
    ('general_medical', general_medical.DEFINITION),
    ('single_report', single_report.STATUS_AND_REPORT_VIEWS),
    ('general_medical', general_medical.SIMPLIFICATION),
    ('single_report', single_report.DETAIL),
    ('multiple_report', multiple_report.COMPARISON),
    (None, common.QUESTIONS_AND_MEMORY),
    (None, safety.UNAVAILABLE_RESULTS),
    (None, common.CAREGIVER),
    (None, general_medical.TERMS_AND_CALCULATIONS),
    (None, safety.REFERRALS),
    ('multiple_report', multiple_report.HISTORY_WINDOWS),
    (None, common.LENGTH_AND_FORMAT),
    (None, output_contract.CHARTS_AND_CLAIMS),
    (None, common.FIRST_SENTENCE),
)


def build_report_chat_system_prompt(modules: frozenset[str] | None = None) -> str:
    """Unknown or absent selections retain the full compatibility prompt."""
    selected = modules if modules and modules <= TASKS else TASKS
    return "\n".join(text for task, text in _FRAGMENTS if task is None or task in selected)


_CHATBOT_B_REPLACED = (
    output_contract.FOLLOW_UPS_AND_DISPLAY,
    output_contract.CHARTS_AND_CLAIMS,
    single_report.PARAMETER_VALUE,
)


def build_chatbot_system_prompt(
    modules: frozenset[str] | None = None,
    *,
    include_missing_example: bool = False,
) -> str:
    """Build the modular system prompt for /chatbot/message only.

    Leaves ``build_report_chat_system_prompt`` byte-for-byte unchanged for
    ``report-assistant``, replaces conflicting output-contract fragments with
    ``output_contract.chatbot_b_display_and_claims``, and appends only the
    plain-language style example(s) matching the selected module(s).
    """
    selected = modules if modules and modules <= TASKS else TASKS
    parts = [
        text
        for task, text in _FRAGMENTS
        if (task is None or task in selected) and text not in _CHATBOT_B_REPLACED
    ]
    parts.append(output_contract.chatbot_b_display_and_claims)
    parts.append(common.chatbot_b_plain_language)
    example_scope = modules if modules and modules <= TASKS else frozenset()
    if "single_report" in example_scope:
        parts.append(single_report.chatbot_b_single_example)
    if "multiple_report" in example_scope:
        parts.append(multiple_report.chatbot_b_change_example)
    if "general_medical" in example_scope:
        parts.append(general_medical.chatbot_b_meaning_example)
    if include_missing_example or not example_scope:
        parts.append(safety.chatbot_b_missing_example)
    return "\n".join(parts)
