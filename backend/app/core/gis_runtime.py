import json
import logging
from typing import Any

import httpx

from .config import settings

logger = logging.getLogger(__name__)
MAX_GIS_FILE_BYTES = 20 * 1024 * 1024
MAX_MAP_BYTES = 12 * 1024 * 1024


class GISRuntimeUnavailable(RuntimeError):
    pass


class GISProcessingError(ValueError):
    pass


class GISManager:
    def _headers(self) -> dict[str, str]:
        if not settings.gis_worker_token:
            raise GISRuntimeUnavailable("QGIS worker authentication is not configured.")
        return {"Authorization": f"Bearer {settings.gis_worker_token}"}

    def _request(
        self,
        path: str,
        filename: str,
        content: bytes,
        fields: dict[str, str] | None = None,
    ) -> httpx.Response:
        if not content or len(content) > MAX_GIS_FILE_BYTES:
            raise GISProcessingError("GIS input must be between 1 byte and 20 MB.")
        try:
            with httpx.Client(timeout=httpx.Timeout(120.0)) as client:
                response = client.post(
                    f"{settings.gis_worker_url.rstrip('/')}/{path}",
                    headers=self._headers(),
                    data=fields or {},
                    files={"file": (filename, content, "application/octet-stream")},
                )
        except httpx.HTTPError as error:
            logger.warning("QGIS worker request failed: %s", type(error).__name__)
            raise GISRuntimeUnavailable(
                "The isolated QGIS worker is unavailable. Check the gis-worker service."
            ) from error
        if response.status_code >= 500:
            logger.warning("QGIS worker returned HTTP %s", response.status_code)
            raise GISRuntimeUnavailable(f"The QGIS worker failed with HTTP {response.status_code}.")
        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = {}
            detail = body.get("detail") if isinstance(body, dict) else None
            raise GISProcessingError(
                str(detail or response.text[:1000] or f"QGIS rejected the request ({response.status_code}).")
            )
        return response

    def inspect(
        self,
        filename: str,
        content: bytes,
        layer_name: str = "",
        longitude_field: str = "",
        latitude_field: str = "",
    ) -> dict[str, Any]:
        response = self._request(
            "inspect",
            filename,
            content,
            {
                "layer_name": layer_name,
                "longitude_field": longitude_field,
                "latitude_field": latitude_field,
            },
        )
        try:
            result = response.json()
        except ValueError as error:
            raise GISProcessingError("QGIS returned invalid dataset metadata.") from error
        if not isinstance(result, dict):
            raise GISProcessingError("QGIS returned an unexpected dataset summary.")
        return result

    def render(
        self,
        filename: str,
        content: bytes,
        *,
        title: str = "",
        field_name: str = "",
        style: str = "auto",
        layer_name: str = "",
        longitude_field: str = "",
        latitude_field: str = "",
    ) -> tuple[dict[str, Any], bytes]:
        response = self._request(
            "render",
            filename,
            content,
            {
                "title": title,
                "field_name": field_name,
                "style": style,
                "layer_name": layer_name,
                "longitude_field": longitude_field,
                "latitude_field": latitude_field,
            },
        )
        if response.headers.get("content-type", "").split(";", 1)[0] != "image/png":
            raise GISProcessingError("QGIS returned an unexpected map image format.")
        if not response.content or len(response.content) > MAX_MAP_BYTES:
            raise GISProcessingError("QGIS returned an empty or oversized map image.")
        raw_metadata = response.headers.get("X-Map-Metadata", "{}")
        try:
            metadata = json.loads(raw_metadata)
        except json.JSONDecodeError as error:
            raise GISProcessingError("QGIS returned invalid map metadata.") from error
        if not isinstance(metadata, dict):
            raise GISProcessingError("QGIS returned invalid map metadata.")
        return metadata, response.content


gis_manager = GISManager()
