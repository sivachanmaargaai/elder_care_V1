from uuid import uuid4

import pytest
from fastapi import HTTPException
from redis.exceptions import RedisError

from services import abdm_p1 as p1


@pytest.fixture
def sandbox(monkeypatch):
    monkeypatch.setattr(p1.gateway, "enabled", lambda: True)
    monkeypatch.setattr(p1.gateway, "encrypt", lambda value, abha=False: "encrypted")
    from redis import Redis

    client = Redis.from_url(p1.challenges.settings.redis_url, decode_responses=True)
    try:
        client.ping()
    except RedisError:
        client.close()
        pytest.skip("Live Redis unavailable in offline test environment.")
    monkeypatch.setattr(p1.challenges, "redis_client", client)
    monkeypatch.setattr(p1.challenges, "settings", type("TestSettings", (), {
        "secret_key": uuid4().hex,
        "redis_key_prefix": "eldercare_merge_test:",
    })())
    calls = []

    def call(path, body=None, **kwargs):
        calls.append(path)
        if path.endswith("request/otp"):
            assert body["loginId"] == "encrypted"
            return {"txnId": "txn"}
        if path.endswith("/verify"):
            assert body["authData"]["otp"]["otpValue"] == "encrypted"
            return {"authResult": "success", "txnId": "txn",
                    "users": [{"abhaAddress": "parent@sbx"}] if path.startswith("login") else [],
                    "tokens": {"token": "transaction"}}
        if path == "enrollment/suggestion":
            return {"abhaAddressList": ["newparent"]}
        if path == "enrollment/isExists":
            assert kwargs["params"]["abhaAddress"] == "newparent@sbx"
            return False
        if path == "enrollment/enrol":
            assert body["phrDetails"]["abhaAddress"] == "newparent@sbx"
            assert body["phrDetails"]["password"] == "encrypted"
            return {"tokens": {"token": "session"},
                    "phrDetails": {"abhaAddress": [body["phrDetails"]["abhaAddress"]]}}
        if path == "login/verify/user":
            assert kwargs["transaction"] == "transaction"
            return {"token": "session", "refreshToken": "secret"}
        raise AssertionError(path)

    monkeypatch.setattr(p1.gateway, "call", call)
    yield calls
    client.close()


def test_parent_login_and_registration(sandbox):
    first, second = (1, uuid4(), uuid4()), (1, uuid4(), uuid4())
    for scope, journey in [(first, "link"), (second, "register")]:
        form = {"consent": True, "journey": journey, "identifier": "9000000000"}
        start = p1.handle(scope, "start", form)
        form.update(challenge_id=start["challenge_id"], otp="123456")
        with pytest.raises(HTTPException) as wrong:
            p1.handle((2, scope[1], scope[2]), "verify", form)
        assert wrong.value.status_code == 404
        verified = p1.handle(scope, "verify", form)
        if journey == "register":
            form["details"] = {key: "1" for key in (
                "firstName", "yearOfBirth", "gender", "address", "stateName",
                "stateCode", "districtName", "districtCode", "pinCode")}
            form["details"]["gender"] = "M"
            form["details"]["districtCode"] = "  "
            with pytest.raises(HTTPException) as missing:
                p1.handle(scope, "suggest", form)
            assert missing.value.status_code == 422
            assert missing.value.detail == "Complete these fields: District code"
            form["details"].update(stateCode="123456", districtCode="123", pinCode="123456")
            with pytest.raises(HTTPException, match="State code must contain 2 digits"):
                p1.handle(scope, "suggest", form)
            form["details"]["stateCode"] = "33"
            verified = p1.handle(scope, "suggest", form)
        form.update(address=verified["addresses"][0], password="fictional")
        if journey == "register":
            with pytest.raises(HTTPException, match="uppercase"):
                p1.handle(scope, "complete", form)
            form["password"] = "Fixture!9Z"
        linked = p1.handle(scope, "complete", form)
        expected = "newparent@sbx" if journey == "register" else form["address"]
        assert linked == {"stage": "linked", "address": expected, "sandbox_only": True}
    assert p1.handle(first, "status")["address"] == "parent@sbx"
    p1.handle(first, "reset")
    assert p1.handle(first, "status") is None
    assert p1.handle(second, "status")["address"] == "newparent@sbx"
    assert sandbox == ["login/request/otp", "login/verify", "login/verify/user",
                       "enrollment/request/otp", "enrollment/verify", "enrollment/suggestion",
                       "enrollment/isExists", "enrollment/enrol"]


