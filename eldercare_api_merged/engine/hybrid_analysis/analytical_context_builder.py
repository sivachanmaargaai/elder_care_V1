"""Project verified factual fields for a future summarization stage."""

from copy import deepcopy

INSTRUCTIONS = [
    "Use the supplied verified analytical findings.",
    "Explain parameter descriptions in simple language.",
    "Distinguish historical observations from the current collection.",
    "Preserve unavailable values and describe relevant limitations.",
    "Keep the configured ratio categories in their laboratory context.",
    "Avoid new medical inferences, diagnoses, or medication recommendations.",
]


def build_context(report: dict) -> dict:
    quality = report["data_quality"]
    ready = quality["analytical_validation_status"] == "validated_for_poc"
    context = {
        "purpose": "future_patient_friendly_summary_testing",
        "is_synthetic": report["is_synthetic"],
        "ready_for_synthetic_llm_test": ready,
        "ready_for_patient_facing_llm": False,
        "instructions": INSTRUCTIONS.copy(),
        "warnings": quality["warnings"],
        "limitations": quality["limitations"],
    }
    if quality["analytical_validation_status"] == "validated_for_report_display":
        context["ready_for_report_chat"] = True
        context["purpose"] = "explain_reported_values"
        context["instructions"][0] = "Explain only reported values. Clinical verification is pending."
    elif not ready:
        return context
    patient = report["patient_context"]
    demographics = patient["demographic_resolution"]
    patient_fields = {
        "age_years": patient["age_years"],
        "sex": patient["sex"],
        "demographic_resolution": {
            "status": demographics["resolution_status"],
            "conflicting_fields": demographics["conflicting_fields"],
            "fields": {
                name: {
                    key: value
                    for key, value in field.items()
                    if key
                    in (
                        "status",
                        "supporting_reports",
                        "agreement_percentage",
                        "valid_observations",
                    )
                }
                for name, field in demographics["fields"].items()
            },
        },
    }
    parameters = deepcopy(report["parameter_analysis"])
    # Labels link observations from the same document without exposing database IDs.
    report_labels = {}
    for parameter in parameters:
        parameter.pop("current_report_id", None)
        for row in parameter["historical_readings"]:
            source_id = row.get("source_report_id")
            if source_id is not None:
                row["report_label"] = report_labels.setdefault(
                    source_id, f"Document {len(report_labels) + 1}"
                )
            for key in (
                "source_report_id",
                "extraction_id",
                "file_name",
                "laboratory_name",
                "method",
            ):
                row.pop(key, None)
    if not ready:
        # Regular report chat needs the same de-identified reading history,
        # without clinical findings, reference rules or patient demographics.
        context["analysis_period"] = {
            key: value for key, value in report["analysis_context"].items()
            if key != "latest_report_id"
        }
        context["parameter_analysis"] = parameters
        return context
    combined = report["combined_abnormalities"]
    context.update(
        patient_context=patient_fields,
        analysis_period={
            key: value
            for key, value in report["analysis_context"].items()
            if key != "latest_report_id"
        },
        parameter_analysis=parameters,
        overall_summary=report["overall_summary"],
        combined_abnormalities={
            group: [
                {key: value for key, value in row.items() if key != "report_id"}
                for row in combined[group]
            ]
            for group in ("latest_report", "historical_matched")
        },
        reference_sources=report["reference_sources"],
    )
    return context
