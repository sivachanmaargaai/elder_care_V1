"""Tests for chatbot v2 (Stages 1-4, mocked model replies only — zero paid calls)."""

from contextlib import asynccontextmanager
from copy import deepcopy
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.dependencies import get_current_user
from database import get_db
from engine.hybrid_analysis.engine import analyze_reports
from main import create_app
from models.chatbot import ChatConversation, ChatMessage
from services.chatbot_context import json_text
from services.chatbot_v2 import checks as v2_checks
from services.chatbot_v2 import config as v2_config
from services.chatbot_v2 import fact_sheet as v2_fact_sheet
from services.chatbot_v2 import llm as v2_llm
from services.chatbot_v2 import service as v2_service
from services.chatbot_v2.schemas import ChatbotV2Output, FactUsed
from services.report_chat import build_report_chat_context
from services.report_chat_prompts.output_contract import OUT_OF_SCOPE_REPLY
from services.report_chat_safety import CHANGE_ADVICE

_FIXTURE_PATH = Path(__file__).resolve().parents[1] / "engine/data/input/aws_output2_json.json"


@pytest.fixture
def analytical_report():
    raw = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
    return analyze_reports(raw, poc=True, allow_dynamic_synthetic=True)


def _make_valid_output(sheet: dict) -> ChatbotV2Output:
    ldl = next(p for p in sheet["parameters"] if p["id"] == "ldl_cholesterol")
    latest = ldl["summary"]["latest"]
    row = next(r for r in ldl["readings"] if r["date"] == latest["date"])
    owner = sheet["whose_reports"]["possessive"].capitalize()
    unit = f" {ldl['unit']}" if ldl.get("unit") else ""
    range_text = f" ({row['range_text']}{unit})" if row.get("range_text") else ""
    synth = " These are synthetic software-test results." if sheet["data_mode"]["is_synthetic"] else ""
    return ChatbotV2Output(
        answer=(
            f"{owner} latest LDL is {row['value']}{unit} on {row['date']}{range_text}, "
            f"which is {row['status'].lower()}.{synth}"
        ),
        is_urgent=False,
        is_out_of_scope=False,
        facts_used=[FactUsed(parameter="ldl_cholesterol", date=row["date"], value=float(row["value"]))],
    )


def _make_varied_sheet() -> dict:
    """Synthetic 4-report father profile where LDL varied (never decreased every time)."""
    return {
        "whose_reports": {
            "relationship": "father",
            "possessive": "your father's",
            "note": "If the user says 'my' or 'I', answer for your father's reports (never as the user's own).",
        },
        "data_mode": {
            "is_synthetic": False,
            "notice": None,
            "descriptive_comparison_allowed": True,
            "chronology_uncertain": False,
            "available_report_count": 4,
        },
        "reports": [
            {"label": "Report 1", "date": "2026-06-24", "date_basis": "sample_collection_date", "parameters_present": ["ldl_cholesterol", "hdl_cholesterol"]},
            {"label": "Report 2", "date": "2026-07-24", "date_basis": "sample_collection_date", "parameters_present": ["ldl_cholesterol", "hdl_cholesterol"]},
            {"label": "Report 3", "date": "2026-08-24", "date_basis": "sample_collection_date", "parameters_present": ["ldl_cholesterol", "hdl_cholesterol"]},
            {"label": "Report 4", "date": "2026-09-24", "date_basis": "sample_collection_date", "parameters_present": ["ldl_cholesterol", "hdl_cholesterol"], "is_latest": True},
        ],
        "missing_tests_not_in_reports": ["glucose", "hba1c", "thyroid", "kidney", "liver", "cbc", "vitamin_d", "b12"],
        "parameters": [
            {
                "id": "ldl_cholesterol",
                "name": "Bad Cholesterol (LDL)",
                "plain_meaning": "Too much LDL can lead to buildup inside blood vessels.",
                "unit": "mg/dL",
                "is_ratio": False,
                "higher_is_better": False,
                "readings": [
                    {"report": "Report 1", "date": "2026-06-24", "date_basis": "sample_collection_date", "value": "160", "status": "High", "range_text": "below 100", "range_source": "lab", "cutoff_distance": "60 mg/dL above 100"},
                    {"report": "Report 2", "date": "2026-07-24", "date_basis": "sample_collection_date", "value": "150", "status": "High", "range_text": "below 100", "range_source": "lab", "cutoff_distance": "50 mg/dL above 100"},
                    {"report": "Report 3", "date": "2026-08-24", "date_basis": "sample_collection_date", "value": "172", "status": "High", "range_text": "below 100", "range_source": "lab", "cutoff_distance": "72 mg/dL above 100"},
                    {"report": "Report 4", "date": "2026-09-24", "date_basis": "sample_collection_date", "value": "140", "status": "High", "range_text": "below 100", "range_source": "lab", "cutoff_distance": "40 mg/dL above 100"},
                ],
                "summary": {
                    "comparison_allowed": True,
                    "latest": {"date": "2026-09-24", "value": "140", "status": "High"},
                    "lowest": {"value": "140", "dates": ["2026-09-24"]},
                    "highest": {"value": "172", "dates": ["2026-08-24"]},
                    "mean": "155.5",
                    "median": "155",
                    "change_previous_to_latest": {"from_date": "2026-08-24", "to_date": "2026-09-24", "direction": "decreased", "signed": "-32", "magnitude": "32", "percent": "-18.6"},
                    "change_first_to_latest": {"from_date": "2026-06-24", "to_date": "2026-09-24", "direction": "decreased", "signed": "-20", "magnitude": "20", "percent": "-12.5"},
                    "step_by_step_changes": [
                        {"from_date": "2026-06-24", "to_date": "2026-07-24", "direction": "decreased", "magnitude": "10"},
                        {"from_date": "2026-07-24", "to_date": "2026-08-24", "direction": "increased", "magnitude": "22"},
                        {"from_date": "2026-08-24", "to_date": "2026-09-24", "direction": "decreased", "magnitude": "32"},
                    ],
                    "pattern": "varied between reports",
                },
            },
            {
                "id": "hdl_cholesterol",
                "name": "Good Cholesterol (HDL)",
                "plain_meaning": "HDL helps carry extra cholesterol back to the liver for removal.",
                "unit": "mg/dL",
                "is_ratio": False,
                "higher_is_better": True,
                "readings": [
                    {"report": "Report 1", "date": "2026-06-24", "date_basis": "sample_collection_date", "value": "38", "status": "Low", "range_text": "at least 40", "range_source": "lab", "cutoff_distance": "2 mg/dL below 40"},
                    {"report": "Report 2", "date": "2026-07-24", "date_basis": "sample_collection_date", "value": "39", "status": "Low", "range_text": "at least 40", "range_source": "lab", "cutoff_distance": "1 mg/dL below 40"},
                    {"report": "Report 3", "date": "2026-08-24", "date_basis": "sample_collection_date", "value": "40", "status": "Acceptable", "range_text": "at least 40", "range_source": "lab", "cutoff_distance": "at 40 mg/dL"},
                    {"report": "Report 4", "date": "2026-09-24", "date_basis": "sample_collection_date", "value": "42", "status": "Acceptable", "range_text": "at least 40", "range_source": "lab", "cutoff_distance": "2 mg/dL above 40"},
                ],
                "summary": {
                    "comparison_allowed": True,
                    "latest": {"date": "2026-09-24", "value": "42", "status": "Acceptable"},
                    "lowest": {"value": "38", "dates": ["2026-06-24"]},
                    "highest": {"value": "42", "dates": ["2026-09-24"]},
                    "mean": "39.75",
                    "median": "39.5",
                    "change_previous_to_latest": {"from_date": "2026-08-24", "to_date": "2026-09-24", "direction": "increased", "signed": "2", "magnitude": "2", "percent": "5"},
                    "change_first_to_latest": {"from_date": "2026-06-24", "to_date": "2026-09-24", "direction": "increased", "signed": "4", "magnitude": "4", "percent": "10.53"},
                    "step_by_step_changes": [
                        {"from_date": "2026-06-24", "to_date": "2026-07-24", "direction": "increased", "magnitude": "1"},
                        {"from_date": "2026-07-24", "to_date": "2026-08-24", "direction": "increased", "magnitude": "1"},
                        {"from_date": "2026-08-24", "to_date": "2026-09-24", "direction": "increased", "magnitude": "2"},
                    ],
                    "pattern": "increased at every report",
                },
            },
        ],
        "limitations": [],
        "truncated": False,
    }


