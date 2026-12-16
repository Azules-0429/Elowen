"""Synthetic archive integration checks for the six local document formats."""

from contextlib import closing
import io
from pathlib import Path
import subprocess
import sys
import time
import zipfile

from elowen.analysis.documents import DocumentFormat, DocumentStatus, analyze_document
from elowen.core.analysis_manager import AnalysisManager
from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.database.connection import get_connection
from scripts.generate_synthetic_documents import build_archive_payload


def test_six_synthetic_document_formats_and_explicit_unsupported_states():
    first_zip, entries = build_archive_payload()
    second_zip, _ = build_archive_payload()
    assert first_zip == second_zip, _archive_difference_summary(first_zip, second_zip)

    kinds = {
        "documents/report.pdf": DocumentFormat.PDF,
        "documents/contract.docx": DocumentFormat.DOCX,
        "documents/inventory.xlsx": DocumentFormat.XLSX,
        "documents/slides.pptx": DocumentFormat.PPTX,
        "documents/notes.txt": DocumentFormat.TXT,
        "documents/records.csv": DocumentFormat.CSV,
    }
    for name, expected in kinds.items():
        detected, status, sections, _tables, _metadata, _warnings = analyze_document(entries[name], name)
        assert detected is expected
        assert status in {DocumentStatus.ANALYZED, DocumentStatus.NO_EXTRACTABLE_TEXT}
        assert isinstance(sections, tuple)
        if expected is DocumentFormat.XLSX:
            extracted = "\n".join(text for _section, text in sections)
            assert "C2==B2+1" in extracted
            assert any("Excel formulas are returned as text" in warning
                       for warning in _warnings)
    assert analyze_document(entries["documents/damaged.pdf"], "damaged.pdf")[1] is DocumentStatus.DAMAGED
    assert analyze_document(entries["documents/encrypted.pdf"], "encrypted.pdf")[1] is DocumentStatus.ENCRYPTED


def test_synthetic_archive_is_binary_reproducible_across_processes_and_times(tmp_path):
    first_archive, _entries = build_archive_payload()
    second_path = tmp_path / "second-process-synthetic.zip"
    generator_script = (
        "from pathlib import Path\n"
        "import sys\n"
        "from scripts.generate_synthetic_documents import build_archive_payload\n"
        "Path(sys.argv[1]).write_bytes(build_archive_payload()[0])\n"
    )
    time.sleep(1.1)
    subprocess.run([sys.executable, "-c", generator_script, str(second_path)],
        cwd=Path(__file__).parents[1], check=True, timeout=30)
    second_archive = second_path.read_bytes()
    assert first_archive == second_archive, _archive_difference_summary(first_archive, second_archive)


def _archive_difference_summary(first_archive, second_archive):
    with zipfile.ZipFile(io.BytesIO(first_archive)) as first, zipfile.ZipFile(
            io.BytesIO(second_archive)) as second:
        names = sorted(set(first.namelist()) | set(second.namelist()))
        differences = []
        for name in names:
            if name not in first.namelist() or name not in second.namelist():
                differences.append({"member": name, "reason": "member set differs"})
                continue
            left, right = first.read(name), second.read(name)
            left_info, right_info = first.getinfo(name), second.getinfo(name)
            info_fields = ("date_time", "compress_type", "compress_size", "file_size",
                           "CRC", "create_system", "external_attr", "flag_bits", "extra", "comment")
            metadata_differences = {field: (getattr(left_info, field), getattr(right_info, field))
                for field in info_fields if getattr(left_info, field) != getattr(right_info, field)}
            if left != right:
                offset = next((index for index, pair in enumerate(zip(left, right))
                               if pair[0] != pair[1]), min(len(left), len(right)))
                differences.append({"member": name, "first_different_byte": offset,
                    "first_size": len(left), "second_size": len(right),
                    "zip_metadata": metadata_differences})
            elif metadata_differences:
                differences.append({"member": name, "reason": "ZIP metadata differs",
                    "zip_metadata": metadata_differences})
        return f"Synthetic ZIP differs by member: {differences!r}"


def test_document_export_inventory_keeps_missing_and_ambiguous_references(tmp_path):
    archive_bytes, _entries = build_archive_payload()
    archive_path = tmp_path / "synthetic-documents.zip"
    archive_path.write_bytes(archive_bytes)
    database = tmp_path / "synthetic-documents.db"
    cases = CaseManager(database)
    case_id = cases.create_case(case_number="DOC-ARCHIVE-1", name="Synthetic documents",
        investigator="Synthetic operator", analysis_date="2026-12-08",
        description="Synthetic-only archive validation")
    evidence = EvidenceManager(database, tmp_path / "preserved")
    imported = evidence.import_evidence(case_id, archive_path, "Synthetic operator")
    copies = WorkCopyManager(database, tmp_path / "preserved", tmp_path / "copies")
    copy = copies.create_work_copy(imported["id"], "Synthetic operator")
    analysis = AnalysisManager(database, tmp_path / "preserved", tmp_path / "copies").analyze(
        imported["id"], copy["id"], actor="Synthetic operator", date_format="DMY")

    with closing(get_connection(database)) as connection:
        physical = [dict(row) for row in connection.execute(
            "SELECT original_name,media_type,sha256 FROM attachments WHERE analysis_id=?",
            (analysis["analysis_id"],))]
        references = [dict(row) for row in connection.execute(
            "SELECT referenced_name,match_status,candidate_count,attachment_id "
            "FROM attachment_message_references WHERE analysis_id=?",
            (analysis["analysis_id"],))]
    by_name = {row["original_name"]: row for row in physical}
    for name in kinds_in_archive():
        assert by_name[name]["media_type"] == "DOCUMENT"
        assert by_name[name]["sha256"]
    missing = [row for row in references if row["referenced_name"] == "missing.pdf"]
    ambiguous = [row for row in references if row["referenced_name"] == "shared.pdf"]
    assert missing and all(row["match_status"] == "REFERENCED_MISSING" for row in missing)
    assert len(ambiguous) == 2
    assert all(row["match_status"] == "AMBIGUOUS_MATCH" and row["candidate_count"] == 2
               and row["attachment_id"] is not None for row in ambiguous)


def kinds_in_archive():
    return ("documents/report.pdf", "documents/contract.docx", "documents/inventory.xlsx",
        "documents/slides.pptx", "documents/notes.txt", "documents/records.csv",
        "documents/damaged.pdf", "documents/encrypted.pdf", "left/shared.pdf", "right/shared.pdf")
