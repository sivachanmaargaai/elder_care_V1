"""Development-only sandbox journeys backed by encrypted Redis state."""
import re
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from services import abdm_challenges as challenges
from services import abdm_gateway as gateway
from services import abha_links


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    journey: Literal["link", "register"] = "link"
    method: Literal["mobile", "abha_number", "aadhaar", "abha_address", "number_aadhaar"] = "mobile"
    consent: Literal[True]
    identifier: str = Field(default="", max_length=64)
    challenge_id: str = Field(default="", max_length=40)
    otp: str = Field(default="", max_length=6)
    address: str = Field(default="", max_length=64)
    password: str = Field(default="", max_length=80)
    mobile: str = Field(default="", max_length=10)
    details: dict[str, str] = Field(default_factory=dict)


def _check(condition, message="Check the sandbox details and try again.", status=422):
    if not condition:
        raise HTTPException(status, message)


def _start(scope, data):
    method = data.method
    identifier = data.identifier.strip()
    if method == "mobile":
        identifier = re.sub(r"[\s-]", "", identifier)
        if identifier.startswith("+91"):
            identifier = identifier[3:]
        elif len(identifier) == 11 and identifier.startswith("0"):
            identifier = identifier[1:]
        _check(re.fullmatch(r"[1-9][0-9]{9}", identifier),
               "Enter a 10-digit mobile number, with or without +91.")
    register = data.journey == "register"
    number = method in ("abha_number", "number_aadhaar")
    if number:
        identifier = identifier.replace("-", "")
    aadhaar = method in ("aadhaar", "number_aadhaar")
    create_number = register and method == "aadhaar"
    _check(not (register and method == "abha_address"))
    if method == "abha_address":
        _check(identifier.endswith("@sbx") and len(identifier) > 4)
        search = gateway.call("login/search", {"abhaAddress": identifier})
        supported = [str(x).lower() for x in search.get("authMethods", [])]
        if data.password:
            _check("password" in supported)
            result = gateway.call("login/verify", {
                "scope": ["abha-address-login", "password-verify"],
                "authData": {"authMethods": ["password"], "password": {
                    "abhaAddress": identifier, "password": gateway.encrypt(data.password)}}})
            return _verified(scope, {"identifier": identifier, "method": method,
                                     "journey": data.journey}, result)
        _check("mobile_otp" in supported or "mobile-otp" in supported or "otp" in supported,
               "Mobile OTP unavailable. Use a supported login method.")
    else:
        length = 14 if number else 12 if aadhaar else 10
        _check(identifier.isascii() and identifier.isdigit() and len(identifier) == length)
        if number:
            identifier = "-".join((identifier[:2], identifier[2:6], identifier[6:10], identifier[10:]))
    hint = "abha-number" if number else "mobile-number" if method == "mobile" else method.replace("_", "-")
    permissions = ["abha-login" if number or aadhaar else
                   "abha-address-enroll" if register else "abha-address-login",
                   "aadhaar-verify" if aadhaar else "mobile-verify"]
    if method == "aadhaar":
        permissions = ["abha-enrol"] if create_number else permissions + ["aadhaar-otp-verify"]
    path = "enrollment" if register else "login"
    body = {"scope": permissions, "loginHint": hint,
            "loginId": gateway.encrypt(identifier, create_number),
            "otpSystem": "aadhaar" if aadhaar else "abdm"}
    if create_number:
        body["txnId"] = ""
    challenges.reserve_otp(scope)
    challenges.clear(scope, {})
    result = gateway.call(path + "/request/otp", body, abha=create_number)
    _check(result.get("txnId"), "ABDM did not return a transaction.", 502)
    state = {"id": str(uuid4()), "txn": result["txnId"],
             "method": method, "journey": data.journey, "identifier": identifier,
             "permissions": permissions, "attempts": 0, "stage": "otp"}
    challenges.save(scope, state)
    return {"challenge_id": state["id"], "stage": "otp", "retry_after": 60}


