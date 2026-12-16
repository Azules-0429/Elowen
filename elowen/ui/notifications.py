"""Shared, non-blocking notices for asynchronous forensic operations."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox


def show_async_notification(parent, *, title, summary, details=None, severity="warning"):
    """Show an owned notification without entering a nested modal event loop.

    The page status remains the persistent summary. A single modeless message
    box per page exposes technical details and is replaced by a newer notice.
    """
    previous = getattr(parent, "_async_notification_dialog", None)
    if previous is not None:
        try:
            previous.close()
            previous.deleteLater()
        except RuntimeError:
            pass

    dialog = QMessageBox(parent)
    dialog.setWindowTitle(str(title))
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setText(str(summary))
    dialog.setStandardButtons(QMessageBox.StandardButton.Close)
    dialog.setIcon({
        "critical": QMessageBox.Icon.Critical,
        "information": QMessageBox.Icon.Information,
        "warning": QMessageBox.Icon.Warning,
    }.get(severity, QMessageBox.Icon.Warning))
    diagnostic = str(details) if details not in (None, "") else ""
    if diagnostic and diagnostic != str(summary):
        dialog.setDetailedText(diagnostic[:20000])
    dialog.setModal(False)
    dialog.setWindowModality(Qt.WindowModality.NonModal)
    parent._async_notification_dialog = dialog
    dialog.show()
    return dialog
