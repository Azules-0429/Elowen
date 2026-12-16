
from PySide6.QtCore import QDate

from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QFormLayout,
    QLineEdit,
    QTextEdit,
    QDateEdit,
    QPushButton,
    QHBoxLayout,
    QLabel,
    QMessageBox,
)

from elowen.ui.language_manager import tr


class CaseDialog(QDialog):

    def __init__(self, manager, parent=None):

        super().__init__(parent)

        self.manager = manager
        self.case_id = None

        self.setWindowTitle(
            f"Elowen | {tr('case.new')}"
        )

        self.setMinimumWidth(550)

        layout = QVBoxLayout(self)

        layout.setContentsMargins(
            28, 28, 28, 28
        )

        layout.setSpacing(16)

        title = QLabel(tr("case.title"))
        title.setObjectName("pageTitle")

        subtitle = QLabel(
            tr("case.subtitle")
        )

        subtitle.setObjectName("subtitle")
        subtitle.setWordWrap(True)

        layout.addWidget(title)
        layout.addWidget(subtitle)

        form = QFormLayout()
        form.setSpacing(12)

        self.case_number = QLineEdit()

        self.case_number.setPlaceholderText(
            "ELO-2026-001"
        )

        self.case_name = QLineEdit()

        self.case_name.setPlaceholderText(
            tr("case.name_placeholder")
        )

        self.investigator = QLineEdit()

        self.investigator.setPlaceholderText(
            tr("case.investigator_placeholder")
        )

        self.analysis_date = QDateEdit()

        self.analysis_date.setDate(
            QDate.currentDate()
        )

        self.analysis_date.setCalendarPopup(True)

        self.analysis_date.setDisplayFormat(
            "yyyy-MM-dd"
        )

        self.evidence_type = QLineEdit("WhatsApp")
        self.evidence_type.setReadOnly(True)

        self.description = QTextEdit()

        self.description.setPlaceholderText(
            tr("case.description_placeholder")
        )

        self.description.setFixedHeight(100)

        self.observations = QTextEdit()

        self.observations.setPlaceholderText(
            tr("case.observations_placeholder")
        )

        self.observations.setFixedHeight(75)

        form.addRow(
            tr("case.number") + ":",
            self.case_number
        )

        form.addRow(
            tr("case.name") + ":",
            self.case_name
        )

        form.addRow(
            tr("common.investigator") + ":",
            self.investigator
        )

        form.addRow(
            tr("case.analysis_date") + ":",
            self.analysis_date
        )

        form.addRow(
            tr("case.evidence_type") + ":",
            self.evidence_type
        )

        form.addRow(
            tr("common.description") + ":",
            self.description
        )

        form.addRow(
            tr("common.observations") + ":",
            self.observations
        )

        layout.addLayout(form)

        buttons = QHBoxLayout()
        buttons.addStretch()

        cancel_button = QPushButton(
            tr("common.cancel")
        )

        cancel_button.clicked.connect(
            self.reject
        )

        save_button = QPushButton(
            tr("case.create")
        )

        save_button.clicked.connect(
            self.save_case
        )

        buttons.addWidget(cancel_button)
        buttons.addWidget(save_button)

        layout.addLayout(buttons)

    def save_case(self):

        required_fields = [
            (
                self.case_number.text(),
                tr("case.number")
            ),
            (
                self.case_name.text(),
                tr("case.name")
            ),
            (
                self.investigator.text(),
                tr("common.investigator")
            ),
            (
                self.description.toPlainText(),
                tr("common.description")
            ),
        ]

        missing = [
            label
            for value, label in required_fields
            if not value.strip()
        ]

        if missing:

            QMessageBox.warning(
                self,
                tr("common.validation"),
                "\n".join(missing)
            )

            return

        try:

            self.case_id = self.manager.create_case(
                case_number=self.case_number.text(),
                name=self.case_name.text(),
                investigator=self.investigator.text(),
                analysis_date=(
                    self.analysis_date.date()
                    .toString("yyyy-MM-dd")
                ),
                evidence_type=self.evidence_type.text(),
                description=self.description.toPlainText(),
                observations=self.observations.toPlainText(),
            )

        except ValueError as error:

            QMessageBox.warning(
                self,
                tr("common.validation"),
                tr(
                    "case.save_error",
                    error=str(error)
                )
            )

            return

        except Exception as error:

            QMessageBox.critical(
                self,
                tr("common.error"),
                tr(
                    "case.save_error",
                    error=str(error)
                )
            )

            return

        QMessageBox.information(
            self,
            tr("case.saved_title"),
            tr("case.saved_message")
        )

        self.accept()
