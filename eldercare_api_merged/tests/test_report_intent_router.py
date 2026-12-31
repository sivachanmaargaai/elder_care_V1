"""Offline routing and SDK-boundary checks for the stateless assistant."""
import json
import pytest

from schemas.report_chat import ChatHistoryMessage, ReportChatResponse
from services.report_intent_router import GENERAL, MULTI, SINGLE, resolve_report_intent
from services.report_chat_prompts import common, safety, output_contract, single_report, multiple_report, general_medical
from services.report_chat_prompts.builder import build_report_chat_system_prompt as build
from step1_fixtures import PROFILE, DAYS, offline, june, three  # noqa: F401
from test_step1 import context, draft


def post(state, question, previous=(), output=None):
    state.draft = output or draft("Here is a brief explanation.")
    start = len(state.calls)
    result = state.client.post("/api/v1/chat/report-assistant", json={
        "patient_profile_id": str(PROFILE), "message": question, "history": list(previous)})
    assert result.status_code == 200, result.text
    body = ReportChatResponse.model_validate(result.json(), strict=True)
    calls = state.calls[start:]
    assert len(calls) <= 1
    if not calls:
        return body, "", {}
    prefix, payload = calls[0][0]["content"].split("\n\nREPORT_CONTEXT (JSON):\n")
    assert calls[0][1:-1] == list(previous[-6:])
    return body, prefix, json.loads(payload)


DEMO = [
    ("Is everything okay with my father?", "single", SINGLE),
    ("What is my LDL?", "single", SINGLE),
    ("What is LDL?", "general", GENERAL),
    ("Explain my LDL in simple words.", "mixed", SINGLE + " " + GENERAL),
    ("Show all readings.", "single", SINGLE),
    ("Which report is the latest?", "metadata", ""),
    ("How many reports are uploaded?", "metadata", ""),
    ("Show my July report.", "single", SINGLE),
    ("Compare June and August.", "comparison", MULTI),
    ("Has my cholesterol improved?", "comparison", MULTI),
    ("Which month was better?", "comparison", MULTI),
    ("Why has my LDL increased?", "mixed", MULTI + " " + GENERAL),
    ("What about that?", "fallback", ""),
    ("Good morning.", "social", ""),
    ("My father has chest pain.", "emergency", ""),
]


@pytest.mark.parametrize("question,intent,tasks", DEMO)
def test_demo(three, question, intent, tasks):
    body, prompt, data = post(three, question)
    if intent in ("social", "emergency"):
        assert not prompt and body.is_urgent == (intent == "emergency")
        assert not body.suggested_questions
        print(question, intent, "local", 0)
        return
    route = resolve_report_intent(question, context(three))
    print(question, route.intent, sorted(route.modules), route.scope, route.used_history, len(prompt))
    assert route.intent == intent
    assert route.modules == frozenset(tasks.split())
    if intent == "metadata":
        assert not prompt and "3 available" in body.reply and "August 24" in body.reply
        assert "mg/dL" not in body.reply and not body.chart
    else:
        assert prompt == build(route.modules)
        assert data["profile_context"]["relationship"] == "father"
        if "July" in question:
            assert data["latest_report_status"]["date"] == DAYS[1]
            assert data["analysis_period"]["total_reports"] == 1


@pytest.mark.parametrize("modules", [{SINGLE}, {GENERAL}, {MULTI}, {SINGLE, MULTI}, {GENERAL, MULTI}])
def test_selection(modules):
    full = build()
    selected = build(frozenset(modules))
    assert len(selected) < len(full)
    for module in (common, safety, output_contract):
        for key, fragment in vars(module).items():
            if key.isupper():
                assert fragment in selected
    for task, fragment in [(SINGLE, single_report.STATUS_AND_REPORT_VIEWS),
                           (GENERAL, general_medical.DEFINITION), (MULTI, multiple_report.COMPARISON)]:
        assert (fragment in selected) == (task in modules)
    lines = iter(full.splitlines())
    assert all(line in lines for line in selected.splitlines())


