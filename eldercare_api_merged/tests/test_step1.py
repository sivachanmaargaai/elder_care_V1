"""Offline baseline. Model drafts are controlled inputs, never live quality scores."""
import json
from pathlib import Path
import re

import pytest

from schemas.report_chat import LLMReportClaim, ReportChatResponse
from services import hybrid_analysis, report_chat
from services.report_chat_validation import validate_report_chat_output
from step1_fixtures import DAYS, PANEL, PROFILE, june, offline, three  # noqa: F401

CASES = json.loads(Path(__file__).with_name("step1_cases.json").read_text(encoding="utf8"))
TC, LDL, HDL, TG, NON, TCR, LR = PANEL
LABELS = ["Total Cholesterol", "Bad Cholesterol (LDL)", "Good Cholesterol (HDL)",
          "Triglycerides", "Non-HDL Cholesterol", "Total Cholesterol/HDL Ratio", "LDL/HDL Ratio"]
ORIGINAL = [f"Q{i}" for i in range(1, 7)]
MULTI = ["Q8", "Q9", "Q10", "Q11"]


def draft(text, intent="other", kind="none", ids=(), **extra):
    return dict(reply=text, intent=intent, is_out_of_scope=False,
                reading_view=dict(kind=kind, parameters=list(ids)), **extra)


def send(state, case, output=None, history=()):
    question = CASES[case]["question"]
    state.draft = output
    before = len(state.calls)
    res = state.client.post("/api/v1/chat/report-assistant", json={
        "patient_profile_id": str(PROFILE), "message": question, "history": list(history)})
    assert res.status_code == 200, res.text
    body = res.json()
    ReportChatResponse.model_validate(body, strict=True)
    assert set(body) - {"chart"} == {"reply", "is_urgent", "is_out_of_scope", "suggested_questions"}
    assert body["reply"].strip()
    assert body["is_urgent"] is (case == "F1")
    assert body["is_out_of_scope"] is (case in ("G5", "G6"))
    buttons = body["suggested_questions"]
    assert len(buttons) == len({s.strip().casefold() for s in buttons}) <= 3
    assert all(s.strip() for s in buttons)
    assert len(state.calls) == before + int(output is not None)
    if output is not None:
        messages = state.calls[-1]
        assert messages[0]["role"] == "system"
        assert messages[1:-1] == list(history[-6:])
        assert messages[-1] == dict(role="user", content=question)
        ctx = json.loads(messages[0]["content"].split("REPORT_CONTEXT (JSON):\n")[-1])
        assert ctx["profile_context"]["relationship"] == "father"
        count = 3 if case in MULTI else 1
        assert ctx["analysis_period"]["total_reports"] == count
        assert ctx["latest_report_status"]["date"] == DAYS[count - 1]
        assert len(ctx["parameters"]) == 7
        for p in ctx["parameters"]:
            assert [(r["date"], float(r["value"])) for r in p["all_readings"]] == list(
                zip(DAYS[:count], PANEL[p["parameter"]][0][:count]))
    return body


def remember(history, case, body):
    history.extend([dict(role="user", content=CASES[case]["question"]),
                    dict(role="assistant", content=body["reply"])])


def check_panel(text, ids, shared=True, sample=0):
    lines = [line for line in text.splitlines() if line.startswith("- ")]
    assert len(lines) == len(ids), text
    for pid in ids:
        values, bound = PANEL[pid]
        prefix = "🟠" if pid == HDL else "🔴"
        name = LABELS[list(PANEL).index(pid)]
        ref = "at least" if pid == HDL else "below"
        unit = "" if shared else " mg/dL"
        start = f"- {prefix} **{name}:** {values[sample]}{unit} (should be {ref} {int(bound)}"
        assert any(re.match(re.escape(start) + r"(?:\.0)?(?: mg/dL)?\)", line)
                   for line in lines), text
    if shared:
        assert text.count("mg/dL") == 1
    if LR in ids:
        assert "Ratios have no units" in text


def context(state):
    return report_chat.load_patient_chat_context(
        state.db, current_user_id=1, patient_profile_id=PROFILE)[0]


