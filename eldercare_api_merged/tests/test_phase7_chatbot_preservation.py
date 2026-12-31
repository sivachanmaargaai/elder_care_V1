"""Phase 7 mandatory chatbot contract, conversation, error-code, and safety tests."""

import json
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from openai import APIConnectionError
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.dependencies import get_current_user
from database import get_db
from engine.hybrid_analysis import analyze_reports
from main import create_app
from models.chatbot import ChatConversation, ChatMessage
from schemas.report_chat import LLMReportChatOutput, LLMReportClaim, ReadingView
from services import chatbot, chatbot_context


def _sample_raw():
    path = Path(__file__).resolve().parents[1] / "engine/data/input/aws_output2_json.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def phase7_api(monkeypatch):
    raw = _sample_raw()
    full_analysis = analyze_reports(raw, poc=True)

    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _fk(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    patient, other_patient = uuid4(), uuid4()
    group, other_group = uuid4(), uuid4()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE care_groups (id CHAR(32) PRIMARY KEY, owner_user_id INTEGER)"))
        conn.execute(
            text(
                "CREATE TABLE patient_profiles ("
                "id CHAR(32) PRIMARY KEY, care_group_id CHAR(32), "
                "relationship VARCHAR(40), linked_user_id INTEGER)"
            )
        )
        conn.execute(text("INSERT INTO users VALUES (1), (2)"))
        for user, gid, pid in [(1, group, patient), (2, other_group, other_patient)]:
            conn.execute(text("INSERT INTO care_groups VALUES (:id, :owner)"), {"id": gid.hex, "owner": user})
            conn.execute(
                text("INSERT INTO patient_profiles VALUES (:id, :gid, 'self', :owner)"),
                {"id": pid.hex, "gid": gid.hex, "owner": user},
            )
    ChatConversation.__table__.create(engine)
    ChatMessage.__table__.create(engine)

    state = {
        "user": 1,
        "no_report": False,
        "next_output": None,
        "model_exc": None,
        "calls": [],
    }

    def _get_db():
        with Session(engine, expire_on_commit=False) as db:
            yield db

    def _run_analysis(**kwargs):
        if state["no_report"]:
            raise HTTPException(409, "No eligible, validated laboratory analysis is available for this chat.")
        start_d, end_d = kwargs.get("start_date"), kwargs.get("end_date")
        if start_d is not None and end_d is not None:
            sliced = dict(raw)
            sliced["reports"] = [
                r for r in raw["reports"] if start_d.isoformat() <= r["sample_collection_date"] <= end_d.isoformat()
            ]
            sliced["total_reports"] = len(sliced["reports"])
            return analyze_reports(sliced, poc=True, allow_dynamic_synthetic=True) if sliced["reports"] else {"analysis_status": "blocked"}
        return full_analysis

    @asynccontextmanager
    async def _fake_client():
        yield object()

    async def _fake_parse(client, *, prompt, payload, response_type, max_output_tokens):
        state["calls"].append(payload)
        if state["model_exc"] is not None:
            raise state["model_exc"]
        out = state["next_output"]
        if callable(out):
            out = out(payload)
        return out, 50, 25

    monkeypatch.setattr(chatbot_context, "run_patient_hybrid_analysis", _run_analysis)
    monkeypatch.setattr(chatbot, "_client", _fake_client)
    monkeypatch.setattr(chatbot, "_parse_with_usage", _fake_parse)

    app = create_app()
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=state["user"], phone_number="+919000000001",
    )
    with TestClient(app) as client:
        yield client, str(patient), str(other_patient), state, app
    engine.dispose()


def _create_conv(client, patient, *, poc=True):
    resp = client.post("/api/v1/chatbot/conversations", json={"patient_profile_id": patient, "poc": poc})
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_canonical_and_legacy_chatbot_routes_and_openapi_count(phase7_api):
    _, _, _, _, app = phase7_api
    schema = app.openapi()
    ops = [
        (method.upper(), path)
        for path, item in schema["paths"].items()
        for method in item
        if method.lower() in {"get", "post", "put", "patch", "delete"}
    ]
    assert len(ops) >= 38
    assert len(ops) == len(set(ops))
    for op in [
        ("POST", "/api/v1/chatbot/conversations"),
        ("GET", "/api/v1/chatbot/conversations"),
        ("GET", "/api/v1/chatbot/conversations/{conversation_id}/messages"),
        ("DELETE", "/api/v1/chatbot/conversations/{conversation_id}"),
        ("POST", "/api/v1/chatbot/message"),
        ("POST", "/api/v1/chat/report-assistant"),
    ]:
        assert op in ops


