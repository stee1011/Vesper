import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..core.config import settings
from ..core.dependencies import get_current_user
from ..models.database import BrowserAction, Conversation, User, engine, get_db

router = APIRouter()


def _accessible_conversation(db: DbSession, conversation_id: int, user: User) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if not conversation or (
        conversation.user_id != user.id and not settings.share_conversations_across_users
    ):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation


def browser_action_response(record: BrowserAction) -> dict[str, Any]:
    return {
        "id": record.id,
        "message_id": record.message_id,
        "action": record.action,
        "status": record.status,
        "url": record.url,
        "title": record.title,
        "text": record.text,
        "error": record.error,
        "screenshot": record.screenshot,
        "pdf": record.pdf,
        "download_filename": record.download_filename,
        "download_path": record.download_path,
        "download_size": record.download_size,
        "download_media_type": record.download_media_type,
        "created_at": record.created_at.isoformat(),
    }


def record_browser_action(
    conversation_id: int,
    message_id: int,
    action: str,
    result: dict[str, Any],
) -> dict[str, Any]:
    with DbSession(engine) as db:
        record = BrowserAction(
            id=str(uuid.uuid4()),
            conversation_id=conversation_id,
            message_id=message_id,
            action=action,
            status=result.get("status", "error"),
            url=result.get("url", ""),
            title=result.get("title", ""),
            text=result.get("text", ""),
            error=result.get("error", ""),
            screenshot=result.get("screenshot", ""),
            pdf=result.get("pdf", ""),
            download_filename=result.get("download_filename", ""),
            download_path=result.get("download_path", ""),
            download_size=result.get("download_size", 0),
            download_media_type=result.get("download_media_type", ""),
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return browser_action_response(record)


@router.get("/conversations/{conversation_id}/browser/actions")
def browser_actions(
    conversation_id: int,
    db: DbSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _accessible_conversation(db, conversation_id, user)
    records = db.scalars(
        select(BrowserAction)
        .where(BrowserAction.conversation_id == conversation_id)
        .order_by(BrowserAction.created_at.asc(), BrowserAction.id.asc())
    ).all()
    return [browser_action_response(record) for record in records]
