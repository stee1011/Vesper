import io
import os
import re
import secrets
import subprocess
import tempfile
import threading
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath
from typing import Literal

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pptx import Presentation
from pptx.dml.color import RGBColor as PptxRGBColor
from pptx.util import Inches as PptxInches, Pt as PptxPt
from pydantic import BaseModel, Field, model_validator

app = FastAPI(title="Vesper Document Worker")
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 5000
MAX_GENERATION_JSON_BYTES = 5 * 1024 * 1024
ALLOWED_INPUT_TYPES = {".docx", ".xlsx", ".pptx", ".pdf"}
MIME_TYPES = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".pdf": "application/pdf",
}
ARCHIVE_MARKERS = {
    ".docx": "word/document.xml",
    ".xlsx": "xl/workbook.xml",
    ".pptx": "ppt/presentation.xml",
}
WORKER_SLOT = threading.BoundedSemaphore(1)


class SheetData(BaseModel):
    name: str = Field(min_length=1, max_length=31)
    columns: list[str] = Field(min_length=1, max_length=80)
    rows: list[list[str | int | float | bool | None]] = Field(default_factory=list, max_length=5000)


class SlideData(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    bullets: list[str] = Field(default_factory=list, max_length=12)


class GenerateRequest(BaseModel):
    format: Literal["docx", "xlsx", "pptx", "pdf"]
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(default="", max_length=200000)
    sheets: list[SheetData] = Field(default_factory=list, max_length=8)
    slides: list[SlideData] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def validate_content(self):
        if not self.title.strip():
            raise ValueError("Document title cannot be blank")
        if self.format in {"docx", "pdf"} and not self.content.strip():
            raise ValueError("DOCX and PDF generation require Markdown content")
        if self.format == "xlsx" and not self.sheets:
            raise ValueError("XLSX generation requires at least one sheet")
        if self.format == "pptx" and not self.slides:
            raise ValueError("PPTX generation requires at least one slide")
        sheet_names = [sheet.name.strip() for sheet in self.sheets]
        if any(not name or re.search(r"[\[\]:*?/\\]", name) for name in sheet_names):
            raise ValueError("Sheet names must be non-empty and cannot contain []:*?/\\")
        if len({name.casefold() for name in sheet_names}) != len(sheet_names):
            raise ValueError("Sheet names must be unique")
        for sheet in self.sheets:
            if any(len(row) != len(sheet.columns) for row in sheet.rows):
                raise ValueError(f"Every row in sheet '{sheet.name}' must match its column count")
        if sum(len(sheet.columns) * len(sheet.rows) for sheet in self.sheets) > 100_000:
            raise ValueError("XLSX generation is limited to 100,000 data cells")
        return self


def _authorize(authorization: str | None) -> None:
    worker_token = os.environ.get("DOCUMENT_WORKER_TOKEN", "local-development-document-worker")
    if not worker_token or not secrets.compare_digest(
        authorization or "", f"Bearer {worker_token}"
    ):
        raise HTTPException(status_code=401, detail="Invalid document worker token")


def _safe_stem(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "", normalized).strip(" .-_")
    return re.sub(r"\s+", "-", stem)[:80] or "vesper-document"


def _safe_filename(value: str) -> str:
    basename = Path(value.replace("\\", "/")).name
    path = Path(basename)
    return f"{_safe_stem(path.stem)}{path.suffix.lower()}"


def _validate_archive(data: bytes, suffix: str) -> None:
    marker = ARCHIVE_MARKERS[suffix]
    if not data.startswith(b"PK"):
        raise ValueError("The uploaded file is not a valid Office document")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ARCHIVE_ENTRIES:
                raise ValueError("Office file contains too many entries")
            if any(
                PurePosixPath(entry.filename.replace("\\", "/")).is_absolute()
                or ".." in PurePosixPath(entry.filename.replace("\\", "/")).parts
                for entry in entries
            ):
                raise ValueError("Office file contains an unsafe archive path")
            if sum(entry.file_size for entry in entries) > MAX_ARCHIVE_BYTES:
                raise ValueError("Office file expands beyond the 100 MB safety limit")
            if any(
                entry.file_size > max(entry.compress_size, 1) * 200
                for entry in entries
            ):
                raise ValueError("Office file contains an unsafe compression ratio")
            names = {entry.filename for entry in entries}
            if marker not in names:
                raise ValueError("Office file content does not match its filename")
            if any(name.lower().endswith("vbaproject.bin") for name in names):
                raise ValueError("Macro-enabled Office files are not supported")
    except zipfile.BadZipFile as error:
        raise ValueError("The uploaded file is not a valid Office document") from error


def _validate_input(data: bytes, filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_INPUT_TYPES:
        raise ValueError("Supported file types are DOCX, XLSX, PPTX, and PDF")
    if not data or len(data) > MAX_FILE_BYTES:
        raise ValueError("Files must be between 1 byte and 20 MB")
    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise ValueError("The uploaded file is not a valid PDF")
    else:
        _validate_archive(data, suffix)
    return suffix


def _add_page_number(paragraph) -> None:
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instruction = OxmlElement("w:instrText")
    instruction.set(qn("xml:space"), "preserve")
    instruction.text = " PAGE "
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    text = OxmlElement("w:t")
    text.text = "1"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for element in (begin, instruction, separate, text, end):
        run._r.append(element)


def _add_markdown_table(document: Document, rows: list[str]) -> None:
    cells = [
        [cell.strip() for cell in row.strip().strip("|").split("|")]
        for row in rows
    ]
    if len(cells) > 1 and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells[1]):
        cells.pop(1)
    if not cells or not cells[0]:
        return
    column_count = len(cells[0])
    table = document.add_table(rows=1, cols=column_count)
    table.style = "Light Shading Accent 1"
    for index, value in enumerate(cells[0]):
        table.rows[0].cells[index].text = value
    for row in cells[1:]:
        output = table.add_row().cells
        for index, value in enumerate(row[:column_count]):
            output[index].text = value


def _create_docx(title: str, content: str) -> bytes:
    document = Document()
    section = document.sections[0]
    section.top_margin = Inches(0.75)
    section.bottom_margin = Inches(0.75)
    section.left_margin = Inches(0.8)
    section.right_margin = Inches(0.8)
    normal = document.styles["Normal"]
    normal.font.name = "Liberation Sans"
    normal.font.size = Pt(10)
    normal.font.color.rgb = RGBColor(42, 48, 57)
    for style_name, size in (("Title", 26), ("Heading 1", 18), ("Heading 2", 14), ("Heading 3", 12)):
        style = document.styles[style_name]
        style.font.name = "Liberation Sans"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(37, 83, 106)
    document.add_heading(title, level=0)
    header = section.header.paragraphs[0]
    header.text = title
    header.style = document.styles["Caption"]
    _add_page_number(section.footer.paragraphs[0])

    lines = content.splitlines()
    index = 0
    in_code = False
    code_lines: list[str] = []
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            if in_code:
                paragraph = document.add_paragraph()
                run = paragraph.add_run("\n".join(code_lines))
                run.font.name = "Liberation Mono"
                run.font.size = Pt(8)
                run.font.color.rgb = RGBColor(55, 62, 70)
                code_lines = []
            in_code = not in_code
            index += 1
            continue
        if in_code:
            code_lines.append(line)
            index += 1
            continue
        if not stripped:
            index += 1
            continue
        if stripped.startswith("|"):
            table_rows = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                table_rows.append(lines[index])
                index += 1
            _add_markdown_table(document, table_rows)
            continue
        heading = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if heading:
            document.add_heading(heading.group(2).strip(), level=min(len(heading.group(1)), 3))
        elif re.match(r"^[-*+]\s+", stripped):
            document.add_paragraph(re.sub(r"^[-*+]\s+", "", stripped), style="List Bullet")
        elif re.match(r"^\d+[.)]\s+", stripped):
            document.add_paragraph(re.sub(r"^\d+[.)]\s+", "", stripped), style="List Number")
        else:
            document.add_paragraph(stripped)
        index += 1
    if in_code and code_lines:
        paragraph = document.add_paragraph()
        run = paragraph.add_run("\n".join(code_lines))
        run.font.name = "Liberation Mono"
        run.font.size = Pt(8)

    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _create_xlsx(request: GenerateRequest) -> bytes:
    workbook = Workbook()
    workbook.remove(workbook.active)
    title_fill = PatternFill("solid", fgColor="173B57")
    header_fill = PatternFill("solid", fgColor="2F6F87")
    for sheet_data in request.sheets:
        sheet = workbook.create_sheet(sheet_data.name.strip()[:31])
        width = len(sheet_data.columns)
        sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=width)
        title_cell = sheet.cell(row=1, column=1, value=request.title)
        title_cell.data_type = "s"
        title_cell.font = Font(name="Aptos Display", size=16, bold=True, color="FFFFFF")
        title_cell.fill = title_fill
        title_cell.alignment = Alignment(vertical="center")
        sheet.row_dimensions[1].height = 30
        for column, heading in enumerate(sheet_data.columns, start=1):
            cell = sheet.cell(row=3, column=column, value=heading)
            cell.data_type = "s"
            cell.font = Font(name="Aptos", bold=True, color="FFFFFF")
            cell.fill = header_fill
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        for row_index, row in enumerate(sheet_data.rows, start=4):
            for column, value in enumerate(row, start=1):
                cell = sheet.cell(row=row_index, column=column, value=value)
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if isinstance(value, str):
                    cell.data_type = "s"
                if row_index % 2 == 0:
                    cell.fill = PatternFill("solid", fgColor="F2F6F8")
        sheet.freeze_panes = "A4"
        sheet.auto_filter.ref = f"A3:{get_column_letter(width)}{max(3, 3 + len(sheet_data.rows))}"
        for column, heading in enumerate(sheet_data.columns, start=1):
            values = [str(row[column - 1] or "") for row in sheet_data.rows[:200]]
            longest = max([len(str(heading)), *(len(value) for value in values)])
            sheet.column_dimensions[get_column_letter(column)].width = min(max(longest + 2, 12), 42)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def _create_pptx(request: GenerateRequest) -> bytes:
    presentation = Presentation()
    presentation.slide_width = PptxInches(13.333)
    presentation.slide_height = PptxInches(7.5)
    title_slide = presentation.slides.add_slide(presentation.slide_layouts[0])
    title_slide.shapes.title.text = request.title
    title_slide.placeholders[1].text = "Prepared with Vesper"
    for paragraph in title_slide.shapes.title.text_frame.paragraphs:
        paragraph.font.size = PptxPt(34)
        paragraph.font.bold = True
        paragraph.font.color.rgb = PptxRGBColor(23, 59, 87)
    for slide_data in request.slides:
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = slide_data.title
        body = slide.placeholders[1].text_frame
        body.clear()
        for index, bullet in enumerate(slide_data.bullets):
            paragraph = body.paragraphs[0] if index == 0 else body.add_paragraph()
            paragraph.text = bullet
            paragraph.level = 0
            paragraph.font.size = PptxPt(22 if len(slide_data.bullets) <= 5 else 18)
            paragraph.font.color.rgb = PptxRGBColor(42, 48, 57)
    output = io.BytesIO()
    presentation.save(output)
    return output.getvalue()