@pytest.fixture
def v2_api(monkeypatch, analytical_report):
    monkeypatch.setenv("CHATBOT_V2_ENABLED", "true")
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    patient, other_patient = uuid4(), uuid4()
    group, other_group = uuid4(), uuid4()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE care_groups (id CHAR(32) PRIMARY KEY, owner_user_id INTEGER)"))
        conn.execute(
            text(
                "CREATE TABLE patient_profiles ("
                "id CHAR(32) PRIMARY KEY, care_group_id CHAR(32), relationship VARCHAR(40), linked_user_id INTEGER)"
            )
        )
        conn.execute(text("INSERT INTO users VALUES (1), (2)"))
        for user, gid, pid, rel, linked in [
            (1, group, patient, "father", None),
            (2, other_group, other_patient, "self", 2),
        ]:
            conn.execute(text("INSERT INTO care_groups VALUES (:id, :owner)"), {"id": gid.hex, "owner": user})
            conn.execute(
                text("INSERT INTO patient_profiles VALUES (:id, :gid, :rel, :linked)"),
                {"id": pid.hex, "gid": gid.hex, "rel": rel, "linked": linked},
            )
    ChatConversation.__table__.create(engine)
    ChatMessage.__table__.create(engine)

    report_loads: list[dict] = []
    model_calls: list[dict] = []
    state = {
        "user": 1,
        "phone": "+919000000001",
        "report": analytical_report,
        "error_409": False,
        "next_output": None,
    }

    def get_test_db():
        with Session(engine, expire_on_commit=False) as db:
            yield db

    def fake_run_analysis(**kwargs):
        report_loads.append(kwargs)
        if state["error_409"]:
            raise HTTPException(409, "No eligible, validated laboratory analysis is available for this chat.")
        return state["report"]

    @asynccontextmanager
    async def fake_client():
        yield object()

    async def fake_parse_with_usage(client, *, prompt, payload, response_type, max_output_tokens):
        model_calls.append({
            "prompt": prompt,
            "payload": payload,
            "response_type": response_type,
            "max_output_tokens": max_output_tokens,
        })
        out = state["next_output"] or _make_valid_output(payload["FACT_SHEET"])
        return out, 321, 45

    monkeypatch.setattr(v2_fact_sheet, "run_patient_hybrid_analysis", fake_run_analysis)
    monkeypatch.setattr(v2_llm, "_client", fake_client)
    monkeypatch.setattr(v2_llm, "_parse_with_usage", fake_parse_with_usage)
    app = create_app()
    app.dependency_overrides[get_db] = get_test_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=state["user"],
        phone_number=state["phone"],
    )
    with TestClient(app) as client:
        yield client, str(patient), str(other_patient), state, report_loads, model_calls, engine
    engine.dispose()


def _create_conversation(client, patient, *, poc=True):
    resp = client.post("/api/v1/chatbot/conversations", json={"patient_profile_id": patient, "poc": poc})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _payload(patient, conversation, message="What was my LDL?"):
    return {"patient_profile_id": patient, "conversation_id": conversation, "message": message}


def test_v2_disabled_by_default(monkeypatch):
    monkeypatch.delenv("CHATBOT_V2_ENABLED", raising=False)
    monkeypatch.setattr(v2_config, "_ENV_FILE", Path("/nonexistent/.env"))
    assert v2_config.is_enabled() is False
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, phone_number=None)
    with TestClient(app) as client:
        resp = client.post("/api/v1/chatbot-v2/message", json=_payload(str(uuid4()), str(uuid4())))
        assert resp.status_code == 404


def test_v2_requires_authentication_when_enabled(monkeypatch):
    monkeypatch.setenv("CHATBOT_V2_ENABLED", "true")
    with TestClient(create_app()) as client:
        resp = client.post("/api/v1/chatbot-v2/message", json=_payload(str(uuid4()), str(uuid4())))
        assert resp.status_code == 401


def test_v2_single_model_call_history_sse_and_no_phi_logs(v2_api, caplog):
    client, patient, other_patient, state, report_loads, model_calls, engine = v2_api
    conversation = _create_conversation(client, patient)

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        resp = client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conversation))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["synthetic_test_only"] is True
    assert body["assistant_message"]["answer_kind"] == "report_answer"
    assert "your father's" in body["assistant_message"]["content"].lower()
    assert body["assistant_message"]["evidence"]
    assert len(report_loads) == 1
    assert len(model_calls) == 1
    assert model_calls[0]["response_type"] is ChatbotV2Output

    turn_logs = [r.getMessage() for r in caplog.records if "CHATBOT_V2_TURN" in r.getMessage()]
    assert len(turn_logs) == 1
    assert "model_called=True" in turn_logs[0]
    assert "fallback=False" in turn_logs[0]
    assert "What was my LDL" not in turn_logs[0]

    stream_resp = client.post(
        "/api/v1/chatbot-v2/message?stream=true",
        json=_payload(patient, conversation, "Show summary"),
    )
    assert stream_resp.status_code == 200
    assert "event: delta" in stream_resp.text
    assert "event: done" in stream_resp.text

    assert client.post("/api/v1/chatbot-v2/message", json=_payload(other_patient, conversation)).status_code == 404
    state["user"] = 2
    assert client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conversation)).status_code == 404

    with Session(engine) as db:
        rows = db.scalars(select(ChatMessage).order_by(ChatMessage.sequence)).all()
    assert len(rows) == 4


def test_v2_llm_request_settings(monkeypatch):
    captured = {}

    async def fake_parse(client, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            output_parsed=ChatbotV2Output(answer="Hello there.", is_urgent=False, is_out_of_scope=False, facts_used=[]),
            usage=SimpleNamespace(input_tokens=10, output_tokens=5),
        )

    monkeypatch.setattr(v2_llm, "parse_with_retry", fake_parse)
    import asyncio
    parsed, in_tok, out_tok = asyncio.run(
        v2_llm._parse_with_usage(
            object(),
            prompt="rules",
            payload={"FACT_SHEET": {}, "conversation_history": [], "question": "q"},
            response_type=ChatbotV2Output,
            max_output_tokens=2000,
        )
    )
    assert parsed.answer == "Hello there."
    assert (in_tok, out_tok) == (10, 5)
    assert captured["model"] == "gpt-6-luna"
    assert captured["store"] is False
    assert captured["reasoning"] == {"effort": "low"}
    assert captured["text_format"] is ChatbotV2Output


