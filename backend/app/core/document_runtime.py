import logging
import mimetypes
import os
import re
import shutil
from pathlib import Path
from typing import Any

import httpx

from .config import settings

logger = logging.getLogger(__name__)
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024


class DocumentRuntimeUnavailable(RuntimeError):
    pass


class DocumentProcessingError(ValueError):
    pass


class DocumentStorageError(DocumentProcessingError):
    pass


class DocumentManager:
    def _headers(self) -> dict[str, str]:
        if not settings.document_worker_token:
            raise DocumentRuntimeUnavailable("Document worker authentication is not configured.")
        return {"Authorization": f"Bearer {settings.document_worker_token}"}

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            with httpx.Client(timeout=httpx.Timeout(90.0)) as client:
                response = client.request(
                    method,
                    f"{settings.document_worker_url.rstrip('/')}{path}",
                    headers=self._headers(),
                    **kwargs,
                )
        except httpx.HTTPError as error:
            logger.warning("Document worker request failed: %s", type(error).__name__)
            raise DocumentRuntimeUnavailable(
                "The isolated document worker is unavailable. Check the document-worker service."
            ) from error
        if response.status_code >= 500:
            logger.warning("Document worker returned HTTP %s", response.status_code)
            raise DocumentRuntimeUnavailable(
                f"The document worker failed with HTTP {response.status_code}."
            )
        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = {}
            detail = body.get("detail") if isinstance(body, dict) else None
            detail = detail or response.text[:1000].strip()
            raise DocumentProcessingError(
                detail or f"Document worker rejected the request ({response.status_code})."
            )
        if not response.content or len(response.content) > MAX_DOCUMENT_BYTES:
            raise DocumentProcessingError("Document worker returned an empty or oversized file.")
        return response

    def generate(self, payload: dict[str, Any]) -> tuple[str, str, bytes]:
        response = self._request("POST", "/generate", json=payload)
        filename = response.headers.get("X-Output-Filename", "vesper-document.docx")
        filename = Path(filename.replace("\\", "/")).name
        media_type = response.headers.get("content-type", "application/octet-stream").split(";", 1)[0]
        return filename, media_type, response.content

    def convert(
        self, filename: str, data: bytes, output_format: str
    ) -> tuple[str, str, bytes]:
        response = self._request(
            "POST",
            "/convert",
            data={"output_format": output_format},
            files={
                "file": (
                    filename,
                    data,
                    mimetypes.guess_type(filename)[0] or "application/octet-stream",
                )
            },
        )
        output_name = response.headers.get("X-Output-Filename", f"converted.{output_format}")
        output_name = Path(output_name.replace("\\", "/")).name
        media_type = response.headers.get("content-type", "application/octet-stream").split(";", 1)[0]
        return output_name, media_type, response.content

    @property
    def storage_root(self) -> Path:
        return Path(settings.document_storage_dir).resolve()

    def save_asset(
        self, conversation_id: int, asset_id: str, filename: str, content: bytes
    ) -> str:
        if len(content) > MAX_DOCUMENT_BYTES:
            raise DocumentProcessingError("Document exceeds the 20 MB storage limit.")
        extension = Path(filename).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", extension):
            raise DocumentProcessingError("Document filename has an unsupported extension.")
        relative = Path(str(conversation_id)) / f"{asset_id}{extension}"
        target = self.resolve_path(relative.as_posix())
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = target.with_suffix(target.suffix + ".tmp")
        try:
            temporary.write_bytes(content)
            os.replace(temporary, target)
        except OSError:
            temporary.unlink(missing_ok=True)
            raise
        return relative.as_posix()

    def resolve_path(self, relative_path: str) -> Path:
        root = self.storage_root
        target = (root / relative_path).resolve()
        if target == root or root not in target.parents:
            raise DocumentProcessingError("Invalid stored document path.")
        return target

    def remove_asset(self, relative_path: str) -> None:
        target = self.resolve_path(relative_path)
        if target.is_file():
            target.unlink()

    def remove_conversation(self, conversation_id: int) -> None:
        root = self.storage_root
        target = (root / str(conversation_id)).resolve()
        if target.parent != root:
            raise DocumentProcessingError("Invalid conversation document path.")
        if target.is_dir():
            shutil.rmtree(target)


document_manager = DocumentManager()
