"""Report generation and package integrity UI."""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QSizePolicy
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QTextEdit,
    QVBoxLayout, QWidget)

from elowen.reports.report_engine import ReportEngine
from elowen.ui.language_manager import get_language_manager, tr
from elowen.ui.notifications import show_async_notification
from elowen.ui.task_runner import connect_operation_results


class ReportsPage(QWidget):
    context_changed = Signal(object)
    def __init__(self, case_manager, evidence_manager, work_copy_manager, task_runner, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.db_path = case_manager.db_path
        self.engine = ReportEngine(self.db_path, evidence_manager.storage_dir, work_copy_manager.storage_dir)
        self.runner = task_runner
        self.operation_owner_id = f"reports:{id(self)}"
        self._result_router = connect_operation_results(self.runner, self.operation_owner_id,
            self._task_succeeded, self._task_failed, lambda _key: None, self)
        self._build()
        self.refresh_cases()

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        title = QLabel(tr("reports.title")); title.setObjectName("pageTitle")
        subtitle = QLabel(tr("reports.subtitle")); subtitle.setWordWrap(True); subtitle.setObjectName("subtitle")
        layout.addWidget(title); layout.addWidget(subtitle)
        form_panel = QFrame(); form_panel.setObjectName("reportGroup")
        form = QFormLayout(form_panel)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setContentsMargins(14, 12, 14, 12)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(9)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.case_box = QComboBox(); self.evidence_box = QComboBox(); self.analysis_box = QComboBox(); self.run_box = QComboBox()
        for box in (self.case_box, self.evidence_box, self.analysis_box, self.run_box):
            box.setMinimumWidth(0)
            box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.case_box.currentIndexChanged.connect(self._case_changed)
        self.evidence_box.currentIndexChanged.connect(self._evidence_changed)
        self.analysis_box.currentIndexChanged.connect(self._analysis_changed)
        self.run_box.currentIndexChanged.connect(self._run_changed)
        for selector in (self.case_box, self.evidence_box, self.analysis_box, self.run_box):
            selector.currentIndexChanged.connect(lambda *_: self.context_changed.emit(self.get_context()))
        form.addRow(tr("reports.case"), self.case_box); form.addRow(tr("reports.evidence"), self.evidence_box)
        form.addRow(tr("reports.analysis"), self.analysis_box); form.addRow(tr("reports.eie_run"), self.run_box)
        layout.addWidget(form_panel)
        self.operator = QLineEdit(); self.operator.setPlaceholderText(tr("reports.operator"))
        self.conclusion = QTextEdit(); self.conclusion.setPlaceholderText(tr("reports.conclusion")); self.conclusion.setMaximumHeight(86)
        form.addRow(tr("reports.operator"), self.operator); form.addRow(tr("reports.conclusion"), self.conclusion)
        self.message_label = QLabel(tr("reports.message_selection")); self.message_label.setWordWrap(True)
        self.message_list = QListWidget(); self.message_list.setMinimumHeight(72); self.message_list.setMaximumHeight(130)
        selection_panel = QFrame(); selection_panel.setObjectName("reportGroup")
        selection_layout = QVBoxLayout(selection_panel)
        selection_layout.setContentsMargins(14, 12, 14, 12)
        selection_layout.setSpacing(7)
        selection_layout.addWidget(self.message_label); selection_layout.addWidget(self.message_list)
        self.media_derivative_label = QLabel(tr("reports.media_derivative_selection")); self.media_derivative_label.setWordWrap(True)
        self.media_derivative_list = QListWidget(); self.media_derivative_list.setMinimumHeight(52); self.media_derivative_list.setMaximumHeight(96)
        selection_layout.addWidget(self.media_derivative_label); selection_layout.addWidget(self.media_derivative_list)
        layout.addWidget(selection_panel)
        actions = QHBoxLayout()
        self.generate_button = QPushButton(tr("reports.generate")); self.generate_button.setObjectName("primaryAction")
        self.verify_button = QPushButton(tr("reports.verify"))
        self.generate_button.clicked.connect(self.generate_report); self.verify_button.clicked.connect(self.verify_report)
        actions.addWidget(self.generate_button); actions.addWidget(self.verify_button); actions.addStretch()
        layout.addLayout(actions)
        self.status = QLabel(tr("reports.select")); self.status.setObjectName("analysisState"); self.status.setWordWrap(True); self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status.setMinimumWidth(0); self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.status)

    def get_context(self):
        return {"case_id":self.case_box.currentData(), "evidence_id":self.evidence_box.currentData(),
            "analysis_id":self.analysis_box.currentData(), "intelligence_run_id":self.run_box.currentData(),
            "work_copy_id":None, "conversation_id":None}

    def apply_context(self, context):
        context = context or {}
        if "case_id" in context:
            case_id = context.get("case_id")
            index = self.case_box.findData(case_id)
            if index < 0 and case_id is not None:
                index = next((i for i in range(self.case_box.count())
                    if str(self.case_box.itemData(i)) == str(case_id)), -1)
            if index >= 0 and index != self.case_box.currentIndex():
                self.case_box.setCurrentIndex(index)
            elif index < 0:
                self.case_box.setCurrentIndex(-1)
        for name, selector in (("evidence_id", self.evidence_box), ("analysis_id", self.analysis_box)):
            if name in context:
                value = context.get(name)
                index = selector.findData(value)
                if index < 0 and value is not None:
                    index = next((i for i in range(selector.count())
                        if str(selector.itemData(i)) == str(value)), -1)
                if index < 0 and value is None:
                    index = selector.findData(None)
                if index >= 0 and index != selector.currentIndex():
                    selector.setCurrentIndex(index)
                elif index < 0:
                    selector.setCurrentIndex(-1)
        if "analysis_id" in context or "intelligence_run_id" in context:
            # A persisted EIE run can appear without an analysis-selector change
            # (for example, immediately after EIE completes). Refresh its child
            # inventory before resolving the requested stable run ID.
            self._analysis_changed()
        if "intelligence_run_id" in context:
            value = context.get("intelligence_run_id")
            index = self.run_box.findData(value)
            if index < 0 and value is not None:
                index = next((i for i in range(self.run_box.count())
                    if str(self.run_box.itemData(i)) == str(value)), -1)
            if index < 0 and value is None:
                index = self.run_box.findData(None)
            if index >= 0 and index != self.run_box.currentIndex():
                self.run_box.setCurrentIndex(index)
            elif index < 0:
                self.run_box.setCurrentIndex(-1)

    def refresh_view(self):
        self.refresh_cases()

    def refresh_cases(self):
        current = self.case_box.currentData()
        self.case_box.blockSignals(True); self.case_box.clear()
        for row in self.engine.list_cases(): self.case_box.addItem(f"{row['case_number']} — {row['name']}", row["id"])
        index = self.case_box.findData(current)
        self.case_box.setCurrentIndex(index if index >= 0 else (0 if self.case_box.count() else -1))
        self.case_box.blockSignals(False); self._case_changed()

    def _case_changed(self, *_):
        case_id = self.case_box.currentData(); current = self.evidence_box.currentData()
        self.evidence_box.blockSignals(True); self.evidence_box.clear()
        for row in self.engine.list_evidences(case_id) if case_id is not None else []: self.evidence_box.addItem(row["filename"], row["id"])
        index = self.evidence_box.findData(current); self.evidence_box.setCurrentIndex(index if index >= 0 else (0 if self.evidence_box.count() else -1))
        self.evidence_box.blockSignals(False); self._evidence_changed()

    def _evidence_changed(self, *_):
        current = self.analysis_box.currentData(); self.analysis_box.clear()
        case_id, evidence_id = self.case_box.currentData(), self.evidence_box.currentData()
        for row in self.engine.list_analyses(case_id, evidence_id) if case_id is not None and evidence_id else []:
            self.analysis_box.addItem(f"{row['status']} · {row['parser']} · {row['started_at_utc']}", row["id"])
        index = self.analysis_box.findData(current); self.analysis_box.setCurrentIndex(index if index >= 0 else (0 if self.analysis_box.count() else -1))
        self._analysis_changed()

    def _analysis_changed(self, *_):
        current = self.run_box.currentData(); self.run_box.clear(); analysis_id = self.analysis_box.currentData()
        for row in self.engine.list_intelligence_runs(analysis_id) if analysis_id else []:
            self.run_box.addItem(f"{row['status']} · {row['result_hash_version'] or 'sin versión'} · {row['started_at_utc']}", row["id"])
        index = self.run_box.findData(current); self.run_box.setCurrentIndex(index if index >= 0 else (0 if self.run_box.count() else -1))
        self.generate_button.setEnabled(self.run_box.currentData() is not None)
        self._run_changed()
        if self.run_box.currentData() is None: self.status.setText(tr("reports.select"))

    def _run_changed(self, *_):
        self.generate_button.setEnabled(self.run_box.currentData() is not None)
        self._refresh_message_choices()
        self._refresh_media_derivative_choices()

    def _refresh_message_choices(self):
        self.message_list.clear()
        analysis_id, run_id = self.analysis_box.currentData(), self.run_box.currentData()
        if not analysis_id or not run_id: return
        for row in self.engine.list_messages(analysis_id, run_id):
            item=QListWidgetItem(row["label"])
            item.setData(Qt.ItemDataRole.UserRole,row["id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.message_list.addItem(item)

    def _refresh_media_derivative_choices(self):
        self.media_derivative_list.clear()
        analysis_id, run_id = self.analysis_box.currentData(), self.run_box.currentData()
        if not analysis_id or not run_id: return
        for row in self.engine.list_multimedia_artifacts(analysis_id, run_id):
            item = QListWidgetItem(tr("reports.media_derivative_item", name=row["original_name"],
                kind=row["artifact_type"], sequence=row["sequence"]))
            item.setData(Qt.ItemDataRole.UserRole, row["id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.media_derivative_list.addItem(item)

    def generate_report(self):
        parent = QFileDialog.getExistingDirectory(self, tr("reports.output"))
        if not parent: return
        selection = (self.case_box.currentData(), self.evidence_box.currentData(), self.analysis_box.currentData(), self.run_box.currentData())
        actor, conclusion = self.operator.text(), self.conclusion.toPlainText()
        selected_messages=[self.message_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.message_list.count())
            if self.message_list.item(i).checkState()==Qt.CheckState.Checked]
        selected_media=[self.media_derivative_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.media_derivative_list.count())
            if self.media_derivative_list.item(i).checkState()==Qt.CheckState.Checked]
        language=get_language_manager().current_language
        self.generate_button.setEnabled(False); self.status.setText(tr("reports.generating"))
        if not self.runner.start("report_generation", lambda: self.engine.generate(case_id=selection[0], evidence_id=selection[1], analysis_id=selection[2], intelligence_run_id=selection[3], output_parent=parent, actor=actor, conclusion=conclusion, language=language, selected_message_ids=selected_messages, selected_multimedia_artifact_ids=selected_media), component="ReportsPage", owner_id=self.operation_owner_id, context={"case_id":selection[0],"evidence_id":selection[1],"analysis_id":selection[2],"intelligence_run_id":selection[3]}):
            self.generate_button.setEnabled(True); self.status.setText(tr("reports.busy"))

    def verify_report(self):
        bundle = QFileDialog.getExistingDirectory(self, tr("reports.package"))
        if not bundle: return
        self.verify_button.setEnabled(False)
        if not self.runner.start("report_verification", lambda: self.engine.verify_bundle(Path(bundle)), component="ReportsPage", owner_id=self.operation_owner_id):
            self.verify_button.setEnabled(True); self.status.setText(tr("reports.busy"))

    def _task_succeeded(self, key, result):
        if key == "intelligence":
            self.refresh_cases()
            return
        if key == "report_generation":
            self.status.setText(f"{tr('reports.generated')}: {result['output_directory']}\nSHA-256 analítico: {result['analytical_reference_sha256']}\nSHA-256 manifiesto: {result['manifest_sha256']}")
        elif key == "report_verification":
            self.status.setText(f"{tr('reports.verified') if result['valid'] else tr('reports.invalid')}: {result}")
        self.generate_button.setEnabled(self.run_box.currentData() is not None); self.verify_button.setEnabled(True)

    def _task_failed(self, key, error):
        if key.startswith("report_"):
            self.status.setText(tr("reports.error"))
            show_async_notification(self, title=tr("reports.title"),
                summary=self.status.text(), details=error, severity="warning")
            self.generate_button.setEnabled(self.run_box.currentData() is not None); self.verify_button.setEnabled(True)
