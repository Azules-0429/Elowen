import json

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QHeaderView,
    QProgressBar,
)

from elowen.core.audit_manager import AuditManager
from elowen.ui.language_manager import tr
from elowen.ui.table_utils import make_table_item_read_only
from elowen.ui.task_runner import ForensicTaskRunner, connect_operation_results


class AuditPage(QWidget):
    context_changed = Signal(object)
    def __init__(
        self,
        audit_manager: AuditManager,
        case_manager=None,
        evidence_manager=None,
        task_runner=None,
        parent=None,
    ):
        super().__init__(parent)
        self.audit_manager = audit_manager
        self.case_manager = case_manager
        self.evidence_manager = evidence_manager
        self.task_runner = task_runner or ForensicTaskRunner(self)
        self._task_key = f"audit-verify-{id(self)}"
        self.operation_owner_id = f"audit:{id(self)}"
        self._result_router = connect_operation_results(self.task_runner, self.operation_owner_id,
            self._task_succeeded, self._task_failed, self._task_finished, self)
        self.events = []
        self._build_ui()
        self.refresh()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 26, 28, 24)
        layout.setSpacing(16)

        eyebrow = QLabel(f"{tr('common.workspace')} / {tr('nav.audit')}")
        eyebrow.setObjectName("breadcrumb")
        layout.addWidget(eyebrow)

        heading = QLabel(tr("audit.title"))
        heading.setObjectName("pageTitle")
        layout.addWidget(heading)
        subtitle = QLabel(tr("audit.subtitle"))
        subtitle.setObjectName("subtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        stats = QHBoxLayout()
        self.total_value = self._stat(stats, "audit.total")
        self.success_value = self._stat(stats, "audit.success")
        self.warning_value = self._stat(stats, "audit.warning")
        self.failure_value = self._stat(stats, "audit.failure")
        layout.addLayout(stats)

        filter_row = QHBoxLayout()
        self.case_filter = self._filter(filter_row, "audit.filter_case")
        self.evidence_filter = self._filter(filter_row, "audit.filter_evidence")
        self.operation_filter = self._filter(filter_row, "audit.filter_operation")
        self.outcome_filter = self._filter(filter_row, "audit.filter_outcome")
        for combo in (
            self.case_filter,
            self.evidence_filter,
            self.operation_filter,
            self.outcome_filter,
        ):
            combo.currentIndexChanged.connect(self.refresh_table)
            combo.currentIndexChanged.connect(lambda *_: self.context_changed.emit(self.get_context()))
        layout.addLayout(filter_row)

        self.chain_status = QLabel()
        self.chain_status.setObjectName("auditStatus")
        self.chain_status.setWordWrap(True)
        layout.addWidget(self.chain_status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels([
            tr("audit.utc"), tr("audit.case"), tr("audit.evidence"),
            tr("audit.operation"), tr("audit.operator"), tr("audit.result"),
            tr("audit.event_id"),
        ])
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.table.setColumnWidth(0, 175)
        self.table.setColumnWidth(1, 130)
        self.table.setColumnWidth(2, 130)
        self.table.setColumnWidth(3, 190)
        self.table.setColumnWidth(4, 150)
        self.table.setColumnWidth(5, 110)
        self.table.cellDoubleClicked.connect(self.show_event_details)
        layout.addWidget(self.table, 1)

        actions = QVBoxLayout()
        detail_actions = QHBoxLayout()
        export_actions = QHBoxLayout()
        self.details_button = QPushButton(tr("audit.details"))
        self.details_button.clicked.connect(self.show_selected_details)
        self.verify_button = QPushButton(tr("audit.verify"))
        self.verify_button.clicked.connect(self.verify_chain)
        self.json_button = QPushButton(tr("audit.export_json"))
        self.json_button.clicked.connect(lambda: self.export("json"))
        self.csv_button = QPushButton(tr("audit.export_csv"))
        self.csv_button.clicked.connect(lambda: self.export("csv"))
        self.checkpoint_button = QPushButton(tr("audit.checkpoint"))
        self.checkpoint_button.clicked.connect(self.export_checkpoint)
        detail_actions.addWidget(self.details_button)
        detail_actions.addWidget(self.verify_button)
        detail_actions.addStretch(1)
        export_actions.addWidget(self.json_button)
        export_actions.addWidget(self.csv_button)
        export_actions.addWidget(self.checkpoint_button)
        export_actions.addStretch(1)
        actions.addLayout(detail_actions)
        actions.addLayout(export_actions)
        layout.addLayout(actions)

    def _stat(self, layout, key):
        card = QFrame()
        card.setObjectName("card")
        box = QVBoxLayout(card)
        title = QLabel(tr(key))
        title.setObjectName("statTitle")
        title.setWordWrap(True)
        value = QLabel("0")
        value.setObjectName("statValue")
        box.addWidget(title)
        box.addWidget(value)
        layout.addWidget(card, 1)
        return value

    def _filter(self, layout, placeholder_key):
        combo = QComboBox()
        combo.setMinimumWidth(90)
        combo.setToolTip(tr(placeholder_key))
        layout.addWidget(combo, 1)
        return combo

    @staticmethod
    def _set_options(combo, placeholder, options, previous=None):
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(placeholder, None)
        for label, value in options:
            combo.addItem(label, value)
        index = combo.findData(previous)
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)

    def refresh(self):
        previous = [
            combo.currentData()
            for combo in (
                self.case_filter, self.evidence_filter,
                self.operation_filter, self.outcome_filter,
            )
        ]
        self.events = self.audit_manager.list_events()
        for key, outcome in (
            (self.total_value, None),
            (self.success_value, "SUCCESS"),
            (self.warning_value, "WARNING"),
            (self.failure_value, "FAILURE"),
        ):
            key.setText(str(
                len(self.events) if outcome is None else
                sum(event["outcome"] == outcome for event in self.events)
            ))

        case_ids = sorted(
            {event["case_id"] for event in self.events if event["case_id"] is not None}
        )
        if self.case_manager is not None:
            case_ids = sorted(set(case_ids) | {case["id"] for case in self.case_manager.list_cases()})
        evidence_ids = sorted(
            {event["evidence_id"] for event in self.events if event["evidence_id"]}
        )
        case_labels = {}
        if self.case_manager is not None:
            case_labels = {
                case["id"]: f"{case['case_number']} · {case['name']}"
                for case in self.case_manager.list_cases()
            }
        self._set_options(
            self.case_filter, tr("audit.filter_case"),
            [(case_labels.get(value, f"#{value}"), value) for value in case_ids],
            previous[0],
        )
        evidence_labels = {}
        if self.evidence_manager is not None and self.case_manager is not None:
            for case in self.case_manager.list_cases():
                for evidence in self.evidence_manager.list_evidences(case["id"]):
                    evidence_labels[evidence["id"]] = evidence["filename"]
        self._set_options(
            self.evidence_filter, tr("audit.filter_evidence"),
            [
                (f"{evidence_labels.get(value, tr('audit.unknown_evidence'))} · {value[:8]}", value)
                for value in evidence_ids
            ], previous[1],
        )
        self._set_options(
            self.operation_filter, tr("audit.filter_operation"),
            [(value, value) for value in sorted({e["event_type"] for e in self.events})],
            previous[2],
        )
        outcomes = [(value, value) for value in ("SUCCESS", "WARNING", "FAILURE")]
        self._set_options(
            self.outcome_filter, tr("audit.filter_outcome"), outcomes, previous[3],
        )
        self.refresh_table()

    def get_context(self):
        return {"case_id": self.case_filter.currentData(), "evidence_id": self.evidence_filter.currentData(),
            "work_copy_id": None, "analysis_id": None, "intelligence_run_id": None,
            "conversation_id": None}

    def apply_context(self, context):
        context = context or {}
        if "case_id" in context:
            index = self.case_filter.findData(context.get("case_id"))
            if index >= 0:
                self.case_filter.setCurrentIndex(index)
        if "evidence_id" in context:
            index = self.evidence_filter.findData(context.get("evidence_id"))
            if index >= 0:
                self.evidence_filter.setCurrentIndex(index)
        self.refresh_table()

    def refresh_view(self):
        self.refresh()

    def refresh_table(self, *_):
        filters = {
            "case_id": self.case_filter.currentData(),
            "evidence_id": self.evidence_filter.currentData(),
            "event_type": self.operation_filter.currentData(),
            "outcome": self.outcome_filter.currentData(),
        }
        events = self.audit_manager.list_events(**filters)
        case_labels = {}
        if self.case_manager is not None:
            case_labels = {
                case["id"]: f"{case['case_number']} · {case['name']}"
                for case in self.case_manager.list_cases()
            }
        evidence_labels = {}
        if self.evidence_manager is not None and self.case_manager is not None:
            for case in self.case_manager.list_cases():
                for evidence in self.evidence_manager.list_evidences(case["id"]):
                    evidence_labels[evidence["id"]] = evidence["filename"]
        self.table.setRowCount(len(events))
        for row, event in enumerate(events):
            values = [
                event["timestamp_utc"],
                "—" if event["case_id"] is None else case_labels.get(
                    event["case_id"], f"#{event['case_id']}"
                ),
                "—" if event["evidence_id"] is None else (
                    f"{evidence_labels.get(event['evidence_id'], '')} · "
                    f"{event['evidence_id'][:8]}"
                ),
                event["event_type"], event["actor"], event["outcome"],
                event["event_id"],
            ]
            for column, value in enumerate(values):
                item = make_table_item_read_only(QTableWidgetItem(str(value)))
                item.setToolTip(str(value))
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, event["event_id"])
                self.table.setItem(row, column, item)

    def selected_event(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        return self.audit_manager.get_event(
            item.data(Qt.ItemDataRole.UserRole)
        ) if item else None

    def show_selected_details(self):
        event = self.selected_event()
        if event:
            self._show_event(event)

    def show_event_details(self, row, _column):
        item = self.table.item(row, 0)
        if item:
            event = self.audit_manager.get_event(
                item.data(Qt.ItemDataRole.UserRole)
            )
            if event:
                self._show_event(event)

    def _show_event(self, event):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("audit.details"))
        dialog.resize(780, 560)
        layout = QVBoxLayout(dialog)
        text = QTextEdit()
        text.setReadOnly(True)
        text.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        text.setPlainText(json.dumps(event, ensure_ascii=False, indent=2))
        font = text.font()
        font.setFamily("Consolas")
        text.setFont(font)
        layout.addWidget(text)
        close = QPushButton(tr("common.close"))
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        dialog.exec()

    def verify_chain(self):
        if self._task_key in self.task_runner.active_tasks:
            return
        self.verify_button.setEnabled(False)
        self.progress.show()
        self.chain_status.setText(tr("workcopy.busy"))
        self.task_runner.start(self._task_key, self.audit_manager.verify_chain,
            component="AuditPage", owner_id=self.operation_owner_id)

    def _task_succeeded(self, key, result):
        if key != self._task_key:
            return
        state = tr("audit.chain_valid") if result["valid"] else tr("audit.chain_invalid")
        self.chain_status.setText(
            f"{state} · {result['events_checked']} · {result['head_hash']}"
        )
        self.chain_status.setProperty(
            "integrityState", "valid" if result["valid"] else "invalid"
        )
        self.chain_status.style().unpolish(self.chain_status)
        self.chain_status.style().polish(self.chain_status)

    def _task_failed(self, key, error):
        if key == self._task_key:
            self.chain_status.setText(error)

    def _task_finished(self, key):
        if key == self._task_key:
            self.verify_button.setEnabled(True)
            self.progress.hide()

    def _operator(self):
        name, accepted = QInputDialog.getText(
            self, tr("audit.operator"), tr("audit.operator_prompt")
        )
        return name.strip() if accepted and name.strip() else None

    def export(self, format):
        extension = "json" if format == "json" else "csv"
        path, _ = QFileDialog.getSaveFileName(
            self, tr("audit.export_title"), f"elowen-audit.{extension}",
            f"{extension.upper()} (*.{extension})",
        )
        if not path:
            return
        actor = self._operator()
        if not actor:
            return
        try:
            self.audit_manager.export_events(path, format, actor)
            self.refresh()
            QMessageBox.information(self, tr("audit.export_title"), tr("audit.exported"))
        except Exception as error:
            QMessageBox.critical(self, tr("common.error"), str(error))

    def export_checkpoint(self):
        path, _ = QFileDialog.getSaveFileName(
            self, tr("audit.checkpoint"), "elowen-audit-checkpoint.json",
            "JSON (*.json)",
        )
        if not path:
            return
        actor = self._operator()
        if not actor:
            return
        try:
            checkpoint = self.audit_manager.export_checkpoint(path, actor)
            self.refresh()
            QMessageBox.information(
                self, tr("audit.checkpoint"),
                f"{tr('audit.checkpoint_saved')}\n\n"
                f"{tr('audit.events_count')}: {checkpoint['event_count']}\n"
                f"{tr('audit.head_hash')}: {checkpoint['head_hash']}\n\n"
                f"{tr('audit.checkpoint_notice')}",
            )
        except Exception as error:
            QMessageBox.critical(self, tr("common.error"), str(error))
