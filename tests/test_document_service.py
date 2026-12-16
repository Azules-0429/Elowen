"""Synthetic integration checks for verified document access and D1 routing."""

from contextlib import closing
from io import BytesIO
import hashlib
import zipfile

import pytest
from PySide6.QtCore import QCoreApplication, QEventLoop, QThreadPool, QTimer
from PySide6.QtWidgets import QApplication
from docx import Document as WordDocument
from openpyxl import Workbook
from pypdf import PdfWriter

from elowen.analysis.documents import DocumentFormat, DocumentStatus
from elowen.application.document_service import DocumentService
from elowen.application.investigation_context import InvestigationContextStore
from elowen.application.multimedia_service import MultimediaService
from elowen.application.operation_coordinator import OperationCoordinator
from elowen.core.analysis_manager import AnalysisManager
from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.database.connection import get_connection
from elowen.domain.contracts import InvestigationContext


def _pdf():
    stream = BytesIO()
    writer = PdfWriter(); writer.add_blank_page(width=200, height=200)
    writer.write(stream)
    return stream.getvalue()


def _ooxml(kind):
    stream = BytesIO()
    if kind == "docx":
        document = WordDocument(); document.add_paragraph("Synthetic document text")
        document.add_table(rows=1, cols=1).cell(0, 0).text = "Synthetic table"
        document.save(stream)
    else:
        workbook = Workbook(); sheet = workbook.active
        sheet["A1"] = "Synthetic"; sheet["A2"] = "=1+1"
        workbook.save(stream)
    return stream.getvalue()


def _case(tmp_path, name="DOC-SYN-1", files=None):
    files = files or {"synthetic.pdf": _pdf()}
    archive_path = tmp_path / f"{name}.zip"
    chat = "25/11/2026, 08:00 - Ana: " + " ".join(files) + "\n"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("chat.txt", chat)
        for filename, payload in files.items():
            archive.writestr(filename, payload)
    database = tmp_path / f"{name}.db"
    cases = CaseManager(database)
    case_id = cases.create_case(case_number=name, name="Synthetic", investigator="Tester",
        analysis_date="2026-11-25", description="Synthetic document fixture")
    evidence_manager = EvidenceManager(database, tmp_path / f"{name}-preserved")
    evidence = evidence_manager.import_evidence(case_id, archive_path, "Synthetic examiner")
    copies = WorkCopyManager(database, tmp_path / f"{name}-preserved", tmp_path / f"{name}-copies")
    copy = copies.create_work_copy(evidence["id"], "Synthetic examiner")
    analysis = AnalysisManager(database, tmp_path / f"{name}-preserved",
        tmp_path / f"{name}-copies").analyze(evidence["id"], copy["id"],
            actor="Synthetic examiner", date_format="DMY")
    with closing(get_connection(database)) as connection:
        rows = [dict(row) for row in connection.execute(
            "SELECT id,original_name,sha256,availability FROM attachments WHERE analysis_id=?",
            (analysis["analysis_id"],))]
    service = MultimediaService(database, evidence_manager, copies)
    return database, case_id, evidence_manager, evidence, copies, copy, analysis, rows, service


def _context(case_id, evidence, copy, analysis):
    return InvestigationContext(str(case_id), evidence["id"], copy["id"], analysis["analysis_id"])


