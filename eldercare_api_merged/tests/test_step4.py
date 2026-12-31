"""Offline API and variable-length history regression tests. No external client."""
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
import json
from random import Random
from time import perf_counter
from uuid import UUID

import pytest

from schemas.report_chat import LLMChartRequest
from services import hybrid_analysis
from services.report_chat_charts import build_report_chart
from services.report_comparison import boundary, describe, change, apply_scope
from services.report_intent_router import resolve_report_intent
from services.report_chat_validation import validate_report_chat_output
from step1_fixtures import DAYS, PANEL, PROFILE, history_loader, offline, june, three
from test_step1 import check_panel, context, draft, send, TC, LDL, TG, HDL, change as claim
from test_report_intent_router import post


def generate(n, seed=81):
    source = history_loader(1)(db=None, current_user_id=1, patient_profile_id=PROFILE)
    rng = Random(seed)
    template = source["reports"].pop()
    day = date(2026, 12, 20)
    for i in range(n):
        entry = deepcopy(template)
        entry.update(report_id=str(UUID(int=i+1)), file_name=f"generated-{i}.pdf")
        entry["_hybrid_source"]["extraction_id"] = str(UUID(int=10000+i))
        report = entry["report"]
        report.update(report_date=day.isoformat(), sample_collection_date=day.isoformat())
        report["patient_context"]["age_years"] = day.year - 1961 - ((day.month, day.day) < (6, 15))
        x = rng.randrange(21)
        values = dict(zip(PANEL, [254+x, 170+x, 38, 232, 216+x, round((254+x)/38, 1), round((170+x)/38, 1)]))
        for row in report["parameters"]:
            row["value_numeric"] = values[row["standard_test_name"]]
        source["reports"].append(entry)
        day -= timedelta(days=rng.randint(2, 23))
    rng.shuffle(source["reports"])
    source["total_reports"] = n
    return source


def install(monkeypatch, source):
    def fetch(db, *, current_user_id, patient_profile_id, start_date=None, end_date=None, **kwargs):
        assert patient_profile_id == PROFILE
        data = deepcopy(source)
        data["reports"] = [e for e in data["reports"]
                           if (start_date or date.min) <= date.fromisoformat(e["report"]["report_date"])
                           <= (end_date or date.max)]
        data["total_reports"] = len(data["reports"])
        return data
    monkeypatch.setattr(hybrid_analysis, "get_patient_report_history", fetch)


@pytest.mark.parametrize("n", [0, 1, 2, 3, 6, Random(55).randint(13, 36), 50, 100])
def test_scale(n, monkeypatch, offline):
    state = offline(1)
    source = generate(n)
    install(monkeypatch, source)
    expected = sorted((e["report"]["report_date"], next(r["value_numeric"]
                       for r in e["report"]["parameters"] if r["standard_test_name"] == LDL))
                      for e in source["reports"])
    start = perf_counter()
    if not n:
        response = state.client.post("/api/v1/chat/report-assistant", json={
            "patient_profile_id": str(PROFILE), "message": "How has my LDL changed over time?"})
        assert response.status_code == 404 and not state.calls
        print("SCALE", n, 0, 0, 0, round((perf_counter()-start)*1000), 0, 0)
        return
    body, prompt, data = post(state, "How has my LDL changed over time?", output=draft(
        "Here are the recorded results.", "comparison"))
    elapsed = perf_counter()-start
    chars = len(state.calls[0][0]["content"].split("REPORT_CONTEXT (JSON):\n")[1])
    ctx = context(state)
    assert ctx["analysis_period"]["total_reports"] == n and not ctx["clinical_analysis_allowed"]
    assert sum(len(p["all_readings"]) for p in ctx["parameters"]) == n*7
    assert len(ctx["comparison_dates"]) == n
    facts = next(p for p in data["parameters"] if p["parameter"] == LDL)["descriptive"]
    assert facts["observations"] == n and not data["clinical_analysis_allowed"]
    if n > 1:
        assert [(p.date, p.value) for p in body.chart.series[0].points] == expected
        assert Decimal(facts["overall"]["signed"]) == expected[-1][1]-expected[0][1]
        actual = next(p for p in ctx["parameters"] if p["parameter"] == LDL)["descriptive"]
        assert [Decimal(c["signed"]) for c in actual["consecutive"]] == [
            b[1]-a[1] for a,b in zip(expected, expected[1:])]
        assert float(facts["mean"]) == pytest.approx(sum(v for _,v in expected)/n, abs=.0051)
    else:
        assert not body.chart and not facts["available"]
    assert len(state.calls) == 1
    print("SCALE", n, ctx["analysis_period"]["total_reports"], facts["observations"], n*7,
          round(elapsed*1000), chars, len(state.calls))
    if n > 1:
        _, _, latest = post(state, "What is my latest LDL?")
        assert len(latest["parameters"]) == 1 and len(latest["parameters"][0]["all_readings"]) == 1
        assert expected[0][0] not in str(latest["parameters"])


