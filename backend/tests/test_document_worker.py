import io
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import load_workbook
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from document_worker import GenerateRequest, _create_file


CHART = {
    "title": "Quarterly totals",
    "kind": "bar",
    "categories": ["Q1", "Q2", "Q3"],
    "series": [{"name": "Revenue", "values": [12, 18, 15]}],
}


class DocumentVisualTests(unittest.TestCase):
    def test_docx_theme_and_chart_are_rendered_as_a_picture(self):
        request = GenerateRequest(
            format="docx",
            theme="forest",
            title="Quarterly report",
            content="# Summary\n\nRevenue increased.",
            charts=[CHART],
        )
        with tempfile.TemporaryDirectory() as temporary:
            data, filename, _ = _create_file(request, Path(temporary))

        document = Document(io.BytesIO(data))
        self.assertEqual(filename, "Quarterly-report.docx")
        self.assertEqual(len(document.inline_shapes), 1)
        self.assertEqual(
            str(document.styles["Heading 1"].font.color.rgb),
            "244B3A",
        )
        self.assertIn("Quarterly report", document.tables[0].cell(0, 0).text)

    def test_xlsx_theme_includes_a_visuals_sheet_with_chart_data_and_graphic(self):
        request = GenerateRequest(
            format="xlsx",
            theme="ocean",
            title="Quarterly report",
            sheets=[{
                "name": "Data",
                "columns": ["Quarter", "Revenue"],
                "rows": [["Q1", 12], ["Q2", 18]],
            }],
            charts=[CHART],
        )
        with tempfile.TemporaryDirectory() as temporary:
            data, filename, _ = _create_file(request, Path(temporary))

        workbook = load_workbook(io.BytesIO(data))
        self.assertEqual(filename, "Quarterly-report.xlsx")
        self.assertIn("Visuals", workbook.sheetnames)
        visuals = workbook["Visuals"]
        self.assertEqual(visuals["A1"].value, "Quarterly totals")
        self.assertEqual(visuals["A3"].value, "Q1")
        self.assertEqual(visuals["B3"].value, 12)
        self.assertEqual(len(visuals._images), 1)

    def test_pptx_theme_creates_a_designed_cover_and_embeds_slide_chart(self):
        request = GenerateRequest(
            format="pptx",
            theme="violet",
            title="Quarterly report",
            slides=[{
                "title": "Revenue",
                "bullets": ["Q2 led the quarter."],
                "chart": CHART,
            }],
        )
        with tempfile.TemporaryDirectory() as temporary:
            data, filename, _ = _create_file(request, Path(temporary))

        presentation = Presentation(io.BytesIO(data))
        self.assertEqual(filename, "Quarterly-report.pptx")
        self.assertEqual(len(presentation.slides), 2)
        self.assertTrue(any(
            shape.shape_type == MSO_SHAPE_TYPE.PICTURE
            for shape in presentation.slides[1].shapes
        ))

    def test_chart_series_must_match_category_count(self):
        with self.assertRaisesRegex(ValueError, "one value per category"):
            GenerateRequest(
                format="docx",
                title="Invalid chart",
                content="Summary",
                charts=[{
                    **CHART,
                    "series": [{"name": "Revenue", "values": [12, 15]}],
                }],
            )


if __name__ == "__main__":
    unittest.main()
