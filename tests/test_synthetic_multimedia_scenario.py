import hashlib
import json
import os
import builtins
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from elowen.analysis.intelligence_engine import IntelligenceEngine
from elowen.core.analysis_manager import AnalysisManager
from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.database.connection import get_connection
from elowen.utils.synthetic_multimedia import generate_multimedia_scenario


def test_real_cmd_launcher_help_works_from_another_directory_without_pythonpath(tmp_path):
    project = Path(__file__).parents[1]
    launcher = project / "scripts" / "generate_synthetic_multimedia.cmd"
    working_directory = tmp_path / "caller directory with spaces"
    working_directory.mkdir()
    help_command = f'cmd.exe /d /c ""{launcher}" --help"'
    child_env = os.environ.copy()
    child_env.pop("PYTHONPATH", None)
    help_result = subprocess.run(help_command,
        cwd=working_directory, env=child_env, capture_output=True, text=True, timeout=30)
    assert help_result.returncode == 0, help_result.stderr + help_result.stdout
    assert "output_dir" in help_result.stdout
    launcher_text = launcher.read_text(encoding="utf-8")
    assert "-m scripts.generate_synthetic_multimedia" in launcher_text
    assert ".venv\\Scripts\\python.exe" in launcher_text


def test_generator_help_does_not_import_multimedia_dependencies(monkeypatch):
    from scripts import generate_synthetic_multimedia as cli

    original_import = builtins.__import__
    forbidden = ("av", "numpy", "PIL", "elowen.utils.synthetic_multimedia")
    attempted = []

    def guarded_import(name, *args, **kwargs):
        if name == forbidden[-1] or name == forbidden[0] or name == forbidden[1] or name.startswith("PIL"):
            attempted.append(name)
            raise AssertionError(f"--help attempted a heavy import: {name}")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    monkeypatch.setattr(sys, "argv", ["generate_synthetic_multimedia", "--help"])
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 0
    assert attempted == []

def test_real_cmd_launcher_rejects_nonempty_destination_and_preserves_control_file(tmp_path):
    project = Path(__file__).parents[1]
    launcher = project / "scripts" / "generate_synthetic_multimedia.cmd"
    working_directory = tmp_path / "caller directory with spaces"
    working_directory.mkdir()
    nonempty_target = tmp_path / "synthetic output with spaces"
    nonempty_target.mkdir()
    control_file = nonempty_target / "do-not-overwrite.txt"
    original_contents = b"synthetic control file; must remain unchanged\n"
    control_file.write_bytes(original_contents)
    error_command = f'cmd.exe /d /c ""{launcher}" "{nonempty_target}""'
    error_result = subprocess.run(error_command, cwd=working_directory,
        capture_output=True, text=True, timeout=30)
    assert error_result.returncode == 2
    project_temp = (project / ".pytest-tmp").resolve()
    try:
        nonempty_target.resolve().relative_to(project_temp)
        target_is_protected = True
    except ValueError:
        target_is_protected = False
    if target_is_protected:
        assert "fuera de .pytest-tmp" in error_result.stderr
    else:
        assert "Output directory must be empty; the generator never overwrites files." in error_result.stderr
    assert "Traceback" not in error_result.stderr
    assert control_file.read_bytes() == original_contents
    assert list(nonempty_target.iterdir()) == [control_file]


def test_real_cmd_launcher_rejects_pytest_tmp_path_explicitly(tmp_path):
    project = Path(__file__).parents[1]
    launcher = project / "scripts" / "generate_synthetic_multimedia.cmd"
    working_directory = tmp_path / "caller directory with spaces"
    working_directory.mkdir()
    protected_target = project / ".pytest-tmp" / "explicit protected synthetic output"
    error_command = f'cmd.exe /d /c ""{launcher}" "{protected_target}""'
    error_result = subprocess.run(error_command, cwd=working_directory,
        capture_output=True, text=True, timeout=30)
    assert error_result.returncode == 2
    assert "fuera de .pytest-tmp" in error_result.stderr
    assert "Traceback" not in error_result.stderr


def test_generator_rejects_nonempty_destination_without_changing_existing_file(tmp_path):
    target = tmp_path / "nonempty synthetic output with spaces"
    target.mkdir()
    control_file = target / "control.txt"
    original_contents = b"synthetic control file; must remain unchanged\n"
    control_file.write_bytes(original_contents)
    with pytest.raises(FileExistsError, match="must be empty"):
        generate_multimedia_scenario(target)
    assert control_file.read_bytes() == original_contents
    assert list(target.iterdir()) == [control_file]