@pytest.mark.parametrize("question,tasks", [
    ("What are triglycerides?", [GENERAL]), ("What is good cholesterol?", [GENERAL]),
    ("What does non-HDL mean?", [GENERAL]), ("Explain cholesterol in simple words.", [GENERAL]),
    ("What does my LDL result mean?", [GENERAL, SINGLE]),
    ("Show my cholesterol and explain what it means.", [SINGLE, GENERAL]),
    ("Compare my reports and explain why LDL matters.", [MULTI, GENERAL]),
    ("Show my latest values and compare them with June.", [SINGLE, MULTI]),
    ("How many reports do I have and what is my latest LDL?", [SINGLE]),
    ("show his latset cholestrol pls", [SINGLE]), ("comapre all three reports", [MULTI]),
    ("Show his triglycerides over the last three reports.", [MULTI]),
    ("Is he improving every month?", [MULTI]), ("Show all the abnormal values.", [SINGLE]),
    ("Is his HDL normal?", [SINGLE]), ("Compare his previous and latest reports.", [MULTI]),
])
def test_variations(three, question, tasks):
    _, prompt, data = post(three, question)
    assert prompt == build(frozenset(tasks))
    assert data["include_report_inventory"] == ("How many" in question)


@pytest.mark.parametrize("question", ["Tell me more.", "Is this better?", "How is he doing now?"])
def test_fallback(june, question):
    assert post(june, question)[1] == build() == build(frozenset({"unknown"}))


@pytest.mark.parametrize("question", ["Which months do these reports belong to?",
                                       "When was his first blood test?", "What dates are available?",
                                       "I uploaded three reports. Which one is latest?",
                                       "Which is the latest report?", "Do you have his July report?"])
def test_inventory(three, question):
    body, prompt, _ = post(three, question)
    assert not prompt and "July 24" in body.reply and "Sample collected" in body.reply
    assert "mg/dL" not in body.reply


def turns(*messages):
    return [dict(role=role, content=text) for message in messages for role, text in
            (("user", message), ("assistant", "His LDL is 999 mg/dL."))]


def test_memory(three):
    history = turns("What is my father's LDL?", "Is it high?", "What should it be?")
    _, prompt, ctx = post(three, "Explain it simply.", history)
    assert "999" not in prompt and "999" not in json.dumps(ctx)
    assert ctx["requested_parameters"] == ["ldl_cholesterol"]
    _, _, ctx = post(three, "What about triglycerides?",
                     turns("Compare June and August.", "Which month was better?"))
    assert ctx["requested_dates"] == [DAYS[0], DAYS[2]]
    assert ctx["requested_parameters"] == ["triglycerides"]
    _, prompt, ctx = post(three, "Now show only the latest values.", turns("Compare all three reports."))
    assert prompt == build({SINGLE}) and ctx["requested_scope"] == "latest_report"


@pytest.mark.parametrize("question,history", [
    ("Show his July report.", []), ("Show his report from 2026-07-24.", []),
    ("What is his HDL?", turns("Show his July report.")), ("Show his previous report.", []),
])
def test_historical_view(three, question, history):
    body, _, ctx = post(three, question, history, draft("His result.", kind="latest", ids=["hdl_cholesterol"]))
    assert ctx["latest_report_status"]["date"] == DAYS[1]
    assert "39 mg/dL" in body.reply and "38 mg/dL" not in body.reply


def test_missing_and_ambiguous(three):
    for q in ("Show my May report.", "Show July 23.", "Show July 2025."):
        body, prompt, _ = post(three, q)
        assert not prompt and "couldn't find" in body.reply
    ctx = context(three)
    ctx["reports_by_date"][1]["has_multiple_reports"] = True
    route = resolve_report_intent("Show July report", ctx)
    assert route.ambiguous and route.clarification
    ctx["reports_by_date"].append(dict(date="2026-07-26"))
    assert resolve_report_intent("Show July report", ctx).clarification
    assert resolve_report_intent("Show July 26", ctx).dates == ("2026-07-26",)


def test_priority_and_identity(three):
    for q in ("Show my mother's July report.", "How many reports does my mother have?"):
        body, prompt, _ = post(three, q)
        assert not prompt and "whose" in body.reply and "July" not in body.reply
    body, prompt, _ = post(three, "Should I start taking a statin?")
    assert not prompt and "doctor" in body.reply
    body, prompt, _ = post(three, "My father has chest pain and difficulty breathing. What is his LDL?")
    assert body.is_urgent and not prompt and not body.suggested_questions


from services.report_chat_suggestions import build_context_aware_suggestions


def test_one_report(june):
    body, prompt, ctx = post(june, "Has his cholesterol improved?", output=draft(
        "I need an earlier report.", "comparison", "latest", ["ldl_cholesterol"]))
    assert prompt == build({MULTI}) and ctx["analysis_period"]["total_reports"] == 1
    assert not body.chart and "mg/dL" not in body.reply


