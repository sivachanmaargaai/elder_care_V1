"""Offline regression tests for report chat. No database or model credits needed."""
import pytest

from schemas.report_chat import ChatHistoryMessage, LLMReportClaim, ReadingView
from services.report_chat import build_report_chat_context, build_suggested_questions
from services.report_chat_validation import validate_report_chat_output
from services.report_readings import format_readings, reference_text, status
from test_report_chat import _synth_param, _synthetic_analysis_report


def panel(name, *tests):
    params = []
    for pid, value, unit, limits, flag in tests:
        row = dict(
            value=value, unit=unit, date="2026-12-02", date_basis="sample_collection_date",
            report_label="Document 1", laboratory_reference_range=limits,
            laboratory_reference_status="reported_range_available" if limits else "unit_unknown",
            reported_status=flag, classification=flag, requires_attention=flag != "normal",
        )
        params.append(_synth_param(pid, pid.replace("_", " ").title(), unit, [row]))
    analysis = _synthetic_analysis_report(params)
    analysis["llm_context"]["analysis_period"]["analysis_type"] = name
    return build_report_chat_context(analysis)


@pytest.mark.parametrize("name,pid,value,unit,limits,flag,expected", [
    ("cbc", "hemoglobin", 11.5, "g/dL", "12–16", "L", "12–16"),
    ("blood_sugar", "glucose", 89, "mg/dL", "70-100", "normal", "70–100"),
    ("diabetes", "hba1c", 5.2, "%", "<5.7", "normal", "below 5.7"),
    ("liver", "alt", 52, "U/L", "<=40", "high", "40 or below"),
    ("kidney", "creatinine", 0.912, "mg/dL", "0.6 to 1.2", "normal", "0.6–1.2"),
    ("thyroid", "tsh", 0.003, "mIU/L", ">=0.4", "low", "at least 0.4"),
    ("urinalysis", "specific_gravity", 1.016, None, "1.005-1.030", "normal", "1.005–1.030"),
    ("vitamins", "vitamin_d", 26, "ng/mL", ">30", "low", "above 30"),
    ("iron", "ferritin", 8, "ng/mL", "15-150", "low", "15–150"),
    ("electrolytes", "sodium", 137, "mmol/L", "135-145", "normal", "135–145"),
])
def test_panel_independent_readings(name, pid, value, unit, limits, flag, expected):
    ctx = panel(name, (pid, value, unit, limits, flag))
    text = format_readings(ctx, ReadingView(kind="all"))
    assert f":** {value}" in text and expected in text
    assert ("🟢" if flag == "normal" else "🔴" if flag == "high" else "🟠") in text
    assert "cholesterol" not in text.lower()
    assert not any("cholesterol" in q.lower() for q in build_suggested_questions(ctx))
    assert validate_report_chat_output(reply=text, claims=[], chat_context=ctx, message="All readings").is_valid


def test_lab_flags_and_units_are_per_reading():
    ctx = panel("mixed", ("hba1c", 5.5, "%", None, "normal"),
                ("glucose", 90, "mg/dL", "70-100", "normal"))
    text = format_readings(ctx, ReadingView(kind="all"))
    assert ":** 5.5 %" in text and ":** 90 mg/dL" in text and "normal range unavailable" in text
    assert status({"reported_status": "borderline high"})[0] == "🟡"
    assert status({"reported_status": "critical"})[0] == ""
    assert status({"reported_status": "critical", "critical_verified": True})[0] == "⚠️"
    assert status({"reported_status": "H", "classification": "Average Risk"})[1] == "High"
    assert "unavailable" in reference_text(dict(laboratory_reference_status="unit_incompatible",
                                              laboratory_reference_range="<50"), "mg/dL")


def test_comparison_uses_each_ranges_date_and_checks_units():
    ctx = panel("cbc", ("hemoglobin", 13, "g/dL", "12-16", "normal"))
    rows = ctx["parameters"][0]["all_readings"]
    view = ReadingView(kind="compare", parameters=["hemoglobin"])
    assert format_readings(ctx, view) is None
    rows.append(dict(rows[0], date="2026-10-01", report_label="Document 2",
                     value=11, reported_status="low", laboratory_reference_range="12-15"))
    text = format_readings(ctx, view)
    assert text.index("12–15") < text.index("12–16")
    rows[1]["unit"] = "g/L"
    assert format_readings(ctx, view) is None
    assert format_readings(ctx, ReadingView(kind="latest", parameters=["tsh"])) is None
    ctx["latest_report_status"]["chronology_uncertain"] = True
    assert format_readings(ctx, ReadingView(kind="all")) is None


def test_explanation_rebuilds_from_current_data_if_claim_rejected():
    ctx = panel("lipid_profile", ("ldl_cholesterol", 160, "mg/dL", "<100", "high"),
                ("hdl_cholesterol", 32, "mg/dL", ">=40", "low"))
    history = [ChatHistoryMessage(role="assistant", content="Your HDL is 987 mg/dL.")]
    result = validate_report_chat_output(
        reply="HDL is 987 mg/dL.", chat_context=ctx, history=history, message="Please simplify that.",
        claims=[LLMReportClaim(parameter="hdl_cholesterol", claim_type="reading", value=987)],
    )
    assert not result.is_valid
    assert "Low" in result.safe_reply and "HDL" in result.safe_reply
    assert "987" not in result.safe_reply and "LDL" not in result.safe_reply
    assert "unconfirmed figure" not in result.safe_reply
    for text, valid in [("LDL is low-density lipoprotein.", True), ("LDL is **low**.", False),
                        ("Your LDL is **987 mg/dL**.", False)]:
        assert validate_report_chat_output(reply=text, claims=[], chat_context=ctx,
                                           message="Explain LDL").is_valid == valid


