from __future__ import annotations

import io
import json
import av
import numpy as np
import os
import re
import subprocess
import sys
import wave
import zipfile
from copy import deepcopy
from pathlib import Path

from PIL import Image
from PySide6.QtPdf import QPdfDocument
from pypdf import PdfReader
import pytest

import elowen.analysis.intelligence_engine as intelligence_engine_module
from elowen.analysis.artifact_extractor import extract_artifacts
from elowen.analysis.communication_analyzer import build_communication_network, summarize_timeline
from elowen.analysis.correlation_engine import correlate_with_existing
from elowen.analysis.findings_manager import FindingsManager
from elowen.analysis.intelligence_engine import IntelligenceEngine
from elowen.analysis.multimedia_analyzer import analyze_media, create_safe_preview, detect_format
from elowen.analysis.pattern_detector import detect_findings
from elowen.analysis.vcard_parser import parse_vcards
from elowen.core.analysis_manager import AnalysisManager
from elowen.core.audit_manager import AuditManager
from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.database.connection import get_connection
from elowen.reports.report_engine import ReportEngine


def _image_bytes(size=(32, 20), *, exif=False):
    image = Image.new("RGB", size, color=(45, 120, 75))
    output = io.BytesIO()
    if exif:
        metadata = Image.Exif()
        metadata[271] = "Synthetic maker"
        metadata[272] = "Synthetic model"
        metadata[274] = 1
        metadata[36867] = "2026:11:25 08:00:00"
        image.save(output, format="JPEG", exif=metadata)
    else:
        image.save(output, format="PNG")
    return output.getvalue()


def _wav_bytes():
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(8000)
        audio.writeframes(b"\x00\x00" * 8000)
    return output.getvalue()


def _video_mp4_bytes():
    output=io.BytesIO()
    with av.open(output,"w",format="mp4") as container:
        video=container.add_stream("libx264",rate=2); video.width=64; video.height=48; video.pix_fmt="yuv420p"
        audio=container.add_stream("aac",rate=48_000); audio.layout="mono"
        samples=np.zeros(48_000,dtype=np.float32); samples[::16]=0.2
        for index in range(2):
            image=np.full((48,64,3),index*70,dtype=np.uint8)
            frame=av.VideoFrame.from_ndarray(image,format="rgb24")
            for packet in video.encode(frame): container.mux(packet)
        for offset in range(0,len(samples),1024):
            chunk=samples[offset:offset+1024]
            if len(chunk)<1024: chunk=np.pad(chunk,(0,1024-len(chunk)))
            frame=av.AudioFrame.from_ndarray(chunk[None,:],format="fltp",layout="mono")
            frame.sample_rate=48_000
            for packet in audio.encode(frame): container.mux(packet)
        for stream in (video,audio):
            for packet in stream.encode(None): container.mux(packet)
    return output.getvalue()


def _bundle(tmp_path, filename="chat.zip", chat=None, extra=None):
    chat = chat or (
        "25/11/2026, 08:00 - Alice: Contact hello@example.test +12025550123 8.8.8.8 "
        "https://example.test 19.432600,-99.133200 IMG-001.jpg audio.wav\n"
        "25/11/2026, 08:01 - Bob: seed marker\n"
        "25/11/2026, 08:02 - Charlie: This message was deleted\n"
    )
    path = tmp_path / filename
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        def write_member(name, payload):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, payload)

        write_member("chat.txt", chat.encode("utf-8"))
        image = _image_bytes()
        write_member("IMG-001.jpg", image)
        write_member("IMG-001-copy.png", image)
        write_member("audio.wav", _wav_bytes())
        for name, data in (extra or {}).items():
            write_member(name, data)
    return path


def _analyzed_case(tmp_path, source=None, date_format="DMY"):
    db = tmp_path / "intel.db"
    evidence_dir = tmp_path / "preserved"
    copies_dir = tmp_path / "working-copies"
    cases = CaseManager(db)
    case_id = cases.create_case(case_number="INTEL-SYN-1", name="Synthetic intelligence",
        investigator="Tester", analysis_date="2026-11-26", description="Synthetic only")
    evidence = EvidenceManager(db, evidence_dir)
    source = source or _bundle(tmp_path)
    item = evidence.import_evidence(case_id, source, "Tester")
    copies = WorkCopyManager(db, evidence_dir, copies_dir)
    copy = copies.create_work_copy(item["id"], "Tester")
    analysis = AnalysisManager(db, evidence_dir, copies_dir).analyze(item["id"], copy["id"],
        actor="Tester", date_format=date_format, conversation_type="GROUP")
    engine = IntelligenceEngine(db, evidence_dir, copies_dir)
    return db, case_id, item, copy, analysis, engine


def test_detect_signatures_extension_mismatch_and_unknown_content():
    png = _image_bytes()
    assert detect_format(png) == "PNG"
    result = analyze_media(png, "photo.jpg", allow_external_tools=False)
    assert result["format_detected"] == "PNG"
    assert result["extension_declared"] == "JPEG"
    assert any("does not match" in item for item in result["warnings"])
    assert analyze_media(b"garbage", "unknown.mp4", allow_external_tools=False)["status"] == "UNKNOWN_FORMAT"


def test_image_metadata_exif_reading_and_preview_are_bounded():
    payload = _image_bytes((1200, 700), exif=True)
    result = analyze_media(payload, "photo.jpg", allow_external_tools=False)
    assert result["status"] == "READABLE"
    assert result["metadata"]["format"] == "JPEG"
    assert (result["metadata"]["width"], result["metadata"]["height"]) == (1200, 700)
    assert result["metadata"]["device_make"] == "Synthetic maker"
    assert result["metadata"]["device_model"] == "Synthetic model"
    assert result["metadata"]["orientation"] == "1"
    assert result["metadata"]["exif_capture_date"] == "2026:11:25 08:00:00"
    preview = create_safe_preview(payload)
    with Image.open(io.BytesIO(preview)) as image:
        assert max(image.size) <= 2048
    assert len(preview) <= 2 * 1024 * 1024


def test_damaged_image_and_preview_limit_fail_safely():
    damaged = analyze_media(b"\xff\xd8\xffnot-a-jpeg", "bad.jpg", allow_external_tools=False)
    assert damaged["status"] == "UNREADABLE"
    try:
        create_safe_preview(b"x" * (25 * 1024 * 1024 + 1))
    except ValueError as error:
        assert "size limit" in str(error)
    else:
        raise AssertionError("Oversize image preview was not rejected")


def test_wave_metadata_and_integrated_decoder_limitation():
    wav = analyze_media(_wav_bytes(), "voice.wav", allow_external_tools=False)
    assert wav["format_detected"] == "WAV"
    assert wav["metadata"]["duration_seconds"] == 1.0
    assert wav["metadata"]["sample_rate_hz"] == 8000
    assert wav["metadata"]["channels"] == 1
    video = analyze_media(b"\x00\x00\x00\x18ftypisom", "clip.mp4", allow_external_tools=False)
    assert video["status"] == "UNREADABLE"
    assert any("PyAV" in item for item in video["warnings"])
    assert "PyAV" in video["tools"]
    assert "FFprobe" not in video["tools"]


def test_text_artifacts_preserve_positions_and_identify_invalid_ip_as_text():
    message = {"id": "m1", "source_reference_id": "s1", "text_original":
        "mail a@b.example, bad 999.999.999.999 +12025550123 at 19.432600,-99.133200 https://x.example",
        "deleted_indicator": 0, "edited_indicator": 0}
    artifacts = extract_artifacts([message], ["mail"])
    by_type = {item["rule_id"]: item for item in artifacts if item["rule_id"] not in {"IPV4"}}
    assert by_type["EMAIL_TEXT"]["value_original"] == "a@b.example"
    assert by_type["PHONE_TEXT"]["validation_status"] == "FORMAT_PLAUSIBLE_NOT_VERIFIED"
    assert by_type["COORDINATE_TEXT"]["validation_status"] == "RANGE_VALID_POTENTIAL_COORDINATE"
    assert by_type["URL_TEXT"]["validation_status"] == "TEXT_ONLY_NOT_VISITED"
    assert by_type["KEYWORD_MATCH"]["start_offset"] == message["text_original"].index("mail")
    invalid_ip = next(item for item in artifacts if item["rule_id"] == "IPV4")
    assert invalid_ip["value_normalized"] is None
    assert invalid_ip["validation_status"] == "INVALID_ADDRESS_TEXT"


def test_phone_candidates_inside_filename_dates_and_hashes_are_suppressed():
    message = {"id":"m-context", "source_reference_id":"s-context", "text_original":
        "IMG-20261129-WA0047.jpg (archivo adjunto); real +1 (202) 555-0123; ref 12345678; "
        "date 2026-11-29; hash 0123456789abcdef0123456789abcdef",
        "deleted_indicator":0,"edited_indicator":0}
    artifacts = extract_artifacts([message])
    phones = [item for item in artifacts if item["rule_id"] == "PHONE_TEXT"]
    assert [item["value_original"] for item in phones] == ["+1 (202) 555-0123", "12345678"]


def test_keyword_offsets_map_casefold_expansions_back_to_original_text():
    message = {"id":"m-casefold", "source_reference_id":"s-casefold", "text_original":"prefix Straße suffix",
        "deleted_indicator":0,"edited_indicator":0}
    match = next(item for item in extract_artifacts([message],["STRASSE"])
                 if item["rule_id"] == "KEYWORD_MATCH")
    assert match["value_original"] == "Straße"
    assert message["text_original"][match["start_offset"]:match["end_offset"]] == "Straße"


