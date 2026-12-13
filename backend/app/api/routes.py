import json
import asyncio
import hmac
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import select
import httpx

from ..core.config import settings
from ..core.dependencies import get_current_user
from ..core.security import hash_password, verify_password, create_access_token
from ..core.persona import SYSTEM_INSTRUCTIONS
from ..core.multimodal import build_multimodal_content
from ..core.model_requests import apply_model_overrides
from ..models.database import get_db, User, Conversation, Message, MessageAttachment, UserSettings, PremiumEntitlement
from ..schemas.schemas import (
    RegisterRequest, LoginRequest, TokenResponse, UserResponse,
    ConversationCreate, ConversationUpdate, ConversationModelUpdate, ConversationResponse,
    MessageCreate, MessageUpdate, MessageResponse, SettingsResponse,
    SettingsUpdate, PremiumUnlockRequest, ChangePasswordRequest,
)

router = APIRouter()


def owned_conversation(db: Session, conversation_id: int, user: User) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if not conversation or conversation.user_id != user.id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation


def premium_enabled(db: Session, user: User) -> bool:
    return db.get(PremiumEntitlement, user.id) is not None


def validate_model_access(model: str, db: Session, user: User) -> None:
    if model not in {settings.nvidia_model, settings.minimax_model, settings.premium_model}:
        raise HTTPException(status_code=400, detail="Unsupported model")
    if model in {settings.minimax_model, settings.premium_model} and not premium_enabled(db, user):
        raise HTTPException(status_code=403, detail="Unlock premium access before selecting this model")


def create_message_attachments(payload: MessageCreate) -> list[MessageAttachment]:
    return [
        MessageAttachment(name=item.name, media_type=item.media_type, data_url=item.data_url)
        for item in payload.attachments
    ]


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


