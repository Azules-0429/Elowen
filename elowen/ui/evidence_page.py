
from pathlib import Path
import getpass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor

from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QComboBox,
    QFrame,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
    QFileDialog,
    QMessageBox,
    QInputDialog,
    QDialog,
    QTextEdit,
    QLineEdit,
    QFormLayout,
    QDialogButtonBox,
    QProgressBar,
)

from elowen.core.evidence_manager import SUPPORTED_TYPES
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.ui.language_manager import tr
from elowen.ui.notifications import show_async_notification
from elowen.ui.table_utils import make_table_item_read_only
from elowen.ui.task_runner import ForensicTaskRunner, connect_operation_results


STATUS_KEYS = {
    "VERIFIED": "integrity.verified",
    "MODIFIED": "integrity.modified",
    "MISSING": "integrity.missing",
    "ERROR": "integrity.error",
}

TYPE_KEYS = {
    "Chat exportado": "type.chat",
    "Archivo comprimido": "type.zip",
    "Base de datos": "type.database",
    "Base de datos SQLite": "type.sqlite",
    "Respaldo cifrado": "type.encrypted",
    "Imagen": "type.image",
    "Video": "type.video",
    "Audio": "type.audio",
    "Documento": "type.document",
}


def status_label(status):
    return tr(
        STATUS_KEYS.get(status, status)
    )


def type_label(evidence_type):
    return tr(
        TYPE_KEYS.get(
            evidence_type,
            evidence_type
        )
    )


def format_size(size):

    value = float(size)

    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):

        if value < 1024 or unit == "TiB":
            return f"{value:.2f} {unit}"

        value /= 1024