def test_rules_are_explanatory_and_threshold_is_configurable():
    messages = [{"id": str(i), "text_original": "seed", "timestamp_local": "2026-11-25T08:00:00",
                 "timestamp_quality": "VALID", "participant_id": "p1", "deleted_indicator": int(i == 0),
                 "edited_indicator": 0} for i in range(3)]
    artifacts = extract_artifacts(messages, ["seed"])
    findings = detect_findings(messages, [], [], [], artifacts, min_messages_per_hour=3)
    assert {row["rule_id"] for row in findings} >= {"ACTIVITY_CONCENTRATION", "CONFIGURED_KEYWORD", "MESSAGE_DELETION_INDICATOR"}
    assert all("culpabilidad" in row["limitations"] for row in findings)
    no_concentration = detect_findings(messages, [], [], [], artifacts, min_messages_per_hour=4)
    assert "ACTIVITY_CONCENTRATION" not in {row["rule_id"] for row in no_concentration}


def test_multimedia_gps_and_exif_date_findings_keep_source_and_limitations():
    media = [{"status": "READABLE", "format_detected": "JPEG", "filename": "synthetic.jpg",
        "attachment_id": "att-1", "message_id": "msg-1", "evidence_id": "evidence-1",
        "source_reference_id": "source-1", "metadata": {
            "gps_coordinates": {"latitude": 19.4, "longitude": -99.1, "basis": "EXIF_GPS"},
            "exif_capture_date": "2026:11:24 07:00:00"}}]
    messages = [{"id": "msg-1", "timestamp_local": "2026-11-25T08:00:00"}]
    findings = detect_findings(messages, [], [], media, [])
    by_rule = {item["rule_id"]: item for item in findings}
    assert {"IMAGE_GPS_METADATA_PRESENT", "IMAGE_EXIF_MESSAGE_DATE_DIFFERENCE"} <= set(by_rule)
    for rule in ("IMAGE_GPS_METADATA_PRESENT", "IMAGE_EXIF_MESSAGE_DATE_DIFFERENCE"):
        finding = by_rule[rule]
        assert finding["evidence_ids"] == ["evidence-1"]
        assert finding["message_ids"] == ["msg-1"]
        assert finding["source_reference_ids"] == ["source-1"]
        assert "culpabilidad" in finding["limitations"]
    date_detail = by_rule["IMAGE_EXIF_MESSAGE_DATE_DIFFERENCE"]["detail"]
    assert date_detail["timezone_inferred"] is False
    assert date_detail["metadata_is_unverified"] is True


def test_rule_detects_mismatch_between_configured_local_time_and_utc():
    messages = [{"id": "m1", "text_original": "", "timestamp_local": "2026-11-25T08:00:00",
        "timestamp_utc": "2026-11-25T09:00:00+00:00", "timestamp_quality": "NORMALIZED_WITH_CONFIGURED_ZONE",
        "participant_id": "p1", "deleted_indicator": 0, "edited_indicator": 0}]
    findings = detect_findings(messages, [], [], [], [], timezone_name="Europe/Paris")
    assert "TIMESTAMP_NORMALIZATION_INCONSISTENT" in {item["rule_id"] for item in findings}


def test_case_scoped_exact_artifact_correlation():
    current = [{"artifact_type": "EMAIL_TEXT", "value_normalized": "a@example.test", "evidence_id": "e2", "message_id": "m2"}]
    existing = [{"id": "artifact1", "artifact_type": "EMAIL_TEXT", "value_normalized": "a@example.test", "evidence_id": "e1"}]
    result = correlate_with_existing(current, existing)
    assert result[0]["evidence_ids"] == ["e1", "e2"]
    assert correlate_with_existing(current, []) == []


def test_bipartite_group_network_and_temporal_statistics():
    participants = [{"id": "p1", "name": "Alice"}, {"id": "p2", "name": "Bob"}]
    conversations = [{"id": "c1", "title": "Group", "conversation_type": "GROUP"}]
    messages = [{"id": "m1", "participant_id": "p1", "conversation_id": "c1", "direction": "SENT",
                 "timestamp_local": "2026-11-25T08:00:00", "timestamp_utc": None, "timestamp_quality": "VALID", "message_type": "TEXT"},
                {"id": "m2", "participant_id": "p2", "conversation_id": "c1", "direction": "RECEIVED",
                 "timestamp_local": None, "timestamp_utc": None, "timestamp_quality": "AMBIGUOUS", "message_type": "TEXT"}]
    network = build_communication_network(participants, conversations, messages)
    assert network["model"] == "BIPARTITE_PARTICIPANT_CONVERSATION"
    assert len(network["edges"]) == 2
    assert all(edge["conversation_id"] == "c1" for edge in network["edges"])
    assert network["explanation"].find("does not assert a direct exchange") >= 0
    timeline = summarize_timeline(messages)
    assert timeline["local_hour"] == {"08": 1}
    assert timeline["excluded_or_ambiguous_timestamp_count"] == 1
    assert timeline["utc_day"] == {}


def test_vcard_parser_supports_v3_v4_unfolding_and_provenance():
    data = ("BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ana Synthetic\r\nTEL;TYPE=CELL:+12025550123\r\n"
            "EMAIL:ana@example.test\r\nUID:urn:synthetic:1\r\nEND:VCARD\r\n"
            "BEGIN:VCARD\nVERSION:4.0\nFN:Bob\nNOTE:folded\n text\nEND:VCARD\n").encode()
    cards = parse_vcards(data)
    assert cards[0]["name_declared"] == "Ana Synthetic"
    assert cards[0]["phones"] == ["+12025550123"]
    assert cards[0]["emails"] == ["ana@example.test"]
    assert cards[0]["identifiers"][0]["kind"] == "UID"
    assert cards[1]["start"] == 8
    assert cards[1]["end"] == 12


def test_intelligence_end_to_end_idempotence_network_findings_and_review(tmp_path):
    db, case_id, evidence, copy, analysis, engine = _analyzed_case(tmp_path)
    progress = []
    result = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]},
                        progress=lambda percent, label: progress.append(percent))
    assert result["status"] == "COMPLETED" and result["cached"] is False
    assert result["artifact_count"] >= 7
    assert result["multimedia_count"] == 3
    assert result["network"]["model"] == "BIPARTITE_PARTICIPANT_CONVERSATION"
    assert len(result["network"]["edges"]) == 3
    assert result["timeline"]["message_count"] == 3
    assert progress == [5, 15, 35, 55, 80, 100]
    again = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})
    assert again["cached"] is True and again["result_sha256"] == result["result_sha256"]
    repeated_analysis = AnalysisManager(db, tmp_path / "preserved", tmp_path / "working-copies").analyze(
        evidence["id"], copy["id"], actor="Tester", date_format="DMY", conversation_type="GROUP")
    repeated_intelligence = engine.run(repeated_analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})
    assert (result["artifact_count"], result["candidate_count"], result["multimedia_count"]) == (repeated_intelligence["artifact_count"], repeated_intelligence["candidate_count"], repeated_intelligence["multimedia_count"])
    assert [(item["kind"], item["label"], item["degree"]) for item in result["network"]["nodes"]] == [(item["kind"], item["label"], item["degree"]) for item in repeated_intelligence["network"]["nodes"]]
    assert result["timeline"]["weekday_hour_heatmap"] == repeated_intelligence["timeline"]["weekday_hour_heatmap"]
    assert repeated_intelligence["result_sha256"] == result["result_sha256"]
    findings = FindingsManager(db).list_findings(case_id)
    assert {item["rule_id"] for item in findings} >= {"MEDIA_EXTENSION_MISMATCH", "DUPLICATE_SHA256", "MESSAGE_DELETION_INDICATOR", "CONFIGURED_KEYWORD"}
    reviewed = FindingsManager(db).update_review(findings[0]["id"], actor="Reviewer", status="CONFIRMED", observations="Synthetic observation checked")
    assert reviewed["review_status"] == "CONFIRMED"
    assert reviewed["observations"] == "Synthetic observation checked"
    detail = FindingsManager(db).get_finding(findings[0]["id"])
    assert len(detail["revisions"]) >= 2
    manual_id = FindingsManager(db).create_manual(case_id=case_id, evidence_id=evidence["id"],
        analysis_id=analysis["analysis_id"], intelligence_run_id=result["intelligence_run_id"], actor="Tester",
        title="Synthetic manual observation", description="Observed a parser limitation.",
        methodology="Reviewed synthetic source reference.", limitations="No identity or intent conclusion.")
    assert FindingsManager(db).get_finding(manual_id)["origin"] == "MANUAL"
    export_path = tmp_path / "findings.json"
    exported = FindingsManager(db).export_json(export_path, case_id=case_id, actor="Tester")
    assert exported["finding_count"] == len(FindingsManager(db).list_findings(case_id))
    assert json.loads(export_path.read_text(encoding="utf-8"))["format"] == "elowen-findings-v1"
    assert AuditManager(db).verify_chain()["valid"] is True
    with get_connection(db) as connection:
        row = connection.execute("SELECT result_sha256,status,result_hash_version FROM intelligence_runs WHERE id=?",
            (result["intelligence_run_id"],)).fetchone()
        assert row["status"] == "COMPLETED" and row["result_sha256"] == result["result_sha256"]
        assert row["result_hash_version"] == result["result_hash_version"]
        linked = connection.execute("""SELECT COUNT(*) FROM intelligence_artifacts
            WHERE intelligence_run_id=? AND message_id IS NOT NULL AND source_reference_id IS NOT NULL""",
            (result["intelligence_run_id"],)).fetchone()[0]
        assert linked > 0
        event = connection.execute("SELECT event_type,details_json FROM audit_events WHERE event_type='INTELLIGENCE_COMPLETED'").fetchone()
        assert event["event_type"] == "INTELLIGENCE_COMPLETED"
        assert json.loads(event["details_json"])["result_hash_version"] == result["result_hash_version"]


