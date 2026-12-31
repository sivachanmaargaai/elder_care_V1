"""Compare with the runtime string captured before Step 2, independently of the builder."""
import asyncio
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from schemas.report_chat import ChatHistoryMessage, LLMReportChatOutput
from services import report_chat
from services.report_chat_prompts.builder import build_report_chat_system_prompt

HERE = Path(__file__).resolve().parent
ORIGINAL = (HERE / "fixtures/report_chat_prompt_before_step2.txt").read_text(encoding="utf8")


def test_exact_prompt():
    assert sha256(ORIGINAL.encode()).hexdigest() == "b83975d07bd91b38712412775ba5b879abcc7080ae7adb1feda01f43767c0f5e"
    assert build_report_chat_system_prompt() == ORIGINAL


def test_instruction_counts():
    assert Counter(build_report_chat_system_prompt().splitlines()) == Counter(ORIGINAL.splitlines())


def test_instruction_order():
    assert build_report_chat_system_prompt().splitlines() == ORIGINAL.splitlines()


def test_safety_rules():
    lines = build_report_chat_system_prompt().splitlines()
    for rule in ORIGINAL.splitlines():
        if any(term in rule.lower() for term in ("urgent", "medication", "untrusted", "diagnos", "synthetic")):
            assert lines.count(rule) == 1


def test_independent_imports():
    # Start without the already imported service in pytest's module cache.
    subprocess.run([sys.executable, "-B", "-c", """
import sys
from services.report_chat_prompts import (
    common, general_medical, multiple_report, output_contract, safety, single_report, builder,
)
assert builder.build_report_chat_system_prompt()
assert "services.report_chat" not in sys.modules
assert "services.chatbot" not in sys.modules
"""], cwd=HERE.parent, check=True)


def test_repeat_assembly():
    for _ in range(3):
        assert build_report_chat_system_prompt() == ORIGINAL


def test_legacy_imports():
    from services.report_chat import CHAT_SYSTEM_INSTRUCTIONS, OUT_OF_SCOPE_REPLY
    assert CHAT_SYSTEM_INSTRUCTIONS == ORIGINAL
    assert f'"{OUT_OF_SCOPE_REPLY}"' in ORIGINAL


@pytest.mark.parametrize("count,question,history", [
    (1, "Show my LDL.", []),
    (3, "Compare my reports.", []),
    (1, "What is HDL?", []),
    (1, "Is it high?", [("user", "What is LDL?"), ("assistant", "LDL is a type of cholesterol.")]),
])
def test_original_request_at_sdk_boundary(monkeypatch, count, question, history):
    ctx = {"is_synthetic": True, "analysis_period": {"total_reports": count},
           "parameters": [{"parameter": "ldl_cholesterol", "display_name": "LDL – example",
                           "all_readings": [{"value": str(120 + i)} for i in range(count)]}]}
    expected = ORIGINAL + "\n\nREPORT_CONTEXT (JSON):\n" + json.dumps(
        ctx, ensure_ascii=False, separators=(",", ":"))
    messages = [{"role": "system", "content": expected}]
    messages.extend({"role": role, "content": text} for role, text in history)
    messages.append({"role": "user", "content": question})
    output = LLMReportChatOutput(reply="Example", is_out_of_scope=False)
    parse = AsyncMock(return_value=SimpleNamespace(output_parsed=output))
    monkeypatch.setattr(report_chat, "_client", lambda: SimpleNamespace(
        responses=SimpleNamespace(parse=parse)))
    result = asyncio.run(report_chat._call_chat_llm(
        chat_context=ctx, message=question,
        history=[ChatHistoryMessage(role=r, content=t) for r, t in history]))
    assert result == output
    parse.assert_awaited_once_with(model=report_chat.CHAT_MODEL, input=messages,
                                   temperature=0.1, text_format=LLMReportChatOutput)
