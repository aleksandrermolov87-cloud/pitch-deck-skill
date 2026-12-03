"""Regression coverage for editable originals and Office-backed output."""
from io import BytesIO
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from zipfile import ZipFile

from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import native_pages as native

TEMPLATES = ROOT / "reference/library-200/assets/alfa-200.pptx"
FIGMA = ROOT / "reference/alfa-figma-21/originals.pptx"


def page(source, number=1, **overrides):
    return {"path": source, "page": number, "referenceId": "fixture",
            "fields": {}, "omit": [], **overrides}


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.out = self.work / "assembled.pptx"

    def test_multiple_sources_charts_workbooks_images_and_repeated_pages(self):
        with ZipFile(TEMPLATES) as zipfile:
            native_chart = next(i for i in range(1, 201)
                                if b"/chart\"" in zipfile.read(f"ppt/slides/_rels/slide{i}.xml.rels"))
        pages = [page(TEMPLATES, native_chart, fields={"2": "Изменённый заголовок"}),
                 page(FIGMA), page(TEMPLATES, native_chart, fields={"2": "Отдельный заголовок"})]
        native.build_pages(pages, self.out)
        combined = Presentation(self.out)
        self.assertEqual(len(combined.slides), 3)
        self.assertIn("Изменённый заголовок", native.visible_text(self.out))
        self.assertIn("Отдельный заголовок", native.visible_text(self.out, 3))
        for index, descriptor in enumerate(pages, 1):
            single = self.work / f"candidate-{index}.pptx"
            native.build_pages([descriptor], single)
            self.assertEqual(native.slide_signature(single), native.slide_signature(self.out, index))
        self.assertEqual(native.slide_signature(FIGMA, 1), native.slide_signature(self.out, 2))
        shape = next(s for s in combined.slides[0].shapes if s.has_chart)
        original = next(s for s in Presentation(TEMPLATES).slides[native_chart-1].shapes if s.has_chart)
        self.assertEqual((original.left, original.top, original.width, original.height),
                         (shape.left, shape.top, shape.width, shape.height))
        book = shape.chart.part.chart_workbook.xlsx_part
        self.assertEqual(book.blob, original.chart.part.chart_workbook.xlsx_part.blob)
        self.assertIsNot(book, next(s for s in combined.slides[2].shapes if s.has_chart).chart.part.chart_workbook.xlsx_part)
        with ZipFile(BytesIO(book.blob)) as workbook:
            self.assertIsNone(workbook.testzip())
        self.assertNotEqual(combined.slides[0].slide_layout.slide_master.part,
                            combined.slides[1].slide_layout.slide_master.part)

    def test_replaced_title_uses_main_style_and_unchanged_title_keeps_rich_text(self):
        def title(slide):
            return next(shape for shape in slide.shapes if shape.shape_id == 2)

        original = title(Presentation(TEMPLATES).slides[96])
        original_runs = original.text_frame.paragraphs[0].runs
        self.assertEqual([str(r.font.color.rgb) for r in original_runs], ["EF3124", "141414"])
        native.build_pages([page(TEMPLATES, 97, fields={"2": "Три условия запуска"}),
                            page(TEMPLATES, 97, fields={"2": original.text}),
                            page(TEMPLATES, 97, fields={"2": original.text + "\nНовая строка"})], self.out)
        slides = Presentation(self.out).slides
        replacement, = title(slides[0]).text_frame.paragraphs[0].runs
        self.assertEqual(replacement.text, "Три условия запуска")
        self.assertEqual(str(replacement.font.color.rgb), "141414")
        self.assertEqual(replacement.font.name, original_runs[1].font.name)
        self.assertEqual(title(slides[1]).text_frame._txBody.xml, original.text_frame._txBody.xml)
        retained, added = title(slides[2]).text_frame.paragraphs
        self.assertEqual(retained._p.xml, original.text_frame.paragraphs[0]._p.xml)
        self.assertEqual(str(added.runs[0].font.color.rgb), "141414")

    def test_text_visibility_group_table_runs_and_notes(self):
        source = self.work / "native.pptx"
        pres = Presentation()
        slide = pres.slides.add_slide(pres.slide_layouts[6])
        box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
        p = box.text_frame.paragraphs[0]
        p.add_run().text = "One"
        p.add_run().text = " joined word"
        p.add_line_break()
        p.add_run().text = "Line two"
        grouped = slide.shapes.add_group_shape()
        child = grouped.shapes.add_textbox(Inches(2), Inches(2), Inches(2), Inches(1))
        child.text = "Nested text"
        tab = slide.shapes.add_table(1, 2, Inches(1), Inches(3), Inches(3), Inches(1))
        tab.table.cell(0, 0).text = "First cell"
        tab.table.cell(0, 1).text = "Second cell"
        hidden = slide.shapes.add_textbox(0, 0, Inches(1), Inches(1))
        hidden.text = "Hidden text"
        hidden._element.xpath("./p:nvSpPr/p:cNvPr")[0].set("hidden", "1")
        offslide = slide.shapes.add_textbox(Inches(-5), 0, Inches(1), Inches(1))
        offslide.text = "Off slide"
        covered = slide.shapes.add_textbox(Inches(6), Inches(5), Inches(2), Inches(0.5))
        covered.text = "Covered text"
        cover = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(6), Inches(5), Inches(2), Inches(0.5))
        cover.fill.solid()
        slide.notes_slide.notes_text_frame.text = "Notes"
        pres.save(source)
        self.assertEqual(native.visible_text(source), ["One joined word\nLine two", "Nested text",
                                                      "First cell", "Second cell"])
        rows = {r["id"]: r for r in native.inspect_page(source)}
        self.assertEqual(rows[tab.shape_id]["type"], "table")
        self.assertFalse(rows[offslide.shape_id]["visible"])
        native.build_pages([page(source, fields={str(child.shape_id): "First\nSecond"}, omit=[box.shape_id])], self.out)
        self.assertEqual(native.visible_text(self.out), ["First\nSecond", "First cell", "Second cell"])
        with self.assertRaisesRegex(ValueError, "omitted group"):
            native.build_pages([page(source, fields={str(child.shape_id): "x"}, omit=[grouped.shape_id])], self.out)
        with self.assertRaisesRegex(ValueError, "text slot"):
            native.build_pages([page(source, fields={str(tab.shape_id): "x"})], self.out)

    def test_omitting_chart_drops_workbook_and_preserves_original(self):
        before = native.slide_signature(TEMPLATES, 20)
        records = native.inspect_page(TEMPLATES, 20)
        chart = next(r for r in records if r["type"] == "chart")
        self.assertIn("млрд ₽", chart["text"])
        native.build_pages([page(TEMPLATES, 20, omit=[chart["id"]])], self.out)
        with ZipFile(self.out) as artifact:
            self.assertFalse(any(name.startswith("ppt/embeddings/") for name in artifact.namelist()))
        self.assertEqual(native.slide_signature(TEMPLATES, 20), before)

    def test_raster_is_exact_full_page_and_mixed_signature(self):
        plate = self.work / "plate.jpg"
        Image.new("RGB", (192, 108), "orange").save(plate)
        native.build_pages([page(plate)], self.out)
        s = Presentation(self.out)
        pic, = s.slides[0].shapes
        self.assertEqual(pic.image.blob, plate.read_bytes())
        self.assertEqual((pic.left, pic.top, pic.width, pic.height), (0, 0, s.slide_width, s.slide_height))
        self.assertEqual(native.visible_text(self.out), [])
        mixed = self.work / "mixed.pptx"
        native.build_pages([page(FIGMA), page(plate), page(TEMPLATES, 20)], mixed)
        self.assertEqual(native.slide_signature(self.out), native.slide_signature(mixed, 2))
        for changes in ({"fields": {"2": "Overlaid"}}, {"omit": [2]}):
            with self.assertRaisesRegex(ValueError, "unchanged"):
                native.build_pages([page(plate, **changes)], self.out)

    def test_validation_preserves_existing_output(self):
        self.out.write_bytes(b"already here")
        for bad in ({"fields": {12: "text"}}, {"fields": {"not-an-id": "text"}}, {"fields": {"2": None}},
                    {"omit": [True]}, {"omit": [2, 2]}, {"omit": ["2"]}, {"fields": {"999999": "x"}},
                    {"fields": {"2": "x"}, "omit": [2]}, {"omit": [999999]}, {"page": 0},
                    {"fields": {"3": "picture"}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                native.build_pages([page(FIGMA, **bad)], self.out)
        wrong = self.work / "square.png"
        Image.new("RGB", (100, 100)).save(wrong)
        with self.assertRaisesRegex(ValueError, "aspect ratio"):
            native.build_pages([page(FIGMA), page(wrong)], self.out)
        self.assertEqual(self.out.read_bytes(), b"already here")

    @unittest.skipUnless((shutil.which("soffice") or shutil.which("libreoffice")) and shutil.which("pdftoppm"),
                         "LibreOffice and Poppler are required for native preview integration")
    def test_office_vector_pdf_and_ordered_rendering(self):
        native.build_pages([page(TEMPLATES, 20, fields={"2": "Reviewed first page"}), page(FIGMA)], self.out)
        pdf = native.render_pdf(self.out, self.work / "out.pdf")
        if shutil.which("pdftotext"):
            import subprocess
            extracted = subprocess.check_output(["pdftotext", "-f", "1", "-l", "1", str(pdf), "-"], text=True)
            self.assertIn("Reviewed first page", extracted)
        files = native.render_pages(self.out, self.work / "png")
        self.assertEqual([p.name for p in files], ["page-1.png", "page-2.png"])
        for f in files:
            with Image.open(f) as image:
                self.assertEqual(image.size, (1440, 810))
        self.assertNotEqual(files[0].read_bytes(), files[1].read_bytes())


if __name__ == "__main__":
    unittest.main()