def test_relevant_configuration_change_produces_new_versioned_result(tmp_path):
    db, _, _, _, analysis, engine = _analyzed_case(tmp_path)
    first = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})
    changed = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["different"]})

    assert first["result_hash_version"] == changed["result_hash_version"] == "EIE_CANONICAL_JSON_SHA256_V2"
    assert first["result_sha256"] != changed["result_sha256"]
    assert first["candidate_count"] != changed["candidate_count"]
    assert AuditManager(db).verify_chain()["valid"] is True


def test_legacy_result_hash_is_preserved_but_not_reused_as_v2(tmp_path):
    db, _, _, _, analysis, engine = _analyzed_case(tmp_path)
    legacy = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})
    old_hash = legacy["result_sha256"]
    with get_connection(db) as connection:
        connection.execute("""UPDATE intelligence_runs
            SET result_hash_version='EIE_CANONICAL_JSON_SHA256_V1_LEGACY',engine_version='1.0.0'
            WHERE id=?""", (legacy["intelligence_run_id"],))
        connection.commit()

    refreshed = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})

    assert refreshed["cached"] is False
    assert refreshed["intelligence_run_id"] != legacy["intelligence_run_id"]
    assert refreshed["result_hash_version"] == "EIE_CANONICAL_JSON_SHA256_V2"
    with get_connection(db) as connection:
        rows = connection.execute("""SELECT id,result_sha256,result_hash_version FROM intelligence_runs
            ORDER BY started_at_utc,id""").fetchall()
    assert rows[0]["result_sha256"] == old_hash
    assert rows[0]["result_hash_version"] == "EIE_CANONICAL_JSON_SHA256_V1_LEGACY"
    assert rows[1]["result_hash_version"] == "EIE_CANONICAL_JSON_SHA256_V2"
    assert AuditManager(db).verify_chain()["valid"] is True


def test_non_finite_numeric_values_are_rejected_from_canonical_hash_input():
    with pytest.raises(ValueError):
        intelligence_engine_module._canonical({"synthetic_metric": float("nan")})


def test_repeated_analysis_hash_payloads_are_structurally_equal(tmp_path, monkeypatch):
    db, _, evidence, copy, analysis, engine = _analyzed_case(tmp_path)
    payloads = []
    inputs = []
    canonicalizer = intelligence_engine_module._hashable_summary

    def capture_payload(*args, **kwargs):
        payload = canonicalizer(*args, **kwargs)
        payloads.append(payload)
        inputs.append((deepcopy(args), deepcopy(kwargs)))
        return payload

    monkeypatch.setattr(intelligence_engine_module, "_hashable_summary", capture_payload)
    first = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})
    repeated_analysis = AnalysisManager(db, tmp_path / "preserved", tmp_path / "working-copies").analyze(
        evidence["id"], copy["id"], actor="Tester", date_format="DMY", conversation_type="GROUP")
    second = engine.run(repeated_analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})

    assert payloads[0] == payloads[1], _first_structural_difference(payloads[0], payloads[1])
    assert first["result_sha256"] == second["result_sha256"]
    assert first["analysis_id"] != second["analysis_id"]
    assert first["intelligence_run_id"] != second["intelligence_run_id"]
    assert set(inputs[0][0][8]).isdisjoint(inputs[1][0][8])
    assert first["result_hash_version"] == second["result_hash_version"] == "EIE_CANONICAL_JSON_SHA256_V2"
    with get_connection(db) as connection:
        rows = connection.execute("""SELECT id,started_at_utc,result_sha256,result_hash_version
            FROM intelligence_runs ORDER BY started_at_utc,id""").fetchall()
    assert rows[0]["id"] != rows[1]["id"]
    assert rows[0]["started_at_utc"] != rows[1]["started_at_utc"]
    assert {row["result_sha256"] for row in rows} == {first["result_sha256"]}
    assert {row["result_hash_version"] for row in rows} == {"EIE_CANONICAL_JSON_SHA256_V2"}

    reordered = list(inputs[0][0])
    summary = deepcopy(reordered[0])
    summary["analysis_id"] = "different-run-analysis-id"
    summary["intelligence_run_id"] = "different-intelligence-run-id"
    summary["network"]["nodes"].reverse()
    summary["network"]["edges"].reverse()
    summary["network"]["participant_metrics"].reverse()
    summary["network"]["conversation_metrics"].reverse()
    summary["timeline"]["key_events"].reverse()
    summary["timeline"]["by_participant"] = dict(reversed(list(summary["timeline"]["by_participant"].items())))
    reordered[0] = summary
    reordered[1] = list(reversed(reordered[1]))
    for candidate in reordered[1]:
        candidate["message_ids"].reverse()
        candidate["evidence_ids"].reverse()
        entries = candidate.get("detail", {}).get("entries")
        if isinstance(entries, list):
            entries.reverse()
    reordered[2] = list(reversed(reordered[2]))
    reordered[3] = list(reversed(reordered[3]))
    reordered[4] = dict(reversed(list(reordered[4].items())))
    reordered[6] = dict(reversed(list(reordered[6].items())))
    reordered[7] = dict(reversed(list(reordered[7].items())))
    reordered[8] = dict(reversed(list(reordered[8].items())))
    reordered_payload = canonicalizer(*reordered, **inputs[0][1])
    assert reordered_payload == payloads[0], _first_structural_difference(payloads[0], reordered_payload)

    changed = deepcopy(payloads[0])
    first_artifact = list(changed["artifacts"][0])
    first_artifact[3] = str(first_artifact[3]) + " substantive synthetic alteration"
    changed["artifacts"][0] = tuple(first_artifact)
    assert intelligence_engine_module._result_sha256(changed) != first["result_sha256"]
    print(f"EIE_CROSS_PROCESS_HASH={first['result_sha256']}")


def test_report_bundle_contains_ten_sections_and_verifies_all_hash_scopes(tmp_path):
    db, case_id, evidence, copy, analysis, engine = _analyzed_case(tmp_path)
    result = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})
    reports = ReportEngine(db, tmp_path / "preserved", tmp_path / "working-copies")
    generated = reports.generate(case_id=case_id, evidence_id=evidence["id"],
        analysis_id=analysis["analysis_id"], intelligence_run_id=result["intelligence_run_id"],
        output_parent=tmp_path / "exports", actor="Synthetic examiner", conclusion="Synthetic conclusion.")
    bundle = generated["output_directory"]
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    annex = json.loads((bundle / "annexes.json").read_text(encoding="utf-8"))
    html_report = (bundle / "report.html").read_text(encoding="utf-8")
    methodology_text = json.loads((Path(__file__).parents[1] / "assets/languages/report_es.json").read_text(encoding="utf-8"))["methodology_narrative"]
    assert html_report.count(methodology_text) == 1
    assert "Procedimiento realizado" in html_report
    assert (bundle / "report.pdf").is_file()
    assert annex["selected_eie_scope"]["summary"]["multimedia_derived_artifact_count"] >= 1
    assert annex["multimedia_derived_artifacts"]
    assert any("histogram_luminance_256" in item["metadata"] for item in annex["eie_multimedia_results"])
    assert "PERCEPTUAL_IMAGE_MATCH_CANDIDATE" in annex["multimedia_extension_points"]["multimedia_findings"]
    assert any("multimedia_" in filename for filename in manifest["files"])
    with get_connection(db) as connection:
        derived = connection.execute("""SELECT da.artifact_type,da.payload_sha256,da.media_sha256,
            a.sha256,da.payload FROM multimedia_derived_artifacts da JOIN attachments a ON a.id=da.attachment_id
            WHERE da.intelligence_run_id=?""", (result["intelligence_run_id"],)).fetchall()
    assert derived
    assert all(row["media_sha256"] == row["sha256"] and
        __import__("hashlib").sha256(row["payload"]).hexdigest() == row["payload_sha256"] for row in derived)
    pdf = QPdfDocument()
    pdf.load(str(bundle / "report.pdf"))
    pdf_text = "\n".join(pdf.getAllText(page).text() for page in range(pdf.pageCount()))
    assert re.search(r"P[aá]gina\s+2\s+de\s+\d+", pdf_text)
    assert "EIE EIE" not in pdf_text
    assert re.search(r"P[aá]gina\s+\d+\s+de\s+"+str(pdf.pageCount()), pdf_text)
    assert re.search(r"P[aá]gina\s+\d+\s+de\s+\d+", pdf.getAllText(0).text()) is None
    pdf_reader = PdfReader(str(bundle / "report.pdf"))
    outline = pdf_reader.outline
    assert len(outline) == 10
    page_indices = {page.indirect_reference: index for index, page in enumerate(pdf_reader.pages)}
    outline_pages = set()
    for section_index, entry in enumerate(outline, 1):
        target_page = pdf_reader.get_destination_page_number(entry)
        assert target_page is not None and target_page > 0
        assert f"{section_index:02d}." in (pdf_reader.pages[target_page].extract_text() or "")
        outline_pages.add(target_page)
    toc_link_pages = []
    for page in pdf_reader.pages:
        for reference in page.get("/Annots", ()):
            annotation = reference.get_object()
            if annotation.get("/Subtype") != "/Link":
                continue
            destination = annotation.get("/Dest")
            if destination is None and annotation.get("/A"):
                action = annotation["/A"]
                if action.get("/S") == "/GoTo":
                    destination = action.get("/D")
            if isinstance(destination, str):
                destination = pdf_reader.named_destinations.get(destination.lstrip("/"))
                target_reference = destination.page if destination is not None else None
            elif destination is not None:
                target_reference = destination[0]
            else:
                continue
            assert target_reference in page_indices
            target_page = page_indices[target_reference]
            assert target_page > 0
            assert any(f"{number:02d}." in (pdf_reader.pages[target_page].extract_text() or "")
                for number in range(1, 11))
            toc_link_pages.append(target_page)
    assert len(toc_link_pages) == 20
    assert set(toc_link_pages) == outline_pages
    assert annex.get("export_derivatives")
    assert "Resumen calculado automáticamente" in html_report
    assert "<script" not in html_report and "https://fonts.googleapis.com" not in html_report
    assert set(manifest["files"]) >= {"report.html", "report.pdf", "annexes.json"}
    assert manifest["analytical_result"]["sha256"] == result["result_sha256"]
    assert manifest["analytical_result"]["algorithm"] == "EIE_CANONICAL_JSON_SHA256_V2"
    assert annex["analytical_result"]["sha256"] == result["result_sha256"]
    assert len([section for section in ("Información general del caso", "Información de la evidencia",
        "Validación de integridad", "Metodología", "Herramientas empleadas", "Resultados",
        "Hallazgos relevantes", "Evidencia gráfica", "Conclusiones técnicas", "Anexos")
        if section in html_report]) == 10
    assert len([section for section in ("Información general del caso", "Información de la evidencia",
        "Validación de integridad", "Metodología", "Herramientas empleadas", "Resultados",
        "Hallazgos relevantes", "Evidencia gráfica", "Conclusiones técnicas", "Anexos")
        if section in pdf_text]) == 10
    verification = reports.verify_bundle(bundle)
    assert verification["valid"] is True
    assert verification["analytical_result_sha256"] == result["result_sha256"]
    assert verification["audit_event_hash"] == generated["audit_event_hash"]
    english = reports.generate(case_id=case_id, evidence_id=evidence["id"],
        analysis_id=analysis["analysis_id"], intelligence_run_id=result["intelligence_run_id"],
        output_parent=tmp_path / "exports-en", actor="Synthetic examiner",
        conclusion="Synthetic English interpretation: café.", language="en")
    english_bundle = english["output_directory"]
    english_html = (english_bundle / "report.html").read_text(encoding="utf-8")
    assert "Contents" in english_html and "01. General case information" in english_html
    assert "Automatically calculated summary" in english_html
    assert "Synthetic English interpretation: café." in english_html
    english_pdf = QPdfDocument(); english_pdf.load(str(english_bundle / "report.pdf"))
    english_pdf_text = "\n".join(english_pdf.getAllText(page).text() for page in range(english_pdf.pageCount()))
    assert "Automatically calculated summary" in english_pdf_text
    assert "Synthetic English interpretation: café." in english_pdf_text
    assert re.search(r"Page\s+2\s+of\s+\d+", english_pdf_text)
    assert "EIE EIE" not in english_pdf_text
    assert f"Page 2 of {english_pdf.pageCount()}" in english_pdf_text
    english_annex = json.loads((english_bundle / "annexes.json").read_text(encoding="utf-8"))
    assert english_annex["report_presentation"]["manual_interpretation"] == "Synthetic English interpretation: café."
    assert reports.verify_bundle(english_bundle)["valid"] is True


