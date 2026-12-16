"""Font-metric-based minimum sizes for text-bearing Qt controls."""

from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QComboBox,
    QHeaderView,
    QLineEdit,
    QStyle,
    QTextEdit,
    QWidget,
)


_TEXT_CONTROLS = (QAbstractButton, QAbstractSpinBox, QComboBox, QLineEdit, QTextEdit)

SIDEBAR_BASE_WIDTH = 220
SIDEBAR_COMPACT_WIDTH = 76
MEDIA_PANEL_MINIMUM_WIDTHS = (200, 320, 190)
SPINBOX_TEXT_GAP = 2
SPINBOX_VERTICAL_PADDING = 12  # The scoped QSS uses 6 px at each vertical edge.


def reserve_spinbox_text_gap(spinbox):
    """Separate editable glyphs from inclusive native subcontrol borders."""
    editor = spinbox.lineEdit()
    editor.ensurePolished()
    margins = editor.textMargins()
    editor.setTextMargins(max(SPINBOX_TEXT_GAP, margins.left()), margins.top(),
        max(SPINBOX_TEXT_GAP, margins.right()), margins.bottom())
    frame = max(1, spinbox.style().pixelMetric(QStyle.PixelMetric.PM_DefaultFrameWidth, None, spinbox))
    editor_frame = max(1, editor.style().pixelMetric(QStyle.PixelMetric.PM_DefaultFrameWidth, None, editor))
    # The existing readability pass also measures the embedded QLineEdit.
    # Reserve its eventual minimum plus the spinbox's own padding/frame, so
    # Qt need not enlarge that child beyond SC_SpinBoxEditField afterwards.
    editor_height = max(editor.minimumHeight(), editor.minimumSizeHint().height(),
        QFontMetrics(editor.font()).height() + 10 + 2 * editor_frame)
    spinbox.setMinimumHeight(max(spinbox.minimumHeight(),
        editor_height + SPINBOX_VERTICAL_PADDING + 2 * frame))


def sidebar_expanded_width(sidebar, labels, buttons, scroll, preferences):
    """Measure independent content requirements, never the previous allocation."""
    margins = sidebar.layout().contentsMargins()
    label_width = 0
    for label in labels:
        label.ensurePolished()
        metrics = QFontMetrics(label.font())
        content = label.contentsMargins()
        glyphs = max(metrics.horizontalAdvance(label.text()), metrics.boundingRect(label.text()).width())
        label_width = max(label_width, label.sizeHint().width(), label.minimumSizeHint().width(),
            glyphs + content.left() + content.right() + 2 * label.margin() + 2)
    button_width = 0
    for button in buttons:
        button.ensurePolished()
        button_width = max(button_width, button.sizeHint().width(),
            button.minimumSizeHint().width(), button.minimumWidth())
    bar = scroll.verticalScrollBar()
    bar.ensurePolished()
    # Reserve the bar even before it becomes visible, avoiding width oscillation.
    chrome = 2 * scroll.frameWidth() + max(bar.sizeHint().width(),
        scroll.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, scroll))
    preferences.ensurePolished()
    inner = max(label_width, button_width + chrome + 2, preferences.minimumSizeHint().width())
    return max(SIDEBAR_BASE_WIDTH, margins.left() + inner + margins.right())


def media_panel_minimum_widths(splitter):
    """Read native constraints without activating/reallocating layouts mid-snapshot."""
    widths = []
    for index, baseline in enumerate(MEDIA_PANEL_MINIMUM_WIDTHS):
        pane = splitter.widget(index)
        layout = pane.layout()
        widths.append(max(baseline, pane.minimumWidth(), pane.minimumSizeHint().width(),
            layout.minimumSize().width() if layout is not None else 0))
    return tuple(widths)


def media_splitter_available_width(splitter, panel_indices=None):
    """Subtract effective handles; prospective hidden handles use their nominal width."""
    indices = tuple(panel_indices) if panel_indices is not None else tuple(
        index for index in range(splitter.count()) if not splitter.widget(index).isHidden())
    occupied = 0
    for index in indices[1:]:
        handle = splitter.handle(index)
        occupied += (handle.width() if not handle.isHidden() and handle.width() > 0
            else splitter.handleWidth())
    return max(0, splitter.contentsRect().width() - occupied)


def allocate_panel_sizes(available, minima, weights):
    """Return a feasible integer allocation, or None instead of violating minima."""
    available = max(0, int(available))
    minima = tuple(max(0, int(value)) for value in minima)
    if len(minima) != len(weights) or not weights or any(value <= 0 for value in weights):
        raise ValueError("Panel weights must be positive and match the minima.")
    if sum(minima) > available:
        return None
    total_weight = sum(weights)
    desired = [int(available * weight / total_weight) for weight in weights[:-1]]
    desired.append(available - sum(desired))
    sizes = [max(minimum, target) for minimum, target in zip(minima, desired)]
    excess = sum(sizes) - available
    while excess:
        index = max(range(len(sizes)), key=lambda item: sizes[item] - minima[item])
        step = min(excess, sizes[index] - minima[index])
        sizes[index] -= step
        excess -= step
    return sizes


def apply_readable_control_metrics(root: QWidget) -> int:
    """Set logical minimum heights from each widget's active font metrics.

    The stylesheet controls vertical padding; this function adds the measured
    glyph height and native frame allowance so platform/DPI font substitution
    cannot clip the text. It never fixes a control to one height.
    """
    updated = 0
    for widget in root.findChildren(QWidget):
        if isinstance(widget, _TEXT_CONTROLS):
            font_height = QFontMetrics(widget.font()).height()
            frame = max(1, widget.style().pixelMetric(
                QStyle.PixelMetric.PM_DefaultFrameWidth, None, widget))
            vertical_inset = 12 if isinstance(widget, QAbstractButton) else 10
            required = font_height + vertical_inset + 2 * frame
            if widget.minimumHeight() < required:
                widget.setMinimumHeight(required)
                updated += 1
            if isinstance(widget, QComboBox):
                widget.setToolTip(widget.currentText())
                if not widget.property("elowen_metric_tooltip_connected"):
                    widget.currentIndexChanged.connect(
                        lambda _index, combo=widget: combo.setToolTip(combo.currentText()))
                    widget.setProperty("elowen_metric_tooltip_connected", True)
        elif isinstance(widget, QHeaderView) and widget.orientation().name == "Horizontal":
            font_height = QFontMetrics(widget.font()).height()
            required = font_height + 14
            if widget.minimumHeight() < required:
                widget.setMinimumHeight(required)
                updated += 1
    return updated
