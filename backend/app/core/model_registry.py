import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from ..models.database import SystemModel, User


GOOGLE_MODEL_DETAILS = {
    "gemini-3.5-flash-lite": (
        "Gemini 3.5 Flash-Lite",
        "Google · Fast, cost-efficient multimodal chat",
    ),
    "gemini-4-hydrogen": (
        "Gemini 4 Hydrogen",
        "Google · Fast reasoning and coding",
    ),
    "gemini-4-neon": (
        "Gemini 4 Neon",
        "Google · Frontier reasoning with fast responses",
    ),
    "gemini-4-carbon": (
        "Gemini 4 Carbon",
        "Google · Advanced reasoning for complex work",
    ),
    "gemini-helium": (
        "Gemini Helium",
        "Google · Balanced model for high-volume tasks",
    ),
    "gemma-4-26b-a4b-it": (
        "Gemma 4 26B A4B",
        "Google · Open-weight mixture-of-experts model",
    ),
    "gemma-4-31b-it": (
        "Gemma 4 31B",
        "Google · Open-weight dense model",
    ),
}
GEMMA_MODEL_IDS = {"gemma-4-26b-a4b-it", "gemma-4-31b-it"}


def is_google_model(model_id: str) -> bool:
    return model_id == settings.gemini_model or model_id in GOOGLE_MODEL_DETAILS


def is_gemma_model(model_id: str) -> bool:
    return model_id in GEMMA_MODEL_IDS


def google_model_options() -> list[dict[str, str | bool]]:
    model_ids = [settings.gemini_model]
    model_ids.extend(
        model_id for model_id in GOOGLE_MODEL_DETAILS if model_id != settings.gemini_model
    )
    options = []
    for model_id in model_ids:
        name, description = GOOGLE_MODEL_DETAILS.get(
            model_id, (model_id, "Google · Gemini API chat model")
        )
        options.append(
            {
                "id": model_id,
                "name": name,
                "tier": "premium",
                "description": description,
                "supports_images": True,
            }
        )
    return options


def is_groq_model(model_id: str) -> bool:
    return model_id == settings.groq_model


def groq_model_options() -> list[dict[str, str | bool]]:
    return [
        {
            "id": settings.groq_model,
            "name": "GPT-OSS 120B (Groq)",
            "tier": "premium",
            "description": "Groq · Open-weight reasoning model",
            "supports_images": False,
        }
    ]


def is_developer(user: User) -> bool:
    return bool(settings.developer_email) and hmac.compare_digest(
        user.email.strip().casefold(),
        settings.developer_email.strip().casefold(),
    )


def get_registered_model(db: Session, model_id: str) -> SystemModel | None:
    return db.scalar(select(SystemModel).where(SystemModel.model_id == model_id))


def supports_images(db: Session, model_id: str) -> bool:
    model = get_registered_model(db, model_id)
    if model:
        return model.supports_images
    return is_google_model(model_id) or model_id in {
        settings.nvidia_model,
        settings.nemotron_model,
        settings.premium_model,
    }


def encrypt_api_key(api_key: str) -> str:
    return _fernet().encrypt(api_key.encode("utf-8")).decode("ascii")


def decrypt_api_key(model: SystemModel) -> str:
    try:
        return _fernet().decrypt(model.encrypted_api_key.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, ValueError) as error:
        raise RuntimeError("Could not decrypt the registered model API key") from error


def _fernet() -> Fernet:
    if settings.model_key_encryption_key:
        try:
            return Fernet(settings.model_key_encryption_key.encode("ascii"))
        except (ValueError, UnicodeEncodeError) as error:
            raise RuntimeError("MODEL_KEY_ENCRYPTION_KEY must be a valid Fernet key") from error
    if not settings.jwt_secret or settings.jwt_secret == "change-me-in-production":
        raise RuntimeError(
            "Set MODEL_KEY_ENCRYPTION_KEY or a strong JWT_SECRET before storing provider keys"
        )
    derived_key = hmac.new(
        settings.jwt_secret.encode("utf-8"),
        b"vesper-system-model-api-keys-v1",
        hashlib.sha256,
    ).digest()
    return Fernet(base64.urlsafe_b64encode(derived_key))
