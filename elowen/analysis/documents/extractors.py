"""Bounded, local-only extractors for primary document formats."""

from __future__ import annotations

from io import BytesIO
import csv
import io
from pathlib import PurePosixPath
import zipfile
from xml.etree.ElementTree import ParseError as XMLParseError

from pypdf import PdfReader
from docx import Document as WordDocument
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from pptx import Presentation

from .contracts import DocumentFormat, DocumentLimits, DocumentStatus
from .detection import detect_document_format


def analyze_document(payload: bytes, declared_name: str, *, limits=DocumentLimits()):
    detection = detect_document_format(payload, declared_name, limits=limits)
    if detection.status is DocumentStatus.LIMIT_EXCEEDED:
        return detection.detected_format, DocumentStatus.LIMIT_EXCEEDED, (), (), (), detection.warnings + detection.limitations
    if detection.detected_format not in {DocumentFormat.PDF, DocumentFormat.DOCX, DocumentFormat.XLSX}:
        if detection.detected_format is DocumentFormat.PPTX:
            try:
                _preflight_ooxml(payload, limits)
                return (detection.detected_format, *_pptx(payload, limits))
            except Exception as error:
                return detection.detected_format, DocumentStatus.DAMAGED, (), (), (), (
                    f"PPTX parser rejected the file ({type(error).__name__}).",)
        if detection.detected_format is DocumentFormat.TXT:
            return (detection.detected_format, *_text(payload, limits))
        if detection.detected_format is DocumentFormat.CSV:
            return (detection.detected_format, *_csv(payload, limits))
        return detection.detected_format, detection.status, (), (), (), detection.warnings + detection.limitations
    try:
        if detection.detected_format is DocumentFormat.PDF:
            return _pdf(payload, limits)
        _preflight_ooxml(payload, limits)
        if detection.detected_format is DocumentFormat.DOCX:
            return _docx(payload, limits)
        return _xlsx(payload, limits)
    except Exception as error:
        if (detection.detected_format is DocumentFormat.XLSX
                and not isinstance(error, (zipfile.BadZipFile, OSError, ValueError,
                    KeyError, XMLParseError, InvalidFileException))):
            raise
        return detection.detected_format, DocumentStatus.DAMAGED, (), (), (), (f"Document parser rejected the file ({type(error).__name__}).",)


def _pdf(payload, limits):
    reader = PdfReader(BytesIO(payload), strict=True)
    if reader.is_encrypted:
        return DocumentFormat.PDF, DocumentStatus.ENCRYPTED, (), (), (), ("Encrypted PDF was not decrypted.",)
    count = len(reader.pages)
    if count > limits.max_pdf_pages:
        return DocumentFormat.PDF, DocumentStatus.LIMIT_EXCEEDED, (), (), (), ("PDF page limit exceeded.",)
    sections = []
    total = 0
    partial = False
    for index, page in enumerate(reader.pages, 1):
        text = page.extract_text() or ""
        remaining = limits.max_text_characters - total
        if len(text) > remaining:
            text = text[:max(0, remaining)]
            partial = True
        total += len(text)
        sections.append((f"page:{index}", text))
        if total >= limits.max_text_characters:
            partial = index < count or partial
            break
    metadata = tuple((str(key).lstrip("/"), str(value)) for key, value in
        (reader.metadata or {}).items() if value is not None) + (("pages_detected", str(count)),)
    status = (DocumentStatus.PARTIAL if partial else
        DocumentStatus.NO_EXTRACTABLE_TEXT if not any(text.strip() for _, text in sections)
        else DocumentStatus.ANALYZED)
    return DocumentFormat.PDF, status, tuple(sections), (), metadata, ("PDF properties are declared and unauthenticated.",)