def test_no_fallback_disclosure_for_uncertain_relative():
    ctx = panel("cbc", ("hemoglobin", 12, "g/dL", "12-16", "normal"))
    result = validate_report_chat_output(
        reply="Wrong selection.", claims=[], invalid_selection=True,
        chat_context=ctx, message="Explain my mother's hemoglobin simply.",
    )
    assert not result.is_valid and "12" not in result.safe_reply


def test_claim_cannot_borrow_another_dates_reference():
    ctx = panel("lipid_profile", ("ldl_cholesterol", 160, "mg/dL", "<100", "high"))
    for kind in ("classification", "reference"):
        claim = LLMReportClaim(parameter="ldl_cholesterol", claim_type=kind,
                               classification="high", value=100, comparator="<", date="2025-01-01")
        checked = validate_report_chat_output(
            reply="LDL was high.", claims=[claim], chat_context=ctx, message="Explain LDL.",
        )
        assert not checked.is_valid


def test_suggestions_do_not_repeat_explained_terms():
    ctx = panel("lipid_profile", ("ldl_cholesterol", 160, "mg/dL", "<100", "high"))
    text = format_readings(ctx, ReadingView(kind="explain", parameters=["ldl_cholesterol"]))
    questions = build_suggested_questions(ctx, message="Can you explain it simply?", reply=text)
    assert "What does LDL mean?" not in questions


@pytest.mark.parametrize("limit,phrase", [
    ("< 4.0", "should be below 4.0"), ("<=4.00", "should be 4.00 or below"),
    (">4", "should be above 4"), ("≥ 4", "should be at least 4"),
    ("3.5 - 5.0", "normal range is 3.5–5.0"),
])
def test_plain_limits_preserve_strictness(limit, phrase):
    assert reference_text(dict(laboratory_reference_status="reported_range_available",
                               laboratory_reference_range=limit), None) == phrase


def test_overview_includes_critical_calculation_even_when_model_omits_it():
    ctx = panel("panel", ("test_a", 13, "g/L", "<10", "high"),
                ("test_b", 8, "g/L", "5-10", "normal"),
                ("test_c", 15, "g/L", "<10", "high"),
                ("test_d", 25, "g/L", "<12", "critical high"))
    for param in ctx["parameters"][2:]:
        param["all_readings"][0]["result_origin"] = "reported_calculation"
    row = ctx["parameters"][-1]["all_readings"][0]
    summary = ReadingView(kind="summary", parameters=["test_a"])
    text = format_readings(ctx, summary)
    assert "Test D" in text and "⚠️" not in text
    row["critical_verified"] = True
    text = format_readings(ctx, summary)
    assert "⚠️" in text and "Test D" in text and "Critical high" in text
    assert "**Test A:** 13 (should be below 10)" in text
    assert "Test B" not in text and "Test C" not in text
    full = format_readings(ctx, ReadingView(kind="all"))
    assert "Test C" in full and "Test B" in full and "1 within range" in full


def test_suggestions_respect_history_missing_data_and_scope():
    from services.report_chat_suggestions import build_context_aware_suggestions as suggest

    ctx = panel("cbc", ("hemoglobin", 11, "g/dL", "12-16", "low"))
    history = [ChatHistoryMessage(role="user", content="Please explain simply.")]
    proposed = ["Show me his readings", "Should I stop taking tablets?",
                "How have his results changed?", "Can you explain in simple words?"]
    assert not suggest(ctx, intent="overview", proposed=proposed, history=history)
    assert not suggest(ctx, intent="clarify", proposed=["What does this mean?"])
    assert not suggest(ctx, intent="priority", proposed=["How does this work?"], is_urgent=True)
    suggestions = suggest(ctx, intent="comparison", proposed=["What should I upload?"])
    assert "What can you compare between reports?" in suggestions


def test_doctor_closing_keeps_any_action_or_specific_guidance():
    from services.report_chat import _optional_closing
    intro = "This is worth discussing with your doctor today."
    note = "Your doctor can interpret these results alongside your health history."
    assert not _optional_closing("priority", intro, note)
    assert _optional_closing("medication", intro, note) == note
    for detail in ("Seek urgent care.", "Mention your surgery.", "Check again in 2 days."):
        assert detail in _optional_closing("overview", intro, note + " " + detail)


def test_invalid_model_claim_cannot_corrupt_complete_report(monkeypatch):
    from uuid import uuid4
    from fastapi.testclient import TestClient
    from main import app
    from services import report_chat
    from schemas.report_chat import LLMReportChatOutput
    from test_report_chat import _override_auth_and_db

    ctx = panel("cbc", ("hemoglobin", 11.5, "g/dL", "12-16", "low"),
                ("platelets", 245, "10^9/L", "150-400", "normal"))
    monkeypatch.setattr(report_chat, "load_patient_chat_context", lambda *a, **kw: (ctx, []))

    async def invalid(**kwargs):
        return LLMReportChatOutput(
            intent="complete", is_out_of_scope=False, reply="An invented reading is 999.",
            claims=[LLMReportClaim(parameter="unknown", claim_type="reading", value=999)],
        )

    monkeypatch.setattr(report_chat, "_call_chat_llm", invalid)
    _override_auth_and_db()
    try:
        response = TestClient(app).post(
            "/api/v1/chat/report-assistant",
            json={"patient_profile_id": str(uuid4()), "message": "Show all my results"},
        )
        assert response.status_code == 200
        actual = response.json()
        assert "999" not in actual["reply"] and "invented" not in actual["reply"]
        assert "11.5 g/dL" in actual["reply"] and "245 10^9/L" in actual["reply"]
        assert "Synthetic" in actual["reply"] and actual["suggested_questions"] == []
    finally:
        app.dependency_overrides.clear()