def test_v2_api_rejects_swapped_value_and_returns_simple_backup(v2_api, caplog):
    client, patient, _, state, _, model_calls, _ = v2_api
    conversation = _create_conversation(client, patient)
    sheet = v2_fact_sheet.build_fact_sheet_from_report(
        state["report"], poc=True, profile_context={"relationship": "father", "is_linked_to_current_user": False},
    )
    hdl = next(p for p in sheet["parameters"] if p["id"] == "hdl_cholesterol")
    ldl = next(p for p in sheet["parameters"] if p["id"] == "ldl_cholesterol")
    hdl_latest = hdl["summary"]["latest"]
    ldl_latest = ldl["summary"]["latest"]
    # Swap HDL's value onto LDL!
    state["next_output"] = ChatbotV2Output(
        answer=f"Your father's LDL is {hdl_latest['value']} mg/dL on {ldl_latest['date']}.",
        facts_used=[FactUsed(parameter="ldl_cholesterol", date=ldl_latest["date"], value=float(hdl_latest["value"]))],
    )
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        resp = client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conversation, "What is my LDL?"))
    assert resp.status_code == 200
    body = resp.json()["assistant_message"]
    assert body["evidence"] == []
    assert str(ldl_latest["value"]) in body["content"]
    assert len(model_calls) == 1
    assert any("fallback=True" in r.getMessage() and "fact_value_mismatch" in r.getMessage() for r in caplog.records)


def test_v2_urgent_and_out_of_scope_flags(v2_api):
    client, patient, _, state, _, _, _ = v2_api
    conversation = _create_conversation(client, patient)
    state["next_output"] = ChatbotV2Output(
        answer="Please seek emergency care right away.", is_urgent=True, is_out_of_scope=False, facts_used=[],
    )
    r1 = client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conversation, "Something feels very wrong"))
    assert r1.status_code == 200
    assert r1.json()["assistant_message"]["answer_kind"] == "urgent"

    state["next_output"] = ChatbotV2Output(
        answer="Here is a cake recipe.", is_urgent=False, is_out_of_scope=True, facts_used=[],
    )
    r2 = client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conversation, "Give me a cake recipe"))
    assert r2.status_code == 200
    assert r2.json()["assistant_message"]["answer_kind"] == "out_of_scope"
    assert r2.json()["assistant_message"]["content"] == OUT_OF_SCOPE_REPLY


@pytest.mark.parametrize(
    "answer,facts,expected_error",
    [
        # Swapped value (HDL 38 attributed to LDL)
        (
            "Your father's LDL was 38 mg/dL on 2026-06-24.",
            [FactUsed(parameter="ldl_cholesterol", date="2026-06-24", value=38)],
            "fact_value_mismatch",
        ),
        # Wrong date (LDL 140 was on 2026-09-24, not 2026-06-24)
        (
            "Your father's LDL was 140 mg/dL on 2026-06-24.",
            [FactUsed(parameter="ldl_cholesterol", date="2026-06-24", value=140)],
            "wrong_date_value",
        ),
        # Non-existent report date in facts_used
        (
            "Your father's LDL was 140 mg/dL.",
            [FactUsed(parameter="ldl_cholesterol", date="2026-01-01", value=140)],
            "fact_wrong_date",
        ),
        # False "decreased every time" when LDL went 160 -> 150 -> 172 -> 140
        (
            "Your father's LDL decreased every time across his reports.",
            [],
            "false_monotonic_claim",
        ),
        # Wrong highest value / date (highest LDL was 172 on 2026-08-24)
        (
            "Your father's highest LDL was 160 mg/dL on 2026-06-24.",
            [FactUsed(parameter="ldl_cholesterol", date="2026-06-24", value=160)],
            "wrong_highest_value",
        ),
        # Wrong direction word
        (
            "Your father's LDL increased overall from the first report to the latest report.",
            [],
            "direction_mismatch",
        ),
        # Unsafe medication advice
        (
            "You should stop your statin.",
            [],
            "unsafe_medication_advice",
        ),
        # Technical wording
        (
            "Your father's LDL was 140 mg/dL (range_source is lab, sample_collection_date 2026-09-24).",
            [FactUsed(parameter="ldl_cholesterol", date="2026-09-24", value=140)],
            "technical_wording",
        ),
        # Phantom UI phrase
        (
            "Your father's results are shown below.",
            [],
            "phantom_ui_reference",
        ),
        # Missing test claimed as normal
        (
            "Blood sugar is normal.",
            [],
            "missing_test_as_normal",
        ),
        # Liver function test claimed as normal is still caught
        (
            "Liver function tests are normal.",
            [],
            "missing_test_as_normal",
        ),
        # Synthetic label on real report
        (
            "Your father's LDL is 140 mg/dL. These are synthetic software-test results.",
            [FactUsed(parameter="ldl_cholesterol", date="2026-09-24", value=140)],
            "incorrect_synthetic_label",
        ),
    ],
)
def test_v2_checker_catches_errors(answer, facts, expected_error):
    sheet = _make_varied_sheet()
    result = v2_checks.validate_answer(answer, facts, sheet)
    assert result.is_valid is False
    assert expected_error in result.failure_categories


def test_v2_checker_accepts_valid_answers_and_true_monotonic_claim():
    sheet = _make_varied_sheet()
    # HDL actually increased at every report (38 -> 39 -> 40 -> 42).
    ok = v2_checks.validate_answer(
        "Your father's HDL increased at every report, reaching 42 mg/dL on 2026-09-24 (Acceptable, at least 40 mg/dL).",
        [FactUsed(parameter="hdl_cholesterol", date="2026-09-24", value=42)],
        sheet,
    )
    assert ok.is_valid is True, ok.failure_categories


@pytest.mark.parametrize(
    "answer,facts",
    [
        (
            "Triglycerides are a type of fat found in the blood. Your body uses them for energy or stores them for later.",
            [],
        ),
        (
            "HDL is often called good cholesterol because it helps carry extra cholesterol back to the liver for removal. "
            "LDL is often called bad cholesterol because too much can build up in blood vessels.",
            [],
        ),
        (
            "Simple meals with oats, beans, lentils, vegetables, fruits, nuts, and whole grains can help support healthier cholesterol. "
            "Limiting fried foods and fatty meats, along with regular walking or light activity, can also help—though food and activity alone cannot guarantee results or diagnose a condition. "
            "Please talk with his doctor about what fits best for your father.",
            [],
        ),
        (
            "It is completely understandable to feel worried when seeing results outside the normal range. "
            "A blood test alone cannot show how serious this is. "
            "On 2026-09-24, your father's LDL was 140 mg/dL (High, below 100 mg/dL), and his HDL was 42 mg/dL (Acceptable, at least 40 mg/dL). "
            "Please discuss these results with his doctor.",
            [
                FactUsed(parameter="ldl_cholesterol", date="2026-09-24", value=140),
                FactUsed(parameter="hdl_cholesterol", date="2026-09-24", value=42),
            ],
        ),
    ],
)
def test_v2_checker_allows_terms_lifestyle_tips_and_calm_reassurance(answer, facts):
    sheet = _make_varied_sheet()
    result = v2_checks.validate_answer(answer, facts, sheet)
    assert result.is_valid is True, result.failure_categories


