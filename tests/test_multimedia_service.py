import hashlib
import io
import json
import zipfile
from contextlib import closing

from PIL import Image
import pytest

from elowen.application.multimedia_service import MultimediaService
from elowen.core.analysis_manager import AnalysisManager
from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.database.connection import get_connection
from elowen.utils.synthetic_multimedia import generate_multimedia_scenario


def _synthetic_whatsapp_export(path, image_format):
    image = Image.new("RGB", (8, 6), (28, 106, 65))
    image_bytes = io.BytesIO()
    image.save(image_bytes, format=image_format)
    image_name = "photo.jpg" if image_format == "JPEG" else "photo.png"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("chat.txt", f"25/11/2026, 08:00 - Ana: {image_name} (archivo adjunto)\n")
        archive.writestr(image_name, image_bytes.getvalue())
    return image_name, image_bytes.getvalue()


@pytest.mark.parametrize("image_format", ["JPEG", "PNG"])
def test_image_preview_uses_verified_whatsapp_inventory_without_eie(tmp_path, image_format):
    database = tmp_path / "multimedia-service.db"
    preserved = tmp_path / "preserved"
    work_copies_root = tmp_path / "work-copies"
    source = tmp_path / "synthetic-export.zip"
    image_name, expected_image = _synthetic_whatsapp_export(source, image_format)
    cases = CaseManager(database)
    case_id = cases.create_case(case_number="MEDIA-SERVICE-SYN", name="Synthetic media",
        investigator="Synthetic examiner", analysis_date="2026-11-27", description="Synthetic fixture")
    evidence_manager = EvidenceManager(database, preserved)
    evidence = evidence_manager.import_evidence(case_id, source, "Synthetic examiner")
    copies = WorkCopyManager(database, preserved, work_copies_root)
    work_copy = copies.create_work_copy(evidence["id"], "Synthetic examiner")
    analysis = AnalysisManager(database, preserved, work_copies_root).analyze(
        evidence["id"], work_copy["id"], actor="Synthetic examiner", date_format="DMY")
    with closing(get_connection(database)) as connection:
        attachment = connection.execute("""SELECT id,sha256,availability FROM attachments
            WHERE analysis_id=? AND original_name=?""", (analysis["analysis_id"], image_name)).fetchone()
    assert attachment and attachment["sha256"] == hashlib.sha256(expected_image).hexdigest()

    service = MultimediaService(database, evidence_manager, copies)
    inventory = service.list_analysis_attachments(case_id=case_id, evidence_id=evidence["id"],
        work_copy_id=work_copy["id"], analysis_id=analysis["analysis_id"])
    assert [row.attachment_id for row in inventory] == [attachment["id"]]
    record = inventory[0]
    assert (record.case_id, record.evidence_id, record.work_copy_id, record.analysis_id) == (
        case_id, evidence["id"], work_copy["id"], analysis["analysis_id"])
    assert record.intelligence_run_id is None
    assert (record.original_name, record.media_type, record.availability, record.sha256,
        record.size_bytes, record.processing_status) == (
            image_name, "IMAGE", "AVAILABLE", attachment["sha256"], len(expected_image), "NOT_ANALYZED")
    assert len(record.references) == 1
    reference = record.references[0]
    assert reference.attachment_id == record.attachment_id
    assert reference.analysis_id == record.analysis_id
    assert reference.source_reference_id and reference.line_start == 1
    assert reference.source_start_offset is not None and reference.matched_member_name == image_name
    assert reference.conversation_title and reference.participant_label == "Ana"
    assert reference.timestamp_original and image_name in reference.message_text
    preview = service.preview_image(case_id=case_id, evidence_id=evidence["id"],
        work_copy_id=work_copy["id"], analysis_id=analysis["analysis_id"],
        attachment_id=attachment["id"], actor="Synthetic examiner")
    rendered = Image.open(io.BytesIO(preview["png"]))
    assert rendered.size == (8, 6)
    assert preview["media_sha256"] == hashlib.sha256(expected_image).hexdigest()
    assert preview["format"] == image_format
    assert (preview["width"], preview["height"]) == (8, 6)
    assert len(preview["derivative_sha256"]) == 64
    assert preview["analysis_id"] == analysis["analysis_id"]
    assert preview["work_copy_id"] == work_copy["id"]
    with closing(get_connection(database)) as connection:
        event = connection.execute("SELECT event_type,actor,case_id,evidence_id,details_json FROM audit_events "
            "WHERE event_type='MEDIA_IMAGE_PREVIEWED' ORDER BY id DESC LIMIT 1").fetchone()
    assert event and event["event_type"] == "MEDIA_IMAGE_PREVIEWED"
    assert event["actor"] == "Synthetic examiner" and event["case_id"] == case_id
    assert event["evidence_id"] == evidence["id"]
    event_details = json.loads(event["details_json"])
    assert event_details["analysis_id"] == analysis["analysis_id"]
    assert event_details["work_copy_id"] == work_copy["id"]
    assert event_details["attachment_id"] == attachment["id"]
    assert event_details["media_sha256"] == attachment["sha256"]
    assert image_name not in event["details_json"]
    assert "payload" not in event_details and "png" not in event_details
    assert evidence_manager.audit.verify_chain()["valid"]