@router.get("/models")
def models(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    unlocked = premium_enabled(db, user)
    return {
        "premium_enabled": unlocked,
        "premium_configured": bool(settings.premium_access_code),
        "models": [
            {"id": settings.nvidia_model, "name": "Inkling 2 Mini", "tier": "standard", "description": "Balanced everyday assistant", "supports_images": True},
            {"id": settings.minimax_model, "name": "Minimax M3.1 Flash", "tier": "premium", "description": "NVIDIA · Flash model", "supports_images": False},
            {"id": settings.premium_model, "name": "Step 5 Preview", "tier": "premium", "description": "StepFun · Preview model", "supports_images": True},
        ],
    }


@router.post("/premium/unlock")
def unlock_premium(payload: PremiumUnlockRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if not settings.premium_access_code:
        raise HTTPException(status_code=503, detail="Premium access is not configured on the server")
    if not hmac.compare_digest(payload.code.encode("utf-8"), settings.premium_access_code.encode("utf-8")):
        raise HTTPException(status_code=403, detail="That access code is not valid")
    if not premium_enabled(db, user):
        db.add(PremiumEntitlement(user_id=user.id))
        db.commit()
    return {"premium_enabled": True}


@router.post("/conversations", response_model=ConversationResponse)
def create_conversation(payload: ConversationCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    settings_row = db.scalar(select(UserSettings).where(UserSettings.user_id == user.id))
    model = payload.model or (settings_row.preferred_model if settings_row else settings.nvidia_model)
    validate_model_access(model, db, user)
    conversation = Conversation(user_id=user.id, title=payload.title, model=model)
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


@router.patch("/conversations/{conversation_id}/model", response_model=ConversationResponse)
def update_conversation_model(
    conversation_id: int,
    payload: ConversationModelUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    conversation = owned_conversation(db, conversation_id, user)
    validate_model_access(payload.model, db, user)
    conversation.model = payload.model
    settings_row = db.scalar(select(UserSettings).where(UserSettings.user_id == user.id))
    if not settings_row:
        settings_row = UserSettings(user_id=user.id)
        db.add(settings_row)
    settings_row.preferred_model = payload.model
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
    return db.scalars(
        select(Message)
        .options(selectinload(Message.attachments))
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.id.asc())
    ).all()


@router.post("/conversations/{conversation_id}/messages", response_model=MessageResponse)
def add_message(conversation_id: int, payload: MessageCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    conversation = owned_conversation(db, conversation_id, user)
    if payload.attachments:
        if conversation.model not in {settings.nvidia_model, settings.premium_model}:
            raise HTTPException(status_code=400, detail="The selected model does not support image input")
        validate_model_access(conversation.model, db, user)
    message = Message(
        conversation_id=conversation_id,
        role="user",
        content=payload.content,
        attachments=create_message_attachments(payload),
    )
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
    updates = payload.model_dump(exclude_none=True)
    if "preferred_model" in updates:
        validate_model_access(updates["preferred_model"], db, user)
    for field, value in updates.items():
        setattr(record, field, value)
    db.commit()
    db.refresh(record)
    return record


@router.post("/conversations/{conversation_id}/stream")
async def stream_message(conversation_id: int, payload: MessageCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    conversation = owned_conversation(db, conversation_id, user)
    settings_row = db.scalar(select(UserSettings).where(UserSettings.user_id == user.id))
    model = conversation.model if conversation.model else (settings_row.preferred_model if settings_row else settings.nvidia_model)
    if payload.attachments and model not in {settings.nvidia_model, settings.premium_model}:
        raise HTTPException(status_code=400, detail="The selected model does not support image input")
    if payload.attachments:
        validate_model_access(model, db, user)

    user_message = Message(
        conversation_id=conversation_id,
        role="user",
        content=payload.content,
        attachments=create_message_attachments(payload),
    )
    db.add(user_message)
    db.flush()
    assistant = Message(conversation_id=conversation_id, role="assistant", content="", reasoning_content="", status="streaming")
    db.add(assistant)
    db.commit()
    db.refresh(assistant)

    if conversation.title == "New conversation":
        title = payload.content.strip().replace("\n", " ")[:60]
        conversation.title = title or "Image message"
        db.commit()

    history = db.scalars(
        select(Message)
        .options(selectinload(Message.attachments))
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.id.asc())
    ).all()
    recent_image_ids = {
        attachment.id
        for message in history
        for attachment in message.attachments
    }
    recent_image_ids = set(sorted(recent_image_ids)[-8:])
    image_input_supported = model in {settings.nvidia_model, settings.premium_model}
    model_messages = [{"role": "system", "content": SYSTEM_INSTRUCTIONS}]
    for message in history:
        if message.status == "streaming" and message.id == assistant.id:
            continue
        message_attachments = [
            attachment for attachment in message.attachments
            if image_input_supported and attachment.id in recent_image_ids
        ]
        message_content = message.content
        if message.role == "user" and message.attachments:
            if not image_input_supported:
                unavailable_note = "[An image was attached earlier, but this model cannot inspect images.]"
                message_content = f"{message_content}\n\n{unavailable_note}".strip()
            elif len(message_attachments) != len(message.attachments):
                omitted_note = "[Some older images were omitted from the model context to limit request size.]"
                message_content = f"{message_content}\n\n{omitted_note}".strip()
            message_content = build_multimodal_content(
                message_content,
                [attachment.data_url for attachment in message_attachments],
            )
        item = {"role": message.role, "content": message_content}
        if model == settings.premium_model and message.role == "assistant" and message.reasoning_content:
            item["reasoning_content"] = message.reasoning_content
        model_messages.append(item)

    async def event_stream():
        content_parts = []
        reasoning_parts = []
        interrupted = False
        truncated = False
        failure_message = ""
        truncation_message = "The model reached its output-token limit before completing a final answer. Increase Max tokens in Settings and try again."
        try:
            if not settings.nvidia_api_key:
                failure_message = "NVIDIA_API_KEY is not configured on the server."
                yield f"event: error\ndata: {failure_message}\n\n"
                assistant.status = "error"
                db.commit()
                return
            headers = {
                "Authorization": f"Bearer {settings.nvidia_api_key}",
                "Accept": "text/event-stream",
                "Content-Type": "application/json",
            }
            configured_max_tokens = settings_row.max_tokens if settings_row else 1024
            # Step 5 uses the output budget for reasoning as well as its final answer.
            body = {
                "model": model,
                "messages": model_messages,
                "temperature": settings_row.temperature if settings_row else 1,
                "top_p": settings_row.top_p if settings_row else 1,
                "max_tokens": max(configured_max_tokens, 4096) if model == settings.premium_model else configured_max_tokens,
                "stream": True,
            }
            apply_model_overrides(
                body,
                model,
                settings.premium_model,
                settings.minimax_model,
                settings_row.reasoning_effort if settings_row else "high",
            )
            async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
                async with client.stream("POST", settings.nvidia_api_url, headers=headers, json=body) as response:
                    if response.status_code >= 400:
                        error_text = await response.aread()
                        if response.status_code in {429, 503}:
                            failure_message = "This model is busy right now. Please try again in a moment."
                        else:
                            failure_message = f"The model provider rejected the request (HTTP {response.status_code}). Check the model and API configuration."
                        yield f"event: error\ndata: {failure_message}\n\n"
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
                            choice = payload.get("choices", [{}])[0]
                            delta = choice.get("delta", {})
                            reasoning = delta.get("reasoning_content")
                            content = delta.get("content")
                            if reasoning:
                                reasoning_parts.append(reasoning)
                                yield f"event: reasoning\ndata: {json.dumps({'text': reasoning})}\n\n"
                            if content:
                                content_parts.append(content)
                                yield f"event: content\ndata: {json.dumps({'text': content})}\n\n"
                            if choice.get("finish_reason") == "length":
                                truncated = True
                                assistant.status = "error"
                                yield f"event: error\ndata: {truncation_message}\n\n"
                                break
            if not truncated and not content_parts:
                failure_message = "The model finished without a final answer. Please try again or increase Max tokens."
                assistant.status = "error"
                yield f"event: error\ndata: {failure_message}\n\n"
            elif not truncated:
                assistant.status = "complete"
        except asyncio.CancelledError:
            interrupted = True
        except (httpx.HTTPError, Exception) as exc:
            failure_message = "The model provider request failed. Check the API connection and try again."
            yield f"event: error\ndata: {str(exc)[:2000]}\n\n"
            assistant.status = "error"
        finally:
            assistant.content = "".join(content_parts)
            if truncated:
                assistant.content = f"{assistant.content}\n\n{truncation_message}".strip()
            elif failure_message and not assistant.content:
                assistant.content = failure_message
            assistant.reasoning_content = "".join(reasoning_parts)
            if interrupted:
                assistant.status = "interrupted"
            db.commit()

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