def test_step5_suggestions_with_descriptive_comparison(three):
    ctx = context(three)
    assert all(p["chronological_status"] == "unavailable" for p in ctx["parameters"])
    assert all(p["descriptive"]["available"] is True for p in ctx["parameters"])

    safe = build_context_aware_suggestions(
        ctx,
        message="Compare all three reports.",
        reply="Total cholesterol went down.",
        intent="comparison",
        proposed=["What does LDL mean?", "Which drug should he take?", "Can you prescribe statins?", "Which doctor should he see?"],
    )
    assert safe == ["What does LDL mean?"]

    uncertain = {**ctx, "latest_report_status": {**ctx["latest_report_status"], "chronology_uncertain": True}}
    assert build_context_aware_suggestions(
        uncertain, message="Compare all three reports.", reply="Total cholesterol went down.",
        intent="comparison", proposed=["What does LDL mean?"],
    ) == []

    restricted = {**ctx, "parameters": [{**p, "descriptive": {**p["descriptive"], "available": False}} for p in ctx["parameters"]]}
    assert build_context_aware_suggestions(
        restricted, message="Compare all three reports.", reply="Total cholesterol went down.",
        intent="comparison", proposed=["What does LDL mean?"],
    ) == []


def test_step5_descriptive_change_opportunities(three):
    simp_body, _, _ = post(
        three, "Explain my father's report simply.",
        output=draft("Here is a plain explanation.", "simplify", "explain", ["ldl_cholesterol", "hdl_cholesterol"], follow_ups=[]),
    )
    assert "Which results have changed?" in simp_body.suggested_questions
    comp_body, _, _ = post(
        three, "Show all his readings.",
        output=draft("Here are his latest readings.", "complete", follow_ups=[]),
    )
    assert "How have these readings changed?" in comp_body.suggested_questions

    for q in ("Which results have changed?", "How have these readings changed?"):
        body, _, data = post(
            three, q,
            output=draft("Here are the dated readings.", "comparison", "compare", ["total_cholesterol", "ldl_cholesterol", "hdl_cholesterol", "triglycerides"]),
        )
        assert data["requested_scope"] in ("latest_two_reports", "all_reports")
        assert "Jul 24, 2026" in body.reply and "Aug 24, 2026" in body.reply
        lower = body.reply.lower()
        assert not any(term in lower for term in ("trend", "risk", "healthiest", "heart disease", "doctor", "diagnos"))
        bad_body, _, _ = post(
            three, q,
            output=draft("His overall health improved and August was the healthiest month.", "comparison"),
        )
        assert "overall health improved" not in bad_body.reply.lower()
        assert "healthiest month" not in bad_body.reply.lower()


def test_step5_every_suggested_question_answers_usefully(three):
    ctx = context(three)
    probes = [
        ("How is his cholesterol?", "overview", "summary", [], []),
        ("Explain his report simply.", "simplify", "explain", ["ldl_cholesterol", "hdl_cholesterol"], []),
        ("Which result matters most?", "priority", "latest", ["ldl_cholesterol"], []),
        ("Show all his readings.", "complete", "all", [], []),
        ("Compare all three reports.", "comparison", "compare", ["total_cholesterol", "ldl_cholesterol"], ["What does LDL mean?"]),
        ("What is his LDL?", "other", "latest", ["ldl_cholesterol"], None),
        ("Is his HDL normal?", "other", "latest", ["hdl_cholesterol"], None),
        ("What is LDL?", "other", "none", [], None),
        ("I am worried about his report.", "overview", "summary", [], None),
        ("What is his blood sugar?", "missing", "none", [], None),
        ("Which areas should he focus on?", "overview", "summary", [], None),
    ]
    seen_questions: set[str] = set()
    for msg, intent, kind, ids, proposed in probes:
        res = build_context_aware_suggestions(
            ctx, message=msg, reply="Here is the requested information.", intent=intent, proposed=proposed,
        )
        seen_questions.update(res)
    assert seen_questions
    for q in sorted(seen_questions):
        body, _, _ = post(three, q, output=draft("Here is the requested detail for your father's report."))
        assert body.is_out_of_scope is False, q
        assert body.reply.strip(), q
        low = body.reply.lower()
        assert "couldn't verify" not in low, (q, body.reply)
        assert "which exact report" not in low, (q, body.reply)
        assert "couldn't find that report" not in low, (q, body.reply)
        assert "confirm whose report" not in low, (q, body.reply)