def test_report_html_is_localized_responsive_numbered_and_escapes_synthetic_content():
    sections = [{"title": f"Section {index+1}", "rows": [["field", "value"]]} for index in range(10)]
    sections[0]["rows"] = [["Unicode", "á ñ 😀 שלום"], ["Untrusted", "<script>alert('synthetic')</script>"],
        ["Long hash", "a" * 160], ["Nested details", {"metadata": {"declared": "synthetic"}}]]
    sections[5] = {"title": "Results", "rows": [], "totals": [["Messages", 0]],
        "scope_rows": [["Period", "Not selected"]], "tables": {"Empty table": [["Name"]],
        "Synthetic records": [["Participant", "Group", "Attachment"], ["Alice", "Research group", "sample.pdf"]]},
        "document_cards": [{"attachment_name": "synthetic.pdf", "rows": [
            ["Declared metadata", {"title": "Synthetic"}], ["Warnings", ["Synthetic warning"]]]}],
        "selected_messages": [["Message ID", "Text"]]}
    sections[6] = {"title": "Findings", "findings": []}
    sections[7] = {"title": "Figures", "figures": [{"path": Path("assets/synthetic.png"),
        "title": "Synthetic chart", "description": "Offline fixture only"}]}
    sections[8] = {"title": "Conclusion", "rows": [["Automatic", "Synthetic count"],
        ["Manual", "Investigator note"]], "manual_interpretation": "Investigator note"}
    sections[9] = {"title": "Annexes", "rows": [["Audit", "synthetic"]], "annex_files": ["annexes.json"]}
    # Direct renderer fixtures supply a fixed UTC value; production timestamps
    # remain supplied by ReportEngine.generate and are never synthesized here.
    payload = {"language": "es", "record": {"case_number": "SYN-1", "evidence_id": "E-1"},
        "run": {"result_sha256": "a" * 64}, "generated_at": "2026-12-10T12:00:00+00:00",
        "slogan": "Synthetic only", "sections": sections, "legacy": False}
    renderer = object.__new__(ReportEngine)
    for language, expected in (("es", "Índice"), ("en", "Contents")):
        payload["language"] = language
        html_report = renderer._render_html(payload)
        assert f"<html lang='{language}'>" in html_report
        assert "2026-12-10T12:00:00+00:00" in html_report
        assert expected in html_report
        assert "01. Section 1" in html_report and "10. Annexes" in html_report
        assert "href='#section-9'" in html_report and "<details>" in html_report
        assert "@media(max-width:700px)" in html_report and "@page{size:A4" in html_report
        assert "overflow-x:auto" in html_report and "class='document-card'" in html_report
        assert "synthetic.pdf" in html_report and "Synthetic warning" in html_report
        assert "&lt;script&gt;" in html_report and "<script>alert" not in html_report
        assert "<table class='detail-table'>" not in html_report
        assert "No results recorded" in html_report if language == "en" else "No hay resultados registrados" in html_report
        assert "https://" not in html_report


def test_spanish_unicode_in_selected_original_messages_survives_html_and_pdf(tmp_path):
    original_one = "Tamaño y análisis: asociación, ñ, ¿integridad?"
    original_two = "Metadatos y cronología: revisión técnica, pingüino."
    rtl_and_emoji = "RTL sintético: \u0628\u064a\u0627\u0646\u0627\u062a; 🙂"
    chat = (f"25/11/2026, 08:00 - Alice: {original_one}\n"
            f"25/11/2026, 08:01 - Bob: {original_two}\n"
            f"25/11/2026, 08:02 - Alice: {rtl_and_emoji}\n")
    source = _bundle(tmp_path, chat=chat)
    db, case_id, evidence, copy, analysis, engine = _analyzed_case(tmp_path, source=source)
    result = engine.run(analysis["analysis_id"], actor="Tester")
    with get_connection(db) as connection:
        ids = [row[0] for row in connection.execute(
            "SELECT id FROM messages WHERE analysis_id=? ORDER BY line_start", (analysis["analysis_id"],))]
    reports = ReportEngine(db, tmp_path / "preserved", tmp_path / "working-copies")
    generated = reports.generate(case_id=case_id, evidence_id=evidence["id"],
        analysis_id=analysis["analysis_id"], intelligence_run_id=result["intelligence_run_id"],
        output_parent=tmp_path / "unicode-exports", actor="Synthetic examiner",
        selected_message_ids=ids)
    bundle = generated["output_directory"]
    html_report = (bundle / "report.html").read_text(encoding="utf-8")
    pdf = QPdfDocument(); pdf.load(str(bundle / "report.pdf"))
    pdf_text = "\n".join(pdf.getAllText(page).text() for page in range(pdf.pageCount()))
    normalized_pdf = re.sub(r"\s+", " ", pdf_text)
    for original in (original_one, original_two):
        assert original in html_report
        assert original in normalized_pdf, (
            f"Missing original Unicode text {original.encode('unicode_escape')!r}; "
            f"PDF text contains its prefix: {original[:12] in pdf_text}; "
            f"PDF length: {len(pdf_text)}"
        )
    annex = json.loads((bundle / "annexes.json").read_text(encoding="utf-8"))
    assert any(message["text_original"] == rtl_and_emoji for message in annex["selected_messages"])
    assert rtl_and_emoji in html_report
    from reportlab.pdfbase import pdfmetrics
    supported = ord("🙂") in pdfmetrics.getFont("ElowenSans").face.charToGlyph
    if supported:
        assert "🙂" in normalized_pdf
    else:
        assert "U+1F642 glifo no disponible" in normalized_pdf
    assert "\u0628" in pdf_text
    assert reports.verify_bundle(bundle)["valid"] is True


def test_report_can_include_only_selected_multimedia_derivatives(tmp_path):
    db, case_id, evidence, copy, analysis, engine = _analyzed_case(tmp_path)
    result = engine.run(analysis["analysis_id"], actor="Tester")
    reports = ReportEngine(db, tmp_path / "preserved", tmp_path / "working-copies")
    artifacts = reports.list_multimedia_artifacts(analysis["analysis_id"], result["intelligence_run_id"])
    assert len(artifacts) >= 2
    chosen = [artifacts[0]["id"]]
    generated = reports.generate(case_id=case_id, evidence_id=evidence["id"], analysis_id=analysis["analysis_id"],
        intelligence_run_id=result["intelligence_run_id"], output_parent=tmp_path / "selected-derivative-report",
        actor="Synthetic examiner", selected_multimedia_artifact_ids=chosen)
    annex = json.loads((generated["output_directory"] / "annexes.json").read_text(encoding="utf-8"))
    selection = annex["multimedia_artifact_selection"]
    assert selection["total"] == len(artifacts) and selection["included"] == 1
    assert selection["selected_ids"] == chosen
    assert [row["id"] for row in annex["multimedia_derived_artifacts"]] == chosen
    assert reports.verify_bundle(generated["output_directory"])["valid"] is True


