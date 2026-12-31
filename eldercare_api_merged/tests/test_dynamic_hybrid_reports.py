"""DB-bound POST, GET and report chat must agree on unlabelled reports."""

from copy import deepcopy
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from main import app
from routes import patient_report_history
from services import hybrid_analysis, report_chat
from services.chatbot_context import build_chatbot_context
from services.report_chat_validation import validate_report_chat_output
from test_report_chat import (
    _enable_local_poc,
    _fake_history_loader,
    _load_fixture_payload,
    _override_auth_and_db,
)


@pytest.fixture
def local_reports(monkeypatch):
    _override_auth_and_db()
    _enable_local_poc(monkeypatch)
    data = _load_fixture_payload()
    for report in data["reports"]:
        report["quality"]["is_synthetic"] = None
        report["quality"]["blocking_issues"].remove("synthetic_report_not_for_clinical_use")
    loader = _fake_history_loader(data)
    ids = [r["report_id"] for r in data["reports"]]
    state = {"count": 1, "is_synthetic": None}

    def history(**kwargs):
        result = loader(**kwargs)
        for entry in result["reports"]:
            entry["report"]["verification_context"]["data_classification"] = "unknown"
            entry["report"]["verification_context"]["is_synthetic"] = state["is_synthetic"]
        active = ids[:state["count"]]
        result["reports"] = [r for r in result["reports"] if r["report_id"] in active]
        return result

    monkeypatch.setattr(hybrid_analysis, "get_patient_report_history", history)
    monkeypatch.setattr(patient_report_history, "get_patient_report_history", history)
    try:
        yield TestClient(app), state
    finally:
        app.dependency_overrides.clear()


def test_current_snapshot_matches_chat_and_rejects_stale_reports(local_reports):
    client, state = local_reports
    pid = uuid4()
    params = {"patient_profile_id": str(pid), "poc": True}
    prefix = "/api/v1/patient-report-history/hybrid-"
    previous = None
    for count in (1, 3, 6):
        state["count"] = count
        snapshot = client.get(prefix + "input", params=params).json()
        assert snapshot["is_synthetic"] is None
        assert "file_sha256" not in snapshot["reports"][0]
        if previous:
            assert client.post(prefix + "analysis", params=params, json=previous).status_code == 409
        previous = snapshot
        get = client.get(prefix + "analysis", params=params)
        post = client.post(prefix + "analysis", params=params, json=snapshot)
        assert get.status_code == post.status_code == 200
        analysis = get.json()
        assert analysis == post.json()
        assert analysis["analysis_context"]["eligible_observations"] == count * 7
        assert not analysis["llm_context"]["ready_for_patient_facing_llm"]
        context, _ = report_chat.load_patient_chat_context(
            None, current_user_id=1, patient_profile_id=pid, poc=True
        )
        period = context["analysis_period"]
        assert period["first_report_date"] == analysis["analysis_context"]["start_date"]
        assert period["latest_report_date"] == analysis["analysis_context"]["latest_report_date"]
        assert context["is_synthetic"] is False
        assert analysis["analysis_mode"] == "standard"
        assert analysis["data_quality"]["clinical_analysis_allowed"] is False
        assert analysis["llm_context"]["ready_for_synthetic_llm_test"] is False
        assert build_chatbot_context(analysis, poc=True)["is_synthetic"] is False
        checked = validate_report_chat_output(
            reply="These are synthetic software-test results.", claims=[],
            chat_context=context, message="What is my LDL?",
        )
        assert not checked.is_valid
        assert "synthetic" not in checked.safe_reply.lower()
        assert "latest verified" not in checked.safe_reply.lower()
        expected = {p["parameter"]: p["historical_readings"] for p in analysis["parameter_analysis"]}
        assert len(context["parameters"]) == len(expected) == 7
        for item in context["parameters"]:
            actual = [(r["date"], float(r["value"])) for r in item["all_readings"]]
            assert len(actual) == count
            assert actual == sorted((r["date"], r["value"]) for r in expected[item["parameter"]])

    wrong = deepcopy(snapshot)
    wrong["patient_profile_id"] = str(uuid4())
    assert client.post(prefix + "analysis", params=params, json=wrong).status_code == 409
    snapshot["reports"][0]["parameters"][0]["value"] = 999
    assert client.post(prefix + "analysis", params=params, json=snapshot).status_code == 409


def test_unlabelled_reports_do_not_depend_on_poc(local_reports, monkeypatch):
    client, _ = local_reports
    url = "/api/v1/patient-report-history/hybrid-analysis"
    params = {"patient_profile_id": str(uuid4()), "poc": True}
    monkeypatch.setattr(hybrid_analysis.app_settings, "allow_dynamic_synthetic_poc", False)
    analysis = client.get(url, params=params).json()
    assert analysis == client.get(url, params=dict(params, poc=False)).json()
    assert analysis["analysis_status"] == "completed"
    assert analysis["is_synthetic"] is False


def test_regular_summary_and_chat_use_reported_values_only(local_reports, monkeypatch):
    from services import hybrid_summary

    client, state = local_reports
    state["count"] = 6
    state["is_synthetic"] = False
    patient = str(uuid4())
    monkeypatch.setattr(hybrid_summary, "_client", lambda: pytest.fail("Unexpected model call"))
    monkeypatch.setattr(report_chat, "_call_chat_llm", lambda **kwargs: pytest.fail("Unexpected model call"))
    response = client.get(
        "/api/v1/patient-report-history/hybrid-summary",
        params={"patient_profile_id": patient, "include_analysis": True},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["summary_status"] == "completed"
    assert body["model_used"] is None
    assert body["is_synthetic"] is False
    assert not body["ready_for_patient_facing_llm"]
    assert body["analysis"]["analysis_context"]["eligible_observations"] == 42
    summary = body["summary"]
    items = summary["need_focus"] + summary["normal"]
    assert len(items) == 7
    assert all(item["previous_value"] and item["first_value"] for item in items)
    assert all("since the previous report" in item["change_summary"] for item in items)
    assert "synthetic" not in str(summary).lower()
    reply = client.post(
        "/api/v1/chat/report-assistant",
        json={"patient_profile_id": patient, "message": "What is my latest LDL?"},
    )
    assert reply.status_code == 200
    ldl = next(p for p in items if p["parameter"] == "ldl_cholesterol")
    assert ldl["latest_value"] in reply.json()["reply"]
    assert "synthetic" not in reply.json()["reply"].lower()
