"""Integrated autonomous analysis, media, communication network and findings UI."""

from __future__ import annotations

import json
import hashlib
import math
import uuid
import numpy as np
from contextlib import closing
from fractions import Fraction
from pathlib import Path, PurePosixPath

from PySide6.QtCore import (Qt, QObject, Signal, QByteArray, QBuffer, QIODevice, QTimer, QSize,
    QElapsedTimer, QRectF, QSignalBlocker)
from PySide6.QtGui import QIcon, QImage, QPixmap, QTransform, QPainter, QPen, QColor
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices, QtAudio
from PySide6.QtWidgets import (QAbstractItemView, QAbstractScrollArea, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout,
    QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QSpinBox,
    QSizePolicy, QTabWidget, QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget, QScrollArea, QSlider,
    QTreeWidget, QTreeWidgetItem, QHeaderView, QSplitter, QStackedWidget,
    QGraphicsView, QGraphicsScene, QGraphicsPixmapItem, QToolButton, QFrame, QStyle)

from elowen.analysis.findings_manager import FindingsManager
from elowen.analysis.intelligence_engine import IntelligenceEngine
from elowen.analysis.pattern_detector import RULES
from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.database.connection import get_connection
from elowen.application.multimedia_navigation import MultimediaNavigationService
from elowen.application.multimedia_service import MultimediaService
from elowen.domain.contracts import MediaNavigationResolution
from elowen.domain.contracts import OperationAdmissionStatus
from elowen.infrastructure.repositories.multimedia_repository import MultimediaRepository
from elowen.ui.language_manager import get_language_manager, tr
from elowen.ui.design.tokens import THEMES
from elowen.ui.notifications import show_async_notification
from elowen.ui.table_utils import configure_read_only_table, make_table_item_read_only
from elowen.ui.task_runner import TaskSubmission, connect_operation_results
from elowen.ui.design.layout_widgets import (CollapsibleSection, LayoutRefreshFilter,
    labelled_field, readable_table_columns)
from elowen.ui.design.metrics import (allocate_panel_sizes, media_panel_minimum_widths,
    media_splitter_available_width)


_UNSET_RUN_SELECTION = object()


def _audio_is_no_error(error) -> bool:
    """Handle both PySide6 6.12 QtAudio.Error and legacy QAudio.Error enums."""
    if error is None:
        return True
    return int(getattr(error, "value", error)) == 0


def _audio_error_code_str(error) -> str:
    return str(int(getattr(error, "value", error)))


def _audio_state_is(state, *names: str) -> bool:
    """Match sink state across QtAudio.State and QAudio.State enum classes."""
    state_name = getattr(state, "name", None)
    if state_name in names:
        return True
    allowed = set()
    for name in names:
        for enum_cls in (QtAudio.State, QAudio.State):
            if hasattr(enum_cls, name):
                allowed.add(getattr(enum_cls, name))
    return state in allowed


class _ProgressSignals(QObject):
    progress = Signal(int, str)


class _MediaGraphicsView(QGraphicsView):
    """Viewport-stable viewer for verified image and video frames.

    ``QGraphicsView`` can derive its preferred size from the current scene.
    A 4K frame would then become the splitter's preferred width and the whole
    media studio would grow while video plays.  The viewer is a viewport, not
    a content-sized label, so its size hint must stay independent of the frame.
    """

    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustIgnored)
        self.setMinimumSize(0, 0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)

    def sizeHint(self):
        return QSize(480, 320)

    def minimumSizeHint(self):
        return QSize(160, 120)