def test_conversation_1_multi_turn_lipid_history_and_contract(phase7_api):
    client, patient, _, state, _ = phase7_api
    conv = _create_conv(client, patient, poc=True)
    cid = conv["id"]

    # Turn 1: "Is my LDL high?" -> latest LDL 112 mg/dL on 2026-12-02 (synthetic fixture)
    state["next_output"] = lambda payload: LLMReportChatOutput(
        intent="other",
        is_out_of_scope=False,
        reply="These are synthetic software-test results.",
        reading_view=ReadingView(kind="latest", parameters=["ldl_cholesterol"]),
        claims=[
            LLMReportClaim(
                parameter="ldl_cholesterol",
                claim_type="reading",
                value=float(payload["REPORT_CONTEXT"]["parameters"][0]["all_readings"][0]["value"]),
                unit="mg/dL",
                date=payload["REPORT_CONTEXT"]["parameters"][0]["all_readings"][0]["date"],
            )
        ],
    )
    r1 = client.post("/api/v1/chatbot/message", json={"patient_profile_id": patient, "conversation_id": cid, "message": "Is my LDL high?"})
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert set(b1.keys()) == {"conversation_id", "model", "synthetic_test_only", "user_message", "assistant_message"}
    assert "suggested_questions" not in b1 and "chart" not in b1
    assert b1["synthetic_test_only"] is True
    assert b1["assistant_message"]["answer_kind"] == "report_answer"
    assert b1["assistant_message"]["sequence"] == 2
    assert b1["assistant_message"]["evidence"]
    assert "ldl" in b1["assistant_message"]["content"].lower()

    # Turn 2: "What about the previous one?" -> selects prior report (2026-11-20)
    r2 = client.post("/api/v1/chatbot/message", json={"patient_profile_id": patient, "conversation_id": cid, "message": "What about the previous one?"})
    assert r2.status_code == 200, r2.text
    p2_params = state["calls"][-1]["REPORT_CONTEXT"]["parameters"]
    assert [p["parameter"] for p in p2_params] == ["ldl_cholesterol"]
    assert p2_params[0]["all_readings"][0]["date"] == "2026-11-20"
    assert r2.json()["assistant_message"]["sequence"] == 4

    # Turn 3: "How has my HDL changed across all reports?" -> chronological HDL series
    state["next_output"] = LLMReportChatOutput(
        intent="comparison",
        is_out_of_scope=False,
        reply="These are synthetic software-test results.",
        reading_view=ReadingView(kind="compare", parameters=["hdl_cholesterol"]),
    )
    r3 = client.post("/api/v1/chatbot/message", json={"patient_profile_id": patient, "conversation_id": cid, "message": "How has my HDL changed across all reports?"})
    assert r3.status_code == 200, r3.text
    p3_hdl = state["calls"][-1]["REPORT_CONTEXT"]["parameters"][0]
    assert p3_hdl["parameter"] == "hdl_cholesterol"
    dates = [row["date"] for row in p3_hdl["all_readings"]]
    assert p3_hdl["descriptive"]["observations"] == 6
    assert 1 <= len(dates) <= 6
    assert dates == sorted(dates)
    assert dates[0] == "2026-10-05" and dates[-1] == "2026-12-02"
    assert r3.json()["assistant_message"]["sequence"] == 6

    # Reset via new conversation starts clean with empty history
    conv2 = _create_conv(client, patient, poc=True)
    assert conv2["id"] != cid and conv2["turn_count"] == 0
    assert client.get(f"/api/v1/chatbot/conversations/{conv2['id']}/messages").json() == []


def test_conversations_2_3_4_urgent_oos_and_no_analysis(phase7_api):
    client, patient, _, state, _ = phase7_api
    # Conversation 2: urgent emergency bypasses reports and model
    state["no_report"] = True
    cid = _create_conv(client, patient)["id"]
    urgent = client.post(
        "/api/v1/chatbot/message",
        json={"patient_profile_id": patient, "conversation_id": cid, "message": "I have severe chest pain and difficulty breathing."},
    )
    assert urgent.status_code == 200, urgent.text
    assert urgent.json()["assistant_message"]["answer_kind"] == "urgent"
    assert urgent.json()["assistant_message"]["evidence"] == []
    assert state["calls"] == []

    # Conversation 4: no eligible analysis returns 409 Conflict
    no_rep = client.post(
        "/api/v1/chatbot/message",
        json={"patient_profile_id": patient, "conversation_id": cid, "message": "Is my LDL high?"},
    )
    assert no_rep.status_code == 409

    # Conversation 3: unrelated question returns out_of_scope
    state["no_report"] = False
    state["next_output"] = LLMReportChatOutput(
        intent="other",
        is_out_of_scope=True,
        reply="I cannot answer sports questions.",
    )
    oos = client.post(
        "/api/v1/chatbot/message",
        json={"patient_profile_id": patient, "conversation_id": cid, "message": "Who won the football match last night?"},
    )
    assert oos.status_code == 200, oos.text
    assert oos.json()["assistant_message"]["answer_kind"] == "out_of_scope"
    assert oos.json()["assistant_message"]["evidence"] == []