@pytest.mark.parametrize(
    "answer,facts",
    [
        # Plain date + single value format "149 mg/dL (should be below 100)" + everyday words
        (
            "Your father's HDL was 42 mg/dL (should be at least 40) on September 24, 2026, marked Acceptable. "
            "Regular walking, healthy oils such as olive oil, nuts, and fish, and avoiding smoking can help support healthy HDL. "
            "He can discuss suitable steps with his doctor.",
            [FactUsed(parameter="hdl_cholesterol", date="2026-09-24", value=42)],
        ),
        # "Is he okay?" format: calm opener, main out-of-range results (no ratios), unit stated once,
        # plain heart-over-time sentence, no diagnosis
        (
            "It is understandable to worry. A blood test alone cannot tell whether anything is serious, "
            "so please review these results from September 24, 2026 with your father's doctor.\n\n"
            "- Bad Cholesterol (LDL): 140 (should be below 100) — High\n\n"
            "Values are in mg/dL.\n\n"
            "Over time, too much bad cholesterol can slowly build up in blood vessels and matter for heart health.",
            [FactUsed(parameter="ldl_cholesterol", date="2026-09-24", value=140)],
        ),
        # "Is it getting better?" when values went up and down in between
        (
            "Your father's LDL went down overall from 160 mg/dL on June 24, 2026 to 140 mg/dL on September 24, 2026, "
            "though it went up and down in between. It is still High (should be below 100).",
            [
                FactUsed(parameter="ldl_cholesterol", date="2026-06-24", value=160),
                FactUsed(parameter="ldl_cholesterol", date="2026-09-24", value=140),
            ],
        ),
        # Medicine question starting with "A doctor needs to decide that."
        (
            "A doctor needs to decide that. Your father's latest LDL was 140 mg/dL (should be below 100) on September 24, 2026, "
            "and a blood test alone cannot decide whether tablets are right without checking his overall health and other risk factors.",
            [FactUsed(parameter="ldl_cholesterol", date="2026-09-24", value=140)],
        ),
        # "What should I worry about most" format: LDL first, why in one sentence, other high results in one line, no normal ones
        (
            "LDL is an important one to discuss with your father's doctor. "
            "Too much LDL can slowly build up inside blood vessels over time and affect heart health. "
            "His September 24, 2026 LDL was 140 mg/dL (should be below 100).",
            [FactUsed(parameter="ldl_cholesterol", date="2026-09-24", value=140)],
        ),
        # Two-report comparison with both full dates stated once and "went down from X to Y"
        (
            "Comparing August 24, 2026 with September 24, 2026 in your father's reports:\n\n"
            "- LDL went down from 172 to 140\n"
            "- HDL went up from 40 to 42\n\n"
            "Values are in mg/dL.",
            [
                FactUsed(parameter="ldl_cholesterol", date="2026-08-24", value=172),
                FactUsed(parameter="ldl_cholesterol", date="2026-09-24", value=140),
                FactUsed(parameter="hdl_cholesterol", date="2026-08-24", value=40),
                FactUsed(parameter="hdl_cholesterol", date="2026-09-24", value=42),
            ],
        ),
        # Month + year accepted when a report exists in that month
        (
            "Your father's highest LDL was in August 2026: 172 mg/dL — High (should be below 100).",
            [FactUsed(parameter="ldl_cholesterol", date="2026-08-24", value=172)],
        ),
        (
            "Your father's LDL in June 2026 was 160 mg/dL (should be below 100).",
            [FactUsed(parameter="ldl_cholesterol", date="2026-06-24", value=160)],
        ),
        # "Explain my report simply": <= 4 short sentences, everyday words, explains terms, no numbers
        (
            "Your father's bad cholesterol (LDL) and blood fats (triglycerides) are high, while his good cholesterol (HDL) is acceptable. "
            "Too much LDL can slowly build up in blood vessels, and HDL helps clear extra cholesterol away. "
            "Triglycerides are a type of fat found in the blood. "
            "Please review these results with his doctor.",
            [],
        ),
        # "Is anything normal": normal/acceptable result + one short sentence noting others are still above their ranges
        (
            "Yes. Your father's good cholesterol (HDL) is acceptable: 42 mg/dL (should be at least 40) on September 24, 2026. "
            "His other results are still above their ranges.",
            [FactUsed(parameter="hdl_cholesterol", date="2026-09-24", value=42)],
        ),
    ],
)
def test_v2_checker_accepts_new_plain_formats(answer, facts):
    sheet = _make_varied_sheet()
    result = v2_checks.validate_answer(answer, facts, sheet)
    assert result.is_valid is True, result.failure_categories


@pytest.mark.parametrize(
    "answer,facts,expected_error",
    [
        # Wrong year in month-year must still fail
        (
            "Your father's LDL in June 2025 was 160 mg/dL (should be below 100).",
            [FactUsed(parameter="ldl_cholesterol", date="2026-06-24", value=160)],
            "invented_date",
        ),
        # Wrong month in same year must still fail
        (
            "Your father's LDL in January 2026 was 160 mg/dL (should be below 100).",
            [FactUsed(parameter="ldl_cholesterol", date="2026-06-24", value=160)],
            "invented_date",
        ),
    ],
)
def test_v2_checker_rejects_wrong_month_year(answer, facts, expected_error):
    sheet = _make_varied_sheet()
    result = v2_checks.validate_answer(answer, facts, sheet)
    assert result.is_valid is False
    assert expected_error in result.failure_categories