def _run_libreoffice(input_path: Path, output_format: str, output_dir: Path, pdf_input: bool) -> Path:
    profile = output_dir / "lo-profile"
    command = [
        "soffice",
        "--headless",
        "--nologo",
        "--nodefault",
        "--nolockcheck",
        "--norestore",
        f"-env:UserInstallation={profile.as_uri()}",
    ]
    if pdf_input:
        command.append("--infilter=writer_pdf_import")
    command.extend(["--convert-to", output_format, "--outdir", str(output_dir), str(input_path)])
    try:
        completed = subprocess.run(
            command,
            cwd=output_dir,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise HTTPException(status_code=504, detail="Document conversion exceeded the 60 second limit") from error
    output_path = output_dir / f"{input_path.stem}.{output_format}"
    if completed.returncode != 0 or not output_path.is_file():
        message = (completed.stderr or completed.stdout or "LibreOffice could not convert this document")[-1000:]
        raise HTTPException(status_code=422, detail=message.strip())
    if output_path.stat().st_size > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="Converted file exceeds the 20 MB output limit")
    return output_path


def _create_file(request: GenerateRequest, directory: Path) -> tuple[bytes, str, str]:
    title_stem = _safe_stem(request.title)
    if request.format == "docx":
        content = _create_docx(request.title, request.content)
        filename = f"{title_stem}.docx"
        media_type = MIME_TYPES[".docx"]
    elif request.format == "xlsx":
        content = _create_xlsx(request)
        filename = f"{title_stem}.xlsx"
        media_type = MIME_TYPES[".xlsx"]
    elif request.format == "pptx":
        content = _create_pptx(request)
        filename = f"{title_stem}.pptx"
        media_type = MIME_TYPES[".pptx"]
    else:
        source = directory / f"{title_stem}.docx"
        source.write_bytes(_create_docx(request.title, request.content))
        output_path = _run_libreoffice(source, "pdf", directory, pdf_input=False)
        content = output_path.read_bytes()
        filename = f"{title_stem}.pdf"
        media_type = MIME_TYPES[".pdf"]
    if len(content) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="Generated file exceeds the 20 MB output limit")
    return content, filename, media_type


