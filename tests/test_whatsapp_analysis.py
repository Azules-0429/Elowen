import hashlib
import io
import json
import sqlite3
import stat
import wave
import zipfile
from zoneinfo import ZoneInfo

import pytest

from elowen.core.analysis_manager import AnalysisManager
from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.database.connection import get_connection
from elowen.domain.contracts import AnalysisValidationError, WhatsAppAnalysisRequest
from elowen.parsers.whatsapp_txt import parse_whatsapp_txt
from elowen.parsers.whatsapp_zip import read_whatsapp_zip
from elowen.utils.synthetic_scenarios import generate_scenarios


def test_android_multiline_owner_direction_and_bom():
    content = "\ufeff25/11/2026, 08:05 - Ana: Hola 🌱\nsegunda línea\n25/11/2026, 08:06 - Tú: Recibido\n"
    result = parse_whatsapp_txt(content.encode("utf-8"), owner="Tú")
    assert len(result.messages) == 2
    assert result.messages[0].text_original == "Hola 🌱\nsegunda línea"
    assert result.messages[0].direction == "RECEIVED"
    assert result.messages[1].direction == "SENT"
    assert result.messages[0].line_start == 1 and result.messages[0].line_end == 2
    assert result.messages[0].timestamp_local == "2026-11-25 08:05:00"


def test_ios_ambiguous_and_system_message():
    result = parse_whatsapp_txt("[03/04/26, 8:05 PM] Ana: mensaje\n[03/04/26, 8:06 PM] Se cambió el asunto\n".encode())
    assert result.messages[0].timestamp_quality == "AMBIGUOUS"
    assert result.messages[0].timestamp_local is None
    assert result.messages[0].direction == "UNKNOWN"
    assert result.messages[1].direction == "SYSTEM"
    assert any(w.code == "AMBIGUOUS_DATE" for w in result.warnings)


@pytest.mark.parametrize("marker", [
    "<Multimedia omitido>", "archivo multimedia omitido", "<Media omitted>",
    "Audio omitted", "imagen omitida", "archivo adjunto omitido",
])
def test_common_spanish_and_english_omitted_media_markers_are_classified(marker):
    result = parse_whatsapp_txt(f"25/11/2026, 08:05 - Ana: {marker}".encode("utf-8"), date_format="DMY")
    assert result.messages[0].message_type == "MEDIA_OMITTED"


def test_explicit_mdy_and_invalid_date():
    result = parse_whatsapp_txt(b"11/25/2026, 23:59 - Ana: valid\n32/25/2026, 12:00 - Ana: invalid", date_format="MDY")
    assert result.messages[0].timestamp_local == "2026-11-25 23:59:00"
    assert result.messages[1].timestamp_quality == "INVALID"


def test_crlf_invalid_utf8_and_phone_label_are_retained():
    raw = b"25/11/2026, 08:05 - Ana +1 555 010 2233: Ol\xffa\r\n"
    result = parse_whatsapp_txt(raw, date_format="DMY")
    assert result.messages[0].phone == "+1 555 010 2233"
    assert "\ufffd" in result.messages[0].text_original
    assert result.messages[0].byte_offset_end == len(raw)
    assert any(w.code == "INVALID_UTF8_SEQUENCE" for w in result.warnings)


def _zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return buffer.getvalue()


def test_zip_legitimate_and_hashes():
    payload = _zip([("chat.txt", b"25/11/2026, 08:05 - Ana: IMG-1.jpg"), ("IMG-1.jpg", b"synthetic")])
    result = read_whatsapp_zip(payload)
    assert len(result["conversations"]) == 1
    attachment = result["attachments"][0]
    assert attachment["sha256"] == hashlib.sha256(b"synthetic").hexdigest()


@pytest.mark.parametrize("name", ["../escape.txt", "/absolute.txt", "C:/device.txt", "folder/CON.txt", "folder\\..\\escape.txt"])
def test_zip_rejects_unsafe_paths(name):
    with pytest.raises(ValueError):
        read_whatsapp_zip(_zip([(name, b"x")]))