def test_report_verifier_detects_export_tampering(tmp_path):
    db, case_id, evidence, copy, analysis, engine = _analyzed_case(tmp_path)
    result = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})
    reports = ReportEngine(db, tmp_path / "preserved", tmp_path / "working-copies")
    generated = reports.generate(case_id=case_id, evidence_id=evidence["id"], analysis_id=analysis["analysis_id"],
        intelligence_run_id=result["intelligence_run_id"], output_parent=tmp_path / "exports", actor="Synthetic examiner")
    report = generated["output_directory"] / "report.html"
    report.write_text(report.read_text(encoding="utf-8") + "tampered", encoding="utf-8")
    verification = reports.verify_bundle(generated["output_directory"])
    assert verification["valid"] is False
    assert verification["reason"] == "FILE_HASH_MISMATCH"


def test_report_analytical_content_digest_is_stable_and_export_hashes_are_separate(tmp_path):
    db, case_id, evidence, copy, analysis, engine = _analyzed_case(tmp_path)
    result = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})
    reports = ReportEngine(db, tmp_path / "preserved", tmp_path / "working-copies")
    kwargs = dict(case_id=case_id, evidence_id=evidence["id"], analysis_id=analysis["analysis_id"],
        intelligence_run_id=result["intelligence_run_id"], output_parent=tmp_path / "exports", actor="Synthetic examiner")
    first = reports.generate(**kwargs); second = reports.generate(**kwargs)
    first_manifest = json.loads((first["output_directory"] / "manifest.json").read_text(encoding="utf-8"))
    second_manifest = json.loads((second["output_directory"] / "manifest.json").read_text(encoding="utf-8"))
    assert first_manifest["analytical_result"]["reference_sha256"] == second_manifest["analytical_result"]["reference_sha256"]
    assert first_manifest["analytical_result"]["sha256"] == second_manifest["analytical_result"]["sha256"]
    assert first_manifest["files"]["report.pdf"]["sha256"] != second_manifest["files"]["report.pdf"]["sha256"]
    assert first_manifest["files"]["report.html"]["sha256"] != second_manifest["files"]["report.html"]["sha256"]


def test_report_marks_historical_v1_hash_without_claiming_v2_verification(tmp_path):
    db, case_id, evidence, copy, analysis, engine = _analyzed_case(tmp_path)
    result = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})
    with get_connection(db) as connection, connection:
        connection.execute("UPDATE intelligence_runs SET result_hash_version=? WHERE id=?",
            ("EIE_CANONICAL_JSON_SHA256_V1_LEGACY", result["intelligence_run_id"]))
    reports = ReportEngine(db, tmp_path / "preserved", tmp_path / "working-copies")
    generated = reports.generate(case_id=case_id, evidence_id=evidence["id"], analysis_id=analysis["analysis_id"],
        intelligence_run_id=result["intelligence_run_id"], output_parent=tmp_path / "exports", actor="Synthetic examiner")
    html_report = (generated["output_directory"] / "report.html").read_text(encoding="utf-8")
    assert "V1 histórico" in html_report
    assert "no se recalcula" in html_report.lower()
    assert "EIE_CANONICAL_JSON_SHA256_V1_LEGACY" in html_report
    assert reports.verify_bundle(generated["output_directory"])["valid"] is True


def test_report_distinguishes_complete_analysis_and_partial_eie_scope_with_provenance(tmp_path):
    second_chat = (
        "25/11/2026, 09:00 - Dana: second conversation marker\n"
        "25/11/2026, 09:01 - Erin: received reply\n"
    )
    source = _bundle(tmp_path, extra={"chat-two.txt": second_chat.encode("utf-8")})
    db, case_id, evidence, copy, analysis, engine = _analyzed_case(tmp_path, source=source)
    with get_connection(db) as connection:
        conversations = [dict(row) for row in connection.execute(
            "SELECT id,title,source_name FROM conversations WHERE analysis_id=? ORDER BY source_name", (analysis["analysis_id"],))]
    assert len(conversations) == 2
    media_conversation = next(item for item in conversations if item["source_name"] == "chat.txt")

    all_run = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})
    reports = ReportEngine(db, tmp_path / "preserved", tmp_path / "working-copies")
    all_bundle = reports.generate(case_id=case_id, evidence_id=evidence["id"], analysis_id=analysis["analysis_id"],
        intelligence_run_id=all_run["intelligence_run_id"], output_parent=tmp_path / "all-exports", actor="Synthetic examiner")
    all_annex = json.loads((all_bundle["output_directory"] / "annexes.json").read_text(encoding="utf-8"))
    assert len(all_annex["complete_analysis_tables"]["conversations"]) == 2
    assert all_annex["selected_eie_scope"]["scope"]["is_partial"] is False
    assert all_annex["selected_eie_scope"]["tables"]["message_count"] == sum(
        row["message_count"] for row in all_annex["complete_analysis_tables"]["conversations"])

    partial_run = engine.run(analysis["analysis_id"], actor="Tester",
        configuration={"keywords": ["seed"], "conversation_id": media_conversation["id"]})
    message_options = reports.list_messages(analysis["analysis_id"], partial_run["intelligence_run_id"])
    assert message_options
    with get_connection(db) as connection:
        selected_message = dict(connection.execute("SELECT id,text_original FROM messages WHERE id=?", (message_options[0]["id"],)).fetchone())
    partial_bundle = reports.generate(case_id=case_id, evidence_id=evidence["id"], analysis_id=analysis["analysis_id"],
        intelligence_run_id=partial_run["intelligence_run_id"], output_parent=tmp_path / "partial-exports",
        actor="Synthetic examiner", selected_message_ids=[selected_message["id"]])
    partial_annex = json.loads((partial_bundle["output_directory"] / "annexes.json").read_text(encoding="utf-8"))
    scope = partial_annex["selected_eie_scope"]["scope"]
    assert scope["is_partial"] is True
    assert partial_annex["selected_eie_scope"]["tables"]["message_count"] < sum(
        row["message_count"] for row in partial_annex["complete_analysis_tables"]["conversations"])
    assert len(partial_annex["selected_eie_scope"]["tables"]["conversations"]) == 1
    assert len(partial_annex["complete_analysis_tables"]["attachments"]) == 3
    assert len(partial_annex["selected_eie_scope"]["tables"]["attachments"]) == 2
    assert len({row["reference_id"] for row in
        partial_annex["selected_eie_scope"]["tables"]["attachment_references"]}) == 2
    assert partial_annex["selected_messages"][0]["id"] == selected_message["id"]
    assert partial_annex["selected_messages"][0]["text_original"] == selected_message["text_original"]
    message = partial_annex["selected_messages"][0]
    assert message["source_sha256"] and message["source_name_ref"] and message["line_start"]


def test_report_translation_catalogs_are_complete_and_bilingual_outputs_match(tmp_path):
    catalogs = [json.loads((Path(__file__).parents[1] / "assets/languages" / f"report_{language}.json").read_text(encoding="utf-8"))
        for language in ("es", "en")]
    assert set(catalogs[0]) == set(catalogs[1])
    required = {"section_0", "section_1", "section_2", "section_3", "section_4", "section_5",
        "section_6", "section_7", "section_8", "section_9", "figure_network_messages", "figure_timeline",
        "methodology_narrative", "scope_partial", "selected_messages"}
    assert required <= set(catalogs[0])

    db, case_id, evidence, copy, analysis, engine = _analyzed_case(tmp_path)
    result = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})
    reports = ReportEngine(db, tmp_path / "preserved", tmp_path / "working-copies")
    generated = reports.generate(case_id=case_id, evidence_id=evidence["id"], analysis_id=analysis["analysis_id"],
        intelligence_run_id=result["intelligence_run_id"], output_parent=tmp_path / "english-export", actor="Synthetic examiner", language="en")
    bundle = generated["output_directory"]
    html_report = (bundle / "report.html").read_text(encoding="utf-8")
    assert "<html lang='en'>" in html_report
    assert "General case information" in html_report and "Results" in html_report
    assert catalogs[1]["observed"] in html_report
    assert catalogs[1]["sender_label_basis"] in html_report
    assert "Observed (OBSERVED)" not in html_report
    assert "WHATSAPP_EXPORT_SENDER_LABEL" not in html_report
    assert "Network" not in html_report and "Timeline" not in html_report
    assert catalogs[1]["conclusion_description"] in html_report
    assert catalogs[1]["limitation_automated_observations"] in html_report
    assert catalogs[1]["limitation_group_edges"] in html_report
    assert catalogs[1]["limitation_local_timestamps"] in html_report
    pdf = QPdfDocument(); pdf.load(str(bundle / "report.pdf"))
    pdf_text = "\n".join(pdf.getAllText(page).text() for page in range(pdf.pageCount()))
    normalized_pdf_text = " ".join(pdf_text.split())
    assert "General case information" in normalized_pdf_text and "Results" in normalized_pdf_text
    assert catalogs[1]["conclusion_description"] in normalized_pdf_text
    assert catalogs[1]["limitation_automated_observations"] in normalized_pdf_text
    assert catalogs[1]["limitation_group_edges"] in normalized_pdf_text
    assert catalogs[1]["limitation_local_timestamps"] in normalized_pdf_text
    assert reports.verify_bundle(bundle)["valid"] is True

    spanish = reports.generate(case_id=case_id, evidence_id=evidence["id"], analysis_id=analysis["analysis_id"],
        intelligence_run_id=result["intelligence_run_id"], output_parent=tmp_path / "spanish-export",
        actor="Synthetic examiner", language="es")
    spanish_bundle = spanish["output_directory"]
    spanish_html = (spanish_bundle / "report.html").read_text(encoding="utf-8")
    assert "<html lang='es'>" in spanish_html
    assert catalogs[0]["conclusion_description"] in spanish_html
    assert catalogs[0]["limitation_automated_observations"] in spanish_html
    assert catalogs[0]["limitation_group_edges"] in spanish_html
    assert catalogs[0]["limitation_local_timestamps"] in spanish_html
    assert "Automated results are candidate observations" not in spanish_html
    spanish_pdf = QPdfDocument(); spanish_pdf.load(str(spanish_bundle / "report.pdf"))
    spanish_pdf_text = "\n".join(spanish_pdf.getAllText(page).text() for page in range(spanish_pdf.pageCount()))
    normalized_spanish_pdf_text = " ".join(spanish_pdf_text.split())
    assert catalogs[0]["conclusion_description"] in normalized_spanish_pdf_text
    assert catalogs[0]["limitation_automated_observations"] in normalized_spanish_pdf_text
    assert catalogs[0]["limitation_group_edges"] in normalized_spanish_pdf_text
    assert catalogs[0]["limitation_local_timestamps"] in normalized_spanish_pdf_text
    assert "Automated results are candidate observations" not in normalized_spanish_pdf_text
    spanish_annex = json.loads((spanish_bundle / "annexes.json").read_text(encoding="utf-8"))
    with get_connection(db) as connection:
        persisted_run = connection.execute(
            "SELECT summary_json FROM intelligence_runs WHERE id=? AND analysis_id=? AND status='COMPLETED'",
            (result["intelligence_run_id"], analysis["analysis_id"]),
        ).fetchone()
    assert persisted_run is not None
    canonical_summary = json.loads(persisted_run["summary_json"])
    assert spanish_annex["selected_eie_scope"]["summary"]["limitations"] == canonical_summary["limitations"]
    assert reports.verify_bundle(spanish_bundle)["valid"] is True