def _case_from_archive(tmp_path, archive_path):
    db = tmp_path / "synthetic-demo.db"
    preserved, copies = tmp_path / "preserved", tmp_path / "working-copies"
    case_id = CaseManager(db).create_case(case_number="SYNTHETIC-MEDIA-1", name="Synthetic media demo",
        investigator="Synthetic examiner", analysis_date="2026-11-27", description="Generated synthetic fixtures only")
    evidence = EvidenceManager(db, preserved).import_evidence(case_id, archive_path, "Synthetic examiner")
    work_copy = WorkCopyManager(db, preserved, copies).create_work_copy(evidence["id"], "Synthetic examiner")
    analysis = AnalysisManager(db, preserved, copies).analyze(evidence["id"], work_copy["id"],
        actor="Synthetic examiner", date_format="DMY", conversation_type="AUTO")
    return db, case_id, evidence, analysis, IntelligenceEngine(db, preserved, copies)


def test_synthetic_demo_zip_is_reproducible_and_explicitly_marked(tmp_path):
    first = generate_multimedia_scenario(tmp_path / "first")
    second = generate_multimedia_scenario(tmp_path / "second")
    first_zip = first["output_directory"] / first["archive"]["filename"]
    second_zip = second["output_directory"] / second["archive"]["filename"]
    assert hashlib.sha256(first_zip.read_bytes()).digest() == hashlib.sha256(second_zip.read_bytes()).digest()
    manifest = json.loads((first["output_directory"] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["synthetic_only"] is True
    assert len(manifest["fixtures"]) >= 13 and manifest["expected_checks"]
    with zipfile.ZipFile(first_zip) as archive:
        names = set(archive.namelist())
        assert {"chat_individual.txt", "chat_grupal.txt", "gps_photo.jpg", "xmp_iptc_photo.jpg",
            "photo.png", "photo.webp", "video_h264.mp4", "voice_opus.ogg", "voice.wav",
            "voice_aac.m4a", "voice_mp3.mp3", "duplicate_a.jpg", "duplicate_b.jpg",
            "mislabeled_jpeg.png", "damaged_audio.ogg"} <= names
        assert b"absent_photo.jpg" in archive.read("chat_individual.txt")
        assert b"<Media omitted>" in archive.read("chat_individual.txt")


def test_synthetic_zip_runs_through_parser_eie_with_media_provenance_and_findings(tmp_path):
    generated = generate_multimedia_scenario(tmp_path / "generated")
    archive_path = generated["output_directory"] / generated["archive"]["filename"]
    db, case_id, evidence, analysis, engine = _case_from_archive(tmp_path, archive_path)
    result = engine.run(analysis["analysis_id"], actor="Synthetic examiner")
    assert result["status"] == "COMPLETED"
    with get_connection(db) as connection:
        rows = [dict(row) for row in connection.execute("""SELECT a.original_name,a.media_type,a.availability,
            m.format_detected,m.status,m.metadata_json,a.source_reference_id,a.message_id,ms.line_start,a.sha256
            FROM multimedia_results m JOIN attachments a ON a.id=m.attachment_id
            LEFT JOIN messages ms ON ms.id=a.message_id
            WHERE m.intelligence_run_id=? ORDER BY a.original_name""", (result["intelligence_run_id"],))]
        conversations = [dict(row) for row in connection.execute("""SELECT c.source_name,c.conversation_type,
            COUNT(m.id) AS messages FROM conversations c LEFT JOIN messages m ON m.conversation_id=c.id
            WHERE c.analysis_id=? GROUP BY c.id ORDER BY c.source_name""", (analysis["analysis_id"],))]
        participant_counts = [dict(row) for row in connection.execute("""SELECT p.name,p.message_count,
            COUNT(m.id) AS persisted_messages FROM participants p LEFT JOIN messages m ON m.participant_id=p.id
            WHERE p.analysis_id=? GROUP BY p.id ORDER BY p.name""", (analysis["analysis_id"],))]
        findings = {row[0] for row in connection.execute("SELECT DISTINCT rule_id FROM findings WHERE intelligence_run_id=?",
            (result["intelligence_run_id"],))}
        video_id = connection.execute("SELECT id FROM attachments WHERE analysis_id=? AND original_name='video_h264.mp4'",
            (analysis["analysis_id"],)).fetchone()[0]
        video_references=[dict(row) for row in connection.execute("""SELECT reference_id,match_status,candidate_count
            FROM attachment_message_references WHERE analysis_id=? AND attachment_id=?""",
            (analysis["analysis_id"],video_id))]
    by_name = {row["original_name"]: row for row in rows}
    assert {"JPEG", "PNG", "WEBP", "MP4/ISO-BMFF", "OGG", "WAV", "MP3"} <= {r["format_detected"] for r in rows}
    assert by_name["voice_aac.m4a"]["status"] == "READABLE"
    assert by_name["video_h264.mp4"]["status"] == "READABLE"
    assert all(by_name[name]["source_reference_id"] and by_name[name]["message_id"] and
        by_name[name]["line_start"] for name in ("gps_photo.jpg", "voice_opus.ogg"))
    # The physical member is available; its distinct message links are exact occurrences.
    assert by_name["video_h264.mp4"]["availability"] == "AVAILABLE"
    assert len(video_references)==2 and len({item["reference_id"] for item in video_references})==2
    assert all(item["match_status"]=="EXACT_NAME_MATCH" and item["candidate_count"]==1
        for item in video_references)
    with get_connection(db) as connection:
        individual_conversation=connection.execute("""SELECT id FROM conversations WHERE analysis_id=?
            AND source_name='chat_individual.txt'""",(analysis["analysis_id"],)).fetchone()["id"]
    scoped=engine.run(analysis["analysis_id"],actor="Synthetic examiner",
        configuration={"conversation_id":individual_conversation})
    with get_connection(db) as connection:
        scoped_media=connection.execute("""SELECT m.metadata_json FROM multimedia_results m
            WHERE m.intelligence_run_id=? AND m.attachment_id=?""",
            (scoped["intelligence_run_id"],video_id)).fetchone()
    scoped_references=json.loads(scoped_media["metadata_json"])["message_references"]
    assert len(scoped_references)==1
    assert scoped_references[0]["source_name"]=="chat_individual.txt"
    assert scoped["multimedia_inventory"]["message_references_in_scope"] < result["multimedia_inventory"]["message_references_in_scope"]
    metadata = json.loads(by_name["gps_photo.jpg"]["metadata_json"])
    assert metadata["gps_coordinates"]["latitude"] and metadata["gps_coordinates"]["longitude"]
    assert by_name["xmp_iptc_photo.jpg"]["status"] == "READABLE"
    assert by_name["duplicate_a.jpg"]["sha256"] == by_name["duplicate_b.jpg"]["sha256"]
    assert {"MEDIA_EXTENSION_MISMATCH", "DUPLICATE_SHA256", "MEDIA_UNREADABLE",
        "MEDIA_OMITTED", "MEDIA_MISSING_REFERENCE"} <= findings
    assert result["multimedia_inventory"]["missing_references_in_scope"] == 1
    assert len(conversations) == 2 and all(row["messages"] for row in conversations)
    assert participant_counts and all(row["message_count"] == row["persisted_messages"] for row in participant_counts)
    assert "chat_individual.txt" in {row["source_name"] for row in conversations}
    assert "chat_grupal.txt" in {row["source_name"] for row in conversations}
    assert result["multimedia_count"] >= len(rows)
    decoded = engine.decode_video_attachment(result["intelligence_run_id"], video_id, actor="Synthetic examiner")
    assert decoded["frames"] and decoded["media_sha256"] == by_name["video_h264.mp4"]["sha256"]
    frame_sha256 = hashlib.sha256(decoded["frames"][0]["jpeg"]).hexdigest()
    assert engine.record_video_frame_export(result["intelligence_run_id"], video_id,
        actor="Synthetic examiner", source_sha256=decoded["media_sha256"], frame_sha256=frame_sha256,
        timestamp_seconds=decoded["frames"][0]["timestamp_seconds"])
    with get_connection(db) as connection:
        audit = connection.execute("SELECT details_json FROM audit_events WHERE event_type='MEDIA_VIDEO_FRAME_EXPORTED'").fetchone()
    assert json.loads(audit["details_json"])["frame_sha256"] == frame_sha256
