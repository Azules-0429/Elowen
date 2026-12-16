"""Typed value contracts shared by application and presentation layers.

The records intentionally contain identifiers and forensic observations only;
they are not an alternate persistence model and do not rewrite historical data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from math import isfinite
from types import MappingProxyType
from typing import Mapping


class AnalysisValidationError(ValueError):
    """A safe, user-correctable error in an analysis request."""


class OperationState(StrEnum):
    CREATED = "CREATED"
    VALIDATING = "VALIDATING"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    CANCELLING = "CANCELLING"
    FINALIZING = "FINALIZING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True, slots=True)
class OperationFailure:
    """Safe, typed failure payload carried from a worker to its owner."""

    error_code: str
    error_type: str | None
    message: str
    details: str | None = None
    operation_id: str | None = None
    module: str | None = None
    function: str | None = None
    line: int | None = None


@dataclass(frozen=True, slots=True)
class WhatsAppAnalysisRequest:
    """Validated input contract for one WhatsApp TXT/ZIP analysis.

    ``owner_identifier`` is the stable ID of an observed participant selected
    by the investigator. ``None`` means the owner is unknown and messages must
    retain UNKNOWN direction. It is never treated as an empty-name sentinel.
    """

    case_id: int
    evidence_id: str
    work_copy_id: str
    actor: str
    owner_identifier: str | None = None
    date_format: str = "AUTO"
    conversation_type: str = "AUTO"
    timezone_name: str | None = None
    additional_config: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self):
        if isinstance(self.case_id, bool) or not isinstance(self.case_id, int) or self.case_id <= 0:
            raise AnalysisValidationError("A valid case ID is required.")
        for name in ("evidence_id", "work_copy_id", "actor"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise AnalysisValidationError(f"A non-empty {name.replace('_', ' ')} is required.")
            object.__setattr__(self, name, value.strip())
        owner = self.owner_identifier
        if owner is not None:
            if not isinstance(owner, str):
                raise AnalysisValidationError("Owner identifier must be a selected participant ID or None.")
            owner = owner.strip() or None
            object.__setattr__(self, "owner_identifier", owner)
        if not isinstance(self.date_format, str):
            raise AnalysisValidationError("Date format must be AUTO, DMY, or MDY.")
        date_format = self.date_format.strip().upper()
        if date_format not in {"AUTO", "DMY", "MDY"}:
            raise AnalysisValidationError("Date format must be AUTO, DMY, or MDY.")
        object.__setattr__(self, "date_format", date_format)
        if not isinstance(self.conversation_type, str):
            raise AnalysisValidationError("Conversation type must be AUTO, INDIVIDUAL, or GROUP.")
        conversation_type = self.conversation_type.strip().upper()
        if conversation_type not in {"AUTO", "INDIVIDUAL", "GROUP"}:
            raise AnalysisValidationError("Conversation type must be AUTO, INDIVIDUAL, or GROUP.")
        object.__setattr__(self, "conversation_type", conversation_type)
        timezone_name = self.timezone_name
        if timezone_name is not None:
            if not isinstance(timezone_name, str):
                raise AnalysisValidationError("Timezone must be an IANA name or None.")
            object.__setattr__(self, "timezone_name", timezone_name.strip() or None)
        if not isinstance(self.additional_config, Mapping):
            raise AnalysisValidationError("Additional analysis configuration must be a mapping.")
        config = dict(self.additional_config)
        for key, value in config.items():
            if not isinstance(key, str) or not key.strip():
                raise AnalysisValidationError("Additional configuration keys must be non-empty strings.")
            if not (value is None or isinstance(value, (str, int, bool))
                    or isinstance(value, float) and isfinite(value)):
                raise AnalysisValidationError("Additional configuration values must be finite JSON scalars.")
        if config:
            raise AnalysisValidationError("This parser version has no additional configuration options.")
        object.__setattr__(self, "additional_config", MappingProxyType(config))


class OperationAdmissionStatus(StrEnum):
    STARTED = "STARTED"
    QUEUED = "QUEUED"
    ALREADY_RUNNING = "ALREADY_RUNNING"
    BUSY = "BUSY"
    REJECTED = "REJECTED"
    INVALID_CONTEXT = "INVALID_CONTEXT"
    PROVENANCE_FAILED = "PROVENANCE_FAILED"
    CANCELLED = "CANCELLED"
    OPERATION_EXCEPTION = "OPERATION_EXCEPTION"
    WORKER_FINISHED_WITHOUT_RESULT = "WORKER_FINISHED_WITHOUT_RESULT"
    FAILED = "FAILED"


class OperationAdmissionReason(StrEnum):
    IDEMPOTENT_DUPLICATE_ATTACHED = "IDEMPOTENT_DUPLICATE_ATTACHED"
    CHANNEL_BUSY_DIFFERENT_REQUEST = "CHANNEL_BUSY_DIFFERENT_REQUEST"
    RESOURCE_BUSY = "RESOURCE_BUSY"
    DUPLICATE_KEY_REJECTED = "DUPLICATE_KEY_REJECTED"
    OPERATION_QUEUE_FULL = "OPERATION_QUEUE_FULL"
    WORKER_START_FAILED = "WORKER_START_FAILED"
    INVALID_CONTEXT = "INVALID_CONTEXT"
    PROVENANCE_FAILED = "PROVENANCE_FAILED"
    CANCELLED = "CANCELLED"
    OPERATION_EXCEPTION = "OPERATION_EXCEPTION"
    WORKER_FINISHED_WITHOUT_RESULT = "WORKER_FINISHED_WITHOUT_RESULT"


class OperationChannel(StrEnum):
    FORENSIC_IO = "forensic_io"
    ANALYSIS = "analysis"
    MEDIA = "media_viewer"
    REPORTS = "reports"
    UI = "default"


@dataclass(frozen=True, slots=True)
class InvestigationContext:
    """Immutable selection snapshot attached to an operation."""

    case_id: str | None = None
    evidence_id: str | None = None
    work_copy_id: str | None = None
    analysis_id: str | None = None
    intelligence_run_id: str | None = None
    conversation_id: str | None = None
    period_start: str | None = None
    period_end: str | None = None
    revision: int = 0

    def as_dict(self) -> dict[str, str | int | None]:
        return {
            "case_id": self.case_id,
            "evidence_id": self.evidence_id,
            "work_copy_id": self.work_copy_id,
            "analysis_id": self.analysis_id,
            "intelligence_run_id": self.intelligence_run_id,
            "conversation_id": self.conversation_id,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "context_revision": self.revision,
        }


@dataclass(frozen=True, slots=True)
class OperationRequest:
    operation_id: str
    operation_type: str
    channel: OperationChannel
    context: InvestigationContext
    resource_keys: tuple[str, ...] = ()
    owner_id: str = ""


@dataclass(frozen=True, slots=True)
class OperationResult:
    operation_id: str
    state: OperationState
    value: object | None = None
    error_code: str | None = None
    owner_id: str = ""
    operation_type: str = ""
    key: str = ""
    context: InvestigationContext = InvestigationContext()
    error_message: str | None = None
    reason_code: OperationAdmissionReason | None = None
    error_type: str | None = None
    error_details: str | None = None
    error_module: str | None = None
    error_function: str | None = None
    error_line: int | None = None


@dataclass(frozen=True, slots=True)
class EvidenceSummary:
    evidence_id: str
    case_id: str
    name: str
    integrity_status: str


@dataclass(frozen=True, slots=True)
class WorkCopySummary:
    work_copy_id: str
    evidence_id: str
    sha256: str
    verification_status: str


@dataclass(frozen=True, slots=True)
class MultimediaRecord:
    attachment_id: str
    case_id: int
    evidence_id: str
    work_copy_id: str
    analysis_id: str
    intelligence_run_id: str | None
    original_name: str
    media_type: str
    availability: str
    sha256: str | None
    size_bytes: int | None
    processing_status: str
    references: tuple["AttachmentReference", ...] = ()

    def __post_init__(self):
        for field in ("attachment_id", "evidence_id", "work_copy_id", "analysis_id", "original_name"):
            if not getattr(self, field):
                raise ValueError(f"Multimedia inventory contract requires {field}.")
        if self.case_id is None:
            raise ValueError("Multimedia inventory contract requires case_id.")
        if self.media_type not in {"IMAGE", "AUDIO", "VIDEO", "DOCUMENT", "OTHER"}:
            raise ValueError("Multimedia inventory contract has an unsupported media_type.")

    @property
    def source_sha256(self) -> str | None:
        """Compatibility name for callers describing a physical source hash."""
        return self.sha256


@dataclass(frozen=True, slots=True)
class ImagePreviewResult:
    """Verified image bytes transformed only for in-memory presentation."""

    case_id: int
    evidence_id: str
    work_copy_id: str
    analysis_id: str
    attachment_id: str
    media_sha256: str
    format: str
    width: int
    height: int
    png: bytes
    derivative_sha256: str
    warnings: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    intelligence_run_id: str | None = None
    context_revision: int | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "case_id": self.case_id, "evidence_id": self.evidence_id,
            "work_copy_id": self.work_copy_id, "analysis_id": self.analysis_id,
            "attachment_id": self.attachment_id, "media_sha256": self.media_sha256,
            "format": self.format, "width": self.width, "height": self.height,
            "png": self.png, "derivative_sha256": self.derivative_sha256,
            "warnings": list(self.warnings), "limitations": list(self.limitations),
            "intelligence_run_id": self.intelligence_run_id,
            "context_revision": self.context_revision,
        }


@dataclass(frozen=True, slots=True)
class AudioPlaybackResult:
    """Hash-bound decoded PCM and its technical playback parameters."""

    case_id: int
    evidence_id: str
    work_copy_id: str
    analysis_id: str
    attachment_id: str
    media_sha256: str
    pcm: bytes
    sample_rate_hz: int
    channels: int
    sample_format: str
    duration_seconds: float
    truncated: bool
    first_timestamp_seconds: float | None = None
    timestamps_contiguous: bool | None = None
    format_detected: str = ""
    codec: str = ""
    container: str = ""
    warnings: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    filename: str = ""
    intelligence_run_id: str | None = None
    context_revision: int | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "case_id": self.case_id, "evidence_id": self.evidence_id,
            "work_copy_id": self.work_copy_id, "analysis_id": self.analysis_id,
            "attachment_id": self.attachment_id, "media_sha256": self.media_sha256,
            "pcm": self.pcm, "sample_rate_hz": self.sample_rate_hz,
            "channels": self.channels, "sample_format": self.sample_format,
            "duration_seconds": self.duration_seconds, "truncated": self.truncated,
            "first_timestamp_seconds": self.first_timestamp_seconds,
            "timestamps_contiguous": self.timestamps_contiguous,
            "format_detected": self.format_detected, "codec": self.codec,
            "container": self.container,
            "warnings": list(self.warnings), "limitations": list(self.limitations),
            "filename": self.filename, "intelligence_run_id": self.intelligence_run_id,
            "context_revision": self.context_revision,
        }


@dataclass(frozen=True, slots=True)
class AttachmentReference:
    reference_id: str
    message_id: str | None
    attachment_id: str | None
    declared_name: str
    match_status: str
    case_id: int | None = None
    evidence_id: str | None = None
    work_copy_id: str | None = None
    analysis_id: str | None = None
    intelligence_run_id: str | None = None
    source_reference_id: str | None = None
    source_name: str | None = None
    conversation_id: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    candidate_count: int = 0
    source_start_offset: int | None = None
    source_end_offset: int | None = None
    matched_member_name: str | None = None
    conversation_title: str | None = None
    participant_label: str | None = None
    direction: str | None = None
    timestamp_original: str | None = None
    timestamp_local: str | None = None
    timestamp_quality: str | None = None
    message_text: str | None = None


@dataclass(frozen=True, slots=True)
class MediaNavigationTarget:
    case_id: str
    analysis_id: str
    intelligence_run_id: str
    attachment_id: str
    media_type: str
    content_status: str
    availability: str
    sha256: str | None
    evidence_id: str | None = None
    work_copy_id: str | None = None

    @property
    def ready(self) -> bool:
        return (self.content_status == "READABLE" and self.availability in
                {"AVAILABLE", "AMBIGUOUS_MATCH"} and bool(self.sha256))


@dataclass(frozen=True, slots=True)
class MediaNavigationResolution:
    target: MediaNavigationTarget | None
    reason: str