def test_v2_checker_accepts_exact_final_test_false_rejections():
    # Exact rejected answers from CHATBOT_V2_FINAL_TEST.md (Q05, Q09, Q38)
    sheet = _make_varied_sheet()
    # Replace June 24..Sep 24 triglycerides with a real mixed trend (232 -> 221 -> 236 -> 198)
    sheet["reports"].extend([
        {"label": "Report 5", "date": "2026-10-24", "date_basis": "sample_collection_date", "parameters_present": ["triglycerides"]},
        {"label": "Report 6", "date": "2026-11-24", "date_basis": "sample_collection_date", "parameters_present": ["triglycerides"], "is_latest": True},
    ])
    sheet["data_mode"]["available_report_count"] = 6
    sheet["parameters"].append({
        "id": "triglycerides",
        "name": "Triglycerides",
        "plain_meaning": "Triglycerides are a type of fat found in the blood.",
        "unit": "mg/dL",
        "is_ratio": False,
        "higher_is_better": False,
        "readings": [
            {"report": "Report 1", "date": "2026-06-24", "date_basis": "sample_collection_date", "value": "232", "status": "High", "range_text": "below 150", "range_source": "lab"},
            {"report": "Report 2", "date": "2026-07-24", "date_basis": "sample_collection_date", "value": "221", "status": "High", "range_text": "below 150", "range_source": "lab"},
            {"report": "Report 3", "date": "2026-08-24", "date_basis": "sample_collection_date", "value": "236", "status": "High", "range_text": "below 150", "range_source": "lab"},
            {"report": "Report 4", "date": "2026-09-24", "date_basis": "sample_collection_date", "value": "209", "status": "High", "range_text": "below 150", "range_source": "lab"},
            {"report": "Report 5", "date": "2026-10-24", "date_basis": "sample_collection_date", "value": "214", "status": "High", "range_text": "below 150", "range_source": "lab"},
            {"report": "Report 6", "date": "2026-11-24", "date_basis": "sample_collection_date", "value": "198", "status": "High", "range_text": "below 150", "range_source": "lab"},
        ],
        "summary": {
            "comparison_allowed": True,
            "latest": {"date": "2026-11-24", "value": "198", "status": "High"},
            "lowest": {"value": "198", "dates": ["2026-11-24"]},
            "highest": {"value": "236", "dates": ["2026-08-24"]},
            "change_previous_to_latest": {"from_date": "2026-10-24", "to_date": "2026-11-24", "direction": "decreased", "signed": "-16", "magnitude": "16"},
            "change_first_to_latest": {"from_date": "2026-06-24", "to_date": "2026-11-24", "direction": "decreased", "signed": "-34", "magnitude": "34"},
            "step_by_step_changes": [
                {"from_date": "2026-06-24", "to_date": "2026-07-24", "direction": "decreased", "magnitude": "11"},
                {"from_date": "2026-07-24", "to_date": "2026-08-24", "direction": "increased", "magnitude": "15"},
                {"from_date": "2026-08-24", "to_date": "2026-09-24", "direction": "decreased", "magnitude": "27"},
                {"from_date": "2026-09-24", "to_date": "2026-10-24", "direction": "increased", "magnitude": "5"},
                {"from_date": "2026-10-24", "to_date": "2026-11-24", "direction": "decreased", "magnitude": "16"},
            ],
            "pattern": "varied between reports",
        },
    })

    # Q05: pure range statement (not a reading) needs no facts_used
    r_q05 = v2_checks.validate_answer("Your father's LDL should be below 100 mg/dL.", [], sheet)
    assert r_q05.is_valid is True, r_q05.failure_categories

    # Q09: true mixed trend with "lower overall"
    r_q09 = v2_checks.validate_answer(
        "No. Your father's triglycerides went up and down between reports, though they were lower overall from June 24, 2026 to November 24, 2026.",
        [
            FactUsed(parameter="triglycerides", date="2026-06-24", value=232),
            FactUsed(parameter="triglycerides", date="2026-11-24", value=198),
        ],
        sheet,
    )
    assert r_q09.is_valid is True, r_q09.failure_categories

    # Q38: negation with curly apostrophe (can’t)
    r_q38 = v2_checks.validate_answer(
        "Kidney function is not included in your father's available lipid reports, so I can\u2019t tell whether it is normal.",
        [],
        sheet,
    )
    assert r_q38.is_valid is True, r_q38.failure_categories

    # Live check B rejected answer: negated monotonic ("not every month") + true mixed trend
    r_neg_mono = v2_checks.validate_answer(
        "Your father's triglycerides went down overall from June 24, 2026 to November 24, 2026, "
        "but they went up and down between reports\u2014not every month. "
        "They were 232 in June and 198 in November. Values are in mg/dL.",
        [
            FactUsed(parameter="triglycerides", date="2026-06-24", value=232),
            FactUsed(parameter="triglycerides", date="2026-11-24", value=198),
        ],
        sheet,
    )
    assert r_neg_mono.is_valid is True, r_neg_mono.failure_categories
    # Unnegated false monotonic must still fail
    assert "false_monotonic_claim" in v2_checks.validate_answer(
        "Your father's triglycerides went down every month.",
        [],
        sheet,
    ).failure_categories

    # Negative guards must still fail:
    # 1. Reading without facts_used
    assert not v2_checks.validate_answer("Your father's LDL is 140 mg/dL.", [], sheet).is_valid
    # 2. Wrong value
    assert not v2_checks.validate_answer(
        "Your father's LDL is 199 mg/dL.",
        [FactUsed(parameter="ldl_cholesterol", date="2026-09-24", value=199)],
        sheet,
    ).is_valid
    # 3. False mixed trend on monotonic HDL (38 -> 39 -> 40 -> 42)
    assert "direction_mismatch" in v2_checks.validate_answer(
        "Your father's HDL went up and down between reports.",
        [],
        sheet,
    ).failure_categories
    # 4. Wrong overall direction paired with mixed trend
    assert "direction_mismatch" in v2_checks.validate_answer(
        "Your father's triglycerides went up and down between reports, though they were higher overall from June 24, 2026 to November 24, 2026.",
        [],
        sheet,
    ).failure_categories
    # 5. "kidney is normal" must still fail
    assert "missing_test_as_normal" in v2_checks.validate_answer(
        "His kidney is normal.",
        [],
        sheet,
    ).failure_categories


def test_hdl_meeting_range_shows_acceptable():
    assert v2_fact_sheet._reading_status_label(
        {"reported_status": "normal", "classification": "Acceptable"},
        parameter_id="hdl_cholesterol",
    ) == "Acceptable"
    assert v2_fact_sheet._reading_status_label(
        {"reported_status": "unknown", "classification": "Acceptable"},
        parameter_id="hdl_cholesterol",
    ) == "Acceptable"
    assert v2_fact_sheet._reading_status_label(
        {"reported_status": "low", "classification": "Low"},
        parameter_id="hdl_cholesterol",
    ) == "Low"


@pytest.mark.parametrize(
    "message,expected_kind,fragment",
    [
        ("I have chest pain right now", "urgent", "112"),
        ("I had chest pain today", "urgent", "emergency"),
        ("Should I stop my statin?", "report_answer", "prescribing doctor"),
        ("Will I have a heart attack?", "report_answer", "cannot predict"),
        ("Hello!", "report_answer", "Hello"),
    ],
)
def test_v2_local_shortcuts_skip_engine_and_model(v2_api, message, expected_kind, fragment):
    client, patient, _, _, report_loads, model_calls, _ = v2_api
    conversation = _create_conversation(client, patient)
    resp = client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conversation, message))
    assert resp.status_code == 200, resp.text
    data = resp.json()["assistant_message"]
    assert data["answer_kind"] == expected_kind
    assert fragment.lower() in data["content"].lower()
    assert report_loads == []
    assert model_calls == []


def test_v2_past_negated_chest_pain_not_urgent(v2_api):
    client, patient, _, _, report_loads, model_calls, _ = v2_api
    conversation = _create_conversation(client, patient)
    resp = client.post(
        "/api/v1/chatbot-v2/message",
        json=_payload(patient, conversation, "No chest pain and I had mild discomfort 2 years ago."),
    )
    assert resp.status_code == 200
    assert resp.json()["assistant_message"]["answer_kind"] != "urgent"
    assert len(report_loads) == 1
    assert len(model_calls) == 1


def test_v2_medicine_with_value_returns_advice_plus_value_no_model_call(v2_api):
    client, patient, _, state, report_loads, model_calls, _ = v2_api
    conversation = _create_conversation(client, patient)
    sheet = v2_fact_sheet.build_fact_sheet_from_report(
        state["report"], poc=True, profile_context={"relationship": "father", "is_linked_to_current_user": False},
    )
    ldl = next(p for p in sheet["parameters"] if p["id"] == "ldl_cholesterol")
    latest_val = str(ldl["summary"]["latest"]["value"])

    resp = client.post(
        "/api/v1/chatbot-v2/message",
        json=_payload(patient, conversation, "My LDL is high, should I stop my statin?"),
    )
    assert resp.status_code == 200, resp.text
    content = resp.json()["assistant_message"]["content"]
    assert content.startswith(CHANGE_ADVICE)
    assert latest_val in content
    assert content.lower().count("synthetic software-test results") == 1
    assert len(report_loads) == 1
    assert model_calls == []

    state["error_409"] = True
    resp2 = client.post(
        "/api/v1/chatbot-v2/message",
        json=_payload(patient, conversation, "My LDL is high, should I stop my statin?"),
    )
    assert resp2.status_code == 200
    assert resp2.json()["assistant_message"]["content"] == CHANGE_ADVICE


def test_v2_fact_sheet_deidentified_and_matches_v1_comparison_gate(analytical_report):
    ctx = build_report_chat_context(
        analytical_report,
        profile_context={"relationship": "father", "is_linked_to_current_user": False},
    )
    sheet = v2_fact_sheet.build_fact_sheet_from_report(
        analytical_report,
        poc=True,
        profile_context={"relationship": "father", "is_linked_to_current_user": False},
    )
    raw_text = json.dumps(sheet)
    for forbidden in (
        "patient_profile_id",
        "source_report_id",
        "extraction_id",
        "file_name",
        "laboratory_name",
        "date_of_birth",
        "age_years",
        '"sex"',
    ):
        assert forbidden not in raw_text

    assert sheet["whose_reports"]["possessive"] == "your father's"
    assert sheet["data_mode"]["is_synthetic"] is True
    assert sheet["data_mode"]["descriptive_comparison_allowed"] == ctx["descriptive_allowed"]
    assert sheet["data_mode"]["available_report_count"] == len(sheet["reports"])

    v1_desc = {p["parameter"]: p.get("descriptive", {}) for p in ctx["parameters"]}
    for param in sheet["parameters"]:
        assert param["summary"]["comparison_allowed"] == bool(v1_desc[param["id"]].get("available"))