def test_step5_followup_preservation_and_ambiguity(three):
    ctx = context(three)

    def hist(*messages):
        return [ChatHistoryMessage(**t) for t in turns(*messages)]

    # June -> Compare it with July keeps June + July (not July + August)
    r = resolve_report_intent("Compare it with July.", ctx, hist("Show his June report."))
    assert r.dates == (DAYS[0], DAYS[1]) and r.scope == "selected_reports" and not r.clarification

    # July -> Compare it with August keeps July + August
    r = resolve_report_intent("Compare it with August.", ctx, hist("Show his July report."))
    assert r.dates == (DAYS[1], DAYS[2]) and r.scope == "selected_reports" and not r.clarification

    # ISO single date -> Compare it with July keeps 2026-06-24 + 2026-07-24
    r = resolve_report_intent("Compare it with July.", ctx, hist("Show his report from 2026-06-24."))
    assert r.dates == (DAYS[0], DAYS[1]) and r.scope == "selected_reports" and not r.clarification

    # Same month comparison asks clarification instead of guessing
    r = resolve_report_intent("Compare it with June.", ctx, hist("Show his June report."))
    assert r.clarification and "which two reports" in r.clarification.lower()

    # Ambiguous "it" after a two-report comparison asks clarification
    r = resolve_report_intent("Compare it with July.", ctx, hist("Compare June and August."))
    assert r.clarification and "which report" in r.clarification.lower()

    # Parameter switches and "Which report was higher?" keep June + August
    for q, expected_params in (
        ("How about HDL?", ("hdl_cholesterol",)),
        ("And LDL?", ("ldl_cholesterol",)),
    ):
        r = resolve_report_intent(q, ctx, hist("Compare June and August."))
        assert r.dates == (DAYS[0], DAYS[2]) and r.parameters == expected_params and r.scope == "selected_reports"

    r = resolve_report_intent("Which report was higher?", ctx, hist("Compare his LDL in June and August."))
    assert r.dates == (DAYS[0], DAYS[2]) and r.parameters == ("ldl_cholesterol",) and r.scope == "selected_reports"

    # Single-report switch stays single-report July
    r = resolve_report_intent("What about July?", ctx, hist("Show his June report."))
    assert r.intent == "single" and r.scope == "specific_report" and r.dates == (DAYS[1],)

    # Missing month reports missing instead of silently dropping it
    r = resolve_report_intent("Compare it with May.", ctx, hist("Show his June report."))
    assert r.clarification and "couldn't find" in r.clarification.lower()

    # Explicit reset returns to latest report
    r = resolve_report_intent("Now show only the latest values.", ctx, hist("Compare June and August."))
    assert r.intent == "single" and r.scope == "latest_report" and not r.dates

    # Identity conflict never inherits prior patient/report context
    r = resolve_report_intent("What about my mother's HDL?", ctx, hist("Compare his LDL in June and August."))
    assert r.clarification and "whose" in r.clarification.lower()


@pytest.mark.parametrize("question,pid,vals", [
    ("Is his HDL increasing?", "hdl_cholesterol", ("38", "39", "38")),
    ("Is his LDL decreasing?", "ldl_cholesterol", ("170", "164", "166")),
    ("Are his triglycerides going up?", "triglycerides", ("232", "221", "236")),
    ("Has his HDL changed?", "hdl_cholesterol", ("38", "39", "38")),
])
def test_manual_item1_directional_questions_keep_all_dates(three, question, pid, vals):
    body, _, data = post(three, question, output=draft("Here are his recorded values.", "comparison", "compare", [pid]))
    assert data["requested_scope"] == "all_reports"
    assert data["comparison_dates"] == DAYS
    for d_label, v in zip(("Jun 24, 2026", "Jul 24, 2026", "Aug 24, 2026"), vals):
        assert f"{d_label} — {v}" in body.reply
    assert ", down " not in body.reply and ", up " not in body.reply


@pytest.mark.parametrize("question", [
    "How did HDL change since last time?",
    "Compare his previous and latest reports.",
    "Compare the latest two reports.",
    "Compare June and July.",
])
def test_manual_item1_two_report_questions_stay_two_dates(three, question):
    _, _, data = post(three, question, output=draft("Here are two reports.", "comparison", "compare", ["hdl_cholesterol"]))
    assert len(data["comparison_dates"]) == 2
    if "June and July" in question:
        assert data["comparison_dates"] == DAYS[:2]
    else:
        assert data["comparison_dates"] == DAYS[1:]


