"""Typed contracts shared by document detection, extraction and presentation."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class DocumentFormat(StrEnum):
    PDF = "PDF"
    DOCX = "DOCX"
    XLSX = "XLSX"
    PPTX = "PPTX"
    TXT = "TXT"
    CSV = "CSV"
    UNKNOWN = "UNKNOWN"


class DocumentStatus(StrEnum):
    AVAILABLE = "AVAILABLE"
    NOT_ANALYZED = "NOT_ANALYZED"
    ANALYZED = "ANALYZED"
    PARTIAL = "PARTIAL"
    NO_EXTRACTABLE_TEXT = "NO_EXTRACTABLE_TEXT"
    ENCRYPTED = "ENCRYPTED"
    UNSUPPORTED = "UNSUPPORTED"
    DAMAGED = "DAMAGED"
    LIMIT_EXCEEDED = "LIMIT_EXCEEDED"
    INTEGRITY_FAILED = "INTEGRITY_FAILED"
    AMBIGUOUS_ASSOCIATION = "AMBIGUOUS_ASSOCIATION"
    MISSING = "MISSING"
    CANCELLED = "CANCELLED"
    OBSOLETE = "OBSOLETE"


@dataclass(frozen=True, slots=True)
class DocumentLimits:
    """Central resource budgets; all ZIP limits apply to bytes actually read."""

    max_document_bytes: int = 64 * 1024 * 1024
    max_zip_members: int = 4096
    max_member_bytes: int = 64 * 1024 * 1024
    max_total_uncompressed_bytes: int = 256 * 1024 * 1024
    max_compression_ratio: int = 200
    max_pdf_pages: int = 500
    max_text_characters: int = 2_000_000
    max_sheets: int = 128
    max_rows: int = 100_000
    max_columns: int = 512
    max_cells: int = 1_000_000
    max_paragraphs: int = 100_000
    max_tables: int = 10_000
    max_slides: int = 500

    def __post_init__(self):
        if any(type(value) is not int or value <= 0 for value in self.__dict_values()):
            raise ValueError("Document resource limits must be positive integers.")

    def __dict_values(self):
        return (getattr(self, field) for field in self.__dataclass_fields__)


@dataclass(frozen=True, slots=True)
class FormatDetection:
    declared_extension: str
    detected_format: DocumentFormat
    signature_valid: bool
    structure_valid: bool | None
    status: DocumentStatus
    warnings: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DocumentAnalysis:
    case_id: int
    evidence_id: str
    work_copy_id: str
    analysis_id: str
    attachment_id: str
    original_name: str
    member_path: str
    declared_extension: str
    detected_format: DocumentFormat
    source_sha256: str
    size_bytes: int
    status: DocumentStatus
    analyzer_version: str
    metadata: tuple[tuple[str, str], ...] = ()
    extracted_text: str = ""
    references: tuple[object, ...] = ()
    warnings: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    text_sections: tuple[tuple[str, str], ...] = ()
    tables: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True, slots=True)
class DocumentViewerData:
    """Ephemeral view payload paired with its provenance-bound analysis."""

    analysis: DocumentAnalysis
    verified_payload: bytes