def test_scenarios(three):
    for pid, (values, _) in PANEL.items():
        p = next(p for p in context(three)["parameters"] if p["parameter"] == pid)
        f = p["descriptive"]
        assert f["available"] and f["dates"] == DAYS
        for k, i in [("overall", 0), ("recent", 1)]:
            assert Decimal(f[k]["signed"]) == Decimal(str(values[-1]))-Decimal(str(values[i]))
        assert f["maximum_dates" if pid == HDL else "minimum_dates"] == [DAYS[1]]
        print("MATH", pid, f["overall"]["signed"], f["recent"]["signed"])
    for key, output in [
        ("Q9", draft("The readings moved in different directions.", "comparison", "compare", list(PANEL))),
        ("Q10", draft("July had the lowest values for six measurements and the highest HDL. These readings alone cannot establish overall health.", "comparison")),
        ("Q11", draft("His triglycerides fell and then rose.", "comparison", "compare", [TG])),
        ("Q9-bad", draft("Total cholesterol went down by 99 mg/dL.", "comparison", claims=[claim(99)])),
        ("Q11-bad", draft("Triglycerides continuously decreased.", "comparison"))]:
        body = send(three, key.split("-")[0], output)
        print("BODY", key, json.dumps(body, ensure_ascii=True))
        assert (output["reply"] in body["reply"]) == ("bad" not in key)


@pytest.mark.parametrize("amount", [70, 85])
def test_cutoff(june, amount):
    text = f"His LDL is {amount} mg/dL above the laboratory's 100 mg/dL cutoff."
    body = send(june, "A5", draft(text, kind="latest", ids=[LDL]))
    print("BODY", f"A5-{amount}", json.dumps(body, ensure_ascii=True))
    assert (text in body["reply"]) == (amount == 70)


def test_q4_latest_panel_one_report(june):
    body, _, _ = post(
        june,
        "Can you show me all his readings with their normal ranges?",
        output=draft("Here are his results. The lab flags the LDL/HDL ratio high.", "complete"),
    )
    check_panel(body.reply, list(PANEL), sample=0)


def test_q4_latest_panel_three_reports(three):
    body, _, _ = post(
        three,
        "Can you show me all his readings with their normal ranges?",
        output=draft("Here are his results. The lab flags the LDL/HDL ratio high.", "complete"),
    )
    check_panel(body.reply, list(PANEL), sample=2)
    comp_body, _, comp_data = post(
        three,
        "Compare all three reports.",
        output=draft("The readings moved across the three reports.", "comparison", "compare", list(PANEL)),
    )
    assert comp_data["requested_scope"] == "all_reports"
    assert "Jun 24, 2026" in comp_body.reply and "Aug 24, 2026" in comp_body.reply