def test_zip_rejects_case_collisions():
    with pytest.raises(ValueError, match="duplicate"):
        read_whatsapp_zip(_zip([("Chat.txt", b"x"), ("chat.TXT", b"y")]))


def test_zip_rejects_windows_trailing_dot_collisions():
    with pytest.raises(ValueError, match="colliding"):
        read_whatsapp_zip(_zip([("chat.txt", b"x"), ("chat.txt. ", b"y")]))


def test_zip_rejects_symbolic_link():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo("linked.txt")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, b"target")
    with pytest.raises(ValueError, match="symbolic links"):
        read_whatsapp_zip(buffer.getvalue())


def test_zip_rejects_expansion_limit():
    payload = _zip([("chat.txt", b"25/11/2026, 08:05 - A: " + b"x" * 1000)])
    with pytest.raises(ValueError, match="size limit"):
        read_whatsapp_zip(payload, limits=__import__("elowen.parsers.whatsapp_zip", fromlist=["ZipLimits"]).ZipLimits(max_entry_bytes=300))


@pytest.fixture
def analysis_environment(tmp_path):
    db = tmp_path / "analysis.db"
    source = tmp_path / "chat.txt"
    source.write_bytes("25/11/2026, 08:05 - Ana: Hola\n25/11/2026, 08:06 - Tú: IMG-1.jpg (archivo adjunto)\n".encode())
    case_id = CaseManager(db).create_case(case_number="SYN-AN-1", name="Synthetic", investigator="Tester", analysis_date="2026-11-26", description="Synthetic only")
    evidence_manager = EvidenceManager(db, tmp_path / "evidence")
    evidence = evidence_manager.import_evidence(case_id, source, "Tester")
    work_manager = WorkCopyManager(db, tmp_path / "evidence", tmp_path / "workcopies")
    work = work_manager.create_work_copy(evidence["id"], "Tester")
    manager = AnalysisManager(db, tmp_path / "evidence", tmp_path / "workcopies")
    return manager, db, source, evidence, work