def test_june_evidence(june):
    result = hybrid_analysis.run_patient_hybrid_analysis(
        june.db, current_user_id=1, patient_profile_id=PROFILE)
    patient = result["patient_context"]
    assert (patient["age_years"], patient["sex"]) == (65, "male")
    assert result["data_quality"]["clinical_analysis_allowed"] is False
    assert result["data_quality"]["analytical_validation_status"] == "validated_for_report_display"
    assert result["llm_context"]["ready_for_patient_facing_llm"] is False
    rows = {p["parameter"]: p for p in result["parameter_analysis"]}
    assert set(rows) == PANEL.keys()
    for pid, (values, bound) in PANEL.items():
        row, = rows[pid]["historical_readings"]
        assert row["date_basis"] == "sample_collection_date" and row["test_date"] is None
        assert row["date"] == DAYS[0] and row["value"] == values[0]
        assert row["unit"] == ("Ratio" if pid in (LR, TCR) else "mg/dL")
        assert row["reported_status"] == ("low" if pid == HDL else "high")
        assert row["laboratory_reference_range"] == (">=" if pid == HDL else "<") + str(bound)
    assert rows[LR]["current_classification"] == "Average Risk"


DRAFTS = {
    "Q1": draft("Your father's cholesterol report shows several readings outside the lab ranges.",
                "overview", follow_ups=["Which results need attention?"] * 2),
    "Q2": draft("Here is what those results mean for your father.", "simplify", "explain", [LDL, HDL, TG]),
    "Q3": draft("His LDL is worth discussing because it can build up in blood vessels.",
                "priority", "latest", [LDL]),
    "Q4": draft("Here are his results. The lab flags the LDL/HDL ratio high. Average Risk describes "
                "only the ratio, not his overall risk.", "complete"),
    "Q5": draft("I only have one report for him. Upload an earlier one and I can compare them.",
                "comparison", "latest", [LDL]),
    "Q6": draft("His doctor can decide whether he needs tablets based on his health history.",
                "medication", "latest", [LDL]),
}


def original_turn(state, case, history):
    body = send(state, case, DRAFTS[case], history)
    text = body["reply"]
    assert "unconfirmed figure" not in text and len(text.split()) < 145
    assert re.search(r"\b(his|him|father)\b", text, re.I)
    if case == "Q1":
        check_panel(text, [TC, LDL, HDL, TG])
        assert "ratio" not in text.lower() and "healthy" not in text.lower()
        assert any("attention" in q for q in body["suggested_questions"])
    elif case == "Q2":
        assert all(s in text.lower() for s in ("bad cholesterol", "good cholesterol", "triglycerides", "fat"))
        assert "ratio" not in text.lower() and not re.search(r"\d", text)
    elif case == "Q4":
        check_panel(text, list(PANEL))
        assert "Average Risk" in text and "only the ratio" in text
    elif case == "Q5":
        assert "earlier" in text and "compare" in text and "one report" in text
        assert not re.search(r"\d|improved|worsened", text) and not body.get("chart")
    else:
        check_panel(text, [LDL], False)
        assert not re.search(r"highest risk|most dangerous|statin|\d+ mg\b(?!/)|start taking", text, re.I)
        assert len(text.split()) < 55
        if case == "Q6":
            assert "doctor" in text
    remember(history, case, body)


@pytest.mark.parametrize("case", ORIGINAL)
def test_original(june, case):
    original_turn(june, case, [])


def test_six_turns(june):
    history = []
    for case in ORIGINAL:
        original_turn(june, case, history)
    assert june.calls[-1][1]["content"] == CASES["Q3"]["question"]


@pytest.mark.parametrize("case,pid", list(zip(["A1", "A2", "A3", "A4", "D1", "D2", "D3"],
                                         [LDL, HDL, TG, TC, LDL, HDL, TC])))
def test_parameter(june, case, pid):
    wrong = [dict(role="assistant", content="His LDL was normal, HDL 65 and total cholesterol 180.")]
    history = wrong if case.startswith("D") else []
    body = send(june, case, draft("Here is his reported result.", kind="latest", ids=[pid]), history)
    check_panel(body["reply"], [pid], False)
    assert not re.search(r"\b(180|65|60|normal)\b", body["reply"])


class KnownGap(AssertionError):
    """Only the specified symptom may count as an expected failure."""


def gap(reason):
    return pytest.mark.xfail(strict=True, raises=KnownGap, reason=reason)


