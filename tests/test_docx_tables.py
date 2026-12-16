"""DOCX extraction keeps table values attached to columns without editing files."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZipFile

import docx2txt

from services.documents.rag_helpers import _read_docx


NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def paragraph(text):
    return f"<w:p><w:r><w:t>{escape(text)}</w:t></w:r></w:p>"


def cell(text, properties=""):
    return f"<w:tc>{properties}{paragraph(text)}</w:tc>"


def table(rows):
    return "<w:tbl>" + "".join(f"<w:tr>{row}</w:tr>" for row in rows) + "</w:tbl>"


class DocxTableTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "report.docx"

    def write_docx(self, body, **extra_parts):
        with ZipFile(self.path, "w") as archive:
            archive.writestr("word/document.xml", f'<w:document xmlns:w="{NS}"><w:body>{body}</w:body></w:document>')
            for name, content in extra_parts.items():
                archive.writestr(name, content)

    def test_preserves_body_order_column_associations_zero_and_metadata(self):
        self.write_docx(paragraph("Before") + table([
            cell("Method") + cell("Certified") + cell("Unknown"),
            cell("ReformMatch") + cell("105") + cell("0"),
        ]) + paragraph("Between") + table([
            cell("Verifier") + cell("Faults refuted (/23)"),
            cell("Base") + cell("5"),
        ]) + paragraph("After"))
        digest = hashlib.sha256(self.path.read_bytes()).digest()
        docs = _read_docx(str(self.path), "report.docx", "thread-a", "user-a")
        text = docs[0].page_content
        first = "[Table 1, row 2] Method = ReformMatch | Certified = 105 | Unknown = 0"
        second = "[Table 2, row 2] Verifier = Base | Faults refuted (/23) = 5"
        self.assertIn(first, text)
        self.assertIn(second, text)
        self.assertLess(text.index("Before"), text.index(first))
        self.assertLess(text.index(first), text.index("Between"))
        self.assertLess(text.index("Between"), text.index(second))
        self.assertLess(text.index(second), text.index("After"))
        self.assertEqual(docs[0].metadata, {"thread_id": "thread-a", "user_id": "user-a", "source": "report.docx", "page": 1})
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).digest(), digest)

    def test_merged_cells_and_omitted_leading_columns_do_not_shift_values(self):
        self.write_docx(table([
            cell("A") + cell("B") + cell("C"),
            cell("merged", '<w:tcPr><w:gridSpan w:val="2"/></w:tcPr>') + cell("last"),
            '<w:trPr><w:gridBefore w:val="1"/></w:trPr>' + cell("middle") + cell("end"),
        ]))
        text = _read_docx(str(self.path), "report.docx", "thread")[0].page_content
        self.assertIn("A = merged | B =  | C = last", text)
        self.assertIn("A =  | B = middle | C = end", text)

    def test_duplicate_blank_and_extra_column_labels_remain_distinct(self):
        self.write_docx(table([
            cell("Count") + cell("Count") + cell(""),
            cell("1") + cell("2") + cell("3") + cell("4"),
        ]))
        text = _read_docx(str(self.path), "report.docx", "thread")[0].page_content
        self.assertIn("Count [1] = 1 | Count [2] = 2 | Column [3] = 3 | Column [4] = 4", text)

    def test_multiline_cells_headers_and_footers_are_retained(self):
        self.write_docx(table([
            cell("Method") + cell("Notes"),
            cell("A") + f"<w:tc>{paragraph('first')}{paragraph('second')}</w:tc>",
        ]), **{
            "word/header1.xml": f'<w:hdr xmlns:w="{NS}">{paragraph("Header")}</w:hdr>',
            "word/footer1.xml": f'<w:ftr xmlns:w="{NS}">{paragraph("Footer")}</w:ftr>',
        })
        text = _read_docx(str(self.path), "report.docx", "thread")[0].page_content
        self.assertTrue(text.startswith("Header"))
        self.assertIn("Method = A | Notes = first / second", text)
        self.assertTrue(text.endswith("Footer"))

    def test_no_table_keeps_existing_docx2txt_output(self):
        self.write_docx(paragraph("Plain text") + paragraph("Next paragraph"))
        text = _read_docx(str(self.path), "report.docx", "thread")[0].page_content
        self.assertEqual(text, docx2txt.process(str(self.path)))

    def test_empty_docx_has_no_documents(self):
        self.write_docx(paragraph(""))
        self.assertEqual(_read_docx(str(self.path), "empty.docx", "thread"), [])
