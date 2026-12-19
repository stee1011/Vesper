import csv
import io
import json
import logging
import re
import stat
import unicodedata
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as DbSession

from ..core.config import settings
from ..core.dependencies import get_current_user
from ..core.document_runtime import (
    DocumentProcessingError,
    DocumentStorageError,
    document_manager,
)
from ..core.gis_runtime import GISProcessingError, gis_manager
from ..models.database import (
    Conversation,
    DocumentAsset,
    User,
    engine,
    get_db,
)

router = APIRouter()
logger = logging.getLogger(__name__)
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_UPLOAD_COUNT = 4
MAX_UPLOAD_BATCH_BYTES = 40 * 1024 * 1024
MAX_CONVERSATION_BYTES = 100 * 1024 * 1024
ALLOWED_EXTENSIONS = {
    ".docx", ".xlsx", ".pptx", ".pdf",
    ".geojson", ".gpkg", ".zip", ".csv", ".tif", ".tiff",
}
OFFICE_EXTENSIONS = {".docx", ".xlsx", ".pptx", ".pdf"}
GIS_EXTENSIONS = {".geojson", ".gpkg", ".zip", ".csv", ".tif", ".tiff"}
ARCHIVE_MARKERS = {
    ".docx": "word/document.xml",
    ".xlsx": "xl/workbook.xml",
    ".pptx": "ppt/presentation.xml",
}


def _accessible_conversation(db: DbSession, conversation_id: int, user: User) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if not conversation or (
        conversation.user_id != user.id and not settings.share_conversations_across_users
    ):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation


def _owned_conversation(db: DbSession, conversation_id: int, user: User) -> Conversation:
    conversation = _accessible_conversation(db, conversation_id, user)
    if conversation.user_id != user.id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation


def document_asset_response(asset: DocumentAsset) -> dict[str, Any]:
    return {
        "id": asset.id,
        "conversation_id": asset.conversation_id,
        "message_id": asset.message_id,
        "filename": asset.filename,
        "media_type": asset.media_type,
        "size": asset.size,
        "kind": asset.kind,
        "created_at": asset.created_at.isoformat(),
    }


def _safe_uploaded_filename(filename: str) -> str:
    basename = filename.replace("\\", "/").rsplit("/", 1)[-1]
    normalized = unicodedata.normalize("NFKC", basename)
    extension = Path(normalized).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail="Upload a DOCX, XLSX, PPTX, PDF, GeoJSON, GeoPackage, Shapefile ZIP, CSV, or GeoTIFF",
        )
    stem = Path(normalized).stem
    stem = re.sub(r"[\x00-\x1f\x7f]", "", stem)
    stem = re.sub(r"[^\w .()-]+", "_", stem, flags=re.UNICODE).strip(" .")
    if not stem:
        stem = "document"
    return f"{stem[:220]}{extension}"


def _validate_upload(data: bytes, filename: str) -> None:
    if not data or len(data) > MAX_DOCUMENT_BYTES:
        raise HTTPException(status_code=413, detail="Each document must be smaller than 20 MB")
    extension = Path(filename).suffix.lower()
    if extension == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise HTTPException(status_code=415, detail="File content does not match the PDF extension")
        return
    if extension in GIS_EXTENSIONS:
        _validate_geospatial_upload(data, extension)
        return
    if not data.startswith(b"PK"):
        raise HTTPException(status_code=415, detail="File content does not match the Office document extension")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            names = {entry.filename for entry in entries}
            if (
                len(entries) > 5000
                or any(
                    PurePosixPath(entry.filename.replace("\\", "/")).is_absolute()
                    or ".." in PurePosixPath(entry.filename.replace("\\", "/")).parts
                    for entry in entries
                )
                or sum(entry.file_size for entry in entries) > 100 * 1024 * 1024
                or any(entry.file_size > max(entry.compress_size, 1) * 200 for entry in entries)
                or ARCHIVE_MARKERS[extension] not in names
            ):
                raise HTTPException(status_code=415, detail="Office file is invalid or exceeds safety limits")
            if any(name.lower().endswith("vbaproject.bin") for name in names):
                raise HTTPException(status_code=415, detail="Macro-enabled Office files are not supported")
    except zipfile.BadZipFile as error:
        raise HTTPException(status_code=415, detail="Uploaded Office file is not a valid ZIP document") from error