def test_audio_and_video_decode_from_verified_copy_without_eie(tmp_path):
    generated = generate_multimedia_scenario(tmp_path / "generated-synthetic")
    archive = generated["output_directory"] / generated["archive"]["filename"]
    database = tmp_path / "media-codecs.db"
    preserved = tmp_path / "codec-preserved"
    copies_root = tmp_path / "codec-copies"
    case_id = CaseManager(database).create_case(case_number="MEDIA-CODEC-SYN",
        name="Synthetic codecs", investigator="Synthetic examiner",
        analysis_date="2026-11-27", description="Generated synthetic media only")
    evidence_manager = EvidenceManager(database, preserved)
    evidence = evidence_manager.import_evidence(case_id, archive, "Synthetic examiner")
    copies = WorkCopyManager(database, preserved, copies_root)
    work_copy = copies.create_work_copy(evidence["id"], "Synthetic examiner")
    analysis = AnalysisManager(database, preserved, copies_root).analyze(
        evidence["id"], work_copy["id"], actor="Synthetic examiner", date_format="DMY")
    names = ("voice_opus.ogg", "voice.wav", "voice_aac.m4a", "voice_mp3.mp3", "video_h264.mp4")
    with closing(get_connection(database)) as connection:
        attachments = {row["original_name"]: dict(row) for row in connection.execute(
            "SELECT id,original_name,sha256,availability FROM attachments WHERE analysis_id=?",
            (analysis["analysis_id"],)) if row["original_name"] in names}
    assert set(attachments) == set(names)
    service = MultimediaService(database, evidence_manager, copies)
    context = {"case_id": case_id, "evidence_id": evidence["id"],
        "work_copy_id": work_copy["id"], "analysis_id": analysis["analysis_id"],
        "actor": "Synthetic examiner"}
    for filename in names[:-1]:
        decoded = service.decode_audio(**context, attachment_id=attachments[filename]["id"])
        assert decoded["pcm"] and decoded["sample_rate_hz"] == 48_000
        assert decoded["duration_seconds"] > 0 and decoded["codec"]
        assert decoded["format_detected"] and decoded["container"]
        assert decoded["media_sha256"] == attachments[filename]["sha256"]
    decoded_video = service.decode_video(**context, attachment_id=attachments["video_h264.mp4"]["id"])
    assert decoded_video["video_codec"] == "h264"
    assert decoded_video["frames"] and decoded_video["media_sha256"] == attachments["video_h264.mp4"]["sha256"]
    with closing(get_connection(database)) as connection:
        audited = {row["event_type"] for row in connection.execute("SELECT DISTINCT event_type FROM audit_events")}
        media_events = connection.execute("SELECT details_json FROM audit_events WHERE "
            "event_type IN ('MEDIA_AUDIO_DECODED_FOR_PLAYBACK','MEDIA_VIDEO_DECODED_FOR_PLAYBACK')").fetchall()
    assert {"MEDIA_AUDIO_DECODED_FOR_PLAYBACK", "MEDIA_VIDEO_DECODED_FOR_PLAYBACK"} <= audited
    assert all(json.loads(row["details_json"])["work_copy_id"] == work_copy["id"] for row in media_events)
    assert evidence_manager.audit.verify_chain()["valid"]
