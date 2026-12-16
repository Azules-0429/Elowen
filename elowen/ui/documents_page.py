"""Context-bound, read-only document inventory and plain-text viewers."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QInputDialog, QLineEdit, QPushButton,
    QPlainTextEdit, QProgressBar, QScrollArea, QSplitter, QStackedWidget, QTableWidget,
    QTableWidgetItem, QTabWidget,
    QVBoxLayout, QWidget, QSizePolicy, QSpinBox)

from elowen.analysis.documents import (DocumentAnalysis, DocumentFormat,
    DocumentStatus, DocumentViewerData, render_pdf_page)
from elowen.domain.contracts import InvestigationContext
from elowen.ui.language_manager import tr
from elowen.ui.table_utils import configure_read_only_table, make_table_item_read_only


class DocumentsPage(QWidget):
    """The inventory view never reads attachment bytes until an explicit inspect action."""

    context_changed = Signal(object)
    message_reference_requested = Signal(object)

    def __init__(self, document_service, multimedia_service, operations, *, parent=None):
        super().__init__(parent)
        self.document_service = document_service
        self.multimedia_service = multimedia_service
        self.operations = operations
        self.operation_owner_id = f"documents:{id(self)}"
        self._context = InvestigationContext()
        self._records = {}
        self._unresolved_references = ()
        self._analyses = {}
        self._selected_attachment_id = None
        self._active_operation_id = None
        self._payload = None
        self._viewer_result = None
        self._theme = "light"
        self._build()
        self.operations.completed.connect(self._operation_completed)

    def _build(self):
        self.setObjectName("contentPage")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(8)
        self.heading = QLabel(tr("documents.title")); self.heading.setObjectName("pageTitle")
        self.subtitle = QLabel(tr("documents.subtitle")); self.subtitle.setObjectName("subtitle")
        self.subtitle.setWordWrap(True)
        root.addWidget(self.heading); root.addWidget(self.subtitle)

        self.context_label = QLabel(); self.context_label.setObjectName("studioContextChip")
        self.context_label.setWordWrap(True)
        root.addWidget(self.context_label)

        self.query = QLineEdit(); self.query.setPlaceholderText(tr("documents.search"))
        self.format_filter = QComboBox(); self._fill_format_filter()
        self.inspect_button = QPushButton(tr("documents.inspect"))
        self.cancel_button = QPushButton(tr("common.cancel")); self.cancel_button.setEnabled(False)
        self.refresh_button = QPushButton(tr("documents.refresh"))
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.query, 1); toolbar.addWidget(self.format_filter)
        toolbar.addWidget(self.refresh_button); toolbar.addWidget(self.inspect_button)
        toolbar.addWidget(self.cancel_button)
        root.addLayout(toolbar)

        outer = QSplitter(Qt.Orientation.Vertical)
        upper = QSplitter(Qt.Orientation.Horizontal)
        inventory_panel = QFrame(); inventory_panel.setObjectName("card")
        inventory_panel.setMinimumWidth(0)
        inventory_panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        inventory_layout = QVBoxLayout(inventory_panel)
        self.inventory_heading = QLabel(tr("documents.inventory")); self.inventory_heading.setObjectName("sectionTitle")
        self.inventory = QTableWidget(0, 5)
        self.inventory.setMinimumWidth(0)
        self.inventory.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.inventory.setHorizontalHeaderLabels([tr("common.file"), tr("common.type"),
            tr("common.size"), tr("common.status"), "SHA-256"])
        self._configure_table(self.inventory)
        inventory_header = self.inventory.horizontalHeader()
        inventory_header.setStretchLastSection(False)
        for column in (1, 2, 3):
            inventory_header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        inventory_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        self.inventory.setColumnWidth(4, 150)
        self.inventory.verticalHeader().setDefaultSectionSize(34)
        inventory_layout.addWidget(self.inventory_heading); inventory_layout.addWidget(self.inventory)

        viewer_panel = QFrame(); viewer_panel.setObjectName("card")
        viewer_panel.setMinimumWidth(0)
        viewer_panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        viewer_layout = QVBoxLayout(viewer_panel)
        self.viewer_heading = QLabel(tr("documents.viewer")); self.viewer_heading.setObjectName("sectionTitle")
        viewer_toolbar = QHBoxLayout()
        self.document_selector = QComboBox(); self.document_selector.setMinimumWidth(0)
        self.document_selector.addItem(tr("documents.select_view"), "")
        self.page_spin = QSpinBox(); self.page_spin.setMinimum(1); self.page_spin.setMaximum(1)
        self.zoom_spin = QSpinBox(); self.zoom_spin.setRange(25, 300); self.zoom_spin.setValue(100)
        self.page_label = QLabel(tr("documents.page")); self.zoom_label = QLabel(tr("documents.zoom"))
        for control in (self.document_selector, self.page_spin, self.zoom_spin,
                        self.page_label, self.zoom_label):
            control.hide()
        viewer_toolbar.addWidget(self.document_selector, 1)
        viewer_toolbar.addWidget(self.page_label); viewer_toolbar.addWidget(self.page_spin)
        viewer_toolbar.addWidget(self.zoom_label); viewer_toolbar.addWidget(self.zoom_spin)
        self.viewer_stack = QStackedWidget(); self.viewer_stack.setMinimumWidth(0)
        self.pdf_scroll = QScrollArea(); self.pdf_scroll.setWidgetResizable(False)
        self.pdf_scroll.setMinimumWidth(0)
        self.pdf_page = QWidget(); pdf_layout = QVBoxLayout(self.pdf_page)
        pdf_layout.setContentsMargins(0, 0, 0, 0)
        self.pdf_image = QLabel(tr("documents.not_inspected")); self.pdf_image.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.pdf_image.setWordWrap(True)
        self.pdf_image.setMinimumSize(1, 1); self.pdf_image.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        pdf_layout.addWidget(self.pdf_image)
        self.pdf_scroll.setWidget(self.pdf_page)
        self.docx_view = self._plain_view(); self.xlsx_view = self._plain_view()
        self.pptx_view = self._plain_view(); self.txt_view = self._plain_view(); self.csv_view = self._plain_view()
        self.viewer_stack.addWidget(self.pdf_scroll)
        for widget in (self.docx_view, self.xlsx_view, self.pptx_view, self.txt_view, self.csv_view):
            self.viewer_stack.addWidget(widget)
        viewer_layout.addWidget(self.viewer_heading); viewer_layout.addLayout(viewer_toolbar)
        viewer_layout.addWidget(self.viewer_stack, 1)

        inspector_panel = QFrame(); inspector_panel.setObjectName("card")
        inspector_panel.setMinimumWidth(0)
        inspector_panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        inspector_layout = QVBoxLayout(inspector_panel)
        self.inspector_heading = QLabel(tr("documents.inspector")); self.inspector_heading.setObjectName("sectionTitle")
        self.history = QComboBox(); self.history.addItem(tr("documents.history_empty"), None)
        self.inspector = self._plain_view()
        inspector_layout.addWidget(self.inspector_heading); inspector_layout.addWidget(self.history); inspector_layout.addWidget(self.inspector, 1)
        upper.addWidget(inventory_panel); upper.addWidget(viewer_panel); upper.addWidget(inspector_panel)
        # Keep the selected document legible at desktop widths; inventory and
        # inspector remain available without consuming equal viewer space.
        upper.setStretchFactor(0, 2); upper.setStretchFactor(1, 8); upper.setStretchFactor(2, 2)
        upper.setSizes([240, 860, 240])

        self.detail_tabs = QTabWidget()
        self.references = QTableWidget(0, 5)
        self.references.setHorizontalHeaderLabels([tr("documents.reference"), tr("documents.match"),
            tr("documents.conversation"), tr("documents.line"), tr("documents.message")])
        self._configure_table(self.references)
        self.findings = QTableWidget(0, 3)
        self.findings.setHorizontalHeaderLabels([tr("documents.finding"), tr("documents.review"), tr("documents.relevance")])
        self._configure_table(self.findings)
        self.extracted = self._plain_view()
        self.detail_tabs.addTab(self.references, tr("documents.references"))
        self.detail_tabs.addTab(self.extracted, tr("documents.extracted_text"))
        self.detail_tabs.addTab(self.findings, tr("documents.linked_findings"))
        outer.addWidget(upper); outer.addWidget(self.detail_tabs)
        outer.setStretchFactor(0, 6); outer.setStretchFactor(1, 2)
        root.addWidget(outer, 1)
        self.state = QLabel(tr("documents.ready")); self.state.setObjectName("analysisState"); self.state.setWordWrap(True)
        self.progress = QProgressBar(); self.progress.setRange(0, 0); self.progress.setTextVisible(False); self.progress.hide()
        root.addWidget(self.state); root.addWidget(self.progress)

        self.query.textChanged.connect(self._apply_filter)
        self.format_filter.currentIndexChanged.connect(self._apply_filter)
        self.refresh_button.clicked.connect(self.refresh_view)
        self.inventory.itemSelectionChanged.connect(self._selection_changed)
        self.inspect_button.clicked.connect(self.inspect_selected)
        self.cancel_button.clicked.connect(self.cancel_inspection)
        self.page_spin.valueChanged.connect(self._render_pdf)
        self.zoom_spin.valueChanged.connect(self._render_pdf)
        self.document_selector.currentIndexChanged.connect(self._select_document_section)
        self.history.currentIndexChanged.connect(self._select_history)
        self.references.cellDoubleClicked.connect(self._open_message_reference)

    @staticmethod
    def _plain_view():
        view = QPlainTextEdit(); view.setReadOnly(True)
        view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        view.setMinimumWidth(0)
        return view

    @staticmethod
    def _configure_table(table):
        configure_read_only_table(table)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setAlternatingRowColors(True)
        table.setSortingEnabled(False)
        table.setWordWrap(False)
        table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.verticalHeader().hide()
        table.horizontalHeader().setStretchLastSection(True)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)

    def _fill_format_filter(self):
        self.format_filter.addItem(tr("documents.all_formats"), "")
        for kind in DocumentFormat:
            if kind is not DocumentFormat.UNKNOWN:
                self.format_filter.addItem(kind.value, kind.value)

    def get_context(self):
        case_id = self._context.case_id
        if case_id is not None:
            try:
                case_id = int(case_id)
            except (TypeError, ValueError):
                pass
        return {"case_id": case_id, "evidence_id": self._context.evidence_id,
            "work_copy_id": self._context.work_copy_id, "analysis_id": self._context.analysis_id,
            "intelligence_run_id": self._context.intelligence_run_id,
            "conversation_id": self._context.conversation_id,
            "period_start": self._context.period_start, "period_end": self._context.period_end}

    def apply_context(self, context):
        context = context or {}
        id_fields = ("case_id", "evidence_id", "work_copy_id", "analysis_id",
                     "intelligence_run_id", "conversation_id")
        values = self.get_context()
        values = {field: _canonical_id(values.get(field)) if field in id_fields else values.get(field)
                  for field in (*id_fields, "period_start", "period_end")}
        old = dict(values)
        for field in ("case_id", "evidence_id", "work_copy_id", "analysis_id",
                      "intelligence_run_id", "conversation_id", "period_start", "period_end"):
            if field in context:
                values[field] = (_canonical_id(context[field]) if field in id_fields
                                 else context[field])
        if values["case_id"] != old["case_id"]:
            for field in ("evidence_id", "work_copy_id", "analysis_id", "intelligence_run_id", "conversation_id"):
                if field not in context: values[field] = None
        elif values["evidence_id"] != old["evidence_id"]:
            for field in ("work_copy_id", "analysis_id", "intelligence_run_id", "conversation_id"):
                if field not in context: values[field] = None
        elif values["work_copy_id"] != old["work_copy_id"]:
            for field in ("analysis_id", "intelligence_run_id", "conversation_id"):
                if field not in context: values[field] = None
        elif values["analysis_id"] != old["analysis_id"]:
            for field in ("intelligence_run_id", "conversation_id"):
                if field not in context: values[field] = None
        revision = context.get("context_revision", self._context.revision + 1)
        self._context = InvestigationContext(**values, revision=int(revision))
        self._invalidate_if_context_changed(old)
        self._refresh_context_label()
        self.context_changed.emit(self.get_context())

    def refresh_view(self):
        self._refresh_context_label()
        try:
            records = self.document_service.list_document_inventory(self._context)
        except (TypeError, ValueError):
            records = ()
        self._records = {record.attachment_id: record for record in records}
        try:
            self._unresolved_references = self.document_service.list_unresolved_references(self._context)
        except (AttributeError, TypeError, ValueError):
            self._unresolved_references = ()
        current_id = self._selected_attachment_id
        self.inventory.setSortingEnabled(False)
        self.inventory.setRowCount(0)
        for record in records:
            row = self.inventory.rowCount(); self.inventory.insertRow(row)
            values = (record.original_name, _display_document_type(record.original_name), str(record.size_bytes or 0),
                      _status_label(record.availability), record.sha256 or "")
            for column, value in enumerate(values):
                item = make_table_item_read_only(QTableWidgetItem(value))
                item.setToolTip(value)
                if column == 0: item.setData(Qt.ItemDataRole.UserRole, record.attachment_id)
                self.inventory.setItem(row, column, item)
        if current_id:
            for row in range(self.inventory.rowCount()):
                item = self.inventory.item(row, 0)
                if item and item.data(Qt.ItemDataRole.UserRole) == current_id:
                    self.inventory.selectRow(row); break
        self._apply_filter()
        self.state.setText(tr("documents.inventory_count", count=len(records)))

    def select_attachments(self, attachment_ids):
        candidates = tuple(dict.fromkeys(attachment_ids or ()))
        if len(candidates) != 1:
            return False
        attachment_id = candidates[0]
        for row in range(self.inventory.rowCount()):
            item = self.inventory.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == attachment_id:
                self.inventory.selectRow(row)
                self.inventory.scrollToItem(item)
                self.detail_tabs.setCurrentWidget(self.references)
                return True
        return False

    def _refresh_context_label(self):
        values = self.get_context()
        self.context_label.setText(tr("documents.context", case=values["case_id"] or "—",
            evidence=values["evidence_id"] or "—", analysis=values["analysis_id"] or "—"))

    def _invalidate_if_context_changed(self, old):
        current = self.get_context()
        current = {field: _canonical_id(current.get(field)) for field in
                   ("case_id", "evidence_id", "work_copy_id", "analysis_id")}
        if any(old.get(field) != current.get(field) for field in
               ("case_id", "evidence_id", "work_copy_id", "analysis_id")):
            self._selected_attachment_id = None; self._payload = None; self._viewer_result = None
            self._analyses.clear(); self.inventory.clearSelection()
            self.inspector.clear(); self.extracted.clear(); self._clear_viewer()
            if self._active_operation_id:
                self.operations.request_cancel(self._active_operation_id)

    def _selection_changed(self):
        rows = self.inventory.selectionModel().selectedRows()
        item = self.inventory.item(rows[0].row(), 0) if rows else None
        attachment_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        if attachment_id != self._selected_attachment_id:
            self._selected_attachment_id = attachment_id
            self._payload = None; self._viewer_result = None
            self._clear_viewer()
            record = self._records.get(attachment_id)
            if record:
                self._show_unanalyzed_state(record)
        self._populate_inspector()

    def _show_unanalyzed_state(self, record):
        format_name = _declared_format(record.original_name)
        index = {"PDF": 0, "DOCX": 1, "XLSX": 2, "PPTX": 3,
                 "TXT": 4, "CSV": 5}.get(format_name, 4)
        self.viewer_stack.setCurrentIndex(index)
        message = tr("documents.select_analyze")
        if index == 0:
            self.pdf_image.setText(message)
        else:
            self.viewer_stack.widget(index).setPlainText(message)
        self.state.setText(message)

    def _apply_filter(self):
        query = self.query.text().casefold().strip()
        selected_format = self.format_filter.currentData()
        for row in range(self.inventory.rowCount()):
            item = self.inventory.item(row, 0)
            attachment_id = item.data(Qt.ItemDataRole.UserRole) if item else None
            record = self._records.get(attachment_id)
            searchable = record.original_name if record else ""
            analysis = self._analyses.get(attachment_id)
            if analysis:
                searchable += " " + analysis.extracted_text
            format_ok = not selected_format or record is not None and _declared_format(record.original_name) == selected_format
            query_ok = not query or query in searchable.casefold()
            self.inventory.setRowHidden(row, not (format_ok and query_ok))

    def _populate_inspector(self):
        record = self._records.get(self._selected_attachment_id)
        if not record:
            self.inspector.clear(); self._populate_reference_table((), self._unresolved_references)
            self.findings.setRowCount(0)
            self.history.clear(); self.history.addItem(tr("documents.history_empty"), None)
            self.inspect_button.setEnabled(False)
            return
        self.inspect_button.setEnabled(not self._active_operation_id)
        refs = record.references
        lines = [f"{tr('common.file')}: {record.original_name}",
            f"attachment_id: {record.attachment_id}", f"SHA-256: {record.sha256 or '—'}",
            f"{tr('common.size')}: {record.size_bytes or 0}",
            f"{tr('common.status')}: {record.availability}",
            f"{tr('documents.references')}: {len(refs)}"]
        analysis = self._analyses.get(record.attachment_id)
        self.inspector.setPlainText(self._technical_details(analysis) if analysis
                                    else "\n".join(lines))
        self._populate_reference_table(refs, self._unresolved_references)
        try:
            findings = self.multimedia_service.list_linked_findings(
                analysis_id=record.analysis_id, attachment_id=record.attachment_id)
        except Exception:
            findings = ()
        self.findings.setRowCount(0)
        for finding in findings:
            row = self.findings.rowCount(); self.findings.insertRow(row)
            for column, value in enumerate((finding.get("title"), finding.get("review_status"), finding.get("relevance"))):
                self.findings.setItem(row, column, make_table_item_read_only(QTableWidgetItem(str(value or "—"))))
        self._refresh_history()

    def _populate_reference_table(self, references, unresolved):
        self.references.setRowCount(0)
        for reference in references:
            values = (reference.declared_name, _match_label(reference.match_status),
                reference.conversation_title or "—",
                f"{reference.line_start or '—'}–{reference.line_end or '—'}",
                reference.message_text or "")
            context = {"case_id": reference.case_id, "evidence_id": reference.evidence_id,
                "work_copy_id": reference.work_copy_id, "analysis_id": reference.analysis_id,
                "conversation_id": reference.conversation_id, "message_id": reference.message_id}
            self._insert_reference_row(values, context)
        for reference in unresolved:
            values = (reference.get("declared_name"), _match_label(reference.get("match_status")),
                reference.get("conversation_title") or "—",
                f"{reference.get('line_start') or '—'}–{reference.get('line_end') or '—'}",
                reference.get("text_original") or "")
            context = {"case_id": self._context.case_id, "evidence_id": self._context.evidence_id,
                "work_copy_id": self._context.work_copy_id, "analysis_id": reference.get("analysis_id"),
                "conversation_id": reference.get("conversation_id"),
                "message_id": reference.get("message_id")}
            self._insert_reference_row(values, context)

    def _insert_reference_row(self, values, context):
        row = self.references.rowCount(); self.references.insertRow(row)
        for column, value in enumerate(values):
            item = make_table_item_read_only(QTableWidgetItem(str(value or "—"))); item.setToolTip(str(value or "—"))
            if column == 0:
                item.setData(Qt.ItemDataRole.UserRole, context)
            self.references.setItem(row, column, item)

    def _refresh_history(self):
        attachment_id = self._selected_attachment_id
        self.history.blockSignals(True); self.history.clear()
        if not attachment_id:
            self.history.addItem(tr("documents.history_empty"), None)
        else:
            try: rows = self.document_service.list_history(self._context, attachment_id)
            except (TypeError, ValueError): rows = ()
            if not rows: self.history.addItem(tr("documents.history_empty"), None)
            for item in rows:
                label = f"{item['created_at_utc']} · {item['detected_format']} · {_status_label(item['status'])} · {item['source_sha256'][:12]}"
                self.history.addItem(label, item)
            self.history.setCurrentIndex(-1)
        self.history.blockSignals(False)

    def inspect_selected(self):
        attachment_id = self._selected_attachment_id
        if not attachment_id or self._active_operation_id:
            return
        actor, accepted = QInputDialog.getText(self, tr("documents.operator_title"),
            tr("documents.operator_prompt"))
        if not accepted or not actor.strip():
            return
        context = self._context
        submission = self.document_service.submit_viewer_inspection(
            self.operations, context, attachment_id, actor=actor.strip(),
            owner_id=self.operation_owner_id)
        if submission.started:
            self._active_operation_id = submission.operation_id
            self.inspect_button.setEnabled(False); self.cancel_button.setEnabled(True)
            self.progress.show(); self.state.setText(tr("documents.inspecting"))
        else:
            self.state.setText(tr("documents.operation_not_started", reason=submission.reason or submission.status.value))

    def cancel_inspection(self):
        if self._active_operation_id:
            self.operations.request_cancel(self._active_operation_id)
            self.state.setText(tr("documents.cancelling"))

    def _operation_completed(self, result):
        if result.owner_id != self.operation_owner_id:
            return
        if result.operation_id != self._active_operation_id:
            return
        self._active_operation_id = None; self.progress.hide(); self.cancel_button.setEnabled(False)
        self.inspect_button.setEnabled(bool(self._selected_attachment_id))
        if (result.state.value != "SUCCEEDED" or not self.document_service.result_matches_context(
                result, context=self._context, owner_id=self.operation_owner_id,
                attachment_id=self._selected_attachment_id)):
            self._payload = None; self._viewer_result = None
            self.state.setText(tr("documents.result_obsolete") if result.state.value == "SUCCEEDED"
                               else tr("documents.operation_failed", reason=result.error_code or result.state.value))
            return
        if not isinstance(result.value, DocumentViewerData):
            self.state.setText(tr("documents.operation_failed", reason="INVALID_RESULT")); return
        self._viewer_result = result.value
        self._payload = result.value.verified_payload
        analysis = result.value.analysis
        self._analyses[analysis.attachment_id] = analysis
        self._show_analysis(analysis)
        self._apply_filter(); self._populate_inspector(); self._refresh_history()
        self.state.setText(_analysis_state_message(analysis.status))

    def _show_analysis(self, analysis):
        self.document_selector.blockSignals(True); self.document_selector.clear()
        sections = analysis.text_sections
        for key, _text in sections:
            self.document_selector.addItem(key, key)
        self.document_selector.blockSignals(False)
        tables_text = "\n\n".join(" | ".join(row) for row in analysis.tables)
        status_message = _status_label(analysis.status)
        content_available = analysis.status in {
            DocumentStatus.ANALYZED, DocumentStatus.PARTIAL,
            DocumentStatus.NO_EXTRACTABLE_TEXT}

        def view_text(content):
            if not content_available:
                return status_message
            if not content:
                return _status_label(DocumentStatus.NO_EXTRACTABLE_TEXT)
            return content

        self.extracted.setPlainText(view_text(analysis.extracted_text))
        self.docx_view.setPlainText(view_text(
            analysis.extracted_text + ("\n\n" + tables_text if tables_text else "")))
        self.xlsx_view.setPlainText(view_text(
            analysis.text_sections[0][1] if analysis.text_sections else ""))
        self.pptx_view.setPlainText(view_text(
            analysis.text_sections[0][1] if analysis.text_sections else ""))
        self.txt_view.setPlainText(view_text(analysis.extracted_text))
        self.csv_view.setPlainText(view_text(
            "\n".join("\t".join(row) for row in analysis.tables) or analysis.extracted_text))
        page_count = max(1, int(dict(analysis.metadata).get("pages_detected", len(sections)) or 1))
        self.page_spin.setMaximum(page_count)
        self.page_spin.setValue(1)
        self.document_selector.setVisible(analysis.detected_format in {DocumentFormat.XLSX, DocumentFormat.PPTX})
        pdf_renderable = (analysis.detected_format is DocumentFormat.PDF and
            analysis.status in {DocumentStatus.ANALYZED, DocumentStatus.PARTIAL,
                                DocumentStatus.NO_EXTRACTABLE_TEXT})
        self.page_spin.setVisible(pdf_renderable)
        self.page_label.setVisible(pdf_renderable)
        self.zoom_spin.setVisible(pdf_renderable)
        self.zoom_label.setVisible(pdf_renderable)
        stack_index = {DocumentFormat.PDF: 0, DocumentFormat.DOCX: 1,
            DocumentFormat.XLSX: 2, DocumentFormat.PPTX: 3,
            DocumentFormat.TXT: 4, DocumentFormat.CSV: 5}.get(analysis.detected_format, 4)
        self.viewer_stack.setCurrentIndex(stack_index)
        if pdf_renderable:
            self.page_label.setText(tr("documents.page_count", current=1, total=page_count))
            if self._payload:
                self._render_pdf()
            else:
                self.pdf_image.setPixmap(QPixmap())
                self.pdf_image.setText(tr("documents.select_analyze"))
        elif analysis.detected_format is DocumentFormat.PDF:
            self.pdf_image.setPixmap(QPixmap())
            self.pdf_image.setText(status_message)
        self.inspector.setPlainText(self._technical_details(analysis))
        self.state.setText(_analysis_state_message(analysis.status))

    def _technical_details(self, analysis):
        lines = [f"{tr('common.file')}: {analysis.original_name}",
            f"{tr('documents.format')}: {analysis.detected_format.value}",
            f"{tr('common.status')}: {_status_label(analysis.status)}",
            f"SHA-256: {analysis.source_sha256}",
            f"{tr('common.size')}: {analysis.size_bytes}",
            f"{tr('documents.parser_version')}: {analysis.analyzer_version}"]
        lines.extend(f"{key}: {value}" for key, value in analysis.metadata)
        lines.extend(f"{tr('documents.warning')}: {value}" for value in analysis.warnings)
        lines.extend(f"{tr('documents.limitation')}: {value}" for value in analysis.limitations)
        return "\n".join(lines)

    def _select_document_section(self, index):
        if index < 0 or not self._viewer_result: return
        analysis = self._viewer_result.analysis
        key = self.document_selector.itemData(index)
        text = next((value for section, value in analysis.text_sections if section == key), "")
        if analysis.detected_format is DocumentFormat.XLSX: self.xlsx_view.setPlainText(text)
        elif analysis.detected_format is DocumentFormat.PPTX: self.pptx_view.setPlainText(text)

    def _render_pdf(self, *_):
        if not self._payload or not self._viewer_result or self._viewer_result.analysis.detected_format is not DocumentFormat.PDF:
            return
        try:
            image = render_pdf_page(self._payload, self.page_spin.value() - 1,
                max_dimension=2048, max_pixels=8_000_000)
            scale = min(self.zoom_spin.value() / 100,
                (8_000_000 / max(1, image.width() * image.height())) ** 0.5,
                4096 / max(1, image.width(), image.height()))
            size = QSize(max(1, round(image.width() * scale)),
                         max(1, round(image.height() * scale)))
            scaled = image.scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                                  Qt.TransformationMode.SmoothTransformation)
            pixmap = QPixmap.fromImage(scaled)
            if scaled.isNull() or pixmap.isNull():
                raise ValueError("Qt could not create the document page pixmap.")
            self.pdf_image.setPixmap(pixmap)
            self.pdf_image.resize(pixmap.size())
            self.pdf_page.resize(pixmap.size())
            self.page_label.setText(tr("documents.page_count", current=self.page_spin.value(),
                total=self.page_spin.maximum()))
        except (ValueError, RuntimeError):
            self.pdf_image.setPixmap(QPixmap())
            self.pdf_image.setText(tr("documents.pdf_render_failed"))
            self.state.setText(tr("documents.pdf_render_failed"))

    def _select_history(self, index):
        row = self.history.itemData(index)
        if not row: return
        try:
            import json
            text_sections = tuple(tuple(item) for item in json.loads(row["text_sections_json"]))
            analysis = DocumentAnalysis(case_id=row["case_id"], evidence_id=row["evidence_id"],
                work_copy_id=row["work_copy_id"], analysis_id=row["analysis_id"],
                attachment_id=row["attachment_id"], original_name=self._records[row["attachment_id"]].original_name,
                member_path=self._records[row["attachment_id"]].original_name,
                declared_extension=self._records[row["attachment_id"]].original_name.rsplit(".", 1)[-1].lower(),
                detected_format=DocumentFormat(row["detected_format"]), source_sha256=row["source_sha256"],
                size_bytes=self._records[row["attachment_id"]].size_bytes or 0,
                status=DocumentStatus(row["status"]), analyzer_version=row["analyzer_version"],
                extracted_text="\n\n".join(text for _section, text in text_sections),
                metadata=tuple(tuple(item) for item in json.loads(row["metadata_json"])),
                text_sections=text_sections,
                tables=tuple(tuple(item) for item in json.loads(row["tables_json"])),
                warnings=tuple(json.loads(row["warnings_json"])),
                limitations=tuple(json.loads(row["limitations_json"])))
            if row["source_sha256"] != (self._records.get(row["attachment_id"]).sha256
                                         if self._records.get(row["attachment_id"]) else None):
                self.state.setText(tr("documents.history_source_mismatch"))
                return
            self._analyses[analysis.attachment_id] = analysis
            self._viewer_result = (DocumentViewerData(analysis, self._payload)
                if self._payload else None)
            self._show_analysis(analysis)
            self.state.setText(_analysis_state_message(analysis.status))
            self.inspector.setPlainText(self._technical_details(analysis) + "\n"
                + f"{tr('documents.analyzed_at')}: {row['created_at_utc']}\n"
                + f"{tr('common.investigator')}: {row['actor']}")
        except (KeyError, TypeError, ValueError):
            self.state.setText(tr("documents.history_unavailable"))

    def _open_message_reference(self, row, _column):
        item = self.references.item(row, 0)
        context = item.data(Qt.ItemDataRole.UserRole) if item else None
        if context and context.get("message_id"):
            self.message_reference_requested.emit(context)

    def _clear_viewer(self):
        self._payload = None; self._viewer_result = None
        self.pdf_image.setPixmap(QPixmap()); self.pdf_image.setText(tr("documents.not_inspected"))
        self.pdf_image.setMinimumSize(320, 120); self.pdf_image.setMaximumSize(16777215, 16777215)
        self.pdf_page.resize(320, 120)
        for control in (self.document_selector, self.page_spin, self.zoom_spin,
                        self.page_label, self.zoom_label):
            control.hide()
        for view in (self.docx_view, self.xlsx_view, self.pptx_view, self.txt_view, self.csv_view, self.extracted):
            view.clear()

    def set_theme(self, theme):
        self._theme = "dark" if theme == "dark" else "light"


def _declared_format(name):
    suffix = name.rsplit(".", 1)[-1].upper() if "." in name else ""
    return {"DOC": "DOCX", "XLS": "XLSX"}.get(suffix, suffix)


def _canonical_id(value):
    return None if value in (None, "") else str(value)


def _status_label(status):
    value = getattr(status, "value", status)
    value = {"AMBIGUOUS_MATCH": "AMBIGUOUS_ASSOCIATION",
             "REFERENCED_MISSING": "MISSING"}.get(str(value), str(value))
    key = f"documents.status.{str(value).casefold()}"
    translated = tr(key)
    return str(value) if translated == key else translated


def _display_document_type(name):
    suffix = name.rsplit(".", 1)[-1].upper() if "." in name else ""
    return suffix if suffix in {"PDF", "DOC", "DOCX", "XLS", "XLSX", "PPT", "PPTX", "TXT", "CSV"} else "DOCUMENT"


def _match_label(status):
    value = str(getattr(status, "value", status) or "")
    key = {"EXACT_NAME_MATCH": "documents.match.exact",
           "AMBIGUOUS_MATCH": "documents.match.ambiguous",
           "REFERENCED_MISSING": "documents.match.missing"}.get(value)
    return tr(key) if key else _status_label(value)


def _analysis_state_message(status):
    if status in {DocumentStatus.ANALYZED, DocumentStatus.PARTIAL}:
        return tr("documents.analysis_complete", status=_status_label(status))
    return _status_label(status)
