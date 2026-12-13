from datetime import datetime
import base64
import binascii
from typing import Literal
from pydantic import BaseModel, EmailStr, Field, ValidationInfo, field_validator, model_validator


class RegisterRequest(BaseModel):
    username: str = Field(min_length=2, max_length=80)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    confirm_password: str


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserResponse(BaseModel):
    id: int
    username: str
    email: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ConversationCreate(BaseModel):
    title: str = "New conversation"
    model: str | None = Field(default=None, min_length=1, max_length=200)


class ConversationUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class ConversationModelUpdate(BaseModel):
    model: str = Field(min_length=1, max_length=200)


class ConversationResponse(BaseModel):
    id: int
    title: str
    model: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class MessageAttachmentResponse(BaseModel):
    id: int
    name: str
    media_type: str
    data_url: str

    model_config = {"from_attributes": True}


class MessageResponse(BaseModel):
    id: int
    role: str
    content: str
    reasoning_content: str
    status: str
    created_at: datetime
    attachments: list[MessageAttachmentResponse] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class ImageAttachmentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    media_type: Literal["image/jpeg", "image/png", "image/webp", "image/gif"]
    data_url: str = Field(max_length=7_000_000)

    @field_validator("data_url")
    @classmethod
    def validate_data_url(cls, value: str, info: ValidationInfo) -> str:
        media_type = info.data.get("media_type")
        prefix = f"data:{media_type};base64,"
        if not value.startswith(prefix):
            raise ValueError("Image data must be a base64 data URL matching its media type")

        try:
            image_data = base64.b64decode(value[len(prefix):], validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError("Image data must contain valid base64") from error

        if not image_data or len(image_data) > 5 * 1024 * 1024:
            raise ValueError("Each image must be smaller than 5 MB")

        signature_matches = {
            "image/jpeg": image_data.startswith(b"\xff\xd8\xff"),
            "image/png": image_data.startswith(b"\x89PNG\r\n\x1a\n"),
            "image/gif": image_data.startswith((b"GIF87a", b"GIF89a")),
            "image/webp": image_data.startswith(b"RIFF") and image_data[8:12] == b"WEBP",
        }
        if not signature_matches[media_type]:
            raise ValueError("Image data does not match the declared format")
        return value


class MessageCreate(BaseModel):
    content: str = Field(default="", max_length=20000)
    attachments: list[ImageAttachmentCreate] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def validate_content_or_attachment(self) -> "MessageCreate":
        if not self.content.strip() and not self.attachments:
            raise ValueError("Message text or at least one image is required")
        total_size = sum(
            len(base64.b64decode(item.data_url.split(",", 1)[1], validate=True))
            for item in self.attachments
        )
        if total_size > 12 * 1024 * 1024:
            raise ValueError("Combined images must be smaller than 12 MB")
        return self


class MessageUpdate(BaseModel):
    content: str = Field(min_length=1, max_length=20000)


class SettingsResponse(BaseModel):
    preferred_model: str
    temperature: float
    top_p: float
    max_tokens: int
    reasoning_effort: str
    theme: str

    model_config = {"from_attributes": True}


class SettingsUpdate(BaseModel):
    preferred_model: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, ge=0, le=1)
    max_tokens: int | None = Field(default=None, ge=1, le=4096)
    reasoning_effort: str | None = Field(default=None, pattern="^(low|medium|high)$")
    theme: str | None = Field(default=None, pattern="^(light|dark)$")


class PremiumUnlockRequest(BaseModel):
    code: str = Field(min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)
