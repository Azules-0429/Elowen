"""Synthetic, local-only regressions for document identification budgets."""

from io import BytesIO
import zipfile

from elowen.analysis.documents import (DocumentFormat, DocumentLimits,
    DocumentStatus, detect_document_format)
from elowen.parsers.whatsapp_zip import read_whatsapp_zip


def _ooxml(kind="word"):
    main = {
        "word": ("word/document.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"),
        "xl": ("xl/workbook.xml", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"),
        "ppt": ("ppt/presentation.xml", "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"),
    }[kind]
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(main[0], "<root/>")
        archive.writestr("[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            f'<Override PartName="/{main[0]}" ContentType="{main[1]}"/></Types>')
    return stream.getvalue()


def test_pdf_signature_and_extension_mismatch_are_explicit():
    result = detect_document_format(b"%PDF-1.7\nsynthetic", "report.docx")
    assert result.detected_format is DocumentFormat.PDF
    assert result.status is DocumentStatus.AVAILABLE
    assert result.warnings


def test_ooxml_detection_requires_content_types_and_matching_main_part():
    result = detect_document_format(_ooxml("word"), "synthetic.docx")
    assert result.detected_format is DocumentFormat.DOCX
    assert result.structure_valid is True
    assert detect_document_format(_ooxml("xl"), "synthetic.xlsx").detected_format is DocumentFormat.XLSX
    assert detect_document_format(_ooxml("ppt"), "synthetic.pptx").detected_format is DocumentFormat.PPTX


def test_generic_zip_and_extension_only_document_are_not_misidentified():
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("notes.txt", "synthetic")
    assert detect_document_format(stream.getvalue(), "fake.docx").detected_format is DocumentFormat.UNKNOWN
    result = detect_document_format(b"not a pdf", "fake.pdf")
    assert result.status is DocumentStatus.UNSUPPORTED
    assert result.detected_format is DocumentFormat.UNKNOWN


def test_document_and_ooxml_budgets_are_enforced_before_extraction():
    result = detect_document_format(b"%PDF-1.7", "large.pdf",
        limits=DocumentLimits(max_document_bytes=4))
    assert result.status is DocumentStatus.LIMIT_EXCEEDED
    result = detect_document_format(_ooxml(), "large.docx",
        limits=DocumentLimits(max_total_uncompressed_bytes=1))
    assert result.status is DocumentStatus.LIMIT_EXCEEDED


def test_document_payload_is_opt_in_and_default_attachment_behavior_is_preserved():
    stream = BytesIO()
    document = b"%PDF-1.7 synthetic"
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("chat.txt", "25/11/2026, 08:00 - Ana: file.pdf\n")
        archive.writestr("file.pdf", document)
    archive_bytes = stream.getvalue()
    default = read_whatsapp_zip(archive_bytes, include_attachment_data=True)
    document_read = read_whatsapp_zip(archive_bytes, include_attachment_data=True,
        include_document_data=True, attachment_names={"file.pdf"})
    assert "payload" not in default["attachments"][0]
    assert document_read["attachments"][0]["payload"] == document
