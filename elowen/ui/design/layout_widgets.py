"""Presentation-only layout helpers; no case state or forensic operations."""

from PySide6.QtCore import QEvent, QObject, QTimer, Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractScrollArea, QAbstractSpinBox, QComboBox,
    QHeaderView, QLabel, QLineEdit, QSizePolicy, QStyle, QToolButton,
    QVBoxLayout, QWidget,
)

from elowen.ui.design.metrics import (SIDEBAR_COMPACT_WIDTH, reserve_spinbox_text_gap,
    sidebar_expanded_width)


class LayoutRefreshFilter(QObject):
    """Observe native layout changes without starting application operations."""

    def __init__(self, widgets, callback, parent):
        super().__init__(parent)
        self._callback = callback
        for widget in widgets:
            widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest,
                QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.Show):
            self._callback()
        return False


class SidebarGeometryController(QObject):
    """One measured width policy for branding, navigation and compact mode."""

    def __init__(self, sidebar, labels, buttons, scroll, preferences):
        super().__init__(sidebar)
        self.sidebar, self.labels, self.buttons = sidebar, labels, tuple(buttons)
        self.scroll, self.preferences = scroll, preferences
        self._collapsed = False
        self._pending = self._refreshing = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._refresh_pending)
        self._observer = LayoutRefreshFilter((sidebar, scroll.viewport(), *labels,
            *self.buttons, preferences), self.schedule, self)

    def set_collapsed(self, collapsed):
        self._collapsed = bool(collapsed)
        self.refresh()

    def schedule(self):
        if not self._pending and not self._refreshing:
            self._pending = True
            self._timer.start()

    def _refresh_pending(self):
        self._pending = False
        self.refresh()

    def refresh(self):
        if self._refreshing:
            return
        self._refreshing = True
        try:
            width = SIDEBAR_COMPACT_WIDTH if self._collapsed else sidebar_expanded_width(
                self.sidebar, self.labels, self.buttons, self.scroll, self.preferences)
            if self.sidebar.minimumWidth() != width or self.sidebar.maximumWidth() != width:
                # Fixed to a measured requirement, not an unconditional 220 px.
                self.sidebar.setFixedWidth(width)
        finally:
            self._refreshing = False


class CollapsibleSection(QWidget):
    """Hide a native layout completely without duplicating its controls."""

    expanded_changed = Signal(bool)

    def __init__(self, title, *, expanded=True, parent=None):
        super().__init__(parent)
        self.setObjectName("studioSection")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.toggle = QToolButton()
        self.toggle.setObjectName("sectionToggle")
        self.toggle.setText(title)
        self.toggle.setCheckable(True)
        self.toggle.setChecked(expanded)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.content = QWidget()
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(12, 8, 12, 12)
        self.content_layout.setSpacing(10)
        layout.addWidget(self.toggle)
        layout.addWidget(self.content)
        self._set_content_visible(expanded)
        self.toggle.toggled.connect(self._set_content_visible)

    def _set_content_visible(self, expanded):
        self.content.setVisible(expanded)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.updateGeometry()
        self.expanded_changed.emit(expanded)

    def set_expanded(self, expanded):
        self.toggle.setChecked(bool(expanded))


def labelled_field(text, control):
    """Place an existing control below its label using active font metrics."""
    field = QWidget()
    field.setMinimumWidth(0)
    field.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    layout = QVBoxLayout(field)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(5)
    label = QLabel(text)
    label.setObjectName("eieFieldLabel")
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setBuddy(control)
    label.ensurePolished()
    label.setMinimumHeight(QFontMetrics(label.font()).height())
    if isinstance(control, (QComboBox, QLineEdit, QAbstractSpinBox)):
        control.ensurePolished()
        if isinstance(control, QAbstractSpinBox):
            reserve_spinbox_text_gap(control)
        frame = max(1, control.style().pixelMetric(QStyle.PixelMetric.PM_DefaultFrameWidth))
        control.setMinimumHeight(max(36, control.minimumHeight(),
            control.minimumSizeHint().height(), QFontMetrics(control.font()).height() + 14 + 2 * frame))
        control.setMinimumWidth(0)
        control.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    layout.addWidget(label)
    layout.addWidget(control)
    field.label = label
    field.control = control
    return field


def readable_table_columns(table, minimum_widths):
    """Keep full default headers and allow manual resize/local horizontal scroll."""
    header = table.horizontalHeader()
    header.ensurePolished()
    header.setStretchLastSection(False)
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    metrics = QFontMetrics(header.font())
    header.setMinimumSectionSize(max(56, metrics.horizontalAdvance("MMMM") + 24))
    header.setMinimumHeight(max(header.minimumHeight(), metrics.height() + 18))
    for column, minimum in enumerate(minimum_widths):
        item = table.horizontalHeaderItem(column)
        if item is not None:
            item.setToolTip(item.text())
            table.setColumnWidth(column, max(minimum, metrics.horizontalAdvance(item.text()) + 40))
    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    table.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustIgnored)
