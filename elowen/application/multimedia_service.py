"""Independent, provenance-checked access to media in a WhatsApp work copy.

This service uses the persisted WhatsApp analysis inventory to resolve stable
attachment IDs. It does not require an EIE run and does not depend on widgets.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import hashlib
import io
from pathlib import Path

from PIL import Image

from elowen.analysis.media_pipeline import decode_audio_for_playback, decode_video_for_playback
from elowen.analysis.multimedia_analyzer import create_safe_preview, detect_format
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.database.connection import get_connection
from elowen.domain.contracts import (AttachmentReference, AudioPlaybackResult,
    ImagePreviewResult, MultimediaRecord)
from elowen.infrastructure.repositories.multimedia_repository import MultimediaRepository
from elowen.parsers.whatsapp_zip import read_whatsapp_zip


MAX_WORK_COPY_ARCHIVE_BYTES = 500 * 1024 * 1024
READABLE_ASSOCIATIONS = frozenset({"AVAILABLE", "AMBIGUOUS_MATCH"})


@dataclass(frozen=True, slots=True)
class VerifiedMediaSource:
    case_id: int
    evidence_id: str
    work_copy_id: str
    analysis_id: str
    attachment_id: str
    original_name: str
    media_type: str
    sha256: str
    size_bytes: int
    payload: bytes


class MultimediaService:
    """Recover and decode a single inventoried member from a verified copy."""

    def __init__(self, db_path, evidence_manager: EvidenceManager,
                 work_copy_manager: WorkCopyManager, repository=None):
        self.db_path = Path(db_path)
        self.evidence = evidence_manager
        self.work_copies = work_copy_manager
        self.repository = repository or MultimediaRepository(db_path)

    def list_analysis_attachments(self, *, case_id, evidence_id, work_copy_id, analysis_id):
        rows = self.repository.list_analysis_attachments(case_id=case_id, evidence_id=evidence_id,
            work_copy_id=work_copy_id, analysis_id=analysis_id)
        records = []
        for row in rows:
            references = tuple(AttachmentReference(
                reference_id=reference["reference_id"], message_id=reference["message_id"],
                attachment_id=reference["attachment_id"], declared_name=reference["declared_name"],
                match_status=reference["match_status"], case_id=row["case_id"],
                evidence_id=row["evidence_id"], work_copy_id=row["work_copy_id"],
                analysis_id=row["analysis_id"], intelligence_run_id=None,
                source_reference_id=reference["source_reference_id"],
                source_name=reference["source_name"], conversation_id=reference["conversation_id"],
                line_start=reference["line_start"], line_end=reference["line_end"],
                candidate_count=reference["candidate_count"],
                source_start_offset=reference["source_start_offset"],
                source_end_offset=reference["source_end_offset"],
                matched_member_name=reference["matched_member_name"],
                conversation_title=reference["conversation_title"],
                participant_label=reference["participant_label"],
                direction=reference["direction"],
                timestamp_original=reference["original_timestamp"],
                timestamp_local=reference["timestamp_local"],
                timestamp_quality=reference["timestamp_quality"],
                message_text=reference["text_original"])
                for reference in self.repository.list_attachment_references(
                    analysis_id=row["analysis_id"], attachment_id=row["attachment_id"]))
            records.append(MultimediaRecord(attachment_id=row["attachment_id"],
                case_id=row["case_id"], evidence_id=row["evidence_id"],
                work_copy_id=row["work_copy_id"], analysis_id=row["analysis_id"],
                intelligence_run_id=row["intelligence_run_id"], original_name=row["original_name"],
                media_type=row["media_type"], availability=row["availability"],
                sha256=row["sha256"], size_bytes=row["size_bytes"],
                processing_status=row["processing_status"], references=references))
        return records

    def list_linked_findings(self, *, analysis_id, attachment_id):
        return [dict(row) for row in self.repository.list_findings_for_attachment(
            analysis_id=analysis_id, attachment_id=attachment_id)]

    def resolve_attachment(self, *, case_id, evidence_id, work_copy_id,
                           analysis_id, attachment_id):
        row = self.repository.find_analysis_attachment(case_id=case_id,
            evidence_id=evidence_id, work_copy_id=work_copy_id, analysis_id=analysis_id,
            attachment_id=attachment_id)
        return dict(row) if row else None

    def read_verified_attachment(self, *, case_id, evidence_id, work_copy_id,
                                 analysis_id, attachment_id, actor,
                                 include_document_data=False) -> VerifiedMediaSource:
        actor = _declared_actor(actor)
        record = self.resolve_attachment(case_id=case_id, evidence_id=evidence_id,
            work_copy_id=work_copy_id, analysis_id=analysis_id, attachment_id=attachment_id)
        if record is None:
            raise ValueError("The attachment ID does not belong to this completed analysis and work copy.")
        if record["availability"] not in READABLE_ASSOCIATIONS:
            raise ValueError("The physical attachment is unavailable in the selected work copy.")
        if (not record["sha256"] or len(record["sha256"]) != 64
                or any(character not in "0123456789abcdef" for character in record["sha256"].lower())):
            raise ValueError("The attachment has no valid SHA-256 reference.")

        evidence_before = self.evidence.verify_evidence(evidence_id, actor=actor)
        copy_before = self.work_copies.verify_work_copy(work_copy_id)
        expected_evidence = self.evidence.get_evidence(evidence_id)
        expected_copy = self.work_copies.get_work_copy(work_copy_id)
        if (not evidence_before["verified"] or not copy_before["verified"]
                or not expected_evidence or not expected_copy
                or expected_copy["evidence_id"] != evidence_id
                or expected_copy["case_id"] != case_id
                or evidence_before["calculated"] != copy_before["calculated"]):
            raise ValueError("Preserved evidence or working-copy integrity verification failed.")

        path = self.work_copies.get_work_copy_path(work_copy_id)
        before = path.stat()
        if before.st_size > MAX_WORK_COPY_ARCHIVE_BYTES:
            raise ValueError("The WhatsApp archive exceeds the configured read limit.")
        archive_bytes = path.read_bytes()
        if len(archive_bytes) != before.st_size:
            raise ValueError("The work copy changed while it was being read.")
        package = read_whatsapp_zip(archive_bytes, include_attachment_data=True,
            attachment_names={record["original_name"]},
            include_document_data=include_document_data)
        candidates = [member for member in package["attachments"]
            if member["name"] == record["original_name"]
            and member["sha256"] == record["sha256"]
            and member.get("payload") is not None]
        if len(candidates) != 1:
            raise ValueError("The exact physical attachment and hash were not uniquely resolved in the work copy.")
        member = candidates[0]
        payload = member["payload"]
        if hashlib.sha256(payload).hexdigest() != record["sha256"]:
            raise ValueError("The selected attachment bytes do not match their stored SHA-256.")

        after = path.stat()
        evidence_after = self.evidence.verify_evidence(evidence_id, actor=actor)
        copy_after = self.work_copies.verify_work_copy(work_copy_id)
        if (before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns
                or not evidence_after["verified"] or not copy_after["verified"]
                or evidence_after["calculated"] != evidence_before["calculated"]
                or copy_after["calculated"] != copy_before["calculated"]):
            raise ValueError("Evidence or working-copy provenance changed during media access.")

        return VerifiedMediaSource(case_id=record["case_id"], evidence_id=evidence_id,
            work_copy_id=work_copy_id, analysis_id=analysis_id, attachment_id=attachment_id,
            original_name=record["original_name"], media_type=record["media_type"],
            sha256=record["sha256"], size_bytes=len(payload), payload=payload)

    def read_verified_document_attachment(self, *, case_id, evidence_id, work_copy_id,
                                          analysis_id, attachment_id, actor,
                                          max_document_bytes):
        """Public typed adapter for document bytes from the existing verified ZIP path."""
        if type(max_document_bytes) is not int or max_document_bytes <= 0:
            raise ValueError("A positive document byte limit is required.")
        record = self.resolve_attachment(case_id=case_id, evidence_id=evidence_id,
            work_copy_id=work_copy_id, analysis_id=analysis_id, attachment_id=attachment_id)
        if record is None or record["media_type"] != "DOCUMENT":
            raise ValueError("The attachment is not a document in the selected completed analysis.")
        if record["availability"] != "AVAILABLE":
            raise ValueError("The physical document is unavailable or not uniquely associated.")
        if record["size_bytes"] is None or record["size_bytes"] > max_document_bytes:
            raise ValueError("The declared document size exceeds its configured read limit.")
        source = self.read_verified_attachment(case_id=case_id, evidence_id=evidence_id,
            work_copy_id=work_copy_id, analysis_id=analysis_id,
            attachment_id=attachment_id, actor=actor, include_document_data=True)
        if source.media_type != "DOCUMENT" or source.size_bytes > max_document_bytes:
            raise ValueError("The verified document exceeds its configured read limit.")
        return source

    def verify_source_after_processing(self, source, actor):
        """Revalidate provenance and payload hash after a downstream read-only operation."""
        self._verify_after_processing(source, actor)

    def preview_image(self, **context):
        source = self.read_verified_attachment(**context)
        if source.media_type != "IMAGE":
            raise ValueError("The selected attachment is not an image.")
        preview = create_safe_preview(source.payload)
        with Image.open(io.BytesIO(source.payload)) as image:
            source_width, source_height = image.size
        source_format = detect_format(source.payload)
        self._verify_after_processing(source, context["actor"])
        self._record_media_action("MEDIA_IMAGE_PREVIEWED", source, context["actor"], {
            "derivative_sha256": hashlib.sha256(preview).hexdigest(),
            "derivative_size_bytes": len(preview), "decoder": "Pillow"})
        _png_dimensions(preview)
        return ImagePreviewResult(case_id=source.case_id, evidence_id=source.evidence_id,
            work_copy_id=source.work_copy_id, analysis_id=source.analysis_id,
            attachment_id=source.attachment_id, media_sha256=source.sha256,
            format=source_format, width=source_width, height=source_height, png=preview,
            derivative_sha256=hashlib.sha256(preview).hexdigest(),
            warnings=("Preview is a derived presentation image.",),
            limitations=("Declared image metadata is not authenticated.",)).as_dict() | {
                "filename": source.original_name,
                "notice": "Preview derived from hash-verified work-copy bytes; declared metadata is not authenticated."}

    def decode_audio(self, *, sample_rate=48_000, channels=2, sample_format="s16", **context):
        source = self.read_verified_attachment(**context)
        if source.media_type != "AUDIO":
            raise ValueError("The selected attachment is not audio.")
        result = decode_audio_for_playback(source.payload, sample_rate=sample_rate,
            channels=channels, sample_format=sample_format)
        self._verify_after_processing(source, context["actor"])
        self._record_media_action("MEDIA_AUDIO_DECODED_FOR_PLAYBACK", source, context["actor"], {
            "sample_rate_hz": result["sample_rate_hz"], "channels": result["channels"],
            "sample_format": result["sample_format"], "duration_seconds": result["duration_seconds"],
            "decoder": "PyAV"})
        return AudioPlaybackResult(case_id=source.case_id, evidence_id=source.evidence_id,
            work_copy_id=source.work_copy_id, analysis_id=source.analysis_id,
            attachment_id=source.attachment_id, media_sha256=source.sha256,
            pcm=result["pcm"], sample_rate_hz=result["sample_rate_hz"],
            channels=result["channels"], sample_format=result["sample_format"],
            duration_seconds=result["duration_seconds"], truncated=result["truncated"],
            first_timestamp_seconds=result.get("first_timestamp_seconds"),
            timestamps_contiguous=result.get("timestamps_contiguous"),
            format_detected=detect_format(source.payload), codec=result.get("codec", ""),
            container=result.get("container", ""),
            warnings=(("Playback PCM was truncated at the configured limit.",)
                if result.get("truncated") else ()),
            limitations=("Successful decoding does not establish physical audibility.",
                "Waveform observations do not identify speech content or speaker identity."),
            filename=source.original_name).as_dict()

    def decode_video(self, *, sample_rate=48_000, channels=2, sample_format="s16", **context):
        source = self.read_verified_attachment(**context)
        if source.media_type != "VIDEO":
            raise ValueError("The selected attachment is not video.")
        result = decode_video_for_playback(source.payload, audio_sample_rate=sample_rate,
            audio_channels=channels, audio_sample_format=sample_format)
        self._verify_after_processing(source, context["actor"])
        self._record_media_action("MEDIA_VIDEO_DECODED_FOR_PLAYBACK", source, context["actor"], {
            "frame_count": result["frame_count"], "duration_seconds": result["duration_seconds"],
            "sample_interval_seconds": result["sample_interval_seconds"],
            "audio_stream_present": result["audio_stream_present"],
            "audio_codec": result["audio_codec"],
            "audio_playback_synchronized": result["audio_playback_synchronized"],
            "truncated": result["truncated"], "total_output_bytes": result["total_output_bytes"],
            "decoder": "PyAV"})
        return {**result, "format_detected": detect_format(source.payload),
            "attachment_id": source.attachment_id, "case_id": source.case_id,
            "analysis_id": source.analysis_id,
            "evidence_id": source.evidence_id, "work_copy_id": source.work_copy_id,
            "media_sha256": source.sha256, "filename": source.original_name}

    def _record_media_action(self, event_type, source, actor, details):
        with closing(get_connection(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            self.evidence.audit.append_event(connection, event_type, actor, "SUCCESS",
                source.case_id, source.evidence_id, {
                    "analysis_id": source.analysis_id, "work_copy_id": source.work_copy_id,
                    "attachment_id": source.attachment_id,
                    "media_sha256": source.sha256, **details})

    def _verify_after_processing(self, source, actor):
        evidence = self.evidence.verify_evidence(source.evidence_id, actor=actor)
        working_copy = self.work_copies.verify_work_copy(source.work_copy_id)
        if (not evidence.get("verified") or not working_copy.get("verified")
                or evidence.get("calculated") != working_copy.get("calculated")
                or hashlib.sha256(source.payload).hexdigest() != source.sha256):
            raise ValueError("Evidence or working-copy integrity changed during multimedia processing.")


def _declared_actor(actor):
    actor = actor.strip() if isinstance(actor, str) else ""
    if not actor:
        raise ValueError("A declared operator is required for verified media access.")
    return actor


def _png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError("The generated image preview is not a valid PNG representation.")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    if width <= 0 or height <= 0:
        raise ValueError("The generated image preview has invalid dimensions.")
    return width, height
