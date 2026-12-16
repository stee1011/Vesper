import asyncio
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.documents_routes import (
    _safe_uploaded_filename,
    _validate_upload,
    download_document,
    list_documents,
    upload_documents,
)
from app.core.config import settings
from app.core.document_runtime import DocumentProcessingError, document_manager
from app.models.database import Base, Conversation, User


def office_archive(marker: str, include_macro: bool = False) -> bytes:
    output = BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(marker, "<document />")
        if include_macro:
            archive.writestr("word/vbaProject.bin", b"macro")
    return output.getvalue()


def shapefile_archive(unsafe_path: str = "") -> bytes:
    output = BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for extension in ("shp", "shx", "dbf"):
            archive.writestr(f"{unsafe_path}districts.{extension}", b"data")
    return output.getvalue()


class DocumentAssetTests(unittest.TestCase):
    def test_upload_names_are_reduced_to_a_safe_basename(self):
        self.assertEqual(_safe_uploaded_filename("../../quarterly report.PDF"), "quarterly report.pdf")
        self.assertEqual(_safe_uploaded_filename(r"C:\temp\sales.xlsx"), "sales.xlsx")

    def test_upload_validation_checks_signature_and_office_structure(self):
        _validate_upload(b"%PDF-1.7\n", "report.pdf")
        _validate_upload(office_archive("xl/workbook.xml"), "sales.xlsx")
        _validate_upload(b'{"type":"FeatureCollection","features":[]}', "districts.geojson")
        _validate_upload(b"longitude,latitude,value\n-73.9,40.7,12\n", "points.csv")
        _validate_upload(shapefile_archive(), "districts.zip")
        with self.assertRaises(HTTPException):
            _validate_upload(b"not a pdf", "report.pdf")
        with self.assertRaises(HTTPException):
            _validate_upload(office_archive("word/document.xml", include_macro=True), "report.docx")
        with self.assertRaises(HTTPException):
            _validate_upload(shapefile_archive("../"), "districts.zip")
        with self.assertRaises(HTTPException):
            _validate_upload(b'{"type":"Point"}', "invalid.geojson")

    def test_document_storage_blocks_traversal_and_removes_conversation_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(settings, "document_storage_dir", directory):
                relative = document_manager.save_asset(
                    7, "asset-id", "report.pdf", b"%PDF-1.7"
                )
                target = Path(directory) / relative
                self.assertEqual(target.read_bytes(), b"%PDF-1.7")
                with self.assertRaises(DocumentProcessingError):
                    document_manager.resolve_path("../outside.pdf")
                document_manager.remove_conversation(7)
                self.assertFalse(target.exists())

    def test_upload_route_persists_lists_and_downloads_a_document(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db, tempfile.TemporaryDirectory() as directory:
            user = User(username="uploaduser", email="upload@example.com", password_hash="hash")
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            db.add(conversation)
            db.commit()
            uploaded_file = UploadFile(
                filename="report.docx",
                file=BytesIO(office_archive("word/document.xml")),
            )
            geospatial_file = UploadFile(
                filename="districts.geojson",
                file=BytesIO(b'{"type":"FeatureCollection","features":[]}'),
            )
            with patch.object(settings, "document_storage_dir", directory):
                result = asyncio.run(
                    upload_documents(conversation.id, [uploaded_file, geospatial_file], db, user)
                )
                listed = list_documents(conversation.id, db, user)
                downloaded = download_document(conversation.id, result[0]["id"], db, user)

            self.assertEqual(len(result), 2)
            self.assertEqual(result[0]["filename"], "report.docx")
            listed_by_name = {asset["filename"]: asset["id"] for asset in listed}
            self.assertEqual(listed_by_name["report.docx"], result[0]["id"])
            self.assertEqual(listed_by_name["districts.geojson"], result[1]["id"])
            self.assertTrue(Path(downloaded.path).is_file())
            downloaded_file = Path(downloaded.path)
            self.assertTrue(zipfile.is_zipfile(downloaded_file))
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
