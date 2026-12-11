import json
import asyncio
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import select
import httpx

from ..core.config import settings
from ..core.dependencies import get_current_user
from ..core.security import hash_password, verify_password, create_access_token
from ..core.persona import SYSTEM_INSTRUCTIONS
from ..models.database import get_db, User, Conversation, Message, UserSettings
from ..schemas.schemas import (
    RegisterRequest, LoginRequest, TokenResponse, UserResponse,
    ConversationCreate, ConversationUpdate, ConversationResponse,
    MessageCreate, MessageUpdate, MessageResponse, SettingsResponse,
    SettingsUpdate, ChangePasswordRequest,
)

router = APIRouter()


def owned_conversation(db: Session, conversation_id: int, user: User) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if not conversation or conversation.user_id != user.id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation


@router.post("/auth/register", response_model=UserResponse)
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    if payload.password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="Passwords do not match")
    if db.scalar(select(User).where((User.email == str(payload.email)) | (User.username == payload.username))):
        raise HTTPException(status_code=409, detail="Email or username already exists")
    user = User(username=payload.username, email=str(payload.email), password_hash=hash_password(payload.password))
    db.add(user)
    db.flush()
    db.add(UserSettings(user_id=user.id))
    db.commit()
    db.refresh(user)
    return user


@router.post("/auth/login", response_model=TokenResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == str(payload.email)))
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return TokenResponse(access_token=create_access_token(str(user.id)))


@router.get("/auth/me", response_model=UserResponse)
def me(user: User = Depends(get_current_user)):
    return user


