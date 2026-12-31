"""Authenticated chatbot v2 API (feature-flagged, off by default)."""

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from core.dependencies import get_current_user
from database import get_db
from models.user import User
from schemas.chatbot import ChatMessageRequest, ChatTurnResponse
from services.chatbot_v2 import service as chatbot_v2
from services.chatbot_v2.config import ensure_enabled

router = APIRouter(prefix="/chatbot-v2", tags=["Chatbot v2"])
CurrentUser = Annotated[User, Depends(get_current_user)]
Db = Annotated[Session, Depends(get_db)]


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _validated_events(turn: ChatTurnResponse):
    content = turn.assistant_message.content
    for index in range(0, len(content), 120):
        yield _sse("delta", {"text": content[index:index + 120]})
    yield _sse("done", turn.model_dump(mode="json"))


@router.post(
    "/message",
    response_model=ChatTurnResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def send_message(
    request: ChatMessageRequest,
    current_user: CurrentUser,
    db: Db,
    stream: bool = Query(False),
):
    ensure_enabled()
    turn = await chatbot_v2.send_message(
        db,
        current_user.id,
        request,
        user_phone_number=getattr(current_user, "phone_number", None),
    )
    if stream:
        return StreamingResponse(
            _validated_events(turn),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
    return turn
