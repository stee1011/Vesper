import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from ..models.database import SystemModel, User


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
    return model_id in {settings.nvidia_model, settings.nemotron_model, settings.premium_model}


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