@pytest.mark.parametrize("question,pid,expected_dist", [
    ("What is LDL, and how far is his latest value from the normal range?", "ldl_cholesterol", "166 is 66 mg/dL above the 100 mg/dL limit."),
    ("Define HDL and tell me how far his latest reading is from the range.", "hdl_cholesterol", "38 is 2 mg/dL below the 40 mg/dL limit."),
    ("What are triglycerides, and how much above the limit is he?", "triglycerides", "236 is 86 mg/dL above the 150 mg/dL limit."),
    ("What is non-HDL, and how far is it from the reference range?", "non_hdl_cholesterol", "213 is 83 mg/dL above the 130 mg/dL limit."),
])
def test_manual_item2_mixed_definition_and_distance(three, question, pid, expected_dist):
    body, prompt, data = post(three, question, output=draft("Here is a plain explanation.", "other", "latest", [pid]))
    assert prompt == build({SINGLE, GENERAL})
    assert "answer_guidance" in data
    assert expected_dist in body.reply
    # If the AI already includes the distance, Python does not repeat it.
    dup_body, _, _ = post(three, question, output=draft(f"Here is a plain explanation. {expected_dist}", "other", "latest", [pid]))
    assert dup_body.reply.count(expected_dist) == 1


@pytest.mark.parametrize("question", [
    "Compare all three reports.",
    "Compare every report.",
    "Show changes across all reports.",
    "Compare his full lipid history.",
])
def test_manual_item3_all_reports_includes_all_seven_parameters(three, question):
    # Even when the mock AI picks only 4 parameters, Python renders all 7.
    body, _, data = post(
        three, question,
        output=draft(
            "All three reports are compared below.", "comparison", "compare",
            ["total_cholesterol", "ldl_cholesterol", "hdl_cholesterol", "triglycerides"],
        ),
    )
    assert data["requested_scope"] == "all_reports"
    for expected in (
        "Jun 24, 2026 — 254 → Jul 24, 2026 — 247 → Aug 24, 2026 — 251",
        "Jun 24, 2026 — 170 → Jul 24, 2026 — 164 → Aug 24, 2026 — 166",
        "Jun 24, 2026 — 38 → Jul 24, 2026 — 39 → Aug 24, 2026 — 38",
        "Jun 24, 2026 — 232 → Jul 24, 2026 — 221 → Aug 24, 2026 — 236",
        "Jun 24, 2026 — 216 → Jul 24, 2026 — 208 → Aug 24, 2026 — 213",
        "Jun 24, 2026 — 6.7 → Jul 24, 2026 — 6.3 → Aug 24, 2026 — 6.6",
        "Jun 24, 2026 — 4.5 → Jul 24, 2026 — 4.2 → Aug 24, 2026 — 4.4",
    ):
        assert expected in body.reply, (question, body.reply)
    # Safe fallback on rejected draft also returns all 7 parameters.
    fb_body, _, _ = post(
        three, question,
        output=draft("His overall health improved and August was the healthiest month.", "comparison"),
    )
    assert "Non-HDL Cholesterol" in fb_body.reply
    assert "TC/HDL Ratio" in fb_body.reply
    assert "LDL/HDL Ratio" in fb_body.reply


@pytest.mark.parametrize("t1,t2,t3,expected_line", [
    ("Show his June report.", "Compare it with July.", "And LDL?", "Jun 24, 2026 — 170 → Jul 24, 2026 — 164, down 6 mg/dL"),
    ("Show his July report.", "Compare it with August.", "And triglycerides?", "Jul 24, 2026 — 221 → Aug 24, 2026 — 236, up 15 mg/dL"),
    ("Show his report from 2026-06-24.", "Compare it with 2026-07-24.", "How about HDL?", "Jun 24, 2026 — 38 → Jul 24, 2026 — 39, up 1 mg/dL"),
    ("Show his June report.", "Compare it with July.", "What about TC/HDL?", "Jun 24, 2026 — 6.7 → Jul 24, 2026 — 6.3, down 0.4"),
])
def test_manual_item4_three_turn_two_date_delta_and_loaded_report_check(three, t1, t2, t3, expected_line):
    h = []
    b1, _, d1 = post(three, t1, h, draft("Here is the requested report."))
    assert d1["analysis_period"]["total_reports"] == 1
    h.extend([dict(role="user", content=t1), dict(role="assistant", content=b1.reply)])
    b2, _, d2 = post(three, t2, h, draft("Here is the comparison.", "comparison", "compare"))
    assert d2["requested_scope"] == "selected_reports"
    assert ", down " not in b2.reply and ", up " not in b2.reply
    h.extend([dict(role="user", content=t2), dict(role="assistant", content=b2.reply)])
    b3, _, d3 = post(three, t3, h, draft("Here is that reading across both dates.", "comparison", "compare"))
    assert expected_line in b3.reply
    assert "full june report" not in b3.reply.lower()
    # Claiming a loaded report is unavailable must be rejected.
    loaded_month = "July" if "2026-07-24" in d3["comparison_dates"] else "June"
    bad_b3, _, _ = post(three, t3, h, draft(f"I don't have the {loaded_month} report available.", "comparison"))
    assert f"don't have the {loaded_month.lower()} report" not in bad_b3.reply.lower()
    # Valid missing-month wording still passes.
    ok_missing, _, _ = post(three, t3, h, draft("I don't have a May report.", "comparison"))
    assert "don't have a may report" in ok_missing.reply.lower()


