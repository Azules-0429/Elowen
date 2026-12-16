"""Local analysis workflow and read-only result views."""

from contextlib import closing
import getpass
import json

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
    QLineEdit, QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QInputDialog, QMessageBox, QTextEdit, QDialog,
    QDialogButtonBox, QFormLayout, QProgressBar, QGridLayout,
    QSizePolicy, QToolButton, QFrame,
)

from elowen.core.analysis_manager import AnalysisManager
from elowen.database.connection import get_connection
from elowen.domain.contracts import WhatsAppAnalysisRequest
from elowen.ui.language_manager import get_language_manager, tr
from elowen.ui.notifications import show_async_notification
from elowen.ui.task_runner import ForensicTaskRunner, connect_operation_results
from elowen.ui.design.tokens import THEMES
from elowen.ui.table_utils import configure_read_only_table, make_table_item_read_only


INTEGRITY_STATUS_KEYS = {
    "VERIFIED": "integrity.verified",
    "MODIFIED": "integrity.modified",
    "MISSING": "integrity.missing",
    "ERROR": "integrity.error",
}
ANALYSIS_STATUS_KEYS = {
    "RUNNING": "analysis.status.RUNNING",
    "COMPLETED": "analysis.status.COMPLETED",
    "FAILED": "analysis.status.FAILED",
}


def _integrity_status_label(status):
    return tr(INTEGRITY_STATUS_KEYS.get(status, "integrity.unknown"))


def _analysis_status_label(status):
    return tr(ANALYSIS_STATUS_KEYS.get(status, "analysis.status.UNKNOWN"))


def connection_has_attachment(rows, message_id, referenced_message_ids=()):
    return (any(row["message_id"] == message_id for row in rows)
            or message_id in referenced_message_ids)