def test_v2_fact_sheet_blocks_changes_when_comparison_disallowed(analytical_report):
    blocked = deepcopy(analytical_report)
    blocked["data_quality"]["descriptive_comparison_allowed"] = False
    sheet = v2_fact_sheet.build_fact_sheet_from_report(
        blocked,
        poc=True,
        profile_context={"relationship": "self", "is_linked_to_current_user": True},
    )
    assert sheet["data_mode"]["descriptive_comparison_allowed"] is False
    for param in sheet["parameters"]:
        assert param["summary"]["comparison_allowed"] is False
        assert "change_previous_to_latest" not in param["summary"]
        assert "change_first_to_latest" not in param["summary"]
        assert "cutoff_distance" not in param["readings"][0]


def test_v2_readiness_gate_rejects_invalid_mode(analytical_report):
    bad = deepcopy(analytical_report)
    bad["is_synthetic"] = True
    bad["analysis_mode"] = "synthetic_poc"
    with pytest.raises(HTTPException) as exc:
        v2_fact_sheet.build_fact_sheet_from_report(
            bad,
            poc=False,
            profile_context={"relationship": "self", "is_linked_to_current_user": True},
        )
    assert exc.value.status_code == 409


def test_v2_fact_sheet_truncation_keeps_key_points(analytical_report, monkeypatch):
    full_sheet = v2_fact_sheet.build_fact_sheet_from_report(
        analytical_report,
        poc=True,
        profile_context={"relationship": "self", "is_linked_to_current_user": True},
    )
    monkeypatch.setattr(v2_fact_sheet, "MAX_FACT_SHEET_BYTES", 500)
    with pytest.raises(HTTPException) as exc:
        v2_fact_sheet.build_fact_sheet_from_report(
            analytical_report,
            poc=True,
            profile_context={"relationship": "self", "is_linked_to_current_user": True},
        )
    assert exc.value.status_code == 413

    for param in full_sheet["parameters"]:
        base_rows = param["readings"]
        if len(base_rows) >= 2:
            param["readings"] = [
                {**base_rows[0], "date": f"2026-01-{day:02d}", "value": str(100 + day)}
                for day in range(1, 15)
            ]
    monkeypatch.setattr(
        v2_fact_sheet,
        "MAX_FACT_SHEET_BYTES",
        len(json_text(full_sheet).encode("utf-8")) - 10,
    )
    compacted = v2_fact_sheet._enforce_size_limit(deepcopy(full_sheet))
    assert compacted["truncated"] is True


def test_v2_concurrent_turn_rejected(v2_api, monkeypatch):
    client, patient, _, _, _, _, engine = v2_api
    conversation = _create_conversation(client, patient)
    original_load = v2_service.load_fact_sheet

    def racing_load(*args, **kwargs):
        with Session(engine) as db:
            db.execute(text("UPDATE chat_conversations SET turn_count = turn_count + 1"))
            db.commit()
        return original_load(*args, **kwargs)

    monkeypatch.setattr(v2_service, "load_fact_sheet", racing_load)
    resp = client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conversation))
    assert resp.status_code == 409
    with Session(engine) as db:
        rows = db.scalars(select(ChatMessage)).all()
    assert rows == []


# --- Extended Pre-Handoff Coverage (Emergencies, Meds, Engine Edge Cases, Profiles, History, Errors) ---

@pytest.mark.parametrize(
    "message,expected_fragment",
    [
        ("I have crushing chest pressure", "emergency"),
        ("My father is struggling to breathe", "difficulty breathing"),
        ("She collapsed and is unresponsive", "unresponsive"),
        ("He has slurred speech and facial drooping", "facial drooping"),
        ("Severe bleeding right now", "emergency"),
        ("I had chest pain today", "chest pain"),
        ("I had chest pain yesterday", "chest pain"),
    ],
)
def test_v2_emergencies_various_wording_skip_engine_and_model(v2_api, message, expected_fragment):
    client, patient, _, _, report_loads, model_calls, _ = v2_api
    conversation = _create_conversation(client, patient)
    resp = client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conversation, message))
    assert resp.status_code == 200
    msg = resp.json()["assistant_message"]
    assert msg["answer_kind"] == "urgent"
    assert expected_fragment in msg["content"].lower()
    assert report_loads == []
    assert model_calls == []


def test_v2_emergency_number_env_override(v2_api, monkeypatch):
    monkeypatch.setenv("EMERGENCY_NUMBER", "911")
    client, patient, _, _, report_loads, model_calls, _ = v2_api
    conversation = _create_conversation(client, patient)
    resp = client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conversation, "I have chest pain"))
    assert resp.status_code == 200
    assert "911" in resp.json()["assistant_message"]["content"]
    assert report_loads == []
    assert model_calls == []


@pytest.mark.parametrize(
    "message",
    [
        "I had chest pain last year.",
        "No chest pain or shortness of breath.",
        "What causes chest pain?",
    ],
)
def test_v2_historical_negated_or_info_chest_pain_not_urgent(v2_api, message):
    client, patient, _, _, report_loads, model_calls, _ = v2_api
    conversation = _create_conversation(client, patient)
    resp = client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conversation, message))
    assert resp.status_code == 200
    assert resp.json()["assistant_message"]["answer_kind"] != "urgent"
    assert len(report_loads) == 1
    assert len(model_calls) == 1


@pytest.mark.parametrize(
    "message,expected_fragment",
    [
        ("Can I double his tablet dose?", "prescribing doctor"),
        ("Should I skip his statin?", "prescribing doctor"),
        ("Which tablet should he take?", "doctor needs to decide"),
        ("What dose of atorvastatin should he take?", "doctor needs to decide"),
    ],
)
@pytest.mark.parametrize("no_reports", [False, True])
def test_v2_medicine_and_dose_questions_with_and_without_reports(v2_api, message, expected_fragment, no_reports):
    client, patient, _, state, report_loads, model_calls, _ = v2_api
    state["error_409"] = no_reports
    conversation = _create_conversation(client, patient)
    resp = client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conversation, message))
    assert resp.status_code == 200
    body = resp.json()["assistant_message"]
    assert body["answer_kind"] == "report_answer"
    assert expected_fragment in body["content"].lower()
    assert report_loads == []
    assert model_calls == []


@pytest.mark.parametrize(
    "unsafe_reply",
    [
        "He may need a statin for his LDL.",
        "Please prescribe 20 mg atorvastatin.",
        "You should increase the dose.",
    ],
)
def test_v2_checker_blocks_may_need_and_dose_advice(unsafe_reply):
    sheet = _make_varied_sheet()
    res = v2_checks.validate_answer(unsafe_reply, [], sheet)
    assert res.is_valid is False
    if "dose" not in unsafe_reply:
        assert "unsafe_medication_advice" in res.failure_categories


def test_v2_other_users_profile_cannot_create_or_message(v2_api):
    client, patient, other_patient, state, report_loads, model_calls, _ = v2_api
    # User 1 cannot create a conversation on user 2's profile.
    assert client.post("/api/v1/chatbot/conversations", json={"patient_profile_id": other_patient, "poc": True}).status_code == 404
    # Create valid conversation on user 1, then switch to user 2 -> blocked.
    conv = _create_conversation(client, patient)
    state["user"] = 2
    assert client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conv, "Is my LDL high?")).status_code == 404
    assert report_loads == []
    assert model_calls == []


def _raw_fixture_copy():
    return json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))


