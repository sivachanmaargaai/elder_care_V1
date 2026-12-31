"""Artificial, unlabelled uploads. Only the database and model are simulated."""
from datetime import date
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from database import get_db
from engine.hybrid_analysis import engine
from main import app
from services import hybrid_analysis, report_chat
from test_report_chat import _fake_history_loader, _load_fixture_payload, _override_auth_and_db

PROFILE = UUID(int=100)
DAYS = ["2026-06-24", "2026-07-24", "2026-08-24"]
PANEL = {
    "total_cholesterol": ([254, 247, 251], 200),
    "ldl_cholesterol": ([170, 164, 166], 100),
    "hdl_cholesterol": ([38, 39, 38], 40),
    "triglycerides": ([232, 221, 236], 150),
    "non_hdl_cholesterol": ([216, 208, 213], 130),
    "total_cholesterol_hdl_ratio": ([6.7, 6.3, 6.6], 5.0),
    "ldl_hdl_ratio": ([4.5, 4.2, 4.4], 3.0),
}


class FixedDate(date):
    @classmethod
    def today(cls):
        return cls(2026, 12, 24)


def history_loader(count):
    source = _load_fixture_payload()
    source.update(patient_profile_id=str(PROFILE), is_synthetic=None, total_reports=count)
    source["reports"] = source["reports"][:count]
    quality = source["data_quality"]
    quality.update(technically_valid_parameters=count * 7, total_parameters=count * 7)
    quality["blocking_issues"].remove("synthetic_report_not_for_clinical_use")
    for index, report in enumerate(source["reports"]):
        report.update(report_id=str(UUID(int=index + 1)), file_name=f"fixture-{index}.pdf",
                      patient_context=source["patient_context"], report_date=DAYS[index],
                      sample_collection_date=DAYS[index])
        report["quality"].update(is_synthetic=None, blocking_issues=quality["blocking_issues"])
        for item in report["parameters"]:
            pid = item["parameter"]
            values, limit = PANEL[pid]
            low = pid == "hdl_cholesterol"
            op = ">=" if low else "<"
            bound = {"low" if low else "high": limit}
            item.update(value=values[index], reported_status="low" if low else "high",
                        reference_ranges=[dict(text=f"{op}{limit}", comparator=op,
                                               unit=item["unit"], **bound)])
    load = _fake_history_loader(source)

    def fetch(**kwargs):
        assert kwargs["patient_profile_id"] == PROFILE
        history = load(**kwargs)
        # The legacy test adapter otherwise inserts report_date for absent test dates.
        for entry in history["reports"]:
            for row in entry["report"]["parameters"]:
                row["_hybrid_source"]["test_date"] = None
        return history

    return fetch


@pytest.fixture
def offline(monkeypatch):
    def install(count):
        monkeypatch.setattr(engine, "date", FixedDate)
        monkeypatch.setattr(hybrid_analysis, "get_patient_report_history", history_loader(count))
        db = SimpleNamespace(scalar=lambda query: SimpleNamespace(
            relationship_type="father", linked_user_id=None), close=lambda: None)
        _override_auth_and_db()
        app.dependency_overrides[get_db] = lambda: db
        state = SimpleNamespace(db=db, calls=[], draft=None, client=TestClient(app))

        async def parse(**kwargs):
            state.calls.append(kwargs["input"])
            assert state.draft is not None, "unexpected model call"
            return SimpleNamespace(output_parsed=kwargs["text_format"].model_validate(state.draft))

        monkeypatch.setattr(report_chat, "_client",
                            lambda: SimpleNamespace(responses=SimpleNamespace(parse=parse)))
        return state

    previous = app.dependency_overrides.copy()
    try:
        yield install
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


@pytest.fixture
def june(offline):
    return offline(1)


@pytest.fixture
def three(offline):
    return offline(3)