def _validate_geospatial_upload(data: bytes, extension: str) -> None:
    if extension == ".geojson":
        try:
            geojson = json.loads(data)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise HTTPException(status_code=415, detail="GeoJSON must contain valid UTF-8 JSON") from error
        if not isinstance(geojson, dict) or geojson.get("type") not in {"Feature", "FeatureCollection"}:
            raise HTTPException(status_code=415, detail="Upload a GeoJSON Feature or FeatureCollection")
    elif extension == ".gpkg":
        if not data.startswith(b"SQLite format 3\x00"):
            raise HTTPException(status_code=415, detail="File content does not match the GeoPackage extension")
    elif extension in {".tif", ".tiff"}:
        if not (
            data.startswith((b"II*\x00", b"MM\x00*"))
            or data.startswith((b"II+\x00", b"MM\x00+"))
        ):
            raise HTTPException(status_code=415, detail="File content does not match the GeoTIFF extension")
    elif extension == ".csv":
        try:
            columns = next(csv.reader(io.StringIO(data.decode("utf-8-sig"))), [])
        except (UnicodeDecodeError, csv.Error) as error:
            raise HTTPException(status_code=415, detail="CSV uploads must be valid UTF-8 text") from error
        if not columns or len(columns) > 500:
            raise HTTPException(status_code=415, detail="CSV must have between 1 and 500 columns")
    elif extension == ".zip":
        if not data.startswith(b"PK"):
            raise HTTPException(status_code=415, detail="Shapefile archive must be a ZIP file")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                entries = archive.infolist()
                names: dict[str, set[str]] = {}
                expanded_size = 0
                for entry in entries:
                    path = PurePosixPath(entry.filename.replace("\\", "/"))
                    if (
                        path.is_absolute()
                        or ".." in path.parts
                        or stat.S_ISLNK(entry.external_attr >> 16)
                    ):
                        raise HTTPException(status_code=415, detail="Shapefile ZIP contains an unsafe archive path")
                    if entry.is_dir():
                        continue
                    expanded_size += entry.file_size
                    if entry.file_size > max(entry.compress_size, 1) * 200:
                        raise HTTPException(status_code=415, detail="Shapefile ZIP has an unsafe compression ratio")
                    stem, separator, suffix = path.name.rpartition(".")
                    if separator:
                        names.setdefault(stem.casefold(), set()).add(suffix.casefold())
                if (
                    len(entries) > 2000
                    or expanded_size > 100 * 1024 * 1024
                    or not any({"shp", "shx", "dbf"} <= suffixes for suffixes in names.values())
                ):
                    raise HTTPException(
                        status_code=415,
                        detail="ZIP must contain a complete Shapefile (.shp, .shx, .dbf) within safety limits",
                    )
        except zipfile.BadZipFile as error:
            raise HTTPException(status_code=415, detail="Shapefile archive is not a valid ZIP file") from error


def _conversation_document_size(db: DbSession, conversation_id: int) -> int:
    return db.scalar(
        select(func.coalesce(func.sum(DocumentAsset.size), 0)).where(
            DocumentAsset.conversation_id == conversation_id
        )
    ) or 0


def _store_assets(
    db: DbSession,
    conversation_id: int,
    message_id: int | None,
    assets: list[tuple[str, str, bytes, str]],
) -> list[dict[str, Any]]:
    total_size = sum(len(content) for _, _, content, _ in assets)
    if _conversation_document_size(db, conversation_id) + total_size > MAX_CONVERSATION_BYTES:
        raise DocumentProcessingError("This conversation has reached its 100 MB document storage limit.")
    records: list[DocumentAsset] = []
    saved_paths: list[str] = []
    try:
        for filename, media_type, content, kind in assets:
            asset_id = str(uuid.uuid4())
            storage_path = document_manager.save_asset(
                conversation_id, asset_id, filename, content
            )
            saved_paths.append(storage_path)
            records.append(
                DocumentAsset(
                    id=asset_id,
                    conversation_id=conversation_id,
                    message_id=message_id,
                    filename=filename,
                    media_type=media_type,
                    size=len(content),
                    kind=kind,
                    storage_path=storage_path,
                )
            )
        db.add_all(records)
        db.commit()
        for record in records:
            db.refresh(record)
        return [document_asset_response(record) for record in records]
    except Exception as error:
        db.rollback()
        for path in saved_paths:
            try:
                document_manager.remove_asset(path)
            except (OSError, ValueError):
                logger.exception("Could not remove incomplete document asset")
        if isinstance(error, (OSError, SQLAlchemyError)):
            logger.exception("Could not persist document assets")
            raise DocumentStorageError("Could not save the document. Check available storage.") from error
        raise


