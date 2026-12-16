"""In-memory QtPdf page rendering; no browser or external process is used."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QSize, QEventLoop, QTimer, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtPdf import QPdfDocument


def render_pdf_page(payload: bytes, page_index: int, *, max_dimension=2048,
                    max_pixels=8_000_000):
    if not isinstance(payload, bytes) or len(payload) > 64 * 1024 * 1024:
        raise ValueError("PDF payload is invalid or exceeds the configured read limit.")
    if type(page_index) is not int or page_index < 0:
        raise ValueError("PDF page index must be a nonnegative integer.")
    if type(max_dimension) is not int or max_dimension < 1 or type(max_pixels) is not int or max_pixels < 1:
        raise ValueError("PDF render dimensions must be positive integers.")
    buffer = QBuffer()
    buffer.setData(QByteArray(payload))
    if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
        raise ValueError("PDF memory buffer could not be opened.")
    document = QPdfDocument()
    try:
        # In PySide6 6.12 the QIODevice overload returns None and completes
        # asynchronously. Only the filename overload returns an Error value.
        document.load(buffer)
        if document.status() == QPdfDocument.Status.Loading:
            loop = QEventLoop()
            timeout = QTimer(loop)
            timeout.setSingleShot(True)
            document.statusChanged.connect(loop.quit)
            timeout.timeout.connect(loop.quit)
            if document.status() == QPdfDocument.Status.Loading:
                timeout.start(5000)
                loop.exec()
            timeout.stop()
            try:
                document.statusChanged.disconnect(loop.quit)
            except (RuntimeError, TypeError):
                pass
        if document.status() != QPdfDocument.Status.Ready:
            raise ValueError(
                "QtPdf could not load the PDF bytes "
                f"(status={document.status().name}, error={document.error().name}).")
        if page_index >= document.pageCount():
            raise ValueError("PDF page index is outside the document.")
        points = document.pagePointSize(page_index)
        width, height = max(1, round(points.width())), max(1, round(points.height()))
        scale = min(1.0, max_dimension / width, max_dimension / height,
                    (max_pixels / (width * height)) ** 0.5)
        size = QSize(max(1, round(width * scale)), max(1, round(height * scale)))
        image = document.render(page_index, size)
        if image.isNull() or image.width() * image.height() > max_pixels:
            raise ValueError("QtPdf returned an invalid or oversized page image.")
        # QtPdf may return transparent page pixels. Composite onto a white paper
        # surface so the document retains its paper color in either app theme.
        page = QImage(size, QImage.Format.Format_RGB32)
        if page.isNull():
            raise ValueError("Qt could not allocate the bounded PDF page surface.")
        page.fill(Qt.GlobalColor.white)
        painter = QPainter(page)
        if not painter.isActive():
            raise ValueError("Qt could not compose the PDF page onto its paper surface.")
        try:
            painter.drawImage(0, 0, image)
        finally:
            painter.end()
        return page
    finally:
        document.close()
        buffer.close()