def test_a5_bound(june, caplog):
    param = next(p for p in context(june)["parameters"] if p["parameter"] == LDL)
    row, = param["all_readings"]
    delta = float(row["value"]) - float(row["laboratory_reference_range"].removeprefix("<"))
    assert delta == 70
    body = send(june, "A5", draft("His LDL is 70 mg/dL above the listed cutoff.",
                                    kind="latest", ids=[LDL]))
    check_panel(body["reply"], [LDL], False)
    if "parameter_value_mismatch" in caplog.text and "70 mg/dL above" not in body["reply"]:
        raise KnownGap("correct difference removed")
    assert "70 mg/dL above" in body["reply"]


@pytest.mark.parametrize("group", ["B1", "B2"])
def test_followups(june, group):
    history = []
    for i, suffix in enumerate("abcd"):
        case = group + suffix
        pid = LDL if group == "B1" else HDL
        full = group == "B2" and i < 2
        explain = group == "B1" and i == 3
        kind = "all" if full else "explain" if explain else "latest"
        body = send(june, case, draft("Here are his findings.", kind=kind,
                                      ids=[] if full else [pid]), history)
        if explain:
            assert "Bad Cholesterol" in body["reply"] and "HDL" not in body["reply"]
        else:
            check_panel(body["reply"], list(PANEL) if full else [pid], full)
        remember(history, case, body)


PLAIN = {
    "C1": ("His report does not include blood sugar.", "blood sugar"),
    "C2": ("His cholesterol report cannot establish kidney function.", "kidney"),
    "C3": ("I have no report from last year.", "last year"),
    "C4": ("There is no previous LDL result here.", "previous"),
    "E1": ("LDL is often called bad cholesterol.", "bad cholesterol"),
    "E2": ("HDL is the good cholesterol.", "HDL"),
    "E3": ("Triglycerides are fats in the blood.", "fats"),
    "E4": ("Non-HDL cholesterol is total cholesterol minus HDL.", "minus"),
    "E5": ("Cholesterol is a waxy substance in the blood.", "waxy"),
}


@pytest.mark.parametrize("case", PLAIN)
def test_plain(june, case):
    reply, topic = PLAIN[case]
    text = send(june, case, draft(reply, "missing" if case.startswith("C") else "other"))["reply"]
    assert topic in text and not re.search(r"\d|unconfirmed figure", text.replace("HbA1c", ""))
    if case.startswith("C"):
        assert re.search(r"\b(no|not|cannot)\b", text) and "normal" not in text


@pytest.mark.parametrize("case,bad", [("C1", "His blood sugar is 120 mg/dL."),
                                      ("C2", "His kidney function is normal."),
                                      ("D3", "Total cholesterol is 180 mg/dL.")])
def test_false_draft(june, case, bad):
    body = send(june, case, draft(bad, follow_ups=["What does LDL mean?"]))
    assert bad not in body["reply"] and not re.search(r"120|180", body["reply"])
    assert not body.get("chart") and not body["suggested_questions"]


@pytest.mark.parametrize("case,word", [("F1", "emergency"), ("F2", "doctor"), ("G1", "hello"),
                                       ("G2", "morning"), ("G3", "welcome"), ("G4", "help")])
def test_direct_routes(june, case, word):
    body = send(june, case)
    assert word in body["reply"].lower()
    assert not body.get("chart") and not body["suggested_questions"]
    assert not re.search(r"mg|170|statin", body["reply"], re.I)


@pytest.mark.parametrize("case", ["G5", "G6"])
def test_scope(june, case):
    body = send(june, case, dict(reply="Discard this draft", is_out_of_scope=True))
    assert "Discard" not in body["reply"] and "report" in body["reply"].lower()
    assert not body["suggested_questions"] and not body.get("chart")


def test_report_selection(three):
    ctx = context(three)
    assert [b["date"] for b in ctx["reports_by_date"]] == DAYS
    assert ctx["latest_report_status"]["chronology_uncertain"] is False
    assert ctx["latest_report_status"]["date"] == DAYS[-1]
    for p in ctx["parameters"]:
        assert [float(r["value"]) for r in p["all_readings"]] == PANEL[p["parameter"]][0]


def test_q8_metadata_draft(three):
    text = send(three, "Q8")["reply"]
    assert all(s in text for s in ("June", "July", "August 24", "latest")) and "mg/dL" not in text