def _verified(scope, state, result):
    _check(result.get("authResult") == "success", "ABDM authentication failed.", 400)
    users = result.get("users") or []
    addresses = [user["abhaAddress"] for user in users if user.get("abhaAddress")]
    tokens = result.get("tokens") or {}
    if state["method"] == "abha_address":
        addresses = [a for a in addresses if a == state["identifier"]]
    if state["journey"] == "link":
        _check(addresses and tokens.get("token"), "No authenticated ABHA address returned.", 502)
    if state["method"] != "mobile":
        state.pop("identifier", None)
    state.update(id=state.get("id", str(uuid4())),
                 stage="choose" if addresses else "details", addresses=addresses,
                 txn=result.get("txnId", state.get("txn")), token=tokens.get("token"),
                 final_session=bool(tokens.get("refreshToken")),
                 account=(result.get("accounts") or [{}])[0])
    challenges.save(scope, state)
    return {"stage": state["stage"], "addresses": addresses, "challenge_id": state["id"]}


def _verify(scope, state, data):
    _check(state["stage"] == "otp" and data.otp.isdigit() and len(data.otp) == 6)
    challenges.consume_attempt(scope, state)
    register = state["journey"] == "register"
    create_number = register and state["method"] == "aadhaar"
    otp = {"txnId": state["txn"], "otpValue": gateway.encrypt(data.otp, create_number)}
    auth = {"authMethods": ["otp"], "otp": otp}
    if create_number:
        _check(len(data.mobile) == 10 and data.mobile.isdigit())
        otp["mobile"] = data.mobile
        result = gateway.call("enrollment/enrol/byAadhaar", {
            "authData": auth, "consent": {"code": "abha-enrollment", "version": "1.4"}}, abha=True)
        account = result.get("ABHAProfile") or {}
        number = account.get("ABHANumber")
        _check(number, "ABDM did not confirm ABHA number creation.", 502)
        challenges.clear(scope, state)
        return {"stage": "number_created", "number": number}
    result = gateway.call(("enrollment" if register else "login") + "/verify",
                          {"scope": state["permissions"], "authData": auth})
    return _verified(scope, state, result)


def _suggest(state, data):
    _check(state["stage"] in ("details", "enrol"))
    fields = ("firstName", "lastName", "yearOfBirth", "dayOfBirth", "monthOfBirth",
              "gender", "address", "stateName", "stateCode", "districtName", "districtCode", "pinCode")
    account = state["account"]
    details = {key: str(account.get(key) or data.details.get(key, "")).strip() for key in fields}
    details["pinCode"] = str(account.get("pincode") or details["pinCode"])
    required = {
        "firstName": "First name", "yearOfBirth": "Birth year", "gender": "Gender",
        "address": "Street address", "stateName": "State", "stateCode": "State code",
        "districtName": "District", "districtCode": "District code", "pinCode": "PIN code",
    }
    missing = [label for key, label in required.items() if not details[key]]
    if missing:
        raise HTTPException(422, "Complete these fields: " + ", ".join(missing))
    _check(details["gender"] in ("M", "F", "O"), "Select M, F or O for gender.")
    for key, label, length in (("stateCode", "State code", 2),
                               ("districtCode", "District code", 3),
                               ("pinCode", "PIN code", 6)):
        value = details[key]
        _check(value.isascii() and value.isdigit() and len(value) == length,
               f"{label} must contain {length} digits. Check the location codes.")
    mobile = str(state.get("identifier") if state["method"] == "mobile" else account.get("mobile") or "")
    _check(len(mobile) == 10 and mobile.isdigit(),
           "The verified account did not return a usable mobile number. Try mobile registration.")
    details["mobile"] = gateway.encrypt(mobile)
    result = gateway.call("enrollment/suggestion", {
        "txnId": state["txn"], "email": "",
        **{k: details[k] for k in fields[:5]}})
    addresses = result.get("abhaAddressList")
    _check(isinstance(addresses, list) and addresses, "No address suggestions returned.", 502)
    state.update(stage="enrol", addresses=addresses, details=details)
    return {"stage": "enrol", "addresses": addresses}


def _validate_password(password):
    _check(len(password) >= 8 and not re.search(r"\s", password)
           and all(re.search(pattern, password) for pattern in (
               r"[A-Z]", r"[a-z]", r"[0-9]", r"[^A-Za-z0-9\s]")),
           "Use at least 8 characters with uppercase, lowercase, a number and a symbol. No spaces.")
    sequences = ("abcdefghijklmnopqrstuvwxyz", "0123456789", "qwertyuiop",
                 "asdfghjkl", "zxcvbnm")
    value = password.lower()
    for index in range(len(value) - 2):
        part = value[index:index + 3]
        _check(len(set(part)) > 1 and not any(
            part in row or part in row[::-1] for row in sequences
        ), "Avoid three repeated or consecutive characters or keyboard keys.")