def test_redis_isolation_expiry_and_replay(sandbox):
    scope = (1, uuid4(), uuid4())
    form = {"consent": True, "identifier": "9000000000"}
    start = p1.handle(scope, "start", form)
    form.update(challenge_id=start["challenge_id"], otp="123456")
    prefix = p1.challenges._prefix(scope)
    client = p1.challenges.redis_client
    raw = client.get(prefix + ":state")
    assert form["identifier"] not in raw
    assert 0 < client.ttl(prefix + ":state") <= 300
    with pytest.raises(HTTPException) as error:
        p1.handle(scope, "start", form)
    assert error.value.status_code == 429
    for wrong in [(1, uuid4(), scope[2]), (1, scope[1], uuid4())]:
        with pytest.raises(HTTPException) as error:
            p1.handle(wrong, "verify", form)
        assert error.value.status_code == 404
    p1.handle(scope, "verify", form)
    with pytest.raises(HTTPException):
        p1.handle(scope, "verify", form)
    assert sandbox.count("login/verify") == 1
    client.expire(prefix + ":state", 0)
    with pytest.raises(HTTPException) as error:
        p1.handle(scope, "complete", form)
    assert error.value.status_code == 404


def test_mobile_registration_request(sandbox, monkeypatch):
    encrypted = []
    monkeypatch.setattr(p1.gateway, "encrypt", lambda value, abha=False:
                        encrypted.append(value) or "encrypted")
    scope = (1, uuid4(), uuid4())
    response = p1.handle(scope, "start", {
        "consent": True, "journey": "register", "identifier": "+91 90000 00000",
    })
    assert response["stage"] == "otp"
    assert encrypted == ["9000000000"]
    assert sandbox == ["enrollment/request/otp"]


def test_failed_auth_exhausts_attempts(sandbox, monkeypatch):
    scope = (1, uuid4(), uuid4())
    form = {"consent": True, "identifier": "9000000000"}
    start = p1.handle(scope, "start", form)
    form.update(challenge_id=start["challenge_id"], otp="123456")
    monkeypatch.setattr(p1.gateway, "call", lambda *args, **kw: {"authResult": "failed"})
    for _ in range(5):
        with pytest.raises(HTTPException) as error:
            p1.handle(scope, "verify", form)
        assert error.value.status_code == 400
    with pytest.raises(HTTPException) as error:
        p1.handle(scope, "verify", form)
    assert error.value.status_code == 404


def test_gateway_error_never_exposes_response(monkeypatch, caplog):
    import httpx

    def reject(*args, **kwargs):
        return httpx.Response(400, json={"code": "ABDM-1107: ", "message": "private-value"})

    monkeypatch.setattr(httpx.Client, "request", reject)
    with pytest.raises(HTTPException) as error:
        p1.gateway._request(p1.gateway.BASE + "phr/app/login/verify", {"otp": "private-value"})
    assert "scope" in error.value.detail
    assert "private-value" not in error.value.detail + caplog.text


def test_enrolment_field_error_is_sanitized(monkeypatch, caplog):
    import httpx

    def reject(*args, **kwargs):
        return httpx.Response(400, json={"password": "private-value", "code": "ABDM-9999: "})

    monkeypatch.setattr(httpx.Client, "request", reject)
    diagnostic = {}
    monkeypatch.setattr(p1.gateway.redis_client, "set",
                        lambda key, value, ex: diagnostic.update(value=value, ttl=ex))
    with pytest.raises(HTTPException) as error:
        p1.gateway._request(p1.gateway.BASE + "phr/app/enrollment/enrol", {})
    assert "Password" in error.value.detail and "ABDM-9999" in error.value.detail
    assert diagnostic["ttl"] == 900 and "field=password" in diagnostic["value"]
    assert "private-value" not in diagnostic["value"]
    assert "private-value" not in error.value.detail + caplog.text