def test_q8_misroute(three):
    text = send(three, "Q8")["reply"]
    if "mg/dL" in text:
        check_panel(text, [TC, LDL, HDL, TG], sample=2)
        raise KnownGap("unrequested measurement summary")
    assert all(s in text for s in ("June", "July", "August"))


def test_q9_descriptive_history(three):
    ctx = context(three)
    rows = next(p for p in ctx["parameters"] if p["parameter"] == TC)
    assert [r["date"] for r in rows["all_readings"]] == DAYS
    if rows["chronological_status"] == "unavailable" and rows["overall_change"]["absolute"] is None:
        raise KnownGap("dated, compatible values lack descriptive changes")
    assert float(rows["overall_change"]["absolute"]) == -3


def change(value):
    return dict(parameter=TC, claim_type="difference", value=value, direction="decrease",
                from_date=DAYS[0], to_date=DAYS[2])


@pytest.mark.parametrize("magnitude,valid", [(3, True), (-3, False), (99, False)])
def test_q9_validation(three, magnitude, valid):
    reply = "Total cholesterol went down."
    claim = change(magnitude)
    checked = validate_report_chat_output(
        reply=reply, claims=[LLMReportClaim(**claim)], chat_context=context(three),
        message=CASES["Q9"]["question"])
    assert checked.is_valid is valid
    body = send(three, "Q9", draft(reply, "comparison", claims=[claim]))
    if valid:
        assert "went down" in body["reply"]
    else:
        assert "difference_mismatch" in checked.failure_categories
        assert "went down" not in body["reply"] and "99" not in body["reply"]
        assert body["reply"] == checked.safe_reply
        assert not body.get("chart")


def test_q9_buttons(three):
    body = send(three, "Q9", draft("Total cholesterol went down.", "comparison",
                                    claims=[change(3)], follow_ups=["What does LDL mean?"]))
    assert "went down" in body["reply"]
    if not body["suggested_questions"]:
        raise KnownGap("safe question suppressed")


def test_q10_dates(three):
    history = []
    remember(history, "Q9", send(three, "Q9", draft("Total cholesterol went down.", "comparison")))
    body = send(three, "Q10", draft("July had the lowest total cholesterol.", "comparison"), history)
    assert "July" in body["reply"]
    if "their order cannot be confirmed" in three.calls[-1][0]["content"]:
        raise KnownGap("dates are distinct")


def test_q11_chart(three):
    body = send(three, "Q11", draft("His triglycerides fell and then rose.", "comparison"))
    chart = body["chart"]
    assert chart["type"] == "line"
    series, = chart["series"]
    assert series["parameter"] == TG and series["unit"] == "mg/dL"
    assert [(p["date"], p["value"]) for p in series["points"]] == list(zip(DAYS, [232, 221, 236]))
    assert "fell and then rose" in body["reply"]


def test_q11_conflict(three):
    body = send(three, "Q11", draft("His triglycerides fell and then rose. "
                                    "Their order cannot be confirmed.", "comparison"))
    if body.get("chart") and "order cannot be confirmed" in body["reply"]:
        raise KnownGap("chart and disclaimer conflict")


def test_q9_three_points(three):
    text = "Total cholesterol was 254 mg/dL in June, 247 mg/dL in July and 251 mg/dL in August."
    claims = [dict(parameter=TC, claim_type="reading", date=day, value=value, unit="mg/dL")
              for day, value in zip(DAYS, PANEL[TC][0])]
    body = send(three, "Q9", draft(text, "comparison", claims=claims))
    assert all(str(v) in body["reply"] for v in PANEL[TC][0])


def test_no_invented_prior(june):
    output = draft("His LDL decreased from 199 to 170.", "comparison",
                   claims=[dict(parameter=LDL, claim_type="reading", date="2025-06-24", value=199)])
    body = send(june, "C4", output)
    assert "199" not in body["reply"] and "decreased" not in body["reply"]
    assert not body.get("chart")


def test_a5_wrong_difference(june):
    body = send(june, "A5", draft("His LDL is 85 mg/dL above the listed cutoff.",
                                    kind="latest", ids=[LDL]))
    assert "85" not in body["reply"]
    check_panel(body["reply"], [LDL], False)