def _docx(payload, limits):
    document = WordDocument(BytesIO(payload))
    sections = []
    tables = []
    warnings = []
    total = 0
    paragraphs = 0
    for index, paragraph in enumerate(document.paragraphs):
        if paragraphs >= limits.max_paragraphs:
            warnings.append("DOCX paragraph limit reached."); break
        text = paragraph.text
        remain = limits.max_text_characters - total
        if len(text) > remain:
            text = text[:max(0, remain)]; warnings.append("DOCX text truncated at configured limit.")
        sections.append((f"paragraph:{index + 1}", text)); total += len(text); paragraphs += 1
    for section_index, section in enumerate(document.sections, 1):
        for label, part in (("header", section.header), ("footer", section.footer)):
            text = "\n".join(p.text for p in part.paragraphs)
            if text and total < limits.max_text_characters:
                sections.append((f"{label}:{section_index}", text[:limits.max_text_characters-total]))
                total += min(len(text), limits.max_text_characters-total)
    for table_index, table in enumerate(document.tables, 1):
        if table_index > limits.max_tables:
            warnings.append("DOCX table limit reached."); break
        for row in table.rows:
            if len(tables) >= limits.max_rows or total >= limits.max_text_characters:
                warnings.append("DOCX row limit reached."); break
            cells = []
            for cell in row.cells[:limits.max_columns]:
                remaining = limits.max_text_characters - total
                value = cell.text[:remaining]
                cells.append(value); total += len(value)
                if total >= limits.max_text_characters:
                    warnings.append("DOCX table text limit reached."); break
            tables.append(tuple(cells))
    props = document.core_properties
    metadata = tuple((key, str(value)) for key, value in {
        "title": props.title, "subject": props.subject, "author_declared": props.author,
        "last_modified_by_declared": props.last_modified_by,
        "created_declared": props.created, "modified_declared": props.modified,
    }.items() if value is not None)
    status = DocumentStatus.PARTIAL if warnings else (
        DocumentStatus.NO_EXTRACTABLE_TEXT if not sections and not tables else DocumentStatus.ANALYZED)
    return DocumentFormat.DOCX, status, tuple(sections), tuple(tables), metadata, tuple(warnings) + (
        "DOCX properties and author fields are declared and unauthenticated.",)


def _xlsx(payload, limits):
    formula_book = load_workbook(BytesIO(payload), read_only=True, data_only=False, keep_links=False)
    cached_book = load_workbook(BytesIO(payload), read_only=True, data_only=True, keep_links=False)
    sections, tables, warnings, metadata = [], [], [], []
    cells = 0
    text_total = 0
    try:
        if len(formula_book.worksheets) > limits.max_sheets:
            return DocumentFormat.XLSX, DocumentStatus.LIMIT_EXCEEDED, (), (), (), ("XLSX sheet limit exceeded.",)
        cached_by_title = {sheet.title: sheet for sheet in cached_book.worksheets}
        for sheet in formula_book.worksheets:
            cache_sheet = cached_by_title.get(sheet.title)
            rows = []
            cached_rows = iter(cache_sheet.iter_rows()) if cache_sheet else iter(())
            for row_index, row in enumerate(sheet.iter_rows(), 1):
                if row_index > limits.max_rows:
                    warnings.append(f"Sheet row limit reached: {sheet.title}."); break
                cached_row = next(cached_rows, ())
                values = []
                for col_index, cell in enumerate(row, 1):
                    if (col_index > limits.max_columns or cells >= limits.max_cells
                            or text_total >= limits.max_text_characters):
                        warnings.append("XLSX cell/column limit reached."); break
                    cells += 1
                    value = cell.value
                    cached = cached_row[col_index - 1].value if col_index <= len(cached_row) else None
                    coordinate = getattr(cell, "coordinate", None) or f"{get_column_letter(col_index)}{row_index}"
                    rendered = f"{coordinate}={value!s}; cached={cached!s}"
                    rendered = rendered[:limits.max_text_characters-text_total]
                    values.append(rendered); text_total += len(rendered)
                rows.append(" | ".join(values))
                if cells >= limits.max_cells:
                    break
            sections.append((f"sheet:{sheet.title}", "\n".join(rows)[:limits.max_text_characters]))
        props = formula_book.properties
        metadata.extend((key, str(value)) for key, value in {
            "title": props.title, "subject": props.subject, "creator_declared": props.creator,
            "last_modified_by_declared": props.lastModifiedBy,
            "created_declared": props.created, "modified_declared": props.modified,
        }.items() if value is not None)
    finally:
        formula_book.close(); cached_book.close()
    status = DocumentStatus.PARTIAL if warnings else DocumentStatus.ANALYZED
    return DocumentFormat.XLSX, status, tuple(sections), tuple(tables), tuple(metadata), tuple(warnings) + (
        "Excel formulas are returned as text; no formula is evaluated. Cached values may be absent.",
        "Workbook properties are declared and unauthenticated.")