@pytest.mark.parametrize("text,valid,expected_cat", [
    ("From June 24, 2026 to July 24, 2026, total cholesterol decreased by 7 mg/dL.", True, None),
    ("Total cholesterol decreased by 7 mg/dL from June 24, 2026 to July 24, 2026.", True, None),
    ("From June 24, 2026 to July 24, 2026, total cholesterol decreased by 9 mg/dL.", False, "difference_mismatch"),
    ("Triglycerides decreased from June 24, 2026 to July 24, 2026.", True, None),
    ("Triglycerides increased from June 24, 2026 to July 24, 2026.", False, "direction_mismatch"),
    ("Total cholesterol was 254 mg/dL on June 24, 2026.", True, None),
    ("Total cholesterol was 247 mg/dL on June 24, 2026.", False, "parameter_value_mismatch"),
    ("Total cholesterol decreased by 1.18%.", True, None),
    ("Total cholesterol decreased by 1.10%.", False, "percent_change_mismatch"),
    ("Triglycerides fell by 11 mg/dL and then rose by 15 mg/dL.", True, None),
    ("Triglycerides fell by 11 mg/dL and then rose by 10 mg/dL.", False, "difference_mismatch"),
    ("Triglycerides fell by 11 mg/dL and rose by 15 mg/dL.", False, "difference_mismatch"),
    ("Triglycerides rose by 11 mg/dL and then fell by 15 mg/dL.", False, "direction_mismatch"),
    ("Yes, his triglycerides have been continuously decreasing.", False, "direction_mismatch"),
    ("His triglycerides are steadily falling.", False, "direction_mismatch"),
    ("His triglycerides kept going down every report.", False, "direction_mismatch"),
    ("His triglycerides were consistently declining month after month.", False, "direction_mismatch"),
    ("His LDL has been decreasing in every report.", False, "direction_mismatch"),
    ("His triglycerides are increasing overall.", True, None),
    ("His HDL was below the range in every report.", True, None),
    ("Rising LDL can build up inside blood vessels.", True, None),
    ("He is concerned about rising LDL.", True, None),
    ("I am unable to confirm the order of these reports.", False, "contradictory_chronology"),
    ("It is not possible to confirm the order of the readings.", False, "contradictory_chronology"),
    ("I can't tell which report came first.", False, "contradictory_chronology"),
    ("Observation dates are ordered, though clinical trend analysis is unavailable.", True, None),
])
def test_validation_pairs(three, text, valid, expected_cat):
    checked = validate_report_chat_output(
        reply=text, claims=[], chat_context=context(three), message="Compare his three reports.",
    )
    assert checked.is_valid is valid, (text, checked.failure_categories)
    if expected_cat:
        assert expected_cat in checked.failure_categories


def test_and_then_unclear_intervals_rejected(monkeypatch, offline):
    state = offline(1)
    install(monkeypatch, generate(4))
    ctx = context(state)
    checked = validate_report_chat_output(
        reply="Triglycerides fell by 11 mg/dL and then rose by 15 mg/dL.",
        claims=[], chat_context=ctx, message="Compare his reports.",
    )
    assert not checked.is_valid and "difference_mismatch" in checked.failure_categories


@pytest.mark.parametrize("text,valid", [
    ("His LDL is 70 mg/dL higher than 100 mg/dL.", True),
    ("His LDL is 85 mg/dL higher than 100 mg/dL.", False),
    ("His LDL is 70 mg/dL higher than 120 mg/dL.", False),
])
def test_cutoff_without_trailing_word(june, text, valid):
    checked = validate_report_chat_output(
        reply=text, claims=[], chat_context=context(june), message="How much higher is his LDL?",
    )
    assert checked.is_valid is valid, (text, checked.failure_categories)