def generate_document_assets(
    conversation_id: int, message_id: int, arguments: dict[str, Any]
) -> list[dict[str, Any]]:
    document_format = arguments.get("format")
    title = arguments.get("title")
    content = arguments.get("content", "")
    sheets = arguments.get("sheets", [])
    slides = arguments.get("slides", [])
    theme = arguments.get("theme", "ocean")
    charts = arguments.get("charts", [])
    also_pdf = arguments.get("also_pdf", False)
    if document_format not in {"docx", "xlsx", "pptx", "pdf"}:
        raise DocumentProcessingError("Choose DOCX, XLSX, PPTX, or PDF as the output format.")
    if not isinstance(title, str) or not title.strip() or len(title) > 200:
        raise DocumentProcessingError("Document title must contain 1–200 characters.")
    if not isinstance(content, str) or len(content) > 200_000:
        raise DocumentProcessingError("Document content must be text no longer than 200,000 characters.")
    if (
        not isinstance(sheets, list)
        or not isinstance(slides, list)
        or not isinstance(charts, list)
        or not isinstance(theme, str)
        or not isinstance(also_pdf, bool)
    ):
        raise DocumentProcessingError("Document generation arguments have an invalid shape.")
    payload = {
        "format": document_format,
        "title": title.strip(),
        "content": content,
        "theme": theme,
        "sheets": sheets,
        "slides": slides,
        "charts": charts,
    }
    filename, media_type, content_bytes = document_manager.generate(payload)
    assets = [(filename, media_type, content_bytes, "generated")]
    if also_pdf and document_format != "pdf":
        pdf_name, pdf_media_type, pdf_bytes = document_manager.convert(
            filename, content_bytes, "pdf"
        )
        assets.append((pdf_name, pdf_media_type, pdf_bytes, "generated"))
    with DbSession(engine) as db:
        if not db.get(Conversation, conversation_id):
            raise DocumentProcessingError("Conversation no longer exists.")
        return _store_assets(db, conversation_id, message_id, assets)


def convert_document_asset(
    conversation_id: int,
    message_id: int,
    document_id: str,
    output_format: str,
) -> dict[str, Any]:
    if output_format not in {"pdf", "docx"}:
        raise DocumentProcessingError("Supported conversion formats are PDF and DOCX.")
    with DbSession(engine) as db:
        source = db.get(DocumentAsset, document_id)
        if not source or source.conversation_id != conversation_id:
            raise DocumentProcessingError("Uploaded document was not found in this conversation.")
        if Path(source.filename).suffix.lower() not in OFFICE_EXTENSIONS:
            raise DocumentProcessingError("Only DOCX, XLSX, PPTX, and PDF files can be converted by LibreOffice.")
        source_path = document_manager.resolve_path(source.storage_path)
        if not source_path.is_file():
            raise DocumentProcessingError("The uploaded document is no longer available.")
        source_data = source_path.read_bytes()
        filename, media_type, content = document_manager.convert(
            source.filename, source_data, output_format
        )
        return _store_assets(
            db,
            conversation_id,
            message_id,
            [(filename, media_type, content, "converted")],
        )[0]


def _geospatial_source(
    db: DbSession, conversation_id: int, document_id: str
) -> tuple[str, bytes]:
    source = db.get(DocumentAsset, document_id)
    if (
        not source
        or source.conversation_id != conversation_id
        or source.kind != "upload"
        or Path(source.filename).suffix.lower() not in GIS_EXTENSIONS
    ):
        raise GISProcessingError("Geospatial upload was not found in this conversation.")
    source_path = document_manager.resolve_path(source.storage_path)
    if not source_path.is_file():
        raise GISProcessingError("The uploaded geospatial file is no longer available.")
    return source.filename, source_path.read_bytes()