def _pptx(payload, limits):
    presentation = Presentation(BytesIO(payload))
    if len(presentation.slides) > limits.max_slides:
        return DocumentStatus.LIMIT_EXCEEDED, (), (), (), ("PPTX slide limit exceeded.",)
    sections, tables, warnings = [], [], []
    total = 0
    for slide_index, slide in enumerate(presentation.slides, 1):
        slide_text = []
        slide_tables = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                for paragraph in shape.text_frame.paragraphs:
                    remaining = limits.max_text_characters-total
                    text = paragraph.text[:max(0, remaining)]
                    slide_text.append(text); total += len(text)
                    if total >= limits.max_text_characters:
                        warnings.append("PPTX text limit reached."); break
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    if len(tables) >= limits.max_rows:
                        warnings.append("PPTX table row limit reached."); break
                    row_values = []
                    for column_index, cell in enumerate(row.cells):
                        if column_index >= limits.max_columns:
                            warnings.append("PPTX table column limit reached.")
                            break
                        remaining = limits.max_text_characters-total
                        text = cell.text[:max(0, remaining)]
                        row_values.append(text); total += len(text)
                    tables.append(tuple(row_values))
                    slide_tables.append(" | ".join(row_values))
            if total >= limits.max_text_characters:
                break
        slide_text.extend(slide_tables)
        sections.append((f"slide:{slide_index}", "\n".join(slide_text)))
    props = presentation.core_properties
    metadata = tuple((key, str(value)) for key, value in {
        "title": props.title, "subject": props.subject,
        "author_declared": props.author, "created_declared": props.created,
        "modified_declared": props.modified,
    }.items() if value is not None)
    status = DocumentStatus.PARTIAL if warnings else DocumentStatus.ANALYZED
    return status, tuple(sections), tuple(tables), metadata, tuple(warnings) + (
        "PPTX properties are declared and unauthenticated.",)


def _text(payload, limits):
    try:
        text = payload.decode("utf-8-sig", errors="strict")
        encoding = "utf-8-sig"
    except UnicodeDecodeError:
        try:
            text = payload.decode("cp1252", errors="strict")
            encoding = "cp1252"
        except UnicodeDecodeError:
            return DocumentStatus.UNSUPPORTED, (), (), (), ("TXT encoding is unsupported.",)
    partial = len(text) > limits.max_text_characters
    return (DocumentStatus.PARTIAL if partial else DocumentStatus.ANALYZED,
        (("text", text[:limits.max_text_characters]),), (),
        (("encoding_detected", encoding),),
        (("TXT is decoded with strict UTF-8 then Windows-1252 fallback.",) if partial else ()))


def _csv(payload, limits):
    decoded_status, sections, _, metadata, warnings = _text(payload, limits)
    if decoded_status is DocumentStatus.UNSUPPORTED:
        return decoded_status, (), (), (), warnings
    text = sections[0][1]
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows, count = [], 0
    try:
        for row in csv.reader(io.StringIO(text), dialect):
            if len(rows) >= limits.max_rows:
                warnings += ("CSV row limit reached.",); break
            cells = tuple(str(value)[:limits.max_text_characters] for value in row[:limits.max_columns])
            count += len(cells)
            if count > limits.max_cells:
                warnings += ("CSV cell limit reached.",); break
            rows.append(cells)
    except csv.Error:
        return DocumentStatus.DAMAGED, (), (), metadata, ("CSV parsing failed.",)
    status = DocumentStatus.PARTIAL if decoded_status is DocumentStatus.PARTIAL or warnings else DocumentStatus.ANALYZED
    return status, (), tuple(rows), metadata, warnings


def _preflight_ooxml(payload, limits):
    total = 0
    total_actual = 0
    seen = set()
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        infos = archive.infolist()
        if len(infos) > limits.max_zip_members:
            raise ValueError("OOXML member limit exceeded.")
        for info in infos:
            name = info.filename.replace("\\", "/")
            parts = PurePosixPath(name).parts
            if (name in seen or name.startswith("/") or ".." in parts
                    or (parts and ":" in parts[0]) or info.flag_bits & 1):
                raise ValueError("OOXML contains duplicate, unsafe or encrypted members.")
            seen.add(name)
            if info.file_size > limits.max_member_bytes:
                raise ValueError("OOXML member size limit exceeded.")
            if info.file_size and (not info.compress_size
                    or info.file_size > info.compress_size * limits.max_compression_ratio):
                raise ValueError("OOXML compression ratio limit exceeded.")
            total += info.file_size
            if total > limits.max_total_uncompressed_bytes:
                raise ValueError("OOXML expansion limit exceeded.")
            actual = 0
            with archive.open(info) as member:
                while block := member.read(min(64 * 1024, limits.max_member_bytes - actual + 1)):
                    actual += len(block)
                    total_actual += len(block)
                    if (actual > limits.max_member_bytes or actual > info.file_size
                            or total_actual > limits.max_total_uncompressed_bytes):
                        raise ValueError("OOXML member exceeded its declared/read limit.")