class AnalysisPage(QWidget):
    data_changed = Signal()
    context_changed = Signal(object)
    open_multimedia_requested = Signal(object, object, object)
    open_documents_requested = Signal(object)

    def __init__(self, case_manager, evidence_manager, work_copy_manager, task_runner, parent=None):
        super().__init__(parent)
        self.case_manager = case_manager
        self.evidence_manager = evidence_manager
        self.work_copy_manager = work_copy_manager
        self.task_runner = task_runner
        self.db_path = case_manager.db_path
        self.analysis_manager = AnalysisManager(self.db_path, evidence_manager.storage_dir,
                                                work_copy_manager.storage_dir)
        self.task_key = f"analysis-{id(self)}"
        self.operation_owner_id = f"analysis:{id(self)}"
        self.copy_task_key = f"analysis-copy-{id(self)}"
        self.copy_check_task_key = f"analysis-copy-check-{id(self)}"
        self._active_task = None
        self._copy_verified_id = None
        self._copy_verification_id = None
        self._copy_integrity_failed_id = None
        self._applying_context = False
        self.theme = "light"
        self._build()
        self.refresh_cases()
        self._result_router = connect_operation_results(task_runner, self.operation_owner_id,
            self._succeeded, self._failed, self._finished, self)

    def _build(self):
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(10)
        self.heading = QLabel(tr("analysis.title")); self.heading.setObjectName("pageTitle")
        self.subtitle = QLabel(tr("analysis.subtitle")); self.subtitle.setObjectName("subtitle")
        self.subtitle.setWordWrap(True)
        root.addWidget(self.heading); root.addWidget(self.subtitle)

        self.case_box = QComboBox(); self.evidence_box = QComboBox(); self.copy_box = QComboBox()
        for widget in (self.case_box, self.evidence_box, self.copy_box):
            widget.setMinimumWidth(0)
            widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        selector_grid=QGridLayout(); selector_grid.setHorizontalSpacing(12); selector_grid.setVerticalSpacing(5)
        selector_grid.addWidget(QLabel(tr("case.page_title")),0,0)
        selector_grid.addWidget(QLabel(tr("analysis.evidence")),0,1)
        selector_grid.addWidget(self.case_box,1,0)
        selector_grid.addWidget(self.evidence_box,1,1)
        selector_grid.addWidget(QLabel(tr("analysis.workcopy")),2,0)
        self.copy_status=QLabel(tr("analysis.no_workcopies")); self.copy_status.setObjectName("subtitle"); self.copy_status.setWordWrap(True)
        selector_grid.addWidget(self.copy_status,2,1)
        selector_grid.addWidget(self.copy_box,3,0)
        self.create_copy_button=QPushButton(tr("analysis.create_workcopy")); self.create_copy_button.clicked.connect(self._create_work_copy)
        selector_grid.addWidget(self.create_copy_button,3,1)
        self.verify_copy_button=QPushButton(tr("analysis.verify_workcopy")); self.verify_copy_button.clicked.connect(self._verify_selected_copy)
        selector_grid.addWidget(self.verify_copy_button,4,1)
        selector_grid.setColumnStretch(0,1); selector_grid.setColumnStretch(1,1)
        root.addLayout(selector_grid)

        self.run_button = QPushButton(tr("analysis.run")); self.run_button.clicked.connect(self._start_analysis)
        self.run_button.setObjectName("primaryAction")
        self.run_button.setMinimumHeight(38)
        self.run_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        action_grid=QGridLayout(); action_grid.setHorizontalSpacing(12)
        action_grid.addWidget(self.run_button,0,0)
        self.analysis_box=QComboBox(); self.analysis_box.setMinimumWidth(0); self.analysis_box.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        action_grid.addWidget(QLabel(tr("analysis.selected_run")),0,1)
        action_grid.addWidget(self.analysis_box,1,0)
        self.verify_button=QPushButton(tr("analysis.verify_provenance")); self.verify_button.clicked.connect(self._verify_provenance)
        action_grid.addWidget(self.verify_button,1,1)
        action_grid.setColumnStretch(0,1); action_grid.setColumnStretch(1,1)
        root.addLayout(action_grid)

        self.state_label=QLabel(tr("analysis.ready")); self.state_label.setWordWrap(True); self.state_label.setObjectName("analysisState")
        root.addWidget(self.state_label)

        self.settings_frame=QFrame(); self.settings_frame.setObjectName("analysisOptions")
        options=QGridLayout(self.settings_frame); options.setContentsMargins(8,6,8,6); options.setHorizontalSpacing(10); options.setVerticalSpacing(4)
        self.date_format_box = QComboBox()
        for value in ("AUTO", "DMY", "MDY"): self.date_format_box.addItem(value, value)
        self.timezone_edit = QLineEdit(); self.timezone_edit.setPlaceholderText(tr("analysis.timezone"))
        self.timezone_edit.setMinimumWidth(0); self.timezone_edit.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        self.conversation_type_box = QComboBox()
        for label, value in ((tr("analysis.auto_type"), "AUTO"), (tr("analysis.individual"), "INDIVIDUAL"), (tr("analysis.group"), "GROUP")):
            self.conversation_type_box.addItem(label, value)
        options.addWidget(QLabel(tr("analysis.date_format")),0,0); options.addWidget(self.date_format_box,0,1)
        options.addWidget(self.timezone_edit,0,2)
        options.addWidget(QLabel(tr("analysis.conversation_type")),1,0); options.addWidget(self.conversation_type_box,1,1,1,2)
        self.owner_box = QComboBox(); self.owner_box.setMinimumWidth(0)
        self.owner_box.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        options.addWidget(QLabel(tr("analysis.observed_owner")),2,0); options.addWidget(self.owner_box,2,1,1,2)
        for column in range(3): options.setColumnStretch(column,1)
        self.settings_toggle=QToolButton(); self.settings_toggle.setText(tr("analysis.parser_settings")); self.settings_toggle.setCheckable(True)
        self.settings_toggle.setArrowType(Qt.ArrowType.RightArrow); self.settings_toggle.toggled.connect(self._toggle_settings)
        root.addWidget(self.settings_toggle); self.settings_frame.hide(); root.addWidget(self.settings_frame)

        self.filters_toggle=QToolButton(); self.filters_toggle.setText(tr("analysis.filters")); self.filters_toggle.setCheckable(True)
        self.filters_toggle.setArrowType(Qt.ArrowType.RightArrow); self.filters_toggle.toggled.connect(self._toggle_filters)
        root.addWidget(self.filters_toggle)
        self.filters_frame=QFrame(); self.filters_frame.setObjectName("analysisOptions")
        filter_grid=QGridLayout(self.filters_frame); filter_grid.setContentsMargins(8,6,8,6); filter_grid.setHorizontalSpacing(8); filter_grid.setVerticalSpacing(5)
        self.filter_text = QLineEdit(); self.filter_text.setPlaceholderText(tr("analysis.filter"))
        self.filter_date = QLineEdit(); self.filter_date.setPlaceholderText(tr("analysis.date_filter"))
        self.filter_participant = QComboBox(); self.filter_participant.addItem(tr("analysis.all_participants"), None)
        self.filter_direction = QComboBox()
        for label, value in ((tr("analysis.all_directions"), None), ("SENT", "SENT"), ("RECEIVED", "RECEIVED"), ("SYSTEM", "SYSTEM"), ("UNKNOWN", "UNKNOWN")):
            self.filter_direction.addItem(label, value)
        self.filter_conversation = QComboBox(); self.filter_conversation.addItem(tr("analysis.all_conversations"), None)
        self.filter_attachment = QComboBox(); self.filter_attachment.addItem(tr("analysis.all_messages"), None); self.filter_attachment.addItem(tr("analysis.with_attachments"), True); self.filter_attachment.addItem(tr("analysis.without_attachments"), False)
        filters=(self.filter_text,self.filter_date,self.filter_participant,self.filter_direction,self.filter_conversation,self.filter_attachment)
        for widget in filters:
            widget.setMinimumWidth(0); widget.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        for index,widget in enumerate(filters): filter_grid.addWidget(widget,index//2,index%2)
        filter_grid.setColumnStretch(0,1); filter_grid.setColumnStretch(1,1)
        self.filters_frame.hide(); root.addWidget(self.filters_frame)
        self.status = QLabel(tr("analysis.ready")); self.status.setWordWrap(True); root.addWidget(self.status)
        self.progress = QProgressBar(); self.progress.setRange(0, 0); self.progress.setTextVisible(False); self.progress.hide(); root.addWidget(self.progress)
        self.tabs = QTabWidget(); self.tabs.setObjectName("analysisTabs"); self.tabs.setUsesScrollButtons(True); root.addWidget(self.tabs, 1)
        self.conversation_table = self._table([tr("analysis.conversation"), tr("analysis.kind"), tr("analysis.source"), tr("analysis.messages")])
        self.message_table = self._table([tr("analysis.date"), tr("analysis.participant"), tr("analysis.direction"), tr("analysis.type"), tr("analysis.message")])
        conversations_page = QWidget(); conversation_layout = QVBoxLayout(conversations_page); conversation_layout.addWidget(self.conversation_table); conversation_layout.addWidget(self.message_table, 3)
        self.open_media_button = QPushButton(tr("analysis.open_associated_media")); self.open_media_button.setEnabled(False)
        self.open_media_button.clicked.connect(self.open_selected_message_media)
        self.open_documents_button = QPushButton(tr("documents.open_from_message")); self.open_documents_button.setEnabled(False)
        self.open_documents_button.clicked.connect(self.open_selected_message_documents)
        self.message_table.itemSelectionChanged.connect(self._message_selection_changed)
        conversation_layout.addWidget(self.open_media_button)
        conversation_layout.addWidget(self.open_documents_button)
        self.tabs.addTab(conversations_page, tr("nav.conversations"))
        contact_page=QWidget(); contact_layout=QVBoxLayout(contact_page)
        self.participant_table = self._table([tr("analysis.participant"), tr("analysis.phone"), tr("analysis.messages"), tr("analysis.first"), tr("analysis.last"), tr("analysis.conversation")])
        self.groups_table = self._table([tr("analysis.group_name"), tr("analysis.observed_members"), tr("analysis.messages"), tr("analysis.membership_limit")])
        contact_layout.addWidget(QLabel(tr("analysis.observed_contacts"))); contact_layout.addWidget(self.participant_table, 2); contact_layout.addWidget(QLabel(tr("analysis.groups"))); contact_layout.addWidget(self.groups_table, 1)
        self.tabs.addTab(contact_page, tr("nav.contacts"))
        self.attachment_table = self._table([tr("analysis.file"), tr("analysis.type"), tr("analysis.size"), "MD5", "SHA-1", "SHA-256", tr("analysis.availability"), tr("analysis.message")])
        media_page=QWidget(); media_layout=QVBoxLayout(media_page)
        media_layout.addWidget(QLabel(tr("analysis.physical_media")))
        media_layout.addWidget(self.attachment_table, 3)
        self.attachment_reference_table=self._table([tr("analysis.referenced_file"),tr("analysis.reference_status"),tr("analysis.candidates"),tr("analysis.conversation"),tr("analysis.participant"),tr("analysis.source"),tr("analysis.line")])
        media_layout.addWidget(QLabel(tr("analysis.message_media_references")))
        media_layout.addWidget(self.attachment_reference_table, 2)
        self.tabs.addTab(media_page, tr("nav.media"))
        self.timeline_table = self._table([tr("analysis.original_date"), tr("analysis.local_date"), tr("analysis.participant"), tr("analysis.conversation"), tr("analysis.direction"), tr("analysis.type"), tr("analysis.message"), tr("analysis.provenance")])
        self.tabs.addTab(self.timeline_table, tr("nav.timeline"))
        self.statistics = QWidget(); self.statistics_layout = QVBoxLayout(self.statistics)
        self.statistics_text = QLabel(tr("analysis.stats_empty")); self.statistics_layout.addWidget(self.statistics_text)
        self.chart_host = QWidget(); self.chart_layout = QHBoxLayout(self.chart_host); self.statistics_layout.addWidget(self.chart_host, 1)
        self.tabs.addTab(self.statistics, tr("analysis.statistics"))
        self.warning_table = self._table([tr("analysis.warning"), tr("analysis.detail"), tr("analysis.line")])
        self.tabs.addTab(self.warning_table, tr("analysis.warnings"))
        self.filter_text.textChanged.connect(self.refresh_results)
        self.filter_participant.currentIndexChanged.connect(self.refresh_results)
        self.filter_direction.currentIndexChanged.connect(self.refresh_results)
        self.filter_date.textChanged.connect(self.refresh_results)
        self.filter_conversation.currentIndexChanged.connect(self.refresh_results)
        self.filter_attachment.currentIndexChanged.connect(self.refresh_results)
        self.analysis_box.currentIndexChanged.connect(self.refresh_results)
        self.case_box.currentIndexChanged.connect(self._case_changed)
        self.evidence_box.currentIndexChanged.connect(self._evidence_changed)
        self.copy_box.currentIndexChanged.connect(self._copy_selection_changed)
        for selector in (self.case_box, self.evidence_box, self.copy_box, self.analysis_box):
            selector.currentIndexChanged.connect(self._publish_context_changed)
        self._update_controls()

    def _toggle_settings(self, expanded):
        self.settings_frame.setVisible(expanded)
        self.settings_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    def get_context(self):
        return {"case_id": self.case_box.currentData(), "evidence_id": self.evidence_box.currentData(),
            "work_copy_id": self.copy_box.currentData(), "analysis_id": self.analysis_box.currentData()}

    def _publish_context_changed(self, *_):
        if not self._applying_context:
            self.context_changed.emit(self.get_context())

    def apply_context(self, context):
        context = context or {}
        self._applying_context = True
        try:
            case_id = context.get("case_id")
            if "case_id" in context:
                index = self.case_box.findData(case_id)
                if index < 0 and case_id is not None:
                    index = next((i for i in range(self.case_box.count())
                        if str(self.case_box.itemData(i)) == str(case_id)), -1)
                if index < 0:
                    index = self.case_box.findData(None)
                if index >= 0 and index != self.case_box.currentIndex():
                    self.case_box.setCurrentIndex(index)
                elif index < 0:
                    self.case_box.setCurrentIndex(-1)
            for name, selector in (("evidence_id", self.evidence_box), ("work_copy_id", self.copy_box),
                                   ("analysis_id", self.analysis_box)):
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

            actual = self.get_context()
            valid = all(name not in context or (
                actual.get(name) is None if context.get(name) is None else
                actual.get(name) is not None and str(actual.get(name)) == str(context.get(name)))
                for name in ("case_id", "evidence_id", "work_copy_id", "analysis_id"))
            if valid:
                self.context_changed.emit(actual)
            return valid
        finally:
            self._applying_context = False

    def select_message_reference(self, context):
        """Open one persisted message by stable ID after applying its verified context."""
        context = context or {}
        required = ("case_id", "evidence_id", "work_copy_id", "analysis_id", "message_id")
        if any(not context.get(key) for key in required):
            return False
        self.apply_context(context)
        if any(self.get_context().get(key) != context.get(key) for key in required[:4]):
            return False
        self.filter_text.clear()
        self.filter_date.clear()
        self.filter_participant.setCurrentIndex(0)
        self.filter_direction.setCurrentIndex(0)
        self.filter_attachment.setCurrentIndex(0)
        conversation_id = context.get("conversation_id")
        if conversation_id:
            index = self.filter_conversation.findData(conversation_id)
            if index < 0:
                return False
            self.filter_conversation.setCurrentIndex(index)
        else:
            self.filter_conversation.setCurrentIndex(0)
        self.refresh_results()
        for row in range(self.message_table.rowCount()):
            item = self.message_table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == context["message_id"]:
                self.tabs.setCurrentIndex(0)
                self.message_table.setCurrentCell(row, 0)
                self.message_table.selectRow(row)
                self.message_table.scrollToItem(item)
                return True
        return False

    def refresh_view(self):
        self.refresh_cases()

    def _toggle_filters(self, expanded):
        self.filters_frame.setVisible(expanded)
        self.filters_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    @staticmethod
    def _table(headers):
        table = QTableWidget(0, len(headers)); table.setHorizontalHeaderLabels(headers)
        configure_read_only_table(table)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True); table.verticalHeader().hide()
        table.setMinimumWidth(0)
        table.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        header = table.horizontalHeader()
        header.setMinimumSectionSize(82)
        header.setDefaultSectionSize(132)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.cellDoubleClicked.connect(lambda row, col, t=table: AnalysisPage._show_cell_detail(t, row, col))
        return table

    @staticmethod
    def _show_cell_detail(table, row, column):
        item = table.item(row, column)
        if item is None: return
        dialog = QDialog(table); dialog.setWindowTitle(tr("analysis.message_detail_title")); dialog.resize(700, 400)
        layout = QVBoxLayout(dialog); view = QTextEdit(); view.setReadOnly(True); view.setPlainText(item.text()); layout.addWidget(view)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close); buttons.rejected.connect(dialog.reject); buttons.accepted.connect(dialog.accept); layout.addWidget(buttons); dialog.exec()

    @staticmethod
    def _display_code(category, value):
        raw=str(value or "UNKNOWN")
        key=f"analysis.{category}.{raw}"
        manager=get_language_manager()
        catalog=manager.catalogs[manager.current_language]
        return catalog.get(key,raw.replace("_"," ").capitalize())

    def refresh_cases(self):
        current = self.case_box.currentData(); self.case_box.blockSignals(True); self.case_box.clear()
        cases=self.case_manager.list_cases()
        if not cases: self.case_box.addItem(tr("case.empty_title"),None)
        for case in cases: self.case_box.addItem(f"{case['case_number']} — {case['name']}", case["id"])
        idx = self.case_box.findData(current); self.case_box.setCurrentIndex(idx if idx >= 0 else (0 if self.case_box.count() else -1))
        self.case_box.blockSignals(False); self.refresh_evidences(); self._update_controls()

    def refresh_evidences(self):
        current = self.evidence_box.currentData(); self.evidence_box.blockSignals(True); self.evidence_box.clear()
        case_id = self.case_box.currentData()
        records=self.evidence_manager.list_evidences(case_id) if case_id is not None else []
        if not records: self.evidence_box.addItem(tr("analysis.no_evidence"),None)
        for evidence in records:
            label = _integrity_status_label(evidence["integrity_status"])
            self.evidence_box.addItem(f"{evidence['filename']} · {label}", evidence["id"])
        idx = self.evidence_box.findData(current); self.evidence_box.setCurrentIndex(idx if idx >= 0 else (0 if self.evidence_box.count() else -1))
        self.evidence_box.blockSignals(False); self.refresh_copies(); self.refresh_analyses(); self._refresh_owner_choices(); self._update_controls()

    def _refresh_owner_choices(self):
        selected = self.owner_box.currentData()
        evidence_id = self.evidence_box.currentData()
        self.owner_box.blockSignals(True); self.owner_box.clear()
        self.owner_box.addItem(tr("analysis.owner_unknown"), None)
        if evidence_id:
            with closing(get_connection(self.db_path)) as connection:
                rows=connection.execute("""SELECT DISTINCT p.id,p.name FROM participants p
                    JOIN analysis_runs r ON r.id=p.analysis_id
                    WHERE r.evidence_id=? AND r.status='COMPLETED' ORDER BY p.name,p.id""",(evidence_id,)).fetchall()
            for row in rows: self.owner_box.addItem(row["name"],row["id"])
        index=self.owner_box.findData(selected)
        self.owner_box.setCurrentIndex(index if index >= 0 else 0)
        self.owner_box.blockSignals(False)

    def _selected_owner_label(self):
        """Compatibility/read-only helper; analysis submits the selected stable ID."""
        participant_id = self.owner_box.currentData()
        evidence_id = self.evidence_box.currentData()
        if participant_id is None or evidence_id is None:
            return None
        with closing(get_connection(self.db_path)) as connection:
            row = connection.execute("""SELECT p.name FROM participants p
                JOIN analysis_runs r ON r.id=p.analysis_id
                WHERE p.id=? AND r.evidence_id=? AND r.status='COMPLETED'""",
                (participant_id, evidence_id)).fetchone()
        return row["name"] if row else None

    def refresh_copies(self):
        current = self.copy_box.currentData(); evidence_id = self.evidence_box.currentData()
        self.copy_box.blockSignals(True); self.copy_box.clear()
        copies = self.work_copy_manager.list_work_copies(evidence_id) if evidence_id else []
        if not copies:
            self.copy_box.addItem(tr("analysis.no_workcopies"), None)
            self._copy_verified_id = None
        else:
            self.copy_box.addItem(tr("analysis.select_workcopy"), None)
            for copy in copies:
                self.copy_box.addItem(f"{copy['created_at']} · {copy['purpose']} · SHA-256 {copy['sha256'][:12]}", copy["id"])
            idx = self.copy_box.findData(current)
            if current is not None and idx >= 0:
                self.copy_box.setCurrentIndex(idx)
            elif len(copies) == 1:
                self.copy_box.setCurrentIndex(1)
            else:
                self.copy_box.setCurrentIndex(0)
        self.copy_box.blockSignals(False)
        self._copy_selection_changed()
        self._update_controls()

    def refresh_analyses(self):
        current = self.analysis_box.currentData()
        self.analysis_box.blockSignals(True); self.analysis_box.clear()
        evidence_id = self.evidence_box.currentData(); copy_id = self.copy_box.currentData()
        if evidence_id and copy_id:
            with closing(get_connection(self.db_path)) as connection:
                rows = connection.execute("""SELECT id,started_at_utc,status,parser
                    FROM analysis_runs
                    WHERE case_id=? AND evidence_id=? AND work_copy_id=?
                    ORDER BY started_at_utc DESC,id DESC""",
                    (self.case_box.currentData(), evidence_id, copy_id)).fetchall()
            for row in rows:
                status = _analysis_status_label(row["status"])
                self.analysis_box.addItem(f"{row['started_at_utc']} · {status} · {row['parser']}", row["id"])
        idx = self.analysis_box.findData(current); self.analysis_box.setCurrentIndex(idx if idx >= 0 else (0 if self.analysis_box.count() else -1))
        self.analysis_box.blockSignals(False)
        self.refresh_results()

    def _case_changed(self, *_):
        self._copy_verified_id = None
        self._copy_integrity_failed_id = None
        self.refresh_evidences()
        self._update_controls()

    def _evidence_changed(self, *_):
        self._copy_verified_id=None
        self._copy_integrity_failed_id=None
        self.refresh_copies()
        self.refresh_analyses()
        self._update_controls()

    def _copy_selection_changed(self, *_):
        copy_id=self.copy_box.currentData()
        # Analyses are scoped to one work copy. Rebuild this selector before
        # the copy-selection signal publishes its context snapshot.
        self.refresh_analyses()
        if not copy_id:
            self._copy_verified_id=None
            self._copy_verification_id=None
            self._copy_integrity_failed_id=None
            self.copy_status.setText(tr("analysis.no_workcopies"))
            self._update_controls()
            return
        if copy_id in {self._copy_verified_id, self._copy_verification_id,
                       self._copy_integrity_failed_id}:
            self._update_controls()
            return
        self._copy_verified_id=None
        self._copy_integrity_failed_id=None
        self.copy_status.setText(tr("analysis.copy_selected_unchecked"))
        self._update_controls()

    def _verify_selected_copy(self):
        copy_id=self.copy_box.currentData()
        if not copy_id or self._copy_verification_id:
            return
        self._copy_verified_id=None
        self._copy_integrity_failed_id=None
        self._copy_verification_id=copy_id
        self.copy_status.setText(tr("analysis.verifying_workcopy"))
        self._update_controls()
        context={"case_id":self.case_box.currentData(),"evidence_id":self.evidence_box.currentData(),
            "work_copy_id":copy_id}
        submission=self.task_runner.submit(self.copy_check_task_key,
            lambda: {"copy_id":copy_id, **self.work_copy_manager.verify_work_copy(copy_id)},
            operation_type="work_copy_verification",component="AnalysisPage",owner_id=self.operation_owner_id,context=context,
            resource_keys=(f"work_copy:{copy_id}",))
        if not submission.started:
            self._copy_verification_id=None
            self.copy_status.setText(tr("analysis.copy_check_busy"))
        self._update_controls()

    def _update_controls(self):
        evidence_id=self.evidence_box.currentData() if hasattr(self,"evidence_box") else None
        copy_id=self.copy_box.currentData() if hasattr(self,"copy_box") else None
        busy=self._active_task is not None or self._copy_verification_id is not None
        evidence=self.evidence_manager.get_evidence(evidence_id) if evidence_id else None
        integrity_ready=bool(evidence and evidence["integrity_status"]=="VERIFIED")
        selected_ready=bool(evidence_id and copy_id and self._copy_integrity_failed_id!=copy_id)
        self.run_button.setEnabled(selected_ready and integrity_ready and not busy)
        self.create_copy_button.setEnabled(bool(evidence_id) and not busy)
        self.verify_copy_button.setEnabled(bool(copy_id) and not busy)
        self.copy_box.setEnabled(bool(evidence_id) and not busy)
        self.case_box.setEnabled(not busy)
        self.evidence_box.setEnabled(bool(self.case_box.currentData()) and not busy)
        selected_analysis=self.analysis_box.currentData()
        with closing(get_connection(self.db_path)) as connection:
            analysis_row=connection.execute("SELECT status FROM analysis_runs WHERE id=?",(selected_analysis,)).fetchone() if selected_analysis else None
        self.verify_button.setEnabled(bool(analysis_row and analysis_row["status"]=="COMPLETED") and not busy)
        evidence_status=tr("analysis.no_evidence")
        if evidence:
            evidence_status=tr("analysis.evidence_state", name=evidence["filename"],
                integrity=_integrity_status_label(evidence["integrity_status"]))
        if copy_id:
            copy_state=(tr("analysis.copy_verified") if copy_id==self._copy_verified_id
                else tr("analysis.copy_selected_unchecked"))
        else:
            copy_state=tr("analysis.no_workcopies")
        if hasattr(self,"state_label"):
            self.state_label.setText(tr("analysis.selection_state", evidence=evidence_status, copy=copy_state))

    def _create_work_copy(self):
        evidence_id=self.evidence_box.currentData()
        if not evidence_id or self._active_task:
            return
        dialog=QDialog(self); dialog.setWindowTitle(tr("workcopy.create")); form=QFormLayout(dialog)
        basis=QComboBox(); basis.addItem(tr("workcopy.declared"),"DECLARED_NAME"); basis.addItem(tr("workcopy.os_account"),"OS_ACCOUNT")
        actor=QLineEdit(); actor.setPlaceholderText(tr("workcopy.actor_prompt"))
        purpose=QLineEdit(tr("workcopy.purpose_default"))
        def update_actor(index):
            is_os=basis.itemData(index)=="OS_ACCOUNT"
            actor.setEnabled(not is_os); actor.setText(getpass.getuser() if is_os else "")
        basis.currentIndexChanged.connect(update_actor)
        form.addRow(tr("workcopy.actor_basis"),basis); form.addRow(tr("workcopy.actor"),actor); form.addRow(tr("workcopy.purpose"),purpose)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept); buttons.rejected.connect(dialog.reject); form.addRow(buttons)
        if dialog.exec()!=QDialog.DialogCode.Accepted: return
        operator=actor.text().strip(); operation_purpose=purpose.text().strip(); actor_basis=basis.currentData()
        if not operation_purpose or (actor_basis=="DECLARED_NAME" and not operator):
            QMessageBox.warning(self,tr("common.validation"),tr("workcopy.required")); return
        self._queue_work_copy(evidence_id,operator,operation_purpose,actor_basis)

    def _queue_work_copy(self,evidence_id,operator,purpose,actor_basis="DECLARED_NAME"):
        if not evidence_id or self._active_task or self._copy_verification_id:
            return False
        self._active_task="copy"; self.status.setText(tr("analysis.creating_workcopy")); self.progress.show(); self._update_controls()
        started=self.task_runner.start(self.copy_task_key,
            lambda:self.work_copy_manager.create_work_copy(evidence_id,operator,purpose,actor_basis),
            component="AnalysisPage", owner_id=self.operation_owner_id,
            context={"case_id":self.case_box.currentData(),"evidence_id":evidence_id})
        if not started:
            self._active_task=None; self.progress.hide(); self.status.setText(tr("analysis.busy")); self._update_controls()
        return started

    def _start_analysis(self):
        evidence_id, copy_id = self.evidence_box.currentData(), self.copy_box.currentData()
        if (not evidence_id or not copy_id or self._copy_integrity_failed_id == copy_id
                or self._active_task or self._copy_verification_id):
            QMessageBox.warning(self, tr("common.validation"), tr("analysis.select_copy")); return
        actor, ok = QInputDialog.getText(self, tr("analysis.operator"), tr("analysis.operator_prompt"))
        if not ok:
            return
        try:
            request = WhatsAppAnalysisRequest(
                case_id=self.case_box.currentData(), evidence_id=evidence_id,
                work_copy_id=copy_id, actor=actor,
                owner_identifier=self.owner_box.currentData(),
                date_format=self.date_format_box.currentData(),
                conversation_type=self.conversation_type_box.currentData(),
                timezone_name=self.timezone_edit.text(),
            )
        except (TypeError, ValueError) as error:
            QMessageBox.warning(self, tr("common.validation"), str(error))
            return
        self._active_task="analysis"
        self.status.setText(tr("analysis.running")); self.run_button.setEnabled(False)
        self.progress.show()
        accepted = self.task_runner.start(self.task_key,
            lambda analysis_request=request: self.analysis_manager.analyze_request(analysis_request),
            operation_type="whatsapp_analysis",component="AnalysisPage",
            owner_id=self.operation_owner_id,
            context={"case_id":self.case_box.currentData(),"evidence_id":evidence_id,"work_copy_id":copy_id},
            resource_keys=(f"evidence:{evidence_id}",f"work_copy:{copy_id}"))
        if not accepted:
            self._active_task=None; self.progress.hide(); self.status.setText(tr("analysis.busy")); self._update_controls()

    def _succeeded(self, key, result):
        if key == self.copy_check_task_key:
            self._copy_verification_id=None
            if result["copy_id"]==self.copy_box.currentData():
                self._copy_verified_id=result["copy_id"] if result["verified"] else None
                self._copy_integrity_failed_id=None if result["verified"] else result["copy_id"]
                self.copy_status.setText(tr("analysis.copy_verified" if result["verified"] else "analysis.copy_integrity_error"))
            self._update_controls()
            return
        if key == self.copy_task_key:
            self.copy_status.setText(tr("analysis.workcopy_created"))
            self.status.setText(tr("analysis.workcopy_created"))
            self.refresh_copies()
            self.data_changed.emit()
            return
        if key != self.task_key: return
        if "verified" in result:
            self.status.setText(tr("analysis.provenance_verified" if result["verified"] else "analysis.provenance_mismatch"))
            show_async_notification(self, title=tr("analysis.verify_provenance"),
                summary=self.status.text(), severity="information" if result["verified"] else "warning")
            return
        self.status.setText(tr("analysis.completed", messages=result["message_count"], participants=result["participant_count"], warnings=result["warning_count"]))
        self.refresh_analyses(); self.analysis_box.setCurrentIndex(self.analysis_box.findData(result["analysis_id"]))
        self._refresh_owner_choices()
        self.data_changed.emit()

    def _failed(self, key, message):
        if key == self.copy_check_task_key:
            self._copy_verification_id=None; self._copy_verified_id=None
            self._copy_integrity_failed_id=self.copy_box.currentData()
            self.copy_status.setText(tr("analysis.copy_integrity_error")); self._update_controls()
            show_async_notification(self, title=tr("analysis.workcopy"),
                summary=tr("analysis.copy_integrity_error"), details=message, severity="warning")
        elif key == self.copy_task_key:
            self.status.setText(tr("analysis.copy_create_failed"))
            show_async_notification(self, title=tr("common.error"),
                summary=self.status.text(), details=message, severity="critical")
        elif key == self.task_key:
            self.status.setText(tr("analysis.failed"))
            show_async_notification(self, title=tr("common.error"),
                summary=self.status.text(), details=message, severity="critical")

    def _verify_provenance(self):
        analysis_id=self.analysis_box.currentData()
        if not analysis_id: return
        actor, ok=QInputDialog.getText(self, tr("analysis.operator"), tr("analysis.operator_prompt"))
        if not ok or not actor.strip(): return
        self._active_task="provenance"
        self.status.setText(tr("analysis.verifying_provenance")); self.run_button.setEnabled(False); self.verify_button.setEnabled(False); self.progress.show()
        evidence_id=self.evidence_box.currentData(); copy_id=self.copy_box.currentData()
        accepted=self.task_runner.start(self.task_key,
            lambda: self.analysis_manager.verify_analysis_provenance(analysis_id, actor=actor),
            operation_type="analysis_provenance_verification",component="AnalysisPage",
            owner_id=self.operation_owner_id,
            context={"case_id":self.case_box.currentData(),"evidence_id":evidence_id,
                "work_copy_id":copy_id,"analysis_id":analysis_id},
            resource_keys=tuple(key for key in (f"evidence:{evidence_id}" if evidence_id else None,
                f"work_copy:{copy_id}" if copy_id else None) if key))
        if not accepted:
            self._active_task=None; self.progress.hide(); self.status.setText(tr("analysis.busy")); self._update_controls()

    def _finished(self, key):
        if key==self.copy_check_task_key:
            if self._copy_verification_id is not None:
                self._copy_verification_id=None; self._update_controls()
        elif key in {self.task_key,self.copy_task_key}:
            self._active_task=None
            self.progress.hide()
            self._update_controls()

    def refresh_results(self):
        analysis_id = self.analysis_box.currentData()
        if not analysis_id:
            self._clear_result_views()
            return
        query = self.filter_text.text().casefold().strip()
        direction = self.filter_direction.currentData()
        with closing(get_connection(self.db_path)) as connection:
            conversations = connection.execute("SELECT id,title,conversation_type,source_name FROM conversations WHERE analysis_id=?", (analysis_id,)).fetchall()
            messages = connection.execute("""SELECT m.*,p.name AS participant,c.title AS conversation
                FROM messages m LEFT JOIN participants p ON p.id=m.participant_id JOIN conversations c ON c.id=m.conversation_id
                WHERE m.analysis_id=? ORDER BY COALESCE(m.timestamp_local,'9999'),m.line_start""", (analysis_id,)).fetchall()
            participants = connection.execute("""SELECT p.*,c.title AS conversation FROM participants p JOIN conversations c ON c.id=p.conversation_id
                WHERE p.analysis_id=? ORDER BY p.name""", (analysis_id,)).fetchall()
            attachments = connection.execute("""SELECT a.*,m.text_original AS message_text FROM attachments a
                LEFT JOIN messages m ON m.id=a.message_id
                WHERE a.analysis_id=? ORDER BY a.original_name,a.id""", (analysis_id,)).fetchall()
            attachment_references=connection.execute("""SELECT r.id,r.reference_id,r.referenced_name,r.match_status,
                r.candidate_count,c.title AS conversation,p.name AS participant,s.source_name,
                m.line_start,m.line_end
                FROM attachment_message_references r
                JOIN conversations c ON c.id=r.conversation_id
                JOIN messages m ON m.id=r.message_id
                LEFT JOIN participants p ON p.id=m.participant_id
                LEFT JOIN source_references s ON s.id=r.source_reference_id
                WHERE r.analysis_id=? ORDER BY c.title,m.line_start,r.reference_id""",(analysis_id,)).fetchall()
            selected_run = connection.execute("""SELECT status FROM analysis_runs
                WHERE id=? AND case_id=? AND evidence_id=? AND work_copy_id=?""",
                (analysis_id, self.case_box.currentData(), self.evidence_box.currentData(),
                 self.copy_box.currentData())).fetchone()
            if selected_run is None:
                self._clear_result_views()
                return
            referenced_message_ids={r[0] for r in connection.execute(
                "SELECT message_id FROM attachment_message_references WHERE analysis_id=?",(analysis_id,)).fetchall()}
            warnings = connection.execute("SELECT * FROM parser_warnings WHERE analysis_id=? ORDER BY line_start", (analysis_id,)).fetchall()
            groups = connection.execute("""SELECT g.id,g.name,g.membership_completeness,c.title,
                COUNT(DISTINCT gm.participant_id) AS member_count,COUNT(DISTINCT m.id) AS message_count
                FROM groups g JOIN conversations c ON c.id=g.conversation_id
                LEFT JOIN group_members gm ON gm.group_id=g.id LEFT JOIN messages m ON m.conversation_id=c.id
                WHERE g.analysis_id=? GROUP BY g.id ORDER BY g.name""", (analysis_id,)).fetchall()
        self._fill(self.conversation_table, [[r["title"],self._display_code("conversation_type",r["conversation_type"]),r["source_name"],sum(1 for m in messages if m["conversation"]==r["title"])] for r in conversations])
        self.filter_participant.blockSignals(True); prior=self.filter_participant.currentData(); self.filter_participant.clear(); self.filter_participant.addItem(tr("analysis.all_participants"),None)
        for p in participants: self.filter_participant.addItem(p["name"], p["id"])
        ix=self.filter_participant.findData(prior); self.filter_participant.setCurrentIndex(ix if ix>=0 else 0); self.filter_participant.blockSignals(False)
        participant_id = self.filter_participant.currentData()
        old_conversation=self.filter_conversation.currentData(); self.filter_conversation.blockSignals(True); self.filter_conversation.clear(); self.filter_conversation.addItem(tr("analysis.all_conversations"),None)
        for conv in conversations: self.filter_conversation.addItem(conv["title"], conv["id"])
        ci=self.filter_conversation.findData(old_conversation); self.filter_conversation.setCurrentIndex(ci if ci>=0 else 0); self.filter_conversation.blockSignals(False)
        conversation_id=self.filter_conversation.currentData(); date_filter=self.filter_date.text().strip(); attachment_filter=self.filter_attachment.currentData()
        shown=[]
        for m in messages:
            if participant_id and m["participant_id"]!=participant_id: continue
            if direction and m["direction"]!=direction: continue
            if conversation_id and m["conversation_id"]!=conversation_id: continue
            if date_filter and date_filter.casefold() not in " ".join(str(m[k] or "") for k in ("timestamp_local","original_timestamp")).casefold(): continue
            has_attachment=connection_has_attachment(attachments, m["id"], referenced_message_ids)
            if attachment_filter is not None and has_attachment != attachment_filter: continue
            if query and query not in " ".join(str(m[k] or "") for k in ("text_original","participant","conversation","original_timestamp","message_type")).casefold(): continue
            shown.append(m)
        rows=[[m["original_timestamp"] or "",m["participant"] or "—",self._display_code("direction",m["direction"]),self._display_code("message_type",m["message_type"]),m["text_original"]] for m in shown]
        self._fill(self.message_table, rows, identifiers=[m["id"] for m in shown])
        self._fill(self.timeline_table, [[m["original_timestamp"] or "",m["timestamp_local"] or "—",m["participant"] or "—",m["conversation"],self._display_code("direction",m["direction"]),self._display_code("message_type",m["message_type"]),m["text_original"],f"{m['source_reference_id']} · líneas {m['line_start']}-{m['line_end']}"] for m in shown])
        self._fill(self.participant_table, [[p["name"],p["phone"] or "—",p["message_count"],p["first_activity"] or "—",p["last_activity"] or "—",p["conversation"]] for p in participants])
        self._fill(self.groups_table, [[g["name"],g["member_count"],g["message_count"],tr("analysis.membership_observed_only")] for g in groups])
        self._fill(self.attachment_table, [[a["original_name"],self._display_code("media_type",a["media_type"]),a["size_bytes"] or "—",a["md5"] or "—",a["sha1"] or "—",a["sha256"] or "—",self._display_code("availability",a["availability"]),a["message_text"] or "—"] for a in attachments],
            identifiers=[a["id"] for a in attachments])
        self._fill(self.attachment_reference_table, [[r["referenced_name"],tr("analysis.reference_status."+r["match_status"]),r["candidate_count"],r["conversation"],r["participant"] or tr("analysis.system"),r["source_name"] or "—",f"{r['line_start']}-{r['line_end']}"] for r in attachment_references],
            identifiers=[r["reference_id"] for r in attachment_references])
        self._message_selection_changed()
        self._fill(self.warning_table, [[w["code"],w["message"],f"{w['line_start']}-{w['line_end']}" if w["line_start"] else "—"] for w in warnings])
        self._render_statistics(messages, participants, attachments, warnings)
        if self._active_task is None:
            if selected_run["status"] == "COMPLETED":
                self.status.setText(tr("analysis.completed", messages=len(messages),
                    participants=len(participants), warnings=len(warnings)))
            else:
                self.status.setText(_analysis_status_label(selected_run["status"]))

    def _clear_result_views(self):
        for table in (self.conversation_table,self.message_table,self.participant_table,
                      self.groups_table,self.attachment_table,self.attachment_reference_table,self.timeline_table,self.warning_table):
            self._fill(table,[])
        self.open_media_button.setEnabled(False)
        self.open_documents_button.setEnabled(False)
        self.status.setText(tr("analysis.stats_empty"))
        self.statistics_text.setText(tr("analysis.stats_empty"))
        for i in reversed(range(self.chart_layout.count())):
            item=self.chart_layout.takeAt(i)
            widget=item.widget()
            if widget:
                widget.hide(); widget.deleteLater()

    @staticmethod
    def _fill(table, rows, identifiers=None):
        table.setRowCount(len(rows))
        for r, values in enumerate(rows):
            for c, value in enumerate(values):
                item=make_table_item_read_only(QTableWidgetItem(str(value))); item.setToolTip(str(value))
                if c == 0 and identifiers is not None:
                    item.setData(Qt.ItemDataRole.UserRole, identifiers[r])
                table.setItem(r,c,item)

    def _message_selection_changed(self):
        row=self.message_table.currentRow()
        item=self.message_table.item(row,0) if row>=0 else None
        message_id=item.data(Qt.ItemDataRole.UserRole) if item else None
        if not message_id:
            self.open_media_button.setEnabled(False)
            self.open_documents_button.setEnabled(False)
            return
        with closing(get_connection(self.db_path)) as connection:
            count=connection.execute("""SELECT COUNT(DISTINCT attachment_id) FROM (
                SELECT id AS attachment_id FROM attachments WHERE analysis_id=? AND message_id=?
                UNION ALL SELECT attachment_id FROM attachment_message_references
                    WHERE analysis_id=? AND message_id=? AND attachment_id IS NOT NULL)""",
                (self.analysis_box.currentData(),message_id,self.analysis_box.currentData(),message_id)).fetchone()[0]
        self.open_media_button.setEnabled(count>0)
        with closing(get_connection(self.db_path)) as connection:
            document_count = connection.execute("""SELECT COUNT(DISTINCT attachment_id) FROM (
                SELECT id AS attachment_id FROM attachments
                    WHERE analysis_id=? AND message_id=? AND media_type='DOCUMENT'
                UNION ALL SELECT x.attachment_id FROM attachment_message_references x
                    JOIN attachments a ON a.id=x.attachment_id AND a.analysis_id=x.analysis_id
                    WHERE x.analysis_id=? AND x.message_id=? AND a.media_type='DOCUMENT'
                        AND x.attachment_id IS NOT NULL)""",
                (self.analysis_box.currentData(), message_id,
                 self.analysis_box.currentData(), message_id)).fetchone()[0]
        self.open_documents_button.setEnabled(document_count > 0)

    def open_selected_message_media(self):
        row=self.message_table.currentRow()
        item=self.message_table.item(row,0) if row>=0 else None
        message_id=item.data(Qt.ItemDataRole.UserRole) if item else None
        analysis_id=self.analysis_box.currentData(); case_id=self.case_box.currentData()
        if not message_id or not analysis_id or not case_id:
            return
        with closing(get_connection(self.db_path)) as connection:
            attachment_ids=[record["attachment_id"] for record in connection.execute("""SELECT DISTINCT attachment_id AS attachment_id FROM (
                SELECT id AS attachment_id,original_name FROM attachments WHERE analysis_id=? AND message_id=?
                UNION ALL SELECT x.attachment_id,a.original_name FROM attachment_message_references x
                    JOIN attachments a ON a.id=x.attachment_id
                    WHERE x.analysis_id=? AND x.message_id=? AND x.attachment_id IS NOT NULL)
                ORDER BY original_name,attachment_id""", (analysis_id,message_id,analysis_id,message_id)).fetchall()]
        if attachment_ids:
            self.open_multimedia_requested.emit(case_id,analysis_id,attachment_ids)

    def open_selected_message_documents(self):
        row = self.message_table.currentRow()
        item = self.message_table.item(row, 0) if row >= 0 else None
        message_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        context = self.get_context()
        if not message_id or any(not context.get(key) for key in
                ("case_id", "evidence_id", "work_copy_id", "analysis_id")):
            return
        with closing(get_connection(self.db_path)) as connection:
            rows = connection.execute("""SELECT DISTINCT attachment_id AS attachment_id FROM (
                SELECT id AS attachment_id,original_name FROM attachments
                    WHERE analysis_id=? AND message_id=? AND media_type='DOCUMENT'
                UNION ALL SELECT x.attachment_id,a.original_name FROM attachment_message_references x
                    JOIN attachments a ON a.id=x.attachment_id AND a.analysis_id=x.analysis_id
                    WHERE x.analysis_id=? AND x.message_id=? AND a.media_type='DOCUMENT'
                        AND x.attachment_id IS NOT NULL)
                ORDER BY original_name,attachment_id""",
                (context["analysis_id"], message_id, context["analysis_id"], message_id)).fetchall()
            message = connection.execute("""SELECT conversation_id FROM messages
                WHERE id=? AND analysis_id=?""", (message_id, context["analysis_id"])).fetchone()
        if not rows:
            return
        self.open_documents_requested.emit({**context, "message_id": message_id,
            "conversation_id": message["conversation_id"] if message else None,
            "attachment_ids": [record["attachment_id"] for record in rows]})

    def set_section(self, index): self.tabs.setCurrentIndex(index)

    def set_theme(self, theme): self.theme=theme; self.refresh_results()

    def _render_statistics(self, messages, participants, attachments, warnings):
        for i in reversed(range(self.chart_layout.count())):
            item=self.chart_layout.takeAt(i)
            widget=item.widget()
            if widget:
                widget.hide()
                widget.deleteLater()
        total=len(messages); sent=sum(m["direction"]=="SENT" for m in messages); received=sum(m["direction"]=="RECEIVED" for m in messages); unknown=sum(m["direction"]=="UNKNOWN" for m in messages); system=sum(m["direction"]=="SYSTEM" for m in messages)
        known_dates=sorted(m["timestamp_local"] for m in messages if m["timestamp_local"])
        first=known_dates[0] if known_dates else tr("analysis.unknown")
        last=known_dates[-1] if known_dates else tr("analysis.unknown")
        self.statistics_text.setText(tr("analysis.stats", total=total, participants=len(participants), sent=sent, received=received, unknown=unknown, system=system, attachments=len(attachments), warnings=len(warnings), first=first, last=last))
        if not messages: return
        try:
            from matplotlib.figure import Figure
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            palette = THEMES[self.theme]
            background, card, foreground = palette["BG"], palette["CARD"], palette["TEXT"]
            figure=Figure(figsize=(10,6), facecolor=background)
            axes=figure.subplots(2,2); daily={}; by_person={}; directions={}; attachment_types={}
            for row in messages:
                day=(row["timestamp_local"] or "Unknown")[:10]; daily[day]=daily.get(day,0)+1
                name=row["participant"] or tr("analysis.system")
                label=f"{name} · {row['conversation']}"
                by_person[label]=by_person.get(label,0)+1
                directions[row["direction"]]=directions.get(row["direction"],0)+1
            for row in attachments:
                attachment_types[row["media_type"]]=attachment_types.get(row["media_type"],0)+1
            chart_green = "#6F9B71" if self.theme == "dark" else "#527A59"
            chart_palette = ["#2F593B", "#3B6847", "#477651", "#527A59"]
            for ax in axes.flat:
                ax.set_facecolor(card)
                ax.tick_params(colors=foreground, labelsize=9)
                for spine in ax.spines.values():
                    spine.set_color(palette["BORDER"])
            axes[0,0].bar(list(daily),list(daily.values()),color=chart_green)
            axes[0,0].set_title(tr("analysis.daily"),color=foreground,fontweight="bold",pad=10)
            axes[0,0].tick_params(axis="x",labelrotation=35)
            axes[0,0].grid(axis="y",color=palette["BORDER"],alpha=.55,linewidth=.7); axes[0,0].set_axisbelow(True)
            axes[0,1].bar(list(by_person),list(by_person.values()),color=palette["ACCENT"])
            axes[0,1].set_title(tr("analysis.by_participant"),color=foreground,fontweight="bold",pad=10)
            axes[0,1].tick_params(axis="x",labelrotation=30)
            axes[0,1].grid(axis="y",color=palette["BORDER"],alpha=.55,linewidth=.7); axes[0,1].set_axisbelow(True)
            _, direction_labels, direction_values = axes[1,0].pie(list(directions.values()),
                labels=[self._display_code("direction",key) for key in directions],
                colors=chart_palette, autopct="%1.0f%%", pctdistance=.68,
                wedgeprops={"edgecolor": card, "linewidth": 1.4}, textprops={"color": foreground})
            for label in direction_labels: label.set_fontsize(9)
            for label in direction_values: label.set_color("white"); label.set_fontweight("bold")
            axes[1,0].set_title(tr("analysis.direction_distribution"),color=foreground,fontweight="bold",pad=10)
            if attachment_types:
                _, type_labels, type_values = axes[1,1].pie(list(attachment_types.values()),
                    labels=[self._display_code("media_type",key) for key in attachment_types],
                    colors=chart_palette, autopct="%1.0f%%", pctdistance=.68,
                    wedgeprops={"edgecolor": card, "linewidth": 1.4}, textprops={"color": foreground})
                for label in type_labels: label.set_fontsize(9)
                for label in type_values: label.set_color("white"); label.set_fontweight("bold")
            else:
                axes[1,1].text(.5,.5,tr("analysis.no_attachments"),ha="center",va="center",color=foreground,wrap=True)
            axes[1,1].set_title(tr("analysis.attachment_distribution"),color=foreground,fontweight="bold",pad=10)
            figure.tight_layout(pad=2.0); self.chart_layout.addWidget(FigureCanvasQTAgg(figure))
        except ImportError:
            self.statistics_text.setText(self.statistics_text.text()+"\n"+tr("analysis.chart_unavailable"))
