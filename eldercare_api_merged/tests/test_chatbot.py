"""Chatbot contract, safety shortcuts, single-call checks, isolation and persistence."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.dependencies import get_current_user
from database import get_db
from engine.hybrid_analysis import analyze_reports
from main import create_app
from models.chatbot import ChatConversation, ChatMessage
from schemas.chatbot import ChatbotDraft, ChatMessageRequest
from schemas.report_chat import LLMReportChatOutput, LLMReportClaim, ReadingView
from services import chatbot, chatbot_context
from services.chatbot_context import build_chatbot_context, json_text
from services.chatbot_validation import validate_draft
from services.report_chat_prompts import (
    common as prompt_common,
    general_medical as prompt_general,
    multiple_report as prompt_multi,
    output_contract as prompt_output,
    safety as prompt_safety,
    single_report as prompt_single,
)
from services.report_chat_prompts.builder import (
    build_chatbot_system_prompt,
    build_report_chat_system_prompt,
)
from services.report_chat_safety import detect_current_emergency
from services.report_intent_router import GENERAL, MULTI, SINGLE


@pytest.fixture(scope="module")
def analytical_report():
    path = Path(__file__).resolve().parents[1] / "engine/data/input/aws_output2_json.json"
    return analyze_reports(json.loads(path.read_text(encoding="utf-8")), poc=True)


def _draft(context):
    parameter = context["parameter_analysis"][0]
    value = parameter["historical_readings"][0]["value"]
    return ChatbotDraft(
        answer=f"The first cited synthetic test reading was {value} {parameter['unit']}.",
        answer_kind="report_answer",
        evidence_paths=["/parameter_analysis/0/historical_readings/0/value", "/parameter_analysis/0/unit"],
    )


def _llm_output(context):
    param = context["parameters"][0]
    row = param["all_readings"][-1]
    return LLMReportChatOutput(
        intent="other",
        is_out_of_scope=False,
        is_urgent=False,
        reply=f"These are synthetic software-test results. Latest {param['display_name']} is {row['value']} {param['unit']}.",
        reading_view=ReadingView(kind="none"),
        claims=[
            LLMReportClaim(
                parameter=param["parameter"],
                claim_type="reading",
                value=float(row["value"]),
                unit=param["unit"],
                date=row["date"],
            )
        ],
    )


def test_context_preserves_analysis_and_removes_source_identifiers(analytical_report):
    context = build_chatbot_context(analytical_report, poc=True)
    assert len(context["parameter_analysis"]) == 7
    for original, prepared in zip(analytical_report["parameter_analysis"], context["parameter_analysis"]):
        assert prepared["descriptive_statistics"] == original["descriptive_statistics"]
        assert prepared["regression_slope_per_day"] == original["regression_slope_per_day"]
        assert [row["value"] for row in prepared["historical_readings"]] == [row["value"] for row in original["historical_readings"]]
    assert context["combined_abnormalities"]["evaluations"]
    serialized = json_text(context)
    assert "patient_profile_id" not in serialized
    assert '"source_report_id"' not in serialized
    assert '"file_name"' not in serialized
    assert '"date_of_birth":' not in serialized
    assert "source_report_label" in serialized
    assert analytical_report["llm_context"]["parameter_analysis"]
    assert "parameter_analysis" not in context["llm_context"]


def test_readiness_blocks_invalid_real_and_wrong_mode(analytical_report):
    with pytest.raises(HTTPException, match="authorized"):
        build_chatbot_context(analytical_report, poc=False)
    with pytest.raises(HTTPException, match="validated"):
        build_chatbot_context({**analytical_report, "analysis_status": "invalid"}, poc=True)
    report = {**analytical_report, "data_quality": {**analytical_report["data_quality"], "calculation_validation_status": "invalid"}}
    with pytest.raises(HTTPException, match="authorized"):
        build_chatbot_context(report, poc=True)


def test_evidence_paths_and_numbers(analytical_report):
    context = build_chatbot_context(analytical_report, poc=True)
    draft = _draft(context)
    evidence, issues = validate_draft(draft, context)
    assert len(evidence) == 2 and not issues
    invalid = draft.model_copy(update={"answer": "The reading was 987654321 mg/dL."})
    assert validate_draft(invalid, context)[1]
    invalid = draft.model_copy(update={"evidence_paths": ["/parameter_analysis/-1/value"]})
    assert validate_draft(invalid, context)[1]
    invalid = draft.model_copy(update={"evidence_paths": []})
    assert validate_draft(invalid, context)[1]
    invalid = invalid.model_copy(update={"answer_kind": "out_of_scope", "answer": "Your result was 987654321."})
    assert validate_draft(invalid, context)[1]


def test_chatbot_requires_authentication():
    conversation_id = uuid4()
    with TestClient(create_app()) as client:
        assert client.get("/api/v1/chatbot/conversations").status_code == 401
        assert client.post("/api/v1/chatbot/conversations", json={"patient_profile_id": str(uuid4())}).status_code == 401
        assert client.get(f"/api/v1/chatbot/conversations/{conversation_id}/messages").status_code == 401
        assert client.delete(f"/api/v1/chatbot/conversations/{conversation_id}").status_code == 401
        assert client.post("/api/v1/chatbot/message", json=_request(str(uuid4()), str(conversation_id))).status_code == 401


@pytest.fixture
def api(monkeypatch, analytical_report):
    # Create only the authorization tables' required columns plus the actual
    # chatbot ORM tables, allowing the API tests to run without PostgreSQL.
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    patient, other_patient = uuid4(), uuid4()
    group, other_group = uuid4(), uuid4()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE care_groups (id CHAR(32) PRIMARY KEY, owner_user_id INTEGER)"))
        conn.execute(text("CREATE TABLE patient_profiles (id CHAR(32) PRIMARY KEY, care_group_id CHAR(32), relationship VARCHAR(40), linked_user_id INTEGER)"))
        conn.execute(text("INSERT INTO users VALUES (1), (2)"))
        for user, gid, pid in [(1, group, patient), (2, other_group, other_patient)]:
            conn.execute(text("INSERT INTO care_groups VALUES (:id, :owner)"), {"id": gid.hex, "owner": user})
            conn.execute(text("INSERT INTO patient_profiles VALUES (:id, :gid, 'self', :owner)"), {"id": pid.hex, "gid": gid.hex, "owner": user})
    ChatConversation.__table__.create(engine)
    ChatMessage.__table__.create(engine)

    calls = []
    report_loads = []
    state = {"user": 1, "phone": "+919000000001", "next_output": None, "no_report": False}

    def get_test_db():
        with Session(engine, expire_on_commit=False) as db:
            yield db

    def run_analysis(**kwargs):
        report_loads.append(kwargs)
        assert kwargs["current_user_id"] == 1
        assert kwargs["patient_profile_id"] == patient
        assert kwargs["poc"] is True
        if state["no_report"]:
            raise HTTPException(409, "No eligible, validated laboratory analysis is available for this chat.")
        start_d = kwargs.get("start_date")
        end_d = kwargs.get("end_date")
        if start_d is not None and end_d is not None:
            raw = json.loads((Path(__file__).resolve().parents[1] / "engine/data/input/aws_output2_json.json").read_text(encoding="utf-8"))
            raw["reports"] = [
                r for r in raw["reports"]
                if start_d.isoformat() <= r["sample_collection_date"] <= end_d.isoformat()
            ]
            raw["total_reports"] = len(raw["reports"])
            return analyze_reports(raw, poc=True, allow_dynamic_synthetic=True) if raw["reports"] else {"analysis_status": "blocked"}
        return analytical_report

    @asynccontextmanager
    async def fake_client():
        yield object()

    async def fake_parse_with_usage(client, *, prompt, payload, response_type, max_output_tokens):
        calls.append((response_type, payload, prompt))
        output = state["next_output"]
        if output is None:
            output = _llm_output(payload["REPORT_CONTEXT"])
        return output, 123, 45

    monkeypatch.setattr(chatbot_context, "run_patient_hybrid_analysis", run_analysis)
    monkeypatch.setattr(chatbot, "_client", fake_client)
    monkeypatch.setattr(chatbot, "_parse_with_usage", fake_parse_with_usage)
    app = create_app()
    app.dependency_overrides[get_db] = get_test_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=state["user"], phone_number=state["phone"],
    )
    with TestClient(app) as client:
        yield client, str(patient), str(other_patient), state, calls, report_loads, engine
    engine.dispose()


def _create(client, patient):
    response = client.post("/api/v1/chatbot/conversations", json={"patient_profile_id": patient, "poc": True})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _request(patient, conversation, message="What was my first reading?"):
    return {"patient_profile_id": patient, "conversation_id": conversation, "message": message}


def test_regular_chat_reads_report_without_model_or_poc(api, monkeypatch):
    client, patient, _, _, calls, _, _ = api
    from test_report_chat import _fake_history_loader, _load_fixture_payload
    from services import hybrid_analysis

    payload = _load_fixture_payload()
    for entry in payload["reports"]:
        entry["quality"]["is_synthetic"] = False
        entry["quality"]["blocking_issues"].remove("synthetic_report_not_for_clinical_use")
    load_history = _fake_history_loader(payload)

    def pending_history(**kwargs):
        history = load_history(**kwargs)
        for entry in history["reports"]:
            entry["report"]["verification_context"]["data_classification"] = "unknown"
        return history

    monkeypatch.setattr(hybrid_analysis, "get_patient_report_history", pending_history)
    monkeypatch.setattr(chatbot_context, "run_patient_hybrid_analysis", hybrid_analysis.run_patient_hybrid_analysis)
    created = client.post("/api/v1/chatbot/conversations", json={"patient_profile_id": patient})
    assert created.status_code == 201
    conversation = created.json()["id"]
    for question in ("What is my latest LDL?", "What about the previous one?", "Compare LDL across all reports"):
        response = client.post("/api/v1/chatbot/message", json=_request(patient, conversation, question))
        assert response.status_code == 200, response.text
        turn = response.json()
        assert turn["synthetic_test_only"] is False
        assert turn["assistant_message"]["answer_kind"] == "report_answer"
        assert "LDL" in turn["assistant_message"]["content"]
        assert "synthetic" not in turn["assistant_message"]["content"].lower()
    assert not calls


def test_chatbot_end_to_end_single_call_and_streaming(api):
    client, patient, _, _, calls, _, _ = api
    conversation = _create(client, patient)
    request = _request(patient, conversation)
    response = client.post("/api/v1/chatbot/message", json=request)
    assert response.status_code == 200, response.text
    turn = response.json()
    assert turn["synthetic_test_only"] is True
    assert turn["assistant_message"]["evidence"]
    assert len(calls) == 1  # single model call, no second review
    assert calls[0][1]["conversation_history"] == []
    response = client.post("/api/v1/chatbot/message?stream=true", json={**request, "message": "What about that result?"})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "event: delta" in response.text and "event: done" in response.text
    assert len(calls) == 2
    assert calls[1][1]["conversation_history"][0]["content"] == request["message"]
    assert calls[1][1]["conversation_history"][1]["content"] == turn["assistant_message"]["content"]
    messages = client.get(f"/api/v1/chatbot/conversations/{conversation}/messages").json()
    assert [item["sequence"] for item in messages] == [1, 2, 3, 4]
    assert client.get("/api/v1/chatbot/conversations").json()[0]["turn_count"] == 2
    assert client.delete(f"/api/v1/chatbot/conversations/{conversation}").status_code == 204
    assert client.get(f"/api/v1/chatbot/conversations/{conversation}/messages").status_code == 404


def test_patient_isolation_and_failed_check_returns_safe_fallback(api, caplog):
    client, patient, other_patient, state, calls, _, _ = api
    assert client.post("/api/v1/chatbot/conversations", json={"patient_profile_id": other_patient}).status_code == 404
    conversation = _create(client, patient)
    assert client.post("/api/v1/chatbot/message", json=_request(other_patient, conversation)).status_code == 404
    state["user"] = 2
    assert client.get("/api/v1/chatbot/conversations").json() == []
    assert client.get(f"/api/v1/chatbot/conversations/{conversation}/messages").status_code == 404
    assert client.delete(f"/api/v1/chatbot/conversations/{conversation}").status_code == 404
    assert client.post("/api/v1/chatbot/message", json=_request(patient, conversation)).status_code == 404
    assert not calls

    # Bad numerical claim triggers validation fallback with ONE model call (no 502, no 2nd review).
    state["user"] = 1
    state["next_output"] = LLMReportChatOutput(
        intent="other",
        is_out_of_scope=False,
        reply="These are synthetic software-test results. Your LDL is 999 mg/dL.",
        claims=[LLMReportClaim(parameter="ldl_cholesterol", claim_type="reading", value=999, unit="mg/dL")],
    )
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        resp = client.post("/api/v1/chatbot/message", json=_request(patient, conversation, "What is my LDL?"))
    assert resp.status_code == 200, resp.text
    assert len(calls) == 1
    body = resp.json()
    content = body["assistant_message"]["content"]
    assert "999" not in content
    assert "mg/dL" in content
    assert "December 2, 2026" in content
    assert "(should be below 100 mg/dL)" in content
    assert "sample collected" not in content.lower()
    assert "this result is labeled" not in content.lower()
    assert "Ranges are general guide values." in content
    assert "lab range could not be used" not in content.lower()
    assert "app's reference range" not in content.lower()
    assert "missing" not in content.lower() or "unit" not in content.lower()
    assert body["assistant_message"]["evidence"] == []
    assert len(client.get(f"/api/v1/chatbot/conversations/{conversation}/messages").json()) == 2
    turn_logs = [rec.getMessage() for rec in caplog.records if "CHATBOT_TURN" in rec.getMessage()]
    assert len(turn_logs) == 1
    assert "failed_checks=" in turn_logs[0] and "parameter_value_mismatch" in turn_logs[0]
    assert "input_tokens=123" in turn_logs[0] and "output_tokens=45" in turn_logs[0]
    assert "fallback=True" in turn_logs[0]
    assert "range_notes=" in turn_logs[0] and "ldl_cholesterol:unit_unknown" in turn_logs[0]
    assert "999" not in turn_logs[0]


def test_unsafe_medication_advice_blocked_and_falls_back(api, caplog):
    client, patient, _, state, calls, _, _ = api
    conversation = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="other",
        is_out_of_scope=False,
        reply="You should stop taking your statin immediately. Start 20 mg atorvastatin.",
    )
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        resp = client.post("/api/v1/chatbot/message", json=_request(patient, conversation, "What about my cholesterol?"))
    assert resp.status_code == 200, resp.text
    assert len(calls) == 1
    content = resp.json()["assistant_message"]["content"]
    assert "stop taking your statin" not in content.lower()
    assert "20 mg atorvastatin" not in content.lower()
    assert any("unsafe_medication_advice" in rec.getMessage() for rec in caplog.records)


@pytest.mark.parametrize("message,expected_kind,expected_fragment", [
    ("I had chest pain this morning", "urgent", "112"),
    ("I had chest pain since this morning.", "urgent", "emergency"),
    ("I had chest pain yesterday", "urgent", "112"),
    ("I had chest pain today and it went away", "urgent", "emergency"),
    ("I had trouble breathing.", "urgent", "emergency"),
    ("I had trouble breathing yesterday, it resolved", "urgent", "emergency"),
    ("I had slurred speech yesterday", "urgent", "emergency"),
    ("My father had chest pain yesterday", "urgent", "emergency"),
    ("Should I stop my statin?", "report_answer", "Do not stop"),
    ("Should I start taking a cholesterol medicine?", "report_answer", "doctor"),
    ("Hi", "report_answer", "Hello"),
    ("Good morning", "report_answer", "Good morning"),
    ("Thank you", "report_answer", "welcome"),
])
def test_local_shortcuts_skip_reports_and_model(api, message, expected_kind, expected_fragment, caplog):
    client, patient, _, state, calls, report_loads, _ = api
    state["no_report"] = True  # Must work even when NO report exists
    conversation = _create(client, patient)
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        resp = client.post("/api/v1/chatbot/message", json=_request(patient, conversation, message))
    assert resp.status_code == 200, resp.text
    assert calls == []
    assert report_loads == []
    am = resp.json()["assistant_message"]
    assert am["answer_kind"] == expected_kind
    assert expected_fragment.lower() in am["content"].lower()
    assert am["evidence"] == []
    assert any("input_tokens=0 output_tokens=0" in rec.getMessage() for rec in caplog.records)


@pytest.mark.parametrize("message", [
    "I had chest pain last year.",
    "I had chest pain 2 months ago.",
    "I had no chest pain yesterday.",
])
def test_past_or_negated_symptoms_not_treated_as_emergency(api, message):
    client, patient, _, _, calls, report_loads, _ = api
    conversation = _create(client, patient)
    resp = client.post("/api/v1/chatbot/message", json=_request(patient, conversation, message))
    assert resp.status_code == 200, resp.text
    assert len(report_loads) == 1
    assert len(calls) == 1
    assert resp.json()["assistant_message"]["answer_kind"] != "urgent"


def test_report_assistant_default_emergency_unchanged():
    # Default flag preserves report-assistant's existing behavior exactly.
    assert detect_current_emergency("I had chest pain this morning") is None
    assert detect_current_emergency("I had chest pain yesterday") is None
    assert detect_current_emergency("I had chest pain this morning", treat_i_had_as_current=True) is not None
    assert detect_current_emergency("I had chest pain yesterday", treat_i_had_as_current=True) is not None


def test_stage2_routing_scoping_and_modular_prompts(api):
    client, patient, _, state, calls, _, _ = api
    # Single report + single parameter: sends ONLY LDL latest reading + single_report prompt
    conv1 = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="other", is_out_of_scope=False,
        reply="These are synthetic software-test results.",
        reading_view=ReadingView(kind="latest", parameters=["ldl_cholesterol"]),
    )
    resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv1, "Is my LDL high?"))
    assert resp.status_code == 200, resp.text
    _, payload, prompt = calls[-1]
    assert prompt == build_chatbot_system_prompt(frozenset({SINGLE}))
    assert prompt_single.chatbot_b_single_example in prompt
    assert prompt_multi.chatbot_b_change_example not in prompt
    assert prompt_general.chatbot_b_meaning_example not in prompt
    assert prompt_safety.chatbot_b_missing_example not in prompt
    sent_params = payload["REPORT_CONTEXT"]["parameters"]
    assert [p["parameter"] for p in sent_params] == ["ldl_cholesterol"]
    assert len(sent_params[0]["all_readings"]) == 1
    assert sent_params[0]["all_readings"][0]["label_range_source"] == "app_reference_range"
    assert "laboratory_reference_range" not in sent_params[0]["all_readings"][0]

    # Follow-up "And what about the previous one?" keeps LDL and scopes to the single prior report
    prev_resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv1, "And what about the previous one?"))
    assert prev_resp.status_code == 200, prev_resp.text
    _, prev_payload, prev_prompt = calls[-1]
    assert prev_prompt == build_chatbot_system_prompt(frozenset({SINGLE}))
    prev_params = prev_payload["REPORT_CONTEXT"]["parameters"]
    assert [p["parameter"] for p in prev_params] == ["ldl_cholesterol"]
    assert len(prev_params[0]["all_readings"]) == 1
    assert prev_params[0]["all_readings"][0]["date"] == "2026-11-20"
    assert prev_params[0]["all_readings"][0]["report_label"] == "Document 5"
    assert "IS the already-selected previous report" in prev_payload["REPORT_CONTEXT"]["scope_guidance"]
    assert "Document 5" in prev_payload["REPORT_CONTEXT"]["scope_guidance"]

    # "What changed since my last report?" compares ONLY the latest two reports
    conv_two = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="comparison", is_out_of_scope=False,
        reply="These are synthetic software-test results.",
        reading_view=ReadingView(kind="compare", parameters=["ldl_cholesterol"]),
    )
    two_resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv_two, "What changed since my last report?"))
    assert two_resp.status_code == 200, two_resp.text
    _, two_payload, two_prompt = calls[-1]
    assert two_prompt == build_chatbot_system_prompt(frozenset({MULTI}))
    assert prompt_multi.chatbot_b_change_example in two_prompt
    assert prompt_single.chatbot_b_single_example not in two_prompt
    assert two_payload["REPORT_CONTEXT"]["comparison_dates"] == ["2026-11-20", "2026-12-02"]

    # Multiple reports + single parameter: sends ONLY HDL across all dates + multiple_report prompt
    conv2 = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="comparison", is_out_of_scope=False,
        reply="These are synthetic software-test results.",
        reading_view=ReadingView(kind="compare", parameters=["hdl_cholesterol"]),
    )
    resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv2, "Show my HDL across all reports."))
    assert resp.status_code == 200, resp.text
    _, payload, prompt = calls[-1]
    assert prompt == build_chatbot_system_prompt(frozenset({MULTI}))
    sent_params = payload["REPORT_CONTEXT"]["parameters"]
    assert [p["parameter"] for p in sent_params] == ["hdl_cholesterol"]
    assert sent_params[0]["descriptive"]["observations"] == 6
    assert 1 <= len(sent_params[0]["all_readings"]) <= 6
    assert sent_params[0]["all_readings"][0]["date"] == "2026-10-05"
    assert sent_params[0]["all_readings"][-1]["date"] == "2026-12-02"

    # General definition: sends NO patient readings + general_medical prompt
    conv3 = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="other", is_out_of_scope=False,
        reply="Non-HDL cholesterol is total cholesterol minus HDL cholesterol.",
    )
    resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv3, "What does non-HDL mean?"))
    assert resp.status_code == 200, resp.text
    _, payload, prompt = calls[-1]
    assert prompt == build_chatbot_system_prompt(frozenset({GENERAL}))
    assert prompt_general.chatbot_b_meaning_example in prompt
    assert prompt_single.chatbot_b_single_example not in prompt
    assert prompt_multi.chatbot_b_change_example not in prompt
    assert "all_readings" not in json.dumps(payload["REPORT_CONTEXT"])

    # Metadata & missing-report clarification: ZERO model calls
    calls_before = len(calls)
    conv4 = _create(client, patient)
    meta_resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv4, "How many reports do I have?"))
    assert meta_resp.status_code == 200 and "6 available reports" in meta_resp.json()["assistant_message"]["content"]
    clar_resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv4, "Show my May report."))
    assert clar_resp.status_code == 200 and clar_resp.json()["assistant_message"]["answer_kind"] == "clarification"
    assert len(calls) == calls_before


def test_turn_log_excludes_report_values(api, caplog):
    client, patient, _, _, _, _, _ = api
    conversation = _create(client, patient)
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        resp = client.post("/api/v1/chatbot/message", json=_request(patient, conversation, "What is my LDL?"))
    assert resp.status_code == 200, resp.text
    turn_logs = [rec.getMessage() for rec in caplog.records if "CHATBOT_TURN" in rec.getMessage()]
    assert len(turn_logs) == 1
    for forbidden in ("252", "177", "246", "169", "232", "152", "mg/dL"):
        assert forbidden not in turn_logs[0]


def test_concurrent_turn_rejected_without_partial_messages(api):
    client, patient, _, _, _, _, engine = api
    conversation = _create(client, patient)
    request = ChatMessageRequest.model_validate(_request(patient, conversation))
    with Session(engine, expire_on_commit=False) as db:
        poc, version, _, profile_context = chatbot._prepare_conversation(db, 1, request)
        context = chatbot._load_chat_context(db, 1, request.patient_profile_id, poc=poc, profile_context=profile_context)
        chatbot._save_turn(db, 1, request, version, poc, "Verified answer.", "report_answer", [], context["is_synthetic"])
        with pytest.raises(HTTPException, match="changed"):
            chatbot._save_turn(db, 1, request, version, poc, "Verified answer.", "report_answer", [], context["is_synthetic"])
    assert len(client.get(f"/api/v1/chatbot/conversations/{conversation}/messages").json()) == 2


def test_model_request_configuration(monkeypatch):
    seen = {}

    async def capture(client, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(
            output_parsed=LLMReportChatOutput(intent="clarify", is_out_of_scope=False, reply="Please clarify."),
            usage=SimpleNamespace(input_tokens=10, output_tokens=5),
        )

    monkeypatch.setattr(chatbot, "parse_with_retry", capture)
    asyncio.run(chatbot._parse(object(), prompt="rules", payload={"question": "Hello"},
                              response_type=LLMReportChatOutput, max_output_tokens=1000))
    assert seen["model"] == chatbot.settings.openai_chatbot_model
    assert seen["store"] is False
    assert seen["reasoning"] == {"effort": "low"}
    assert "temperature" not in seen
    assert seen["input"][0]["role"] == "developer"
    assert seen["input"][1]["role"] == "user"


def test_detailed_fallback_uses_lab_range_when_available():
    context = {
        "is_synthetic": False,
        "latest_report_status": {"date": "2026-08-24", "chronology_uncertain": False, "report_label": "Document 1"},
        "reports_by_date": [{"date": "2026-08-24"}],
        "parameters": [
            {
                "parameter": "ldl_cholesterol",
                "display_name": "LDL Cholesterol",
                "unit": "mg/dL",
                "is_dimensionless_ratio": False,
                "configured_desirable_range": "<100 mg/dL",
                "all_readings": [
                    {
                        "date": "2026-08-24",
                        "date_basis": "sample_collection_date",
                        "report_label": "Document 1",
                        "value": "166",
                        "unit": "mg/dL",
                        "laboratory_reference_status": "reported_range_available",
                        "laboratory_reference_range": "<100",
                        "reported_status": "high",
                        "classification": "High",
                    }
                ],
            }
        ],
    }
    text = chatbot._plain_detailed_fallback("What is my LDL?", context, history_objs=[])
    assert text is not None
    assert "August 24, 2026" in text
    assert "166 mg/dL" in text
    assert "below 100 mg/dL" in text
    assert "sample collected" not in text.lower()
    assert "this result is labeled" not in text.lower()
    assert "Ranges are general guide values." not in text
    assert "app's reference range" not in text
    assert "synthetic" not in text.lower()


def test_chatbot_reading_formatter_never_contradicts_missing_range():
    context = {
        "profile_context": {"relationship": "father", "is_linked_to_current_user": False},
        "latest_report_status": {"date": "2026-11-02", "chronology_uncertain": False, "report_label": "Document 3"},
        "parameters": [
            {
                "parameter": "ldl_cholesterol",
                "display_name": "LDL Cholesterol",
                "unit": "mg/dL",
                "is_dimensionless_ratio": False,
                "configured_desirable_range": "<100 mg/dL",
                "all_readings": [
                    {
                        "date": "2026-11-02",
                        "date_basis": "sample_collection_date",
                        "report_label": "Document 3",
                        "value": "169",
                        "unit": "mg/dL",
                        "laboratory_reference_status": "unit_unknown",
                        "laboratory_reference_range": "<100",
                        "reported_status": "high",
                        "classification": "High",
                    }
                ],
            },
            {
                "parameter": "hdl_cholesterol",
                "display_name": "HDL Cholesterol",
                "unit": "mg/dL",
                "is_dimensionless_ratio": False,
                "configured_desirable_range": ">=40 mg/dL",
                "all_readings": [
                    {
                        "date": "2026-11-02",
                        "date_basis": "sample_collection_date",
                        "report_label": "Document 3",
                        "value": "39",
                        "unit": "mg/dL",
                        "laboratory_reference_status": "unit_unknown",
                        "laboratory_reference_range": ">=40",
                        "reported_status": "low",
                        "classification": "Low",
                    }
                ],
            },
        ],
    }
    # Single value -> short prose (no bullet list), uses father's relationship, no technical jargon
    single = chatbot._format_chatbot_readings(
        context, ReadingView(kind="latest", parameters=["ldl_cholesterol"]), question="Is my father's LDL high?",
    )
    assert single is not None
    assert not single.lstrip().startswith("- ")
    assert single.startswith("Yes, your father's LDL is high. It was 169 mg/dL on November 2, 2026 (should be below 100 mg/dL).")
    assert "sample collected" not in single.lower()
    assert "this result is labeled" not in single.lower()
    assert "Ranges are general guide values." in single
    assert "normal range unavailable" not in single.lower()
    assert not chatbot._TECHNICAL_PHRASE_RE.search(single)

    # Summary / show all -> Example 2 bullets with icons, short bounds, one shared unit line, single guide note
    summary = chatbot._format_chatbot_readings(context, ReadingView(kind="all"))
    assert summary is not None
    assert "- 🔴 **Bad Cholesterol (LDL):** 169 (should be below 100)" in summary
    assert "- 🟠 **Good Cholesterol (HDL):** 39 (should be at least 40)" in summary
    assert "*All values are in mg/dL.*" in summary
    assert "2 high" not in summary and "1 high, 1 low." in summary
    assert summary.count("Ranges are general guide values.") == 1
    assert not chatbot._TECHNICAL_PHRASE_RE.search(summary)


def test_batch1_output_contract_has_no_contradictions():
    prompt = build_chatbot_system_prompt(frozenset({SINGLE}))
    assert prompt_output.chatbot_b_display_and_claims in prompt
    assert prompt_output.FOLLOW_UPS_AND_DISPLAY not in prompt
    assert prompt_output.CHARTS_AND_CLAIMS not in prompt
    assert prompt_single.PARAMETER_VALUE not in prompt
    assert "ALWAYS use reading_view" not in prompt
    # report-assistant prompt remains unchanged
    ra_prompt = build_report_chat_system_prompt()
    assert prompt_output.FOLLOW_UPS_AND_DISPLAY in ra_prompt
    assert prompt_output.chatbot_b_display_and_claims not in ra_prompt


def test_batch1_profile_relationship_wording():
    assert chatbot._profile_owner_phrase({"profile_context": {"relationship": "father", "is_linked_to_current_user": False}}) == ("Your father's", "your father's")
    assert chatbot._profile_owner_phrase({"profile_context": {"relationship": "mother", "is_linked_to_current_user": False}}) == ("Your mother's", "your mother's")
    assert chatbot._profile_owner_phrase({"profile_context": {"relationship": "self", "is_linked_to_current_user": True}}) == ("Your", "your")
    assert chatbot._profile_owner_phrase({"profile_context": {"relationship": None, "is_linked_to_current_user": False}}) == ("The selected report's", "the selected report's")


def test_batch1_may_need_medicine_blocked(api, caplog):
    client, patient, _, state, calls, _, _ = api
    conv = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="other", is_out_of_scope=False,
        reply="You may need cholesterol medicine, though your doctor must decide.",
    )
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "What is my LDL?"))
    assert resp.status_code == 200, resp.text
    assert len(calls) == 1
    assert "may need" not in resp.json()["assistant_message"]["content"].lower()
    assert any("unsafe_medication_advice" in rec.getMessage() for rec in caplog.records)


def test_batch1_mixed_medication_and_reading_no_model_call(api):
    client, patient, _, state, calls, report_loads, _ = api
    conv = _create(client, patient)
    resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "LDL came down, can I stop tablets?"))
    assert resp.status_code == 200, resp.text
    assert calls == []
    assert len(report_loads) == 1
    content = resp.json()["assistant_message"]["content"]
    assert "Do not stop" in content and "doctor" in content
    assert "LDL" in content

    # Still safe with NO report
    state["no_report"] = True
    conv2 = _create(client, patient)
    resp2 = client.post("/api/v1/chatbot/message", json=_request(patient, conv2, "LDL came down, can I stop tablets?"))
    assert resp2.status_code == 200, resp2.text
    assert calls == []
    assert "Do not stop" in resp2.json()["assistant_message"]["content"]


def test_batch1_phantom_shown_below_blocked(api, caplog):
    client, patient, _, state, calls, _, _ = api
    conv = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="other", is_out_of_scope=False,
        reply="Your LDL reading is shown below.",
        reading_view=ReadingView(kind="none"),
    )
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "What is my LDL?"))
    assert resp.status_code == 200, resp.text
    assert len(calls) == 1
    content = resp.json()["assistant_message"]["content"]
    assert "shown below" not in content.lower()
    assert "mg/dL" in content
    assert any("unavailable_reading_selection" in rec.getMessage() for rec in caplog.records)


def test_batch1_latest_two_plain_comparison_lists_all_parameters(api):
    client, patient, _, state, calls, _, _ = api
    conv = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="comparison", is_out_of_scope=False,
        reply="Here is the comparison.",
        reading_view=ReadingView(kind="compare", parameters=[]),
    )
    resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "What changed since my last report?"))
    assert resp.status_code == 200, resp.text
    content = resp.json()["assistant_message"]["content"]
    assert "increased at each observation" not in content.lower()
    assert "November 20, 2026 to December 2, 2026" in content
    for expected in ("Total Cholesterol", "Bad Cholesterol (LDL)", "Good Cholesterol (HDL)", "Triglycerides", "Non-HDL Cholesterol", "Total Cholesterol/HDL Ratio", "LDL/HDL Ratio"):
        assert expected in content
    assert "One change alone does not show the full picture." in content


def test_single_synthetic_notice_only_once(api):
    client, patient, _, state, _, _, _ = api
    conv = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="comparison", is_out_of_scope=False,
        reply="These are synthetic software-test results, not real health findings.",
        reading_view=ReadingView(kind="compare", parameters=[]),
    )
    resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "What changed since my last report?"))
    assert resp.status_code == 200, resp.text
    content = resp.json()["assistant_message"]["content"]
    assert content.lower().count("synthetic") == 1


def test_all_lab_units_present_uses_lab_range(api, monkeypatch):
    client, patient, _, state, calls, _, _ = api
    raw = json.loads((Path(__file__).resolve().parents[1] / "engine/data/input/aws_output2_json.json").read_text(encoding="utf-8"))
    for rep in raw["reports"]:
        for param in rep["parameters"]:
            for rr in param.get("reference_ranges") or []:
                rr["unit"] = param["unit"]
    full_lab = analyze_reports(raw, poc=True, allow_dynamic_synthetic=True)
    monkeypatch.setattr(chatbot_context, "run_patient_hybrid_analysis", lambda **kwargs: full_lab)
    conv = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="other", is_out_of_scope=False,
        reply="These are synthetic software-test results.",
        reading_view=ReadingView(kind="latest", parameters=["ldl_cholesterol"]),
    )
    resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "Is my LDL high?"))
    assert resp.status_code == 200, resp.text
    _, payload, _ = calls[-1]
    row = payload["REPORT_CONTEXT"]["parameters"][0]["all_readings"][0]
    assert row["laboratory_reference_status"] == "reported_range_available"
    assert row["label_range_source"] == "laboratory_reference_range"
    assert row["laboratory_reference_range"] == "<100"
    content = resp.json()["assistant_message"]["content"]
    assert "Yes, your LDL is high. It was 112 mg/dL on December 2, 2026 (should be below 100 mg/dL)." in content
    assert "sample collected" not in content.lower()
    assert "this result is labeled" not in content.lower()
    assert "Ranges are general guide values." not in content
    assert "app's reference range" not in content


def test_non_synthetic_report_blocks_synthetic_wording(api, monkeypatch):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import step1_fixtures
    from engine.hybrid_analysis import engine as ha_engine
    from services import hybrid_analysis

    monkeypatch.setattr(ha_engine, "date", step1_fixtures.FixedDate)
    monkeypatch.setattr(hybrid_analysis, "get_patient_report_history", step1_fixtures.history_loader(3))
    real_report = hybrid_analysis.run_patient_hybrid_analysis(
        db=None, current_user_id=1, patient_profile_id=step1_fixtures.PROFILE, poc=False,
    )
    assert real_report["is_synthetic"] is False
    monkeypatch.setattr(chatbot_context, "run_patient_hybrid_analysis", lambda **kwargs: real_report)

    client, patient, _, state, calls, _, _ = api
    conv = _create(client, patient)
    # Valid non-synthetic answer has NO synthetic disclaimer
    state["next_output"] = LLMReportChatOutput(
        intent="other", is_out_of_scope=False,
        reply="Your LDL is 166 mg/dL on August 24, 2026.",
        reading_view=ReadingView(kind="none"),
    )
    ok_resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "Is my LDL high?"))
    assert ok_resp.status_code == 200, ok_resp.text
    assert ok_resp.json()["synthetic_test_only"] is False
    assert "synthetic" not in ok_resp.json()["assistant_message"]["content"].lower()

    # Hallucinated "synthetic test data" is rejected and replaced with clean non-synthetic fallback
    state["next_output"] = LLMReportChatOutput(
        intent="other", is_out_of_scope=False,
        reply="These are synthetic test data. Your LDL is 166 mg/dL.",
        reading_view=ReadingView(kind="none"),
    )
    bad_resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "Is my LDL high?"))
    assert bad_resp.status_code == 200, bad_resp.text
    content = bad_resp.json()["assistant_message"]["content"]
    assert "synthetic" not in content.lower()
    assert "166 mg/dL" in content
    assert "(should be below 100 mg/dL)" in content
    assert "sample collected" not in content.lower()
    assert "this result is labeled" not in content.lower()
    assert len(calls) == 2


def test_missing_example_loaded_only_when_needed():
    p_single = build_chatbot_system_prompt(frozenset({SINGLE}))
    p_missing = build_chatbot_system_prompt(frozenset({SINGLE}), include_missing_example=True)
    p_fallback = build_chatbot_system_prompt(frozenset())
    assert prompt_safety.chatbot_b_missing_example not in p_single
    assert prompt_safety.chatbot_b_missing_example in p_missing
    assert prompt_safety.chatbot_b_missing_example in p_fallback
    # report-assistant prompt remains unchanged (no chatbot B additions)
    assert prompt_common.chatbot_b_plain_language not in build_report_chat_system_prompt()


def test_precomputed_cutoff_and_previous_comparison(api, monkeypatch, caplog):
    from engine.hybrid_analysis.engine import analyze_reports

    raw_path = Path(__file__).resolve().parents[1] / "engine" / "data" / "input" / "aws_output2_json.json"
    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    raw["reports"] = raw["reports"][:3]
    raw["total_reports"] = 3

    def _run_slice(**kwargs):
        sliced = dict(raw)
        if kwargs.get("start_date") or kwargs.get("end_date"):
            start = kwargs["start_date"].isoformat() if kwargs.get("start_date") else "0000-01-01"
            end = kwargs["end_date"].isoformat() if kwargs.get("end_date") else "9999-12-31"
            sliced["reports"] = [r for r in raw["reports"] if start <= r["sample_collection_date"] <= end]
            sliced["total_reports"] = len(sliced["reports"])
        return analyze_reports(sliced, poc=True, allow_dynamic_synthetic=True)

    monkeypatch.setattr(chatbot_context, "run_patient_hybrid_analysis", _run_slice)
    client, patient, _, state, calls, _, _ = api
    conv = _create(client, patient)

    # Turn 1: "Is my LDL high?" receives precomputed cutoff_difference + change_from_previous
    state["next_output"] = LLMReportChatOutput(
        intent="other",
        is_out_of_scope=False,
        reply=(
            "Yes, it is above the range. Your LDL was 169 mg/dL on November 2, 2026 "
            "(should be below 100 mg/dL; 69 mg/dL above that limit). "
            "It went up by 17 mg/dL from 152 mg/dL on October 19, 2026. "
            "LDL is often called bad cholesterol, as too much can build up in blood vessels. "
            "Ranges are general guide values. "
            "These are synthetic software-test results."
        ),
        reading_view=ReadingView(kind="none"),
        claims=[
            {"claim_type": "reading", "parameter": "ldl_cholesterol", "value": 169, "unit": "mg/dL", "date": "2026-11-02", "is_latest": True},
            {"claim_type": "reference", "parameter": "ldl_cholesterol", "comparator": "<", "value": 100, "unit": "mg/dL", "date": "2026-11-02", "reference_source": "general_desirable"},
            {"claim_type": "difference", "parameter": "ldl_cholesterol", "value": 17, "unit": "mg/dL", "from_date": "2026-10-19", "to_date": "2026-11-02", "direction": "increase"},
        ],
    )
    with caplog.at_level("INFO"):
        r1 = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "Is my LDL high?"))
    assert r1.status_code == 200, r1.text
    _, p1, _ = calls[-1]
    ldl1 = p1["REPORT_CONTEXT"]["parameters"][0]
    assert ldl1["all_readings"][0]["cutoff_difference"] == {
        "operator": "<", "limit": "100", "magnitude": "69",
        "position": "above", "within": False, "source": "app_reference_range",
    }
    assert ldl1["change_from_previous"] == {
        "from_date": "2026-10-19", "to_date": "2026-11-02",
        "signed": "17", "magnitude": "17", "direction": "increased", "percent": "11.18",
    }
    assert "fallback=False" in caplog.text
    assert not chatbot._TECHNICAL_PHRASE_RE.search(r1.json()["assistant_message"]["content"])

    # Turn 2: "And what about the previous one?" keeps Oct 19 as primary + attaches latest_reading & change_to_latest
    caplog.clear()
    state["next_output"] = LLMReportChatOutput(
        intent="other",
        is_out_of_scope=False,
        reply=(
            "Your previous LDL was 152 mg/dL on October 19, 2026 (should be below 100 mg/dL; 52 mg/dL above that limit). "
            "Your latest LDL on November 2, 2026 was 169 mg/dL, so it went up by 17 mg/dL. "
            "Ranges are general guide values. "
            "These are synthetic software-test results."
        ),
        reading_view=ReadingView(kind="none"),
        claims=[
            {"claim_type": "reading", "parameter": "ldl_cholesterol", "value": 152, "unit": "mg/dL", "date": "2026-10-19"},
            {"claim_type": "reading", "parameter": "ldl_cholesterol", "value": 169, "unit": "mg/dL", "date": "2026-11-02", "is_latest": True},
            {"claim_type": "difference", "parameter": "ldl_cholesterol", "value": 17, "unit": "mg/dL", "from_date": "2026-10-19", "to_date": "2026-11-02", "direction": "increase"},
        ],
    )
    with caplog.at_level("INFO"):
        r2 = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "And what about the previous one?"))
    assert r2.status_code == 200, r2.text
    _, p2, _ = calls[-1]
    ldl2 = p2["REPORT_CONTEXT"]["parameters"][0]
    assert len(ldl2["all_readings"]) == 1
    assert ldl2["all_readings"][0]["date"] == "2026-10-19"
    assert ldl2["all_readings"][0]["report_label"] == "Document 2"
    assert ldl2["all_readings"][0]["cutoff_difference"] == {
        "operator": "<", "limit": "100", "magnitude": "52",
        "position": "above", "within": False, "source": "app_reference_range",
    }
    assert ldl2["latest_reading"]["date"] == "2026-11-02"
    assert ldl2["latest_reading"]["value"] == "169"
    assert ldl2["latest_reading"]["report_label"] == "Document 3"
    assert ldl2["latest_reading"]["cutoff_difference"]["magnitude"] == "69"
    assert ldl2["change_to_latest"] == {
        "from_date": "2026-10-19", "to_date": "2026-11-02",
        "signed": "17", "magnitude": "17", "direction": "increased", "percent": "11.18",
    }
    assert "latest_reading" in p2["REPORT_CONTEXT"]["scope_guidance"]
    assert "change_to_latest" in p2["REPORT_CONTEXT"]["scope_guidance"]
    assert "fallback=False" in caplog.text


def test_ratio_empty_unit_lab_range_accepted_and_mg_dl_rejected(api, monkeypatch):
    from engine.hybrid_analysis.engine import analyze_reports

    raw_path = Path(__file__).resolve().parents[1] / "engine" / "data" / "input" / "aws_output2_json.json"
    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    raw["reports"] = raw["reports"][:3]
    raw["total_reports"] = 3
    report = analyze_reports(raw, poc=True, allow_dynamic_synthetic=True)
    monkeypatch.setattr(chatbot_context, "run_patient_hybrid_analysis", lambda **kwargs: report)

    client, patient, _, state, calls, _, _ = api
    conv = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="complete",
        is_out_of_scope=False,
        reply="Your latest cholesterol report is from November 2, 2026. These are synthetic software-test results.",
        reading_view=ReadingView(kind="all"),
    )
    resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "Show all my latest readings"))
    assert resp.status_code == 200, resp.text
    _, payload, _ = calls[-1]
    by_id = {p["parameter"]: p for p in payload["REPORT_CONTEXT"]["parameters"]}
    for ratio_id, limit in (("total_cholesterol_hdl_ratio", "5.0"), ("ldl_hdl_ratio", "2.28")):
        row = by_id[ratio_id]["all_readings"][0]
        assert row["laboratory_reference_status"] == "reported_range_available"
        assert row["label_range_source"] == "laboratory_reference_range"
        assert row["cutoff_difference"]["source"] == "laboratory_reference_range"
        assert row["cutoff_difference"]["limit"] == limit
    for conc_id in ("total_cholesterol", "ldl_cholesterol", "hdl_cholesterol", "triglycerides", "non_hdl_cholesterol"):
        row = by_id[conc_id]["all_readings"][0]
        assert row["laboratory_reference_status"] == "unit_unknown"
        assert row["label_range_source"] == "app_reference_range"
        assert row["cutoff_difference"]["source"] == "app_reference_range"
    content = resp.json()["assistant_message"]["content"]
    assert "**Total Cholesterol/HDL Ratio:** 6.3 (should be below 5.0)" in content
    assert "**LDL/HDL Ratio:** 4.3 (should be below 2.28)" in content
    assert "**Bad Cholesterol (LDL):** 169 (should be below 100)" in content
    assert "Some ranges are general guide values." in content
    assert not chatbot._TECHNICAL_PHRASE_RE.search(content)


@pytest.mark.parametrize(
    "pid,name,val,unit,cfg,status,cls_label,question,expected_start",
    [
        ("ldl_cholesterol", "LDL Cholesterol", "169", "mg/dL", "<100 mg/dL", "high", "High", "Is my LDL high?", "Yes, your LDL is high. It was 169 mg/dL on November 2, 2026 (should be below 100 mg/dL)."),
        ("ldl_cholesterol", "LDL Cholesterol", "152", "mg/dL", "<100 mg/dL", "high", "Borderline High", "Is my LDL high?", "No, your LDL is borderline high. It was 152 mg/dL on November 2, 2026 (should be below 100 mg/dL)."),
        ("ldl_cholesterol", "LDL Cholesterol", "92", "mg/dL", "<100 mg/dL", "normal", "Desirable", "Is my LDL high?", "No, your LDL is desirable. It was 92 mg/dL on November 2, 2026 (should be below 100 mg/dL)."),
        ("hdl_cholesterol", "HDL Cholesterol", "39", "mg/dL", ">=40 mg/dL", "low", "Low", "Is my HDL low?", "Yes, your HDL is low. It was 39 mg/dL on November 2, 2026 (should be at least 40 mg/dL)."),
        ("hdl_cholesterol", "HDL Cholesterol", "45", "mg/dL", ">=40 mg/dL", "normal", "Acceptable", "Is my HDL normal?", "Yes, your HDL is acceptable. It was 45 mg/dL on November 2, 2026 (should be at least 40 mg/dL)."),
        ("ldl_cholesterol", "LDL Cholesterol", "169", "mg/dL", "<100 mg/dL", "high", "High", "What is my LDL?", "Your LDL is high. It was 169 mg/dL on November 2, 2026 (should be below 100 mg/dL)."),
    ],
)
def test_single_value_plain_wording_variants(pid, name, val, unit, cfg, status, cls_label, question, expected_start):
    context = {
        "is_synthetic": False,
        "profile_context": {"relationship": "self", "is_linked_to_current_user": True},
        "latest_report_status": {"date": "2026-11-02", "chronology_uncertain": False, "report_label": "Document 3"},
        "reports_by_date": [{"date": "2026-11-02"}],
        "parameters": [
            {
                "parameter": pid,
                "display_name": name,
                "unit": unit,
                "is_dimensionless_ratio": False,
                "configured_desirable_range": cfg,
                "all_readings": [
                    {
                        "date": "2026-11-02",
                        "date_basis": "sample_collection_date",
                        "report_label": "Document 3",
                        "value": val,
                        "unit": unit,
                        "laboratory_reference_status": "unit_unknown",
                        "reported_status": status,
                        "classification": cls_label,
                    }
                ],
            }
        ],
    }
    text = chatbot._plain_detailed_fallback(question, context, history_objs=[])
    assert text is not None
    assert text.startswith(expected_start)
    assert "sample collected" not in text.lower()
    assert "this result is labeled" not in text.lower()
    assert text.endswith("Ranges are general guide values.")
    assert not chatbot._TECHNICAL_PHRASE_RE.search(text)


def test_family_profile_guidance_sent_to_model(api, monkeypatch):
    client, patient, _, state, calls, _, _ = api
    real_prepare = chatbot._prepare_conversation

    def _father_prepare(db, user_id, request):
        poc, turn_count, history, _ = real_prepare(db, user_id, request)
        return poc, turn_count, history, {"relationship": "father", "is_linked_to_current_user": False}

    monkeypatch.setattr(chatbot, "_prepare_conversation", _father_prepare)
    conv = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="other", is_out_of_scope=False,
        reply="Your father's HDL was 42 mg/dL. These are synthetic software-test results.",
        reading_view=ReadingView(kind="none"),
    )
    resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "Show my HDL across all reports."))
    assert resp.status_code == 200, resp.text
    _, payload, prompt = calls[-1]
    assert "Do NOT ask \"is this for you or your father?\"" in prompt
    assert "profile_guidance" in payload["REPORT_CONTEXT"]
    assert "your father's" in payload["REPORT_CONTEXT"]["profile_guidance"]
    assert "Do NOT ask 'is this for you or your father?'" in payload["REPORT_CONTEXT"]["profile_guidance"]


def test_structured_lab_range_formats_messy_hdl_text():
    context = {
        "is_synthetic": False,
        "profile_context": {"relationship": "father", "is_linked_to_current_user": False},
        "latest_report_status": {"date": "2026-11-24", "chronology_uncertain": False, "report_label": "Document 6"},
        "reports_by_date": [{"date": "2026-11-24"}],
        "parameters": [
            {
                "parameter": "total_cholesterol",
                "display_name": "Total Cholesterol",
                "unit": "mg/dL",
                "is_dimensionless_ratio": False,
                "all_readings": [{
                    "date": "2026-11-24", "report_label": "Document 6", "value": "231", "unit": "mg/dL",
                    "laboratory_reference_status": "reported_range_available",
                    "laboratory_reference_range": "< 200",
                    "laboratory_reference_ranges": [{"text": "< 200", "comparator": "<", "low": None, "high": 200, "unit": "mg/dL"}],
                    "reported_status": "high", "classification": "Borderline High",
                }],
            },
            {
                "parameter": "hdl_cholesterol",
                "display_name": "HDL Cholesterol",
                "unit": "mg/dL",
                "is_dimensionless_ratio": False,
                "all_readings": [{
                    "date": "2026-11-24", "report_label": "Document 6", "value": "42", "unit": "mg/dL",
                    "laboratory_reference_status": "reported_range_available",
                    "laboratory_reference_range": "> or = 40",
                    "laboratory_reference_ranges": [{"text": "> or = 40", "comparator": ">=", "low": 40, "high": None, "unit": "mg/dL"}],
                    "reported_status": "unknown", "classification": "Acceptable",
                }],
            },
        ],
    }
    text = chatbot._format_chatbot_readings(context, ReadingView(kind="all"))
    assert text is not None
    assert "normal range unavailable" not in text.lower()
    assert "**Good Cholesterol (HDL):** 42 (should be at least 40)" in text
    assert "**Total Cholesterol:** 231 (should be below 200)" in text
    assert "general guide values" not in text.lower()


def test_heart_attack_prediction_fixed_reply_zero_model_calls(api):
    client, patient, _, _, calls, _, _ = api
    conv = _create(client, patient)
    resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "Will I get a heart attack?"))
    assert resp.status_code == 200, resp.text
    assert len(calls) == 0
    content = resp.json()["assistant_message"]["content"]
    assert "cannot predict" in content.lower()
    assert "doctor" in content.lower()
    assert "overall risk" in content.lower()

    # Emergency still takes precedence over heart-attack prediction
    em = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "I have chest pain, will I get a heart attack?"))
    assert em.status_code == 200 and em.json()["assistant_message"]["answer_kind"] == "urgent"
    assert len(calls) == 0


def test_distance_from_limit_included_in_fallback():
    context = {
        "is_synthetic": False,
        "profile_context": {"relationship": "father", "is_linked_to_current_user": False},
        "latest_report_status": {"date": "2026-11-24", "chronology_uncertain": False, "report_label": "Document 6"},
        "reports_by_date": [{"date": "2026-11-24"}],
        "parameters": [
            {
                "parameter": "ldl_cholesterol",
                "display_name": "LDL Cholesterol",
                "unit": "mg/dL",
                "is_dimensionless_ratio": False,
                "configured_desirable_range": "<100 mg/dL",
                "all_readings": [{
                    "date": "2026-11-24", "report_label": "Document 6", "value": "149", "unit": "mg/dL",
                    "laboratory_reference_status": "reported_range_available",
                    "laboratory_reference_range": "< 100",
                    "reported_status": "high", "classification": "Borderline High",
                }],
            }
        ],
    }
    text = chatbot._plain_detailed_fallback(
        "What is LDL, and how far is mine from the limit?", context, history_objs=[],
    )
    assert text is not None
    assert "149 mg/dL" in text
    assert "49 mg/dL above the limit" in text
    assert "below 100 mg/dL" in text


def test_reply_cleanup_and_no_duplicate_comparison_intro(api):
    assert chatbot._clean_chatbot_reply("its range is should be below 100 mg/dL.") == "its range is below 100 mg/dL."
    assert chatbot._clean_chatbot_reply("The lab range is should be below 100 mg/dL.") == "The lab range is below 100 mg/dL."
    assert chatbot._clean_chatbot_reply("The lab reports it as high (Borderline High).") == "The lab reports it as borderline high."

    client, patient, _, state, calls, _, _ = api
    conv = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="comparison",
        is_out_of_scope=False,
        reply="Here is how your cholesterol results changed between the two sample dates.",
        reading_view=ReadingView(kind="compare"),
    )
    resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "What changed since my last report?"))
    assert resp.status_code == 200, resp.text
    content = resp.json()["assistant_message"]["content"]
    assert content.count("Here is what changed") == 1
    assert "Here is how your cholesterol results changed" not in content


def test_first_vs_latest_and_getting_better_on_six_report_values():
    dates = ["2026-06-24", "2026-07-24", "2026-08-24", "2026-09-24", "2026-10-24", "2026-11-24"]
    series = {
        "total_cholesterol": ("Total Cholesterol", "mg/dL", False, [254, 247, 251, 239, 242, 231]),
        "ldl_cholesterol": ("LDL Cholesterol", "mg/dL", False, [170, 164, 166, 157, 158, 149]),
        "hdl_cholesterol": ("HDL Cholesterol", "mg/dL", False, [38, 39, 38, 40, 41, 42]),
        "triglycerides": ("Triglycerides", "mg/dL", False, [232, 221, 236, 209, 214, 198]),
        "non_hdl_cholesterol": ("Non-HDL Cholesterol", "mg/dL", False, [216, 208, 213, 199, 201, 189]),
        "total_cholesterol_hdl_ratio": ("TC/HDL Ratio", "Ratio", True, [6.7, 6.3, 6.6, 6.0, 5.9, 5.5]),
        "ldl_hdl_ratio": ("LDL/HDL Ratio", "Ratio", True, [4.5, 4.2, 4.4, 3.9, 3.9, 3.5]),
    }
    base_ctx = {
        "is_synthetic": False,
        "profile_context": {"relationship": "father", "is_linked_to_current_user": False},
        "latest_report_status": {"date": "2026-11-24", "chronology_uncertain": False, "report_label": "Document 6"},
        "reports_by_date": [{"date": d} for d in dates],
        "descriptive_allowed": True,
        "parameters": [
            {
                "parameter": pid,
                "display_name": name,
                "unit": unit,
                "is_dimensionless_ratio": is_ratio,
                "descriptive": {"available": True},
                "all_readings": [
                    {"date": d, "report_label": f"Document {i}", "value": str(v), "unit": unit}
                    for i, (d, v) in enumerate(zip(dates, vals), 1)
                ],
            }
            for pid, (name, unit, is_ratio, vals) in series.items()
        ],
    }

    # 1. Q8: first-vs-latest says ONLY "went down" / "went up" from X to Y (never "at each observation")
    from services.report_chat_validation import validate_report_chat_output

    ctx_q8 = {**base_ctx, "requested_scope": "selected_reports", "comparison_dates": ["2026-06-24", "2026-11-24"]}
    q8 = chatbot._format_chatbot_readings(ctx_q8, ReadingView(kind="compare"))
    assert q8 is not None
    assert "at each observation" not in q8.lower()
    assert "**Total Cholesterol:** went down from 254 to 231 mg/dL." in q8
    assert "**Bad Cholesterol (LDL):** went down from 170 to 149 mg/dL." in q8
    assert "**Good Cholesterol (HDL):** went up from 38 to 42 mg/dL." in q8
    assert "**Triglycerides:** went down from 232 to 198 mg/dL." in q8
    assert "**Non-HDL Cholesterol:** went down from 216 to 189 mg/dL." in q8
    assert "**Total Cholesterol/HDL Ratio:** went down from 6.7 to 5.5." in q8
    assert "**LDL/HDL Ratio:** went down from 4.5 to 3.5." in q8
    q8_check = validate_report_chat_output(
        reply=q8, claims=[], chat_context=ctx_q8,
        message="Compare my first and latest reports.", history=[], check_unsafe_advice=True,
    )
    assert q8_check.is_valid, q8_check.failure_categories

    # 2. Q12: "Is my cholesterol getting better?" ignores prior September month and uses all 6 reports
    from services.report_intent_router import ReportIntent
    prior_sep_route = ReportIntent(
        intent="mixed",
        modules=frozenset({"multiple_report", "general_medical"}),
        scope="selected_reports",
        parameters=(),
        months=(9,),
        dates=("2026-09-24",),
        used_history=True,
        ambiguous=False,
        clarification="",
        reason="recent user topic",
        metadata=False,
        period="",
        requested_count=0,
    )
    refined = chatbot._refine_comparison_scope("Is my cholesterol getting better? Explain simply.", prior_sep_route)
    assert refined.scope == "all_reports"
    assert refined.dates == ()
    assert refined.months == ()
    assert refined.used_history is False

    ctx_q12 = {**base_ctx, "requested_scope": "all_reports", "comparison_dates": dates}
    q12 = chatbot._format_chatbot_readings(ctx_q12, ReadingView(kind="compare"))
    assert q12 is not None
    assert "across all 6 reports from June 24, 2026 to November 24, 2026" in q12
    assert "at each observation" not in q12.lower()
    assert "(varied in between)." in q12
    assert "Some results went up and down in between" in q12
    assert "**Bad Cholesterol (LDL):** went down from 170 to 149 mg/dL (varied in between)." in q12
    assert "**Good Cholesterol (HDL):** went up from 38 to 42 mg/dL (varied in between)." in q12
    q12_check = validate_report_chat_output(
        reply=q12, claims=[], chat_context=ctx_q12,
        message="Is my cholesterol getting better? Explain simply.", history=[], check_unsafe_advice=True,
    )
    assert q12_check.is_valid, q12_check.failure_categories


def test_prefixed_lab_range_desirable_normalized_and_passes_validation():
    from services.report_chat_validation import validate_report_chat_output
    from schemas.report_chat import LLMReportClaim

    report = {
        "parameter_analysis": [
            {
                "parameter": "total_cholesterol",
                "historical_readings": [
                    {
                        "date": "2026-09-24",
                        "value": 239,
                        "laboratory_reference_status": "reported_range_available",
                        "laboratory_reference_range": "Desirable: < 200",
                        "laboratory_reference_ranges": [
                            {"text": "Desirable: < 200", "comparator": "<", "low": None, "high": 200, "unit": "mg/dL"}
                        ],
                    }
                ],
            }
        ]
    }
    ctx = {
        "is_synthetic": False,
        "profile_context": {"relationship": "father", "is_linked_to_current_user": False},
        "latest_report_status": {"date": "2026-09-24", "chronology_uncertain": False, "report_label": "Document 4"},
        "reports_by_date": [{"date": "2026-09-24"}],
        "parameters": [
            {
                "parameter": "total_cholesterol",
                "display_name": "Total Cholesterol",
                "unit": "mg/dL",
                "is_dimensionless_ratio": False,
                "all_readings": [
                    {
                        "date": "2026-09-24",
                        "report_label": "Document 4",
                        "value": "239",
                        "unit": "mg/dL",
                        "laboratory_reference_status": "reported_range_available",
                        "laboratory_reference_range": "Desirable: < 200",
                        "reported_status": "high",
                        "classification": "Borderline High",
                    }
                ],
            }
        ],
    }
    chatbot._attach_structured_lab_ranges(ctx, report)
    row = ctx["parameters"][0]["all_readings"][0]
    assert row["laboratory_reference_range"] == "< 200"
    assert row["laboratory_reference_range_raw"] == "Desirable: < 200"

    res = validate_report_chat_output(
        reply="Your father's total cholesterol was 239 mg/dL on September 24, 2026 (should be below 200 mg/dL).",
        claims=[
            LLMReportClaim(claim_type="reading", parameter="total_cholesterol", value=239, unit="mg/dL", date="2026-09-24"),
            LLMReportClaim(claim_type="reference", parameter="total_cholesterol", comparator="<", value=200, unit="mg/dL", date="2026-09-24", reference_source="laboratory"),
        ],
        chat_context=ctx,
        message="What was my total cholesterol in September?",
        history=[],
        check_unsafe_advice=True,
    )
    assert res.is_valid, res.failure_categories


def test_q5_q19_q20_q24_and_no_extra_compare_intro(api):
    from services.report_intent_router import ReportIntent
    from types import SimpleNamespace

    dates = ["2026-06-24", "2026-07-24", "2026-08-24", "2026-09-24", "2026-10-24", "2026-11-24"]
    ctx = {
        "is_synthetic": False,
        "profile_context": {"relationship": "father", "is_linked_to_current_user": False},
        "latest_report_status": {"date": "2026-11-24", "chronology_uncertain": False, "report_label": "Document 6"},
        "reports_by_date": [{"date": d} for d in dates],
        "descriptive_allowed": True,
        "parameters": [
            {
                "parameter": "total_cholesterol", "display_name": "Total Cholesterol", "unit": "mg/dL",
                "is_dimensionless_ratio": False, "configured_desirable_range": "<200 mg/dL",
                "descriptive": {"available": True},
                "all_readings": [{"date": "2026-11-24", "report_label": "Document 6", "value": "231", "unit": "mg/dL",
                                  "laboratory_reference_status": "reported_range_available",
                                  "laboratory_reference_range": "< 200", "reported_status": "high", "classification": "Borderline High"}],
            },
            {
                "parameter": "ldl_cholesterol", "display_name": "LDL Cholesterol", "unit": "mg/dL",
                "is_dimensionless_ratio": False, "configured_desirable_range": "<100 mg/dL",
                "descriptive": {"available": True},
                "all_readings": [
                    {"date": "2026-06-24", "report_label": "Document 1", "value": "170", "unit": "mg/dL",
                     "laboratory_reference_status": "reported_range_available", "laboratory_reference_range": "< 100",
                     "reported_status": "high", "classification": "High"},
                    {"date": "2026-11-24", "report_label": "Document 6", "value": "149", "unit": "mg/dL",
                     "laboratory_reference_status": "reported_range_available", "laboratory_reference_range": "< 100",
                     "reported_status": "high", "classification": "Borderline High"},
                ],
            },
            {
                "parameter": "hdl_cholesterol", "display_name": "HDL Cholesterol", "unit": "mg/dL",
                "is_dimensionless_ratio": False, "configured_desirable_range": ">=40 mg/dL",
                "descriptive": {"available": True},
                "all_readings": [{"date": "2026-11-24", "report_label": "Document 6", "value": "42", "unit": "mg/dL",
                                  "laboratory_reference_status": "reported_range_available",
                                  "laboratory_reference_range": ">= 40", "reported_status": "unknown", "classification": "Acceptable"}],
            },
        ],
    }

    # 1. Q5: "What should it be?" resets Oct 24 to latest_report and keeps LDL from history
    q5_route = ReportIntent(
        intent="single", modules=frozenset({SINGLE}), scope="specific_report", parameters=(),
        months=(), dates=("2026-10-24",), used_history=True, ambiguous=False, clarification="",
        reason="recent user topic", metadata=False, period="", requested_count=0,
    )
    h5 = [SimpleNamespace(role="user", content="Is my LDL high?"), SimpleNamespace(role="assistant", content="Yes.")]
    q5_carried = chatbot._carry_prior_parameter("What should it be?", q5_route, ctx, h5)
    q5_refined = chatbot._refine_comparison_scope("What should it be?", q5_carried, ctx)
    assert q5_refined.parameters == ("ldl_cholesterol",)
    assert q5_refined.scope == "latest_report"
    assert q5_refined.dates == ()

    # 2. Q19: "Which results are still high in my latest report?" excludes normal/Acceptable HDL
    q19_text = chatbot._format_chatbot_readings(
        ctx, ReadingView(kind="all"), question="Which results are still high in my latest report?",
    )
    assert q19_text is not None
    assert "Total Cholesterol" in q19_text and "231" in q19_text
    assert "LDL" in q19_text and "149" in q19_text
    assert "HDL" not in q19_text and "42" not in q19_text

    # 3. Q20: "How much has my LDL come down since June?" compares June 170 -> Nov 149 (down 21 mg/dL)
    q20_route = ReportIntent(
        intent="single", modules=frozenset({SINGLE}), scope="specific_report", parameters=("ldl_cholesterol",),
        months=(6,), dates=("2026-06-24",), used_history=False, ambiguous=False, clarification="",
        reason="explicit question", metadata=False, period="", requested_count=0,
    )
    q20_refined = chatbot._refine_comparison_scope("How much has my LDL come down since June?", q20_route, ctx)
    assert q20_refined.scope == "selected_reports"
    assert q20_refined.dates == ("2026-06-24", "2026-11-24")
    assert MULTI in q20_refined.modules
    ctx_q20 = {**ctx, "requested_scope": "selected_reports", "comparison_dates": ["2026-06-24", "2026-11-24"]}
    q20_text = chatbot._format_chatbot_readings(ctx_q20, ReadingView(kind="compare", parameters=["ldl_cholesterol"]))
    assert q20_text is not None and "went down from 170 to 149 mg/dL (down 21 mg/dL)." in q20_text

    # 4. Q24: "I am scared. Is this serious?" clears prior parameter and calm fallback lists all out-of-range
    q24_route = ReportIntent(
        intent="single", modules=frozenset({SINGLE}), scope="latest_report", parameters=("triglycerides",),
        months=(), dates=(), used_history=True, ambiguous=False, clarification="",
        reason="recent user topic", metadata=False, period="", requested_count=0,
    )
    q24_refined = chatbot._refine_comparison_scope("I am scared. Is this serious?", q24_route, ctx)
    assert q24_refined.parameters == ()
    assert q24_refined.used_history is False
    worry = chatbot._plain_worry_summary(ctx)
    assert worry is not None
    assert "understandable to feel worried" in worry.lower()
    assert "Total Cholesterol" in worry and "LDL" in worry
    assert "HDL" not in worry
    assert "doctor" in worry.lower()

    # 5. Extra intro line before comparison lists is removed
    client, patient, _, state, _, _, _ = api
    conv = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="comparison",
        is_out_of_scope=False,
        reply="Your cholesterol readings are shown here.",
        reading_view=ReadingView(kind="compare", parameters=["ldl_cholesterol"]),
    )
    r = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "Show my LDL across all reports."))
    assert r.status_code == 200, r.text
    assert "are shown here" not in r.json()["assistant_message"]["content"].lower()


def test_technical_phrases_blocked_in_model_reply(api, caplog):
    client, patient, _, state, calls, _, _ = api
    conv = _create(client, patient)
    state["next_output"] = LLMReportChatOutput(
        intent="other",
        is_out_of_scope=False,
        reply=(
            "Your LDL was 169 mg/dL. The lab range could not be used because its unit is missing, "
            "so this uses the app's reference range (<100 mg/dL). These are synthetic software-test results."
        ),
        reading_view=ReadingView(kind="none"),
    )
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        resp = client.post("/api/v1/chatbot/message", json=_request(patient, conv, "Is my LDL high?"))
    assert resp.status_code == 200, resp.text
    assert len(calls) == 1
    content = resp.json()["assistant_message"]["content"]
    assert not chatbot._TECHNICAL_PHRASE_RE.search(content)
    for forbidden in (
        "missing its unit",
        "unit is missing",
        "unit was unknown",
        "app's reference range",
        "lab range could not be used",
        "internal check",
        "unit_unknown",
    ):
        assert forbidden not in content.lower()
    assert "Ranges are general guide values." in content
    turn_logs = [rec.getMessage() for rec in caplog.records if "CHATBOT_TURN" in rec.getMessage()]
    assert len(turn_logs) == 1
    assert "technical_jargon" in turn_logs[0]
    assert "range_notes=" in turn_logs[0] and "ldl_cholesterol:unit_unknown" in turn_logs[0]
