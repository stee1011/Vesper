from datetime import datetime
import base64
import binascii
import re
from typing import Literal
from urllib.parse import urlsplit
from pydantic import BaseModel, EmailStr, Field, SecretStr, ValidationInfo, field_validator, model_validator
from ..core.browser_security import normalize_browser_origin, normalize_local_browser_origins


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
    is_developer: bool = False

    model_config = {"from_attributes": True}


def _validate_model_api_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        parsed.port
    except ValueError as error:
        raise ValueError("Enter a valid API URL") from error
    if (
        parsed.scheme not in {"http", "https"}
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("API URL must be an HTTP(S) URL without credentials, query, or fragment")
    if parsed.scheme != "https" and hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Non-local model API URLs must use HTTPS")
    return value.rstrip("/")


class SystemModelCreate(BaseModel):
    model_id: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=300)
    api_url: str = Field(min_length=1, max_length=1000)
    api_key: SecretStr = Field(min_length=1, max_length=8192)
    supports_images: bool = False
    tier: Literal["standard", "premium"] = "premium"

    @field_validator("api_url")
    @classmethod
    def validate_api_url(cls, value: str) -> str:
        return _validate_model_api_url(value)

    @field_validator("model_id", "name")
    @classmethod
    def trim_required_strings(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("This field cannot be blank")
        return trimmed

    @field_validator("api_key")
    @classmethod
    def validate_api_key(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("API key cannot be blank")
        return value


class SystemModelUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=300)
    api_url: str | None = Field(default=None, min_length=1, max_length=1000)
    api_key: SecretStr | None = Field(default=None, min_length=1, max_length=8192)
    supports_images: bool | None = None
    tier: Literal["standard", "premium"] | None = None

    @field_validator("api_url")
    @classmethod
    def validate_api_url(cls, value: str | None) -> str | None:
        return _validate_model_api_url(value) if value is not None else None

    @field_validator("api_key")
    @classmethod
    def validate_api_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().strip():
            raise ValueError("API key cannot be blank")
        return value


class SystemModelAdminResponse(BaseModel):
    id: int
    model_id: str
    name: str
    description: str
    api_url: str
    has_api_key: bool
    supports_images: bool
    tier: Literal["standard", "premium"]

    model_config = {"from_attributes": True}


MAX_SHARED_SKILL_CONTENT_CHARS = 40_000


class SharedSkillCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=400)
    content: str = Field(min_length=1, max_length=MAX_SHARED_SKILL_CONTENT_CHARS)
    enabled: bool = True

    @field_validator("name", "content")
    @classmethod
    def trim_required_strings(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("This field cannot be blank")
        return trimmed

    @field_validator("description")
    @classmethod
    def trim_description(cls, value: str) -> str:
        return value.strip()


class SharedSkillUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=400)
    content: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_SHARED_SKILL_CONTENT_CHARS,
    )
    enabled: bool | None = None

    @field_validator("name", "content")
    @classmethod
    def trim_optional_required_strings(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("This field cannot be blank")
        return trimmed

    @field_validator("description")
    @classmethod
    def trim_optional_description(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None


class SharedSkillResponse(BaseModel):
    id: int
    name: str
    description: str
    content: str
    enabled: bool
    updated_at: datetime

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
    user_id: int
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


class DashboardConfirmationResponse(BaseModel):
    id: str
    name: str
    description: str
    portlet_count: int
    charts: list[dict[str, str]] = Field(default_factory=list)
    status: Literal["pending", "processing", "saved", "cancelled", "failed", "expired"]
    expires_at: datetime
    page_id: int | None = None


class MessageResponse(BaseModel):
    id: int
    role: str
    content: str
    reasoning_content: str
    status: str
    created_at: datetime
    attachments: list[MessageAttachmentResponse] = Field(default_factory=list)
    dashboard_confirmation: DashboardConfirmationResponse | None = None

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
    document_ids: list[str] = Field(default_factory=list, max_length=4)
    browser_mode: bool = False
    use_saved_credentials: bool = False

    @model_validator(mode="after")
    def validate_content_or_attachment(self) -> "MessageCreate":
        if not self.content.strip() and not self.attachments and not self.document_ids:
            raise ValueError("Message text or at least one attachment is required")
        if len(set(self.document_ids)) != len(self.document_ids):
            raise ValueError("A document can only be attached once per message")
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
    local_browser_origins: list[str]
    drizby_auto_approve_dashboards: bool

    model_config = {"from_attributes": True}


class SettingsUpdate(BaseModel):
    preferred_model: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, ge=0, le=1)
    max_tokens: int | None = Field(default=None, ge=1, le=16384)
    reasoning_effort: str | None = Field(default=None, pattern="^(low|medium|high)$")
    theme: str | None = Field(default=None, pattern="^(light|dark)$")
    local_browser_origins: list[str] | None = Field(default=None, max_length=20)
    drizby_auto_approve_dashboards: bool | None = None

    @field_validator("local_browser_origins")
    @classmethod
    def validate_local_browser_origins(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return normalize_local_browser_origins(value)


class BrowserCredentialCreate(BaseModel):
    origin: str = Field(min_length=1, max_length=500)
    label: str = Field(min_length=1, max_length=120)
    username: SecretStr = Field(min_length=1, max_length=512)
    password: SecretStr = Field(min_length=1, max_length=2048)

    @field_validator("origin")
    @classmethod
    def validate_origin(cls, value: str) -> str:
        return normalize_browser_origin(value)

    @field_validator("label")
    @classmethod
    def trim_label(cls, value: str) -> str:
        label = value.strip()
        if not label:
            raise ValueError("Credential label cannot be blank.")
        return label


class BrowserCredentialResponse(BaseModel):
    id: int
    origin: str
    label: str
    created_at: datetime


class PremiumUnlockRequest(BaseModel):
    code: str = Field(min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)