def _convert_file(data: bytes, filename: str, output_format: str, directory: Path) -> tuple[bytes, str, str]:
    suffix = _validate_input(data, filename)
    if suffix == ".pdf" and output_format != "docx":
        raise HTTPException(status_code=422, detail="PDF files can only be converted to DOCX")
    if suffix != ".pdf" and output_format != "pdf":
        raise HTTPException(status_code=422, detail="Office files can only be converted to PDF")
    safe_name = _safe_filename(filename)
    input_path = directory / safe_name
    input_path.write_bytes(data)
    output_path = _run_libreoffice(input_path, output_format, directory, pdf_input=suffix == ".pdf")
    content = output_path.read_bytes()
    if not content or len(content) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="Converted file is empty or exceeds the 20 MB output limit")
    media_type = MIME_TYPES[f".{output_format}"]
    return content, f"{Path(safe_name).stem}.{output_format}", media_type


def _file_response(content: bytes, filename: str, media_type: str) -> Response:
    return Response(
        content=content,
        media_type=media_type,
        headers={"X-Output-Filename": filename},
    )


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/generate")
def generate_document(
    payload: GenerateRequest,
    authorization: str | None = Header(default=None),
):
    _authorize(authorization)
    if len(payload.model_dump_json().encode("utf-8")) > MAX_GENERATION_JSON_BYTES:
        raise HTTPException(status_code=413, detail="Document generation input exceeds 5 MB")
    try:
        with WORKER_SLOT:
            with tempfile.TemporaryDirectory(prefix="vesper-doc-") as directory:
                content, filename, media_type = _create_file(payload, Path(directory))
                return _file_response(content, filename, media_type)
    except HTTPException:
        raise
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        raise HTTPException(status_code=422, detail=f"Could not generate document: {error}") from error


@app.post("/convert")
def convert_document(
    file: UploadFile = File(...),
    output_format: str = Form(...),
    authorization: str | None = Header(default=None),
):
    _authorize(authorization)
    if output_format not in {"pdf", "docx"}:
        raise HTTPException(status_code=422, detail="Supported output formats are PDF and DOCX")
    filename = _safe_filename(file.filename or "document")
    if Path(filename).suffix.lower() not in ALLOWED_INPUT_TYPES:
        raise HTTPException(status_code=415, detail="Supported file types are DOCX, XLSX, PPTX, and PDF")
    data = file.file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="Files must be smaller than 20 MB")
    try:
        with WORKER_SLOT:
            with tempfile.TemporaryDirectory(prefix="vesper-convert-") as directory:
                content, output_name, media_type = _convert_file(
                    data, filename, output_format, Path(directory)
                )
                return _file_response(content, output_name, media_type)
    except HTTPException:
        raise
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        raise HTTPException(status_code=422, detail=f"Could not convert document: {error}") from error