def test_report_long_selected_message_table_paginates_and_bundle_integrity_holds(tmp_path):
    lines = [f"25/11/2026, 08:{index % 60:02d} - Participant {index % 5}: synthetic pagination row {index:03d} " + ("detail " * 12)
        for index in range(72)]
    source = _bundle(tmp_path, chat="\n".join(lines) + "\n")
    db, case_id, evidence, copy, analysis, engine = _analyzed_case(tmp_path, source=source)
    result = engine.run(analysis["analysis_id"], actor="Tester", configuration={})
    reports = ReportEngine(db, tmp_path / "preserved", tmp_path / "working-copies")
    message_options = reports.list_messages(analysis["analysis_id"], result["intelligence_run_id"])
    generated = reports.generate(case_id=case_id, evidence_id=evidence["id"], analysis_id=analysis["analysis_id"],
        intelligence_run_id=result["intelligence_run_id"], output_parent=tmp_path / "long-export", actor="Synthetic examiner",
        selected_message_ids=[item["id"] for item in message_options])
    bundle = generated["output_directory"]
    annex = json.loads((bundle / "annexes.json").read_text(encoding="utf-8"))
    pdf = QPdfDocument(); pdf.load(str(bundle / "report.pdf"))
    assert pdf.pageCount() >= 5
    assert len(annex["selected_messages"]) == 72
    assert reports.verify_bundle(bundle)["valid"] is True


def test_eie_warning_scope_isolated_and_ambiguous_date_finding_has_source(tmp_path):
    invalid_chat = "31/31/2026, 08:00 - AndroidUser: invalid synthetic date\n"
    valid_ios_chat = "25/11/2026, 09:00 - IOSUser: valid synthetic date\n"
    source = _bundle(tmp_path, chat=invalid_chat, extra={"chat_ios.txt": valid_ios_chat.encode("utf-8")})
    db, case_id, evidence, copy, analysis, engine = _analyzed_case(tmp_path, source=source)
    with get_connection(db) as connection:
        conversations = {row["source_name"]: row["id"] for row in connection.execute(
            "SELECT source_name,id FROM conversations WHERE analysis_id=?", (analysis["analysis_id"],))}
        global_warning = dict(connection.execute("SELECT * FROM parser_warnings WHERE analysis_id=?", (analysis["analysis_id"],)).fetchone())
    assert global_warning["source_reference_id"]

    ios_run = engine.run(analysis["analysis_id"], actor="Tester",
        configuration={"conversation_id": conversations["chat_ios.txt"]})
    with get_connection(db) as connection:
        ios_date_findings = connection.execute("""SELECT COUNT(*) FROM findings WHERE intelligence_run_id=?
            AND rule_id='AMBIGUOUS_OR_INVALID_DATE'""", (ios_run["intelligence_run_id"],)).fetchone()[0]
    assert ios_date_findings == 0

    reports = ReportEngine(db, tmp_path / "preserved", tmp_path / "working-copies")
    ios_report = reports.generate(case_id=case_id, evidence_id=evidence["id"], analysis_id=analysis["analysis_id"],
        intelligence_run_id=ios_run["intelligence_run_id"], output_parent=tmp_path / "ios-report",
        actor="Synthetic examiner")
    ios_annex = json.loads((ios_report["output_directory"] / "annexes.json").read_text(encoding="utf-8"))
    assert [row["source_name"] for row in ios_annex["parser_warnings"]] == ["chat.txt"]
    assert ios_annex["selected_eie_scope"]["tables"]["warnings"] == []
    ios_html = (ios_report["output_directory"] / "report.html").read_text(encoding="utf-8")
    assert "Global warnings from the complete WhatsApp analysis" not in ios_html
    assert "Advertencias globales del análisis WhatsApp completo" in ios_html
    assert "Sin advertencias atribuibles al alcance EIE" in ios_html

    android_run = engine.run(analysis["analysis_id"], actor="Tester",
        configuration={"conversation_id": conversations["chat.txt"]})
    with get_connection(db) as connection:
        date_finding = connection.execute("""SELECT id FROM findings WHERE intelligence_run_id=?
            AND rule_id='AMBIGUOUS_OR_INVALID_DATE'""", (android_run["intelligence_run_id"],)).fetchone()
        finding_source = connection.execute("""SELECT fs.source_reference_id,s.source_name,s.source_sha256
            FROM finding_sources fs JOIN source_references s ON s.id=fs.source_reference_id
            WHERE fs.finding_id=?""", (date_finding["id"],)).fetchone()
    assert finding_source["source_reference_id"] == global_warning["source_reference_id"]
    assert finding_source["source_name"] == "chat.txt" and finding_source["source_sha256"]

    date_run = engine.run(analysis["analysis_id"], actor="Tester", configuration={"start_local_date": "2026-11-25"})
    with get_connection(db) as connection:
        date_scoped_candidates = connection.execute("""SELECT COUNT(*) FROM findings WHERE intelligence_run_id=?
            AND rule_id='AMBIGUOUS_OR_INVALID_DATE'""", (date_run["intelligence_run_id"],)).fetchone()[0]
    assert date_scoped_candidates == 0


def test_conversation_scoped_eie_keeps_media_with_multiple_message_references(tmp_path):
    chat = (
        "25/11/2026, 08:00 - Alice: IMG-001.jpg audio.wav\n"
        "25/11/2026, 08:01 - Bob: shared IMG-001.jpg\n"
    )
    source = _bundle(tmp_path, chat=chat)
    db, case_id, _, _, analysis, engine = _analyzed_case(tmp_path, source=source)
    with get_connection(db) as connection:
        conversation = connection.execute("SELECT id FROM conversations WHERE analysis_id=?",
            (analysis["analysis_id"],)).fetchone()[0]
        physical = connection.execute("SELECT id,original_name,availability FROM attachments WHERE analysis_id=? AND sha256 IS NOT NULL",
            (analysis["analysis_id"],)).fetchall()
    image = next(row for row in physical if row["original_name"] == "IMG-001.jpg")
    assert image["availability"] == "AVAILABLE"
    with get_connection(db) as connection:
        image_references=connection.execute("""SELECT reference_id,attachment_id,match_status,candidate_count
            FROM attachment_message_references WHERE analysis_id=? AND attachment_id=?
            ORDER BY reference_id""",(analysis["analysis_id"],image["id"])).fetchall()
    assert len(image_references)==2
    assert all(row["attachment_id"]==image["id"] and row["match_status"]=="EXACT_NAME_MATCH"
        and row["candidate_count"]==1 for row in image_references)

    result = engine.run(analysis["analysis_id"], actor="Tester",
        configuration={"conversation_id": conversation})
    with get_connection(db) as connection:
        rows = [dict(row) for row in connection.execute("""SELECT a.original_name,mr.status
            FROM multimedia_results mr JOIN attachments a ON a.id=mr.attachment_id
            WHERE mr.intelligence_run_id=? ORDER BY a.original_name""", (result["intelligence_run_id"],))]
    names = [row["original_name"] for row in rows]
    assert names.count("IMG-001.jpg") == 1
    assert names.count("audio.wav") == 1
    assert next(row for row in rows if row["original_name"] == "IMG-001.jpg")["status"] == "READABLE"
    inventory = result["multimedia_inventory"]
    assert inventory["physical_multimedia_files_in_analysis"] == 3
    assert inventory["physical_multimedia_files_in_scope"] == 2
    assert inventory["message_references_in_scope"] == 3
    assert inventory["files_processed"] == inventory["files_readable"] == 2