@router.post("/auth/change-password")
def change_password(payload: ChangePasswordRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    user.password_hash = hash_password(payload.new_password)
    db.commit()
    return {"status": "ok"}


@router.post("/auth/logout")
def logout():
    return {"status": "ok"}


@router.delete("/auth/account")
def delete_account(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    db.delete(user)
    db.commit()
    return {"status": "ok"}


@router.get("/conversations", response_model=list[ConversationResponse])
def conversations(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return db.scalars(select(Conversation).where(Conversation.user_id == user.id).order_by(Conversation.updated_at.desc())).all()


@router.post("/conversations", response_model=ConversationResponse)
def create_conversation(payload: ConversationCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    conversation = Conversation(user_id=user.id, title=payload.title)
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    return conversation


@router.get("/conversations/{conversation_id}", response_model=ConversationResponse)
def get_conversation(conversation_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return owned_conversation(db, conversation_id, user)


@router.patch("/conversations/{conversation_id}", response_model=ConversationResponse)
def rename_conversation(conversation_id: int, payload: ConversationUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    conversation = owned_conversation(db, conversation_id, user)
    conversation.title = payload.title
    db.commit()
    db.refresh(conversation)
    return conversation


@router.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    conversation = owned_conversation(db, conversation_id, user)
    db.delete(conversation)
    db.commit()
    return {"status": "ok"}


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageResponse])
def messages(conversation_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    owned_conversation(db, conversation_id, user)
    return db.scalars(select(Message).where(Message.conversation_id == conversation_id).order_by(Message.id.asc())).all()


@router.post("/conversations/{conversation_id}/messages", response_model=MessageResponse)
def add_message(conversation_id: int, payload: MessageCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    owned_conversation(db, conversation_id, user)
    message = Message(conversation_id=conversation_id, role="user", content=payload.content)
    db.add(message)
    db.commit()
    db.refresh(message)
    return message


@router.patch("/messages/{message_id}", response_model=MessageResponse)
def update_message(message_id: int, payload: MessageUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    message = db.get(Message, message_id)
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")
    conversation = db.get(Conversation, message.conversation_id)
    if not conversation or conversation.user_id != user.id:
        raise HTTPException(status_code=404, detail="Message not found")
    message.content = payload.content
    db.commit()
    db.refresh(message)
    return message


@router.delete("/messages/{message_id}")
def delete_message(message_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    message = db.get(Message, message_id)
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")
    conversation = db.get(Conversation, message.conversation_id)
    if not conversation or conversation.user_id != user.id:
        raise HTTPException(status_code=404, detail="Message not found")
    db.delete(message)
    db.commit()
    return {"status": "ok"}


@router.get("/settings", response_model=SettingsResponse)
def get_settings(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    record = db.scalar(select(UserSettings).where(UserSettings.user_id == user.id))
    if not record:
        record = UserSettings(user_id=user.id)
        db.add(record)
        db.commit()
        db.refresh(record)
    return record


@router.patch("/settings", response_model=SettingsResponse)
def update_settings(payload: SettingsUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    record = db.scalar(select(UserSettings).where(UserSettings.user_id == user.id))
    if not record:
        record = UserSettings(user_id=user.id)
        db.add(record)
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(record, field, value)
    db.commit()
    db.refresh(record)
    return record


@router.post("/conversations/{conversation_id}/stream")
async def stream_message(conversation_id: int, payload: MessageCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    conversation = owned_conversation(db, conversation_id, user)
    user_message = Message(conversation_id=conversation_id, role="user", content=payload.content)
    db.add(user_message)
    db.flush()
    assistant = Message(conversation_id=conversation_id, role="assistant", content="", reasoning_content="", status="streaming")
    db.add(assistant)
    db.commit()
    db.refresh(assistant)

    if conversation.title == "New conversation":
        conversation.title = payload.content.strip().replace("\n", " ")[:60]
        db.commit()

    history = db.scalars(select(Message).where(Message.conversation_id == conversation_id).order_by(Message.id.asc())).all()
    model_messages = [
        {"role": "system", "content": SYSTEM_INSTRUCTIONS},
        *[
            {"role": m.role, "content": m.content}
            for m in history
            if m.status != "streaming" or m.id != assistant.id
        ],
    ]
    settings_row = db.scalar(select(UserSettings).where(UserSettings.user_id == user.id))
    model = conversation.model if conversation.model else (settings_row.preferred_model if settings_row else settings.nvidia_model)

    async def event_stream():
        content_parts = []
        reasoning_parts = []
        interrupted = False
        try:
            if not settings.nvidia_api_key:
                yield "event: error\ndata: NVIDIA_API_KEY is not configured on the server\n\n"
                assistant.status = "error"
                db.commit()
                return
            headers = {
                "Authorization": f"Bearer {settings.nvidia_api_key}",
                "Accept": "text/event-stream",
                "Content-Type": "application/json",
            }
            body = {
                "model": model,
                "messages": model_messages,
                "temperature": settings_row.temperature if settings_row else 1,
                "top_p": settings_row.top_p if settings_row else 1,
                "max_tokens": settings_row.max_tokens if settings_row else 1024,
                "stream": True,
                "reasoning_effort": settings_row.reasoning_effort if settings_row else "high",
            }
            async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
                async with client.stream("POST", settings.nvidia_api_url, headers=headers, json=body) as response:
                    if response.status_code >= 400:
                        error_text = await response.aread()
                        yield f"event: error\ndata: {error_text.decode('utf-8', 'replace')[:2000]}\n\n"
                        assistant.status = "error"
                        db.commit()
                        return
                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        if line.startswith("data:"):
                            data = line[5:].strip()
                            if data == "[DONE]":
                                yield "event: done\ndata: [DONE]\n\n"
                                break
                            try:
                                payload = json.loads(data)
                            except json.JSONDecodeError:
                                continue
                            delta = payload.get("choices", [{}])[0].get("delta", {})
                            reasoning = delta.get("reasoning_content")
                            content = delta.get("content")
                            if reasoning:
                                reasoning_parts.append(reasoning)
                                yield f"event: reasoning\ndata: {json.dumps({'text': reasoning})}\n\n"
                            if content:
                                content_parts.append(content)
                                yield f"event: content\ndata: {json.dumps({'text': content})}\n\n"
            assistant.status = "complete"
        except asyncio.CancelledError:
            interrupted = True
        except (httpx.HTTPError, Exception) as exc:
            yield f"event: error\ndata: {str(exc)[:2000]}\n\n"
            assistant.status = "error"
        finally:
            assistant.content = "".join(content_parts)
            assistant.reasoning_content = "".join(reasoning_parts)
            if interrupted:
                assistant.status = "interrupted"
            db.commit()

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
