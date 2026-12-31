"""Orchestrator for chatbot v2 (single call, deterministic checks, simple backup)."""

import logging
import time
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from schemas.chatbot import AnswerKind, ChatEvidence, ChatMessageRequest, ChatTurnResponse
from services.chatbot_context import json_text
from services.chatbot_lock import conversation_turn_lock
from services.chatbot_v2.backup import build_backup_answer
from services.chatbot_v2.checks import validate_answer
from services.chatbot_v2.config import ensure_enabled
from services.chatbot_v2.fact_sheet import load_fact_sheet
from services.chatbot_v2.history import prepare_conversation, save_turn
from services.chatbot_v2.llm import generate_answer
from services.chatbot_v2.safety import (
    CHANGE_ADVICE,
    check_local_shortcut,
    ensure_single_synthetic_notice,
    format_medication_value_reply,
    is_medication_decision,
)
from services.report_chat import reported_values_answer
from services.report_chat_charts import _extract_lookback_days
from services.report_chat_prompts.output_contract import OUT_OF_SCOPE_REPLY
from services.report_comparison import apply_scope
from services.report_intent_router import requested_tasks, resolve_report_intent

logger = logging.getLogger("uvicorn.error")


def _log_turn(
    *,
    question_type: str,
    elapsed_ms: int,
    reports: int | None = None,
    comparison_allowed: bool | None = None,
    fact_sheet_bytes: int | None = None,
    model_called: bool = False,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    failed_checks: tuple[str, ...] = (),
    fallback: bool = False,
) -> None:
    """Log non-PHI operational metadata only."""
    logger.info(
        "CHATBOT_V2_TURN question_type=%s elapsed_ms=%d reports=%s comparison_allowed=%s "
        "fact_sheet_bytes=%s model_called=%s input_tokens=%s output_tokens=%s "
        "failed_checks=%s fallback=%s",
        question_type,
        elapsed_ms,
        reports if reports is not None else "n/a",
        comparison_allowed if comparison_allowed is not None else "n/a",
        fact_sheet_bytes if fact_sheet_bytes is not None else "n/a",
        model_called,
        input_tokens if input_tokens is not None else "n/a",
        output_tokens if output_tokens is not None else "n/a",
        ",".join(failed_checks) or "none",
        fallback,
    )


def _reported_values_turn_reply(context: dict, history: list[dict], message: str) -> tuple[str, AnswerKind]:
    """Match v1's local-only reported_values_only safeguard without calling a model."""
    from services.chatbot import _carry_prior_parameter, _refine_comparison_scope

    history_objs = [SimpleNamespace(role=item["role"], content=item["content"]) for item in history]
    route = resolve_report_intent(message, context, history_objs)
    route = _carry_prior_parameter(message, route, context, history_objs)
    route = _refine_comparison_scope(message, route, context)
    tasks = requested_tasks(message, route)
    if "compare" in tasks:
        apply_scope(context, route, message, _extract_lookback_days(message))
    return reported_values_answer(context, route, tasks)