def test_zip_duplicate_basenames_are_not_inventoried_as_hashless_physical_files(tmp_path):
    source = tmp_path / "synthetic-duplicate-basenames.zip"
    with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("chat-one.txt", "25/11/2026, 08:00 - Alice: photo.jpg\n")
        archive.writestr("chat-two.txt", "25/11/2026, 08:01 - Bob: photo.jpg\n")
        archive.writestr("Media/one/photo.jpg", _image_bytes((31, 20)))
        archive.writestr("Media/two/photo.jpg", _image_bytes((32, 20)))
    db, case_id, _, _, analysis, engine = _analyzed_case(tmp_path, source=source)
    with get_connection(db) as connection:
        rows = [dict(row) for row in connection.execute("""SELECT original_name,sha256,availability
            FROM attachments WHERE analysis_id=? ORDER BY original_name,rowid""", (analysis["analysis_id"],))]
    assert len([row for row in rows if row["sha256"]]) == 2
    assert len(rows) == 2
    assert all(row["availability"]=="AVAILABLE" for row in rows)
    with get_connection(db) as connection:
        physical_ids={row[0] for row in connection.execute(
            "SELECT id FROM attachments WHERE analysis_id=?",(analysis["analysis_id"],))}
        relations=[dict(row) for row in connection.execute("""SELECT reference_id,attachment_id,
            match_status,candidate_count FROM attachment_message_references WHERE analysis_id=?""",
            (analysis["analysis_id"],))]
    assert len(relations)==4
    assert len({row["reference_id"] for row in relations})==2
    assert {row["attachment_id"] for row in relations}==physical_ids
    assert all(row["match_status"]=="AMBIGUOUS_MATCH" and row["candidate_count"]==2 for row in relations)
    assert all(sum(row["reference_id"]==reference_id for row in relations)==2
        for reference_id in {row["reference_id"] for row in relations})
    result=engine.run(analysis["analysis_id"],actor="Tester")
    findings=FindingsManager(db)
    ambiguous=[item for item in findings.list_findings(case_id)
        if item["intelligence_run_id"]==result["intelligence_run_id"]
        and item["rule_id"]=="MEDIA_AMBIGUOUS_ASSOCIATION"]
    assert len(ambiguous)==2
    assert all(findings.get_finding(item["id"])["sources"] for item in ambiguous)
    assert all(len(item["evidence_ids"])==1 for item in ambiguous)


def test_eie_engine_version_change_does_not_reuse_or_rewrite_historical_hash(tmp_path):
    db, case_id, evidence, copy, analysis, engine = _analyzed_case(tmp_path)
    old_run = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})
    with get_connection(db) as connection, connection:
        connection.execute("UPDATE intelligence_runs SET engine_version='1.1.0' WHERE id=?",
            (old_run["intelligence_run_id"],))
    new_run = engine.run(analysis["analysis_id"], actor="Tester", configuration={"keywords": ["seed"]})
    assert new_run["intelligence_run_id"] != old_run["intelligence_run_id"]
    assert new_run["cached"] is False
    with get_connection(db) as connection:
        rows = {row["id"]: dict(row) for row in connection.execute(
            "SELECT id,engine_version,result_sha256 FROM intelligence_runs WHERE analysis_id=?", (analysis["analysis_id"],))}
    assert rows[old_run["intelligence_run_id"]]["result_sha256"] == old_run["result_sha256"]
    assert rows[new_run["intelligence_run_id"]]["engine_version"] == intelligence_engine_module.ENGINE_VERSION


def _first_structural_difference(left, right, path="$" ):
    if isinstance(left, dict) and isinstance(right, dict):
        keys = sorted(set(left) | set(right))
        for key in keys:
            if key not in left or key not in right:
                return f"{path}.{key}: key missing on one side"
            difference = _first_structural_difference(left[key], right[key], f"{path}.{key}")
            if difference:
                return difference
        return ""
    if isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            return f"{path}: list lengths differ ({len(left)} != {len(right)})"
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            difference = _first_structural_difference(left_item, right_item, f"{path}[{index}]")
            if difference:
                return difference
        return ""
    if left != right:
        return f"{path}: {left!r} != {right!r}"
    return ""


def test_result_hash_repeats_in_separate_processes_and_hash_seeds(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    target = "tests/test_intelligence_engine.py::test_repeated_analysis_hash_payloads_are_structurally_equal"
    observed_hashes = []
    for seed in ("1", "777", "random"):
        child_environment = os.environ.copy()
        child_environment["PYTHONHASHSEED"] = seed
        child_environment["ELOWEN_DATA_DIR"] = str(tmp_path / f"data-{seed}")
        command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider",
                   f"--basetemp={tmp_path / f'pytest-{seed}'}", "-q", "-s", target]
        completed = subprocess.run(command, cwd=project_root, env=child_environment,
                                   capture_output=True, text=True, check=False)
        assert completed.returncode == 0, (
            f"Child process with PYTHONHASHSEED={seed} failed:\n{completed.stdout}\n{completed.stderr}")
        marker = next((line.split("EIE_CROSS_PROCESS_HASH=", 1)[1].strip()
                       for line in completed.stdout.splitlines()
                       if "EIE_CROSS_PROCESS_HASH=" in line), None)
        assert marker is not None, (
            f"Child process with PYTHONHASHSEED={seed} did not report its hash:\n{completed.stdout}\n{completed.stderr}")
        observed_hashes.append(marker)
    assert len(set(observed_hashes)) == 1, f"Separate processes produced different hashes: {observed_hashes}"


def test_vcard_import_verified_copy_is_audited_and_idempotent(tmp_path):
    db, case_id, _, _, _, engine = _analyzed_case(tmp_path)
    source = tmp_path / "contacts.vcf"
    source.write_text("BEGIN:VCARD\nVERSION:4.0\nFN:Synthetic Contact\nTEL:+12025550123\nEMAIL:test@example.test\nEND:VCARD\n", encoding="utf-8")
    evidence = EvidenceManager(db, tmp_path / "preserved").import_evidence(case_id, source, "Tester")
    copy = WorkCopyManager(db, tmp_path / "preserved", tmp_path / "working-copies").create_work_copy(evidence["id"], "Tester", "VCF_TEST")
    imported = engine.import_vcard(evidence["id"], copy["id"], actor="Tester")
    cached = engine.import_vcard(evidence["id"], copy["id"], actor="Tester")
    assert imported["contact_count"] == 1 and imported["cached"] is False
    assert cached["import_id"] == imported["import_id"] and cached["cached"] is True
    with get_connection(db) as connection:
        record = connection.execute("SELECT * FROM vcard_contacts WHERE import_id=?", (imported["import_id"],)).fetchone()
        assert record["name_declared"] == "Synthetic Contact"
        assert json.loads(record["phones_json"]) == ["+12025550123"]
        assert connection.execute("SELECT COUNT(*) FROM audit_events WHERE event_type='VCARD_IMPORTED'").fetchone()[0] == 1


def test_vcard_correlation_distinguishes_exact_possible_and_ambiguous(tmp_path):
    db, case_id, _, _, analysis, engine = _analyzed_case(tmp_path)
    source = tmp_path / "contact-match.vcf"
    source.write_text("BEGIN:VCARD\nVERSION:4.0\nFN:Synthetic Match\nTEL:+12025550123\nEND:VCARD\n", encoding="utf-8")
    evidence = EvidenceManager(db, tmp_path / "preserved").import_evidence(case_id, source, "Tester")
    copy = WorkCopyManager(db, tmp_path / "preserved", tmp_path / "working-copies").create_work_copy(evidence["id"], "Tester", "VCF_MATCH_TEST")
    imported = engine.import_vcard(evidence["id"], copy["id"], actor="Tester")
    with get_connection(db) as connection:
        participant = connection.execute("SELECT id FROM participants WHERE analysis_id=? LIMIT 1", (analysis["analysis_id"],)).fetchone()
        connection.execute("UPDATE participants SET phone='+12025550123' WHERE id=?", (participant["id"],))
        connection.commit()
    matches = engine.case_contact_correlations(case_id, analysis["analysis_id"])
    assert matches[0]["match"] == "EXACT_PHONE_FORMAT"
    with get_connection(db) as connection:
        connection.execute("UPDATE vcard_contacts SET phones_json='[\"12025550123\"]' WHERE import_id=?", (imported["import_id"],))
        connection.commit()
    matches = engine.case_contact_correlations(case_id, analysis["analysis_id"])
    assert matches[0]["match"] == "POSSIBLE_COUNTRY_PREFIX"
    with get_connection(db) as connection:
        connection.execute("INSERT INTO vcard_contacts VALUES (?,?,?,?,?,?,?,?,?)",
            ("synthetic-second-contact", imported["import_id"], 2, "Second synthetic", '["+12025550123"]', "[]", "[]", 7, 11))
        connection.commit()
    matches = engine.case_contact_correlations(case_id, analysis["analysis_id"])
    assert {match["match"] for match in matches} == {"AMBIGUOUS_MULTIPLE_MATCHES"}


