"""Phase 11 offline unit and concurrency tests for R-13 distributed chatbot lock."""

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
import pytest
from redis.exceptions import RedisError
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from engine.hybrid_analysis import analyze_reports
from models.chatbot import ChatConversation, ChatMessage
from schemas.chatbot import ChatMessageRequest
from schemas.report_chat import LLMReportChatOutput, ReadingView
from services import chatbot, chatbot_context, chatbot_lock


class _FakeLockRedis:
    """Thread-safe Redis mock implementing SET NX PX + Lua renew/release."""

    def __init__(self, fail=False):
        self._mu = threading.Lock()
        self._kv: dict[str, tuple[str, float]] = {}
        self.fail = fail

    def _alive(self, key):
        item = self._kv.get(key)
        if not item:
            return None
        val, exp = item
        if exp <= time.monotonic():
            self._kv.pop(key, None)
            return None
        return val, exp

    def set(self, key, value, nx=False, px=None):
        if self.fail:
            raise RedisError("Redis unavailable")
        with self._mu:
            if nx and self._alive(key) is not None:
                return False
            exp = time.monotonic() + ((px or 60_000) / 1000.0)
            self._kv[key] = (value, exp)
            return True

    def eval(self, script, numkeys, key, *argv):
        if self.fail:
            raise RedisError("Redis unavailable")
        with self._mu:
            item = self._alive(key)
            if not item or item[0] != argv[0]:
                return 0
            if "PEXPIRE" in script:
                self._kv[key] = (item[0], time.monotonic() + (int(argv[1]) / 1000.0))
                return 1
            if "DEL" in script:
                self._kv.pop(key, None)
                return 1
            return 0

    def get(self, key):
        with self._mu:
            item = self._alive(key)
            return item[0] if item else None

    def expire_now(self, key):
        with self._mu:
            item = self._kv.get(key)
            if item:
                self._kv[key] = (item[0], time.monotonic() - 1)


def test_lock_acquire_contention_ownership_renew_expiry_and_fail_open():
    cid = uuid4()
    fake = _FakeLockRedis()

    h1 = chatbot_lock.acquire_turn_lock(cid, redis_client=fake, ttl_seconds=10)
    assert h1.active is True

    # Second acquire immediately blocked with 409
    with pytest.raises(HTTPException) as exc:
        chatbot_lock.acquire_turn_lock(cid, redis_client=fake, ttl_seconds=10)
    assert exc.value.status_code == 409

    # Wrong ownership token cannot renew or release h1's lock
    forged = chatbot_lock.TurnLockHandle(key=h1.key, token="wrong-token", ttl_ms=10_000, active=True, client=fake)
    assert chatbot_lock.renew_turn_lock(forged) is False
    assert chatbot_lock.release_turn_lock(forged) is False
    assert fake.get(h1.key) == h1.token

    # Matching owner can renew and release
    assert chatbot_lock.renew_turn_lock(h1) is True
    assert chatbot_lock.release_turn_lock(h1) is True
    assert fake.get(h1.key) is None

    # Expired lock (crash recovery) allows subsequent acquisition
    h2 = chatbot_lock.acquire_turn_lock(cid, redis_client=fake, ttl_seconds=10)
    fake.expire_now(h2.key)
    h3 = chatbot_lock.acquire_turn_lock(cid, redis_client=fake, ttl_seconds=10)
    assert h3.active is True and h3.token != h2.token
    chatbot_lock.release_turn_lock(h3)

    # Redis outage fails open so DB optimistic turn_count guard remains fallback
    outage = chatbot_lock.acquire_turn_lock(cid, redis_client=_FakeLockRedis(fail=True), ttl_seconds=10)
    assert outage.active is False


def test_lock_heartbeat_and_cancellation_release():
    cid = uuid4()
    fake = _FakeLockRedis()

    async def _run_cancel():
        entered = asyncio.Event()

        async def _holder():
            async with chatbot_lock.conversation_turn_lock(
                cid, redis_client=fake, ttl_seconds=1, renew_interval_seconds=0.05
            ) as handle:
                assert handle.active is True
                entered.set()
                await asyncio.sleep(5)

        task = asyncio.create_task(_holder())
        await entered.wait()
        await asyncio.sleep(0.12)  # allow heartbeat renewal tick
        assert fake.get(chatbot_lock._lock_key(cid)) is not None
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert fake.get(chatbot_lock._lock_key(cid)) is None

    asyncio.run(_run_cancel())


