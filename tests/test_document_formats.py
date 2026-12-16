"""Synthetic format extraction checks; all document bytes are generated in memory."""

from io import BytesIO

from openpyxl import Workbook
from pptx import Presentation
from pptx.util import Inches
import pytest

from elowen.analysis.documents import DocumentFormat, DocumentStatus, analyze_document
import elowen.analysis.documents.extractors as extractor_module


def test_txt_uses_strict_utf8_and_declared_windows_fallback():
    kind, status, sections, _, metadata, _ = analyze_document(
        "árbol".encode("cp1252"), "synthetic.txt")
    assert kind is DocumentFormat.TXT and status is DocumentStatus.ANALYZED
    assert sections[0][1] == "árbol"
    assert dict(metadata)["encoding_detected"] == "cp1252"


def test_csv_is_returned_as_bounded_rows_without_formula_evaluation():
    kind, status, _, rows, _, _ = analyze_document(
        b"name,value\nsynthetic,=1+1\n", "synthetic.csv")
    assert kind is DocumentFormat.CSV and status is DocumentStatus.ANALYZED
    assert rows[1] == ("synthetic", "=1+1")


def test_xlsx_sparse_and_merged_cells_extract_without_emptycell_attribute_error():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sparse synthetic"
    sheet["A1"] = "left"
    sheet["D1"] = "right"
    sheet["E1"] = "=1+1"
    sheet.merge_cells("A3:B3")
    sheet["A3"] = "merged synthetic"
    payload = BytesIO(); workbook.save(payload); workbook.close()

    kind, status, sections, _tables, _metadata, warnings = analyze_document(
        payload.getvalue(), "synthetic-sparse.xlsx")
    extracted = "\n".join(text for _section, text in sections)
    assert kind is DocumentFormat.XLSX and status is DocumentStatus.ANALYZED
    assert "A1=left" in extracted and "B1=None" in extracted and "C1=None" in extracted
    assert "D1=right" in extracted and "E1==1+1" in extracted
    assert "A3=merged synthetic" in extracted
    assert any("formulas are returned as text" in warning for warning in warnings)


def test_xlsx_internal_attribute_error_is_not_reported_as_document_damage(monkeypatch):
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "synthetic"
    payload = BytesIO(); workbook.save(payload); workbook.close()

    def programming_error(*_args, **_kwargs):
        raise AttributeError("synthetic extractor defect")

    monkeypatch.setattr(extractor_module, "_xlsx", programming_error)
    with pytest.raises(AttributeError, match="synthetic extractor defect"):
        analyze_document(payload.getvalue(), "synthetic.xlsx")


def test_pptx_extracts_slide_text_table_and_declared_properties():
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    shape = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
    shape.text = "Synthetic slide text"
    table = slide.shapes.add_table(1, 1, Inches(1), Inches(2), Inches(4), Inches(1)).table
    table.cell(0, 0).text = "Synthetic cell"
    presentation.core_properties.author = "Declared synthetic author"
    payload = BytesIO(); presentation.save(payload)
    kind, status, sections, tables, metadata, _ = analyze_document(payload.getvalue(), "synthetic.pptx")
    assert kind is DocumentFormat.PPTX and status is DocumentStatus.ANALYZED
    assert "Synthetic slide text" in sections[0][1]
    assert tables[0] == ("Synthetic cell",)
    assert dict(metadata)["author_declared"] == "Declared synthetic author"