async def send_message(
    db: Session,
    user_id: int,
    request: ChatMessageRequest,
    *,
    user_phone_number: str | None = None,
) -> ChatTurnResponse:
    ensure_enabled()
    started = time.monotonic()
    poc, turn_count, history, profile_context = await run_in_threadpool(
        prepare_conversation, db, user_id, request,
    )

    shortcut = check_local_shortcut(request.message, user_phone_number=user_phone_number)
    if shortcut is not None:
        answer, answer_kind, question_type = shortcut
        _log_turn(
            question_type=question_type,
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )
        return await run_in_threadpool(
            save_turn, db, user_id, request, turn_count, poc, answer, answer_kind, [], poc,
        )

    if is_medication_decision(request.message):
        try:
            sheet = await run_in_threadpool(
                load_fact_sheet,
                db,
                user_id,
                request.patient_profile_id,
                poc=poc,
                profile_context=profile_context,
            )
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            answer = CHANGE_ADVICE
            is_synth = poc
            _log_turn(
                question_type="medication_with_value",
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
        else:
            data_mode = sheet.get("data_mode") or {}
            if data_mode.get("reported_values_only") is True:
                answer = CHANGE_ADVICE
                is_synth = False
            else:
                answer = format_medication_value_reply(request.message, sheet)
                is_synth = data_mode.get("is_synthetic") is True
            _log_turn(
                question_type="medication_with_value",
                elapsed_ms=int((time.monotonic() - started) * 1000),
                reports=data_mode.get("available_report_count"),
                comparison_allowed=data_mode.get("descriptive_comparison_allowed"),
                fact_sheet_bytes=len(json_text(sheet).encode("utf-8")),
            )
        return await run_in_threadpool(
            save_turn, db, user_id, request, turn_count, poc, answer, "report_answer", [], is_synth,
        )

    async with conversation_turn_lock(request.conversation_id):
        context_holder: list[dict] = []
        sheet = await run_in_threadpool(
            load_fact_sheet,
            db,
            user_id,
            request.patient_profile_id,
            poc=poc,
            profile_context=profile_context,
            context_holder=context_holder,
        )
        data_mode = sheet.get("data_mode") or {}
        if data_mode.get("reported_values_only") is True and context_holder:
            answer, answer_kind = _reported_values_turn_reply(
                context_holder[0], history, request.message,
            )
            _log_turn(
                question_type="reported_values_only",
                elapsed_ms=int((time.monotonic() - started) * 1000),
                reports=data_mode.get("available_report_count"),
                comparison_allowed=data_mode.get("descriptive_comparison_allowed"),
                fact_sheet_bytes=len(json_text(sheet).encode("utf-8")),
            )
            return await run_in_threadpool(
                save_turn,
                db,
                user_id,
                request,
                turn_count,
                poc,
                answer,
                answer_kind,
                [],
                False,
                local_report_answer=True,
            )

        is_synth = data_mode.get("is_synthetic") is True
        report_count = data_mode.get("available_report_count", 0)
        comparisons_ok = data_mode.get("descriptive_comparison_allowed") is True
        sheet_bytes = len(json_text(sheet).encode("utf-8"))

        parsed, in_tok, out_tok = await generate_answer(sheet, history, request.message)

        if parsed.is_urgent:
            answer = parsed.answer.strip()
            answer_kind: AnswerKind = "urgent"
            evidence: list[ChatEvidence] = []
            failed_checks: tuple[str, ...] = ()
            fallback = False
            q_type = "urgent"
        elif parsed.is_out_of_scope:
            answer = OUT_OF_SCOPE_REPLY
            answer_kind = "out_of_scope"
            evidence = []
            failed_checks = ()
            fallback = False
            q_type = "out_of_scope"
        else:
            candidate = ensure_single_synthetic_notice(parsed.answer.strip(), is_synth)
            result = validate_answer(candidate, parsed.facts_used, sheet)
            if result.is_valid:
                answer = candidate
                answer_kind = "report_answer"
                evidence = [
                    ChatEvidence(
                        path=f"/facts/{fact.parameter}/{fact.date}",
                        value=fact.model_dump(mode="json"),
                    )
                    for fact in parsed.facts_used
                ]
                failed_checks = ()
                fallback = False
            else:
                answer = build_backup_answer(request.message, sheet)
                answer_kind = "report_answer"
                evidence = []
                failed_checks = result.failure_categories
                fallback = True
            q_type = "model_answer"

        _log_turn(
            question_type=q_type,
            elapsed_ms=int((time.monotonic() - started) * 1000),
            reports=report_count,
            comparison_allowed=comparisons_ok,
            fact_sheet_bytes=sheet_bytes,
            model_called=True,
            input_tokens=in_tok,
            output_tokens=out_tok,
            failed_checks=failed_checks,
            fallback=fallback,
        )
        return await run_in_threadpool(
            save_turn, db, user_id, request, turn_count, poc, answer, answer_kind, evidence, is_synth,
        )