def test_chart_text_and_descriptive_guard_three(three):
    ctx3 = context(three)
    chart = build_report_chart(ctx3, message="Show a graph of his triglycerides.", reply="Here is the trend.")
    assert chart is not None and len(chart.series[0].points) == 3

    for bad in (
        "Only one report is available, so I can't compare.",
        "I only have one report available.",
        "There is no earlier report for him.",
        "Yes, his triglycerides have been continuously decreasing.",
    ):
        checked = validate_report_chat_output(
            reply=bad, claims=[], chat_context=ctx3, message="How did triglycerides change?", chart=chart,
        )
        assert not checked.is_valid, (bad, checked.failure_categories)

    ok = validate_report_chat_output(
        reply="Only one report shows this value.", claims=[], chat_context=ctx3,
        message="Which reports include this value?", chart=chart,
    )
    assert ok.is_valid, ok.failure_categories

    # Multi-point chart rejected by validation when descriptive comparison is unavailable outside multi-report scopes,
    # and suppressed by build_report_chart inside multi-report scopes
    blocked = deepcopy(ctx3)
    for p in blocked["parameters"]:
        p["descriptive"] = dict(p["descriptive"], available=False)
    blocked_check = validate_report_chat_output(
        reply="Here is the trend.", claims=[], chat_context=blocked,
        message="How did triglycerides change?", chart=chart,
    )
    assert not blocked_check.is_valid and "chart_text_mismatch" in blocked_check.failure_categories
    blocked_scoped = dict(blocked, requested_scope="all_reports")
    assert build_report_chart(
        blocked_scoped, message="Show a graph of his triglycerides.", reply="Here is the trend.",
        llm_chart_request=LLMChartRequest(kind="line", parameters=[TG]),
    ) is None


def test_chart_text_and_descriptive_guard_one(june):
    ctx1 = context(june)
    assert build_report_chart(ctx1, message="I only have one report available.", reply="I only have one report available.") is None
    one_ok = validate_report_chat_output(
        reply="I only have one report available.", claims=[], chat_context=ctx1,
        message="Has his cholesterol improved?", chart=None,
    )
    assert one_ok.is_valid, one_ok.failure_categories
    # Single-report explicit graph still allows range_indicator with verified reference
    single_chart = build_report_chart(
        ctx1, message="Show a graph of his LDL.", reply="Here is the LDL reference comparison.",
    )
    assert single_chart is not None and single_chart.type == "range_indicator"


def test_q8_simulated_overview_draft(three):
    body = send(
        three, "Q8",
        output=None,
    )
    assert not three.calls
    assert all(s in body["reply"] for s in ("June", "July", "August 24", "latest"))
    assert "mg/dL" not in body["reply"] and not body.get("chart")
    # Also simulate passing an overview draft through post(): metadata route still intercepts without model call
    three.draft = draft("June, July and August 2026. August 24 is latest.", "overview")
    res = three.client.post("/api/v1/chat/report-assistant", json={
        "patient_profile_id": str(PROFILE),
        "message": "I have uploaded three blood reports of my father. Can you tell me which months they belong to and which is the latest one?",
        "history": [],
    })
    assert res.status_code == 200 and not three.calls
    text = res.json()["reply"]
    assert all(s in text for s in ("June", "July", "August 24", "latest"))
    assert "mg/dL" not in text


def test_q11_rejected_reply_safe_fallback(three):
    is_synth = context(three)["is_synthetic"]
    for bad in (
        "His triglycerides fell and then rose. Their order cannot be confirmed.",
        "Yes, his triglycerides have been continuously decreasing.",
    ):
        body = send(three, "Q11", draft(bad, "comparison"))
        assert body.get("chart") is None
        assert body["suggested_questions"] == []
        assert "order cannot be confirmed" not in body["reply"]
        assert "continuously decreasing" not in body["reply"]
        assert "Jun 24, 2026 — 232 → Jul 24, 2026 — 221 → Aug 24, 2026 — 236" in body["reply"]
        assert ("synthetic software-test" in body["reply"].lower()) is is_synth
