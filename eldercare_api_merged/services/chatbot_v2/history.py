"""Owner-scoped conversation history and turn persistence (reuses v1 DB tables)."""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.config import settings
from models import CareGroup, PatientProfile
from models.chatbot import ChatConversation, ChatMessage
from schemas.chatbot import (
    AnswerKind,
    ChatEvidence,
    ChatMessageRequest,
    ChatMessageResponse,
    ChatTurnResponse,
)
from services.chatbot_context import MAX_HISTORY_MESSAGES, bounded_history


def _owned_conversations(user_id: int):
    return (
        select(ChatConversation)
        .join(PatientProfile, ChatConversation.patient_profile_id == PatientProfile.id)
        .join(CareGroup, PatientProfile.care_group_id == CareGroup.id)
        .where(ChatConversation.user_id == user_id, CareGroup.owner_user_id == user_id)
    )


def _get_conversation(db: Session, user_id: int, conversation_id: UUID, *, lock: bool = False):
    query = _owned_conversations(user_id).where(ChatConversation.id == conversation_id)
    if lock:
        query = query.with_for_update(of=ChatConversation).execution_options(populate_existing=True)
    conversation = db.scalar(query)
    if conversation is None:
        raise HTTPException(404, "Chat conversation not found.")
    return conversation


def prepare_conversation(db: Session, user_id: int, request: ChatMessageRequest):
    """Verify conversation & patient ownership and load bounded saved history."""
    try:
        conversation = _get_conversation(db, user_id, request.conversation_id)
        if conversation.patient_profile_id != request.patient_profile_id:
            raise HTTPException(404, "Chat conversation not found for this patient.")
        patient_row = db.execute(
            select(PatientProfile.relationship_type, PatientProfile.linked_user_id)
            .join(CareGroup, PatientProfile.care_group_id == CareGroup.id)
            .where(
                PatientProfile.id == request.patient_profile_id,
                CareGroup.owner_user_id == user_id,
            )
        ).first()
        raw_rel = patient_row[0] if patient_row is not None else None
        rel = raw_rel.strip().lower() if isinstance(raw_rel, str) and raw_rel.strip() else None
        linked_uid = patient_row[1] if patient_row is not None else None
        profile_context = {
            "relationship": rel,
            "is_linked_to_current_user": bool(linked_uid is not None and linked_uid == user_id),
        }
        poc = conversation.poc
        turn_count = conversation.turn_count
        messages = db.scalars(
            select(ChatMessage)
            .where(ChatMessage.conversation_id == conversation.id)
            .order_by(ChatMessage.sequence.desc())
            .limit(MAX_HISTORY_MESSAGES)
        ).all()
        history = bounded_history(reversed(messages))
        return poc, turn_count, history, profile_context
    finally:
        # Release the read transaction and connection before running analysis or any model call.
        db.rollback()


def save_turn(
    db: Session,
    user_id: int,
    request: ChatMessageRequest,
    turn_count: int,
    poc: bool,
    answer: str,
    answer_kind: AnswerKind,
    evidence: list[ChatEvidence],
    is_synthetic: bool | None = None,
    *,
    local_report_answer: bool = False,
) -> ChatTurnResponse:
    """Persist user and assistant messages atomically with optimistic concurrency."""
    try:
        conversation = _get_conversation(db, user_id, request.conversation_id, lock=True)
        if conversation.patient_profile_id != request.patient_profile_id or conversation.poc != poc:
            raise HTTPException(404, "Chat conversation not found for this patient.")
        if conversation.turn_count != turn_count:
            raise HTTPException(409, "The conversation changed. Please retry your message.")
        user_message = ChatMessage(
            conversation_id=conversation.id,
            sequence=turn_count * 2 + 1,
            role="user",
            content=request.message,
            evidence=[],
        )
        assistant_message = ChatMessage(
            conversation_id=conversation.id,
            sequence=turn_count * 2 + 2,
            role="assistant",
            content=answer.strip(),
            evidence=[item.model_dump(mode="json") for item in evidence],
            answer_kind=answer_kind,
        )
        conversation.turn_count += 1
        conversation.updated_at = datetime.now(timezone.utc)
        db.add_all([user_message, assistant_message])
        db.flush()
        response = ChatTurnResponse(
            conversation_id=conversation.id,
            model="reported_values" if local_report_answer else settings.openai_chatbot_model,
            synthetic_test_only=poc if is_synthetic is None else is_synthetic,
            user_message=ChatMessageResponse.model_validate(user_message),
            assistant_message=ChatMessageResponse.model_validate(assistant_message),
        )
        db.commit()
        return response
    except Exception:
        db.rollback()
        raise
