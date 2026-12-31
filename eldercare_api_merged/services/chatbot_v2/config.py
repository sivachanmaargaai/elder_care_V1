"""Runtime settings for chatbot v2 without modifying core/config.py."""

import os
from pathlib import Path

from dotenv import dotenv_values
from fastapi import HTTPException

MAX_FACT_SHEET_BYTES = 48_000
_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
_TRUTHY = frozenset({"1", "true", "yes", "on"})


def is_enabled() -> bool:
    """Return True only when CHATBOT_V2_ENABLED is explicitly turned on."""
    raw = os.getenv("CHATBOT_V2_ENABLED")
    if raw is None and _ENV_FILE.is_file():
        raw = dotenv_values(_ENV_FILE).get("CHATBOT_V2_ENABLED")
    if raw is None:
        return False
    return str(raw).strip().lower() in _TRUTHY


def ensure_enabled() -> None:
    if not is_enabled():
        raise HTTPException(status_code=404, detail="Chatbot v2 is disabled.")