def test_intelligence_cancellation_before_persistence_leaves_no_derived_rows(tmp_path):
    import threading
    db, case_id, _, _, analysis, engine = _analyzed_case(tmp_path)
    event = threading.Event(); event.set()
    try:
        engine.run(analysis["analysis_id"], actor="Tester", cancel_event=event)
    except InterruptedError:
        pass
    else:
        raise AssertionError("Pre-set cancellation was ignored")
    with get_connection(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM intelligence_artifacts").fetchone()[0] == 0
        assert connection.execute("SELECT status FROM intelligence_runs").fetchone()[0] == "FAILED"


def test_conversation_and_local_date_scope_filters_derived_network_and_statistics(tmp_path):
    extra = {"other.txt": b"25/11/2026, 09:00 - Zoe: second conversation\n"}
    db, case_id, _, _, analysis, engine = _analyzed_case(tmp_path, _bundle(tmp_path, extra=extra))
    with get_connection(db) as connection:
        other = connection.execute("SELECT id FROM conversations WHERE analysis_id=? AND source_name='other.txt'", (analysis["analysis_id"],)).fetchone()
    result = engine.run(analysis["analysis_id"], actor="Tester", configuration={
        "conversation_id": other["id"], "start_local_date": "2026-11-25", "end_local_date": "2026-11-25"})
    assert result["timeline"]["message_count"] == 1
    assert len(result["network"]["conversation_metrics"]) == 1
    assert result["network"]["conversation_metrics"][0]["label"] == "other"


def test_verified_image_preview_uses_work_copy_bytes_only(tmp_path):
    db, _, _, _, analysis, engine = _analyzed_case(tmp_path)
    result = engine.run(analysis["analysis_id"], actor="Tester")
    with get_connection(db) as connection:
        attachment = connection.execute("SELECT id FROM attachments WHERE analysis_id=? AND original_name='IMG-001.jpg'", (analysis["analysis_id"],)).fetchone()
    preview = engine.preview_attachment(result["intelligence_run_id"], attachment["id"], actor="Tester")
    with Image.open(io.BytesIO(preview["png"])) as image:
        assert image.format == "PNG" and image.size == (32, 20)
    assert "not authenticated" in preview["notice"]


def test_audio_playback_decodes_verified_copy_to_pcm_and_audits_without_content(tmp_path):
    db, _, _, _, analysis, engine = _analyzed_case(tmp_path)
    run = engine.run(analysis["analysis_id"], actor="Tester")
    with get_connection(db) as connection:
        attachment = connection.execute("SELECT id,sha256 FROM attachments WHERE analysis_id=? AND media_type='AUDIO'",
            (analysis["analysis_id"],)).fetchone()
    decoded = engine.decode_audio_attachment(run["intelligence_run_id"], attachment["id"], actor="Tester")
    assert decoded["sample_format"] == "s16" and decoded["pcm"]
    event = AuditManager(db).list_events(event_type="MEDIA_AUDIO_DECODED_FOR_PLAYBACK")[0]
    details = json.loads(event["details_json"])
    assert details["media_sha256"] == attachment["sha256"]
    assert "message" not in details and "text" not in details
    assert AuditManager(db).verify_chain()["valid"]


def test_video_playback_accepts_multiple_exact_message_references_after_provenance_verifies(tmp_path):
    source=_bundle(tmp_path,"ambiguous-video.zip",
        chat="25/11/2026, 08:00 - Alice: video.mp4\n25/11/2026, 08:01 - Bob: video.mp4\n",
        extra={"video.mp4":_video_mp4_bytes()})
    db,case_id,_,_,analysis,engine=_analyzed_case(tmp_path,source=source)
    run=engine.run(analysis["analysis_id"],actor="Tester")
    with get_connection(db) as connection:
        attachment=connection.execute("SELECT id,sha256,availability FROM attachments WHERE analysis_id=? AND media_type='VIDEO'",
            (analysis["analysis_id"],)).fetchone()
    assert attachment and attachment["availability"]=="AVAILABLE"
    with get_connection(db) as connection:
        references=connection.execute("""SELECT reference_id,match_status,candidate_count
            FROM attachment_message_references WHERE analysis_id=? AND attachment_id=?""",
            (analysis["analysis_id"],attachment["id"])).fetchall()
    assert len(references)==2 and len({row["reference_id"] for row in references})==2
    assert all(row["match_status"]=="EXACT_NAME_MATCH" and row["candidate_count"]==1 for row in references)
    decoded=engine.decode_video_attachment(run["intelligence_run_id"],attachment["id"],actor="Tester")
    assert decoded["frames"] and decoded["audio_pcm"] and decoded["audio_playback_synchronized"]
    events=AuditManager(db).list_events(event_type="MEDIA_VIDEO_DECODED_FOR_PLAYBACK")
    details=json.loads(events[0]["details_json"])
    assert details["attachment_id"]==attachment["id"] and details["media_sha256"]==attachment["sha256"]
    assert details["audio_playback_synchronized"] is True and details["truncated"] is False
    assert "message" not in details and "text" not in details


def test_cross_evidence_correlation_is_exact_and_case_scoped(tmp_path):
    db, first_case, _, _, first_analysis, engine = _analyzed_case(tmp_path)
    first_result = engine.run(first_analysis["analysis_id"], actor="Tester")
    source2 = _bundle(tmp_path, "second.zip", chat="25/11/2026, 09:00 - Alice: hello@example.test\n")
    evidence_manager = EvidenceManager(db, tmp_path / "preserved")
    second_evidence = evidence_manager.import_evidence(first_case, source2, "Tester")
    copies = WorkCopyManager(db, tmp_path / "preserved", tmp_path / "working-copies")
    second_copy = copies.create_work_copy(second_evidence["id"], "Tester")
    second_analysis = AnalysisManager(db, tmp_path / "preserved", tmp_path / "working-copies").analyze(
        second_evidence["id"], second_copy["id"], actor="Tester", date_format="DMY")
    result = engine.run(second_analysis["analysis_id"], actor="Tester")
    assert result["result_sha256"] != first_result["result_sha256"]
    candidates = FindingsManager(db).list_findings(first_case)
    match = next(item for item in candidates if item["rule_id"] == "CROSS_EVIDENCE_ARTIFACT")
    assert set(match["evidence_ids"]) == {next(run["evidence_id"] for run in engine.list_runs(first_case) if run["analysis_id"] == first_analysis["analysis_id"]), second_evidence["id"]}
    assert result["candidate_count"] >= 1

    cases = CaseManager(db)
    second_case = cases.create_case(case_number="INTEL-SYN-2", name="Isolated synthetic", investigator="Tester",
        analysis_date="2026-11-26", description="Synthetic isolation")
    third_source = _bundle(tmp_path, "third.zip", chat="25/11/2026, 10:00 - Alice: hello@example.test\n")
    third = evidence_manager.import_evidence(second_case, third_source, "Tester")
    third_copy = copies.create_work_copy(third["id"], "Tester")
    third_analysis = AnalysisManager(db, tmp_path / "preserved", tmp_path / "working-copies").analyze(
        third["id"], third_copy["id"], actor="Tester", date_format="DMY")
    engine.run(third_analysis["analysis_id"], actor="Tester")
    assert not any(item["rule_id"] == "CROSS_EVIDENCE_ARTIFACT" for item in FindingsManager(db).list_findings(second_case))


def test_engine_rejects_modified_copy_before_persisting_derived_results(tmp_path):
    db, _, _, copy, analysis, engine = _analyzed_case(tmp_path)
    path = WorkCopyManager(db, tmp_path / "preserved", tmp_path / "working-copies").get_work_copy_path(copy["id"])
    path.write_bytes(b"modified synthetic archive")
    try:
        engine.run(analysis["analysis_id"], actor="Tester")
    except ValueError as error:
        assert "provenance" in str(error).casefold()
    else:
        raise AssertionError("Modified working copy was accepted")
    with get_connection(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM intelligence_artifacts").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0


def test_cached_eie_result_still_requires_verified_working_copy(tmp_path):
    db, _, _, copy, analysis, engine = _analyzed_case(tmp_path)
    first = engine.run(analysis["analysis_id"], actor="Tester")
    assert first["cached"] is False
    path = WorkCopyManager(db, tmp_path / "preserved", tmp_path / "working-copies").get_work_copy_path(copy["id"])
    path.write_bytes(b"modified synthetic cached source")
    try:
        engine.run(analysis["analysis_id"], actor="Tester")
    except ValueError as error:
        assert "provenance" in str(error).casefold()
    else:
        raise AssertionError("Cached EIE output was returned without source provenance validation")


def test_zip_references_with_spaces_are_exactly_associated_without_fuzzy_matching(tmp_path):
    source = _bundle(tmp_path, "spaced-member.zip",
        chat="25/11/2026, 08:00 - Alice: Team photo 01.jpg (file attached)\n",
        extra={"Media/Team photo 01.jpg": _image_bytes()})
    db, _, _, _, analysis, engine = _analyzed_case(tmp_path, source=source)
    with get_connection(db) as connection:
        attachments = connection.execute("SELECT * FROM attachments WHERE analysis_id=? AND original_name='Media/Team photo 01.jpg'",
            (analysis["analysis_id"],)).fetchall()
        references = connection.execute("""SELECT r.referenced_name,r.normalized_name,r.matched_member_name,
            r.match_status,r.candidate_count,m.line_start
            FROM attachment_message_references r JOIN messages m ON m.id=r.message_id
            WHERE r.analysis_id=? AND r.attachment_id=?""", (analysis["analysis_id"], attachments[0]["id"])).fetchall()
    assert len(attachments) == 1 and attachments[0]["sha256"]
    assert len(references) == 1
    assert references[0]["referenced_name"] == "Team photo 01.jpg"
    assert references[0]["normalized_name"] == "team photo 01.jpg"
    assert references[0]["matched_member_name"] == "Media/Team photo 01.jpg"
    assert references[0]["match_status"] == "EXACT_NAME_MATCH" and references[0]["candidate_count"] == 1
    assert references[0]["line_start"] == 1