def inspect_geospatial_asset(
    conversation_id: int, document_id: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    if not isinstance(document_id, str) or not document_id:
        raise GISProcessingError("Geospatial inspection requires a document ID.")
    layer_name = arguments.get("layer_name", "")
    longitude_field = arguments.get("longitude_field", "")
    latitude_field = arguments.get("latitude_field", "")
    if not all(isinstance(value, str) for value in (layer_name, longitude_field, latitude_field)):
        raise GISProcessingError("Layer and coordinate field names must be strings.")
    with DbSession(engine) as db:
        filename, content = _geospatial_source(db, conversation_id, document_id)
        return gis_manager.inspect(
            filename, content, layer_name, longitude_field, latitude_field
        )


def render_geospatial_asset(
    conversation_id: int,
    message_id: int,
    document_id: str,
    arguments: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(document_id, str) or not document_id:
        raise GISProcessingError("Map rendering requires a document ID.")
    fields = {
        key: arguments.get(key, "")
        for key in ("title", "field_name", "style", "layer_name", "longitude_field", "latitude_field")
    }
    if not all(isinstance(value, str) for value in fields.values()):
        raise GISProcessingError("Map title, layer, style, and field values must be strings.")
    if any(len(fields[key]) > limit for key, limit in {
        "title": 160,
        "field_name": 128,
        "layer_name": 128,
        "longitude_field": 128,
        "latitude_field": 128,
    }.items()):
        raise GISProcessingError("Map titles are limited to 160 characters and layer or field names to 128.")
    if fields["style"] not in {"", "auto", "choropleth", "categories", "points", "raster"}:
        raise GISProcessingError("Choose auto, choropleth, categories, points, or raster styling.")
    with DbSession(engine) as db:
        filename, content = _geospatial_source(db, conversation_id, document_id)
        metadata, image = gis_manager.render(
            filename,
            content,
            title=fields["title"],
            field_name=fields["field_name"],
            style=fields["style"] or "auto",
            layer_name=fields["layer_name"],
            longitude_field=fields["longitude_field"],
            latitude_field=fields["latitude_field"],
        )
        safe_title = re.sub(r"[^\w .()-]+", "_", fields["title"], flags=re.UNICODE).strip(" .")
        filename = f"{(safe_title or 'QGIS map')[:200]}.png"
        asset = _store_assets(
            db,
            conversation_id,
            message_id,
            [(filename, "image/png", image, "map")],
        )[0]
        return metadata, asset


@router.post("/conversations/{conversation_id}/documents")
async def upload_documents(
    conversation_id: int,
    files: list[UploadFile] = File(...),
    db: DbSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _owned_conversation(db, conversation_id, user)
    if not files or len(files) > MAX_UPLOAD_COUNT:
        raise HTTPException(status_code=413, detail="Attach between 1 and 4 documents at a time")
    prepared: list[tuple[str, str, bytes, str]] = []
    total_size = 0
    for file in files:
        filename = _safe_uploaded_filename(file.filename or "")
        data = await file.read(MAX_DOCUMENT_BYTES + 1)
        _validate_upload(data, filename)
        total_size += len(data)
        if total_size > MAX_UPLOAD_BATCH_BYTES:
            raise HTTPException(status_code=413, detail="Combined documents must be smaller than 40 MB")
        prepared.append(
            (
                filename,
                {
                    ".pdf": "application/pdf",
                    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                    ".geojson": "application/geo+json",
                    ".gpkg": "application/geopackage+sqlite3",
                    ".zip": "application/zip",
                    ".csv": "text/csv",
                    ".tif": "image/tiff",
                    ".tiff": "image/tiff",
                }[Path(filename).suffix.lower()],
                data,
                "upload",
            )
        )
    try:
        records = _store_assets(db, conversation_id, None, prepared)
    except DocumentStorageError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error
    except DocumentProcessingError as error:
        raise HTTPException(status_code=413, detail=str(error)) from error
    return records


@router.get("/conversations/{conversation_id}/documents")
def list_documents(
    conversation_id: int,
    db: DbSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _accessible_conversation(db, conversation_id, user)
    records = db.scalars(
        select(DocumentAsset)
        .where(DocumentAsset.conversation_id == conversation_id)
        .order_by(DocumentAsset.created_at.asc(), DocumentAsset.id.asc())
    ).all()
    return [document_asset_response(record) for record in records]


@router.get("/conversations/{conversation_id}/documents/{document_id}/download")
def download_document(
    conversation_id: int,
    document_id: str,
    db: DbSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _accessible_conversation(db, conversation_id, user)
    asset = db.get(DocumentAsset, document_id)
    if not asset or asset.conversation_id != conversation_id:
        raise HTTPException(status_code=404, detail="Document not found")
    try:
        path = document_manager.resolve_path(asset.storage_path)
    except DocumentProcessingError as error:
        logger.exception("Stored document path is invalid")
        raise HTTPException(status_code=500, detail="Stored document is unavailable") from error
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Document file is no longer available")
    return FileResponse(
        path,
        media_type=asset.media_type,
        filename=asset.filename,
        content_disposition_type="attachment",
    )
