import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken

from .config import settings


def _fernet() -> Fernet:
    if settings.browser_credential_encryption_key:
        try:
            return Fernet(settings.browser_credential_encryption_key.encode("ascii"))
        except (ValueError, UnicodeEncodeError) as error:
            raise RuntimeError(
                "BROWSER_CREDENTIAL_ENCRYPTION_KEY must be a valid Fernet key."
            ) from error
    if (
        len(settings.jwt_secret) < 32
        or "change-me" in settings.jwt_secret.casefold()
        or "your-private" in settings.jwt_secret.casefold()
    ):
        raise RuntimeError(
            "Set BROWSER_CREDENTIAL_ENCRYPTION_KEY or a strong JWT_SECRET before storing browser credentials."
        )
    derived_key = hmac.new(
        settings.jwt_secret.encode("utf-8"),
        b"vesper-browser-credentials-v1",
        hashlib.sha256,
    ).digest()
    return Fernet(base64.urlsafe_b64encode(derived_key))


def encrypt_browser_credential(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_browser_credential(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, ValueError) as error:
        raise RuntimeError("Could not decrypt a saved browser credential.") from error
