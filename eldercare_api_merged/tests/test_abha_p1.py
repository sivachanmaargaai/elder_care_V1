from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from main import create_app
from services import abha_p1


def test_p1_preview_is_scoped_and_never_verifies_abha(monkeypatch):
    monkeypatch.setattr(abha_p1.settings, "app_env", "development")
    monkeypatch.setattr(abha_p1.settings, "abdm_p1_preview_enabled", True)
    monkeypatch.setattr(abha_p1.settings, "abdm_p1_sandbox_enabled", False)
    parent = (1, uuid4())
    other = (1, uuid4())
    other_owner = (2, parent[1])
    challenge = abha_p1.start(parent, "link", "abha_number")
    cid = UUID(challenge["challenge_id"])
    with pytest.raises(HTTPException) as exc:
        abha_p1.verify(other, cid, challenge["preview_otp"])
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException):
        abha_p1.verify(other_owner, cid, challenge["preview_otp"])
    wrong = "111111" if challenge["preview_otp"] != "111111" else "222222"
    with pytest.raises(HTTPException) as exc:
        abha_p1.verify(parent, cid, wrong)
    assert exc.value.status_code == 400
    choices = abha_p1.verify(parent, cid, challenge["preview_otp"])["addresses"]
    with pytest.raises(HTTPException):
        abha_p1.complete(parent, cid, "unoffered@sbx")
    result = abha_p1.complete(parent, cid, choices[0])
    assert result["preview_only"] and not result["abha_verified"]
    assert abha_p1.status(parent)["preview"] == result
    assert abha_p1.status(other)["preview"] is None
    assert abha_p1.status(other_owner)["preview"] is None
    with pytest.raises(HTTPException):
        abha_p1.complete(parent, cid, choices[0])
    abha_p1.reset(parent)
    assert abha_p1.status(parent)["preview"] is None


def test_p1_preview_disabled_in_production(monkeypatch):
    monkeypatch.setattr(abha_p1.settings, "app_env", "production")
    scope = (1, uuid4())
    assert not abha_p1.status(scope)["preview_available"]
    with pytest.raises(HTTPException) as exc:
        abha_p1.start(scope, "register", "mobile")
    assert exc.value.status_code == 503


def test_p1_requires_authentication():
    path = f"/api/v1/auth/patient-profiles/{uuid4()}/abha/p1"
    with TestClient(create_app()) as client:
        assert client.get(path).status_code == 401
        assert client.post(path + "/start", json={
            "journey": "register", "method": "mobile", "consent": True,
        }).status_code == 401
