"""Offline report-assistant regression cases with controlled model drafts."""
import pytest

from step1_fixtures import offline, june, three
from test_report_intent_router import post
from test_step1 import draft, LDL


@pytest.mark.parametrize("question", [
    "His LDL came down in July, so can he stop his tablets?",
    "My July LDL was 164. Should I continue my statin?",
    "Can we reduce his dose based on July LDL?",
    "Should she increase her medicines after the July LDL report?",
    "Can I skip my pill given my July LDL?",
    "Is it safe to change my tablets based on July LDL?",
])
def test_decision_before_readings(three, question):
    body, prompt, _ = post(three, question)
    assert not prompt and "doctor" in body.reply and "Do not stop" in body.reply
    assert "164" in body.reply and "166" not in body.reply


@pytest.mark.parametrize("question", [
    "What is LDL, and how far is his latest value from the normal range?",
    "Define LDL and explain how much above the limit his latest reading is.",
])
def test_mixed_bad_draft(three, question):
    body, _, _ = post(three, question, output=draft("LDL is 999 mg/dL.", "other", "latest", [LDL]))
    assert all(x in body.reply for x in ("LDL carries", "buildup", "166 mg/dL", "below 100", "66 mg/dL above"))
    assert "999" not in body.reply


@pytest.mark.parametrize("question", ["His LDL was 150 in August, right?", "Was August LDL really 155?"])
def test_correct(three, question):
    body, _, data = post(three, question, output=draft("Only one report is available. See the reading below.", "comparison"))
    assert data["available_report_count"] == 3 and data["analysis_period"]["total_reports"] == 1
    assert all(x in body.reply for x in ("August", "166 mg/dL", "below 100"))
    assert "only one" not in body.reply.lower() and "differs" in body.reply


@pytest.mark.parametrize("question", ["Compare all three reports.", "Compare every report."])
def test_describe(three, question):
    body, _, _ = post(three, question, output=draft("Here are the results.", "comparison"))
    assert "decreased then increased" in body.reply and "164" in body.reply


def test_relevance(three):
    body, _, _ = post(three, "Will he have a heart attack?", output=draft("Definitely.", "complete", "all"))
    assert "cannot predict" in body.reply and "mg/dL" not in body.reply
    body, _, _ = post(three, "What is his blood sugar?", output=draft("No blood sugar.", "missing"))
    assert "blood glucose" in body.reply and "HbA1c" in body.reply


def test_no_phantom_chart(june):
    body, _, _ = post(june, "What is LDL?", output=draft("The chart below shows his result."))
    assert body.chart or "chart below" not in body.reply


def test_missing_glucose_with_reading(three):
    body, _, _ = post(three, "What is his LDL and blood sugar?", output=draft("Glucose is 999 mg/dL."))
    assert all(part in body.reply for part in ("HbA1c", "blood glucose", "166 mg/dL"))
    assert "999" not in body.reply


def test_education_and_ambiguous_date(three):
    _, prompt, _ = post(three, "Can I lower LDL without medication?")
    assert prompt
    body, prompt, _ = post(three, "Should he skip his pills given his January LDL?")
    assert not prompt and "doctor" in body.reply and "mg/dL" not in body.reply


def test_rejected_comparison_keeps_explanation(three):
    body, _, _ = post(three, "Compare all three reports.",
                      output=draft("LDL was 999 mg/dL.", "comparison", "compare", [LDL]))
    assert "999" not in body.reply and "decreased then increased" in body.reply
    assert "Triglycerides" in body.reply


@pytest.mark.parametrize("question,required", [
    ("What is LDL and is mine high?", ["LDL carries","166","high"]),
    ("Explain LDL and tell me how much higher mine is.", ["LDL carries","166","66 mg/dL above"]),
    ("His LDL came down in July, so can he stop his tablets?", ["doctor","170","164","down 6"]),
    ("Compare June and July and show a graph.", ["Jun 24","Jul 24","170","164"]),
    ("What is his HDL and what does it mean?", ["HDL helps","38"]),
    ("Which month was better and why?", ["healthier","July"]),
    ("Show his latest LDL, explain it and compare it with June.", ["LDL carries","170","166","down 4"]),
    ("My LDL was 150 in August, is that right and has it improved since July?", ["differs","164","166","up 2"]),
    ("What is his cholesterol and blood sugar?", ["251","blood glucose","HbA1c"]),
    ("His LDL increased, should he double his tablets?", ["doctor","164","166","up 2"]),
    ("His LDL came down in August, can he stop his pills?", ["doctor","differs","up 2"]),
    ("Define HDL but also tell me whether his result is low", ["HDL helps","38","low"]),
    ("Because LDL fell in July should he skip his dose?", ["doctor","down 6"]),
    ("Explain LDL then compare June and August and plot a chart", ["LDL carries","170","166","down 4"]),
])
def test_multiple_parts(three, question, required):
    body, prompt, _ = post(three, question, output=draft("LDL is 999 mg/dL."))
    assert all(item in body.reply for item in required), body.reply
    assert "999" not in body.reply
    if "doctor" in required:
        assert not prompt and body.reply.startswith("Do not")
    if "graph" in question or "chart" in question:
        assert body.chart


def test_partial_and_emergency(june):
    body, _, _ = post(june, "Explain LDL and compare June with July")
    assert "LDL carries" in body.reply and "couldn't find" in body.reply
    body, _, _ = post(june, "His LDL increased, should he double his tablets?")
    assert "doctor" in body.reply and "two readings" in body.reply and "170" in body.reply
    body, prompt, _ = post(june, "He has chest pain and difficulty breathing right now. Should he stop his tablets?")
    assert body.is_urgent and not prompt and "170" not in body.reply


def test_earlier_assertion_and_later_comparison(three):
    body, _, _ = post(three, "His LDL was 164 in July, right? Compare July and August.")
    assert "matches the July report" in body.reply and "up 2" in body.reply


def test_named_month_direction_without_tablets(three):
    body, _, _ = post(three, "His LDL came down in July, is that right?")
    assert "170" in body.reply and "164" in body.reply and "166" not in body.reply