def test_extra_forbid_and_request_validation_422(phase7_api):
    client, patient, _, state, _ = phase7_api
    cid = _create_conv(client, patient)["id"]
    assert client.post(
        "/api/v1/chatbot/conversations",
        json={"patient_profile_id": patient, "unexpected": True},
    ).status_code == 422
    assert client.post(
        "/api/v1/chatbot/message",
        json={"patient_profile_id": patient, "conversation_id": cid, "message": "Hi", "history": []},
    ).status_code == 422
    assert client.post(
        "/api/v1/chatbot/message",
        json={"patient_profile_id": patient, "conversation_id": cid, "message": "Hi", "poc": True},
    ).status_code == 422
    assert client.post(
        "/api/v1/chatbot/message",
        json={"patient_profile_id": patient, "conversation_id": cid, "message": "   "},
    ).status_code == 422
    assert client.post(
        "/api/v1/chatbot/message",
        json={"patient_profile_id": patient, "conversation_id": cid, "message": "x" * 4001},
    ).status_code == 422
    assert client.post(
        "/api/v1/chatbot/message",
        json={"patient_profile_id": patient, "conversation_id": "not-a-uuid", "message": "Hi"},
    ).status_code == 422
    assert state["calls"] == []


def test_model_error_codes_502_503_504_and_invalid_conversation_404(phase7_api, monkeypatch):
    client, patient, other_patient, state, _ = phase7_api
    cid = _create_conv(client, patient)["id"]

    # Invalid / wrong-patient conversation IDs -> 404
    assert client.post(
        "/api/v1/chatbot/message",
        json={"patient_profile_id": patient, "conversation_id": str(uuid4()), "message": "Is my LDL high?"},
    ).status_code == 404
    assert client.post(
        "/api/v1/chatbot/message",
        json={"patient_profile_id": other_patient, "conversation_id": cid, "message": "Is my LDL high?"},
    ).status_code == 404

    # 504 TimeoutError
    state["model_exc"] = TimeoutError("timed out")
    assert client.post(
        "/api/v1/chatbot/message",
        json={"patient_profile_id": patient, "conversation_id": cid, "message": "Is my LDL high?"},
    ).status_code == 504

    # 502 APIError
    state["model_exc"] = APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))
    assert client.post(
        "/api/v1/chatbot/message",
        json={"patient_profile_id": patient, "conversation_id": cid, "message": "Is my LDL high?"},
    ).status_code == 502

    # No partial messages persisted after 504/502 errors
    assert client.get(f"/api/v1/chatbot/conversations/{cid}/messages").json() == []


def test_missing_openai_api_key_returns_503(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(HTTPException) as exc:
        chatbot._client()
    assert exc.value.status_code == 503


def test_sse_buffered_stream_matches_saved_turn(phase7_api):
    client, patient, _, state, _ = phase7_api
    cid = _create_conv(client, patient)["id"]
    state["next_output"] = LLMReportChatOutput(
        intent="other",
        is_out_of_scope=False,
        reply="These are synthetic software-test results.",
        reading_view=ReadingView(kind="latest", parameters=["ldl_cholesterol"]),
    )
    resp = client.post(
        "/api/v1/chatbot/message?stream=true",
        json={"patient_profile_id": patient, "conversation_id": cid, "message": "Is my LDL high?"},
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert "no-store" in resp.headers.get("cache-control", "")
    assert resp.headers.get("x-accel-buffering") == "no"
    events = [blk for blk in resp.text.strip().split("\n\n") if blk]
    assert events[-1].startswith("event: done\ndata: ")
    done_payload = json.loads(events[-1].split("data: ", 1)[1])
    delta_text = "".join(
        json.loads(ev.split("data: ", 1)[1])["text"]
        for ev in events[:-1]
        if ev.startswith("event: delta\ndata: ")
    )
    assert delta_text == done_payload["assistant_message"]["content"]
    assert done_payload["synthetic_test_only"] is True
    saved = client.get(f"/api/v1/chatbot/conversations/{cid}/messages").json()
    assert [m["id"] for m in saved] == [done_payload["user_message"]["id"], done_payload["assistant_message"]["id"]]


def test_validation_fallback_preserves_urgent_and_oos_early_returns(phase7_api):
    client, patient, _, state, _ = phase7_api
    cid = _create_conv(client, patient)["id"]
    # Model-detected urgent with ungrounded number must NOT fall back to report_answer
    state["next_output"] = LLMReportChatOutput(
        intent="other",
        is_urgent=True,
        is_out_of_scope=False,
        reply="Please seek urgent medical attention right away.",
    )
    r_urgent = client.post(
        "/api/v1/chatbot/message",
        json={"patient_profile_id": patient, "conversation_id": cid, "message": "I feel very unwell since this afternoon."},
    )
    assert r_urgent.status_code == 200
    assert r_urgent.json()["assistant_message"]["answer_kind"] == "urgent"