class IntelligencePage(QWidget):
    context_changed = Signal(object)
    message_reference_requested = Signal(object)
    def __init__(self, case_manager: CaseManager, evidence_manager: EvidenceManager,
                 work_copy_manager: WorkCopyManager, task_runner, parent=None, *,
                 multimedia_repository=None, media_navigation=None, multimedia_service=None):
        super().__init__(parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.cases = case_manager
        self.evidence = evidence_manager
        self.work_copies = work_copy_manager
        self.db_path = case_manager.db_path
        self.engine = IntelligenceEngine(self.db_path, evidence_manager.storage_dir, work_copy_manager.storage_dir)
        self.multimedia_repository = multimedia_repository or MultimediaRepository(self.db_path)
        self.media_navigation = media_navigation or MultimediaNavigationService(
            self.db_path, repository=self.multimedia_repository)
        self.multimedia_service = multimedia_service or MultimediaService(
            self.db_path, evidence_manager, work_copy_manager,
            repository=self.multimedia_repository)
        self.findings = FindingsManager(self.db_path)
        self.runner = task_runner
        self.operation_owner_id = f"intelligence:{id(self)}"
        self._pending_media_attachment_ids = []
        self._pending_media_run_id = None
        self._pending_preview_request = None
        self._active_preview_target = None
        self._last_media_navigation_resolution = None
        self._selected_intelligence_run_id = None
        self._applying_context = False
        self._pending_intelligence_context = None
        self._intelligence_operation_id = None
        self._displayed_intelligence_context = None
        self._media_context_panel_key = None
        self._settings = get_language_manager().settings
        self._media_preferences_restored = False
        self._media_splitter_restored_once = False
        self._media_layout_pending = False
        self._media_layout_applying = False
        self._media_layout_timer = QTimer(self)
        self._media_layout_timer.setSingleShot(True)
        self._media_layout_timer.setInterval(0)
        self._media_layout_timer.timeout.connect(self._run_scheduled_media_layout)
        self._inspector_collapsed = False
        self._inspector_auto_collapsed = False
        self._inspector_previous_size = self._settings.value("media/inspector_size", 280, type=int)
        self._preference_save_timer = QTimer(self)
        self._preference_save_timer.setSingleShot(True)
        self._preference_save_timer.setInterval(500)
        self._preference_save_timer.timeout.connect(self._save_media_preferences)
        self._progress_signals = _ProgressSignals(self)
        self._progress_signals.progress.connect(self._set_progress)
        self._result_router = connect_operation_results(self.runner, self.operation_owner_id,
            self._task_succeeded, self._task_failed, self._task_finished, self)
        self.runner.queued_started.connect(self._queued_preview_started)
        self.runner.queued_discarded.connect(self._queued_preview_discarded)
        self._build()
        self.refresh_cases()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        self.page_title = QLabel(tr("intelligence.title")); self.page_title.setObjectName("pageTitle")
        self.page_subtitle = QLabel(tr("intelligence.subtitle")); self.page_subtitle.setObjectName("subtitle"); self.page_subtitle.setWordWrap(True)
        root.addWidget(self.page_title); root.addWidget(self.page_subtitle)
        self.case_box = QComboBox(); self.case_box.currentIndexChanged.connect(self._case_changed)
        self.analysis_box = QComboBox(); self.analysis_box.currentIndexChanged.connect(self._analysis_changed)
        self.conversation_box = QComboBox()
        self.conversation_box.currentIndexChanged.connect(self._scope_changed)
        self.actor_edit = QLineEdit(); self.actor_edit.setPlaceholderText(tr("intelligence.operator"))
        self.actor_edit.setMinimumHeight(40)
        self.actor_edit.textChanged.connect(self._media_selection_changed)
        self.keyword_edit = QLineEdit(); self.keyword_edit.setPlaceholderText(tr("intelligence.keywords"))
        self.threshold = QSpinBox(); self.threshold.setRange(2, 10000); self.threshold.setValue(25)
        self.perceptual_distance = QSpinBox(); self.perceptual_distance.setRange(0, 16); self.perceptual_distance.setValue(4)
        self.period_start = QLineEdit(); self.period_start.setPlaceholderText(tr("intelligence.period_any"))
        self.period_end = QLineEdit(); self.period_end.setPlaceholderText(tr("intelligence.period_any"))
        self.period_start.textChanged.connect(self._scope_changed)
        self.period_end.textChanged.connect(self._scope_changed)
        self.period_start.textChanged.connect(self._publish_context_changed)
        self.period_end.textChanged.connect(self._publish_context_changed)
        for widget in (self.case_box, self.analysis_box, self.actor_edit, self.keyword_edit,
                       self.period_start, self.period_end, self.threshold, self.perceptual_distance):
            widget.setMinimumWidth(0)
            widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.rules_list = QListWidget()
        self.rules_list.setMinimumHeight(self.fontMetrics().lineSpacing() * 6)
        self.rules_list.setMaximumHeight(self.fontMetrics().lineSpacing() * 10)
        self.rules_list.setUniformItemSizes(True)
        self.rules_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        for rule_id in sorted(RULES):
            item = QListWidgetItem(tr(f"intelligence.rule.{rule_id}")); item.setData(Qt.ItemDataRole.UserRole, rule_id)
            item.setCheckState(Qt.CheckState.Checked); self.rules_list.addItem(item)
        self.scope_label = QLabel(tr("intelligence.scope_one_analysis")); self.scope_label.setWordWrap(True)
        self.local_media_label = QLabel(tr("intelligence.local_media_engine")); self.local_media_label.setWordWrap(True)
        self.intelligence_run_box=QComboBox(); self.intelligence_run_box.setMinimumWidth(0)
        self.intelligence_run_box.currentIndexChanged.connect(self._intelligence_run_selection_changed)
        for selector in (self.case_box, self.analysis_box, self.conversation_box, self.intelligence_run_box):
            selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            selector.setMinimumContentsLength(12)
            selector.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            selector.currentIndexChanged.connect(self._publish_context_changed)
        self.intelligence_config_panel = QWidget(); config_layout = QVBoxLayout(self.intelligence_config_panel)
        self.intelligence_config_panel.setObjectName("eieConfiguration")
        config_layout.setContentsMargins(0, 0, 0, 0)
        self.configuration_section = CollapsibleSection(tr("studio.eie_configuration"))
        self.configuration_scroll = QScrollArea()
        self.configuration_scroll.setWidgetResizable(True)
        self.configuration_scroll.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustToContents)
        self.configuration_scroll.setMinimumSize(0, 0)
        self.configuration_scroll.setMaximumHeight(max(280, self.fontMetrics().lineSpacing() * 19))
        self.configuration_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        configuration_content = QWidget()
        content_layout = QVBoxLayout(configuration_content)
        content_layout.setContentsMargins(0, 0, 0, 0); content_layout.setSpacing(12)
        self.configuration_grid = QGridLayout()
        self.configuration_grid.setHorizontalSpacing(20); self.configuration_grid.setVerticalSpacing(12)
        self.configuration_grid.setColumnStretch(0, 1); self.configuration_grid.setColumnStretch(1, 1)
        self.configuration_fields = {}
        for row, column, key, control in (
                (0, 0, "intelligence.case", self.case_box),
                (0, 1, "intelligence.analysis", self.analysis_box),
                (1, 0, "intelligence.operator", self.actor_edit),
                (1, 1, "intelligence.keywords", self.keyword_edit),
                (2, 0, "intelligence.activity_threshold", self.threshold),
                (2, 1, "intelligence.conversation_scope", self.conversation_box)):
            field = labelled_field(tr(key), control)
            self.configuration_fields[key] = field
            self.configuration_grid.addWidget(field, row, column)
        content_layout.addLayout(self.configuration_grid)
        self.advanced_section = CollapsibleSection(tr("studio.eie_advanced"), expanded=False)
        advanced_grid = QGridLayout(); advanced_grid.setHorizontalSpacing(20); advanced_grid.setVerticalSpacing(12)
        advanced_grid.setColumnStretch(0, 1); advanced_grid.setColumnStretch(1, 1)
        for row, column, key, control in (
                (0, 0, "intelligence.period_from", self.period_start),
                (0, 1, "intelligence.period_to", self.period_end),
                (1, 0, "intelligence.perceptual_distance", self.perceptual_distance)):
            advanced_grid.addWidget(labelled_field(tr(key), control), row, column)
        self.advanced_section.content_layout.addLayout(advanced_grid)
        self.advanced_section.content_layout.addWidget(labelled_field(tr("intelligence.active_rules"), self.rules_list))
        self.advanced_section.content_layout.addWidget(self.scope_label)
        self.advanced_section.content_layout.addWidget(self.local_media_label)
        content_layout.addWidget(self.advanced_section)
        self.configuration_scroll.setWidget(configuration_content)
        self.configuration_section.content_layout.addWidget(self.configuration_scroll)
        config_layout.addWidget(self.configuration_section)
        self.run_button = QPushButton(tr("intelligence.run")); self.run_button.setObjectName("primaryAction")
        self.cancel_button = QPushButton(tr("common.cancel")); self.cancel_button.setEnabled(False)
        self.run_button.clicked.connect(self.run_intelligence); self.cancel_button.clicked.connect(self.cancel_run)
        self.progress = QProgressBar(); self.progress.setRange(0, 100); self.progress.setValue(0)
        self.status_label = QLabel(tr("intelligence.select_analysis")); self.status_label.setWordWrap(True)
        root.addWidget(self.intelligence_config_panel)
        self.execution_section = CollapsibleSection(tr("intelligence.selected_execution"))
        execution_row = QHBoxLayout()
        execution_row.addWidget(self.intelligence_run_box, 1)
        execution_row.addWidget(self.run_button); execution_row.addWidget(self.cancel_button)
        self.progress.setMinimumWidth(80)
        execution_row.addWidget(self.progress, 1)
        self.execution_section.content_layout.addLayout(execution_row)
        # Progress/state belong to EIE, outside both configuration foldouts.
        self.execution_section.content_layout.addWidget(self.status_label)
        root.addWidget(self.execution_section)

        self.tabs = QTabWidget()
        self.network_table = _table((tr("intelligence.network_node"), tr("intelligence.network_kind"),
            tr("intelligence.network_degree"), tr("intelligence.network_messages")))
        self.network_summary = QLabel(); self.network_summary.setWordWrap(True)
        network_panel = QWidget(); network_layout = QVBoxLayout(network_panel)
        self.network_explanation = QLabel(tr("intelligence.network_explanation")); self.network_explanation.setWordWrap(True)
        network_layout.addWidget(self.network_explanation); network_layout.addWidget(self.network_summary)
        self.network_plot = QWidget(); self.network_plot_layout = QVBoxLayout(self.network_plot)
        network_layout.addWidget(self.network_plot, 1); network_layout.addWidget(self.network_table, 2)
        self.tabs.addTab(_scroll_tab(network_panel), tr("intelligence.network"))

        timeline_panel = QWidget(); timeline_layout = QVBoxLayout(timeline_panel)
        self.timeline_warning = QLabel(); self.timeline_warning.setWordWrap(True)
        self.heatmap_host = QWidget(); self.heatmap_layout = QVBoxLayout(self.heatmap_host)
        self.timeline_table = _table((tr("intelligence.timeline_measure"), tr("intelligence.timeline_bucket"), tr("analysis.messages")))
        timeline_layout.addWidget(self.timeline_warning); timeline_layout.addWidget(self.heatmap_host, 1); timeline_layout.addWidget(self.timeline_table, 2)
        self.tabs.addTab(_scroll_tab(timeline_panel), tr("intelligence.timeline"))

        self.finding_filter = QLineEdit(); self.finding_filter.setPlaceholderText(tr("intelligence.finding_filter"))
        self.finding_filter.textChanged.connect(self.refresh_findings)
        self.findings_table = _table((tr("intelligence.finding_title"), tr("intelligence.finding_type"),
            tr("intelligence.finding_status"), tr("intelligence.relevance"), tr("studio.associated_evidences")))
        readable_table_columns(self.findings_table, (220, 150, 170, 120, 180))
        self.findings_table.itemSelectionChanged.connect(self._selection_changed)
        self.findings_table.itemDoubleClicked.connect(self.show_finding_details)
        finding_panel = QWidget(); finding_layout = QVBoxLayout(finding_panel); finding_layout.addWidget(self.finding_filter)
        finding_layout.addWidget(self.findings_table)
        finding_actions = QGridLayout(); finding_actions.setHorizontalSpacing(10); finding_actions.setVerticalSpacing(10)
        self.review_button = QPushButton(tr("intelligence.mark_review")); self.confirm_button = QPushButton(tr("intelligence.confirm"))
        self.reject_button = QPushButton(tr("intelligence.reject")); self.edit_button = QPushButton(tr("intelligence.edit_interpretation"))
        self.manual_button = QPushButton(tr("intelligence.manual")); self.export_button = QPushButton(tr("intelligence.export_findings"))
        self.review_button.clicked.connect(lambda: self._review("UNDER_REVIEW"))
        self.confirm_button.clicked.connect(lambda: self._review("CONFIRMED"))
        self.reject_button.clicked.connect(lambda: self._review("REJECTED"))
        self.edit_button.clicked.connect(self.edit_finding)
        self.manual_button.clicked.connect(self.create_manual_finding)
        self.export_button.clicked.connect(self.export_findings)
        for column, button in enumerate((self.review_button, self.confirm_button, self.reject_button, self.edit_button)):
            button.setEnabled(False); finding_actions.addWidget(button, 0, column)
        finding_actions.addWidget(self.export_button, 1, 0, 1, 2)
        finding_actions.addWidget(self.manual_button, 1, 2, 1, 2)
        finding_layout.addLayout(finding_actions); self.tabs.addTab(_scroll_tab(finding_panel), tr("intelligence.findings"))

        self.media_table = _table((tr("analysis.file"), tr("intelligence.detected_format"),
            tr("common.status"), tr("analysis.availability")))
        self.media_table.verticalHeader().hide()
        self.media_summary = QLabel(tr("intelligence.no_media_results")); self.media_summary.setWordWrap(True)
        readable_table_columns(self.media_table, (180, 110, 120, 150))
        self.media_table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.media_table.horizontalHeader().setStretchLastSection(False)
        self.media_table.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustIgnored)
        for column in range(self.media_table.columnCount()):
            header = self.media_table.horizontalHeaderItem(column)
            if header:
                header.setToolTip(header.text())
        self.media_table.setMinimumHeight(0)
        self.media_table.itemSelectionChanged.connect(self._media_selection_changed)
        self._media_metadata_by_attachment = {}
        self.media_properties = QTreeWidget(); self.media_properties.setColumnCount(2)
        self.media_properties.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.media_properties.setHeaderLabels((tr("intelligence.property"), tr("intelligence.value")))
        self.media_properties.setAlternatingRowColors(True); self.media_properties.setRootIsDecorated(True)
        self.media_properties.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.media_properties.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.media_properties.setMinimumHeight(100)
        media_panel = QWidget(); media_panel.setObjectName("mediaStudio")
        media_layout = QVBoxLayout(media_panel)
        media_layout.setContentsMargins(8, 8, 8, 8); media_layout.setSpacing(6)
        self.media_context_label = QLabel(); self.media_context_label.setObjectName("mediaContextHeader")
        self.media_context_label.setWordWrap(True)
        media_layout.addWidget(self.media_context_label)
        self.media_operator_edit = QLineEdit(); self.media_operator_edit.setPlaceholderText(tr("intelligence.operator"))
        self.media_operator_edit.setText(self.actor_edit.text())
        self.media_operator_edit.textChanged.connect(lambda value: self.actor_edit.setText(value)
            if self.actor_edit.text() != value else None)
        self.actor_edit.textChanged.connect(lambda value: self.media_operator_edit.setText(value)
            if self.media_operator_edit.text() != value else None)
        context_row = QHBoxLayout()
        context_row.addWidget(self.media_operator_edit, 1)
        self.media_summary_toggle = QToolButton()
        self.media_summary_toggle.setText(tr("studio.media_summary"))
        self.media_summary_toggle.setCheckable(True)
        self.media_summary_toggle.toggled.connect(self.media_summary.setVisible)
        context_row.addWidget(self.media_summary_toggle)
        media_layout.addLayout(context_row)
        media_layout.addWidget(self.media_summary)
        self.media_summary.hide()
        inventory_tools = QVBoxLayout()
        inventory_tools.setSpacing(5)
        self.media_search = QLineEdit(); self.media_search.setPlaceholderText(tr("intelligence.media_search"))
        self.media_search.setToolTip(tr("intelligence.media_search"))
        self.media_search.setClearButtonEnabled(True)
        self.media_search.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.media_search.textChanged.connect(self._apply_media_filter)
        self.media_type_filter = QComboBox()
        self.media_type_filter.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        for key, value in (("intelligence.media_filter_all", "ALL"),
                           ("intelligence.media_filter_images", "IMAGE"),
                           ("intelligence.media_filter_audio", "AUDIO"),
                           ("intelligence.media_filter_video", "VIDEO"),
                           ("intelligence.media_filter_other", "OTHER")):
            self.media_type_filter.addItem(tr(key), value)
        self.media_type_filter.currentIndexChanged.connect(self._apply_media_filter)
        filter_row = QHBoxLayout()
        filter_row.addWidget(self.media_type_filter, 1)
        inventory_tools.addWidget(self.media_search)
        inventory_tools.addLayout(filter_row)
        self.media_inventory_tools = QWidget(); self.media_inventory_tools.setLayout(inventory_tools)
        self.preview_button = QPushButton(tr("intelligence.safe_preview_short"))
        self.preview_button.setToolTip(tr("intelligence.safe_preview"))
        self.preview_button.setEnabled(False)
        # QPushButton.clicked carries a bool.  A direct connection to a slot with
        # an optional attachment_id would receive False and reject the selection.
        self.preview_button.clicked.connect(lambda *_: self.preview_selected_image())
        inventory_tools.addWidget(self.preview_button)
        self.play_audio_button = QPushButton(tr("intelligence.play_audio_short"))
        self.play_audio_button.setToolTip(tr("intelligence.play_audio"))
        self.play_audio_button.setEnabled(False)
        self.play_audio_button.clicked.connect(self.play_selected_audio)
        self.stop_audio_button = QPushButton(tr("intelligence.stop_audio_short"))
        self.stop_audio_button.setToolTip(tr("intelligence.stop_audio"))
        self.stop_audio_button.setEnabled(False)
        self.stop_audio_button.clicked.connect(self.stop_audio)
        self._audio_sink = None; self._audio_buffer = None; self._audio_data = None
        self._audio_generation = 0
        self._audio_operation_id = None
        self._audio_terminal_state = None
        self._audio_restarting = False
        self._selected_media_attachment_id = None
        self._preview_attachment_id = None
        self._audio_attachment_id = None
        self._audio_run_id = None; self._audio_device_id = None; self._audio_format = None
        self._audio_duration_ms = 0; self._audio_duration_hint_ms = 0
        self._audio_position_base_ms = 0
        self._audio_test_mode = False
        self._audio_slider_updating = False; self._audio_seek_was_playing = False
        self.audio_output_box = QComboBox(); self.audio_output_box.setMinimumWidth(0)
        self.audio_output_box.currentIndexChanged.connect(self._audio_output_changed)
        self.audio_position_slider = QSlider(Qt.Orientation.Horizontal)
        self.audio_position_slider.setRange(0, 0); self.audio_position_slider.setEnabled(False)
        self.audio_position_slider.sliderReleased.connect(self._seek_audio)
        self.audio_time_label = QLabel("00:00 / 00:00")
        self.audio_volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.audio_volume_slider.setRange(0, 100); self.audio_volume_slider.setValue(80)
        self.audio_volume_slider.valueChanged.connect(self._set_audio_volume)
        self.audio_mute_button = QPushButton(tr("intelligence.audio_mute"))
        self.audio_mute_button.setCheckable(True); self.audio_mute_button.setEnabled(False)
        self.audio_mute_button.toggled.connect(self._toggle_audio_mute)
        self._audio_timer = QTimer(self); self._audio_timer.setInterval(100); self._audio_timer.timeout.connect(self._update_audio_position)
        self._media_devices = QMediaDevices(self)
        self._media_devices.audioOutputsChanged.connect(self._refresh_audio_outputs)
        self._refresh_audio_outputs()
        self.audio_controls = QWidget(); audio_layout = QVBoxLayout(self.audio_controls)
        audio_layout.setContentsMargins(4, 4, 4, 4); audio_layout.setSpacing(6)
        self.audio_waveform = QLabel(tr("intelligence.audio_waveform_pending"))
        self.audio_waveform.setObjectName("audioWaveform")
        self.audio_waveform.setWordWrap(True)
        self.audio_waveform.setMinimumHeight(64)
        self.audio_waveform.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.audio_waveform.setAlignment(Qt.AlignmentFlag.AlignCenter)
        audio_layout.addWidget(self.audio_waveform)
        audio_btn_row = QHBoxLayout(); audio_btn_row.setSpacing(4)
        self.pause_audio_button = QPushButton(tr("intelligence.pause_audio")); self.pause_audio_button.setEnabled(False)
        self.resume_audio_button = QPushButton(tr("intelligence.resume_audio")); self.resume_audio_button.setEnabled(False)
        self.pause_audio_button.clicked.connect(self.pause_audio); self.resume_audio_button.clicked.connect(self.resume_audio)
        self.audio_test_button = QPushButton(tr("intelligence.audio_test_short"))
        self.audio_test_button.setToolTip(tr("intelligence.audio_test_output_help"))
        self.audio_test_button.clicked.connect(self.test_audio_output)
        for btn in (self.play_audio_button, self.pause_audio_button, self.resume_audio_button,
                    self.stop_audio_button):
            btn.setMinimumWidth(0)
            # Preferred, not Ignored: with a trailing stretch, Ignored can
            # collapse the button to zero width and hide every control.
            btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            audio_btn_row.addWidget(btn)
        audio_btn_row.addStretch(1)
        audio_layout.addLayout(audio_btn_row)
        audio_test_row = QHBoxLayout(); audio_test_row.setSpacing(4)
        self.audio_test_button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        audio_test_row.addWidget(self.audio_test_button)
        audio_test_row.addStretch(1)
        audio_layout.addLayout(audio_test_row)
        audio_pos_row = QHBoxLayout(); audio_pos_row.setSpacing(8)
        audio_pos_row.addWidget(QLabel(tr("intelligence.audio_position")))
        audio_pos_row.addWidget(self.audio_position_slider, 1)
        audio_pos_row.addWidget(self.audio_time_label)
        audio_layout.addLayout(audio_pos_row)
        audio_vol_row = QHBoxLayout(); audio_vol_row.setSpacing(8)
        audio_vol_row.addWidget(QLabel(tr("intelligence.audio_volume")))
        audio_vol_row.addWidget(self.audio_volume_slider, 1)
        self.audio_volume_value = QLabel("80 %")
        self.audio_volume_value.setMinimumWidth(42)
        self.audio_volume_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        audio_vol_row.addWidget(self.audio_volume_value)
        audio_vol_row.addWidget(self.audio_mute_button)
        audio_layout.addLayout(audio_vol_row)
        self.audio_volume_slider.valueChanged.connect(self._update_audio_volume_label)
        self._update_audio_volume_label(self.audio_volume_slider.value())
        self.audio_diagnostic_label = QLabel(tr("intelligence.audio_output_diagnostic_idle"))
        self.audio_diagnostic_label.setObjectName("mediaDiagnostic")
        self.audio_diagnostic_label.setWordWrap(True)
        audio_layout.addWidget(self.audio_diagnostic_label)
        audio_layout.addStretch(1)
        self.zoom_level = 100; self._preview_pixmap = QPixmap(); self._preview_rotation = 0
        self.image_scene = QGraphicsScene(self)
        self.preview_item = QGraphicsPixmapItem()
        self.preview_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.image_scene.addItem(self.preview_item)
        self.preview_view = _MediaGraphicsView(self.image_scene)
        self.preview_view.setObjectName("imageViewer")
        self.preview_view.setBackgroundBrush(QColor("#090F0C"))
        self.preview_view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.preview_view.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.preview_view.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.preview_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.preview_view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._image_display_pixmap = QPixmap()
        zoom_actions = QHBoxLayout(); zoom_actions.setSpacing(4)
        zoom_actions2 = QHBoxLayout(); zoom_actions2.setSpacing(4)
        self.zoom_out_button = QPushButton("−")
        self.zoom_out_button.setToolTip(tr("intelligence.zoom_out"))
        self.zoom_in_button = QPushButton("+")
        self.zoom_in_button.setToolTip(tr("intelligence.zoom_in"))
        self.zoom_reset_button = QPushButton("1:1")
        self.zoom_reset_button.setToolTip(tr("intelligence.zoom_reset"))
        self.zoom_value_label = QLabel("100 %")
        self.zoom_value_label.setMinimumWidth(44)
        self.zoom_value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.fit_image_button = QPushButton(tr("intelligence.zoom_fit_short"))
        self.fit_image_button.setToolTip(tr("intelligence.zoom_fit"))
        self.rotate_image_left_button = QPushButton("↺")
        self.rotate_image_left_button.setToolTip(tr("intelligence.rotate_left"))
        self.rotate_image_right_button = QPushButton("↻")
        self.rotate_image_right_button.setToolTip(tr("intelligence.rotate_right"))
        self.image_fullscreen_button = QPushButton("⛶")
        self.image_fullscreen_button.setToolTip(tr("intelligence.media_fullscreen"))
        self.image_fullscreen_button.clicked.connect(self._open_image_fullscreen)
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal); self.zoom_slider.setRange(5, 400); self.zoom_slider.setValue(100)
        self.zoom_slider.setMinimumWidth(60)
        self.zoom_slider.setEnabled(False)
        self.zoom_value_label.setText(tr("intelligence.zoom_not_available"))
        self._fitting_image = False; self._image_fit_mode = True
        self.zoom_slider.valueChanged.connect(self._zoom_changed)
        self.zoom_out_button.clicked.connect(lambda: self.zoom_slider.setValue(max(5, self.zoom_slider.value() - 25)))
        self.zoom_in_button.clicked.connect(lambda: self.zoom_slider.setValue(min(400, self.zoom_slider.value() + 25)))
        self.zoom_reset_button.clicked.connect(lambda: self.zoom_slider.setValue(100))
        self.fit_image_button.clicked.connect(self._fit_image)
        self.rotate_image_left_button.clicked.connect(lambda: self._rotate_image(-90))
        self.rotate_image_right_button.clicked.connect(lambda: self._rotate_image(90))
        zoom_actions.addWidget(self.fit_image_button)
        zoom_actions.addWidget(self.rotate_image_left_button)
        zoom_actions.addWidget(self.rotate_image_right_button)
        zoom_actions.addStretch(1)
        zoom_actions.addWidget(self.image_fullscreen_button)
        zoom_actions2.addWidget(self.zoom_out_button)
        zoom_actions2.addWidget(self.zoom_slider, 1)
        zoom_actions2.addWidget(self.zoom_in_button)
        zoom_actions2.addWidget(self.zoom_reset_button)
        zoom_actions2.addWidget(self.zoom_value_label)
        self.video_scene = QGraphicsScene(self)
        self.video_item = QGraphicsPixmapItem()
        self.video_scene.addItem(self.video_item)
        self.video_view = _MediaGraphicsView(self.video_scene)
        self.video_view.setObjectName("videoViewer")
        self.video_view.setBackgroundBrush(QColor("#090F0C"))
        self.video_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.video_view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Compatibility alias for geometry integrations; this is now a view, not a QLabel.
        self.video_label = self.video_view
        self.video_status_label = QLabel(tr("intelligence.video_select_file"))
        self.video_status_label.setObjectName("mediaDiagnostic")
        self.video_status_label.setWordWrap(True)
        self.video_frame_gallery = QListWidget()
        self.video_frame_gallery.setObjectName("videoFrameGallery")
        self.video_frame_gallery.setFlow(QListWidget.Flow.LeftToRight)
        self.video_frame_gallery.setWrapping(False)
        self.video_frame_gallery.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.video_frame_gallery.setViewMode(QListWidget.ViewMode.IconMode)
        self.video_frame_gallery.ensurePolished()
        self.video_frame_gallery.setIconSize(QSize(64, 36))
        gallery_spacing = self.video_frame_gallery.fontMetrics().lineSpacing()
        self.video_frame_gallery.setGridSize(QSize(80, 40 + gallery_spacing))
        gallery_height = 48 + gallery_spacing + self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
        self.video_frame_gallery.setMinimumHeight(gallery_height)
        self.video_frame_gallery.setMaximumHeight(gallery_height + gallery_spacing)
        self.video_frame_gallery.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.video_frame_gallery.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.video_frame_gallery.currentRowChanged.connect(self._video_gallery_selected)
        self.video_slider = QSlider(Qt.Orientation.Horizontal); self.video_slider.setRange(0, 1); self.video_slider.setEnabled(False)
        self.video_slider.sliderMoved.connect(self._seek_video)
        self.video_play_button = QPushButton(tr("intelligence.video_play_short"))
        self.video_play_button.setToolTip(tr("intelligence.video_play")); self.video_play_button.setEnabled(False)
        self.video_pause_button = QPushButton(tr("intelligence.video_pause")); self.video_pause_button.setEnabled(False)
        self.video_stop_button = QPushButton(tr("intelligence.video_stop")); self.video_stop_button.setEnabled(False)
        self.video_previous_frame_button = QPushButton(tr("intelligence.video_prev_short"))
        self.video_previous_frame_button.setToolTip(tr("intelligence.video_previous_frame")); self.video_previous_frame_button.setEnabled(False)
        self.video_next_frame_button = QPushButton(tr("intelligence.video_next_short"))
        self.video_next_frame_button.setToolTip(tr("intelligence.video_next_frame")); self.video_next_frame_button.setEnabled(False)
        self.video_export_button = QPushButton(tr("intelligence.video_export_short"))
        self.video_export_button.setToolTip(tr("intelligence.video_export_frame")); self.video_export_button.setEnabled(False)
        self.video_fullscreen_button = QPushButton("⛶")
        self.video_fullscreen_button.setToolTip(tr("intelligence.media_fullscreen"))
        self.video_fullscreen_button.clicked.connect(self._open_video_fullscreen)
        self.video_mute_button = QPushButton(tr("intelligence.audio_mute"))
        self.video_mute_button.setCheckable(True)
        self.video_mute_button.toggled.connect(self._toggle_video_mute)
        self.video_play_button.clicked.connect(self.play_video); self.video_pause_button.clicked.connect(self.pause_video)
        self.video_stop_button.clicked.connect(self.stop_video); self.video_export_button.clicked.connect(self.export_video_frame)
        self.video_previous_frame_button.clicked.connect(lambda: self._step_video_frame(-1))
        self.video_next_frame_button.clicked.connect(lambda: self._step_video_frame(1))
        self.video_time_label = QLabel("00:00 / 00:00")
        self._video_timer = QTimer(self); self._video_timer.setInterval(33); self._video_timer.timeout.connect(self._video_tick)
        self._video_clock = QElapsedTimer(); self._video_clock_base_ms = 0
        self._video_frames = []; self._video_position_ms = 0; self._video_frame_index = 0
        self._video_current_pixmap = QPixmap()
        self._video_fit_viewport = QSize()
        self._video_fit_pixmap_size = QSize()
        self._video_autoplay_requested = False
        self._video_run_id = None; self._video_attachment_id = None; self._video_source_sha256 = None
        self._video_audio_sink = None; self._video_audio_buffer = None; self._video_audio_data = None
        self._video_audio_format = None; self._video_audio_device_id = None; self._video_audio_duration_ms = 0
        self._video_audio_processed_base_us = 0
        self.video_volume_slider = QSlider(Qt.Orientation.Horizontal); self.video_volume_slider.setRange(0, 100)
        self.video_volume_slider.setValue(80); self.video_volume_slider.valueChanged.connect(self._set_video_volume)
        self.image_controls = QWidget(); image_layout = QVBoxLayout(self.image_controls)
        image_layout.setContentsMargins(0, 0, 0, 0); image_layout.setSpacing(6)
        self.image_status_label = QLabel(tr("intelligence.image_preview_select", name=""))
        self.image_status_label.setObjectName("mediaDiagnostic")
        self.image_status_label.setWordWrap(True)
        image_layout.addLayout(zoom_actions)
        image_layout.addWidget(self.preview_view, 1)
        image_layout.addLayout(zoom_actions2)
        image_layout.addWidget(self.image_status_label)
        self.video_controls = QWidget(); video_layout = QVBoxLayout(self.video_controls)
        video_layout.setContentsMargins(0, 0, 0, 0); video_layout.setSpacing(5)
        video_layout.addWidget(self.video_status_label); video_layout.addWidget(self.video_view, 1)
        video_seek_row = QHBoxLayout(); video_seek_row.setSpacing(8)
        video_seek_row.addWidget(self.video_slider, 1); video_seek_row.addWidget(self.video_time_label)
        video_layout.addLayout(video_seek_row)
        video_btn_row = QHBoxLayout(); video_btn_row.setSpacing(4)
        for widget in (self.video_play_button, self.video_pause_button, self.video_stop_button,
                       self.video_fullscreen_button):
            widget.setMinimumWidth(0)
            widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            video_btn_row.addWidget(widget)
        video_btn_row.addStretch(1)
        video_layout.addLayout(video_btn_row)
        video_frame_row = QHBoxLayout(); video_frame_row.setSpacing(4)
        for widget in (self.video_previous_frame_button, self.video_next_frame_button,
                       self.video_export_button):
            widget.setMinimumWidth(0)
            widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            video_frame_row.addWidget(widget)
        video_frame_row.addStretch(1)
        self.video_gallery_toggle = QToolButton()
        self.video_gallery_toggle.setText(tr("studio.video_gallery"))
        self.video_gallery_toggle.setCheckable(True)
        self.video_gallery_toggle.toggled.connect(self.video_frame_gallery.setVisible)
        video_frame_row.addWidget(self.video_gallery_toggle)
        video_layout.addLayout(video_frame_row)
        video_vol_row = QHBoxLayout(); video_vol_row.setSpacing(8)
        video_vol_row.addWidget(QLabel(tr("intelligence.audio_volume")))
        video_vol_row.addWidget(self.video_volume_slider, 1)
        self.video_volume_value = QLabel("80 %")
        self.video_volume_value.setMinimumWidth(42)
        self.video_volume_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        video_vol_row.addWidget(self.video_volume_value)
        video_vol_row.addWidget(self.video_mute_button)
        video_layout.addLayout(video_vol_row)
        self.video_volume_slider.valueChanged.connect(self._update_video_volume_label)
        self._update_video_volume_label(self.video_volume_slider.value())
        video_layout.addWidget(self.video_frame_gallery)
        self.video_frame_gallery.hide()
        self.audio_device_panel = QWidget(); device_layout = QVBoxLayout(self.audio_device_panel)
        device_layout.setContentsMargins(0, 0, 0, 0)
        device_layout.addWidget(QLabel(tr("intelligence.audio_output_device")))
        device_layout.addWidget(self.audio_output_box, 1)
        self.audio_device_panel.hide()
        self.media_viewer_stack = QStackedWidget()
        self.media_viewer_empty = QLabel(tr("intelligence.media_select_file"))
        self.media_viewer_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.media_viewer_empty.setWordWrap(True)
        self.media_viewer_empty.setMinimumWidth(0)
        self.media_viewer_empty.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.media_viewer_stack.addWidget(self.media_viewer_empty)
        self.media_viewer_stack.addWidget(self.image_controls)
        self.media_viewer_stack.addWidget(self.audio_controls)
        self.media_viewer_stack.addWidget(self.video_controls)
        inventory_panel = QWidget(); inventory_panel.setObjectName("mediaPanel")
        inventory_layout = QVBoxLayout(inventory_panel); inventory_layout.setContentsMargins(12, 12, 12, 12)
        inventory_title = QLabel(tr("intelligence.media_inventory_title")); inventory_title.setObjectName("mediaPanelTitle")
        inventory_title.setWordWrap(True)
        inventory_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        inventory_layout.addWidget(inventory_title)
        inventory_layout.addWidget(self.media_inventory_tools)
        inventory_layout.addWidget(self.media_table, 1)

        viewer_panel = QWidget(); viewer_panel.setObjectName("mediaPanel")
        viewer_layout = QVBoxLayout(viewer_panel); viewer_layout.setContentsMargins(12, 12, 12, 12)
        viewer_title = QLabel(tr("intelligence.media_viewer_title")); viewer_title.setObjectName("mediaPanelTitle")
        viewer_title.setWordWrap(True)
        viewer_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        viewer_title_row = QHBoxLayout()
        viewer_title_row.addWidget(viewer_title, 1)
        self.media_context_toggle = QToolButton()
        self.media_context_toggle.setCheckable(True)
        self.media_context_toggle.setText(tr("studio.media_context"))
        self.media_context_toggle.setToolTip(tr("studio.media_context_help"))
        self.media_context_toggle.toggled.connect(self._toggle_media_context_panel)
        viewer_title_row.addWidget(self.media_context_toggle)
        self.inspector_toggle = QToolButton()
        self.inspector_toggle.setCheckable(True)
        self.inspector_toggle.setChecked(True)
        self.inspector_toggle.setText(tr("intelligence.media_inspector_toggle"))
        self.inspector_toggle.setToolTip(tr("intelligence.media_inspector_hide"))
        self.inspector_toggle.toggled.connect(self._toggle_media_inspector)
        viewer_title_row.addWidget(self.inspector_toggle)
        viewer_layout.addLayout(viewer_title_row)
        viewer_layout.addWidget(self.audio_device_panel)
        viewer_layout.addWidget(self.media_viewer_stack, 1)

        inspector_panel = QWidget(); inspector_panel.setObjectName("mediaPanel")
        inspector_layout = QVBoxLayout(inspector_panel); inspector_layout.setContentsMargins(12, 12, 12, 12)
        inspector_title = QLabel(tr("intelligence.media_inspector_title")); inspector_title.setObjectName("mediaPanelTitle")
        inspector_title.setWordWrap(True)
        inspector_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        inspector_layout.addWidget(inspector_title)
        self.media_properties.setMinimumHeight(0)
        self.media_properties.setMinimumWidth(0)
        self.media_properties.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.media_properties.header().setMinimumSectionSize(48)
        self.media_properties.header().setStretchLastSection(False)
        self.media_properties.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.media_properties.setColumnWidth(0, 180)
        self.media_properties.setColumnWidth(1, 260)
        self.media_properties.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        inspector_layout.addWidget(self.media_properties, 1)
        self.inspector_panel = inspector_panel

        self.media_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.media_splitter.setObjectName("mediaWorkspaceSplitter")
        self.media_splitter.setHandleWidth(6); self.media_splitter.setChildrenCollapsible(True)
        for panel in (inventory_panel, viewer_panel, inspector_panel):
            panel.setMinimumWidth(0)
            self.media_splitter.addWidget(panel)
        for index, stretch in enumerate((1, 2, 1)):
            self.media_splitter.setStretchFactor(index, stretch)
        self.media_splitter.setSizes([300, 600, 300])
        self.media_splitter.splitterMoved.connect(lambda *_: self._preference_save_timer.start())

        self.media_references_table = _table((tr("analysis.message"), tr("intelligence.conversation_scope"),
            tr("analysis.participant"), tr("intelligence.media_reference_status"), tr("intelligence.media_reference_source")))
        self.media_timeline_table = _table((tr("intelligence.media_timestamp"), tr("intelligence.conversation_scope"),
            tr("analysis.participant"), tr("analysis.direction"), tr("intelligence.media_message_preview")))
        self.media_findings_table = _table((tr("intelligence.finding_title"), tr("intelligence.finding_status"),
            tr("intelligence.relevance"), tr("intelligence.media_rule")))
        self.media_references_table.itemDoubleClicked.connect(self._open_media_message_reference)
        self.media_timeline_table.itemDoubleClicked.connect(self._open_media_message_reference)
        self.media_context_tabs = QTabWidget(); self.media_context_tabs.setObjectName("mediaContextTabs")
        self.media_references_context = _table_context(self.media_references_table,
            tr("intelligence.media_references_empty"))
        self.media_timeline_context = _table_context(self.media_timeline_table,
            tr("intelligence.media_timeline_empty"))
        self.media_findings_context = _table_context(self.media_findings_table,
            tr("intelligence.media_findings_empty"))
        self.media_context_tabs.addTab(self.media_references_context, tr("intelligence.media_references_tab"))
        self.media_context_tabs.addTab(self.media_timeline_context, tr("intelligence.media_timeline_tab"))
        self.media_context_tabs.addTab(self.media_findings_context, tr("intelligence.media_findings_tab"))

        self.media_vertical_splitter = QSplitter(Qt.Orientation.Vertical)
        self.media_vertical_splitter.setObjectName("mediaVerticalSplitter")
        self.media_vertical_splitter.setChildrenCollapsible(True)
        self.media_vertical_splitter.addWidget(self.media_splitter)
        self.media_vertical_splitter.addWidget(self.media_context_tabs)
        self.media_context_tabs.setVisible(False)
        self.media_vertical_splitter.setStretchFactor(0, 4); self.media_vertical_splitter.setStretchFactor(1, 1)
        self.media_vertical_splitter.setSizes([520, 150])
        self.media_vertical_splitter.splitterMoved.connect(lambda *_: self._preference_save_timer.start())
        self.media_context_tabs.currentChanged.connect(lambda *_: self._preference_save_timer.start())
        self.zoom_slider.valueChanged.connect(lambda *_: self._preference_save_timer.start())
        self.audio_volume_slider.valueChanged.connect(lambda *_: self._preference_save_timer.start())
        self.video_volume_slider.valueChanged.connect(lambda *_: self._preference_save_timer.start())
        media_layout.addWidget(self.media_vertical_splitter, 1)
        self.media_viewer_stack.setCurrentWidget(self.media_viewer_empty)
        self.tabs.addTab(media_panel, tr("intelligence.multimedia"))

        contact_panel = QWidget(); contact_layout = QVBoxLayout(contact_panel)
        contact_form = QGridLayout()
        self.vcard_evidence = QComboBox(); self.vcard_copy = QComboBox()
        self.vcard_evidence.currentIndexChanged.connect(self._vcard_evidence_changed)
        contact_form.addWidget(QLabel(tr("intelligence.vcard_evidence")), 0, 0); contact_form.addWidget(self.vcard_evidence, 0, 1)
        contact_form.addWidget(QLabel(tr("intelligence.vcard_copy")), 1, 0); contact_form.addWidget(self.vcard_copy, 1, 1)
        contact_layout.addLayout(contact_form)
        vcard_actions = QHBoxLayout()
        self.vcard_copy_button = QPushButton(tr("intelligence.create_vcard_copy")); self.vcard_copy_button.clicked.connect(self.create_vcard_copy)
        self.vcard_import_button = QPushButton(tr("intelligence.import_vcard")); self.vcard_import_button.clicked.connect(self.import_vcard)
        vcard_actions.addWidget(self.vcard_copy_button); vcard_actions.addWidget(self.vcard_import_button); vcard_actions.addStretch()
        contact_layout.addLayout(vcard_actions)
        self.contacts_table = _table((tr("intelligence.contact_name"), tr("intelligence.contact_phones"),
            tr("intelligence.contact_emails"), tr("intelligence.contact_ids"), tr("intelligence.contact_provenance")))
        contact_layout.addWidget(self.contacts_table)
        self.contact_correlations = QLabel(); self.contact_correlations.setWordWrap(True); contact_layout.addWidget(self.contact_correlations)
        self.contact_correlation_table = _table((tr("intelligence.correlation_status"), tr("analysis.participant"),
            tr("intelligence.contact_name"), tr("intelligence.contact_provenance")))
        contact_layout.addWidget(self.contact_correlation_table)
        self.tabs.addTab(_scroll_tab(contact_panel), tr("intelligence.contacts"))
        self.tabs.currentChanged.connect(self._toggle_intelligence_config_visibility)
        root.addWidget(self.tabs, 1)
        self._media_layout_observer = LayoutRefreshFilter((self.media_splitter,
            inventory_panel, viewer_panel, inspector_panel, self.media_viewer_stack,
            self.audio_device_panel), self._schedule_media_layout, self)
        self._toggle_intelligence_config_visibility(self.tabs.currentIndex())

    def _toggle_intelligence_config_visibility(self, index):
        media_index = 3
        media_mode = index == media_index
        self.intelligence_config_panel.setVisible(not media_mode)
        self.execution_section.set_expanded(not media_mode)
        self.page_title.setVisible(not media_mode)
        self.page_subtitle.setVisible(not media_mode)
        if media_mode:
            if not self._media_splitter_restored_once:
                self._media_splitter_restored_once = True
                total_h = max(480, self.media_vertical_splitter.height() or 600)
                self.media_vertical_splitter.setSizes([int(total_h * 0.78), int(total_h * 0.22)])
            # The tab becomes visible after currentChanged; defer sizing until the
            # splitter has its real viewport width instead of using a guessed 900 px.
            QTimer.singleShot(0, lambda: self._ensure_media_layout(prefer_proportions=True))

    def _ensure_media_layout(self, *, prefer_proportions=False):
        """Allocate feasible native minima; explicitly fold instead of squeezing."""
        if not hasattr(self, "media_splitter") or self.media_splitter.count() != 3:
            return
        if self._media_layout_applying:
            return
        if self.media_splitter.contentsRect().width() <= 0:
            return
        self._media_layout_applying = True
        self._media_layout_verify_pending = False
        try:
            # Finish explicit layout preparation before taking any width/minimum
            # snapshot. Reading minima itself must not rearrange the widgets.
            for index in range(self.media_splitter.count()):
                pane = self.media_splitter.widget(index)
                pane.ensurePolished()
                if pane.layout() is not None:
                    pane.layout().activate()
            minima = media_panel_minimum_widths(self.media_splitter)
            available = media_splitter_available_width(self.media_splitter, (0, 1, 2))
            manual_fold = self._inspector_collapsed and not self._inspector_auto_collapsed
            show_inspector = not manual_fold and available >= sum(minima)
            was_automatic = self._inspector_auto_collapsed
            if show_inspector:
                self._present_inspector(True)
                self._allocate_media_panels((0, 1, 2), (1, 2, 1),
                    force=prefer_proportions or was_automatic)
            else:
                sizes = self.media_splitter.sizes()
                if sizes[2] > 0:
                    self._inspector_previous_size = max(minima[2], sizes[2])
                self._present_inspector(False, automatic=not manual_fold)
                self._allocate_media_panels((0, 1), (1, 3), force=prefer_proportions)
        finally:
            self._media_layout_applying = False
            if self._media_layout_verify_pending:
                self._media_layout_verify_pending = False
                self._schedule_media_layout()

    def _allocate_media_panels(self, indices, weights, *, force=False):
        """Verify real sizes on the next Qt turn, not just the requested sizes."""
        available = media_splitter_available_width(self.media_splitter)
        all_minima = media_panel_minimum_widths(self.media_splitter)
        minima = tuple(all_minima[index] for index in indices)
        sizes = self.media_splitter.sizes()
        allocated = sum(sizes[index] for index in indices)
        key = (indices, available, minima)
        if force or key != getattr(self, "_media_layout_verify_key", None):
            self._media_layout_verify_key = key
            self._media_layout_attempts = 0
            self._media_layout_last_target = None
        outcome = {"indices": indices, "available": available, "minima": minima,
            "actual": tuple(sizes), "attempts": self._media_layout_attempts,
            "last_requested": self._media_layout_last_target, "allocated": allocated}
        self._media_layout_outcome = outcome
        if sum(minima) > available:
            # A numeric redistribution cannot solve this constraint set. Keep
            # the actual allocation and expose the infeasible budget; never
            # deliberately assign widths below the readability requirements.
            outcome["state"] = "INFEASIBLE"
            if self._media_layout_attempts == 0:
                self._media_layout_attempts = 1
                outcome["attempts"] = 1
                self._media_layout_verify_pending = True
            return
        if not force and allocated == available and all(
                sizes[index] >= minimum for index, minimum in zip(indices, minima)):
            outcome["state"] = "VERIFIED"
            return
        if self._media_layout_attempts >= 2:
            outcome["state"] = "UNSATISFIED_AFTER_QT_LAYOUT"
            return
        # Reserve each minimum first, then distribute only the remaining space.
        if len(indices) == 2:
            remaining = available - sum(minima)
            active = [minimum + int(remaining * weight / sum(weights))
                for minimum, weight in zip(minima, weights)]
            active[-1] += available - sum(active)
        else:
            # Keep the already validated three-pane proportional policy.
            active = allocate_panel_sizes(available, minima, weights)
        target = [0] * self.media_splitter.count()
        for index, size in zip(indices, active):
            target[index] = size
        outcome["requested"] = tuple(target)
        self._media_layout_last_target = tuple(target)
        self._media_layout_attempts += 1
        outcome["attempts"] = self._media_layout_attempts
        outcome["state"] = "PENDING_QT_LAYOUT"
        self.media_splitter.setSizes(target)
        # Bounded retry after Qt has processed hide/resize events. A remembered
        # request alone is not proof that Qt honored the panel constraints.
        self._media_layout_verify_pending = True

    def _present_inspector(self, visible, *, automatic=False):
        """Keep explicit responsive folding distinct from a user's preference."""
        self._inspector_auto_collapsed = automatic
        # Automatic folding must not persist as a user request to keep it shut.
        self._inspector_collapsed = not visible and not automatic
        blocker = QSignalBlocker(self.inspector_toggle)
        self.inspector_toggle.setChecked(visible)
        del blocker
        self.inspector_panel.setVisible(visible)
        key = ("studio.inspector_narrow" if automatic else
            "intelligence.media_inspector_hide" if visible else "intelligence.media_inspector_show")
        self.inspector_toggle.setToolTip(tr(key))
        self.inspector_toggle.setAccessibleDescription(tr(key))

    def _toggle_media_context_panel(self, visible):
        """Fold presentation only; persisted references and selection stay intact."""
        sizes = self.media_vertical_splitter.sizes()
        if not visible and len(sizes) == 2 and sizes[1] > 0:
            self._media_context_previous_height = sizes[1]
        self.media_context_tabs.setVisible(visible)
        if visible:
            total = max(1, self.media_vertical_splitter.height())
            bottom = min(max(100, getattr(self, "_media_context_previous_height", 120)), max(100, total // 4))
            self.media_vertical_splitter.setSizes([max(1, total - bottom), bottom])
        self._schedule_media_layout()

    def refresh_cases(self):
        selected = self.case_box.currentData()
        self.case_box.blockSignals(True); self.case_box.clear()
        self.case_box.addItem(tr("intelligence.select_case"), None)
        for case in self.cases.list_cases(): self.case_box.addItem(f"{case['case_number']} · {case['name']}", case["id"])
        index = self.case_box.findData(selected)
        self.case_box.setCurrentIndex(index if index >= 0 else 0)
        self.case_box.blockSignals(False)
        self._case_changed()

    @staticmethod
    def _display_code(category, value):
        raw = str(value or "")
        key = f"intelligence.{category}.{raw}"
        catalog = get_language_manager().catalogs[get_language_manager().current_language]
        return catalog.get(key, " ".join(part.capitalize() for part in raw.casefold().split("_")))

    def _case_changed(self, *_):
        case_id = self.case_box.currentData()
        selected_analysis = self.analysis_box.currentData()
        self.analysis_box.blockSignals(True); self.analysis_box.clear()
        self.analysis_box.addItem(tr("intelligence.select_analysis"), None)
        if case_id is not None:
            with closing(get_connection(self.db_path)) as connection:
                rows = connection.execute("SELECT id,evidence_id,parser,finished_at_utc FROM analysis_runs WHERE case_id=? AND status='COMPLETED' ORDER BY finished_at_utc DESC", (case_id,)).fetchall()
            for row in rows: self.analysis_box.addItem(f"{row['finished_at_utc']} · {row['parser']} · {row['evidence_id'][:8]}", row["id"])
        selected_index=self.analysis_box.findData(selected_analysis)
        self.analysis_box.setCurrentIndex(selected_index if selected_index >= 0 else 0)
        self.analysis_box.blockSignals(False); self._analysis_changed()
        self._refresh_vcards()

    def _analysis_changed(self, *_):
        selected = self.conversation_box.currentData()
        self.conversation_box.blockSignals(True); self.conversation_box.clear()
        self.conversation_box.addItem(tr("intelligence.all_conversations"), None)
        analysis_id = self.analysis_box.currentData()
        if analysis_id:
            with closing(get_connection(self.db_path)) as connection:
                rows = connection.execute("SELECT id,title,conversation_type FROM conversations WHERE analysis_id=? ORDER BY title,id", (analysis_id,)).fetchall()
            for row in rows: self.conversation_box.addItem(f"{row['title']} · {row['conversation_type']}", row["id"])
        selected_index = self.conversation_box.findData(selected)
        if selected_index >= 0: self.conversation_box.setCurrentIndex(selected_index)
        self.conversation_box.blockSignals(False)
        self.run_button.setEnabled(self.analysis_box.currentData() is not None and not self.runner.active_tasks)
        self._refresh_intelligence_runs(notify=False)
        self.refresh_results()

    def _current_context(self):
        case_id=self.case_box.currentData(); analysis_id=self.analysis_box.currentData()
        if case_id is None or analysis_id is None:
            return None
        with closing(get_connection(self.db_path)) as connection:
            row=connection.execute("""SELECT r.case_id,r.evidence_id,r.work_copy_id
                FROM analysis_runs r
                JOIN cases c ON c.id=r.case_id
                JOIN evidences e ON e.id=r.evidence_id AND e.case_id=r.case_id
                JOIN work_copies w ON w.id=r.work_copy_id AND w.evidence_id=e.id AND w.case_id=e.case_id
                WHERE r.id=? AND r.status='COMPLETED'""",(analysis_id,)).fetchone()
        if not row or row["case_id"] != case_id:
            return None
        return {"case_id":case_id,"evidence_id":row["evidence_id"],"work_copy_id":row["work_copy_id"],
            "analysis_id":analysis_id,"conversation_id":self.conversation_box.currentData(),
            "start_local_date":self.period_start.text().strip() or None,
            "end_local_date":self.period_end.text().strip() or None}

    def get_context(self):
        current = self._current_context() or {}
        return {"case_id": current.get("case_id", self.case_box.currentData()),
            "evidence_id": current.get("evidence_id"), "work_copy_id": current.get("work_copy_id"),
            "analysis_id": current.get("analysis_id"),
            "intelligence_run_id": self.intelligence_run_box.currentData(),
            "conversation_id": self.conversation_box.currentData(),
            "period_start": self.period_start.text().strip() or None,
            "period_end": self.period_end.text().strip() or None}

    def _publish_context_changed(self, *_):
        if not self._applying_context:
            self.context_changed.emit(self.get_context())

    def apply_context(self, context):
        context = context or {}
        self._applying_context = True
        try:
            def select_stable_id(selector, value):
                index = selector.findData(value)
                if index < 0 and value is not None:
                    index = next((i for i in range(selector.count())
                        if str(selector.itemData(i)) == str(value)), -1)
                if index < 0:
                    selector.setCurrentIndex(-1)
                    return False
                if index != selector.currentIndex():
                    selector.setCurrentIndex(index)
                return True

            case_id = context.get("case_id")
            if "case_id" in context:
                index = self.case_box.findData(case_id)
                if index < 0 and case_id is not None:
                    index = next((i for i in range(self.case_box.count())
                        if str(self.case_box.itemData(i)) == str(case_id)), -1)
                if index < 0:
                    self.refresh_cases()
                    index = self.case_box.findData(case_id)
                    if index < 0 and case_id is not None:
                        index = next((i for i in range(self.case_box.count())
                            if str(self.case_box.itemData(i)) == str(case_id)), -1)
                if index < 0:
                    self.case_box.setCurrentIndex(-1)
                    return False
                if index != self.case_box.currentIndex():
                    self.case_box.setCurrentIndex(index)

            analysis_id = context.get("analysis_id")
            if "analysis_id" in context:
                if not select_stable_id(self.analysis_box, analysis_id):
                    return False

            conversation_id = context.get("conversation_id")
            if "conversation_id" in context:
                if not select_stable_id(self.conversation_box, conversation_id):
                    return False

            if "period_start" in context:
                self.period_start.setText(context.get("period_start") or "")
            if "period_end" in context:
                self.period_end.setText(context.get("period_end") or "")

            if "intelligence_run_id" in context:
                self._refresh_intelligence_runs(notify=False,
                    preferred_run_id=context.get("intelligence_run_id"))
            else:
                self._refresh_intelligence_runs(notify=False)

            current = self._current_context()
            actual_context = self.get_context()
            valid = current is not None if analysis_id is not None else True
            for name in ("case_id", "evidence_id", "work_copy_id", "analysis_id",
                         "conversation_id", "period_start", "period_end"):
                if name not in context:
                    continue
                expected = context.get(name)
                actual = actual_context.get(name)
                if ((expected is None and actual is not None)
                        or (expected is not None and (actual is None or str(actual) != str(expected)))):
                    valid = False
            if "intelligence_run_id" in context:
                valid = valid and self.intelligence_run_box.currentData() == context.get("intelligence_run_id")
            if valid:
                # Programmatic selector restoration blocks combo signals. Refresh
                # the persisted execution explicitly so the view does not remain
                # on the standalone, pre-EIE inventory.
                self.refresh_results()
                self.context_changed.emit(self.get_context())
            return valid
        finally:
            self._applying_context = False

    def refresh_view(self):
        self.refresh_cases()

    @staticmethod
    def _run_scope(run):
        config=json.loads(run["config_json"])
        return {"conversation_id":config.get("conversation_id"),
            "start_local_date":config.get("start_local_date"),"end_local_date":config.get("end_local_date")}

    @staticmethod
    def _context_settings_key(context):
        encoded=json.dumps(context,ensure_ascii=False,sort_keys=True,separators=(",",":"))
        digest=hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        return f"intelligence/selected_runs/{digest}"

    def _intelligence_run_selection_changed(self, *_):
        if self._applying_context:
            return
        context=self._current_context()
        if context is not None:
            key=self._context_settings_key(context)
            run_id=self.intelligence_run_box.currentData()
            if run_id:
                self._settings.setValue(key,str(run_id))
            else:
                self._settings.remove(key)
            self._settings.sync()
        self.refresh_results()

    def _run_matches_context(self, run, context):
        if not run or not context or run["status"] != "COMPLETED":
            return False
        if (run["case_id"] != context["case_id"] or run["analysis_id"] != context["analysis_id"]
                or run["evidence_id"] != context["evidence_id"]):
            return False
        scope=self._run_scope(run)
        return all(scope[key] == context[key] for key in
            ("conversation_id","start_local_date","end_local_date"))

    def _refresh_intelligence_runs(self, *, notify=True, preferred_run_id=_UNSET_RUN_SELECTION):
        context=self._current_context()
        previous_candidates=(preferred_run_id,self.intelligence_run_box.currentData(),
            self._selected_intelligence_run_id)
        self.intelligence_run_box.blockSignals(True); self.intelligence_run_box.clear()
        self.intelligence_run_box.addItem(tr("intelligence.select_execution"),None)
        runs=self.engine.list_runs(context["case_id"]) if context else []
        compatible=[]
        for run in runs:
            if run["analysis_id"] == context["analysis_id"] and self._run_matches_context(run,context):
                compatible.append(run)
        for run in compatible:
            label=f"{run['completed_at_utc']} · {run['id'][:12]}"
            self.intelligence_run_box.addItem(label,run["id"])
        compatible_ids={run["id"] for run in compatible}
        if preferred_run_id is not _UNSET_RUN_SELECTION:
            selected = preferred_run_id if preferred_run_id in compatible_ids else None
        else:
            selected=next((run_id for run_id in previous_candidates if run_id in compatible_ids),None)
            if selected is None and context is not None:
                remembered=self._settings.value(self._context_settings_key(context),"",type=str)
                if remembered in compatible_ids:
                    selected=remembered
        index=self.intelligence_run_box.findData(selected)
        self.intelligence_run_box.setCurrentIndex(index if index >= 0 else 0)
        self.intelligence_run_box.blockSignals(False)
        self._selected_intelligence_run_id=self.intelligence_run_box.currentData()
        if notify:
            self.refresh_results()

    def _scope_changed(self, *_):
        self._refresh_intelligence_runs(notify=False)
        self.refresh_results()

    def run_intelligence(self):
        analysis_id = self.analysis_box.currentData(); actor = self.actor_edit.text().strip()
        if not analysis_id or not actor:
            QMessageBox.information(self, tr("common.validation"), tr("intelligence.actor_required")); return
        self._pending_intelligence_context=self._current_context()
        self._set_running(True)
        keywords = [item.strip() for item in self.keyword_edit.text().split(",") if item.strip()]
        active_rules = [self.rules_list.item(row).data(Qt.ItemDataRole.UserRole)
                        for row in range(self.rules_list.count())
                        if self.rules_list.item(row).checkState() == Qt.CheckState.Checked]
        config = {"keywords": keywords, "min_messages_per_hour": self.threshold.value(),
                  "perceptual_distance_threshold": self.perceptual_distance.value(),
                  "active_rules": active_rules,
                  "allow_external_tools": False,
                  "conversation_id": self.conversation_box.currentData(),
                  "start_local_date": self.period_start.text().strip() or None,
                  "end_local_date": self.period_end.text().strip() or None}
        def operation(task_cancel_event):
            return self.engine.run(analysis_id, actor=actor, configuration=config,
                progress=lambda percent, message: self._progress_signals.progress.emit(percent, message),
                cancel_event=task_cancel_event)
        current_context=self._current_context() or {}
        context={"case_id":current_context.get("case_id"),
            "evidence_id":current_context.get("evidence_id"),
            "work_copy_id":current_context.get("work_copy_id"),
            "analysis_id":current_context.get("analysis_id"),
            "conversation_id":current_context.get("conversation_id"),
            "period_start":current_context.get("start_local_date"),
            "period_end":current_context.get("end_local_date")}
        resources=self._media_resource_keys(context)
        submission=self.runner.submit("intelligence", operation,operation_type="eie_analysis",
                component="IntelligencePage",owner_id=self.operation_owner_id,context=context,resource_keys=resources,cancel_aware=True)
        if submission.started:
            self._intelligence_operation_id=submission.operation_id
        else:
            self._pending_intelligence_context=None
            self._set_running(False)
            self.status_label.setText(tr("analysis.busy"))

    def cancel_run(self):
        operation_id=self._intelligence_operation_id
        if operation_id and self.runner.request_cancel(operation_id):
            self.status_label.setText(tr("intelligence.cancel_requested"))

    def _set_running(self, running):
        self.run_button.setEnabled(not running and self.analysis_box.currentData() is not None)
        self.cancel_button.setEnabled(running)
        if running:
            self.progress.setValue(0)

    def _set_progress(self, percent, message):
        keys = ((5, "intelligence.progress_provenance"), (15, "intelligence.progress_loading"),
                (35, "intelligence.progress_media"), (55, "intelligence.progress_correlating"),
                (80, "intelligence.progress_final_check"), (100, "intelligence.progress_complete"))
        label = next((key for boundary, key in keys if percent <= boundary), keys[-1][1])
        self.progress.setValue(percent); self.status_label.setText(tr(label))

    def _task_succeeded(self, key, result):
        if key == "intelligence":
            self.progress.setValue(100)
            completed_context=self._pending_intelligence_context
            run_id=result.get("intelligence_run_id")
            current_context=self._current_context()
            same_context=bool(completed_context and current_context and all(
                completed_context.get(key)==current_context.get(key) for key in completed_context))
            if same_context and run_id:
                self._refresh_intelligence_runs(notify=False,preferred_run_id=run_id)
                self.refresh_results()
                if self._selected_intelligence_run_id==run_id:
                    self.status_label.setText(tr("intelligence.completed", artifacts=result["artifact_count"],
                        findings=result["candidate_count"], multimedia=result["multimedia_count"]))
                    self._select_pending_media()
                    self.context_changed.emit(self.get_context())
            else:
                self.status_label.setText(tr("intelligence.completed_other_context"))
            self._pending_intelligence_context=None
        elif key == "vcard_copy":
            self._refresh_vcard_copies(result.get("evidence_id"))
            self.vcard_copy.setCurrentIndex(self.vcard_copy.findData(result["work_copy"]["id"]))
            self.status_label.setText(tr("intelligence.vcard_copy_created"))
        elif key == "vcard_import":
            self.status_label.setText(tr("intelligence.vcard_imported", contacts=result["contact_count"]))
            self._refresh_contacts()
        elif key == "preview":
            current_context = self._current_context() or {}
            if (result.get("attachment_id") != self._selected_media_attachment_id
                    or any(result.get(field) != current_context.get(field) for field in
                        ("case_id", "evidence_id", "work_copy_id", "analysis_id"))):
                return
            image = QImage.fromData(result["png"], "PNG")
            self._preview_pixmap = QPixmap.fromImage(image.copy()) if not image.isNull() else QPixmap()
            if self._preview_pixmap.isNull():
                self._last_media_navigation_resolution = MediaNavigationResolution(None, "PREVIEW_FAILED")
                self.image_status_label.setText(tr("intelligence.image_render_error"))
                return
            self._preview_rotation = 0
            self._preview_attachment_id = result["attachment_id"]
            self._update_detected_media_format(result["attachment_id"], result.get("format"))
            self.media_viewer_stack.setCurrentWidget(self.image_controls)
            if not self._set_image_item_from_source():
                self._last_media_navigation_resolution = MediaNavigationResolution(None, "PREVIEW_FAILED")
                self.image_status_label.setText(tr("intelligence.image_render_error"))
                return
            record = self._media_metadata_by_attachment.get(result["attachment_id"])
            if record is not None:
                record["decoding_status"] = "PREVIEWED"
                record["preview_dimensions"] = (self._preview_pixmap.width(), self._preview_pixmap.height())
                record["preview_format"] = result.get("format")
                if self._selected_media_attachment_id == result["attachment_id"]:
                    self._show_media_properties(result["attachment_id"])
            self.image_status_label.setText(tr("intelligence.image_preview_rendered",
                width=self._preview_pixmap.width(), height=self._preview_pixmap.height()))
            self._image_fit_mode = True
            self._fitting_image = True
            self.zoom_slider.setEnabled(True)
            self.zoom_slider.setValue(100)
            self._set_zoom(100)
            self._fitting_image = False
            QTimer.singleShot(0, self._fit_image)
            QTimer.singleShot(0, self._check_image_view_state)
            self._last_media_navigation_resolution = MediaNavigationResolution(None, "PREVIEW_COMPLETED")
        elif key == "audio_decode":
            if not self._media_result_matches_current_context(result):
                return
            result.setdefault("operation_id", f"audio-{uuid.uuid4().hex[:12]}")
            self._audio_attachment_id = result["attachment_id"]
            self._update_detected_media_format(result["attachment_id"], result.get("format_detected"),
                result.get("codec"), result.get("container"))
            record = self._media_metadata_by_attachment.get(result["attachment_id"])
            if record is not None:
                record["decoding_status"] = "DECODED"
                self._show_media_properties(result["attachment_id"])
            self._render_audio_waveform(result["pcm"], result["sample_format"], result["channels"])
            decoded_diagnostic = self._audio_pcm_diagnostic(result)
            self.audio_diagnostic_label.setToolTip(decoded_diagnostic)
            self.audio_diagnostic_label.setText(decoded_diagnostic)
            self._start_audio_playback(result)
        elif key == "video_decode":
            self._update_detected_media_format(result["attachment_id"], result.get("format_detected"),
                result.get("video_codec"))
            self._set_video_frames(result)
        elif key == "finding_review":
            self.refresh_findings()
        elif key == "manual_finding":
            self.refresh_findings()
        elif key == "findings_export":
            self.status_label.setText(tr("intelligence.exported", count=result["finding_count"]))

    def _task_failed(self, key, error):
        if key == "intelligence":
            self._pending_intelligence_context=None
            if str(error).startswith("CANCELLED:"):
                self.status_label.setText(tr("intelligence.cancel_requested"))
                return
        if key == "video_decode":
            self._video_autoplay_requested = False
            self.stop_video(discard_audio=True)
            folded = str(error).casefold()
            message_key = "intelligence.video_decode_error"
            if "no video stream" in folded:
                message_key = "intelligence.video_no_stream"
            elif "no bounded frames" in folded:
                message_key = "intelligence.video_no_frames"
            elif "pixel limit" in folded or "memory" in folded or "limit" in folded:
                message_key = "intelligence.video_limits_exceeded"
            elif "provenance" in folded or "integrity" in folded or "hash" in folded:
                message_key = "intelligence.video_provenance_failed"
            self.video_status_label.setText(tr(message_key))
            self._clear_video_image()
        if key == "preview":
            folded = str(error).casefold()
            reason = "PROVENANCE_FAILED" if any(token in folded for token in
                ("provenance", "integrity", "hash", "working copy")) else "PREVIEW_FAILED"
            target = self._active_preview_target
            self._last_media_navigation_resolution = MediaNavigationResolution(target, reason)
            self._clear_image_view(tr("intelligence.image_render_error"))
            self.image_status_label.setText(tr("intelligence.image_render_error"))
        if key == "audio_decode":
            self.audio_waveform.setPixmap(QPixmap())
            self.audio_waveform.setText(tr("intelligence.audio_waveform_unavailable"))
            self.audio_diagnostic_label.setText(tr("intelligence.audio_decode_error"))
        if key.startswith("vcard") or key in {"finding_review", "manual_finding", "findings_export", "intelligence"}:
            self.status_label.setText(tr("intelligence.task_failed"))
            summary = tr("intelligence.task_failed")
            show_async_notification(self, title=tr("common.error"), summary=summary,
                details=error, severity="warning")
        elif key == "preview":
            show_async_notification(self, title=tr("common.error"),
                summary=tr("intelligence.image_render_error"), details=error, severity="warning")
        elif key == "audio_decode":
            show_async_notification(self, title=tr("common.error"),
                summary=tr("intelligence.audio_decode_error"), details=error, severity="warning")
        elif key == "video_decode":
            show_async_notification(self, title=tr("common.error"),
                summary=self.video_status_label.text(), details=error, severity="warning")

    def _task_finished(self, key):
        if key == "intelligence":
            self._set_running(False)
            self._intelligence_operation_id = None
        if key in {"audio_decode", "preview", "video_decode"}: self._media_selection_changed()
        if key == "intelligence": self._media_selection_changed()
        if key.startswith("vcard"):
            self._refresh_vcards()
        if key == "preview":
            self._active_preview_target = None

    def _queue_pending_preview(self, target, blocking_operation_id, request_id, context=None):
        request = dict(context or {})
        if target is not None:
            request.update(case_id=target.case_id, evidence_id=target.evidence_id,
                work_copy_id=target.work_copy_id, analysis_id=target.analysis_id,
                intelligence_run_id=target.intelligence_run_id, attachment_id=target.attachment_id)
        request.update(request_id=request_id, target=target)
        previous = self._pending_preview_request
        if previous and previous.get("request_id") != request_id:
            self.runner.cancel_queued(previous["request_id"], "SUPERSEDED")
            self.runner.record_event("PREVIEW_SUPERSEDED", component="IntelligencePage",
                context=self._preview_request_context(previous), request_id=previous.get("request_id"),
                reason="A newer media selection replaced the single pending preview.")
        self._pending_preview_request = request
        self.runner.record_event("PREVIEW_QUEUED", component="IntelligencePage",
            context=self._preview_request_context(request),
            reason="Waiting for conflicting viewer or verified-copy operation.",
            request_id=request_id,blocking_operation_id=blocking_operation_id)
        self.status_label.setText(tr("intelligence.media_wait_for_task"))
        self._last_media_navigation_resolution = MediaNavigationResolution(target, "PREVIEW_QUEUED")
        return self._last_media_navigation_resolution

    def _queued_preview_started(self, request_id, key, operation_id):
        request = self._pending_preview_request
        if key != "preview" or not request or request.get("request_id") != request_id:
            return
        self._pending_preview_request = None
        target = request.get("target")
        self._active_preview_target = target
        self._last_media_navigation_resolution = MediaNavigationResolution(target, "PREVIEW_STARTED")

    def _queued_preview_discarded(self, request_id, key, reason):
        request = self._pending_preview_request
        if key != "preview" or not request or request.get("request_id") != request_id:
            return
        self._pending_preview_request = None
        self._last_media_navigation_resolution = MediaNavigationResolution(None, reason)

    def _discard_pending_preview(self, reason):
        request = self._pending_preview_request
        if request is None:
            return
        self._pending_preview_request = None
        self.runner.cancel_queued(request.get("request_id"), reason)
        self.runner.record_event("PREVIEW_DISCARDED", component="IntelligencePage",
            context=self._preview_request_context(request), request_id=request.get("request_id"),
            reason=reason)

    @staticmethod
    def _preview_request_context(request):
        return {key: request.get(key) for key in
            ("case_id", "evidence_id", "work_copy_id", "analysis_id",
             "intelligence_run_id", "attachment_id")}

    def _capture_media_view_state(self):
        """Snapshot the in-memory preview without reading evidence bytes again."""
        if self._preview_attachment_id is None or self._preview_pixmap.isNull():
            return None
        record = self._media_metadata_by_attachment.get(self._preview_attachment_id) or {}
        # Selectors can already hold the next context when a refresh starts.
        # Bind the cached pixels to their inventory record, never relabel them.
        return {
            "attachment_id": self._preview_attachment_id,
            "case_id": record.get("case_id"),
            "evidence_id": record.get("evidence_id"),
            "work_copy_id": record.get("work_copy_id"),
            "analysis_id": record.get("analysis_id"),
            "intelligence_run_id": record.get("intelligence_run_id"),
            "media_sha256": record.get("sha256"),
            "presentation": {key: record[key] for key in
                ("decoding_status", "preview_dimensions", "preview_format") if key in record},
            "pixmap": self._preview_pixmap.copy(),
            "rotation": self._preview_rotation,
            "zoom": self.zoom_slider.value(),
            "fit_mode": self._image_fit_mode,
        }

    def _restore_media_view_state(self, state):
        """Reattach a preview only when its stable attachment and context survive."""
        if not state or state.get("pixmap") is None or state["pixmap"].isNull():
            return False
        context = self._current_context() or {}
        if any(context.get(key) != state.get(key) for key in
                ("case_id", "evidence_id", "work_copy_id", "analysis_id")):
            return False
        if self._selected_intelligence_run_id != state.get("intelligence_run_id"):
            return False
        record = self._media_metadata_by_attachment.get(state["attachment_id"])
        if (not record or not state.get("media_sha256")
                or record.get("sha256") != state["media_sha256"]
                or record.get("media_type") != "IMAGE"
                or record.get("availability") not in {"AVAILABLE", "AMBIGUOUS_MATCH"}):
            return False
        row = next((index for index in range(self.media_table.rowCount())
            if self.media_table.item(index, 0)
            and self.media_table.item(index, 0).data(Qt.ItemDataRole.UserRole)
                == state["attachment_id"]), -1)
        if row < 0 or self.media_table.isRowHidden(row):
            return False
        selected_item = self.media_table.item(row, 0)
        presentation = state.get("presentation") or {}
        for key in ("decoding_status", "preview_dimensions", "preview_format"):
            if key in presentation:
                record[key] = presentation[key]
        self._update_detected_media_format(state["attachment_id"], record.get("preview_format"))
        # Sorting can move rows with different visibility. Reapply the current
        # filter by stable ID after updating the format, before reattaching pixels.
        self._apply_media_filter()
        if self.media_table.isRowHidden(selected_item.row()):
            return False
        self._selected_media_attachment_id = state["attachment_id"]
        self._preview_attachment_id = state["attachment_id"]
        self._preview_pixmap = state["pixmap"]
        self._preview_rotation = state.get("rotation", 0)
        self._image_fit_mode = bool(state.get("fit_mode", True))
        blocker = QSignalBlocker(self.media_table)
        # Restoring the detected format may have sorted the table again.
        self.media_table.setCurrentItem(selected_item)
        self.media_table.selectRow(selected_item.row())
        del blocker
        self._media_selection_changed()
        self._show_media_properties(state["attachment_id"])
        if not self._set_image_item_from_source():
            return False
        self.zoom_slider.setEnabled(True)
        if self._image_fit_mode:
            QTimer.singleShot(0, self._fit_image)
        else:
            self.zoom_slider.setValue(max(self.zoom_slider.minimum(),
                min(self.zoom_slider.maximum(), int(state.get("zoom", 100)))))
            self._set_zoom(self.zoom_slider.value())
        self.image_status_label.setText(tr("intelligence.image_preview_rendered",
            width=self._preview_pixmap.width(), height=self._preview_pixmap.height()))
        return True

    def _clear_run_views(self):
        self._discard_pending_preview("CONTEXT_CHANGED")
        self.stop_audio()
        self._selected_media_attachment_id = None
        self._preview_attachment_id = None
        self._audio_attachment_id = None
        self._preview_pixmap = QPixmap()
        self._clear_image_view(tr("intelligence.preview_notice"))
        self.audio_waveform.setPixmap(QPixmap()); self.audio_waveform.setText(tr("intelligence.audio_waveform_pending"))
        self._video_frames = []
        self._video_current_pixmap = QPixmap()
        self._video_run_id = self._video_attachment_id = self._video_source_sha256 = None
        self.stop_video(discard_audio=True)
        self.video_slider.setEnabled(False); self.video_pause_button.setEnabled(False)
        self.video_stop_button.setEnabled(False); self.video_export_button.setEnabled(False)
        self.video_previous_frame_button.setEnabled(False); self.video_next_frame_button.setEnabled(False)
        self.video_frame_gallery.clear()
        self.video_play_button.setEnabled(False)
        self._clear_video_image()
        self.video_status_label.setText(tr("intelligence.video_select_file"))
        self._video_current_pixmap = QPixmap()
        self._media_metadata_by_attachment.clear(); self.media_properties.clear()
        self._media_context_panel_key = None
        self._refresh_media_context_panels(None)
        self.audio_device_panel.hide()
        self.network_table.setRowCount(0); self.media_table.setRowCount(0); self.timeline_table.setRowCount(0)
        self.media_summary.setText(tr("intelligence.no_media_results"))
        if hasattr(self, "media_viewer_stack"):
            self.media_viewer_stack.setCurrentWidget(self.media_viewer_empty)
        if hasattr(self, "media_context_label"):
            self._update_media_context_header()

    def refresh_results(self, *_):
        # Keep an already rendered in-memory preview across presentation refreshes.
        # The state is reattached only after the same attachment and forensic
        # context are found again in the rebuilt inventory.
        preview_state = self._capture_media_view_state()
        context=self._current_context()
        run_id=self.intelligence_run_box.currentData() if hasattr(self,"intelligence_run_box") else None
        runs=self.engine.list_runs(context["case_id"]) if context else []
        run=next((item for item in runs if item["id"]==run_id),None)
        if not self._run_matches_context(run,context):
            # Resolve and validate the requested execution before clearing any visible result.
            self._selected_intelligence_run_id=None
            self._displayed_intelligence_context=None
            self._clear_run_views()
            self.network_summary.setText(tr("intelligence.no_results"))
            if context:
                self._refresh_standalone_media(context, view_state=preview_state)
            else:
                self.media_summary.setText(tr("intelligence.select_analysis"))
            self.refresh_findings()
            return
        self._selected_intelligence_run_id=run_id
        self._displayed_intelligence_context={**context,"intelligence_run_id":run_id}
        self._clear_run_views()
        analysis_id = self.analysis_box.currentData()
        case_id = self.case_box.currentData()
        summary = json.loads(run["summary_json"])
        inventory = summary.get("multimedia_inventory", {})
        self.media_summary.setText(tr("intelligence.media_inventory_summary",
            in_scope=inventory.get("physical_multimedia_files_in_scope", 0),
            total=inventory.get("physical_multimedia_files_in_analysis", 0),
            references=inventory.get("message_references_in_scope", 0),
            exact=inventory.get("exact_associations_in_scope", 0),
            ambiguous=inventory.get("ambiguous_associations_in_scope", 0),
            missing=inventory.get("missing_references_in_scope", 0),
            omitted=inventory.get("omitted_markers_in_scope", 0),
            processed=inventory.get("files_processed", 0), readable=inventory.get("files_readable", 0),
            limited=inventory.get("files_limited", 0), errors=inventory.get("analysis_errors", 0)))
        network = summary["network"]
        edge_counts = {}
        for edge in network["edges"]: edge_counts[edge["participant_id"]] = edge_counts.get(edge["participant_id"], 0) + edge["message_count"]
        display_ids = {node["id"]: f"P{index + 1}" for index, node in enumerate(item for item in network["nodes"] if item["kind"] == "participant")}
        display_ids.update({node["id"]: f"C{index + 1}" for index, node in enumerate(item for item in network["nodes"] if item["kind"] == "conversation")})
        for node in network["nodes"]:
            messages = edge_counts.get(node["id"], sum(edge["message_count"] for edge in network["edges"] if edge["conversation_id"] == node["id"]))
            self._append_row(self.network_table, (f"{display_ids[node['id']]} · {node['label']}",
                self._display_code("network_kind", node["kind"]), node["degree"], messages))
        self.network_summary.setText(tr("intelligence.network_summary", nodes=len(network["nodes"]),
            edges=len(network["edges"]), messages=summary["timeline"]["message_count"]))
        self._render_network(network)
        temporal = summary["timeline"]
        self.timeline_warning.setText(tr("intelligence.timeline_warning", excluded=temporal["excluded_or_ambiguous_timestamp_count"]))
        for measure, mapping in ((tr("intelligence.by_hour"), temporal["local_hour"]),
                                 (tr("intelligence.by_day"), temporal["local_day"]),
                                 (tr("intelligence.by_weekday"), temporal["weekday"]),
                                 (tr("intelligence.by_type"), temporal["by_message_type"])):
            for bucket, count in mapping.items():
                label = self._display_code("message_type", bucket) if measure == tr("intelligence.by_type") else bucket
                self._append_row(self.timeline_table, (measure, label, count))
        for bucket, count in temporal["by_participant"].items():
            self._append_row(self.timeline_table, (tr("analysis.participant"), bucket, count))
        for event in temporal["key_events"]:
            reference = event.get("timestamp_local") or event.get("timestamp_utc") or event.get("timestamp_original") or tr("analysis.unknown")
            message_id = event.get("message_id") or ""
            self._append_row(self.timeline_table, (tr("intelligence.relevant_event"),
                f"{self._display_code('event_kind', event['kind'])} · {reference} · {message_id[:8]}", 1))
        self._render_heatmap(temporal["weekday_hour_heatmap"])
        rows = self.multimedia_repository.list_results_for_run(run["id"])
        physical_records = {record.attachment_id: record
            for record in self.multimedia_service.list_analysis_attachments(
                case_id=context["case_id"], evidence_id=context["evidence_id"],
                work_copy_id=context["work_copy_id"], analysis_id=context["analysis_id"])}
        for row in rows:
            metadata = json.loads(row["metadata_json"])
            warnings = json.loads(row["warnings_json"])
            physical = physical_records.get(row["id"])
            references = physical.references if physical else ()
            if references:
                details=tr("intelligence.media_reference_summary",total=len(references),
                    exact=sum(item.match_status=="EXACT_NAME_MATCH" for item in references),
                    ambiguous=sum(item.match_status=="AMBIGUOUS_MATCH" for item in references))
            else:
                details = tr("intelligence.media_details_available") if metadata else tr("intelligence.media_details_empty")
            self._media_metadata_by_attachment[row["id"]] = {"metadata": metadata, "warnings": warnings,
                "sha256": row["sha256"], "size_bytes": row["size_bytes"], "status": row["status"],
                "availability": row["availability"], "media_type": row["media_type"],
                "original_name": row["original_name"], "format_detected": row["format_detected"],
                "declared_extension": row["extension_declared"], "evidence_id": row["evidence_id"],
                "case_id": context["case_id"], "work_copy_id": context["work_copy_id"],
                "analysis_id": row["analysis_id"], "intelligence_run_id": run["id"],
                "decoding_status": "NOT_REQUESTED", "references": references}
            name_item = self._append_row(self.media_table, (_media_display_name(row["original_name"]),
                row["format_detected"],
                tr("intelligence.media_status." + row["status"]),
                tr("intelligence.media_availability." + row["availability"])), row["id"])
            name_item.setToolTip(f"{row['original_name']} · {row['extension_declared']} · {details}")
            name_item.setData(Qt.ItemDataRole.UserRole + 1, row["media_type"])
            name_item.setData(Qt.ItemDataRole.UserRole + 2, row["status"])
            name_item.setData(Qt.ItemDataRole.UserRole + 3, row["availability"])
        self._apply_media_filter(); self._update_media_context_header()
        self._restore_media_view_state(preview_state)
        self._refresh_contacts(); self.refresh_findings()

    def _refresh_standalone_media(self, context, *, view_state=None):
        """Show the WhatsApp attachment inventory without requiring an EIE run."""
        if view_state is None:
            view_state = self._capture_media_view_state()
        required = ("case_id", "evidence_id", "work_copy_id", "analysis_id")
        if (not isinstance(context, dict) or any(not context.get(key) for key in required)
                or self._current_context() is None
                or any(self._current_context().get(key) != context.get(key)
                    for key in required)):
            self._clear_run_views()
            self.media_summary.setText(tr("intelligence.select_analysis"))
            return ()
        records = self.multimedia_service.list_analysis_attachments(
            case_id=context["case_id"], evidence_id=context["evidence_id"],
            work_copy_id=context["work_copy_id"], analysis_id=context["analysis_id"])
        media_records = [record for record in records
            if record.media_type in {"IMAGE", "AUDIO", "VIDEO"}]
        for record in media_records:
            media_type = record.media_type
            reference_total = len(record.references)
            exact_count = sum(reference.match_status == "EXACT_NAME_MATCH" for reference in record.references)
            ambiguous_count = sum(reference.match_status == "AMBIGUOUS_MATCH" for reference in record.references)
            details = (tr("intelligence.media_reference_summary", total=reference_total,
                exact=exact_count, ambiguous=ambiguous_count) if reference_total
                else tr("intelligence.media_details_empty"))
            self._media_metadata_by_attachment[record.attachment_id] = {
                "metadata": {}, "warnings": [], "sha256": record.sha256,
                "size_bytes": record.size_bytes, "status": record.processing_status,
                "decoding_status": "NOT_REQUESTED", "availability": record.availability,
                "media_type": media_type, "original_name": record.original_name,
                "format_detected": tr("common.unknown"),
                "declared_extension": Path(record.original_name).suffix,
                "case_id": record.case_id, "evidence_id": record.evidence_id,
                "work_copy_id": record.work_copy_id, "analysis_id": record.analysis_id,
                "intelligence_run_id": record.intelligence_run_id,
                "references": record.references}
            item = self._append_row(self.media_table, (_media_display_name(record.original_name),
                tr("common.unknown"), tr("intelligence.media_status." + record.processing_status),
                tr("intelligence.media_availability." + record.availability)), record.attachment_id)
            item.setToolTip(f"{record.original_name} · {Path(record.original_name).suffix} · {details}")
            item.setData(Qt.ItemDataRole.UserRole + 1, media_type)
            item.setData(Qt.ItemDataRole.UserRole + 2, record.processing_status)
            item.setData(Qt.ItemDataRole.UserRole + 3, record.availability)
        self.media_summary.setText(tr("intelligence.media_without_eie_summary", count=len(media_records)))
        self._apply_media_filter(); self._update_media_context_header()
        self._restore_media_view_state(view_state)
        return tuple(media_records)

    def _apply_media_filter(self, *_):
        if not hasattr(self, "media_table"):
            return
        query = self.media_search.text().strip().casefold() if hasattr(self, "media_search") else ""
        kind = self.media_type_filter.currentData() if hasattr(self, "media_type_filter") else "ALL"
        for row in range(self.media_table.rowCount()):
            item = self.media_table.item(row, 0)
            if item is None:
                continue
            row_kind = item.data(Qt.ItemDataRole.UserRole + 1)
            record = self._media_metadata_by_attachment.get(item.data(Qt.ItemDataRole.UserRole)) or {}
            # Basenames keep the inventory compact, but a literal ZIP member
            # path must remain searchable without merging equal basenames.
            search_text = " ".join([record.get("original_name") or "", *(
                self.media_table.item(row, column).text() if self.media_table.item(row, column) else ""
                for column in range(self.media_table.columnCount()))]).casefold()
            name_matches = not query or query in search_text
            type_matches = kind == "ALL" or row_kind == kind or kind == "OTHER" and row_kind not in {
                "IMAGE", "AUDIO", "VIDEO"}
            self.media_table.setRowHidden(row, not (name_matches and type_matches))
        current = self.media_table.currentRow()
        if current >= 0 and self.media_table.isRowHidden(current):
            self.media_table.clearSelection(); self.media_table.setCurrentCell(-1, -1)
            self._media_selection_changed()

    def _update_detected_media_format(self, attachment_id, detected, codec=None, container=None):
        if not detected:
            return
        record = self._media_metadata_by_attachment.get(attachment_id)
        if record is not None:
            record["format_detected"] = detected
            record["codec_detected"] = codec or record.get("codec_detected")
            record["container_detected"] = container or record.get("container_detected")
        display = f"{detected} / {codec}" if codec else str(detected)
        for row in range(self.media_table.rowCount()):
            item = self.media_table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == attachment_id:
                format_item = self.media_table.item(row, 1)
                if format_item:
                    format_item.setText(display)
                    format_item.setToolTip(display)
                break

    def _update_media_context_header(self):
        if not hasattr(self, "media_context_label"):
            return
        context = self._current_context()
        if not context:
            self.media_context_label.setText(tr("intelligence.select_analysis"))
            return
        conversation_text = self.conversation_box.currentText() or tr("intelligence.all_conversations")
        self.media_context_label.setText(tr("intelligence.media_studio_summary",
            conversation=conversation_text, count=self.media_table.rowCount()))

    def refresh_findings(self, *_):
        case_id = self.case_box.currentData(); self.findings_table.setRowCount(0)
        if case_id is None: self._selection_changed(); return
        for finding in self.findings.list_findings(case_id, text=self.finding_filter.text()):
            catalog = get_language_manager().catalogs[get_language_manager().current_language]
            rule_key = f"intelligence.rule.{finding['rule_id']}"
            kind = tr(rule_key) if finding["rule_id"] and rule_key in catalog else finding["finding_type"]
            state = tr("intelligence.status." + finding["review_status"])
            relevance = tr("intelligence.relevance." + finding["relevance"])
            self._append_row(self.findings_table, (finding["title"], kind, state, relevance,
                ", ".join(item[:8] for item in finding["evidence_ids"])), finding["id"])
        self._selection_changed()

    def _selection_changed(self):
        enabled = bool(self.findings_table.selectedItems()) and not self.runner.active_tasks
        for button in (self.review_button, self.confirm_button, self.reject_button, self.edit_button): button.setEnabled(enabled)

    def _selected_finding_id(self):
        row = self.findings_table.currentRow()
        item = self.findings_table.item(row, 0) if row >= 0 else None
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _review(self, status):
        finding_id = self._selected_finding_id(); actor = self.actor_edit.text().strip()
        if not finding_id or not actor: return
        self.runner.start("finding_review", lambda: self.findings.update_review(finding_id, actor=actor, status=status), component="IntelligencePage", owner_id=self.operation_owner_id)

    def show_finding_details(self, item):
        finding = self.findings.get_finding(item.data(Qt.ItemDataRole.UserRole))
        if not finding: return
        sources = "\n".join(f"• {source.get('source_name') or source.get('source_reference_id') or ''} · lines {source.get('line_start') or '?'}–{source.get('line_end') or '?'}"
                             for source in finding["sources"])
        text = "\n\n".join((finding["title"], finding["description"], tr("intelligence.methodology") + ": " + finding["methodology"],
            tr("intelligence.limitations") + ": " + finding["limitations"], tr("intelligence.sources") + ":\n" + (sources or tr("intelligence.no_source_detail")),
            tr("intelligence.confirmation_notice")))
        dialog = QMessageBox(self); dialog.setWindowTitle(tr("intelligence.finding_details"))
        dialog.setTextFormat(Qt.TextFormat.PlainText); dialog.setText(text); dialog.exec()

    def edit_finding(self):
        finding_id = self._selected_finding_id(); actor = self.actor_edit.text().strip()
        if not finding_id or not actor: return
        finding = self.findings.get_finding(finding_id)
        if not finding: return
        dialog = QDialog(self); dialog.setWindowTitle(tr("intelligence.edit_interpretation")); form = QFormLayout(dialog)
        title = QLineEdit(finding["title"]); description = QTextEdit(finding["description"])
        methodology = QTextEdit(finding["methodology"]); observations = QTextEdit(finding["observations"])
        limitations = QTextEdit(finding["limitations"]); relevance = QComboBox()
        for code in ("INFORMATIONAL", "LOW", "MEDIUM", "HIGH"):
            relevance.addItem(tr(f"intelligence.relevance.{code}"), code)
        relevance.setCurrentIndex(max(0, relevance.findData(finding["relevance"])))
        form.addRow(tr("intelligence.finding_title"), title); form.addRow(tr("intelligence.description"), description)
        form.addRow(tr("intelligence.methodology"), methodology); form.addRow(tr("intelligence.limitations"), limitations)
        form.addRow(tr("intelligence.observations"), observations); form.addRow(tr("intelligence.relevance"), relevance)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept); buttons.rejected.connect(dialog.reject); form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted: return
        values = dict(title=title.text(), description=description.toPlainText(), methodology=methodology.toPlainText(),
            limitations=limitations.toPlainText(), observations=observations.toPlainText(), relevance=relevance.currentData())
        self.runner.start("finding_review", lambda: self.findings.update_review(finding_id, actor=actor, **values), component="IntelligencePage", owner_id=self.operation_owner_id)

    def export_findings(self):
        case_id = self.case_box.currentData(); actor = self.actor_edit.text().strip()
        if case_id is None or not actor:
            QMessageBox.information(self, tr("common.validation"), tr("intelligence.actor_required")); return
        path, _ = QFileDialog.getSaveFileName(self, tr("intelligence.export_findings"), "elowen-findings.json", "JSON (*.json)")
        if not path: return
        self.runner.start("findings_export", lambda: self.findings.export_json(path, case_id=case_id, actor=actor), component="IntelligencePage", owner_id=self.operation_owner_id)

    def create_manual_finding(self):
        analysis_id = self.analysis_box.currentData(); actor = self.actor_edit.text().strip()
        case_id = self.case_box.currentData()
        if not analysis_id or not actor:
            QMessageBox.information(self, tr("common.validation"), tr("intelligence.actor_required")); return
        dialog = QDialog(self); dialog.setWindowTitle(tr("intelligence.manual")); form = QFormLayout(dialog)
        title = QLineEdit(); description = QTextEdit(); methodology = QLineEdit(); limitations = QLineEdit()
        form.addRow(tr("intelligence.finding_title"), title); form.addRow(tr("intelligence.description"), description)
        form.addRow(tr("intelligence.methodology"), methodology); form.addRow(tr("intelligence.limitations"), limitations)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept); buttons.rejected.connect(dialog.reject); form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted: return
        with closing(get_connection(self.db_path)) as connection:
            run = connection.execute("SELECT id,evidence_id FROM intelligence_runs WHERE analysis_id=? AND case_id=? AND status='COMPLETED' ORDER BY completed_at_utc DESC LIMIT 1", (analysis_id, case_id)).fetchone()
        if not run:
            QMessageBox.information(self, tr("common.validation"), tr("intelligence.run_before_manual")); return
        args = dict(case_id=case_id, evidence_id=run["evidence_id"], analysis_id=analysis_id,
            intelligence_run_id=run["id"], actor=actor, title=title.text(), description=description.toPlainText(),
            methodology=methodology.text(), limitations=limitations.text())
        self.runner.start("manual_finding", lambda: self.findings.create_manual(**args), component="IntelligencePage", owner_id=self.operation_owner_id)

    def _media_selection_changed(self):
        row = self.media_table.currentRow(); item = self.media_table.item(row, 0) if row >= 0 else None
        selected_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        media_type = item.data(Qt.ItemDataRole.UserRole + 1) if item else None
        if selected_id != self._selected_media_attachment_id:
            if self._pending_preview_request and self._pending_preview_request["attachment_id"] != selected_id:
                self._discard_pending_preview("SELECTION_CHANGED")
            self.stop_audio()
            self._selected_media_attachment_id = selected_id
            self._audio_attachment_id = None
            self._preview_attachment_id = None
            self.audio_diagnostic_label.setToolTip("")
            self.audio_diagnostic_label.setText(tr("intelligence.audio_output_diagnostic_idle"))
            self._clear_image_view(tr("intelligence.preview_notice"))
            self.image_status_label.setText(tr("intelligence.image_preview_select", name=""))
            self._show_media_properties(selected_id)
        if not item:
            self.media_viewer_stack.setCurrentWidget(self.media_viewer_empty)
        elif media_type == "IMAGE":
            self.media_viewer_stack.setCurrentWidget(self.image_controls)
            if self._preview_attachment_id != selected_id:
                self._clear_image_view(tr("intelligence.image_preview_select", name=item.text()))
                self.image_status_label.setText(tr("intelligence.image_preview_select", name=item.text()))
        elif media_type == "AUDIO":
            self.media_viewer_stack.setCurrentWidget(self.audio_controls)
            if self._audio_attachment_id != selected_id:
                self.audio_waveform.setPixmap(QPixmap())
                self.audio_waveform.setText(tr("intelligence.audio_waveform_pending"))
                self._apply_audio_duration_hint(selected_id)
        elif media_type == "VIDEO":
            self.media_viewer_stack.setCurrentWidget(self.video_controls)
        else:
            self.media_viewer_stack.setCurrentWidget(self.media_viewer_empty)
        if selected_id != self._video_attachment_id:
            self.stop_video(discard_audio=True); self._video_frames = []; self._video_current_pixmap = QPixmap()
            self._video_run_id = self._video_attachment_id = self._video_source_sha256 = None
            self.video_slider.setEnabled(False); self.video_pause_button.setEnabled(False)
            self.video_stop_button.setEnabled(False); self.video_export_button.setEnabled(False)
            self.video_previous_frame_button.setEnabled(False); self.video_next_frame_button.setEnabled(False)
            self.video_frame_gallery.clear()
            self._clear_video_image()
        has_actor = bool(self.actor_edit.text().strip())
        current_context=self._current_context() or {}
        busy = (self.runner.is_channel_busy("media_viewer")
            or self.runner.is_resource_busy(self._media_resource_keys(current_context)))
        self.audio_device_panel.setVisible(media_type in {"AUDIO", "VIDEO"})
        status = item.data(Qt.ItemDataRole.UserRole + 2) if item else None
        availability = item.data(Qt.ItemDataRole.UserRole + 3) if item else None
        # A file can be bound to one verified attachment SHA while its message association is ambiguous.
        # Content viewing is allowed from the verified attachment ID; message attribution remains ambiguous.
        content_available = availability in {"AVAILABLE", "AMBIGUOUS_MATCH"}
        ready = bool(item and status in {"READABLE", "NOT_ANALYZED"} and content_available)
        image_ready = ready
        self.preview_button.setEnabled(bool(image_ready and media_type == "IMAGE" and has_actor and not busy))
        self.play_audio_button.setEnabled(bool(ready and media_type == "AUDIO" and has_actor and not busy))
        self.video_play_button.setEnabled(bool(ready and media_type == "VIDEO" and has_actor and not busy))
        self._update_video_instructions(item, media_type, status, availability, has_actor, busy)
        self._update_media_context_header()
        if media_type != "AUDIO":
            self.stop_audio()
        self._refresh_media_context_panels(selected_id)

    def _refresh_media_context_panels(self, attachment_id):
        """Refresh bottom context tables from persisted, occurrence-level records."""
        record = self._media_metadata_by_attachment.get(attachment_id) if attachment_id else None
        context = self._current_context()
        cache_key = (tuple((context or {}).get(key) for key in
            ("case_id", "evidence_id", "work_copy_id", "analysis_id")),
            attachment_id, record.get("intelligence_run_id") if record else None)
        if cache_key == self._media_context_panel_key:
            return
        self._media_context_panel_key = cache_key
        for table in (self.media_references_table, self.media_timeline_table, self.media_findings_table):
            table.setRowCount(0)
        references = tuple(record.get("references", ())) if record else ()
        for reference in references:
            message_id = reference.message_id or ""
            conversation = reference.conversation_title or reference.conversation_id or ""
            participant = reference.participant_label or tr("analysis.unknown")
            source = reference.source_name or reference.matched_member_name or reference.declared_name
            if reference.line_start is not None:
                source = f"{source} · {reference.line_start}"
                if reference.line_end and reference.line_end != reference.line_start:
                    source += f"–{reference.line_end}"
            first = self._append_row(self.media_references_table,
                (message_id, conversation, participant,
                 self._display_code("attachment_match", reference.match_status), source),
                reference.reference_id)
            if first is not None:
                first.setData(Qt.ItemDataRole.UserRole + 1, reference.conversation_id)
                first.setData(Qt.ItemDataRole.UserRole + 2, message_id)
            timestamp = reference.timestamp_local or reference.timestamp_original or tr("analysis.unknown")
            if reference.timestamp_quality:
                timestamp = f"{timestamp} · {self._display_code('timestamp_quality', reference.timestamp_quality)}"
            preview = _plain_message_preview(reference.message_text)
            timeline_first = self._append_row(self.media_timeline_table,
                (timestamp, conversation, participant,
                 tr(f"analysis.direction.{reference.direction or 'UNKNOWN'}"), preview),
                reference.reference_id)
            if timeline_first is not None:
                timeline_first.setData(Qt.ItemDataRole.UserRole + 1, reference.conversation_id)
                timeline_first.setData(Qt.ItemDataRole.UserRole + 2, message_id)
                timeline_first.setToolTip(timestamp)
                preview_cell = self.media_timeline_table.item(timeline_first.row(), 4)
                if preview_cell is not None:
                    preview_cell.setToolTip(reference.message_text or "")
        findings = ()
        if record and context and record.get("analysis_id") == context.get("analysis_id"):
            findings = self.multimedia_service.list_linked_findings(
                analysis_id=context["analysis_id"], attachment_id=attachment_id)
        for finding in findings:
            self._append_row(self.media_findings_table,
                (finding.get("title", ""),
                 self._display_code("finding_status", finding.get("review_status")),
                 self._display_code("relevance", finding.get("relevance")),
                 f"{finding.get('rule_id') or ''} {finding.get('rule_version') or ''}".strip()),
                finding.get("id"))
        for context_widget, table in (
            (self.media_references_context, self.media_references_table),
            (self.media_timeline_context, self.media_timeline_table),
            (self.media_findings_context, self.media_findings_table),
        ):
            empty_label = context_widget.empty_label
            empty_label.setVisible(table.rowCount() == 0)
            table.setVisible(table.rowCount() > 0)

    def _open_media_message_reference(self, item):
        if item is None:
            return
        message_id = item.data(Qt.ItemDataRole.UserRole + 2)
        if not message_id:
            return
        context = self._current_context() or {}
        self.message_reference_requested.emit({
            "case_id": context.get("case_id"), "evidence_id": context.get("evidence_id"),
            "work_copy_id": context.get("work_copy_id"), "analysis_id": context.get("analysis_id"),
            "conversation_id": item.data(Qt.ItemDataRole.UserRole + 1), "message_id": message_id,
        })

    def _update_video_instructions(self, item, media_type, status, availability, has_actor, busy):
        record = (self._media_metadata_by_attachment.get(
            item.data(Qt.ItemDataRole.UserRole), {}) if item else {})
        references = record.get("references", ())
        has_ambiguous_reference = any(
            (reference.get("match_status") if isinstance(reference, dict)
                else getattr(reference, "match_status", None)) == "AMBIGUOUS_MATCH"
            for reference in references)
        if media_type != "VIDEO":
            self.video_status_label.setText(tr("intelligence.video_select_file"))
        elif not has_actor:
            self.video_status_label.setText(tr("intelligence.actor_required"))
        elif status not in {"READABLE", "NOT_ANALYZED"}:
            self.video_status_label.setText(tr("intelligence.media_status." + str(status)))
        elif availability == "AMBIGUOUS_MATCH" or has_ambiguous_reference:
            self.video_status_label.setText(tr("intelligence.video_ambiguous_content_verified"))
        elif availability != "AVAILABLE":
            self.video_status_label.setText(tr("intelligence.media_availability." + str(availability)))
        elif busy:
            self.video_status_label.setText(tr("intelligence.video_wait_for_task"))
        else:
            self.video_status_label.setText(tr("intelligence.video_ready"))

    def _show_media_properties(self, attachment_id):
        self.media_properties.clear()
        record = self._media_metadata_by_attachment.get(attachment_id)
        if not record:
            self.media_properties.addTopLevelItem(make_table_item_read_only(QTreeWidgetItem([
                tr("intelligence.media_properties"), tr("intelligence.media_properties_select")])))
            return
        metadata = record["metadata"] if isinstance(record.get("metadata"), dict) else {}
        audio = metadata.get("audio") if isinstance(metadata.get("audio"), dict) else {}
        video = metadata.get("video") if isinstance(metadata.get("video"), dict) else {}
        audio_analysis = metadata.get("audio_analysis") if isinstance(metadata.get("audio_analysis"), dict) else {}
        image_metadata = [
            ("intelligence.property.orientation", metadata.get("orientation")),
            ("intelligence.property.capture_date", metadata.get("exif_capture_date")),
            ("intelligence.property.device_make", metadata.get("device_make")),
            ("intelligence.property.device_model", metadata.get("device_model")),
            ("intelligence.property.gps", _format_gps(metadata.get("gps_coordinates"))),
            ("intelligence.property.xmp", _metadata_status(metadata.get("xmp_status"))),
            ("intelligence.property.iptc", _metadata_status(metadata.get("iptc_status"))),
        ]
        image_calculated = [
            ("intelligence.property.histogram_rgb", tr("intelligence.property.histogram_256_bins") if metadata.get("histogram_rgb_256") else None),
            ("intelligence.property.histogram_luminance", tr("intelligence.property.histogram_256_bins") if metadata.get("histogram_luminance_256") else None),
            ("intelligence.property.perceptual_hash", metadata.get("perceptual_hash_ahash_8x8")),
        ]
        technical = {
            "IMAGE": [("intelligence.property.dimensions", _format_dimensions(metadata.get("width"), metadata.get("height"))),
                ("intelligence.property.color_mode", metadata.get("mode")),
                ("intelligence.property.color_depth", f"{metadata['color_depth_bits_per_pixel']} bit/pixel" if metadata.get("color_depth_bits_per_pixel") else None)],
            "AUDIO": [("intelligence.property.codec", record.get("codec_detected") or metadata.get("codec") or audio.get("codec")),
                ("intelligence.property.container", record.get("container_detected") or metadata.get("container")),
                ("intelligence.property.sample_rate", _format_frequency(metadata.get("sample_rate_hz") or audio.get("sample_rate_hz"))),
                ("intelligence.property.channels", metadata.get("channels") or audio.get("channels")),
                ("intelligence.property.duration", _format_duration(metadata.get("duration_seconds"))),
                ("intelligence.property.bitrate", _format_bitrate(metadata.get("bit_rate_bps")))],
            "VIDEO": [("intelligence.property.video_codec", record.get("codec_detected") or video.get("codec")),
                ("intelligence.property.container", record.get("container_detected") or metadata.get("container")),
                ("intelligence.property.dimensions", _format_dimensions(video.get("width"), video.get("height"))),
                ("intelligence.property.frame_rate", _format_frame_rate(video.get("frame_rate"))),
                ("intelligence.property.time_base", video.get("time_base")),
                ("intelligence.property.audio_codec", audio.get("codec")),
                ("intelligence.property.duration", _format_duration(metadata.get("duration_seconds"))),
                ("intelligence.property.bitrate", _format_bitrate(metadata.get("bit_rate_bps")))],
        }.get(record["media_type"], [])
        calculated = image_calculated + [
            ("intelligence.property.peak_dbfs", audio_analysis.get("peak_level_dbfs")),
            ("intelligence.property.rms_dbfs", audio_analysis.get("rms_level_dbfs")),
        ]
        groups = {
            "intelligence.property_group.general": [
                ("intelligence.property.original_filename", record.get("original_name")),
                ("intelligence.property.media_type", tr("type." + str(record["media_type"]).casefold())),
                ("intelligence.property.format", record.get("preview_format") or record.get("format_detected") or metadata.get("format") or metadata.get("container")),
                ("intelligence.property.preview_dimensions", _format_dimensions(*(record.get("preview_dimensions") or (None, None)))),
                ("intelligence.property.declared_extension", record.get("declared_extension"))],
            "intelligence.property_group.integrity": [
                ("intelligence.property.size", _format_bytes(record.get("size_bytes"))),
                ("intelligence.property.sha256", record.get("sha256")),
                ("intelligence.property.eie_processing", tr("intelligence.media_status." + str(record["status"]))),
                ("intelligence.property.presentation_status", tr("intelligence.presentation." +
                    str(record.get("decoding_status", "NOT_REQUESTED")))),
                ("intelligence.property.availability", tr("intelligence.media_availability." + str(record["availability"])))],
            "intelligence.property_group.technical": technical,
            "intelligence.property_group.original_metadata": image_metadata + [
                ("intelligence.property.exif_tags", _human_value(metadata.get("exifread_tags")))],
            "intelligence.property_group.calculated": calculated,
            "intelligence.property_group.provenance": [
                ("intelligence.property.case_id", record.get("case_id")),
                ("intelligence.property.evidence_id", record.get("evidence_id")),
                ("intelligence.property.work_copy_id", record.get("work_copy_id")),
                ("intelligence.property.analysis_id", record.get("analysis_id")),
                ("intelligence.property.intelligence_run_id", record.get("intelligence_run_id"))],
            "intelligence.property_group.references": [
                ("intelligence.property.references", _format_reference_summary(record.get("references", ())))],
            "intelligence.property_group.interpretation": [
                ("intelligence.property.interpretation", tr("intelligence.property.declared_metadata_notice"))],
            "intelligence.property_group.limitations": [
                ("intelligence.property.limitation", tr("intelligence.property.metadata_limitations"))] +
                [("intelligence.property.warning", warning) for warning in (record.get("warnings") or [])],
        }
        group_order = ["intelligence.property_group.general", "intelligence.property_group.integrity",
            "intelligence.property_group.technical", "intelligence.property_group.original_metadata",
            "intelligence.property_group.calculated", "intelligence.property_group.provenance",
            "intelligence.property_group.references",
            "intelligence.property_group.interpretation", "intelligence.property_group.limitations"]
        for group_key in group_order:
            if not group_key:
                continue
            rows = [(label, value) for label, value in groups[group_key] if value not in (None, "", [])]
            if not rows:
                continue
            group = make_table_item_read_only(QTreeWidgetItem([tr(group_key), ""]))
            self.media_properties.addTopLevelItem(group)
            for label_key, value in rows:
                display = value if isinstance(value, str) else _human_value(value)
                child = make_table_item_read_only(QTreeWidgetItem([tr(label_key), display]))
                child.setToolTip(0, tr(label_key)); child.setToolTip(1, display)
                group.addChild(child)
            group.setExpanded(group_key in {
                "intelligence.property_group.general", "intelligence.property_group.integrity"})

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._media_preferences_restored and self.media_splitter.width() > 0:
            self._restore_media_preferences()
            self._media_preferences_restored = True
        if self.tabs.currentIndex() == 3:
            self._schedule_media_layout()
        self._render_video_pixmap()
        if self._image_fit_mode and not self._preview_pixmap.isNull():
            QTimer.singleShot(0, self._fit_image)

    def _schedule_media_layout(self):
        if self._media_layout_pending or self._media_layout_applying:
            return
        self._media_layout_pending = True
        self._media_layout_timer.start()

    def _run_scheduled_media_layout(self):
        self._media_layout_pending = False
        if self.tabs.currentIndex() == 3:
            self._ensure_media_layout()

    def _restore_media_preferences(self):
        layout_version = self._settings.value("media/layout_version", 0, type=int)
        if layout_version >= 2:
            for key, splitter in (("media/studio_splitter", self.media_splitter),
                                  ("media/context_splitter", self.media_vertical_splitter)):
                values = self._settings.value(key, None)
                if isinstance(values, (list, tuple)) and len(values) == splitter.count():
                    try:
                        splitter.setSizes([max(0, int(value)) for value in values])
                    except (TypeError, ValueError):
                        pass
            collapsed = self._settings.value("media/inspector_collapsed", False, type=bool)
        else:
            # Version 1 persisted a zero-width inspector and a viewer-sized
            # splitter that made the studio unusable at 1240 px.  Migrate once
            # instead of restoring the invalid geometry forever.
            collapsed = False
            values = self._settings.value("media/context_splitter", None)
            if isinstance(values, (list, tuple)) and len(values) == self.media_vertical_splitter.count():
                try:
                    self.media_vertical_splitter.setSizes([max(0, int(value)) for value in values])
                except (TypeError, ValueError):
                    pass
        audio_volume = self._settings.value("media/audio_volume", 80, type=int)
        video_volume = self._settings.value("media/video_volume", 80, type=int)
        if layout_version < 2:
            # Low values left behind by earlier diagnostics are not a reliable
            # user preference.  Keep an explicit choice after this migration.
            audio_volume = 80 if audio_volume < 25 else audio_volume
            video_volume = 80 if video_volume < 25 else video_volume
        self.audio_volume_slider.setValue(max(0, min(100, audio_volume)))
        self.video_volume_slider.setValue(max(0, min(100, video_volume)))
        self.zoom_slider.setValue(100)
        self.zoom_slider.setEnabled(not self._preview_pixmap.isNull())
        self.inspector_toggle.blockSignals(True)
        self.inspector_toggle.setChecked(not collapsed)
        self.inspector_toggle.blockSignals(False)
        self._inspector_collapsed = bool(collapsed)
        self.inspector_toggle.setToolTip(tr(
            "intelligence.media_inspector_show" if collapsed else "intelligence.media_inspector_hide"))
        context_tab = self._settings.value("media/context_tab", 0, type=int)
        if 0 <= context_tab < self.media_context_tabs.count():
            self.media_context_tabs.setCurrentIndex(context_tab)
        QTimer.singleShot(0, lambda: self._ensure_media_layout(
            prefer_proportions=layout_version < 2))

    def _save_media_preferences(self):
        self._settings.setValue("media/layout_version", 2)
        self._settings.setValue("media/studio_splitter", self.media_splitter.sizes())
        self._settings.setValue("media/context_splitter", self.media_vertical_splitter.sizes())
        self._settings.setValue("media/inspector_collapsed", self._inspector_collapsed)
        self._settings.setValue("media/inspector_size", self._inspector_previous_size)
        self._settings.setValue("media/audio_volume", self.audio_volume_slider.value())
        self._settings.setValue("media/video_volume", self.video_volume_slider.value())
        self._settings.setValue("media/context_tab", self.media_context_tabs.currentIndex())
        self._settings.sync()

    def _toggle_media_inspector(self, visible):
        sizes = self.media_splitter.sizes()
        if not visible and sizes and sizes[-1] > 0:
            self._inspector_previous_size = max(190, sizes[-1])
        self._present_inspector(visible)
        self._ensure_media_layout(prefer_proportions=True)
        self._preference_save_timer.start()

    def preview_selected_image(self, attachment_id=None, intelligence_run_id=None) -> TaskSubmission:
        """Admit an ID-bound preview; EIE enrichment is optional, provenance is not."""
        row = self.media_table.currentRow(); item = self.media_table.item(row, 0) if row >= 0 else None
        actor = self.actor_edit.text().strip()
        selected_attachment_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        if (not item or (attachment_id is not None and selected_attachment_id != attachment_id)
                or item.data(Qt.ItemDataRole.UserRole + 1) != "IMAGE"):
            return TaskSubmission(OperationAdmissionStatus.INVALID_CONTEXT,
                reason="Select an image attachment from the current analysis.")
        context = self._current_context()
        if not context:
            return TaskSubmission(OperationAdmissionStatus.INVALID_CONTEXT,
                reason="A completed WhatsApp analysis is required.")
        if not actor:
            return TaskSubmission(OperationAdmissionStatus.REJECTED,
                reason="A declared operator is required.")
        attachment_id = selected_attachment_id
        resolved = self.multimedia_service.resolve_attachment(case_id=context["case_id"],
            evidence_id=context["evidence_id"], work_copy_id=context["work_copy_id"],
            analysis_id=context["analysis_id"], attachment_id=attachment_id)
        if not resolved or resolved["media_type"] != "IMAGE":
            return TaskSubmission(OperationAdmissionStatus.INVALID_CONTEXT,
                reason="The attachment is not part of the selected verified analysis.")
        if resolved["availability"] not in {"AVAILABLE", "AMBIGUOUS_MATCH"}:
            return TaskSubmission(OperationAdmissionStatus.PROVENANCE_FAILED,
                reason="The physical attachment is not available in the verified working copy.")
        digest = resolved.get("sha256") or ""
        if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest.lower()):
            return TaskSubmission(OperationAdmissionStatus.PROVENANCE_FAILED,
                reason="The attachment has no valid SHA-256 reference.")
        context = {key: context[key] for key in
            ("case_id", "evidence_id", "work_copy_id", "analysis_id")}
        context["attachment_id"] = attachment_id
        enrichment_run_id = self._current_intelligence_run()
        idempotency_key = ":".join(str(value) for value in context.values() if value) + f":{digest}"
        def still_selected_and_valid():
            current_row = self.media_table.currentRow()
            current_item = self.media_table.item(current_row, 0) if current_row >= 0 else None
            if (not current_item or current_item.data(Qt.ItemDataRole.UserRole) != attachment_id
                    or any((self._current_context() or {}).get(key) != context.get(key)
                        for key in ("case_id", "evidence_id", "work_copy_id", "analysis_id"))
                    or self.actor_edit.text().strip() != actor):
                return False
            current = self.multimedia_service.resolve_attachment(**context)
            return bool(current and current["sha256"] == resolved["sha256"]
                and current["availability"] in {"AVAILABLE", "AMBIGUOUS_MATCH"})

        submission = self.runner.submit("preview", lambda: {**self.multimedia_service.preview_image(
            **context, actor=actor), "case_id": context["case_id"],
            "intelligence_run_id": enrichment_run_id}, operation_type="image_preview",
            component="IntelligencePage", owner_id=self.operation_owner_id, channel="media_viewer", context=context,
            idempotency_key=idempotency_key,
            resource_keys=self._media_resource_keys(context), queue_if_busy=True,
            precondition=still_selected_and_valid)
        if submission.status == "STARTED":
            self._active_preview_target = None
            self._last_media_navigation_resolution = MediaNavigationResolution(None, "PREVIEW_STARTED")
            return submission
        if submission.status == "ALREADY_RUNNING":
            self._last_media_navigation_resolution = MediaNavigationResolution(None, "PREVIEW_ALREADY_RUNNING")
            return submission
        if submission.status == "QUEUED":
            self._queue_pending_preview(None, submission.blocking_operation_id,
                submission.request_id, context=context)
            return submission
        return submission

    @staticmethod
    def _media_resource_keys(context):
        return tuple(f"{kind}:{context[kind + '_id']}" for kind in ("evidence", "work_copy")
            if context.get(kind + "_id"))

    def _media_operation_context(self, attachment_id):
        current = self._current_context()
        if not current or not attachment_id:
            return None
        row = self.multimedia_service.resolve_attachment(
            case_id=current["case_id"], evidence_id=current["evidence_id"],
            work_copy_id=current["work_copy_id"], analysis_id=current["analysis_id"],
            attachment_id=attachment_id)
        if not row or row.get("availability") not in {"AVAILABLE", "AMBIGUOUS_MATCH"}:
            return None
        digest = row.get("sha256") or ""
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest.lower()):
            return None
        return {key: current[key] for key in
            ("case_id", "evidence_id", "work_copy_id", "analysis_id")} | {
                "attachment_id": attachment_id,
                "intelligence_run_id": self._current_intelligence_run(),
            }

    def _media_request_still_selected(self, context, actor):
        current = self._current_context()
        row = self.media_table.currentRow()
        item = self.media_table.item(row, 0) if row >= 0 else None
        if (not item or item.data(Qt.ItemDataRole.UserRole) != context.get("attachment_id")
                or not current or any(current.get(key) != context.get(key) for key in
                    ("case_id", "evidence_id", "work_copy_id", "analysis_id"))
                or self.actor_edit.text().strip() != actor):
            return False
        resolved = self.multimedia_service.resolve_attachment(
            case_id=context["case_id"], evidence_id=context["evidence_id"],
            work_copy_id=context["work_copy_id"], analysis_id=context["analysis_id"],
            attachment_id=context["attachment_id"])
        metadata = self._media_metadata_by_attachment.get(context["attachment_id"], {})
        return bool(resolved and resolved.get("sha256") == metadata.get("sha256")
            and resolved.get("availability") in {"AVAILABLE", "AMBIGUOUS_MATCH"})

    def _media_result_matches_current_context(self, result):
        current = self._current_context()
        row = self.media_table.currentRow()
        item = self.media_table.item(row, 0) if row >= 0 else None
        if (not current or not item
                or item.data(Qt.ItemDataRole.UserRole) != result.get("attachment_id")
                or any(result.get(key) != current.get(key) for key in
                    ("case_id", "evidence_id", "work_copy_id", "analysis_id"))):
            return False
        run_id = result.get("intelligence_run_id")
        if run_id and run_id != self._current_intelligence_run():
            return False
        metadata = self._media_metadata_by_attachment.get(result.get("attachment_id"), {})
        return bool(metadata and result.get("media_sha256") == metadata.get("sha256"))

    def _set_zoom(self, value):
        if not self._fitting_image:
            self._image_fit_mode = False
        self.zoom_level = value
        if not self._preview_pixmap.isNull():
            self.zoom_value_label.setText(f"{value} %")
            self.preview_view.resetTransform()
            self.preview_view.scale(value / 100.0, value / 100.0)
            self.preview_view.centerOn(self.preview_item)
        else:
            self.zoom_value_label.setText(tr("intelligence.zoom_not_available"))

    def _zoom_changed(self, value):
        self._set_zoom(value)

    def _check_image_view_state(self):
        """Expose rendering and viewport geometry without logging evidence content."""
        pixmap = self.preview_item.pixmap()
        size = pixmap.size() if not pixmap.isNull() else QSize(0, 0)
        viewport = self.preview_view.viewport().size()
        visible = bool(self.media_viewer_stack.currentWidget() is self.image_controls
            and self.preview_view.isVisibleTo(self) and self.preview_item.isVisible()
            and not size.isEmpty()
            and viewport.width() > 1 and viewport.height() > 1)
        self.image_status_label.setText(tr("intelligence.image_view_state",
            state=tr("intelligence.image_view_visible" if visible else "intelligence.image_view_not_visible"),
            image_width=size.width(), image_height=size.height(),
            viewport_width=viewport.width(), viewport_height=viewport.height()))

    def _clear_image_view(self, instruction=None):
        self._preview_pixmap = QPixmap()
        self._image_display_pixmap = QPixmap()
        self.preview_item.setPixmap(QPixmap())
        self.image_scene.setSceneRect(QRectF(0, 0, 1, 1))
        self.preview_view.resetTransform()
        self.zoom_slider.setEnabled(False)
        self.zoom_value_label.setText(tr("intelligence.zoom_not_available"))
        self.zoom_level = 100
        self._preview_rotation = 0
        if instruction is not None:
            self.image_status_label.setText(instruction)

    def _set_image_item_from_source(self):
        if self._preview_pixmap.isNull():
            self._clear_image_view()
            return False
        transform = QTransform().rotate(self._preview_rotation)
        display = self._preview_pixmap.transformed(
            transform, Qt.TransformationMode.SmoothTransformation)
        if display.isNull():
            self._clear_image_view(tr("intelligence.image_render_error"))
            return False
        self._image_display_pixmap = display
        self.preview_item.setPixmap(display)
        self.preview_item.setPos(0, 0)
        bounds = self.preview_item.boundingRect()
        self.image_scene.setSceneRect(QRectF(0, 0, bounds.width(), bounds.height()))
        return True

    def _fit_image(self):
        if self._preview_pixmap.isNull():
            return
        width, height = self.preview_view.viewport().width(), self.preview_view.viewport().height()
        if width <= 10 or height <= 10:
            return
        if not self._set_image_item_from_source():
            return
        image = self._image_display_pixmap.size()
        if image.width() > 0 and image.height() > 0:
            factor = min(width / image.width(), height / image.height())
            self._image_fit_mode = True; self._fitting_image = True
            fitted_zoom = max(self.zoom_slider.minimum(), min(self.zoom_slider.maximum(),
                round(factor * 100)))
            self.zoom_slider.setValue(fitted_zoom)
            self._set_zoom(self.zoom_slider.value())
            self._fitting_image = False

    def _rotate_image(self, degrees):
        if self._preview_pixmap.isNull():
            return
        self._preview_rotation = (self._preview_rotation + degrees) % 360
        if not self._set_image_item_from_source():
            return
        if self._image_fit_mode:
            self._fit_image()
        else:
            self._set_zoom(self.zoom_slider.value())

    def _open_image_fullscreen(self):
        if self._image_display_pixmap.isNull():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("intelligence.media_viewer_title"))
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        scene = QGraphicsScene(dialog)
        item = QGraphicsPixmapItem(self._image_display_pixmap)
        item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        scene.addItem(item)
        scene.setSceneRect(item.boundingRect())
        view = QGraphicsView(scene)
        view.setBackgroundBrush(QColor("#090F0C"))
        view.setFrameShape(QFrame.Shape.NoFrame)
        view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        layout.addWidget(view, 1)
        close_btn = QPushButton(tr("intelligence.media_fullscreen_close"))
        close_btn.clicked.connect(dialog.accept)
        layout.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)
        dialog.showFullScreen()
        QTimer.singleShot(0, lambda: view.fitInView(item, Qt.AspectRatioMode.KeepAspectRatio))
        dialog.exec()

    def _open_video_fullscreen(self):
        if self._video_current_pixmap.isNull():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("intelligence.media_viewer_title"))
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        scene = QGraphicsScene(dialog)
        item = QGraphicsPixmapItem(self._video_current_pixmap)
        item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        scene.addItem(item)
        scene.setSceneRect(item.boundingRect())
        view = QGraphicsView(scene)
        view.setBackgroundBrush(QColor("#090F0C"))
        view.setFrameShape(QFrame.Shape.NoFrame)
        view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(view, 1)
        sync_timer = QTimer(dialog)
        sync_timer.setInterval(33)
        def _sync_frame():
            if not self._video_current_pixmap.isNull():
                item.setPixmap(self._video_current_pixmap)
                scene.setSceneRect(item.boundingRect())
                view.fitInView(item, Qt.AspectRatioMode.KeepAspectRatio)
        sync_timer.timeout.connect(_sync_frame)
        sync_timer.start()
        close_btn = QPushButton(tr("intelligence.media_fullscreen_close"))
        close_btn.clicked.connect(dialog.accept)
        layout.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)
        dialog.showFullScreen()
        QTimer.singleShot(0, lambda: view.fitInView(item, Qt.AspectRatioMode.KeepAspectRatio))
        dialog.exec()
        sync_timer.stop()

    def play_selected_audio(self):
        row = self.media_table.currentRow(); item = self.media_table.item(row, 0) if row >= 0 else None
        actor = self.actor_edit.text().strip()
        if not item or item.data(Qt.ItemDataRole.UserRole + 1) != "AUDIO":
            self.audio_diagnostic_label.setText(tr("intelligence.media_select_audio")); return
        if not actor:
            self.audio_diagnostic_label.setText(tr("intelligence.actor_required")); return
        device = self._selected_audio_device()
        selected_format = self._audio_format_for_device(device) if device and not device.isNull() else None
        if selected_format is None:
            self.audio_diagnostic_label.setText(tr("intelligence.audio_output_unsupported")); return
        self.stop_audio()
        attachment_id = item.data(Qt.ItemDataRole.UserRole)
        self._apply_audio_duration_hint(attachment_id)
        device_id = bytes(device.id())
        sample_rate, channels, sample_format = selected_format
        self.audio_diagnostic_label.setText(tr("intelligence.audio_decoding"))
        context = self._media_operation_context(attachment_id)
        if context is None:
            self.audio_diagnostic_label.setText(tr("intelligence.select_analysis")); return
        run_id = context.get("intelligence_run_id")
        request_context = {key: value for key, value in context.items() if key != "intelligence_run_id"}
        submission=self.runner.submit("audio_decode", lambda: {**self.multimedia_service.decode_audio(
            **request_context, actor=actor, sample_rate=sample_rate, channels=channels,
            sample_format=sample_format), "intelligence_run_id": run_id, "output_device_id": device_id},
            operation_type="audio_decode",component="IntelligencePage",owner_id=self.operation_owner_id,channel="media_viewer",
            context=context,idempotency_key=":".join(str(value) for value in context.values() if value),
            resource_keys=self._media_resource_keys(context),
            precondition=lambda: self._media_request_still_selected(context, actor))
        if submission.status == "BUSY":
            self.audio_diagnostic_label.setText(tr("intelligence.media_wait_for_task"))

    def _selected_audio_device(self):
        wanted = self.audio_output_box.currentData()
        devices = QMediaDevices.audioOutputs()
        for device in devices:
            if bytes(device.id()) == wanted:
                return device
        default = QMediaDevices.defaultAudioOutput()
        return None if default.isNull() else default

    @staticmethod
    def _audio_format_for_device(device):
        if device is None or device.isNull():
            return None
        preferred = device.preferredFormat()
        # Try the verified video route first; negotiate a fallback only when unsupported.
        ordered_formats = [QAudioFormat.SampleFormat.Int16, preferred.sampleFormat(),
                           QAudioFormat.SampleFormat.Float]
        rates = [48_000, preferred.sampleRate(), 44_100, 32_000, 24_000, 22_050, 16_000]
        channels = [2, preferred.channelCount(), 1]
        seen = set()
        for sample_format in ordered_formats:
            if sample_format not in {
                    QAudioFormat.SampleFormat.Int16, QAudioFormat.SampleFormat.Float}:
                continue
            for rate in rates:
                for channel_count in channels:
                    key = (rate, channel_count, sample_format)
                    if key in seen or rate <= 0 or channel_count <= 0:
                        continue
                    seen.add(key)
                    audio_format = QAudioFormat()
                    audio_format.setSampleRate(rate); audio_format.setChannelCount(channel_count)
                    audio_format.setSampleFormat(sample_format)
                    if device.isFormatSupported(audio_format):
                        return (rate, channel_count,
                            "s16" if sample_format == QAudioFormat.SampleFormat.Int16 else "flt")
        return None

    def _refresh_audio_outputs(self):
        selected = self.audio_output_box.currentData()
        self.audio_output_box.blockSignals(True); self.audio_output_box.clear()
        devices = QMediaDevices.audioOutputs()
        default = QMediaDevices.defaultAudioOutput()
        default_id = bytes(default.id()) if not default.isNull() else None
        for device in devices:
            self.audio_output_box.addItem(device.description(), bytes(device.id()))
        index = self.audio_output_box.findData(selected if selected is not None else default_id)
        if index < 0 and self.audio_output_box.count():
            index = 0
        if index >= 0:
            self.audio_output_box.setCurrentIndex(index)
        self.audio_output_box.blockSignals(False)

    def _audio_output_changed(self, *_):
        if self._audio_sink is not None:
            selected = self._selected_audio_device()
            if selected is None or bytes(selected.id()) != self._audio_device_id:
                self.stop_audio()
                self.audio_diagnostic_label.setText(tr("intelligence.audio_output_changed"))

    def _start_audio_playback(self, decoded):
        audio_format = QAudioFormat()
        audio_format.setSampleRate(decoded["sample_rate_hz"])
        audio_format.setChannelCount(decoded["channels"])
        sample_type = (QAudioFormat.SampleFormat.Int16 if decoded["sample_format"] == "s16"
                       else QAudioFormat.SampleFormat.Float)
        audio_format.setSampleFormat(sample_type)
        device = self._selected_audio_device()
        if device is None or device.isNull() or bytes(device.id()) != decoded.get("output_device_id"):
            self.audio_diagnostic_label.setText(tr("intelligence.audio_output_changed")); return
        if not device.isFormatSupported(audio_format):
            self.audio_diagnostic_label.setText(tr("intelligence.audio_output_unsupported")); return
        self.stop_audio()
        self._audio_format = audio_format; self._audio_device_id = bytes(device.id())
        self._audio_duration_ms = int(decoded["duration_seconds"] * 1000)
        self._audio_position_base_ms = 0
        self._audio_operation_id = str(decoded.get("operation_id") or f"audio-{uuid.uuid4().hex[:12]}")
        self._audio_terminal_state = None
        self._audio_test_mode = bool(decoded.get("synthetic_test"))
        self._audio_data = QByteArray(decoded["pcm"])
        self._audio_buffer = QBuffer(self)
        self._audio_buffer.setData(self._audio_data)
        if not self._audio_buffer.open(QIODevice.OpenModeFlag.ReadOnly):
            self.audio_diagnostic_label.setText(tr("intelligence.audio_output_unsupported")); return
        self.audio_position_slider.setRange(0, self._audio_duration_ms)
        self.audio_position_slider.setValue(0)
        self.audio_position_slider.setEnabled(True)
        self.audio_time_label.setText(f"00:00 / {self._format_total_time(self._audio_duration_ms / 1000)}")
        self._audio_sink = QAudioSink(device, audio_format, self)
        sink = self._audio_sink
        generation = self._audio_generation
        sink.setVolume(self.audio_volume_slider.value() / 100.0)
        sink.stateChanged.connect(lambda state, source=sink, token=generation:
            self._audio_state_changed(state, source, token))
        self.audio_mute_button.blockSignals(True); self.audio_mute_button.setChecked(False)
        self.audio_mute_button.setText(tr("intelligence.audio_mute")); self.audio_mute_button.blockSignals(False)
        sink.start(self._audio_buffer)
        if self._audio_sink is not sink:
            return
        start_error = sink.error()
        if not _audio_is_no_error(start_error):
            error = self._display_code("audio_sink_error", _audio_error_code_str(start_error))
            self.audio_diagnostic_label.setText(tr("intelligence.audio_output_diagnostic_error", error=error))
            self._audio_terminal_state = "error"
            self.stop_audio(preserve_time=True)
            return
        self._audio_timer.start()
        self.pause_audio_button.setEnabled(True); self.resume_audio_button.setEnabled(False)
        self.stop_audio_button.setEnabled(True)
        self.audio_mute_button.setEnabled(True)
        self.audio_diagnostic_label.setText(self._audio_runtime_diagnostic(sink, "active"))

    def pause_audio(self):
        if self._audio_sink is None:
            return
        self._audio_sink.suspend()
        self.pause_audio_button.setEnabled(False); self.resume_audio_button.setEnabled(True)
        self.audio_diagnostic_label.setText(tr("intelligence.audio_paused"))

    def resume_audio(self):
        if self._audio_sink is None:
            return
        self._audio_sink.resume()
        self.pause_audio_button.setEnabled(True); self.resume_audio_button.setEnabled(False)
        self.audio_diagnostic_label.setText(tr("intelligence.audio_playing"))

    def _update_audio_volume_label(self, value):
        self.audio_volume_value.setText(f"{int(value)} %")
        self.audio_volume_slider.setToolTip(tr("intelligence.audio_volume_value", value=int(value)))

    def _update_video_volume_label(self, value):
        self.video_volume_value.setText(f"{int(value)} %")
        self.video_volume_slider.setToolTip(tr("intelligence.audio_volume_value", value=int(value)))

    def _apply_audio_duration_hint(self, attachment_id):
        """Show a known metadata duration before the PCM decode finishes."""
        if self._audio_sink is not None:
            return
        record = self._media_metadata_by_attachment.get(attachment_id) or {}
        metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
        audio = metadata.get("audio") if isinstance(metadata.get("audio"), dict) else {}
        duration = metadata.get("duration_seconds") or audio.get("duration_seconds")
        try:
            # This is only a display hint, not the decoded PCM duration.  Qt
            # sliders accept signed 32-bit integers even for oversized metadata.
            duration_ms = min(2_147_483_647, max(0, int(float(duration) * 1000)))
        except (TypeError, ValueError, OverflowError):
            duration_ms = 0
        self._audio_duration_hint_ms = duration_ms
        self.audio_position_slider.setRange(0, duration_ms)
        self.audio_position_slider.setValue(0)
        self.audio_position_slider.setEnabled(False)
        self.audio_time_label.setText(
            f"00:00 / {self._format_total_time(duration_ms / 1000)}" if duration_ms
            else "00:00 / 00:00")

    def _set_audio_volume(self, value):
        if self._audio_sink is not None:
            self._audio_sink.setVolume(0.0 if self.audio_mute_button.isChecked() else value / 100.0)

    def _toggle_audio_mute(self, muted):
        self.audio_mute_button.setText(tr("intelligence.audio_unmute") if muted else tr("intelligence.audio_mute"))
        if self._audio_sink is not None:
            self._audio_sink.setVolume(0.0 if muted else self.audio_volume_slider.value() / 100.0)

    def _render_audio_waveform(self, pcm, sample_format, channels):
        if not pcm or channels not in {1, 2}:
            self.audio_waveform.setText(tr("intelligence.audio_waveform_unavailable")); return
        samples = np.frombuffer(pcm, dtype="<i2" if sample_format == "s16" else "<f4")
        samples = samples[:samples.size - samples.size % channels]
        if not samples.size:
            self.audio_waveform.setText(tr("intelligence.audio_waveform_unavailable")); return
        samples = samples.reshape((-1, channels)).astype(np.float32)
        if sample_format == "s16":
            samples /= 32768.0
        samples = np.nan_to_num(samples, nan=0.0, posinf=1.0, neginf=-1.0)
        bins = min(240, samples.shape[0])
        edges = np.linspace(0, samples.shape[0], bins + 1, dtype=int)
        peaks = [float(np.max(np.abs(samples[edges[i]:max(edges[i] + 1, edges[i + 1])])))
            for i in range(bins)]
        pixmap = QPixmap(max(240, bins * 2), 44); pixmap.fill(QColor("#173b2c"))
        painter = QPainter(pixmap); painter.setPen(QPen(QColor("#a9c6aa"), 1))
        center = pixmap.height() // 2
        for index, peak in enumerate(peaks):
            amplitude = max(1, min(center - 2, round(peak * (center - 2))))
            x = round(index * (pixmap.width() - 1) / max(1, bins - 1))
            painter.drawLine(x, center - amplitude, x, center + amplitude)
        painter.end()
        self.audio_waveform.setPixmap(pixmap)
        self.audio_waveform.setToolTip(tr("intelligence.audio_waveform_source"))

    def _update_audio_position(self):
        if self._audio_sink is None:
            return
        position = min(self._audio_duration_ms,
            self._audio_position_base_ms + int(self._audio_sink.processedUSecs() / 1000))
        self._audio_slider_updating = True
        self.audio_position_slider.setValue(position)
        self._audio_slider_updating = False
        self.audio_time_label.setText(f"{self._format_video_time(position / 1000)} / "
            f"{self._format_total_time(self._audio_duration_ms / 1000)}")

    def _audio_pcm_diagnostic(self, decoded):
        pcm = decoded.get("pcm", b"")
        sample_format = decoded.get("sample_format", "s16")
        channels = int(decoded.get("channels") or 0)
        dtype = "<i2" if sample_format == "s16" else "<f4"
        try:
            samples = np.frombuffer(pcm, dtype=dtype).astype(np.float32, copy=False)
            if sample_format == "s16":
                samples = samples / 32768.0
            samples = np.nan_to_num(samples, nan=0.0, posinf=1.0, neginf=-1.0)
            rms = float(np.sqrt(np.mean(np.square(samples)))) if samples.size else 0.0
            peak = float(np.max(np.abs(samples))) if samples.size else 0.0
            frames = samples.size // max(1, channels)
        except (TypeError, ValueError, MemoryError):
            rms = peak = 0.0
            frames = 0
        return tr("intelligence.audio_decode_diagnostic", format=sample_format,
            samples=frames, pcm_bytes=len(pcm), rate=int(decoded.get("sample_rate_hz") or 0),
            channels=channels, duration=f"{float(decoded.get('duration_seconds') or 0):.3f}",
            rms=f"{rms:.5f}", peak=f"{peak:.5f}",
            operation=decoded.get("operation_id") or self._audio_operation_id or "pending")

    def _audio_runtime_diagnostic(self, sink, state_name):
        audio_format = self._audio_format
        buffer = self._audio_buffer
        state = getattr(sink.state(), "name", str(sink.state()))
        error = self._display_code("audio_sink_error", _audio_error_code_str(sink.error()))
        return tr("intelligence.audio_runtime_diagnostic", state=tr(
                f"intelligence.audio_state.{state_name}"),
            qt_state=self._display_code("audio_sink_state", state), error=error,
            buffer_open=bool(buffer and buffer.isOpen()),
            buffer_position=buffer.pos() if buffer else 0,
            processed_us=sink.processedUSecs(), volume=f"{sink.volume():.2f}",
            device=self.audio_output_box.currentText(),
            rate=audio_format.sampleRate() if audio_format else 0,
            channels=audio_format.channelCount() if audio_format else 0,
            operation=self._audio_operation_id or "-")

    def _seek_audio(self):
        if self._audio_sink is None or self._audio_buffer is None or self._audio_format is None:
            return
        sink = self._audio_sink
        was_suspended = _audio_state_is(sink.state(), "SuspendedState")
        position_ms = self.audio_position_slider.value()
        bytes_per_sample = 2 if self._audio_format.sampleFormat() == QAudioFormat.SampleFormat.Int16 else 4
        frame_bytes = bytes_per_sample * self._audio_format.channelCount()
        offset = int(position_ms * self._audio_format.sampleRate() / 1000) * frame_bytes
        offset -= offset % frame_bytes
        self._audio_restarting = True
        try:
            sink.stop()
            self._audio_buffer.seek(min(offset, self._audio_data.size()))
            self._audio_position_base_ms = position_ms
            sink.start(self._audio_buffer)
            seek_error = sink.error()
            if not _audio_is_no_error(seek_error):
                self._audio_terminal_state = "error"
                self.audio_diagnostic_label.setText(tr("intelligence.audio_output_diagnostic_error",
                    error=self._display_code("audio_sink_error", _audio_error_code_str(seek_error))))
                self.stop_audio(preserve_time=True)
                return
            if was_suspended:
                sink.suspend()
        finally:
            self._audio_restarting = False
        self.pause_audio_button.setEnabled(not was_suspended)
        self.resume_audio_button.setEnabled(was_suspended)
        self._update_audio_position()

    def start_video_decode(self):
        row = self.media_table.currentRow(); item = self.media_table.item(row, 0) if row >= 0 else None
        actor = self.actor_edit.text().strip()
        if not item or not actor or item.data(Qt.ItemDataRole.UserRole + 1) != "VIDEO": return
        self.stop_video(discard_audio=True)
        self._video_autoplay_requested = True
        attachment_id = item.data(Qt.ItemDataRole.UserRole)
        context = self._media_operation_context(attachment_id)
        if context is None:
            self._video_autoplay_requested = False
            self.video_status_label.setText(tr("intelligence.select_analysis")); return
        run_id = context.get("intelligence_run_id")
        self._video_run_id, self._video_attachment_id = run_id, attachment_id
        device = self._selected_audio_device()
        audio_format = self._audio_format_for_device(device) if device and not device.isNull() else None
        sample_rate, channels, sample_format = audio_format or (48_000, 2, "s16")
        device_id = bytes(device.id()) if device and not device.isNull() and audio_format else None
        self.video_status_label.setText(tr("intelligence.video_decoding"))
        request_context = {key: value for key, value in context.items() if key != "intelligence_run_id"}
        submission = self.runner.submit("video_decode", lambda: {**self.multimedia_service.decode_video(
            **request_context, actor=actor, sample_rate=sample_rate, channels=channels,
            sample_format=sample_format), "intelligence_run_id": run_id,
            "audio_output_device_id": device_id}, operation_type="video_decode",
            component="IntelligencePage", owner_id=self.operation_owner_id, channel="media_viewer", context=context,
            idempotency_key=":".join(str(value) for value in context.values() if value),
            resource_keys=self._media_resource_keys(context),
            precondition=lambda: self._media_request_still_selected(context, actor))
        if submission.status not in {"STARTED", "ALREADY_RUNNING"}:
            self._video_autoplay_requested = False
            self.video_status_label.setText(tr("intelligence.video_wait_for_task"))

    def _set_video_frames(self, result):
        row = self.media_table.currentRow(); item = self.media_table.item(row, 0) if row >= 0 else None
        if not self._media_result_matches_current_context(result):
            self._video_autoplay_requested = False
            return
        self.stop_video(discard_audio=True)
        frames = []
        for frame in result.get("frames", []):
            payload = frame.get("jpeg", b"")
            if (not payload or len(payload) > 2 * 1024 * 1024
                    or hashlib.sha256(payload).hexdigest() != frame.get("sha256")):
                self._video_autoplay_requested = False
                self.video_status_label.setText(tr("intelligence.video_frame_integrity_error"))
                return
            image = QImage.fromData(payload, "JPEG")
            if image.isNull() or image.width() * image.height() > 20_000_000:
                self._video_autoplay_requested = False
                self.video_status_label.setText(tr("intelligence.video_frame_decode_error"))
                return
            frames.append(frame)
        if not frames:
            self._video_autoplay_requested = False
            self.video_status_label.setText(tr("intelligence.video_no_frames"))
            return
        self._video_frames = frames
        self._video_run_id = result.get("intelligence_run_id")
        self._video_attachment_id = result["attachment_id"]
        self._video_source_sha256 = result["media_sha256"]
        record = self._media_metadata_by_attachment.get(result["attachment_id"])
        if record is not None:
            record["decoding_status"] = "DECODED"
            if self._selected_media_attachment_id == result["attachment_id"]:
                self._show_media_properties(result["attachment_id"])
        duration_ms = max(1, int(result.get("playback_duration_seconds", result["duration_seconds"]) * 1000))
        self.video_slider.setRange(0, duration_ms); self.video_slider.setEnabled(True)
        self.video_play_button.setEnabled(True); self.video_stop_button.setEnabled(True)
        self.video_pause_button.setEnabled(False); self.video_export_button.setEnabled(bool(self._video_run_id))
        self.video_previous_frame_button.setEnabled(True); self.video_next_frame_button.setEnabled(True)
        self._video_timer.setInterval(16)
        self._video_audio_data = QByteArray(result.get("audio_pcm", b""))
        self._video_audio_duration_ms = int(result.get("audio_duration_seconds", 0) * 1000)
        self._video_audio_device_id = result.get("audio_output_device_id")
        self._prepare_video_audio(result)
        self.video_frame_gallery.blockSignals(True); self.video_frame_gallery.clear()
        frames = self._video_frames
        gallery_count = min(256, len(frames))
        gallery_indices = sorted({round(index * (len(frames) - 1) / max(1, gallery_count - 1))
                                  for index in range(gallery_count)})
        for frame_index in gallery_indices:
            pixmap = QPixmap(); pixmap.loadFromData(frames[frame_index]["jpeg"], "JPEG")
            label = self._format_video_time(frames[frame_index]["timestamp_seconds"])
            entry = QListWidgetItem(QIcon(pixmap.scaled(self.video_frame_gallery.iconSize(),
                Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)), label)
            entry.setData(Qt.ItemDataRole.UserRole, frame_index)
            self.video_frame_gallery.addItem(entry)
        self.video_frame_gallery.setCurrentRow(0); self.video_frame_gallery.blockSignals(False)
        state = "intelligence.video_audio_ready" if self._video_audio_sink else (
            "intelligence.video_audio_unsynced" if result.get("audio_pcm") and not result.get("audio_playback_synchronized") else
            "intelligence.video_audio_output_unavailable" if result.get("audio_pcm") else
            "intelligence.video_audio_absent" if not result.get("audio_stream_present") else "intelligence.video_audio_decode_unavailable")
        self.video_status_label.setText(tr("intelligence.video_full_playback", frames=len(frames),
            limit=tr("intelligence.video_truncated") if result.get("truncated") else "") + " " + tr(state))
        self._video_position_ms = 0; self._video_frame_index = 0
        self._display_video_frame(0)
        if self._video_autoplay_requested:
            self._video_autoplay_requested = False
            self.play_video()

    def _display_video_frame(self, index):
        if not self._video_frames: return
        index = max(0, min(index, len(self._video_frames) - 1)); self._video_frame_index = index
        frame = self._video_frames[index]
        pixmap = QPixmap(); pixmap.loadFromData(frame["jpeg"], "JPEG")
        self._video_current_pixmap = pixmap
        self._render_video_pixmap()
        self.video_time_label.setText(f"{self._format_video_time(frame['timestamp_seconds'])} / "
            f"{self._format_video_time(self.video_slider.maximum() / 1000)}")

    def _render_video_pixmap(self):
        if self._video_current_pixmap.isNull():
            return
        self.video_item.setPixmap(self._video_current_pixmap)
        self.video_item.setPos(0, 0)
        bounds = self.video_item.boundingRect()
        self.video_scene.setSceneRect(QRectF(0, 0, bounds.width(), bounds.height()))
        viewport = self.video_view.viewport().size()
        pixmap_size = self._video_current_pixmap.size()
        if (viewport.width() <= 1 or viewport.height() <= 1
                or (viewport == self._video_fit_viewport
                    and pixmap_size == self._video_fit_pixmap_size)):
            return
        self.video_view.resetTransform()
        self.video_view.fitInView(self.video_item, Qt.AspectRatioMode.KeepAspectRatio)
        self._video_fit_viewport = viewport
        self._video_fit_pixmap_size = pixmap_size

    def _clear_video_image(self):
        self.video_item.setPixmap(QPixmap())
        self.video_scene.setSceneRect(QRectF(0, 0, 1, 1))
        self.video_view.resetTransform()
        self._video_fit_viewport = QSize()
        self._video_fit_pixmap_size = QSize()

    def _prepare_video_audio(self, result):
        pcm = result.get("audio_pcm", b"")
        if not pcm or not result.get("audio_playback_synchronized"):
            return
        device = self._selected_audio_device()
        if (device is None or device.isNull() or self._video_audio_device_id is None
                or bytes(device.id()) != self._video_audio_device_id):
            return
        audio_format = QAudioFormat()
        audio_format.setSampleRate(result["audio_sample_rate_hz"])
        audio_format.setChannelCount(result["audio_channels"])
        audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16 if result["audio_sample_format"] == "s16"
                                     else QAudioFormat.SampleFormat.Float)
        if not device.isFormatSupported(audio_format):
            return
        buffer = QBuffer(self); buffer.setData(self._video_audio_data)
        if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
            return
        sink = QAudioSink(device, audio_format, self)
        muted = hasattr(self, "video_mute_button") and self.video_mute_button.isChecked()
        sink.setVolume(0.0 if muted else self.video_volume_slider.value() / 100.0)
        self._video_audio_buffer, self._video_audio_format = buffer, audio_format
        self._video_audio_sink = sink
        sink.stateChanged.connect(self._video_audio_state_changed)

    def _video_audio_state_changed(self, state):
        if (_audio_state_is(state, "StoppedState") and self._video_audio_sink is not None
                and not _audio_is_no_error(self._video_audio_sink.error()) and self._video_timer.isActive()):
            self.video_status_label.setText(tr("intelligence.video_audio_playback_error"))

    def _set_video_volume(self, value):
        if self._video_audio_sink is not None:
            muted = hasattr(self, "video_mute_button") and self.video_mute_button.isChecked()
            self._video_audio_sink.setVolume(0.0 if muted else value / 100.0)

    def _toggle_video_mute(self, muted):
        self.video_mute_button.setText(tr("intelligence.audio_unmute") if muted else tr("intelligence.audio_mute"))
        if self._video_audio_sink is not None:
            self._video_audio_sink.setVolume(0.0 if muted else self.video_volume_slider.value() / 100.0)

    def _start_video_audio(self, position_ms=0):
        sink, buffer, audio_format = self._video_audio_sink, self._video_audio_buffer, self._video_audio_format
        if sink is None or buffer is None or audio_format is None or position_ms >= self._video_audio_duration_ms:
            return False
        bytes_per_sample = 2 if audio_format.sampleFormat() == QAudioFormat.SampleFormat.Int16 else 4
        frame_bytes = bytes_per_sample * audio_format.channelCount()
        offset = int(position_ms * audio_format.sampleRate() / 1000) * frame_bytes
        offset -= offset % frame_bytes
        sink.stop(); buffer.seek(min(offset, self._video_audio_data.size()))
        self._video_clock_base_ms = position_ms
        sink.start(buffer)
        self._video_audio_processed_base_us = sink.processedUSecs()
        return _audio_is_no_error(sink.error())

    @staticmethod
    def _format_video_time(seconds):
        seconds = max(0, int(seconds)); return f"{seconds // 60:02d}:{seconds % 60:02d}"

    @staticmethod
    def _format_total_time(seconds):
        seconds = max(0.0, float(seconds))
        whole = max(1, math.ceil(seconds)) if seconds > 0 else 0
        return f"{whole // 60:02d}:{whole % 60:02d}"

    def play_video(self):
        if not self._video_frames: self.start_video_decode(); return
        if self._video_position_ms >= self.video_slider.maximum(): self._seek_video(0)
        self.video_play_button.setEnabled(False); self.video_pause_button.setEnabled(True)
        if self._video_audio_sink is not None:
            if _audio_state_is(self._video_audio_sink.state(), "SuspendedState"):
                self._video_clock_base_ms = self._video_position_ms
                self._video_audio_processed_base_us = self._video_audio_sink.processedUSecs()
                self._video_audio_sink.resume()
            elif not _audio_state_is(self._video_audio_sink.state(), "ActiveState"):
                if not self._start_video_audio(self._video_position_ms):
                    self.video_status_label.setText(tr("intelligence.video_audio_playback_error"))
        self._video_clock_base_ms = self._video_position_ms
        self._video_clock.restart()
        self._video_timer.start()

    def pause_video(self):
        self._video_timer.stop()
        if self._video_audio_sink is not None and _audio_state_is(self._video_audio_sink.state(), "ActiveState"):
            self._video_position_ms = min(self.video_slider.maximum(), self._video_audio_position_ms())
            self._video_audio_sink.suspend()
        self.video_play_button.setEnabled(bool(self._video_frames)); self.video_pause_button.setEnabled(False)

    def stop_video(self, *, discard_audio=False):
        self._video_timer.stop()
        self._video_position_ms = 0
        if self.video_slider:
            self.video_slider.setValue(0)
        self._video_clock_base_ms = 0
        if self._video_audio_sink is not None:
            self._video_audio_sink.stop()
            if self._video_audio_buffer is not None:
                self._video_audio_buffer.seek(0)
        if discard_audio:
            self._clear_video_audio()
        self.video_play_button.setEnabled(bool(self._video_frames)); self.video_pause_button.setEnabled(False)
        if self._video_frames: self._display_video_frame(0)

    def _clear_video_audio(self):
        sink, buffer = self._video_audio_sink, self._video_audio_buffer
        self._video_audio_sink = self._video_audio_buffer = self._video_audio_data = None
        self._video_audio_format = None; self._video_audio_device_id = None; self._video_audio_duration_ms = 0
        self._video_audio_processed_base_us = 0
        if sink:
            sink.stop(); sink.deleteLater()
        if buffer:
            buffer.close(); buffer.deleteLater()

    def _video_tick(self):
        if (self._video_audio_sink is not None and _audio_state_is(self._video_audio_sink.state(), "ActiveState")
                and self._video_audio_sink.processedUSecs() / 1000 < self._video_audio_duration_ms):
            self._video_position_ms = self._video_audio_position_ms()
        else:
            self._video_position_ms = self._video_clock_base_ms + self._video_clock.elapsed()
        self._video_position_ms = min(self.video_slider.maximum(), self._video_position_ms)
        target = self._video_position_ms / 1000
        index = self._video_frame_index
        while index + 1 < len(self._video_frames) and self._video_frames[index + 1]["timestamp_seconds"] <= target:
            index += 1
        self._display_video_frame(index); self.video_slider.setValue(self._video_position_ms)
        if self._video_position_ms >= self.video_slider.maximum(): self.pause_video()

    def _seek_video(self, value):
        self._video_position_ms = max(0, min(int(value), self.video_slider.maximum()))
        self._video_clock_base_ms = self._video_position_ms
        self._video_clock.restart()
        if self._video_audio_sink is not None:
            if self._video_audio_position_ms() < self._video_audio_duration_ms:
                paused = self._video_timer.isActive() is False
                self._start_video_audio(self._video_position_ms)
                if paused and _audio_state_is(self._video_audio_sink.state(), "ActiveState"):
                    self._video_audio_sink.suspend()
            else:
                self._video_audio_sink.stop()
        index = 0
        for candidate, frame in enumerate(self._video_frames):
            if frame["timestamp_seconds"] * 1000 <= value: index = candidate
            else: break
        self._display_video_frame(index)
        self.video_slider.setValue(self._video_position_ms)

    def _video_audio_position_ms(self):
        if self._video_audio_sink is None:
            return 0
        processed = max(0, self._video_audio_sink.processedUSecs() - self._video_audio_processed_base_us)
        return self._video_clock_base_ms + int(processed / 1000)

    def _video_gallery_selected(self, row):
        if row < 0:
            return
        item = self.video_frame_gallery.item(row)
        if item is not None:
            self._step_video_to_index(item.data(Qt.ItemDataRole.UserRole))

    def _step_video_frame(self, offset):
        if self._video_frames:
            self._step_video_to_index(self._video_frame_index + offset)

    def _step_video_to_index(self, index):
        if not self._video_frames:
            return
        self.pause_video()
        index = max(0, min(int(index), len(self._video_frames) - 1))
        self._display_video_frame(index)
        self._video_position_ms = int(self._video_frames[index]["timestamp_seconds"] * 1000)
        self._seek_video(min(self._video_position_ms, self.video_slider.maximum()))

    def export_video_frame(self):
        if not self._video_frames or self._video_attachment_id is None: return
        actor = self.actor_edit.text().strip()
        if not actor: return
        if not self._video_run_id:
            self.video_status_label.setText(tr("intelligence.video_export_requires_run")); return
        target, _ = QFileDialog.getSaveFileName(self, tr("intelligence.video_export_frame"),
            f"elowen_frame_{self._video_frame_index + 1:04d}.png", "PNG (*.png)")
        if not target: return
        target_path = Path(target).expanduser().resolve()
        protected = [self.evidence.storage_dir.resolve(), self.work_copies.storage_dir.resolve()]
        if any(target_path == root or root in target_path.parents for root in protected):
            QMessageBox.warning(self, tr("common.error"), tr("intelligence.video_export_protected")); return
        pixmap = QPixmap(); pixmap.loadFromData(self._video_frames[self._video_frame_index]["jpeg"], "JPEG")
        output = QByteArray(); buffer = QBuffer(output); buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not pixmap.save(buffer, "PNG"):
            QMessageBox.warning(self, tr("common.error"), tr("intelligence.video_export_failed")); return
        payload = bytes(output); buffer.close()
        try:
            with target_path.open("xb") as stream:
                stream.write(payload)
        except FileExistsError:
            QMessageBox.warning(self, tr("common.error"), tr("intelligence.video_export_exists")); return
        try:
            self.engine.record_video_frame_export(self._video_run_id, self._video_attachment_id, actor=actor,
                source_sha256=self._video_source_sha256, frame_sha256=hashlib.sha256(payload).hexdigest(),
                timestamp_seconds=self._video_frames[self._video_frame_index]["timestamp_seconds"])
        except Exception:
            try:
                if target_path.is_file() and hashlib.sha256(target_path.read_bytes()).hexdigest() == hashlib.sha256(payload).hexdigest():
                    target_path.unlink()
            except OSError:
                pass
            QMessageBox.warning(self, tr("common.error"), tr("intelligence.video_export_failed"))

    def closeEvent(self, event):
        self.stop_audio(); self.stop_video()
        super().closeEvent(event)

    def _audio_state_changed(self, state, source=None, generation=None):
        sink = source if source is not None else self._audio_sink
        if (sink is None or sink is not self._audio_sink
                or (generation is not None and generation != self._audio_generation)):
            return
        error = sink.error()
        if not _audio_is_no_error(error):
            self._audio_timer.stop()
            self.audio_diagnostic_label.setText(tr("intelligence.audio_output_diagnostic_error",
                error=self._display_code("audio_sink_error", _audio_error_code_str(error))))
            self._audio_terminal_state = "error"
            self.stop_audio(preserve_time=True)
            return
        if self._audio_restarting and _audio_state_is(state, "StoppedState"):
            return
        if _audio_state_is(state, "ActiveState"):
            self.audio_diagnostic_label.setText(self._audio_runtime_diagnostic(sink, "active"))
        elif _audio_state_is(state, "SuspendedState"):
            self.audio_diagnostic_label.setText(self._audio_runtime_diagnostic(sink, "suspended"))
        elif _audio_state_is(state, "IdleState"):
            # Idle with NoError is not itself a failure or proof of completion.
            # Complete only after Qt has consumed essentially the full PCM stream.
            processed_ms = self._audio_position_base_ms + int(sink.processedUSecs() / 1000)
            at_end = self._audio_buffer is not None and self._audio_buffer.atEnd()
            complete = (self._audio_duration_ms > 0
                and (processed_ms >= self._audio_duration_ms - 30
                     or (at_end and processed_ms >= max(0, self._audio_duration_ms - 120))))
            runtime_diagnostic = self._audio_runtime_diagnostic(
                sink, "idle-complete" if complete else "idle-without-error")
            self.audio_diagnostic_label.setToolTip(runtime_diagnostic)
            self.audio_diagnostic_label.setText(runtime_diagnostic)
            if not complete:
                return
            self._audio_timer.stop()
            self._audio_position_base_ms = self._audio_duration_ms
            self.audio_position_slider.setValue(self._audio_duration_ms)
            self.audio_time_label.setText(f"{self._format_total_time(self._audio_duration_ms / 1000)} / "
                f"{self._format_total_time(self._audio_duration_ms / 1000)}")
            self._audio_terminal_state = "finished"
            self.audio_diagnostic_label.setText(tr("intelligence.audio_test_output_finished"
                if self._audio_test_mode else "intelligence.audio_finished"))
            self.stop_audio(preserve_time=True)
        elif _audio_state_is(state, "StoppedState"):
            # Explicit stop detaches the sink before stop() is called. A still-current
            # stopped sink is unexpected, but NoError must never be called an error.
            self.audio_diagnostic_label.setText(self._audio_runtime_diagnostic(sink, "stopped"))
            self._audio_timer.stop()
            self.stop_audio(preserve_time=True)

    def stop_audio(self, *, preserve_time=False):
        sink, buffer = self._audio_sink, self._audio_buffer
        duration_ms = self._audio_duration_ms
        current_ms = min(duration_ms, self._audio_position_base_ms + (
            int(sink.processedUSecs() / 1000) if sink is not None else 0))
        self._audio_generation += 1
        self._audio_sink = self._audio_buffer = self._audio_data = None
        self._audio_format = None; self._audio_device_id = None
        self._audio_test_mode = False
        self._audio_operation_id = None
        self._audio_position_base_ms = 0; self._audio_timer.stop()
        if not preserve_time:
            self._audio_duration_ms = 0
            self._audio_duration_hint_ms = 0
            self.audio_position_slider.setRange(0, 0); self.audio_position_slider.setValue(0)
            self.audio_time_label.setText("00:00 / 00:00")
        else:
            self._audio_duration_ms = duration_ms
            self.audio_position_slider.setRange(0, duration_ms)
            if self._audio_terminal_state == "finished":
                current_ms = duration_ms
            self.audio_position_slider.setValue(current_ms)
            self.audio_time_label.setText(
                f"{self._format_total_time(current_ms / 1000) if current_ms >= duration_ms else self._format_video_time(current_ms / 1000)} / "
                f"{self._format_total_time(duration_ms / 1000)}")
        if sink:
            sink.stop(); sink.deleteLater()
        if buffer:
            buffer.close(); buffer.deleteLater()
        self.stop_audio_button.setEnabled(False); self.pause_audio_button.setEnabled(False)
        self.resume_audio_button.setEnabled(False); self.audio_position_slider.setEnabled(False)
        self.audio_mute_button.setEnabled(False)

    def test_audio_output(self):
        """Play a short synthetic tone through the currently selected local output."""
        if self._video_timer.isActive():
            self.audio_diagnostic_label.setText(tr("intelligence.audio_test_pause_video"))
            return
        device = self._selected_audio_device()
        selected_format = self._audio_format_for_device(device) if device and not device.isNull() else None
        if selected_format is None:
            self.audio_diagnostic_label.setText(tr("intelligence.audio_output_unsupported"))
            return
        sample_rate, channels, sample_format = selected_format
        sample_count = int(sample_rate * 0.8)
        positions = np.arange(sample_count, dtype=np.float32) / sample_rate
        ramp = max(1, int(sample_rate * 0.025))
        envelope = np.minimum(1.0, np.minimum(np.arange(sample_count) / ramp,
            np.arange(sample_count)[::-1] / ramp))
        mono = (0.12 * np.sin(2.0 * np.pi * 440.0 * positions) * envelope).astype(np.float32)
        if channels == 2:
            samples = np.repeat(mono[:, None], 2, axis=1)
        else:
            samples = mono[:, None]
        if sample_format == "s16":
            pcm = np.clip(samples * 32767.0, -32768, 32767).astype("<i2").tobytes()
        else:
            pcm = samples.astype("<f4", copy=False).tobytes()
        self.stop_audio()
        self._audio_test_mode = True
        self._start_audio_playback({"sample_rate_hz": sample_rate, "channels": channels,
            "sample_format": sample_format, "duration_seconds": sample_count / sample_rate,
            "pcm": pcm, "output_device_id": bytes(device.id()), "synthetic_test": True})
        if self._audio_sink is not None:
            self.audio_diagnostic_label.setText(tr("intelligence.audio_test_output_started",
                device=device.description(), state=self._display_code("audio_sink_state",
                    getattr(self._audio_sink.state(), "name", str(self._audio_sink.state())))))

    def _current_intelligence_run(self):
        run_id=self.intelligence_run_box.currentData()
        context=self._current_context()
        if not run_id or not context:
            return None
        run=next((item for item in self.engine.list_runs(context["case_id"]) if item["id"]==run_id),None)
        return run_id if self._run_matches_context(run,context) else None

    def open_media_from_analysis(self, case_id, analysis_id, attachment_ids, intelligence_run_id=None):
        with closing(get_connection(self.db_path)) as connection:
            analysis=connection.execute("SELECT case_id FROM analysis_runs WHERE id=? AND status='COMPLETED'",
                (analysis_id,)).fetchone()
        if not analysis or analysis["case_id"] != case_id or not attachment_ids:
            return False
        context = {"case_id": case_id, "analysis_id": analysis_id}
        if intelligence_run_id:
            context["intelligence_run_id"] = intelligence_run_id
        if not self.apply_context(context):
            return False
        self.tabs.setCurrentIndex(3)
        self._pending_media_attachment_ids = list(dict.fromkeys(attachment_ids))
        self._pending_media_run_id = intelligence_run_id or self.intelligence_run_box.currentData()
        self._select_pending_media()
        return True

    def _select_pending_media(self):
        if not self._pending_media_attachment_ids:
            return None
        self._last_media_navigation_resolution = None
        run_id = self._pending_media_run_id or self._current_intelligence_run()
        if run_id is None or run_id != self._current_intelligence_run():
            context = self._current_context()
            rows = {}
            for row in range(self.media_table.rowCount()):
                item = self.media_table.item(row, 0)
                if item and item.data(Qt.ItemDataRole.UserRole) in self._pending_media_attachment_ids:
                    rows[item.data(Qt.ItemDataRole.UserRole)] = row
            candidates = [(attachment_id, rows[attachment_id]) for attachment_id in
                self._pending_media_attachment_ids if attachment_id in rows]
            if not context or not candidates:
                self.status_label.setText(tr("intelligence.media_not_in_selected_run"))
                self._last_media_navigation_resolution = MediaNavigationResolution(None, "INVALID_CONTEXT")
                return self._last_media_navigation_resolution
            if len(candidates) > 1:
                choices = [f"{self.media_table.item(row, 0).text()} · {attachment_id}"
                    for attachment_id, row in candidates]
                label, accepted = QInputDialog.getItem(self, tr("intelligence.media_associations"),
                    tr("intelligence.media_choose_association"), choices, 0, False)
                if not accepted:
                    self._last_media_navigation_resolution = MediaNavigationResolution(None, "CANCELED")
                    return self._last_media_navigation_resolution
                chosen_id = candidates[choices.index(label)][0]
            else:
                chosen_id = candidates[0][0]
            chosen_row = rows[chosen_id]
            self.media_table.setCurrentCell(chosen_row, 0)
            self.media_table.selectRow(chosen_row)
            self._media_selection_changed()
            self._pending_media_attachment_ids = []
            self._pending_media_run_id = None
            item = self.media_table.item(chosen_row, 0)
            media_type = item.data(Qt.ItemDataRole.UserRole + 1)
            if media_type == "IMAGE":
                submission = self.preview_selected_image(item.data(Qt.ItemDataRole.UserRole))
                if submission.status not in {"STARTED", "ALREADY_RUNNING", "QUEUED"}:
                    self._last_media_navigation_resolution = MediaNavigationResolution(None,
                        submission.status.value)
            elif media_type == "VIDEO":
                self.video_status_label.setText(tr("intelligence.video_ready"))
                self._last_media_navigation_resolution = MediaNavigationResolution(None, "VIEWER_READY")
            elif media_type == "AUDIO":
                self.audio_diagnostic_label.setText(tr("intelligence.audio_ready_press_play"))
                self._last_media_navigation_resolution = MediaNavigationResolution(None, "VIEWER_READY")
            else:
                self._last_media_navigation_resolution = MediaNavigationResolution(None, "UNSUPPORTED_MEDIA_TYPE")
            return self._last_media_navigation_resolution
        rows = {}
        for row in range(self.media_table.rowCount()):
            item = self.media_table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) in self._pending_media_attachment_ids:
                rows[item.data(Qt.ItemDataRole.UserRole)] = row
        resolved = {}
        for attachment_id, row in rows.items():
            resolution = self.media_navigation.resolve(case_id=self.case_box.currentData(),
                analysis_id=self.analysis_box.currentData(), intelligence_run_id=run_id,
                attachment_id=attachment_id)
            if resolution.target is not None:
                resolved[attachment_id] = (row, resolution)
        candidates = [(attachment_id, resolved[attachment_id][0])
                      for attachment_id in self._pending_media_attachment_ids if attachment_id in resolved]
        if not candidates:
            self.status_label.setText(tr("intelligence.media_not_in_selected_run"))
            self._pending_media_attachment_ids = []
            self._pending_media_run_id = None
            self._last_media_navigation_resolution = MediaNavigationResolution(None, "NOT_IN_SELECTED_RUN")
            return self._last_media_navigation_resolution
        _, chosen_row = candidates[0]
        if len(candidates) > 1:
            choices = []
            for attachment_id, row in candidates:
                record = self._media_metadata_by_attachment.get(attachment_id, {})
                digest = (record.get("sha256") or "")[:12]
                suffix = digest or ""
                choices.append((f"{self.media_table.item(row, 0).text()} · {suffix} · {attachment_id}",
                                attachment_id, row))
            label, accepted = QInputDialog.getItem(self, tr("intelligence.media_associations"),
                tr("intelligence.media_choose_association"), [choice[0] for choice in choices], 0, False)
            if not accepted:
                self._last_media_navigation_resolution = MediaNavigationResolution(None, "CANCELED")
                return self._last_media_navigation_resolution
            _, chosen_row = next((attachment_id, row) for choice_label, attachment_id, row in choices
                if choice_label == label)
        self.media_table.setCurrentCell(chosen_row, 0)
        self.media_table.selectRow(chosen_row)
        self.media_table.scrollToItem(self.media_table.item(chosen_row, 0))
        # Refresh presentation state synchronously: a selection may already have
        # been current, in which case Qt emits no itemSelectionChanged signal.
        # Navigation itself still uses the stable attachment ID, never a row ID.
        self._media_selection_changed()
        self._pending_media_attachment_ids = []
        self._pending_media_run_id = None
        item = self.media_table.item(chosen_row, 0)
        target = resolved[item.data(Qt.ItemDataRole.UserRole)][1].target
        if target is None or not target.ready:
            self.status_label.setText(tr("intelligence.media_unavailable"))
            self._last_media_navigation_resolution = resolved[item.data(Qt.ItemDataRole.UserRole)][1]
            return self._last_media_navigation_resolution
        if self._current_intelligence_run() != run_id:
            self.status_label.setText(tr("intelligence.media_run_required"))
            self._last_media_navigation_resolution = MediaNavigationResolution(None, "CONTEXT_MISMATCH")
            return self._last_media_navigation_resolution
        if not self.actor_edit.text().strip():
            self.status_label.setText(tr("intelligence.actor_required"))
            self._last_media_navigation_resolution = MediaNavigationResolution(target, "OPERATOR_REQUIRED")
            return self._last_media_navigation_resolution
        if item.data(Qt.ItemDataRole.UserRole + 1) != target.media_type:
            self.status_label.setText(tr("intelligence.media_not_in_selected_run"))
            self._last_media_navigation_resolution = MediaNavigationResolution(None, "ROW_CONTEXT_MISMATCH")
            return self._last_media_navigation_resolution
        if target.media_type == "IMAGE":
            # This is an explicit ID-based request; the worker rechecks the
            # verified copy and source hash before and after reading image bytes.
            started = self.preview_selected_image(target.attachment_id, target.intelligence_run_id)
            if started is None:
                self._last_media_navigation_resolution = MediaNavigationResolution(target, "PREVIEW_FAILED")
            elif started.status == "STARTED":
                self._last_media_navigation_resolution = MediaNavigationResolution(target, "PREVIEW_STARTED")
            elif started.status == "ALREADY_RUNNING":
                self._last_media_navigation_resolution = MediaNavigationResolution(target, "PREVIEW_ALREADY_RUNNING")
            elif started.status == "QUEUED":
                self._last_media_navigation_resolution = MediaNavigationResolution(target, "PREVIEW_QUEUED")
            else:
                self._last_media_navigation_resolution = MediaNavigationResolution(target, "PREVIEW_FAILED")
        elif target.media_type == "VIDEO":
            # Selecting a video opens its viewer but never starts playback.
            self.video_status_label.setText(tr("intelligence.video_ready"))
            self._last_media_navigation_resolution = MediaNavigationResolution(target, "VIEWER_READY")
        elif target.media_type == "AUDIO":
            self.audio_diagnostic_label.setText(tr("intelligence.audio_ready_press_play"))
            self._last_media_navigation_resolution = MediaNavigationResolution(target, "VIEWER_READY")
        else:
            self._last_media_navigation_resolution = MediaNavigationResolution(target, "UNSUPPORTED_MEDIA_TYPE")
        return self._last_media_navigation_resolution

    def _render_network(self, network):
        while self.network_plot_layout.count():
            item = self.network_plot_layout.takeAt(0)
            widget = item.widget()
            if widget: widget.deleteLater()
        try:
            import networkx as nx
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure
            graph = nx.Graph()
            for node in network["nodes"]: graph.add_node(node["id"], kind=node["kind"])
            for edge in network["edges"]: graph.add_edge(edge["participant_id"], edge["conversation_id"], weight=edge["message_count"])
            if not graph:
                self.network_plot_layout.addWidget(QLabel(tr("intelligence.network_empty"))); return
            bounded = graph
            warning = None
            if graph.number_of_nodes() > 200:
                important = sorted(graph.degree, key=lambda pair: (-pair[1], pair[0]))[:200]
                keep = {node for node, _ in important}; bounded = graph.subgraph(keep).copy()
                warning = tr("intelligence.network_visual_limit", count=graph.number_of_nodes())
            palette = THEMES.get(getattr(self, "theme", "light"), THEMES["light"])
            background, card, foreground = palette["BG"], palette["CARD"], palette["TEXT"]
            figure = Figure(figsize=(9, 5), facecolor=background)
            axis = figure.add_subplot(111); axis.set_axis_off(); axis.set_facecolor(card)
            positions = nx.bipartite_layout(bounded, [node for node, attrs in bounded.nodes(data=True) if attrs["kind"] == "participant"])
            participant_nodes = [node for node, attrs in bounded.nodes(data=True) if attrs["kind"] == "participant"]
            conversation_nodes = [node for node, attrs in bounded.nodes(data=True) if attrs["kind"] == "conversation"]
            nx.draw_networkx_edges(bounded, positions, ax=axis, alpha=.32, width=.8)
            nx.draw_networkx_nodes(bounded, positions, nodelist=participant_nodes, node_color=palette["PRIMARY"], edgecolors=card, linewidths=1.1, node_size=180, ax=axis, label=tr("intelligence.participant_nodes"))
            nx.draw_networkx_nodes(bounded, positions, nodelist=conversation_nodes, node_color=palette["ACCENT"], edgecolors=card, linewidths=1.1, node_size=225, node_shape="s", ax=axis, label=tr("intelligence.conversation_nodes"))
            labels = {node: f"P{index+1}" for index, node in enumerate(participant_nodes)}
            labels.update({node: f"C{index+1}" for index, node in enumerate(conversation_nodes)})
            nx.draw_networkx_labels(bounded, positions, labels=labels, font_size=8, font_color=foreground,
                bbox={"boxstyle":"round,pad=0.16","facecolor":card,"edgecolor":palette["BORDER"],"alpha":0.88}, ax=axis)
            legend = axis.legend(loc="best", facecolor=card, edgecolor=palette["BORDER"],
                labelcolor=foreground, framealpha=.96, borderpad=.7)
            for text in legend.get_texts(): text.set_color(foreground)
            figure.tight_layout()
            self.network_plot_layout.addWidget(FigureCanvasQTAgg(figure))
            if warning: self.network_plot_layout.addWidget(QLabel(warning))
        except Exception:
            self.network_plot_layout.addWidget(QLabel(tr("intelligence.network_plot_unavailable")))

    def _render_heatmap(self, values):
        while self.heatmap_layout.count():
            item = self.heatmap_layout.takeAt(0)
            widget = item.widget()
            if widget: widget.deleteLater()
        try:
            import numpy as np
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure
            days = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
            matrix = np.zeros((len(days), 24), dtype=int)
            for key, count in values.items():
                day, hour = key.split("|", 1); matrix[days.index(day), int(hour)] = count
            palette = THEMES.get(getattr(self, "theme", "light"), THEMES["light"])
            background, card, foreground = palette["BG"], palette["CARD"], palette["TEXT"]
            figure = Figure(figsize=(9, 3.4), facecolor=background); axis = figure.add_subplot(111)
            axis.set_facecolor(card)
            heatmap = axis.imshow(matrix, aspect="auto", interpolation="nearest", cmap="YlGn")
            colorbar = figure.colorbar(heatmap, ax=axis, fraction=.025, pad=.025)
            colorbar.ax.tick_params(colors=foreground, labelsize=8)
            colorbar.outline.set_edgecolor(palette["BORDER"])
            axis.set_xticks(range(24)); axis.set_xlabel(tr("intelligence.local_hour"), color=foreground)
            axis.set_yticks(range(7)); axis.set_yticklabels([tr(f"intelligence.weekday.{day}") for day in days], color=foreground)
            axis.tick_params(colors=foreground); axis.set_title(tr("intelligence.heatmap_title"), color=foreground, fontweight="bold", pad=10)
            axis.set_xticks([hour - .5 for hour in range(1, 24)], minor=True)
            axis.set_yticks([day - .5 for day in range(1, 7)], minor=True)
            axis.grid(which="minor", color=card, linewidth=.8)
            axis.tick_params(which="minor", bottom=False, left=False)
            for spine in axis.spines.values(): spine.set_color(palette["BORDER"])
            figure.tight_layout(pad=1.8)
            self.heatmap_layout.addWidget(FigureCanvasQTAgg(figure))
        except Exception:
            self.heatmap_layout.addWidget(QLabel(tr("intelligence.network_plot_unavailable")))

    def _refresh_vcards(self):
        selected = self.vcard_evidence.currentData()
        self.vcard_evidence.blockSignals(True); self.vcard_evidence.clear()
        self.vcard_evidence.addItem(tr("intelligence.select_vcard"), None)
        case_id = self.case_box.currentData()
        if case_id is not None:
            for item in self.evidence.list_evidences(case_id):
                if item["filename"].casefold().endswith(".vcf"):
                    self.vcard_evidence.addItem(item["filename"], item["id"])
        index = self.vcard_evidence.findData(selected)
        self.vcard_evidence.setCurrentIndex(index if index >= 0 else 0)
        self.vcard_evidence.blockSignals(False); self._vcard_evidence_changed()

    def _vcard_evidence_changed(self, *_):
        self._refresh_vcard_copies(self.vcard_evidence.currentData())
        selected = self.vcard_copy.currentData() is not None
        self.vcard_import_button.setEnabled(selected and not self.runner.active_tasks)
        self.vcard_copy_button.setEnabled(self.vcard_evidence.currentData() is not None and not self.runner.active_tasks)

    def _refresh_vcard_copies(self, evidence_id):
        self.vcard_copy.blockSignals(True); self.vcard_copy.clear()
        self.vcard_copy.addItem(tr("intelligence.select_vcard_copy"), None)
        if evidence_id:
            for copy in self.work_copies.list_work_copies(evidence_id):
                self.vcard_copy.addItem(f"{copy['created_at']} · {copy['id'][:8]}", copy["id"])
        self.vcard_copy.blockSignals(False)

    def create_vcard_copy(self):
        evidence_id = self.vcard_evidence.currentData(); actor = self.actor_edit.text().strip()
        if not evidence_id or not actor: return
        def operation():
            record = self.work_copies.create_work_copy(evidence_id, actor, "VCF_CONTACT_IMPORT")
            return {"evidence_id": evidence_id, "work_copy": record}
        self.runner.start("vcard_copy", operation, component="IntelligencePage", owner_id=self.operation_owner_id,
            context={"case_id":self.case_box.currentData(),"evidence_id":evidence_id})

    def import_vcard(self):
        evidence_id, work_copy_id = self.vcard_evidence.currentData(), self.vcard_copy.currentData()
        actor = self.actor_edit.text().strip()
        if not evidence_id or not work_copy_id or not actor: return
        self.runner.start("vcard_import", lambda: self.engine.import_vcard(evidence_id, work_copy_id, actor=actor),
            component="IntelligencePage", owner_id=self.operation_owner_id,
            context={"case_id":self.case_box.currentData(),"evidence_id":evidence_id,"work_copy_id":work_copy_id})

    def _refresh_contacts(self):
        self.contacts_table.setRowCount(0); self.contact_correlation_table.setRowCount(0); case_id = self.case_box.currentData()
        if case_id is None: return
        with closing(get_connection(self.db_path)) as connection:
            contacts = connection.execute("""SELECT c.*,i.evidence_id,i.source_sha256 FROM vcard_contacts c
                JOIN vcard_imports i ON i.id=c.import_id WHERE i.case_id=? ORDER BY c.card_index""", (case_id,)).fetchall()
        for contact in contacts:
            values = (contact["name_declared"] or "", ", ".join(json.loads(contact["phones_json"])),
                ", ".join(json.loads(contact["emails_json"])), ", ".join(item["kind"] for item in json.loads(contact["identifiers_json"])),
                f"{contact['evidence_id'][:8]} · SHA-256 {contact['source_sha256'][:12]} · lines {contact['source_start_line']}-{contact['source_end_line']}")
            self._append_row(self.contacts_table, values)
        analysis_id = self.analysis_box.currentData()
        correlations = self.engine.case_contact_correlations(case_id, analysis_id) if analysis_id else []
        self.contact_correlations.setText(tr("intelligence.contact_correlations", count=len(correlations)))
        for item in correlations:
            status_key = "intelligence.contact_match." + item["match"]
            self._append_row(self.contact_correlation_table, (tr(status_key), item["observed_label"],
                item["contact_name_declared"], item["evidence_id"][:8]))

    def set_section(self, section):
        self.tabs.setCurrentIndex(max(0, min(int(section), self.tabs.count() - 1)))

    def set_theme(self, theme):
        self.theme = "dark" if theme == "dark" else "light"
        if self.tabs.currentIndex() != 3:
            self.refresh_results()

    @staticmethod
    def _append_row(table, values, identifier=None):
        sorting_enabled = table.isSortingEnabled()
        if sorting_enabled:
            table.setSortingEnabled(False)
        row = table.rowCount(); table.insertRow(row)
        first_item = None
        for column, value in enumerate(values):
            item = make_table_item_read_only(QTableWidgetItem(str(value if value is not None else "")))
            item.setToolTip(item.text())
            if column == 0:
                first_item = item
                if identifier is not None:
                    item.setData(Qt.ItemDataRole.UserRole, identifier)
            table.setItem(row, column, item)
        if sorting_enabled:
            table.setSortingEnabled(True)
        return first_item