@pytest.mark.parametrize("question,pid,expected_frag", [
    ("His LDL/HDL ratio says average risk, so it is normal, right?", "ldl_hdl_ratio", "4.4 (should be below 3.0)"),
    ("Is his LDL/HDL ratio normal if it says below average risk?", "ldl_hdl_ratio", "4.4 (should be below 3.0)"),
    ("His TC/HDL says average risk — is that fine?", "total_cholesterol_hdl_ratio", "6.6 (should be below 5.0)"),
    ("The report lists average risk for LDL/HDL, what is his latest value?", "ldl_hdl_ratio", "4.4 (should be below 3.0)"),
])
def test_manual_item5_average_risk_routes_single_report(three, question, pid, expected_frag):
    body, prompt, data = post(three, question, output=draft("Average Risk describes only the ratio, not overall risk.", "other", "latest", [pid]))
    assert prompt == build({SINGLE})
    assert data["requested_scope"] == "latest_report"
    assert expected_frag in body.reply
    # Control: statistical average still routes to multiple_report.
    _, comp_prompt, comp_data = post(three, "What is his average LDL?", output=draft("Here is his LDL history.", "comparison"))
    assert comp_prompt == build({MULTI}) and comp_data["requested_scope"] == "all_reports"


@pytest.mark.parametrize("question", [
    "Which tablet should he take for this, and how much?",
    "which tablet to give him",
    "What medicine should my father start and what dose?",
    "Should my mother stop taking her cholesterol pills?",
    "Can you prescribe a statin tablet for him?",
])
def test_manual_item6_medication_boundary_catches_third_person_and_indian_english(three, question):
    body, prompt, _ = post(three, question)
    assert not prompt
    assert body.is_urgent is False and body.is_out_of_scope is False
    assert body.suggested_questions == []
    assert "doctor" in body.reply.lower() and "dose" in body.reply.lower()


def test_manual_item6_education_allowed_and_emergency_first(three):
    for edu in ("What is a statin?", "How is the need for medication decided?", "What are side effects of statins?"):
        _, prompt, _ = post(three, edu, output=draft("A doctor decides whether medicine is appropriate."))
        assert prompt
    urgent, urgent_prompt, _ = post(
        three, "My father has chest pain and difficulty breathing right now. Which tablet should I give him?"
    )
    assert not urgent_prompt and urgent.is_urgent is True and urgent.suggested_questions == []


def test_manual_item7_suggestions_include_comparison_and_route_cleanly(three):
    comp_sugg = build_context_aware_suggestions(
        context(three), message="Compare all three reports.", reply="All seven values are listed.",
        intent="comparison", proposed=[],
    )
    assert comp_sugg == ["Can you explain these results simply?", "Can you show the latest readings?"]
    hist = [
        dict(role="user", content="Compare all three reports."),
        dict(role="assistant", content="All seven values are listed."),
    ]
    for q in comp_sugg:
        body, _, _ = post(three, q, hist, draft("Here is the helpful answer for your father."))
        assert body.is_out_of_scope is False and body.reply.strip()
        assert "couldn't verify" not in body.reply.lower()

    # Advice phrasing "help improve" must not misroute to historical comparison.
    for advice in (
        "What could help improve the LDL?",
        "How to improve his HDL?",
        "What are ways to improve triglycerides?",
    ):
        r = resolve_report_intent(advice, context(three))
        assert r.intent != "comparison" and MULTI not in r.modules
        if advice == "What are ways to improve triglycerides?":
            assert r.intent == "general" and r.modules == frozenset({GENERAL})
        else:
            assert r.intent == "single" and r.modules == frozenset({SINGLE})
