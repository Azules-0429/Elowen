"""Typed, source-linked observations for local geospatial review."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class GeospatialObservation:
    observation_id: str
    case_id: str
    evidence_id: str
    work_copy_id: str
    analysis_id: str
    intelligence_run_id: str
    observation_type: str
    location_status: str
    latitude: float | None
    longitude: float | None
    value_original: str
    message_id: str | None = None
    conversation_id: str | None = None
    message_text: str | None = None
    source_reference_id: str | None = None
    source_name: str | None = None
    source_sha256: str | None = None
    attachment_id: str | None = None
    attachment_sha256: str | None = None
    participant_label: str | None = None
    timestamp_original: str | None = None
    timestamp_local: str | None = None
    timestamp_quality: str | None = None
    conversation_title: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    start_offset: int | None = None
    end_offset: int | None = None
    validation_status: str = "UNVALIDATED"
    limitations: tuple[str, ...] = ()

    def __post_init__(self):
        required = ("observation_id", "case_id", "evidence_id", "work_copy_id",
                    "analysis_id", "intelligence_run_id", "observation_type",
                    "location_status")
        if any(not getattr(self, field) for field in required):
            raise ValueError("Geospatial observation is missing a stable context or type.")
        if self.observation_type not in {"COORDINATE_TEXT", "GEO_URI", "GOOGLE_MAPS_LINK", "EXIF_GPS"}:
            raise ValueError("Geospatial observation type is unsupported.")
        if self.location_status not in {"SHARED_LOCATION", "DECLARED_METADATA", "UNKNOWN_LOCATION"}:
            raise ValueError("Geospatial location status is unsupported.")
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Latitude and longitude must be present together.")
        if self.latitude is not None and not (-90 <= self.latitude <= 90
                and -180 <= self.longitude <= 180):
            raise ValueError("Geospatial coordinates are outside valid ranges.")
        if len(self.value_original) > 32768:
            raise ValueError("Geospatial source value exceeds its display limit.")
        if self.message_text is not None and len(self.message_text) > 64 * 1024 * 1024:
            raise ValueError("Original message exceeds the geospatial result memory limit.")
        for field in ("source_sha256", "attachment_sha256"):
            value = getattr(self, field)
            if value is not None and (len(value) != 64 or any(char not in "0123456789abcdefABCDEF" for char in value)):
                raise ValueError(f"{field} must be a SHA-256 hexadecimal digest.")


@dataclass(frozen=True, slots=True)
class GeospatialResult:
    case_id: str
    evidence_id: str
    work_copy_id: str
    analysis_id: str
    intelligence_run_id: str
    observations: tuple[GeospatialObservation, ...]
    source_sha256: str
    intelligence_result_sha256: str
    generated_at_utc: str
    conversation_id: str | None = None
    period_start: str | None = None
    period_end: str | None = None
    limits_applied: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def __post_init__(self):
        if any(not getattr(self, field) for field in
               ("case_id", "evidence_id", "work_copy_id", "analysis_id",
                 "intelligence_run_id", "source_sha256", "intelligence_result_sha256",
                 "generated_at_utc")):
            raise ValueError("Geospatial result must retain complete source context.")
        for field in ("source_sha256", "intelligence_result_sha256"):
            value = getattr(self, field)
            if len(value) != 64 or any(char not in "0123456789abcdefABCDEF" for char in value):
                raise ValueError(f"{field} must be a SHA-256 digest.")
        for item in self.observations:
            if (item.case_id, item.evidence_id, item.work_copy_id,
                    item.analysis_id, item.intelligence_run_id) != (
                    self.case_id, self.evidence_id, self.work_copy_id,
                    self.analysis_id, self.intelligence_run_id):
                raise ValueError("Geospatial result contains a foreign-context observation.")
            if self.conversation_id and item.conversation_id != self.conversation_id:
                raise ValueError("Geospatial result contains an observation outside its conversation scope.")