def _table(headers):
    table = QTableWidget(0, len(headers)); table.setHorizontalHeaderLabels(headers)
    configure_read_only_table(table)
    table.setAlternatingRowColors(True); table.setWordWrap(True); table.setSortingEnabled(True)
    table.horizontalHeader().setStretchLastSection(True); table.setMinimumWidth(0)
    # Left-aligned headers keep the beginning of a long label visible when the
    # section is narrower than its text; centered headers clip both sides.
    table.horizontalHeader().setDefaultAlignment(
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    return table


def _scroll_tab(widget):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setWidget(widget)
    return scroll


def _table_context(table, empty_text):
    container = QWidget()
    layout = QVBoxLayout(container)
    layout.setContentsMargins(4, 4, 4, 4)
    empty_label = QLabel(empty_text)
    empty_label.setObjectName("mediaContextEmpty")
    empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    empty_label.setWordWrap(True)
    layout.addWidget(empty_label)
    layout.addWidget(table, 1)
    table.hide()
    container.empty_label = empty_label
    return container


def _plain_message_preview(value, limit=180):
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _media_display_name(value):
    """Return the member basename while the full ZIP path stays in the tooltip."""
    name = str(value or "")
    if not name:
        return ""
    return PurePosixPath(name.replace("\\", "/")).name or name


def _human_value(value):
    """Render bounded forensic metadata as readable plain text, never as raw Python repr."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return tr("common.yes") if value else tr("common.no")
    if isinstance(value, dict):
        parts = [f"{str(key)}: {_human_value(item)}" for key, item in list(value.items())[:12]]
        if len(value) > 12:
            parts.append("…")
        return "; ".join(parts)[:2000]
    if isinstance(value, (list, tuple, set)):
        parts = [_human_value(item) for item in list(value)[:24]]
        if len(value) > 24:
            parts.append("…")
        return ", ".join(parts)[:2000]
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value).replace("\r", " ").replace("\n", " ")[:2000]


def _format_bytes(value):
    if value is None:
        return None
    number = max(0, int(value))
    if number < 1024:
        return f"{number} B"
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        number = number / 1024
        if number < 1024 or unit == "TiB":
            return f"{number:.2f} {unit}"


def _format_reference_summary(references):
    """Display bounded, occurrence-level provenance without merging message links."""
    rows = []
    references = list(references or ())
    for reference in references[:50]:
        get = (lambda key: getattr(reference, key, None)) if not isinstance(reference, dict) else reference.get
        status = get("match_status") or "UNKNOWN"
        catalog = get_language_manager().catalogs[get_language_manager().current_language]
        status_key = f"analysis.reference_status.{status}"
        status_text = tr(status_key) if status_key in catalog else _human_value(status)
        source = get("source_name") or get("matched_member_name") or get("declared_name") or tr("common.unknown")
        start, end = get("line_start"), get("line_end")
        line_text = f" · {start}" if start is not None and start == end else (
            f" · {start}–{end}" if start is not None else "")
        reference_id = get("reference_id") or ""
        rows.append(f"{status_text}: {_human_value(source)}{line_text} [{_human_value(reference_id)[:16]}]")
    if not rows:
        return tr("intelligence.media_details_empty")
    if len(references) > 50:
        rows.append("…")
    return "; ".join(rows)[:4000]


def _format_frequency(value):
    if value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return _human_value(value)
    if not math.isfinite(number) or number < 0:
        return None
    if number >= 1000:
        return f"{number / 1000:g} kHz"
    return f"{number:g} Hz"


def _format_bitrate(value):
    if value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return _human_value(value)
    if not math.isfinite(number) or number < 0:
        return None
    return f"{number / 1000:g} kbit/s" if number >= 1000 else f"{number:g} bit/s"


def _format_duration(value):
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return _human_value(value)
    if not math.isfinite(number) or number < 0:
        return None
    return f"{number:.3f}".rstrip("0").rstrip(".") + " s"


def _format_frame_rate(value):
    if value in (None, ""):
        return None
    try:
        number = float(Fraction(str(value)))
    except (TypeError, ValueError, ZeroDivisionError):
        return _human_value(value)
    if not math.isfinite(number) or number <= 0:
        return None
    return f"{number:.3f}".rstrip("0").rstrip(".") + " FPS"


def _format_dimensions(width, height):
    if width is None or height is None:
        return None
    try:
        width, height = int(width), int(height)
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    return f"{width} x {height} px"


def _format_gps(value):
    if not isinstance(value, dict):
        return _human_value(value)
    labels = {"latitude": "intelligence.property.latitude", "longitude": "intelligence.property.longitude",
        "altitude_m": "intelligence.property.altitude"}
    return "; ".join(f"{tr(labels.get(str(key).casefold(), str(key)))}: {_human_value(item)}"
        for key, item in value.items())[:2000]


def _metadata_status(value):
    if value == "READ":
        return tr("intelligence.property.metadata_read")
    if value == "NOT_PRESENT_OR_UNSUPPORTED":
        return tr("intelligence.property.metadata_not_detected")
    return _human_value(value)
