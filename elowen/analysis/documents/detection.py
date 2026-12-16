"""Signature and bounded OOXML structure detection; never extracts ZIP paths."""

from __future__ import annotations

from io import BytesIO
from pathlib import PurePosixPath
import zipfile

from defusedxml import ElementTree

from .contracts import DocumentFormat, DocumentLimits, DocumentStatus, FormatDetection


_OOXML_PARTS = {
    "word/document.xml": DocumentFormat.DOCX,
    "xl/workbook.xml": DocumentFormat.XLSX,
    "ppt/presentation.xml": DocumentFormat.PPTX,
}
_CONTENT_TYPES = "[Content_Types].xml"
_CONTENT_MAIN = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml": DocumentFormat.DOCX,
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml": DocumentFormat.XLSX,
    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml": DocumentFormat.PPTX,
}


def detect_document_format(payload: bytes, declared_name: str, *,
                           limits: DocumentLimits = DocumentLimits()) -> FormatDetection:
    """Identify supported document formats from bytes, not filename alone.

    OOXML archives are inspected in memory with member-count, expansion,
    duplicate-name and path checks. The function never writes or extracts a
    member and does not follow document relationships or external resources.
    """
    if not isinstance(payload, bytes) or not isinstance(declared_name, str):
        raise TypeError("Document detection requires bytes and a declared filename.")
    ext = PurePosixPath(declared_name.replace("\\", "/")).suffix.lower()
    declared = ext[1:] if ext.startswith(".") else ""
    by_ext = {".pdf": DocumentFormat.PDF, ".docx": DocumentFormat.DOCX,
              ".xlsx": DocumentFormat.XLSX, ".pptx": DocumentFormat.PPTX,
              ".txt": DocumentFormat.TXT, ".csv": DocumentFormat.CSV}
    declared_format = by_ext.get(ext, DocumentFormat.UNKNOWN)
    if len(payload) > limits.max_document_bytes:
        return _result(declared, DocumentFormat.UNKNOWN, False, None,
                       DocumentStatus.LIMIT_EXCEEDED, "Document exceeds the byte limit.")
    if payload.startswith(b"%PDF-"):
        return _compare(declared, declared_format, DocumentFormat.PDF, True, None)
    if zipfile.is_zipfile(BytesIO(payload)):
        try:
            detected = _detect_ooxml(payload, limits)
        except _DocumentLimit as error:
            return _result(declared, DocumentFormat.UNKNOWN, True, False,
                           DocumentStatus.LIMIT_EXCEEDED, str(error))
        except (OSError, ValueError, zipfile.BadZipFile, ElementTree.ParseError):
            return _result(declared, DocumentFormat.UNKNOWN, True, False,
                           DocumentStatus.DAMAGED, "ZIP/OOXML structure is invalid or unsupported.")
        if detected is None:
            return _result(declared, DocumentFormat.UNKNOWN, True, False,
                           DocumentStatus.UNSUPPORTED, "ZIP archive is not a supported OOXML document.")
        return _compare(declared, declared_format, detected, True, True)
    if ext in {".txt", ".csv"}:
        for encoding in ("utf-8-sig", "cp1252"):
            try:
                payload.decode(encoding, errors="strict")
                return _compare(declared, declared_format, declared_format, True, True)
            except UnicodeDecodeError:
                continue
        return _result(declared, DocumentFormat.UNKNOWN, False, None,
                       DocumentStatus.UNSUPPORTED, "Text encoding is not supported for detection.")
    return _result(declared, DocumentFormat.UNKNOWN, False, None,
                   DocumentStatus.UNSUPPORTED, "No supported document signature was identified.")


class _DocumentLimit(Exception):
    pass


def _detect_ooxml(payload: bytes, limits: DocumentLimits) -> DocumentFormat | None:
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        infos = archive.infolist()
        if len(infos) > limits.max_zip_members:
            raise _DocumentLimit("OOXML member-count limit exceeded.")
        names: set[str] = set()
        total = 0
        for info in infos:
            name = info.filename
            normalized = name.replace("\\", "/")
            parts = PurePosixPath(normalized).parts
            if (name in names or normalized.startswith("/") or ".." in parts
                    or (parts and ":" in parts[0])
                    or "\x00" in name or info.flag_bits & 1):
                raise ValueError("Duplicate, unsafe or encrypted ZIP member.")
            names.add(name)
            if info.file_size > limits.max_member_bytes:
                raise _DocumentLimit("OOXML member-size limit exceeded.")
            if info.file_size and (not info.compress_size
                    or info.file_size > info.compress_size * limits.max_compression_ratio):
                raise _DocumentLimit("OOXML compression-ratio limit exceeded.")
            total += info.file_size
            if total > limits.max_total_uncompressed_bytes:
                raise _DocumentLimit("OOXML total expansion limit exceeded.")
        candidates = {_OOXML_PARTS[name] for name in names if name in _OOXML_PARTS}
        if len(candidates) != 1 or _CONTENT_TYPES not in names:
            return None
        content_info = archive.getinfo(_CONTENT_TYPES)
        if content_info.file_size > 256 * 1024:
            raise _DocumentLimit("OOXML content-types part exceeds its limit.")
        with archive.open(content_info) as source:
            xml = source.read(256 * 1024 + 1)
        if len(xml) > 256 * 1024:
            raise _DocumentLimit("OOXML content-types part exceeds its read limit.")
        root = ElementTree.fromstring(xml)
        main_types = {node.attrib.get("ContentType") for node in root
                      if node.tag.rsplit("}", 1)[-1] == "Override"
                      and node.attrib.get("PartName", "").lstrip("/") in _OOXML_PARTS}
        kinds = {_CONTENT_MAIN[value] for value in main_types if value in _CONTENT_MAIN}
        return next(iter(candidates)) if len(kinds) == 1 and kinds == candidates else None


def _compare(declared, declared_format, detected, signature, structure):
    warnings = () if declared_format in {DocumentFormat.UNKNOWN, detected} else (
        "Declared extension does not match the detected document format.",)
    return FormatDetection(declared, detected, signature, structure,
                           DocumentStatus.AVAILABLE, warnings)


def _result(declared, detected, signature, structure, status, warning):
    return FormatDetection(declared, detected, signature, structure, status,
                           (warning,), ("Format identification does not authenticate origin or authorship.",))