def test_concurrent_send_message_blocks_duplicate_llm_call_and_unauthorized_cannot_lock(monkeypatch):
    raw = json.loads(
        (Path(__file__).resolve().parents[1] / "engine/data/input/aws_output2_json.json").read_text(encoding="utf-8")
    )
    analysis = analyze_reports(raw, poc=True)

    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    patient, other_patient = uuid4(), uuid4()
    group, other_group = uuid4(), uuid4()
    conv_id = uuid4()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE care_groups (id CHAR(32) PRIMARY KEY, owner_user_id INTEGER)"))
        conn.execute(text("CREATE TABLE patient_profiles (id CHAR(32) PRIMARY KEY, care_group_id CHAR(32), relationship VARCHAR(40), linked_user_id INTEGER)"))
        conn.execute(text("INSERT INTO users VALUES (1), (2)"))
        conn.execute(text("INSERT INTO care_groups VALUES (:g1, 1), (:g2, 2)"), {"g1": group.hex, "g2": other_group.hex})
        conn.execute(text("INSERT INTO patient_profiles VALUES (:p1, :g1, 'self', 1), (:p2, :g2, 'self', 2)"), {"p1": patient.hex, "g1": group.hex, "p2": other_patient.hex, "g2": other_group.hex})
    ChatConversation.__table__.create(engine)
    ChatMessage.__table__.create(engine)
    with Session(engine) as db:
        db.add(ChatConversation(id=conv_id, user_id=1, patient_profile_id=patient, title="Race", poc=True))
        db.commit()

    fake_redis = _FakeLockRedis()
    monkeypatch.setattr(chatbot_lock, "_redis_client", fake_redis)
    monkeypatch.setattr(chatbot_lock.settings, "chatbot_lock_enabled", True)
    monkeypatch.setattr(chatbot_context, "run_patient_hybrid_analysis", lambda **kwargs: analysis)

    llm_calls = 0

    @asynccontextmanager
    async def _fake_client():
        yield object()

    async def _slow_parse(client, *, prompt, payload, response_type, max_output_tokens):
        nonlocal llm_calls
        llm_calls += 1
        await asyncio.sleep(0.15)
        return (
            LLMReportChatOutput(
                intent="other",
                is_out_of_scope=False,
                reply="These are synthetic software-test results.",
                reading_view=ReadingView(kind="latest", parameters=["ldl_cholesterol"]),
            ),
            10,
            10,
        )

    monkeypatch.setattr(chatbot, "_client", _fake_client)
    monkeypatch.setattr(chatbot, "_parse_with_usage", _slow_parse)

    async def _scenario():
        # Unauthorized user MUST get 404 without acquiring lock
        with Session(engine, expire_on_commit=False) as db_unauth:
            with pytest.raises(HTTPException) as exc:
                await chatbot.send_message(
                    db_unauth,
                    2,
                    ChatMessageRequest(patient_profile_id=patient, conversation_id=conv_id, message="Is my LDL high?"),
                )
            assert exc.value.status_code == 404
        assert fake_redis.get(chatbot_lock._lock_key(conv_id)) is None

        # Two concurrent owner calls -> 1 succeeds (1 LLM call), 1 fails fast with 409 (0 extra LLM calls)
        async def _call():
            with Session(engine, expire_on_commit=False) as db:
                try:
                    await chatbot.send_message(
                        db,
                        1,
                        ChatMessageRequest(patient_profile_id=patient, conversation_id=conv_id, message="Is my LDL high?"),
                    )
                    return 200
                except HTTPException as exc:
                    return exc.status_code

        results = await asyncio.gather(_call(), _call())
        assert sorted(results) == [200, 409]
        assert llm_calls == 1
        assert fake_redis.get(chatbot_lock._lock_key(conv_id)) is None

    asyncio.run(_scenario())
    engine.dispose()
