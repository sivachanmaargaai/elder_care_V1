"""Single-call OpenAI adapter for chatbot v2 (low reasoning, store=False)."""

import asyncio
import logging
import os

from fastapi import HTTPException
from openai import APIError, AsyncOpenAI
from pydantic import ValidationError

from core.config import settings
from services.chatbot_context import json_text
from services.chatbot_v2.prompt import SYSTEM_PROMPT
from services.chatbot_v2.schemas import ChatbotV2Output
from services.model_request import parse_with_retry

logger = logging.getLogger("uvicorn.error")
MAX_OUTPUT_TOKENS = 2000


def _client() -> AsyncOpenAI:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise HTTPException(503, "Chatbot model credentials are not configured.")
    return AsyncOpenAI(
        api_key=api_key,
        timeout=settings.chatbot_timeout_seconds,
        max_retries=0,
    )


def build_model_payload(fact_sheet: dict, history: list[dict], question: str) -> dict:
    return {
        "FACT_SHEET": fact_sheet,
        "conversation_history": history,
        "question": question,
    }


async def _parse_with_usage(client, *, prompt, payload, response_type, max_output_tokens):
    result = await parse_with_retry(
        client,
        budget=settings.chatbot_timeout_seconds,
        first_timeout=min(45, settings.chatbot_timeout_seconds),
        model=settings.openai_chatbot_model,
        store=False,
        reasoning={"effort": "low"},
        max_output_tokens=max_output_tokens,
        input=[
            {"role": "developer", "content": prompt},
            {"role": "user", "content": json_text(payload)},
        ],
        text_format=response_type,
    )
    parsed = getattr(result, "output_parsed", None)
    if not isinstance(parsed, response_type):
        raise HTTPException(502, "The chatbot returned an incomplete or unavailable response.")
    usage = getattr(result, "usage", None)
    return parsed, getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None)


async def generate_answer(
    fact_sheet: dict,
    history: list[dict],
    question: str,
) -> tuple[ChatbotV2Output, int | None, int | None]:
    """Run exactly one structured model call and return (output, input_tokens, output_tokens)."""
    payload = build_model_payload(fact_sheet, history, question)
    try:
        async with asyncio.timeout(settings.chatbot_timeout_seconds):
            async with _client() as client:
                return await _parse_with_usage(
                    client,
                    prompt=SYSTEM_PROMPT,
                    payload=payload,
                    response_type=ChatbotV2Output,
                    max_output_tokens=MAX_OUTPUT_TOKENS,
                )
    except TimeoutError as exc:
        raise HTTPException(504, "The chatbot timed out. Please try again.") from exc
    except (APIError, ValidationError) as exc:
        logger.warning("CHATBOT_V2_MODEL_FAILURE type=%s", type(exc).__name__)
        raise HTTPException(502, "The chatbot model is temporarily unavailable.") from exc
