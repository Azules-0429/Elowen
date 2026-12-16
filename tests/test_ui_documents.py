"""QtPdf and safe plain-text document viewer regressions using synthetic bytes."""

import hashlib

from PySide6.QtCore import QThreadPool, Qt
from PySide6.QtWidgets import QAbstractItemView

from elowen.analysis.documents import (DocumentAnalysis, DocumentFormat,
    DocumentStatus, DocumentViewerData)
from elowen.application.operation_coordinator import OperationCoordinator
from elowen.domain.contracts import MultimediaRecord
from elowen.ui.documents_page import DocumentsPage
from scripts.generate_synthetic_documents import build_synthetic_pdf


class _DocumentService:
    def list_document_inventory(self, _context):
        return ()

    def list_unresolved_references(self, _context):
        return ()


class _MultimediaService:
    def list_linked_findings(self, **_kwargs):
        return ()


def test_qtpdf_renders_verified_synthetic_page_and_plain_views_remain_inert(qapplication):
    payload = build_synthetic_pdf()
    analysis = DocumentAnalysis(case_id=1, evidence_id="evidence-synthetic",
        work_copy_id="copy-synthetic", analysis_id="analysis-synthetic",
        attachment_id="attachment-synthetic", original_name="report.pdf",
        member_path="documents/report.pdf", declared_extension="pdf",
        detected_format=DocumentFormat.PDF,
        source_sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload), status=DocumentStatus.ANALYZED,
        analyzer_version="synthetic", text_sections=(("page:1", "Synthetic PDF document text"),),
        extracted_text="Synthetic PDF document text")
    page = DocumentsPage(_DocumentService(), _MultimediaService(),
        OperationCoordinator(pool=QThreadPool()))
    page._viewer_result = DocumentViewerData(analysis, payload)
    page._payload = payload
    page._show_analysis(analysis)
    assert page.viewer_stack.currentIndex() == 0
    assert page.page_spin.maximum() == 1
    assert page.pdf_image.pixmap() is not None and not page.pdf_image.pixmap().isNull()
    natural_width = page.pdf_image.pixmap().width()
    page.zoom_spin.setValue(150)
    assert page.pdf_image.pixmap().width() > natural_width

    for view in (page.docx_view, page.xlsx_view, page.pptx_view, page.txt_view,
                 page.csv_view, page.extracted, page.inspector):
        assert view.isReadOnly()
    page.close(); page.deleteLater()
    qapplication.processEvents()


def test_documents_page_inventory_refresh_does_not_start_forensic_operations(qapplication):
    coordinator = OperationCoordinator(pool=QThreadPool())
    page = DocumentsPage(_DocumentService(), _MultimediaService(), coordinator)
    page.refresh_view()
    assert not coordinator.active_tasks
    assert page.inventory.rowCount() == 0
    for table in (page.inventory, page.references, page.findings):
        assert table.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
    assert page.cancel_button.isEnabled() is False
    page.close(); page.deleteLater()
    qapplication.processEvents()


def test_document_inventory_cells_are_read_only_and_keep_hash_and_attachment_id(qapplication):
    class _InventoryService(_DocumentService):
        def list_document_inventory(self, _context):
            return (MultimediaRecord(attachment_id="document-attachment-stable", case_id=7,
                evidence_id="evidence-synthetic", work_copy_id="copy-synthetic",
                analysis_id="analysis-synthetic", intelligence_run_id=None,
                original_name="synthetic-report.pdf", media_type="DOCUMENT",
                availability="AVAILABLE", sha256="a" * 64, size_bytes=123,
                processing_status="NOT_ANALYZED"),)

    page = DocumentsPage(_InventoryService(), _MultimediaService(),
        OperationCoordinator(pool=QThreadPool()))
    page.refresh_view()
    name = page.inventory.item(0, 0)
    digest = page.inventory.item(0, 4)
    assert not (name.flags() & Qt.ItemFlag.ItemIsEditable)
    assert name.text() == "synthetic-report.pdf"
    assert name.data(Qt.ItemDataRole.UserRole) == "document-attachment-stable"
    assert digest.text() == "a" * 64
    page.close(); page.deleteLater(); qapplication.processEvents()
