import io
import math
import os
import re
import secrets
import subprocess
import tempfile
import threading
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.drawing.image import Image as SpreadsheetImage
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor as PptxRGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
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


class ChartSeries(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    values: list[float] = Field(min_length=2, max_length=40)

    @model_validator(mode="before")
    @classmethod
    def reject_boolean_values(cls, value):
        if isinstance(value, dict) and isinstance(value.get("values"), list):
            if any(
                isinstance(item, bool)
                or not isinstance(item, (int, float))
                or not math.isfinite(item)
                for item in value["values"]
            ):
                raise ValueError("Chart values must be finite numbers, not booleans")
        return value


class ChartData(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    kind: Literal["bar", "line", "pie"]
    categories: list[str] = Field(min_length=2, max_length=40)
    series: list[ChartSeries] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def validate_series(self):
        if not self.title.strip() or any(not category.strip() for category in self.categories):
            raise ValueError("Chart titles and categories cannot be blank")
        if any(len(series.values) != len(self.categories) for series in self.series):
            raise ValueError("Each chart series must have one value per category")
        if self.kind == "pie":
            if len(self.categories) > 12:
                raise ValueError("Pie charts are limited to 12 categories")
            values = self.series[0].values
            if len(self.series) != 1 or any(value < 0 for value in values) or sum(values) <= 0:
                raise ValueError("Pie charts require one series of non-negative values with a positive total")
        return self


class SlideData(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    bullets: list[str] = Field(default_factory=list, max_length=12)
    chart: ChartData | None = None


class GenerateRequest(BaseModel):
    format: Literal["docx", "xlsx", "pptx", "pdf"]
    theme: Literal["ocean", "forest", "violet", "sunset", "slate"] = "ocean"
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(default="", max_length=200000)
    sheets: list[SheetData] = Field(default_factory=list, max_length=8)
    slides: list[SlideData] = Field(default_factory=list, max_length=40)
    charts: list[ChartData] = Field(default_factory=list, max_length=8)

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
        if self.format == "pptx" and self.charts:
            raise ValueError("Attach presentation charts to individual slides")
        if self.format != "pptx" and any(slide.chart for slide in self.slides):
            raise ValueError("Slide-specific charts are only supported in PPTX files")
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
        if sum(len(slide.chart.series) for slide in self.slides if slide.chart) > 40:
            raise ValueError("A presentation can contain at most 40 chart series")
        return self


THEMES = {
    "ocean": {
        "primary": "173B57", "accent": "2F6F87", "background": "F2F7F9",
        "surface": "FFFFFF", "text": "283744", "muted": "607583",
        "series": ["2F6F87", "41A6A0", "E2A84B", "6575B8", "D97564", "7B8C6D"],
    },
    "forest": {
        "primary": "244B3A", "accent": "4B8968", "background": "F3F7F2",
        "surface": "FFFFFF", "text": "293A30", "muted": "687C6D",
        "series": ["4B8968", "A8B85A", "D3A14B", "5E8B9E", "B86E5B", "7B718F"],
    },
    "violet": {
        "primary": "42345F", "accent": "755AA8", "background": "F6F3FA",
        "surface": "FFFFFF", "text": "342F40", "muted": "766C86",
        "series": ["755AA8", "4F9B9A", "D99A57", "6278B5", "C46C86", "7D9664"],
    },
    "sunset": {
        "primary": "663D36", "accent": "C56B4E", "background": "FBF4EF",
        "surface": "FFFFFF", "text": "3D3431", "muted": "88756B",
        "series": ["C56B4E", "E1A64E", "6E9A8B", "6C7EAB", "B86D84", "829253"],
    },
    "slate": {
        "primary": "344252", "accent": "5E7E9E", "background": "F3F5F7",
        "surface": "FFFFFF", "text": "303943", "muted": "6B7785",
        "series": ["5E7E9E", "4C9A91", "D09A4D", "7D75A8", "C36F62", "77926A"],
    },
}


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


def _set_cell_fill(cell, color: str) -> None:
    properties = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), color)
    properties.append(shading)


def _add_markdown_table(document: Document, rows: list[str], palette: dict[str, Any]) -> None:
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
        cell = table.rows[0].cells[index]
        cell.text = value
        _set_cell_fill(cell, palette["primary"])
        for paragraph in cell.paragraphs:
            for run in paragraph.runs:
                run.font.bold = True
                run.font.color.rgb = RGBColor.from_string("FFFFFF")
    for row_index, row in enumerate(cells[1:]):
        output = table.add_row().cells
        for index, value in enumerate(row[:column_count]):
            output[index].text = value
            if row_index % 2 == 1:
                _set_cell_fill(output[index], palette["background"])


def _color(value: str) -> tuple[int, int, int]:
    return tuple(int(value[index:index + 2], 16) for index in (0, 2, 4))


def _font(size: int, bold: bool = False):
    family = "LiberationSans-Bold.ttf" if bold else "LiberationSans-Regular.ttf"
    for directory in (
        "/usr/share/fonts/truetype/liberation",
        "/usr/share/fonts/truetype/liberation2",
    ):
        try:
            return ImageFont.truetype(str(Path(directory) / family), size)
        except OSError:
            pass
    return ImageFont.load_default()


def _chart_png(chart: ChartData, palette: dict[str, Any]) -> bytes:
    width, height = 1200, 700
    image = Image.new("RGB", (width, height), _color(palette["background"]))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((24, 24, width - 24, height - 24), radius=22, fill=_color(palette["surface"]))
    draw.rounded_rectangle((24, 24, width - 24, 34), radius=6, fill=_color(palette["accent"]))
    draw.text((64, 56), chart.title, fill=_color(palette["primary"]), font=_font(32, bold=True))
    colors = [_color(palette["series"][index % len(palette["series"])]) for index in range(len(chart.series))]

    def short_label(value: str, limit: int = 16) -> str:
        return value if len(value) <= limit else f"{value[:limit - 1]}..."

    if chart.kind == "pie":
        values = chart.series[0].values
        total = sum(values)
        start = -90
        for index, value in enumerate(values):
            end = start + 360 * value / total
            draw.pieslice((95, 160, 585, 650), start, end, fill=_color(palette["series"][index % len(palette["series"])]), outline=_color(palette["surface"]), width=4)
            start = end
        for index, (category, value) in enumerate(zip(chart.categories, values)):
            y = 190 + index * 36
            draw.rounded_rectangle((650, y, 674, y + 22), radius=5, fill=_color(palette["series"][index % len(palette["series"])]))
            draw.text((690, y), f"{short_label(category, 28)}  {value:g} ({value / total:.0%})", fill=_color(palette["text"]), font=_font(18))
    else:
        left, right, top, bottom = 105, 1120, 175, 565
        values = [value for series in chart.series for value in series.values]
        low = min(0.0, min(values))
        high = max(0.0, max(values))
        if high <= low:
            high = low + 1
        pad = (high - low) * 0.06
        low -= pad
        high += pad

        def y_position(value: float) -> int:
            return round(bottom - (value - low) / (high - low) * (bottom - top))

        for tick in range(5):
            value = low + (high - low) * tick / 4
            y = y_position(value)
            draw.line((left, y, right, y), fill=_color(palette["background"]), width=2)
            draw.text((42, y - 10), f"{value:g}", fill=_color(palette["muted"]), font=_font(15))
        group_width = (right - left) / len(chart.categories)
        if chart.kind == "bar":
            bar_width = max(2, group_width * 0.72 / len(chart.series))
            zero = y_position(0)
            for category_index, category in enumerate(chart.categories):
                group_start = left + category_index * group_width
                for series_index, series in enumerate(chart.series):
                    value = series.values[category_index]
                    x = round(group_start + group_width * 0.14 + series_index * bar_width)
                    y = y_position(value)
                    draw.rounded_rectangle(
                        (x, min(y, zero), round(x + bar_width - 3), max(y, zero)),
                        radius=4,
                        fill=colors[series_index],
                    )
                label = short_label(category, max(5, min(15, int(group_width / 8))))
                box = draw.textbbox((0, 0), label, font=_font(13))
                label_width = box[2] - box[0]
                draw.text((group_start + (group_width - label_width) / 2, bottom + 12), label, fill=_color(palette["muted"]), font=_font(13))
        else:
            for series_index, series in enumerate(chart.series):
                points = [
                    (
                        round(left + group_width * (index + 0.5)),
                        y_position(value),
                    )
                    for index, value in enumerate(series.values)
                ]
                if len(points) > 1:
                    draw.line(points, fill=colors[series_index], width=5, joint="curve")
                for x, y in points:
                    draw.ellipse((x - 7, y - 7, x + 7, y + 7), fill=colors[series_index], outline=_color(palette["surface"]), width=2)
                for index, category in enumerate(chart.categories):
                    label = short_label(category, max(5, min(15, int(group_width / 8))))
                    box = draw.textbbox((0, 0), label, font=_font(13))
                    label_width = box[2] - box[0]
                    draw.text((points[index][0] - label_width / 2, bottom + 12), label, fill=_color(palette["muted"]), font=_font(13))
        legend_step = (right - left) // len(chart.series)
        for index, series in enumerate(chart.series):
            x = left + index * legend_step
            draw.rounded_rectangle((x, 118, x + 18, 136), radius=4, fill=colors[index])
            draw.text((x + 28, 114), short_label(series.name, 18), fill=_color(palette["text"]), font=_font(16))

    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()


def _create_docx(request: GenerateRequest) -> bytes:
    document = Document()
    section = document.sections[0]
    palette = THEMES[request.theme]
    section.top_margin = Inches(0.75)
    section.bottom_margin = Inches(0.75)
    section.left_margin = Inches(0.8)
    section.right_margin = Inches(0.8)
    normal = document.styles["Normal"]
    normal.font.name = "Liberation Sans"
    normal.font.size = Pt(10)
    normal.font.color.rgb = RGBColor.from_string(palette["text"])
    for style_name, size in (("Title", 26), ("Heading 1", 18), ("Heading 2", 14), ("Heading 3", 12)):
        style = document.styles[style_name]
        style.font.name = "Liberation Sans"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(palette["primary"])
    cover = document.add_table(rows=1, cols=1)
    cover_cell = cover.cell(0, 0)
    _set_cell_fill(cover_cell, palette["primary"])
    cover_paragraph = cover_cell.paragraphs[0]
    cover_paragraph.paragraph_format.space_before = Pt(20)
    cover_paragraph.paragraph_format.space_after = Pt(20)
    title_run = cover_paragraph.add_run(request.title)
    title_run.font.name = "Liberation Sans"
    title_run.font.size = Pt(25)
    title_run.font.bold = True
    title_run.font.color.rgb = RGBColor.from_string("FFFFFF")
    document.add_paragraph()
    header = section.header.paragraphs[0]
    header.text = request.title
    header.style = document.styles["Caption"]
    for run in header.runs:
        run.font.color.rgb = RGBColor.from_string(palette["accent"])
    _add_page_number(section.footer.paragraphs[0])

    lines = request.content.splitlines()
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
            _add_markdown_table(document, table_rows, palette)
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

    if request.charts:
        document.add_heading("Figures", level=1)
        for chart in request.charts:
            paragraph = document.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            figure = paragraph.add_run().add_picture(
                io.BytesIO(_chart_png(chart, palette)), width=Inches(6.4)
            )
            figure._inline.docPr.set("descr", chart.title)
            caption = document.add_paragraph(chart.title, style="Caption")
            caption.alignment = WD_ALIGN_PARAGRAPH.CENTER

    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _create_xlsx(request: GenerateRequest) -> bytes:
    workbook = Workbook()
    workbook.remove(workbook.active)
    palette = THEMES[request.theme]
    title_fill = PatternFill("solid", fgColor=palette["primary"])
    header_fill = PatternFill("solid", fgColor=palette["accent"])
    for sheet_data in request.sheets:
        sheet = workbook.create_sheet(sheet_data.name.strip()[:31])
        sheet.sheet_view.showGridLines = False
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
                    cell.fill = PatternFill("solid", fgColor=palette["background"])
        sheet.freeze_panes = "A4"
        sheet.auto_filter.ref = f"A3:{get_column_letter(width)}{max(3, 3 + len(sheet_data.rows))}"
        for column, heading in enumerate(sheet_data.columns, start=1):
            values = [str(row[column - 1] or "") for row in sheet_data.rows[:200]]
            longest = max([len(str(heading)), *(len(value) for value in values)])
            sheet.column_dimensions[get_column_letter(column)].width = min(max(longest + 2, 12), 42)
    if request.charts:
        visual_name = "Visuals"
        suffix = 2
        while visual_name.casefold() in {sheet.title.casefold() for sheet in workbook.worksheets}:
            visual_name = f"Visuals {suffix}"
            suffix += 1
        visual_sheet = workbook.create_sheet(visual_name)
        visual_sheet.sheet_view.showGridLines = False
        visual_sheet.column_dimensions["A"].width = 28
        for column in range(2, 8):
            visual_sheet.column_dimensions[get_column_letter(column)].width = 18
        for chart_index, chart in enumerate(request.charts):
            start_row = chart_index * 48 + 1
            title_cell = visual_sheet.cell(row=start_row, column=1, value=chart.title)
            title_cell.font = Font(name="Aptos Display", size=14, bold=True, color="FFFFFF")
            title_cell.fill = title_fill
            visual_sheet.merge_cells(
                start_row=start_row,
                start_column=1,
                end_row=start_row,
                end_column=len(chart.series) + 1,
            )
            header_row = start_row + 1
            for column, heading in enumerate(
                ["Category", *(series.name for series in chart.series)], start=1
            ):
                cell = visual_sheet.cell(row=header_row, column=column, value=heading)
                cell.font = Font(name="Aptos", bold=True, color="FFFFFF")
                cell.fill = header_fill
                cell.alignment = Alignment(wrap_text=True)
            for row_offset, category in enumerate(chart.categories, start=2):
                category_cell = visual_sheet.cell(row=start_row + row_offset, column=1, value=category)
                category_cell.data_type = "s"
                for series_index, series in enumerate(chart.series, start=2):
                    visual_sheet.cell(
                        row=start_row + row_offset,
                        column=series_index,
                        value=series.values[row_offset - 2],
                    )
            image = SpreadsheetImage(io.BytesIO(_chart_png(chart, palette)))
            image.width = 720
            image.height = 420
            image.anchor = f"I{start_row}"
            visual_sheet.add_image(image)
            visual_sheet.row_dimensions[start_row].height = 26
        visual_sheet.freeze_panes = "A2"
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def _create_pptx(request: GenerateRequest) -> bytes:
    palette = THEMES[request.theme]
    presentation = Presentation()
    presentation.slide_width = PptxInches(13.333)
    presentation.slide_height = PptxInches(7.5)
    blank_layout = presentation.slide_layouts[6]
    primary = PptxRGBColor.from_string(palette["primary"])
    accent = PptxRGBColor.from_string(palette["accent"])
    background = PptxRGBColor.from_string(palette["background"])
    text_color = PptxRGBColor.from_string(palette["text"])

    def add_text(slide, text: str, left: float, top: float, width: float, height: float, size: int, color, bold: bool = False):
        shape = slide.shapes.add_textbox(
            PptxInches(left), PptxInches(top), PptxInches(width), PptxInches(height)
        )
        paragraph = shape.text_frame.paragraphs[0]
        paragraph.text = text
        paragraph.font.name = "Aptos"
        paragraph.font.size = PptxPt(size)
        paragraph.font.bold = bold
        paragraph.font.color.rgb = color
        return shape

    def add_rect(slide, left: float, top: float, width: float, height: float, color):
        shape = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            PptxInches(left),
            PptxInches(top),
            PptxInches(width),
            PptxInches(height),
        )
        shape.fill.solid()
        shape.fill.fore_color.rgb = color
        shape.line.fill.background()
        return shape

    title_slide = presentation.slides.add_slide(blank_layout)
    title_slide.background.fill.solid()
    title_slide.background.fill.fore_color.rgb = primary
    add_rect(title_slide, 0, 0, 13.333, 0.18, accent)
    add_rect(title_slide, 0.9, 1.65, 0.12, 3.9, accent)
    add_text(title_slide, "VESPER  /  INSIGHT", 1.35, 1.78, 10.8, 0.45, 16, accent, True)
    title_size = 36 if len(request.title) <= 35 else 28 if len(request.title) <= 70 else 21
    add_text(
        title_slide,
        request.title,
        1.35,
        2.45,
        10.8,
        1.7,
        title_size,
        PptxRGBColor(255, 255, 255),
        True,
    )
    add_text(title_slide, "Prepared with Vesper", 1.38, 4.55, 10.5, 0.55, 18, PptxRGBColor(235, 241, 245))
    add_rect(title_slide, 1.35, 5.5, 2.2, 0.05, accent)

    for slide_index, slide_data in enumerate(request.slides, start=1):
        slide = presentation.slides.add_slide(blank_layout)
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = background
        add_rect(slide, 0, 0, 13.333, 0.16, accent)
        slide_title_size = (
            27 if len(slide_data.title) <= 45
            else 22 if len(slide_data.title) <= 80
            else 18
        )
        add_text(
            slide,
            slide_data.title,
            0.72,
            0.52,
            11.9,
            0.72,
            slide_title_size,
            primary,
            True,
        )
        add_rect(slide, 0.75, 1.35, 11.8, 0.025, accent)

        if slide_data.chart:
            if slide_data.bullets:
                body = slide.shapes.add_textbox(
                    PptxInches(0.82), PptxInches(1.72), PptxInches(4.0), PptxInches(4.9)
                ).text_frame
                body.word_wrap = True
                body.clear()
                for index, bullet in enumerate(slide_data.bullets):
                    paragraph = body.paragraphs[0] if index == 0 else body.add_paragraph()
                    paragraph.text = bullet
                    paragraph.level = 0
                    paragraph.font.name = "Aptos"
                    paragraph.font.size = PptxPt(18 if len(slide_data.bullets) <= 5 else 15)
                    paragraph.font.color.rgb = text_color
                chart_left, chart_top, chart_width = 5.0, 1.72, 7.65
            else:
                chart_left, chart_top, chart_width = 2.65, 1.7, 8.0
            slide.shapes.add_picture(
                io.BytesIO(_chart_png(slide_data.chart, palette)),
                PptxInches(chart_left),
                PptxInches(chart_top),
                width=PptxInches(chart_width),
            )
        else:
            body = slide.shapes.add_textbox(
                PptxInches(0.9), PptxInches(1.72), PptxInches(11.5), PptxInches(4.9)
            ).text_frame
            body.word_wrap = True
            body.clear()
            for index, bullet in enumerate(slide_data.bullets):
                paragraph = body.paragraphs[0] if index == 0 else body.add_paragraph()
                paragraph.text = bullet
                paragraph.level = 0
                paragraph.font.name = "Aptos"
                paragraph.font.size = PptxPt(22 if len(slide_data.bullets) <= 5 else 18)
                paragraph.font.color.rgb = text_color
        add_text(
            slide,
            f"VESPER  ·  {slide_index:02d}",
            10.7,
            6.95,
            1.8,
            0.25,
            10,
            PptxRGBColor.from_string(palette["muted"]),
        ).text_frame.paragraphs[0].alignment = PP_ALIGN.RIGHT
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
        content = _create_docx(request)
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
        source.write_bytes(_create_docx(request))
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