@pytest.mark.parametrize("filename,payload,expected", [
    ("synthetic.pdf", _pdf(), DocumentFormat.PDF),
    ("synthetic.docx", _ooxml("docx"), DocumentFormat.DOCX),
    ("synthetic.xlsx", _ooxml("xlsx"), DocumentFormat.XLSX),
])
def test_document_service_reads_verified_physical_members_and_keeps_source_hashes(
        tmp_path, filename, payload, expected):
    database, case_id, evidence_mgr, evidence, copies, copy, analysis, rows, media = _case(
        tmp_path, files={filename: payload})
    row = next(item for item in rows if item["original_name"] == filename)
    context = _context(case_id, evidence, copy, analysis)
    service = DocumentService(media, context_provider=lambda: context, audit=evidence_mgr.audit)
    before_evidence = evidence_mgr.get_evidence(evidence["id"])["sha256"]
    before_copy = copies.get_work_copy(copy["id"])["sha256"]
    result = service.inspect_attachment(context, row["id"], actor="Synthetic examiner")
    assert result.detected_format is expected
    assert result.status is (DocumentStatus.NO_EXTRACTABLE_TEXT if expected is DocumentFormat.PDF
        else DocumentStatus.ANALYZED)
    assert result.attachment_id == row["id"]
    assert result.source_sha256 == hashlib.sha256(payload).hexdigest()
    assert evidence_mgr.get_evidence(evidence["id"])["sha256"] == before_evidence
    assert copies.get_work_copy(copy["id"])["sha256"] == before_copy
    assert evidence_mgr.audit.verify_chain()["valid"]


def test_document_service_rejects_incomplete_context_empty_actor_and_foreign_attachment(tmp_path):
    _, case_id, _, evidence, _, copy, analysis, rows, media = _case(tmp_path)
    context = _context(case_id, evidence, copy, analysis)
    service = DocumentService(media)
    with pytest.raises(ValueError):
        service.inspect_attachment(InvestigationContext(), rows[0]["id"], actor="Tester")
    with pytest.raises(ValueError):
        service.inspect_attachment(context, rows[0]["id"], actor=" ")
    foreign = InvestigationContext(str(case_id + 1), evidence["id"], copy["id"], analysis["analysis_id"])
    with pytest.raises(ValueError):
        service.inspect_attachment(foreign, rows[0]["id"], actor="Tester")


def test_document_service_rejects_tampered_copy_and_cannot_resolve_unknown_member(tmp_path):
    _, case_id, _, evidence, copies, copy, analysis, rows, media = _case(tmp_path)
    context = _context(case_id, evidence, copy, analysis)
    path = copies.get_work_copy_path(copy["id"])
    path.write_bytes(path.read_bytes() + b"tamper")
    service = DocumentService(media)
    with pytest.raises(ValueError):
        service.inspect_attachment(context, rows[0]["id"], actor="Tester")
    with pytest.raises(ValueError):
        service.inspect_attachment(context, "not-an-attachment", actor="Tester")


def test_document_service_records_request_detection_and_rejection_without_content(tmp_path):
    _, case_id, evidence_mgr, evidence, _, copy, analysis, rows, media = _case(tmp_path)
    context = _context(case_id, evidence, copy, analysis)
    service = DocumentService(media, audit=evidence_mgr.audit)
    service.inspect_attachment(context, rows[0]["id"], actor="Synthetic examiner")
    with pytest.raises(ValueError):
        service.inspect_attachment(context, "missing", actor="Synthetic examiner")
    with closing(get_connection(evidence_mgr.db_path)) as connection:
        events = [dict(row) for row in connection.execute(
            "SELECT event_type,details_json FROM audit_events WHERE event_type LIKE 'DOCUMENT_%' ORDER BY id")]
    kinds = [row["event_type"] for row in events]
    assert "DOCUMENT_ANALYSIS_REQUESTED" in kinds
    assert "DOCUMENT_FORMAT_DETECTED" in kinds
    assert "DOCUMENT_ANALYSIS_PERSISTED" in kinds
    assert "DOCUMENT_REJECTED" in kinds
    assert all("payload" not in row["details_json"] for row in events)
    assert evidence_mgr.audit.verify_chain()["valid"]