class EvidencePage(QWidget):

    data_changed = Signal()
    context_changed = Signal(object)

    def __init__(
        self,
        case_manager,
        evidence_manager,
        mode="evidence",
        work_copy_manager=None,
        task_runner=None,
        parent=None
    ):

        super().__init__(parent)

        self.case_manager = case_manager
        self.evidence_manager = evidence_manager
        self.mode = mode
        self.work_copy_manager = work_copy_manager
        self.task_runner = task_runner or ForensicTaskRunner(self)
        self._task_prefix = f"forensic-files-{mode}-{id(self)}"
        self.operation_owner_id = f"{mode}:{id(self)}"
        self._pending_tasks = {}
        self._task_busy = False
        self.last_verification = {}
        self._result_router = connect_operation_results(self.task_runner, self.operation_owner_id,
            self._task_succeeded, self._task_failed, self._task_finished, self)

        self.setObjectName("contentPage")

        self.build_ui()
        self.refresh_cases()

    def build_ui(self):

        layout = QVBoxLayout(self)

        layout.setContentsMargins(
            28, 26, 28, 24
        )

        layout.setSpacing(18)

        is_evidence = self.mode == "evidence"

        nav_key = (
            "nav.evidence"
            if is_evidence
            else "nav.integrity"
        )

        breadcrumb = QLabel(
            f"{tr('common.workspace')} / {tr(nav_key)}"
        )

        breadcrumb.setObjectName("breadcrumb")
        layout.addWidget(breadcrumb)

        header = QVBoxLayout()
        titles = QVBoxLayout()

        title = QLabel(
            tr(
                "evidence.title"
                if is_evidence
                else "integrity.title"
            )
        )

        title.setObjectName("pageTitle")
        title.setWordWrap(True)

        subtitle = QLabel(
            tr(
                "evidence.subtitle"
                if is_evidence
                else "integrity.subtitle"
            )
        )

        subtitle.setObjectName("subtitle")
        subtitle.setWordWrap(True)

        titles.addWidget(title)
        titles.addWidget(subtitle)

        header.addLayout(titles)

        header_actions = QHBoxLayout()
        header_actions.addStretch(1)

        self.import_button = QPushButton(
            "+ " + tr("evidence.import")
        )

        self.import_button.clicked.connect(
            self.import_evidence
        )

        if is_evidence:
            header_actions.addWidget(self.import_button)
            self.work_copy_button = QPushButton(tr("workcopy.create"))
            self.work_copy_button.clicked.connect(self.create_work_copy)
            header_actions.addWidget(self.work_copy_button)
        else:
            self.import_button.hide()
            self.work_copy_button = None

        header.addLayout(header_actions)
        layout.addLayout(header)

        layout.addWidget(
            QLabel(tr("evidence.case"))
        )

        self.case_selector = QComboBox()
        layout.addWidget(self.case_selector)

        stats = QHBoxLayout()

        self.total_value = self.create_stat(
            stats,
            tr("evidence.total")
        )

        self.verified_value = self.create_stat(
            stats,
            tr("evidence.verified")
        )

        self.alert_value = self.create_stat(
            stats,
            tr("evidence.alerts")
        )

        layout.addLayout(stats)

        card = QFrame()
        card.setObjectName("card")

        card_layout = QVBoxLayout(card)

        card_layout.setContentsMargins(
            18, 18, 18, 18
        )

        card_layout.setSpacing(12)

        section_title = QLabel(
            tr(
                "evidence.inventory"
                if is_evidence
                else "integrity.section"
            )
        )

        section_title.setObjectName(
            "sectionTitle"
        )

        card_layout.addWidget(section_title)

        self.empty_label = QLabel(
            tr("evidence.empty")
        )

        self.empty_label.setObjectName("subtitle")

        self.empty_label.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        self.empty_label.setWordWrap(True)

        card_layout.addWidget(self.empty_label)

        self.table = QTableWidget()

        self.table.setColumnCount(5)

        self.table.setHorizontalHeaderLabels([
            tr("common.file"),
            tr("common.type"),
            tr("common.size"),
            tr("nav.integrity"),
            tr("integrity.last_check"),
        ])

        self.table.verticalHeader().hide()

        self.table.setAlternatingRowColors(True)

        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )

        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )

        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setTextElideMode(Qt.TextElideMode.ElideNone)

        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Interactive
        )

        self.table.horizontalHeader().setMinimumSectionSize(
            55
        )
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 250)
        self.table.setColumnWidth(1, 115)
        self.table.setColumnWidth(2, 105)
        self.table.setColumnWidth(3, 110)
        self.table.setColumnWidth(4, 165)

        self.table.verticalHeader().setDefaultSectionSize(
            38
        )

        card_layout.addWidget(self.table, 1)

        actions = QHBoxLayout()

        self.details_button = QPushButton(
            tr("common.details")
        )

        self.details_button.clicked.connect(
            self.show_details
        )

        self.copy_button = QPushButton(
            tr("integrity.copy")
        )

        self.copy_button.clicked.connect(
            self.copy_hashes
        )

        self.verify_button = QPushButton(
            tr("integrity.verify")
        )

        self.verify_button.clicked.connect(
            self.verify_selected
        )

        self.copies_button = None
        if is_evidence:
            self.copies_button = QPushButton(tr("workcopy.list"))
            self.copies_button.clicked.connect(self.show_work_copies)

        actions.addWidget(self.details_button)
        actions.addWidget(self.copy_button)
        if self.copies_button is not None:
            actions.addWidget(self.copies_button)
        actions.addStretch()
        actions.addWidget(self.verify_button)

        card_layout.addLayout(actions)

        layout.addWidget(card, 1)

        self.operation_status = QLabel()
        self.operation_status.setObjectName("subtitle")
        self.operation_status.setWordWrap(True)
        layout.addWidget(self.operation_status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.hash_view = None

        if not is_evidence:

            hash_card = QFrame()
            hash_card.setObjectName("card")

            hash_layout = QVBoxLayout(hash_card)

            hash_title = QLabel(
                tr("integrity.reference")
            )

            hash_title.setObjectName(
                "sectionTitle"
            )

            hash_layout.addWidget(hash_title)

            self.hash_view = QTextEdit()

            self.hash_view.setReadOnly(True)
            self.hash_view.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
            hash_font = self.hash_view.font()
            hash_font.setFamily("Consolas")
            self.hash_view.setFont(hash_font)

            self.hash_view.setMinimumHeight(165)

            self.hash_view.setPlaceholderText(
                tr("integrity.placeholder")
            )

            hash_layout.addWidget(self.hash_view)

            layout.addWidget(hash_card)

        footer = QFrame()
        footer.setObjectName("footer")

        footer_layout = QVBoxLayout(footer)

        footer_label = QLabel(
            tr("integrity.footer")
        )

        footer_label.setObjectName("subtitle")
        footer_label.setWordWrap(True)

        footer_layout.addWidget(footer_label)

        layout.addWidget(footer)

        self.case_selector.currentIndexChanged.connect(
            self.refresh_evidences
        )
        self.case_selector.currentIndexChanged.connect(self._emit_context_changed)

        self.table.itemSelectionChanged.connect(
            self.selection_changed
        )

        self.table.cellDoubleClicked.connect(
            self.show_details
        )

    def create_stat(self, parent_layout, title):

        card = QFrame()
        card.setObjectName("card")

        layout = QVBoxLayout(card)

        layout.setContentsMargins(
            15, 12, 15, 12
        )

        label = QLabel(title)

        label.setObjectName("statTitle")
        label.setWordWrap(True)

        value = QLabel("0")
        value.setObjectName("statValue")

        layout.addWidget(label)
        layout.addWidget(value)

        parent_layout.addWidget(card, 1)

        return value

    def refresh_cases(self):

        previous_case = self.case_selector.currentData()

        self.case_selector.blockSignals(True)
        self.case_selector.clear()

        cases = self.case_manager.list_cases()

        for case in cases:

            self.case_selector.addItem(
                f"{case['case_number']} — {case['name']}",
                case["id"]
            )

        if not cases:

            self.case_selector.addItem(
                tr("case.empty_title"),
                None
            )

        index = self.case_selector.findData(
            previous_case
        )

        self.case_selector.setCurrentIndex(
            max(index, 0)
        )

        self.case_selector.blockSignals(False)

        self.case_selector.setEnabled(bool(cases))

        self.import_button.setEnabled(bool(cases))

        self.refresh_evidences()

    def refresh_evidences(self, *_):

        previous_id = self.selected_evidence_id()

        case_id = self.case_selector.currentData()

        records = (
            self.evidence_manager.list_evidences(
                case_id
            )
            if case_id is not None
            else []
        )

        self.table.blockSignals(True)

        self.table.clearContents()

        self.table.setRowCount(
            len(records)
        )

        selected_row = -1

        for row, record in enumerate(records):

            values = [
                record["filename"],
                type_label(record["evidence_type"]),
                format_size(record["size_bytes"]),
                status_label(record["integrity_status"]),
                record["last_verified_at"]
                    .replace("T", " ")[:19],
            ]

            for column, value in enumerate(values):

                item = make_table_item_read_only(QTableWidgetItem(str(value)))

                if column == 0:

                    item.setData(
                        Qt.ItemDataRole.UserRole,
                        record["id"]
                    )

                item.setToolTip(str(value))

                if column == 3:
                    colors = {
                        "VERIFIED": "#2E8B57",
                        "MODIFIED": "#C43D3D",
                        "MISSING": "#C07A18",
                        "ERROR": "#8B3F8F",
                    }
                    item.setForeground(QColor(colors.get(
                        record["integrity_status"], "#60796A"
                    )))

                self.table.setItem(
                    row,
                    column,
                    item
                )

            if record["id"] == previous_id:
                selected_row = row

        verified = sum(
            record["integrity_status"] == "VERIFIED"
            for record in records
        )

        self.total_value.setText(
            str(len(records))
        )

        self.verified_value.setText(
            str(verified)
        )

        self.alert_value.setText(
            str(len(records) - verified)
        )

        self.table.setVisible(bool(records))

        self.empty_label.setVisible(not records)

        self.empty_label.setText(
            tr(
                "evidence.no_case"
                if case_id is None
                else "evidence.empty"
            )
        )

        self.table.clearSelection()

        if selected_row >= 0:
            self.table.selectRow(selected_row)

        self.table.blockSignals(False)

        self.selection_changed()

    def selected_evidence_id(self):

        selected = (
            self.table.selectionModel()
            .selectedRows()
        )

        if not selected:
            return None

        item = self.table.item(
            selected[0].row(),
            0
        )

        if item is None:
            return None

        return item.data(
            Qt.ItemDataRole.UserRole
        )

    def get_context(self):
        return {"case_id": self.case_selector.currentData(),
            "evidence_id": self.selected_evidence_id(), "work_copy_id": None,
            "analysis_id": None, "intelligence_run_id": None, "conversation_id": None}

    def apply_context(self, context):
        context = context or {}
        case_id = context.get("case_id")
        index = self.case_selector.findData(case_id)
        if index >= 0 and index != self.case_selector.currentIndex():
            self.case_selector.setCurrentIndex(index)
        evidence_id = context.get("evidence_id")
        if evidence_id:
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is not None and item.data(Qt.ItemDataRole.UserRole) == evidence_id:
                    self.table.selectRow(row)
                    break

    def refresh_view(self):
        self.refresh_cases()

    def _emit_context_changed(self, *_):
        self.context_changed.emit(self.get_context())

    def selected_record(self):

        evidence_id = self.selected_evidence_id()

        if evidence_id is None:
            return None

        return self.evidence_manager.get_evidence(
            evidence_id
        )

    def selection_changed(self):

        self._emit_context_changed()

        record = self.selected_record()

        available = record is not None

        self.details_button.setEnabled(available)
        self.verify_button.setEnabled(available)
        self.copy_button.setEnabled(available)
        if self.copies_button is not None:
            self.copies_button.setEnabled(available)
        if self.work_copy_button is not None:
            self.work_copy_button.setEnabled(available and not self._task_busy)

        if self.hash_view is not None:

            self.hash_view.setPlainText(
                self.hash_text(record)
                if record
                else ""
            )

    def hash_text(self, record):

        return (
            f"MD5\n{record['md5']}\n\n"
            f"SHA-1\n{record['sha1']}\n\n"
            f"SHA-256\n{record['sha256']}"
        )

    def import_evidence(self):

        case_id = self.case_selector.currentData()

        if case_id is None:

            QMessageBox.warning(
                self,
                "Elowen",
                tr("evidence.select_case")
            )

            return

        extensions = " ".join(
            f"*{extension}"
            for extension in SUPPORTED_TYPES
        )

        file_filter = (
            f"{tr('evidence.supported_files')}"
            f" ({extensions});;"
            f"{tr('evidence.all_files')} (*)"
        )

        files, _ = QFileDialog.getOpenFileNames(
            self,
            tr("evidence.select_files"),
            "",
            file_filter
        )

        if not files:
            return

        case = self.case_manager.get_case(case_id)

        investigator, accepted = QInputDialog.getText(
            self,
            tr("evidence.responsible_title"),
            tr("evidence.responsible_prompt"),
            text=case["investigator"] if case else ""
        )

        if not accepted:
            return

        if not investigator.strip():

            QMessageBox.warning(
                self,
                tr("common.validation"),
                tr("evidence.responsible_required")
            )

            return

        paths = [Path(file_path) for file_path in files]
        key = self._task_key("import")

        def import_files():
            imported = 0
            errors = []
            for file_path in paths:
                try:
                    self.evidence_manager.import_evidence(
                        case_id=case_id,
                        source_path=file_path,
                        imported_by=investigator,
                    )
                    imported += 1
                except Exception as error:
                    errors.append((file_path.name, type(error).__name__))
            return {"selected": len(paths), "imported": imported, "errors": errors}

        self._start_task(key, "import", import_files, operation_type="evidence_import",
            context={"case_id":case_id}, resource_keys=())

    def _task_key(self, name):
        return f"{self._task_prefix}:file-operation"

    def _start_task(self, key, kind, operation, *, operation_type=None, context=None, resource_keys=()):
        if not self.task_runner.start(key, operation,operation_type=operation_type or kind,
                component="EvidencePage" if self.mode=="evidence" else "IntegrityPage",
                owner_id=self.operation_owner_id, context=context or {},resource_keys=resource_keys):
            return False
        self._pending_tasks[key] = kind
        self._task_busy = True
        self.operation_status.setText(tr("workcopy.busy"))
        self.progress.show()
        self.import_button.setEnabled(False)
        if self.work_copy_button is not None:
            self.work_copy_button.setEnabled(False)
        self.verify_button.setEnabled(False)
        return True

    def _task_succeeded(self, key, result):
        kind = self._pending_tasks.get(key)
        if kind == "import":
            self.refresh_evidences()
            self.data_changed.emit()
            errors = result["errors"]
            message = tr(
                "workcopy.import_summary",
                selected=result["selected"],
                imported=result["imported"],
                errors=len(errors),
            )
            self.operation_status.setText(message)
            if errors:
                summarized = "\n".join(
                    f"{name}: {error_type}" for name, error_type in errors
                )
                show_async_notification(self, title=tr("evidence.import_result"),
                    summary=message, details=summarized, severity="warning")
        elif kind == "verify":
            self.last_verification[result["evidence_id"]] = result
            self.refresh_evidences()
            self.data_changed.emit()
            self._show_verification_result(result)
        elif kind == "work_copy":
            self.refresh_evidences()
            self.operation_status.setText(tr("workcopy.created"))
            self.data_changed.emit()

    def _task_failed(self, key, error):
        self.operation_status.setText(error)
        kind = self._pending_tasks.get(key)
        if kind == "work_copy":
            message = tr("workcopy.create_error", error=error)
        elif kind == "verify":
            message = f"{tr('integrity.incomplete')}: {error}"
        else:
            message = error
        show_async_notification(self, title=tr("common.error"), summary=message,
            details=error, severity="critical")

    def _task_finished(self, key):
        if key not in self._pending_tasks:
            return
        self._pending_tasks.pop(key, None)
        self._task_busy = bool(self._pending_tasks)
        if not self._task_busy:
            self.progress.hide()
            self.import_button.setEnabled(self.case_selector.currentData() is not None)
            self.selection_changed()

    def create_work_copy(self):
        record = self.selected_record()
        if record is None or self.work_copy_manager is None:
            return

        dialog = QDialog(self)
        dialog.setWindowTitle(tr("workcopy.create"))
        form = QFormLayout(dialog)
        basis = QComboBox()
        basis.addItem(tr("workcopy.declared"), "DECLARED_NAME")
        basis.addItem(tr("workcopy.os_account"), "OS_ACCOUNT")
        actor = QLineEdit()
        actor.setPlaceholderText(tr("workcopy.actor_prompt"))
        def select_actor_basis(index):
            os_account = basis.itemData(index) == "OS_ACCOUNT"
            actor.setEnabled(not os_account)
            actor.setText(getpass.getuser() if os_account else "")

        basis.currentIndexChanged.connect(select_actor_basis)
        purpose = QLineEdit(tr("workcopy.purpose_default"))
        form.addRow(tr("workcopy.actor_basis"), basis)
        form.addRow(tr("workcopy.actor"), actor)
        form.addRow(tr("workcopy.purpose"), purpose)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        actor_basis = basis.currentData()
        operator = actor.text().strip()
        operation_purpose = purpose.text().strip()
        if not operation_purpose or (actor_basis == "DECLARED_NAME" and not operator):
            QMessageBox.warning(self, tr("common.validation"), tr("workcopy.required"))
            return

        evidence_id = record["id"]
        key = self._task_key("work_copy")
        self._start_task(
            key,
            "work_copy",
            lambda: self.work_copy_manager.create_work_copy(
                evidence_id=evidence_id,
                actor=operator or None,
                purpose=operation_purpose,
                actor_basis=actor_basis,
            ),
            operation_type="work_copy_creation",
            context={"case_id":record["case_id"],"evidence_id":evidence_id},
            resource_keys=(f"evidence:{evidence_id}",),
        )

    def show_work_copies(self):
        evidence_id = self.selected_evidence_id()
        if evidence_id is None or self.work_copy_manager is None:
            return
        copies = self.work_copy_manager.list_work_copies(evidence_id)
        if not copies:
            QMessageBox.information(self, tr("workcopy.title"), tr("workcopy.none"))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("workcopy.title"))
        dialog.resize(850, 450)
        layout = QVBoxLayout(dialog)
        text = QTextEdit()
        text.setReadOnly(True)
        text.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        font = text.font()
        font.setFamily("Consolas")
        text.setFont(font)
        text.setPlainText("\n\n".join(
            f"ID: {item['id']}\n{tr('workcopy.created')}: {item['created_at']}\n"
            f"{tr('workcopy.actor')}: {item['created_by']}\n"
            f"{tr('workcopy.purpose')}: {item['purpose']}\n"
            f"MD5: {item['md5']}\nSHA-1: {item['sha1']}\nSHA-256: {item['sha256']}"
            for item in copies
        ))
        layout.addWidget(text)
        close = QPushButton(tr("common.close"))
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        dialog.exec()

    def show_details(self, *_):

        record = self.selected_record()

        if record is None:
            return

        details = "\n".join([
            tr("evidence.identification"),
            "",
            f"{tr('evidence.id')}: {record['id']}",
            f"{tr('common.file')}: {record['filename']}",
            (
                f"{tr('common.type')}: "
                f"{type_label(record['evidence_type'])}"
            ),
            f"{tr('workcopy.original_size')}: {record['size_bytes']}",
            (
                f"{tr('workcopy.observed_size')}: "
                f"{self.last_verification.get(record['id'], {}).get('observed_size_bytes')}"
                if record['id'] in self.last_verification
                else f"{tr('workcopy.observed_size')}: {tr('integrity.not_checked')}"
            ),
            "",
            tr("evidence.preservation"),
            "",
            f"{tr('evidence.original_path')}: {record['original_path']}",
            f"{tr('evidence.stored_path')}: {record['stored_path']}",
            f"{tr('evidence.responsible')}: {record['imported_by']}",
            f"{tr('evidence.modified_at')}: {record['source_modified_at']}",
            f"{tr('evidence.imported_at')}: {record['imported_at']}",
            "",
            tr("integrity.heading"),
            "",
            (
                f"{tr('common.status')}: "
                f"{status_label(record['integrity_status'])}"
            ),
            f"{tr('integrity.last_check')}: {record['last_verified_at']}",
            "",
            self.hash_text(record),
        ])

        dialog = QDialog(self)

        dialog.setWindowTitle(
            f"Elowen | {tr('evidence.details')}"
        )

        dialog.resize(740, 580)

        layout = QVBoxLayout(dialog)

        title = QLabel(record["filename"])

        title.setTextFormat(
            Qt.TextFormat.PlainText
        )

        title.setObjectName("pageTitle")
        title.setWordWrap(True)

        layout.addWidget(title)

        text = QTextEdit()

        text.setReadOnly(True)
        text.setPlainText(details)

        layout.addWidget(text)

        close_button = QPushButton(
            tr("common.close")
        )

        close_button.clicked.connect(
            dialog.accept
        )

        layout.addWidget(
            close_button,
            alignment=Qt.AlignmentFlag.AlignRight
        )

        dialog.exec()

    def copy_hashes(self):

        record = self.selected_record()

        if record is None:
            return

        QApplication.clipboard().setText(
            self.hash_text(record)
        )

        QMessageBox.information(
            self,
            "Elowen",
            tr("integrity.copied")
        )

    def verify_selected(self):

        evidence_id = self.selected_evidence_id()

        if evidence_id is None:
            return
        key = self._task_key("verify")

        def verify():
            result = self.evidence_manager.verify_evidence(evidence_id)
            result["evidence_id"] = evidence_id
            return result

        record=self.evidence_manager.get_evidence(evidence_id)
        self._start_task(key, "verify", verify,operation_type="evidence_integrity_verification",
            context={"case_id":record["case_id"] if record else None,"evidence_id":evidence_id},
            resource_keys=(f"evidence:{evidence_id}",))

    def _show_verification_result(self, result):
        status = result["status"]

        if status == "VERIFIED":

            match = tr("integrity.match")
            summary = tr("integrity.success_message")
            details = (f"MD5: {match}\nSHA-1: {match}\nSHA-256: {match}")
            self.operation_status.setText(tr("integrity.verified"))
            show_async_notification(self, title=tr("integrity.success_title"),
                summary=summary, details=details, severity="information")

        elif status == "MODIFIED":

            lines = [
                tr("integrity.changed")
            ]

            for algorithm in (
                "md5", "sha1", "sha256"
            ):

                state = tr(
                    "integrity.match"
                    if result["comparison"].get(algorithm)
                    else "integrity.mismatch"
                )

                hash_name = {
                    "md5": "MD5",
                    "sha1": "SHA-1",
                    "sha256": "SHA-256",
                }[algorithm]
                lines.append(
                    f"\n{hash_name}: {state}\n"
                    f"{tr('integrity.expected')}: "
                    f"{result['expected'][algorithm]}\n"
                    f"{tr('integrity.calculated')}: "
                    f"{result['calculated'][algorithm]}"
                )

            message = "\n".join(lines)
            self.operation_status.setText(tr("integrity.modified"))
            show_async_notification(self, title=tr("integrity.alert"),
                summary=tr("integrity.changed"), details=message, severity="warning")

        else:

            message = status_label(status)
            self.operation_status.setText(message)
            show_async_notification(self, title=tr("integrity.incomplete"),
                summary=message, severity="warning")