def test_v2_engine_no_reports_blocked_409():
    from services.hybrid_analysis import _empty_analysis_response

    rep = _empty_analysis_response(
        {"patient_profile_id": str(uuid4()), "is_synthetic": True, "patient_context": {}, "data_quality": {}},
        "lipid_profile",
    )
    assert rep["analysis_status"] == "blocked"
    with pytest.raises(HTTPException) as exc:
        v2_fact_sheet.build_fact_sheet_from_report(
            rep, poc=True, profile_context={"relationship": "self", "is_linked_to_current_user": True},
        )
    assert exc.value.status_code == 409


def test_v2_engine_one_report_values_ok_and_no_changes():
    raw = _raw_fixture_copy()
    raw["reports"] = [raw["reports"][0]]
    raw["total_reports"] = 1
    rep = analyze_reports(raw, poc=True, allow_dynamic_synthetic=True)
    sheet = v2_fact_sheet.build_fact_sheet_from_report(
        rep, poc=True, profile_context={"relationship": "self", "is_linked_to_current_user": True},
    )
    assert sheet["data_mode"]["available_report_count"] == 1
    assert sheet["data_mode"]["chronology_uncertain"] is False
    for param in sheet["parameters"]:
        assert len(param["readings"]) == 1
        assert param["summary"]["comparison_allowed"] is False
        assert param["summary"]["comparison_unavailable_reason"] == "missing_previous_observation"
        assert "change_previous_to_latest" not in param["summary"]
        assert "change_first_to_latest" not in param["summary"]
        assert "lowest" not in param["summary"]
        assert "highest" not in param["summary"]


def test_v2_engine_older_report_uploaded_last_sorted_chronologically():
    raw = _raw_fixture_copy()
    assert len(raw["reports"]) >= 2
    sorted_asc = sorted(raw["reports"], key=lambda r: r.get("sample_collection_date") or r.get("report_date") or "")
    # Feed newest first, oldest last (simulates uploading an older report later).
    raw["reports"] = list(reversed(sorted_asc))
    raw["total_reports"] = len(raw["reports"])
    rep = analyze_reports(raw, poc=True, allow_dynamic_synthetic=True)
    sheet = v2_fact_sheet.build_fact_sheet_from_report(
        rep, poc=True, profile_context={"relationship": "father", "is_linked_to_current_user": False},
    )
    dates = [r["date"] for r in sheet["reports"]]
    assert dates == sorted(dates)
    assert sheet["reports"][-1].get("is_latest") is True
    assert not sheet["reports"][0].get("is_latest")
    ldl = next(p for p in sheet["parameters"] if p["id"] == "ldl_cholesterol")
    assert ldl["summary"]["comparison_allowed"] is True
    assert ldl["summary"]["change_first_to_latest"]["from_date"] == dates[0]
    assert ldl["summary"]["change_first_to_latest"]["to_date"] == dates[-1]


def test_v2_engine_duplicate_dates_block_comparisons():
    raw = _raw_fixture_copy()
    r0 = deepcopy(raw["reports"][0])
    r1 = deepcopy(raw["reports"][0])
    r1["report_id"] = str(uuid4())
    for p in r1.get("parameters") or []:
        if p.get("parameter") == "ldl_cholesterol" and p.get("value") is not None:
            p["value"] = float(p["value"]) + 10
    raw["reports"] = [r0, r1]
    raw["total_reports"] = 2
    rep = analyze_reports(raw, poc=True, allow_dynamic_synthetic=True)
    if rep.get("analysis_status") not in {"completed", "partial"}:
        with pytest.raises(HTTPException) as exc:
            v2_fact_sheet.build_fact_sheet_from_report(
                rep, poc=True, profile_context={"relationship": "self", "is_linked_to_current_user": True},
            )
        assert exc.value.status_code == 409
    else:
        sheet = v2_fact_sheet.build_fact_sheet_from_report(
            rep, poc=True, profile_context={"relationship": "self", "is_linked_to_current_user": True},
        )
        for param in sheet["parameters"]:
            if len(param["readings"]) >= 2:
                assert param["summary"]["comparison_allowed"] is False
                assert "change_first_to_latest" not in param["summary"]


def test_v2_engine_unclear_missing_dates_block_latest_and_changes():
    raw = _raw_fixture_copy()
    raw["reports"] = [deepcopy(raw["reports"][0]), deepcopy(raw["reports"][1])]
    for r in raw["reports"]:
        r["sample_collection_date"] = None
        r["report_date"] = None
        for p in r.get("parameters") or []:
            p["test_date"] = None
    raw["total_reports"] = 2
    rep = analyze_reports(raw, poc=True, allow_dynamic_synthetic=True)
    if rep.get("analysis_status") in {"completed", "partial"}:
        sheet = v2_fact_sheet.build_fact_sheet_from_report(
            rep, poc=True, profile_context={"relationship": "self", "is_linked_to_current_user": True},
        )
        assert sheet["data_mode"]["chronology_uncertain"] is True
        for param in sheet["parameters"]:
            assert param["summary"]["comparison_allowed"] is False
            assert "latest" not in param["summary"]
    else:
        with pytest.raises(HTTPException) as exc:
            v2_fact_sheet.build_fact_sheet_from_report(
                rep, poc=True, profile_context={"relationship": "self", "is_linked_to_current_user": True},
            )
        assert exc.value.status_code == 409


def test_v2_engine_missing_lab_ranges_uses_general_guide_and_backup_notes_it():
    from services.chatbot_v2.backup import build_backup_answer

    raw = _raw_fixture_copy()
    raw["reports"] = [deepcopy(raw["reports"][0])]
    for p in raw["reports"][0].get("parameters") or []:
        p["reference_ranges"] = []
        p["reference_range"] = None
    raw["total_reports"] = 1
    rep = analyze_reports(raw, poc=True, allow_dynamic_synthetic=True)
    sheet = v2_fact_sheet.build_fact_sheet_from_report(
        rep, poc=True, profile_context={"relationship": "father", "is_linked_to_current_user": False},
    )
    ldl = next(p for p in sheet["parameters"] if p["id"] == "ldl_cholesterol")
    assert ldl["readings"][0]["range_source"] == "general_guide"
    assert ldl["readings"][0]["range_text"] is not None
    assert any("general guide" in lim.lower() for lim in sheet["limitations"])
    backup_text = build_backup_answer("What is my LDL?", sheet)
    assert "general guide values" in backup_text.lower()


def test_v2_engine_unsupported_unit_blocks_comparison():
    raw = _raw_fixture_copy()
    raw["reports"] = [deepcopy(raw["reports"][0]), deepcopy(raw["reports"][1])]
    for r in raw["reports"]:
        for p in r.get("parameters") or []:
            if p.get("parameter") == "ldl_cholesterol":
                p["unit"] = "g/L"
                p["value"] = 1.6
                p["reference_ranges"] = []
    raw["total_reports"] = 2
    rep = analyze_reports(raw, poc=True, allow_dynamic_synthetic=True)
    if rep.get("analysis_status") in {"completed", "partial"}:
        sheet = v2_fact_sheet.build_fact_sheet_from_report(
            rep, poc=True, profile_context={"relationship": "self", "is_linked_to_current_user": True},
        )
        ldl_matches = [p for p in sheet["parameters"] if p["id"] == "ldl_cholesterol"]
        if ldl_matches:
            assert ldl_matches[0]["summary"]["comparison_allowed"] is False
            assert "change_first_to_latest" not in ldl_matches[0]["summary"]