def test_analysis_end_to_end_persists_provenance_and_audit(analysis_environment):
    manager, db, source, evidence, work = analysis_environment
    original_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    result = manager.analyze(evidence["id"], work["id"], actor="Tester", owner="Tú", timezone_name="America/Panama")
    assert result["status"] == "COMPLETED" and result["message_count"] == 2
    with get_connection(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM messages WHERE analysis_id=?", (result["analysis_id"],)).fetchone()[0] == 2
        row = connection.execute("SELECT case_id,evidence_id,work_copy_id,status FROM analysis_runs WHERE id=?", (result["analysis_id"],)).fetchone()
        assert tuple(row) == (evidence["case_id"], evidence["id"], work["id"], "COMPLETED")
        assert connection.execute("SELECT direction FROM messages WHERE analysis_id=? ORDER BY line_start", (result["analysis_id"],)).fetchall()[1][0] == "SENT"
        assert connection.execute("SELECT COUNT(*) FROM source_references WHERE analysis_id=?", (result["analysis_id"],)).fetchone()[0] == 1
        utc_timestamp = connection.execute("SELECT timestamp_utc FROM messages WHERE analysis_id=? ORDER BY line_start LIMIT 1", (result["analysis_id"],)).fetchone()[0]
        assert utc_timestamp == "2026-11-25T13:05:00+00:00"
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original_hash
    assert manager.verify_analysis_provenance(result["analysis_id"], actor="Tester")["verified"]
    assert manager.audit.verify_chain()["valid"]


def test_repeated_analysis_creates_separate_run(analysis_environment):
    manager, db, _, evidence, work = analysis_environment
    one = manager.analyze(evidence["id"], work["id"], actor="Tester")
    two = manager.analyze(evidence["id"], work["id"], actor="Tester")
    assert one["analysis_id"] != two["analysis_id"]
    with get_connection(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM analysis_runs").fetchone()[0] == 2


def test_group_membership_is_observed_only(analysis_environment):
    manager, db, _, evidence, work = analysis_environment
    result = manager.analyze(evidence["id"], work["id"], actor="Tester", conversation_type="GROUP")
    with get_connection(db) as connection:
        group = connection.execute("SELECT membership_completeness FROM groups WHERE analysis_id=?", (result["analysis_id"],)).fetchone()
        assert group["membership_completeness"] == "OBSERVED_ONLY"
        assert connection.execute("SELECT COUNT(*) FROM group_members gm JOIN groups g ON g.id=gm.group_id WHERE g.analysis_id=?", (result["analysis_id"],)).fetchone()[0] == 2


def test_modified_working_copy_rejected(analysis_environment):
    manager, _, _, evidence, work = analysis_environment
    manager.work_copy_manager.get_work_copy_path(work["id"]).write_text("changed")
    with pytest.raises(ValueError, match="integrity"):
        manager.analyze(evidence["id"], work["id"], actor="Tester")


def test_provenance_verification_reports_later_copy_tampering(analysis_environment):
    manager, _, _, evidence, work = analysis_environment
    result = manager.analyze(evidence["id"], work["id"], actor="Tester")
    manager.work_copy_manager.get_work_copy_path(work["id"]).write_text("tampered synthetic workcopy")
    verification = manager.verify_analysis_provenance(result["analysis_id"], actor="Tester")
    assert verification["verified"] is False
    assert verification["work_copy_verified"] is False
    event = manager.audit.list_events(event_type="ANALYSIS_PROVENANCE_VERIFIED")[0]
    assert event["outcome"] == "WARNING"


def test_sqlite_and_encrypted_evidence_are_not_claimed_supported(tmp_path):
    # Detection is extension based; an explicit failure prevents unsupported analysis claims.
    db = tmp_path / "other.db"
    source = tmp_path / "msgstore.db"
    con = sqlite3.connect(source)
    con.execute("CREATE TABLE sample(value TEXT)")
    con.close()
    case_id = CaseManager(db).create_case(case_number="SYN-SQL-1", name="Synthetic", investigator="Tester", analysis_date="2026-11-26", description="Synthetic")
    em = EvidenceManager(db, tmp_path / "ev")
    evidence = em.import_evidence(case_id, source, "Tester")
    wm = WorkCopyManager(db, tmp_path / "ev", tmp_path / "wc")
    work = wm.create_work_copy(evidence["id"], "Tester")
    manager = AnalysisManager(db, tmp_path / "ev", tmp_path / "wc")
    with pytest.raises(ValueError, match="SQLite database detected"):
        manager.analyze(evidence["id"], work["id"], actor="Tester")
    with get_connection(db) as connection:
        run = connection.execute("SELECT parser,status,error_code FROM analysis_runs").fetchone()
        assert tuple(run[:2]) == ("sqlite_unvalidated", "FAILED")
        assert connection.execute("SELECT COUNT(*) FROM audit_events WHERE event_type='ANALYSIS_FAILED'").fetchone()[0] == 1


def test_zip_analysis_correlates_available_and_missing_media(analysis_environment):
    manager, db, _, evidence, work = analysis_environment
    payload = _zip([
        ("chat.txt", b"25/11/2026, 08:05 - Ana: photo.png (archivo adjunto)\n25/11/2026, 08:06 - Ana: missing.wav (archivo adjunto)"),
        ("photo.png", b"synthetic image bytes"),
    ])
    path = manager.work_copy_manager.get_work_copy_path(work["id"])
    # The working copy is fixed at acquisition time, so this scenario is acquired independently.
    source = path.parent / "synthetic.zip"
    source.write_bytes(payload)
    case_id = evidence["case_id"]
    new_evidence = manager.evidence_manager.import_evidence(case_id, source, "Tester")
    new_work = manager.work_copy_manager.create_work_copy(new_evidence["id"], "Tester")
    result = manager.analyze(new_evidence["id"], new_work["id"], actor="Tester")
    with get_connection(db) as connection:
        rows = connection.execute("SELECT original_name,availability,sha256 FROM attachments WHERE analysis_id=? ORDER BY original_name", (result["analysis_id"],)).fetchall()
        references = [dict(row) for row in connection.execute("""SELECT referenced_name,match_status,candidate_count
            FROM attachment_message_references WHERE analysis_id=? ORDER BY referenced_name""", (result["analysis_id"],))]
        assert [(row["original_name"], row["availability"]) for row in rows] == [("photo.png", "AVAILABLE")]
        assert rows[0]["sha256"] == hashlib.sha256(b"synthetic image bytes").hexdigest()
        assert [(row["referenced_name"],row["match_status"],row["candidate_count"]) for row in references] == [
            ("missing.wav","REFERENCED_MISSING",0),("photo.png","EXACT_NAME_MATCH",1)]


def test_synthetic_generator_writes_reproducible_valid_media(tmp_path):
    output = tmp_path / "synthetic-demo"
    manifest = generate_scenarios(output)
    assert manifest["synthetic_only"] is True
    assert (output / "demo.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert (output / "demo.wav").read_bytes().startswith(b"RIFF")
    from PIL import Image
    with Image.open(output / "demo.png") as image:
        image.verify()
    with wave.open(str(output / "demo.wav"), "rb") as audio:
        assert audio.getnframes() == 800
    assert (output / "notes.pdf").read_bytes().startswith(b"%PDF-1.4")
    assert (output / "notes.pdf").read_bytes().rstrip().endswith(b"%%EOF")
    assert manifest["files"]["demo.png"]["sha256"] == hashlib.sha256((output / "demo.png").read_bytes()).hexdigest()
    with pytest.raises(FileExistsError):
        generate_scenarios(output)
    second_manifest = generate_scenarios(tmp_path / "synthetic-demo-repeat")
    assert manifest["files"] == second_manifest["files"]


def test_generated_demo_zip_runs_end_to_end(tmp_path):
    output = tmp_path / "demo"
    manifest = generate_scenarios(output)
    db = tmp_path / "demo.db"
    case_id = CaseManager(db).create_case(case_number="SYN-DEMO-1", name="Synthetic demo", investigator="Tester", analysis_date="2026-11-26", description="Generated fixture")
    evidence_manager = EvidenceManager(db, tmp_path / "preserved")
    evidence = evidence_manager.import_evidence(case_id, output / "whatsapp_export_synthetic.zip", "Tester")
    work_manager = WorkCopyManager(db, tmp_path / "preserved", tmp_path / "workcopies")
    work = work_manager.create_work_copy(evidence["id"], "Tester")
    manager = AnalysisManager(db, tmp_path / "preserved", tmp_path / "workcopies")
    result = manager.analyze(evidence["id"], work["id"], actor="Tester", owner="Ana")
    with get_connection(db) as connection:
        messages = connection.execute("SELECT COUNT(*) FROM messages WHERE analysis_id=?", (result["analysis_id"],)).fetchone()[0]
        conversations = connection.execute("SELECT COUNT(*) FROM conversations WHERE analysis_id=?", (result["analysis_id"],)).fetchone()[0]
        statuses = {row[0]: row[1] for row in connection.execute("SELECT availability,COUNT(*) FROM attachments WHERE analysis_id=? GROUP BY availability", (result["analysis_id"],))}
        physical_rows = [dict(row) for row in connection.execute("""SELECT id,original_name,availability,
            size_bytes,md5,sha1,sha256 FROM attachments WHERE analysis_id=? AND sha256 IS NOT NULL
            ORDER BY original_name""", (result["analysis_id"],))]
        all_attachments = [dict(row) for row in connection.execute(
            "SELECT id,original_name,availability,sha256 FROM attachments WHERE analysis_id=? ORDER BY original_name",
            (result["analysis_id"],))]
        references = [dict(row) for row in connection.execute("""SELECT id,reference_id,attachment_id,message_id,
            referenced_name,match_status,candidate_count,source_start_offset,source_end_offset
            FROM attachment_message_references WHERE analysis_id=? ORDER BY referenced_name""",
            (result["analysis_id"],))]
        messages_by_id = {row["id"]:row["text_original"] for row in connection.execute(
            "SELECT id,text_original FROM messages WHERE analysis_id=?", (result["analysis_id"],))}
    assert messages == sum(manifest["expected"][key] for key in ("android_messages", "ios_messages", "group_messages"))
    assert conversations == manifest["expected"]["zip_txt_files"]
    assert statuses == {"AVAILABLE": 3, "MEDIA_OMITTED": 1}
    assert len(physical_rows) == 3 and len(all_attachments) == 4
    assert all(row["availability"] == "AVAILABLE" and row["sha256"] for row in physical_rows)
    expected_members = {
        "IMG_20261125-WA0001.png", "Audio_20261125-WA0002.wav", "documents/notes.pdf"}
    assert {row["original_name"] for row in physical_rows} == expected_members
    with zipfile.ZipFile(output / "whatsapp_export_synthetic.zip") as archive:
        for row in physical_rows:
            payload = archive.read(row["original_name"])
            assert row["size_bytes"] == len(payload)
            assert row["md5"] == hashlib.md5(payload).hexdigest()
            assert row["sha1"] == hashlib.sha1(payload).hexdigest()
            assert row["sha256"] == hashlib.sha256(payload).hexdigest()
    by_name = {row["original_name"]:row for row in physical_rows}
    exact_refs = [row for row in references if row["match_status"] == "EXACT_NAME_MATCH"]
    missing_refs = [row for row in references if row["match_status"] == "REFERENCED_MISSING"]
    assert len(references) == 3 and len(exact_refs) == 2 and len(missing_refs) == 1
    assert {row["attachment_id"] for row in exact_refs} == {
        by_name["IMG_20261125-WA0001.png"]["id"], by_name["Audio_20261125-WA0002.wav"]["id"]}
    assert all(row["candidate_count"] == 1 for row in exact_refs)
    assert all(row["attachment_id"] is None and row["candidate_count"] == 0
        and row["referenced_name"] == "missing_demo.jpg" for row in missing_refs)
    linked_ids = {row["attachment_id"] for row in references if row["attachment_id"]}
    assert by_name["documents/notes.pdf"]["id"] not in linked_ids
    assert all(row["message_id"] in messages_by_id and
        messages_by_id[row["message_id"]][row["source_start_offset"]:row["source_end_offset"]]
            == row["referenced_name"] for row in references)
    provenance = manager.verify_analysis_provenance(result["analysis_id"], actor="Tester")
    assert provenance["verified"] and all(provenance["source_checks"].values())
    assert manager.audit.verify_chain()["valid"]


def test_dst_ambiguous_time_is_not_assigned_an_arbitrary_fold():
    parsed = parse_whatsapp_txt(b"11/01/2026, 01:30 - Ana: DST overlap", date_format="MDY")
    package = {"conversations": [{"parsed": parsed}]}
    AnalysisManager._normalize_with_timezone(package, ZoneInfo("America/New_York"))
    assert parsed.messages[0].timestamp_utc is None
    assert parsed.messages[0].timestamp_quality == "LOCAL_NAIVE"
    assert any(w.code == "AMBIGUOUS_LOCAL_TIME" for w in parsed.warnings)


def test_auto_date_format_selects_only_unambiguous_day_month_order():
    us = parse_whatsapp_txt(b"11/29/2026, 23:34 - Ana: synthetic", date_format="AUTO").messages[0]
    eu = parse_whatsapp_txt(b"29/11/2026, 23:34 - Ana: synthetic", date_format="AUTO").messages[0]
    ambiguous = parse_whatsapp_txt(b"11/12/2026, 23:34 - Ana: synthetic", date_format="AUTO").messages[0]
    same = parse_whatsapp_txt(b"12/12/2026, 23:34 - Ana: synthetic", date_format="AUTO").messages[0]
    invalid = parse_whatsapp_txt(b"13/13/2026, 23:34 - Ana: synthetic", date_format="AUTO").messages[0]
    assert (us.timestamp_local, us.timestamp_quality) == ("2026-11-29 23:34:00", "LOCAL_NAIVE")
    assert (eu.timestamp_local, eu.timestamp_quality) == ("2026-11-29 23:34:00", "LOCAL_NAIVE")
    assert (ambiguous.timestamp_local, ambiguous.timestamp_quality) == (None, "AMBIGUOUS")
    assert (same.timestamp_local, same.timestamp_quality) == ("2026-12-12 23:34:00", "LOCAL_NAIVE")
    assert (invalid.timestamp_local, invalid.timestamp_quality) == (None, "INVALID")


def test_declared_owner_must_match_an_observed_participant():
    data = ("25/11/2026, 08:00 - Ana: one\n25/11/2026, 08:01 - Beto: two\n"
            "25/11/2026, 08:02 - Se cambió el asunto").encode()
    valid = parse_whatsapp_txt(data, date_format="DMY", owner="Ana")
    invalid = parse_whatsapp_txt(data, date_format="DMY", owner="Tester")
    assert [item.direction for item in valid.messages] == ["SENT", "RECEIVED", "SYSTEM"]
    assert [item.direction for item in invalid.messages] == ["UNKNOWN", "UNKNOWN", "SYSTEM"]


def test_typed_analysis_request_preserves_unknown_owner_timezone_and_validates_enums():
    request = WhatsAppAnalysisRequest(case_id=1, evidence_id="evidence-1",
        work_copy_id="copy-1", actor="  Synthetic examiner  ", owner_identifier="  ",
        date_format=" auto ", conversation_type=" group ", timezone_name="  ")
    assert request.actor == "Synthetic examiner"
    assert request.owner_identifier is None
    assert request.date_format == "AUTO"
    assert request.conversation_type == "GROUP"
    assert request.timezone_name is None

    for values in (
        {"case_id": None}, {"evidence_id": " "}, {"work_copy_id": None},
        {"actor": " "}, {"owner_identifier": 17}, {"date_format": None},
        {"date_format": "EUR"}, {"conversation_type": "CHAT"},
        {"timezone_name": 42}, {"additional_config": None},
        {"additional_config": {"unknown_option": True}},
    ):
        arguments = {"case_id": 1, "evidence_id": "evidence-1",
            "work_copy_id": "copy-1", "actor": "Examiner"}
        arguments.update(values)
        with pytest.raises(AnalysisValidationError):
            WhatsAppAnalysisRequest(**arguments)


def test_typed_analysis_request_resolves_only_a_stable_observed_owner(analysis_environment):
    manager, db, _, evidence, work = analysis_environment
    first = manager.analyze_request(WhatsAppAnalysisRequest(
        case_id=evidence["case_id"], evidence_id=evidence["id"],
        work_copy_id=work["id"], actor="Synthetic examiner", timezone_name=None))
    with get_connection(db) as connection:
        owner_id = connection.execute("SELECT id FROM participants WHERE analysis_id=? AND name=?",
            (first["analysis_id"], "Tú")).fetchone()["id"]
    second = manager.analyze_request(WhatsAppAnalysisRequest(
        case_id=evidence["case_id"], evidence_id=evidence["id"],
        work_copy_id=work["id"], actor="Synthetic examiner", owner_identifier=owner_id,
        date_format="DMY", conversation_type="AUTO", timezone_name="America/Panama"))
    with get_connection(db) as connection:
        rows = connection.execute("""SELECT p.name AS participant,m.direction
            FROM messages AS m LEFT JOIN participants AS p ON p.id=m.participant_id
            WHERE m.analysis_id=? ORDER BY m.line_start""",
            (second["analysis_id"],)).fetchall()
        configuration = connection.execute("SELECT configuration_json FROM analysis_runs WHERE id=?",
            (second["analysis_id"],)).fetchone()[0]
        start_event = connection.execute("SELECT details_json FROM audit_events WHERE event_type='ANALYSIS_STARTED' AND evidence_id=? ORDER BY id DESC LIMIT 1",
            (evidence["id"],)).fetchone()[0]
    assert [tuple(row) for row in rows] == [("Ana", "RECEIVED"), ("Tú", "SENT")]
    saved = json.loads(configuration)
    assert saved["owner"] == "Tú"
    assert saved["timezone"] == "America/Panama"
    assert json.loads(start_event)["owner_participant_id"] == owner_id


def test_typed_analysis_request_rejects_an_owner_id_from_another_evidence(analysis_environment, tmp_path):
    manager, db, _, evidence, work = analysis_environment
    other_source = tmp_path / "other-chat.txt"
    other_source.write_text("25/11/2026, 08:00 - Synthetic stranger: text\n", encoding="utf-8")
    other_evidence = manager.evidence_manager.import_evidence(evidence["case_id"], other_source, "Tester")
    other_work = manager.work_copy_manager.create_work_copy(other_evidence["id"], "Tester")
    other_run = manager.analyze(other_evidence["id"], other_work["id"], actor="Tester")
    with get_connection(db) as connection:
        foreign_owner_id = connection.execute("SELECT id FROM participants WHERE analysis_id=?",
            (other_run["analysis_id"],)).fetchone()["id"]
        before = connection.execute("SELECT COUNT(*) FROM analysis_runs").fetchone()[0]
    request = WhatsAppAnalysisRequest(case_id=evidence["case_id"], evidence_id=evidence["id"],
        work_copy_id=work["id"], actor="Tester", owner_identifier=foreign_owner_id)
    with pytest.raises(AnalysisValidationError, match="not an observed participant"):
        manager.analyze_request(request)
    with get_connection(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM analysis_runs").fetchone()[0] == before


def test_typed_analysis_request_rejects_invalid_timezone_without_starting_run(analysis_environment):
    manager, db, _, evidence, work = analysis_environment
    request = WhatsAppAnalysisRequest(case_id=evidence["case_id"], evidence_id=evidence["id"],
        work_copy_id=work["id"], actor="Tester", timezone_name="Invalid/Zone")
    with get_connection(db) as connection:
        before = connection.execute("SELECT COUNT(*) FROM analysis_runs").fetchone()[0]
    with pytest.raises(AnalysisValidationError, match="IANA timezone"):
        manager.analyze_request(request)
    with get_connection(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM analysis_runs").fetchone()[0] == before


@pytest.mark.parametrize("date_format", [None, 7, "INVALID"])
def test_txt_parser_rejects_invalid_date_format_before_reading_messages(date_format):
    with pytest.raises(ValueError, match="date_format"):
        parse_whatsapp_txt(b"", date_format=date_format)


def test_txt_and_zip_parsers_reject_non_bytes_and_invalid_owner_types():
    with pytest.raises(ValueError, match="input must be bytes"):
        parse_whatsapp_txt(None)
    with pytest.raises(ValueError, match="owner must be"):
        parse_whatsapp_txt(b"25/11/2026, 08:00 - Ana: synthetic", owner=7)
    with pytest.raises(ValueError, match="input must be bytes"):
        read_whatsapp_zip(None)


def test_case_evidence_and_workcopy_managers_report_null_required_inputs(analysis_environment):
    manager, db, source, evidence, work = analysis_environment
    with pytest.raises(ValueError, match="Número de caso"):
        CaseManager(db).create_case(case_number=None, name="Synthetic", investigator="Tester",
            analysis_date="2026-11-26", description="Synthetic")
    with pytest.raises(ValueError, match="responsable"):
        manager.evidence_manager.import_evidence(evidence["case_id"], source, None)
    with pytest.raises(ValueError, match="text or None"):
        manager.evidence_manager.verify_evidence(evidence["id"], actor=7)
    with pytest.raises(ValueError, match="purpose"):
        manager.work_copy_manager.create_work_copy(evidence["id"], "Tester", purpose=None)


def test_format_control_filename_occurrences_preserve_raw_offsets_and_single_member(analysis_environment, tmp_path):
    manager, db, _, seed_evidence, _ = analysis_environment
    hidden = "\u200e"
    filename = "IMG-20261129-WA0047.jpg"
    chat = f"25/11/2026, 08:05 - Ana: {hidden}{filename} (archivo adjunto), then {filename}"
    source = tmp_path / "format-control-export.zip"
    source.write_bytes(_zip([("chat.txt", chat.encode("utf-8")), (filename, b"synthetic image bytes")]))
    evidence = manager.evidence_manager.import_evidence(seed_evidence["case_id"], source, "Tester")
    work = manager.work_copy_manager.create_work_copy(evidence["id"], "Tester")
    result = manager.analyze(evidence["id"], work["id"], actor="Tester", date_format="DMY", owner="Ana")
    with get_connection(db) as connection:
        physical = connection.execute("SELECT id,availability FROM attachments WHERE analysis_id=? AND sha256 IS NOT NULL",
            (result["analysis_id"],)).fetchall()
        refs = connection.execute("""SELECT reference_id,attachment_id,referenced_name,normalized_name,
            matched_member_name,source_start_offset,source_end_offset,match_status
            FROM attachment_message_references WHERE analysis_id=? ORDER BY source_start_offset""",
            (result["analysis_id"],)).fetchall()
        original = connection.execute("SELECT text_original FROM messages WHERE analysis_id=?",
            (result["analysis_id"],)).fetchone()[0]
    assert len(physical) == 1 and physical[0]["availability"] == "AVAILABLE"
    assert len(refs) == 2 and {row["attachment_id"] for row in refs} == {physical[0]["id"]}
    assert refs[0]["referenced_name"] == hidden + filename
    assert all(row["normalized_name"] == filename.casefold() and row["matched_member_name"] == filename
               and row["match_status"] == "EXACT_NAME_MATCH" for row in refs)
    assert all(original[row["source_start_offset"]:row["source_end_offset"]] == row["referenced_name"]
               for row in refs)
    assert refs[0]["reference_id"] != refs[1]["reference_id"]


def test_multiple_unicode_format_controls_keep_occurrences_separate_across_messages(analysis_environment, tmp_path):
    manager, db, _, seed_evidence, _ = analysis_environment
    filename="IMG-20261129-WA0047.jpg"
    controls="\u200e\u200f\ufeff\u202a\u202c\u2066\u2069"
    chat=(f"25/11/2026, 08:05 - Ana: {controls}{filename}, then {filename}\n"
          f"25/11/2026, 08:06 - Beto: {controls}{filename}\n")
    source=tmp_path/"unicode-control-occurrences.zip"
    source.write_bytes(_zip([("chat.txt",chat.encode("utf-8")),(filename,b"synthetic image bytes")]))
    evidence=manager.evidence_manager.import_evidence(seed_evidence["case_id"],source,"Tester")
    work=manager.work_copy_manager.create_work_copy(evidence["id"],"Tester")
    result=manager.analyze(evidence["id"],work["id"],actor="Tester",date_format="DMY",owner="Ana")
    with get_connection(db) as connection:
        physical=connection.execute("SELECT id,availability FROM attachments WHERE analysis_id=? AND sha256 IS NOT NULL",
            (result["analysis_id"],)).fetchall()
        refs=connection.execute("""SELECT id,reference_id,attachment_id,message_id,referenced_name,normalized_name,
            matched_member_name,source_start_offset,source_end_offset,match_status
            FROM attachment_message_references WHERE analysis_id=? ORDER BY source_start_offset""",
            (result["analysis_id"],)).fetchall()
        messages={row["id"]:row["text_original"] for row in connection.execute(
            "SELECT id,text_original FROM messages WHERE analysis_id=?",(result["analysis_id"],))}
    assert len(physical)==1 and physical[0]["availability"]=="AVAILABLE"
    assert len(refs)==3 and {row["attachment_id"] for row in refs}=={physical[0]["id"]}
    assert len({row["reference_id"] for row in refs})==3
    for row in refs:
        text=messages[row["message_id"]]
        assert text[row["source_start_offset"]:row["source_end_offset"]]==row["referenced_name"]
        assert row["normalized_name"]==filename.casefold()
        assert row["matched_member_name"]==filename
        assert row["match_status"]=="EXACT_NAME_MATCH"
