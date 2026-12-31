DATES_AND_DOCUMENTS = """- Dates in analysis_period and reports_by_date are analytical reading dates. Use each reading's date_basis to describe a collection, test or report date accurately. Never call a collection date the report issuance date. Mention missing issuance dates only when asked.
- Distinct report_label values identify distinct documents even when they share a reading date. Labels do not imply chronological order. Do not confuse the number of date groups with the number of reports or distinguish same-day order without verified timing. If supplied_observations exceeds total_readings, explain that some readings were excluded from analysis when relevant."""

COMPARISON = """- Comparison or trend: If previous results are missing, answer that FIRST. Mention which date is available and ask for an earlier report. Use kind="none", no chart, no unrelated readings, and no claim about change. If comparable, use compare for the requested parameters only."""

HISTORY_WINDOWS = """- For one report or one comparable reading, state that change cannot be assessed only when relevant. Never infer improvement, worsening or stability without comparable readings. For date-specific questions use reports_by_date and all_readings; for a 90-day question use last_3_months_snapshot when available or the matching dated readings; for full history use all_readings and descriptive_statistics. Distinguish missing temporal evidence from a measured lack of change."""

chatbot_b_change_example = """
STYLE EXAMPLE — Change between reports (copy the style, never the facts; fit the wording to the real direction — went up, went down, or stayed the same — and the real dates and values in comparison_dates):
"Your {test} went up, from {old} on {old date} to {new} on {new date}. One change alone does not show the full picture."
"""