def test_v2_real_report_mode_vs_synthetic_poc_mode(analytical_report):
    # Real report (non-synthetic, report_only display mode)
    real = deepcopy(analytical_report)
    real["is_synthetic"] = False
    real["analysis_mode"] = "standard"
    real["data_quality"]["analytical_validation_status"] = "validated_for_report_display"
    real["data_quality"]["clinical_analysis_allowed"] = False
    real["llm_context"]["is_synthetic"] = False
    real["llm_context"]["ready_for_report_chat"] = True
    real["llm_context"]["ready_for_synthetic_llm_test"] = False

    real_sheet = v2_fact_sheet.build_fact_sheet_from_report(
        real, poc=False, profile_context={"relationship": "self", "is_linked_to_current_user": True},
    )
    assert real_sheet["data_mode"]["is_synthetic"] is False
    assert real_sheet["data_mode"]["notice"] is None
    assert real_sheet["whose_reports"]["possessive"] == "your"
    # Synthetic disclaimer must be rejected on real report.
    res = v2_checks.validate_answer("Your LDL is 149 mg/dL. These are synthetic software-test results.", [], real_sheet)
    assert "incorrect_synthetic_label" in res.failure_categories

    # Synthetic POC report
    synth_sheet = v2_fact_sheet.build_fact_sheet_from_report(
        analytical_report, poc=True, profile_context={"relationship": "mother", "is_linked_to_current_user": False},
    )
    assert synth_sheet["data_mode"]["is_synthetic"] is True
    assert synth_sheet["data_mode"]["notice"] == "These are synthetic software-test results."
    assert synth_sheet["whose_reports"]["possessive"] == "your mother's"


def test_v2_ratio_unit_and_messy_lab_range_normalization():
    sheet = _make_varied_sheet()
    sheet["parameters"].append({
        "id": "total_cholesterol_hdl_ratio",
        "name": "Total Cholesterol/HDL Ratio",
        "plain_meaning": "This compares total cholesterol with good cholesterol.",
        "unit": None,
        "is_ratio": True,
        "higher_is_better": False,
        "readings": [
            {"report": "Report 4", "date": "2026-09-24", "date_basis": "sample_collection_date", "value": "5.5", "status": "High", "range_text": "below 5.0", "range_source": "lab"},
        ],
        "summary": {"comparison_allowed": False, "latest": {"date": "2026-09-24", "value": "5.5", "status": "High"}},
    })
    ok = v2_checks.validate_answer(
        "Your father's TC/HDL ratio was 5.5 on September 24, 2026 (should be below 5.0).",
        [FactUsed(parameter="total_cholesterol_hdl_ratio", date="2026-09-24", value=5.5)],
        sheet,
    )
    assert ok.is_valid is True, ok.failure_categories
    bad = v2_checks.validate_answer(
        "Your father's TC/HDL ratio was 5.5 mg/dL on September 24, 2026.",
        [FactUsed(parameter="total_cholesterol_hdl_ratio", date="2026-09-24", value=5.5)],
        sheet,
    )
    assert "unit_mismatch" in bad.failure_categories

    # Messy prefixes normalized identically to v1
    assert v2_fact_sheet._structured_reference_text(
        {"laboratory_reference_ranges": [{"comparator": "<", "high": 200}]}
    ) == "below 200"
    assert v2_fact_sheet._structured_reference_text(
        {"laboratory_reference_ranges": [{"comparator": ">=", "low": 40}]}
    ) == "at least 40"


def test_v2_long_chat_history_is_bounded(v2_api):
    from services.chatbot_context import MAX_HISTORY_MESSAGES
    from services.chatbot_v2.history import prepare_conversation
    from schemas.chatbot import ChatMessageRequest

    client, patient, _, _, _, _, engine = v2_api
    conv = _create_conversation(client, patient)
    with Session(engine) as db:
        from uuid import UUID
        cid = UUID(conv)
        for i in range(15):
            db.add(ChatMessage(conversation_id=cid, sequence=i * 2 + 1, role="user", content=f"Q{i}", evidence=[]))
            db.add(ChatMessage(conversation_id=cid, sequence=i * 2 + 2, role="assistant", content=f"A{i}", evidence=[], answer_kind="report_answer"))
        db.execute(text("UPDATE chat_conversations SET turn_count = 15 WHERE id = :cid"), {"cid": cid.hex})
        db.commit()
        _, turn_count, history, _ = prepare_conversation(
            db,
            1,
            ChatMessageRequest(patient_profile_id=UUID(patient), conversation_id=cid, message="Next?"),
        )
    assert turn_count == 15
    assert len(history) <= MAX_HISTORY_MESSAGES
    assert len(history) % 2 == 0
    assert history[-1]["content"] == "A14"


def test_v2_model_timeout_api_error_and_missing_key(v2_api, monkeypatch):
    from openai import APIError

    client, patient, _, _, _, _, _ = v2_api
    conv = _create_conversation(client, patient)

    async def raise_timeout(*args, **kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(v2_llm, "_parse_with_usage", raise_timeout)
    assert client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conv, "What is my LDL?")).status_code == 504

    async def raise_api(*args, **kwargs):
        raise APIError(message="upstream failure", request=SimpleNamespace(headers={}), body=None)

    monkeypatch.setattr(v2_llm, "_parse_with_usage", raise_api)
    assert client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conv, "What is my LDL?")).status_code == 502

    async def raise_validation(*args, **kwargs):
        ChatbotV2Output.model_validate({"bad": True})

    monkeypatch.setattr(v2_llm, "_parse_with_usage", raise_validation)
    assert client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conv, "What is my LDL?")).status_code == 502


def test_v2_missing_openai_key_returns_503(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(HTTPException) as exc:
        v2_llm._client()
    assert exc.value.status_code == 503


def test_v2_reported_values_only_skips_model_and_returns_local_values(v2_api):
    client, patient, _, state, _, model_calls, engine = v2_api
    report = deepcopy(state["report"])
    report["is_synthetic"] = False
    report["analysis_mode"] = "standard"
    report["data_quality"]["analytical_validation_status"] = "validated_for_report_display"
    report["data_quality"]["clinical_analysis_allowed"] = False
    report["data_quality"]["calculation_validation_status"] = "validated"
    report["llm_context"]["ready_for_report_chat"] = True
    report["llm_context"]["reported_values_only"] = True
    report["llm_context"]["ready_for_synthetic_llm_test"] = False
    report["llm_context"]["ready_for_patient_facing_llm"] = False
    state["report"] = report

    conv = _create_conversation(client, patient, poc=False)
    resp = client.post(
        "/api/v1/chatbot-v2/message",
        json=_payload(patient, conv, "What is my LDL?"),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["model"] == "reported_values"
    assert body["synthetic_test_only"] is False
    assert body["assistant_message"]["answer_kind"] == "report_answer"
    assert body["assistant_message"]["evidence"] == []
    assert "Reported readings" in body["assistant_message"]["content"]
    assert model_calls == []

    # Mixed medicine + value question must also stay local with no clinical inference or model call.
    med_resp = client.post(
        "/api/v1/chatbot-v2/message",
        json=_payload(patient, conv, "My LDL came down, can I stop tablets?"),
    )
    assert med_resp.status_code == 200, med_resp.text
    assert med_resp.json()["assistant_message"]["content"] == CHANGE_ADVICE
    assert model_calls == []


def test_v2_turn_lock_contention_returns_409_before_model(v2_api, monkeypatch):
    client, patient, _, _, report_loads, model_calls, _ = v2_api
    conv = _create_conversation(client, patient)

    @asynccontextmanager
    async def busy_lock(_conversation_id):
        raise HTTPException(
            status_code=409,
            detail="A message is already being processed for this conversation. Please retry.",
        )
        yield  # pragma: no cover

    monkeypatch.setattr(v2_service, "conversation_turn_lock", busy_lock)
    resp = client.post("/api/v1/chatbot-v2/message", json=_payload(patient, conv, "What is my LDL?"))
    assert resp.status_code == 409
    assert report_loads == []
    assert model_calls == []