def _complete(scope, state, data, db=None, owner_scope=None):
    address = data.address
    _check(state["stage"] in ("choose", "enrol") and address in state["addresses"])
    if state["stage"] == "enrol":
        _check(bool(address) and not address[0].isdigit() and not address.startswith(".") and not address.endswith("."),
               "Choose an address that does not start with a digit or start or end with a dot.")
        _validate_password(data.password)
        # ABDM suggestions may be usernames without the sandbox domain.
        address = address.lower() if "@" in address else address.lower() + "@sbx"
        _check(address.endswith("@sbx") and address.count("@") == 1,
               "Choose a valid sandbox address.")
        exists = gateway.call("enrollment/isExists", params={"abhaAddress": address})
        _check(exists is False, "Address unavailable. Choose another.")
        result = gateway.call("enrollment/enrol", {"txnId": state["txn"], "phrDetails": {
            **state["details"], "abhaAddress": address, "password": gateway.encrypt(data.password),
            "email": "", "middleName": "", "profilePhoto": ""}})
        returned = (result.get("phrDetails") or {}).get("abhaAddress", [])
        if isinstance(returned, str):
            returned = [returned]
        expected = address
        _check(isinstance(returned, list) and any(
            isinstance(item, str) and item.lower() == expected for item in returned
        ), "ABDM did not confirm the requested sandbox address.", 502)
        address = expected
        tokens = result.get("tokens") or {}
    elif state["method"] == "abha_address" and state.get("final_session"):
        tokens = {"token": state["token"]}
    else:
        _check(state.get("token") and state.get("txn"), "Sign in with the selected address to link it.")
        tokens = gateway.call("login/verify/user", {"txnId": state["txn"], "abhaAddress": address},
                              transaction=state["token"])
    _check(tokens.get("token"), "ABDM did not confirm the selected address.", 502)
    result = {"stage": "linked", "address": address, "sandbox_only": True}
    ttl = min(1800, int(tokens.get("expiresIn", 1800)))
    _check(ttl > 0, "ABDM session expired.", 502)
    if db is not None:
        abha_links.save(db, owner_scope, address)
        challenges.save(scope, {"result": result}, ttl)
        return abha_links.status(db, owner_scope, result)
    challenges.link(scope, result, ttl)
    return result


def handle(scope, action, payload=None, *, db=None):
    _check(gateway.enabled(), "Sandbox disabled.", 503)
    with challenges.locked(scope) as prefix:
        state = challenges.load(prefix)
        if action == "status":
            if db is not None:
                return abha_links.status(db, scope, state.get("result"))
            return state.get("result")
        if action == "reset":
            challenges.clear(prefix, state)
            if db is not None:
                return abha_links.status(db, scope, None)
            return
        try:
            data = Request.model_validate(payload)
        except ValidationError:
            raise HTTPException(422, "Check the sandbox fields and consent.") from None
        try:
            if action == "unlink" and db is not None:
                _check(payload == {"consent": True}, "Confirm unlinking first.")
                challenges.clear(prefix, state)
                abha_links.unlink(db, scope)
                return {}
            if action == "start":
                _check("result" not in state, "Unlink this profile first.")
                return _start(prefix, data)
            _check(state.get("id") == data.challenge_id and data.challenge_id,
                   "Challenge expired or belongs to another profile.", 404)
            if action == "verify":
                return _verify(prefix, state, data)
            if action == "suggest":
                result = _suggest(state, data)
                challenges.save(prefix, state)
                return result
            if action == "complete":
                return _complete(prefix, state, data, db, scope)
        except HTTPException as error:
            if (error.status_code in (502, 503, 504) and action in ("verify", "complete")
                    or action == "complete" and error.status_code == 409):
                challenges.clear(prefix, state)
            raise
        except (AttributeError, TypeError, KeyError, ValueError):
            challenges.clear(prefix, state)
            raise HTTPException(502, "Unexpected ABDM sandbox response.") from None
        raise HTTPException(404, "Unknown sandbox operation.")