def test_document_service_coordinator_uses_owner_context_cancel_and_releases_resources(
        tmp_path, qapplication):
    _, case_id, _, evidence, _, copy, analysis, rows, media = _case(tmp_path)
    store = InvestigationContextStore()
    context = _context(case_id, evidence, copy, analysis)
    store.set(case_id=context.case_id, evidence_id=context.evidence_id,
        work_copy_id=context.work_copy_id, analysis_id=context.analysis_id)
    context = store.current
    coordinator = OperationCoordinator(context_provider=lambda: store.current, pool=QThreadPool())
    service = DocumentService(media, context_provider=lambda: store.current)
    results = []
    coordinator.completed.connect(results.append)
    submission = service.submit_inspection(coordinator, context, rows[0]["id"],
        actor="Synthetic examiner", owner_id="DocumentPage:test")
    assert submission.started
    loop = QEventLoop(); timer = QTimer(); timer.setSingleShot(True); timer.timeout.connect(loop.quit)
    coordinator.completed.connect(lambda *_: loop.quit()); timer.start(10000); loop.exec()
    assert results and results[-1].owner_id == "DocumentPage:test"
    assert DocumentService.result_matches_context(results[-1], context=context,
        owner_id="DocumentPage:test", attachment_id=rows[0]["id"])
    assert not coordinator.active_tasks
    assert any(item["state"] == "RELEASED" for item in coordinator.transition_history)
    qapplication.processEvents()


def test_shared_qt_fixture_is_gui_capable_for_later_icon_and_pixmap_tests(qapplication):
    # Regression for QCoreApplication.instance() returning an object without
    # QWidget/QPixmap APIs before tests/test_ui_forensics.py runs.
    assert QCoreApplication.instance() is qapplication
    assert QApplication.instance() is qapplication
    assert callable(qapplication.setWindowIcon)


def test_pre_cancelled_document_operation_does_not_read_source(tmp_path):
    from threading import Event
    _, case_id, _, evidence, _, copy, analysis, rows, media = _case(tmp_path)
    context = _context(case_id, evidence, copy, analysis)
    cancelled = Event(); cancelled.set()
    service = DocumentService(media)
    with pytest.raises(InterruptedError):
        service.inspect_attachment(context, rows[0]["id"], actor="Tester", cancel_event=cancelled)


def test_document_service_discards_result_when_context_changes_during_processing(tmp_path):
    _, case_id, _, evidence, _, copy, analysis, rows, media = _case(tmp_path)
    context = _context(case_id, evidence, copy, analysis)
    changed = InvestigationContext(str(case_id + 1), evidence["id"], copy["id"], analysis["analysis_id"])
    snapshots = iter((context, changed))
    service = DocumentService(media, context_provider=lambda: next(snapshots))
    with pytest.raises(ValueError, match="context changed"):
        service.inspect_attachment(context, rows[0]["id"], actor="Tester")


def test_document_service_audits_preprocessing_cancellation(tmp_path):
    from threading import Event
    _, case_id, evidence_mgr, evidence, _, copy, analysis, rows, media = _case(tmp_path)
    context = _context(case_id, evidence, copy, analysis)
    cancelled = Event(); cancelled.set()
    service = DocumentService(media, audit=evidence_mgr.audit)
    with pytest.raises(InterruptedError):
        service.inspect_attachment(context, rows[0]["id"], actor="Synthetic examiner",
            cancel_event=cancelled)
    with closing(get_connection(evidence_mgr.db_path)) as connection:
        events = [row[0] for row in connection.execute(
            "SELECT event_type FROM audit_events WHERE event_type LIKE 'DOCUMENT_%'")]
    assert "DOCUMENT_ANALYSIS_REQUESTED" in events
    assert "DOCUMENT_OPERATION_CANCELLED" in events
    assert evidence_mgr.audit.verify_chain()["valid"]


def test_document_history_is_append_only_and_scoped_to_exact_context(tmp_path):
    _, case_id, _, evidence, _, copy, analysis, rows, media = _case(tmp_path)
    context = _context(case_id, evidence, copy, analysis)
    service = DocumentService(media)
    first = service.inspect_attachment(context, rows[0]["id"], actor="Synthetic examiner")
    second = service.inspect_attachment(context, rows[0]["id"], actor="Synthetic examiner")
    history = service.list_history(context, rows[0]["id"])
    assert len(history) == 2
    assert history[0]["id"] != history[1]["id"]
    assert {row["source_sha256"] for row in history} == {first.source_sha256, second.source_sha256}
    foreign = InvestigationContext(str(case_id + 1), evidence["id"], copy["id"], analysis["analysis_id"])
    assert service.list_history(foreign, rows[0]["id"]) == ()
