"""Offline review surface for source-linked coordinate observations."""

from __future__ import annotations

import math
import json
import threading
import weakref

from PySide6.QtCore import QObject, QPointF, QRunnable, QRectF, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFrame, QGraphicsEllipseItem,
    QGraphicsItem, QGraphicsObject, QGraphicsScene, QGraphicsView, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout,
    QWidget, QSizePolicy, QProgressBar, QInputDialog)

from elowen.domain.contracts import InvestigationContext
from elowen.analysis.cartography import (NATURAL_EARTH_VERSION, NaturalEarthData,
    load_natural_earth, project, simplify_coordinates, unproject)
from elowen.ui.language_manager import get_language_manager, tr
from elowen.ui.table_utils import configure_read_only_table, make_table_item_read_only


_WORLD_POLYGONS = (
    ((72,-168),(65,-150),(60,-138),(56,-130),(50,-126),(45,-124),(40,-124),(34,-118),(31,-111),(27,-105),(22,-98),(18,-91),(15,-84),(20,-79),(25,-80),(29,-81),(31,-77),(36,-75),(42,-70),(47,-64),(53,-57),(59,-62),(64,-70),(70,-82),(73,-100),(70,-118),(73,-140)),
    ((12,-81),(8,-77),(4,-78),(-2,-80),(-7,-78),(-12,-76),(-18,-72),(-24,-70),(-31,-71),(-39,-73),(-50,-75),(-55,-69),(-52,-62),(-46,-57),(-38,-53),(-30,-49),(-22,-44),(-14,-40),(-7,-35),(1,-49),(6,-61),(10,-72)),
    ((36,-10),(43,-9),(48,-6),(54,-8),(59,-5),(63,0),(69,8),(71,20),(67,31),(61,37),(56,34),(51,28),(48,20),(44,17),(40,10)),
    ((35,-17),(29,-9),(22,-17),(15,-17),(10,-14),(5,-8),(4,4),(0,10),(-5,12),(-10,15),(-17,12),(-23,15),(-29,18),(-35,21),(-34,29),(-29,33),(-21,35),(-13,40),(-5,43),(5,42),(12,45),(18,37),(25,34),(31,32),(34,25)),
    ((72,35),(68,55),(61,68),(58,80),(55,91),(50,103),(46,118),(42,130),(37,136),(32,132),(27,120),(22,113),(18,108),(13,105),(8,108),(4,103),(1,98),(6,91),(12,89),(18,84),(21,78),(24,69),(29,61),(33,52),(38,45),(42,37),(48,30),(55,28),(62,31),(68,34)),
    ((-11,112),(-16,114),(-22,119),(-27,124),(-33,130),(-36,138),(-35,146),(-31,151),(-25,153),(-19,148),(-15,140),(-12,130)),
    ((60,-52),(64,-46),(70,-42),(76,-45),(82,-55),(79,-66),(73,-68),(66,-60)),
)


class _CartographySignals(QObject):
    loaded = Signal(object, str)


class _CartographyTask(QRunnable):
    def __init__(self, signals):
        super().__init__()
        self.signals = signals

    def run(self):
        try:
            self.signals.loaded.emit(load_natural_earth(), "")
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self.signals.loaded.emit(None, str(exc))


_cartography_lock = threading.Lock()
_cartography_started = False
_cartography_data = None
_cartography_error = ""
_cartography_waiters = []


class _CartographyReceiver(QObject):
    @Slot(object, str)
    def publish(self, data, error):
        global _cartography_data, _cartography_error
        with _cartography_lock:
            _cartography_data = data
            _cartography_error = error
            waiters = tuple(_cartography_waiters)
            _cartography_waiters.clear()
        for reference in waiters:
            view = reference()
            if view is not None:
                view._cartography_loaded(data, error)


_cartography_signals = _CartographySignals()
_cartography_receiver = _CartographyReceiver()
_cartography_signals.loaded.connect(_cartography_receiver.publish)


def _request_cartography(view):
    global _cartography_started
    with _cartography_lock:
        if _cartography_data is not None or _cartography_error:
            data, error = _cartography_data, _cartography_error
        else:
            _cartography_waiters.append(weakref.ref(view))
            if not _cartography_started:
                _cartography_started = True
                QThreadPool.globalInstance().start(_CartographyTask(_cartography_signals))
            return
    view._cartography_loaded(data, error)


def _cartography_status_text(status):
    key = {"natural_earth": "geospatial.map_real", "fallback": "geospatial.map_fallback",
        "loading": "geospatial.map_loading"}.get(status, "geospatial.map_loading")
    return tr(key, version=NATURAL_EARTH_VERSION)


class _VectorRenderSignals(QObject):
    ready = Signal(int, object, object, object, object, int, bool)


class _VectorRenderTask(QRunnable):
    """Build a bounded batch of visible vector geometry away from the GUI thread."""
    BATCH_FEATURES = 48

    def __init__(self, item, generation, key, layer, kind, bounds, scale,
                 detail_level, indexes, cursor, label_count, signals):
        super().__init__()
        self.generation = generation
        self.key = key
        self.layer = layer
        self.kind = kind
        self.bounds = bounds
        self.scale = scale
        self.detail_level = detail_level
        self.indexes = indexes
        self.cursor = cursor
        self.label_count = label_count
        self.signals = signals

    def run(self):
        indexes = self.indexes if self.indexes is not None else self.layer.query(self.bounds)
        end = min(len(indexes), self.cursor + self.BATCH_FEATURES)
        path = QPainterPath()
        labels = []
        tolerance = (0.005, 0.02, 0.06, 0.2)[self.detail_level]
        label_limit = 160 if self.kind == "places" else 120
        for index in indexes[self.cursor:end]:
            feature = self.layer.features[index]
            if self.kind == "places":
                longitude, latitude = feature.parts[0][0]
                x, y = project(longitude, latitude)
                radius = 1.7 / max(self.scale, 0.01)
                path.addEllipse(QPointF(x, y), radius, radius)
                if (self.scale >= 2.2 and self.label_count + len(labels) < label_limit
                        and feature.name):
                    labels.append((x + 3.0 / self.scale, y - 3.0 / self.scale,
                        feature.name, feature.name_es))
                continue
            for part in feature.parts:
                visible_part = simplify_coordinates(part, tolerance)
                if not visible_part:
                    continue
                x, y = project(*visible_part[0])
                path.moveTo(x, y)
                for longitude, latitude in visible_part[1:]:
                    path.lineTo(*project(longitude, latitude))
                if self.kind == "countries" and len(visible_part) > 2:
                    path.closeSubpath()
            if (self.kind == "countries" and self.scale >= .85
                    and self.label_count + len(labels) < label_limit and feature.name):
                min_lon, min_lat, max_lon, max_lat = feature.bounds
                if (max_lon - min_lon) * self.scale > 90 and (max_lat - min_lat) * self.scale > 22:
                    x, y = project((min_lon + max_lon) / 2, (min_lat + max_lat) / 2)
                    labels.append((x, y, feature.name, feature.name_es))
            if (self.kind == "provinces" and self.scale >= 2.0
                    and self.label_count + len(labels) < label_limit and feature.name):
                min_lon, min_lat, max_lon, max_lat = feature.bounds
                if (max_lon - min_lon) * self.scale > 50 and (max_lat - min_lat) * self.scale > 12:
                    x, y = project((min_lon + max_lon) / 2, (min_lat + max_lat) / 2)
                    labels.append((x, y, feature.name, feature.name_es))
        if self.kind == "countries":
            path.setFillRule(Qt.FillRule.OddEvenFill)
        self.signals.ready.emit(self.generation, self.key, indexes, path, tuple(labels), end,
            end >= len(indexes))


class _VectorLayerItem(QGraphicsObject):
    """Render only visible geometry, preparing spatial queries and paths asynchronously."""
    def __init__(self, layer, kind, theme, language):
        super().__init__()
        self.layer = layer
        self.kind = kind
        self.theme = theme
        self.language = language
        self._render_key = None
        self._render_bounds = None
        self._render_generation = 0
        self._render_active = False
        self._render_indexes = None
        self._render_cursor = 0
        self._render_complete = False
        self._render_chunks = []
        self._render_labels = []
        self._render_signals = _VectorRenderSignals()
        self._render_signals.ready.connect(self._render_batch_ready,
            Qt.ConnectionType.QueuedConnection)
        self.setZValue(1 if kind == "countries" else 1.5 if kind == "provinces" else 2)

    def set_presentation(self, theme, language):
        self.theme = theme
        self.language = language
        self.update()

    def boundingRect(self):
        return QRectF(0, 0, 1200, 580)

    def paint(self, painter, option, widget=None):
        if not self.layer:
            return
        exposure = option.exposedRect
        top_left = unproject(exposure.left(), exposure.top())
        bottom_right = unproject(exposure.right(), exposure.bottom())
        bounds = (min(top_left[0], bottom_right[0]), min(top_left[1], bottom_right[1]),
            max(top_left[0], bottom_right[0]), max(top_left[1], bottom_right[1]))
        scale = max(.01, abs(painter.worldTransform().m11()))
        if self.kind == "provinces" and scale < .75:
            return
        if self.kind == "places" and scale < 1.2:
            return
        detail_level = 0 if scale >= 8 else 1 if scale >= 3 else 2 if scale >= 1 else 3
        key = (tuple(round(value, 2) for value in bounds), detail_level)
        if key != self._render_key:
            self._render_key = key
            self._render_bounds = bounds
            self._render_generation += 1
            self._render_indexes = None
            self._render_cursor = 0
            self._render_complete = False
            self._render_scale = scale
            self._render_detail_level = detail_level
            self._render_chunks.clear()
            self._render_labels.clear()
            self._schedule_render(scale, detail_level)
        painter.save()
        font = painter.font()
        font.setPointSizeF(max(4.0, min(10.0, 7.0 / scale)))
        painter.setFont(font)
        dark = self.theme == "dark"
        if self.kind == "countries":
            painter.setPen(QPen(QColor("#789481" if dark else "#829786"), 0.8 / scale))
            painter.setBrush(QBrush(QColor("#294a39" if dark else "#cfddc8")))
        elif self.kind == "provinces":
            painter.setPen(QPen(QColor("#9ab5a0" if dark else "#a2b39e"), 0.55 / scale))
            painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        else:
            painter.setPen(QPen(QColor("#385c46" if dark else "#4d6c50"), 0.6 / scale))
            painter.setBrush(QBrush(QColor("#385c46" if dark else "#4d6c50")))
        for path in self._render_chunks:
            painter.drawPath(path)
        painter.setPen(QPen(QColor("#e7eee5" if dark else
            ("#263a2e" if self.kind == "places" else "#314637"))))
        for x, y, name, name_es in self._render_labels:
            label = name_es if self.language == "es" else name
            painter.drawText(QPointF(x, y), label[:44])
        painter.restore()

    def _schedule_render(self, scale, detail_level):
        if self._render_active or self._render_complete or self._render_key is None:
            return
        self._render_active = True
        task = _VectorRenderTask(self, self._render_generation, self._render_key,
            self.layer, self.kind, self._render_bounds, scale, detail_level,
            self._render_indexes, self._render_cursor, len(self._render_labels),
            self._render_signals)
        QThreadPool.globalInstance().start(task)

    @Slot(int, object, object, object, object, int, bool)
    def _render_batch_ready(self, generation, key, indexes, path, labels, cursor, complete):
        self._render_active = False
        if generation != self._render_generation or key != self._render_key:
            self._schedule_render(self._render_scale, self._render_detail_level)
            return
        self._render_indexes = indexes
        self._render_cursor = cursor
        if not path.isEmpty():
            self._render_chunks.append(path)
        self._render_labels.extend(labels)
        self._render_complete = complete
        self.update()
        if not complete:
            self._schedule_render(self._render_scale, self._render_detail_level)


class _Marker(QGraphicsEllipseItem):
    def __init__(self, observations):
        observations = tuple(observations)
        observation = observations[0]
        radius = min(12.0, 6.0 + len(observations) ** 0.5)
        super().__init__(-radius, -radius, radius * 2, radius * 2)
        self.observations = observations
        self.setData(Qt.ItemDataRole.UserRole, observation.observation_id)
        self.setToolTip(f"{observation.observation_type} · {observation.latitude:.6f}, {observation.longitude:.6f}")
        ids = ", ".join(item.observation_id for item in observations[:8])
        if len(observations) > 8:
            ids += f", +{len(observations) - 8}"
        self.setToolTip(tr("geospatial.marker_group", count=len(observations),
            coordinates=f"{observation.latitude:.6f}, {observation.longitude:.6f}", ids=ids))
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.observation = observation


class OfflineMapView(QGraphicsView):
    marker_selected = Signal(str)
    marker_group_selected = Signal(object)
    map_status_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("geospatialMap")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self._theme = "light"
        self._has_rendered = False
        self._user_navigated = False
        self._observations = ()
        self._cartography: NaturalEarthData | None = None
        self._cartography_error = ""
        self._cartography_status = "loading"
        self._cartography_requested = False
        self._fit_scale = 1.0
        self._scene = QGraphicsScene(self)
        self._grid_items = []
        self._fallback_items = []
        self._vector_items = []
        self._marker_items = []
        self._base_initialized = False
        self._base_cartography = object()
        self._scene.selectionChanged.connect(self._selected)
        self.setScene(self._scene)
        self.set_observations(())

    def showEvent(self, event):
        super().showEvent(event)
        if not self._cartography_requested:
            self._cartography_requested = True
            _request_cartography(self)

    def zoom_in(self):
        self._user_navigated = True
        self.scale(1.2, 1.2)
        self._update_zoom_label()

    def zoom_out(self):
        self._user_navigated = True
        self.scale(1 / 1.2, 1 / 1.2)
        self._update_zoom_label()

    def reset_view(self):
        self._user_navigated = False
        self.resetTransform()
        bounds = [item.sceneBoundingRect() for item in self._scene.items()
            if isinstance(item, _Marker)]
        if bounds:
            target = bounds[0]
            for rect in bounds[1:]:
                target = target.united(rect)
            if target.width() < 150:
                target.adjust(-(150 - target.width()) / 2, 0, (150 - target.width()) / 2, 0)
            if target.height() < 90:
                target.adjust(0, -(90 - target.height()) / 2, 0, (90 - target.height()) / 2)
            target = target.adjusted(-target.width() * .18, -target.height() * .18,
                                     target.width() * .18, target.height() * .18)
        else:
            target = self._scene.sceneRect()
        self.fitInView(target, Qt.AspectRatioMode.KeepAspectRatio)
        self._fit_scale = self.transform().m11() or 1.0
        self._update_zoom_label()

    def focus_observation(self, observation_id):
        marker = next((item for item in self._scene.items()
            if isinstance(item, _Marker) and any(
                observation.observation_id == observation_id for observation in item.observations)), None)
        if marker is None:
            return False
        self._user_navigated = True
        self.fitInView(QRectF(marker.pos().x() - 44, marker.pos().y() - 30, 88, 60),
            Qt.AspectRatioMode.KeepAspectRatio)
        self._update_zoom_label()
        return True

    def set_observations(self, observations):
        self._observations = tuple(item for item in observations
            if item.latitude is not None and item.longitude is not None
            and math.isfinite(item.latitude) and math.isfinite(item.longitude)
            and -90 <= item.latitude <= 90 and -180 <= item.longitude <= 180)
        saved_transform = self.transform() if self._has_rendered else None
        saved_center = self.mapToScene(self.viewport().rect().center()) if self._has_rendered else None
        self._ensure_base_layers()
        dark = self._theme == "dark"
        for marker in self._marker_items:
            self._scene.removeItem(marker)
        self._marker_items.clear()
        grouped = {}
        for observation in self._observations:
            grouped.setdefault((observation.latitude, observation.longitude), []).append(observation)
        for coordinate, grouped_observations in grouped.items():
            marker = _Marker(grouped_observations)
            marker.setBrush(QBrush(QColor("#c95f47" if dark else "#a94735")))
            marker.setPen(QPen(QColor("#f4efe5" if dark else "#ffffff"), 2))
            x, y = self._project(*coordinate)
            marker.setPos(x, y); marker.setZValue(3)
            self._scene.addItem(marker)
            self._marker_items.append(marker)
        self._has_rendered = True
        if saved_transform is None or not self._user_navigated:
            self.reset_view()
        else:
            self.setTransform(saved_transform)
            self.centerOn(saved_center)
            self._update_zoom_label()

    def _ensure_base_layers(self):
        """Keep static map layers and their render cache across filters and selections."""
        dark = self._theme == "dark"
        sea = QColor("#10261d" if dark else "#edf3e9")
        land = QColor("#294a39" if dark else "#cfddc8")
        border = QColor("#73917c" if dark else "#819783")
        self._scene.setSceneRect(0, 0, 1200, 580)
        self._scene.setBackgroundBrush(QBrush(sea))
        if not self._base_initialized:
            for lat in range(-60, 91, 30):
                y = (90 - lat) / 180 * 580
                self._grid_items.append(self._scene.addLine(0, y, 1200, y))
            for lon in range(-180, 181, 30):
                x = (lon + 180) / 360 * 1200
                self._grid_items.append(self._scene.addLine(x, 0, x, 580))
            self._base_initialized = True
        grid_pen = QPen(QColor(border.red(), border.green(), border.blue(), 95), 1)
        for item in self._grid_items:
            item.setPen(grid_pen)
        if self._base_cartography is not self._cartography:
            for item in (*self._fallback_items, *self._vector_items):
                self._scene.removeItem(item)
            self._fallback_items.clear()
            self._vector_items.clear()
            if self._cartography is None:
                for points in _WORLD_POLYGONS:
                    polygon = QPolygonF([QPointF(*self._project(lat, lon)) for lat, lon in points])
                    item = self._scene.addPolygon(polygon)
                    item.setZValue(1)
                    self._fallback_items.append(item)
            else:
                language = get_language_manager().current_language
                for layer, kind in ((self._cartography.countries, "countries"),
                        (self._cartography.provinces, "provinces"),
                        (self._cartography.places, "places")):
                    item = _VectorLayerItem(layer, kind, self._theme, language)
                    self._scene.addItem(item)
                    self._vector_items.append(item)
            self._base_cartography = self._cartography
        for item in self._fallback_items:
            item.setPen(QPen(border, 1))
            item.setBrush(QBrush(land))
        language = get_language_manager().current_language
        for item in self._vector_items:
            if item.theme != self._theme or item.language != language:
                item.set_presentation(self._theme, language)

    @property
    def using_schematic_fallback(self):
        return self._cartography is None and self._cartography_status == "fallback"

    def _cartography_loaded(self, data, error):
        self._cartography = data
        self._cartography_error = error
        self._cartography_status = "natural_earth" if data is not None else "fallback"
        self.map_status_changed.emit(self._cartography_status)
        self._ensure_base_layers()
        self._scene.update()

    def set_theme(self, theme):
        if theme in {"light", "dark"} and self._theme != theme:
            self._theme = theme
            self._ensure_base_layers()
            dark = self._theme == "dark"
            for marker in self._marker_items:
                marker.setBrush(QBrush(QColor("#c95f47" if dark else "#a94735")))
                marker.setPen(QPen(QColor("#f4efe5" if dark else "#ffffff"), 2))
            self._scene.update()

    def set_language(self):
        self._ensure_base_layers()
        self._scene.update()

    def wheelEvent(self, event):
        self._user_navigated = True
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.scale(factor, factor)
        self._update_zoom_label()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._has_rendered and not self._user_navigated:
            self.reset_view()

    def _update_zoom_label(self):
        if hasattr(self, "zoom_label"):
            ratio = (self.transform().m11() / self._fit_scale) if self._fit_scale else 1.0
            self.zoom_label.setText(tr("geospatial.zoom_level", value=round(ratio * 100)))

    def show_expanded(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("geospatial.expanded")); dialog.resize(1200, 800)
        layout = QVBoxLayout(dialog)
        expanded_map = OfflineMapView(); expanded_map.set_theme(self._theme)
        expanded_map.set_observations(self._observations)
        expanded_map.marker_selected.connect(self.marker_selected)
        expanded_map.marker_group_selected.connect(self.marker_group_selected)
        status = QLabel(_cartography_status_text(expanded_map._cartography_status))
        expanded_map.map_status_changed.connect(lambda value: status.setText(_cartography_status_text(value)))
        controls = QHBoxLayout()
        for key, action in (("geospatial.zoom_in", expanded_map.zoom_in),
                ("geospatial.zoom_out", expanded_map.zoom_out),
                ("geospatial.center_observations", expanded_map.reset_view)):
            button = QPushButton(tr(key)); button.clicked.connect(action); controls.addWidget(button)
        controls.addStretch()
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject); close.accepted.connect(dialog.accept)
        layout.addWidget(status); layout.addLayout(controls); layout.addWidget(expanded_map, 1); layout.addWidget(close)
        dialog.showFullScreen(); dialog.exec(); expanded_map.close()

    def _selected(self):
        selected = next((item for item in self._scene.selectedItems()
                         if isinstance(item, _Marker)), None)
        if selected is not None:
            ids = tuple(item.observation_id for item in selected.observations)
            if len(ids) == 1:
                self.marker_selected.emit(ids[0])
            else:
                self.marker_group_selected.emit(ids)

    @staticmethod
    def _project(latitude, longitude):
        return ((longitude + 180) / 360 * 1200, (90 - latitude) / 180 * 580)


class GeospatialPage(QWidget):
    context_changed = Signal(object)
    message_reference_requested = Signal(object)
    attachment_requested = Signal(object)

    def __init__(self, geospatial_service, operations, *, parent=None):
        super().__init__(parent)
        self.geospatial_service = geospatial_service
        self.operations = operations
        self.operation_owner_id = f"geospatial:{id(self)}"
        self._context = InvestigationContext()
        self._result = None
        self._records = {}
        self._selected_id = None
        self._active_operation_id = None
        self._theme = "light"
        self._build()
        self.operations.completed.connect(self._operation_completed)

    def _build(self):
        self.setObjectName("contentPage")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        root = QVBoxLayout(self); root.setContentsMargins(18, 16, 18, 16); root.setSpacing(8)
        self.heading = QLabel(tr("geospatial.title")); self.heading.setObjectName("pageTitle")
        self.subtitle = QLabel(tr("geospatial.subtitle")); self.subtitle.setWordWrap(True)
        self.context_label = QLabel(); self.context_label.setObjectName("studioContextChip")
        root.addWidget(self.heading); root.addWidget(self.subtitle); root.addWidget(self.context_label)
        toolbar = QHBoxLayout()
        self.search = QLineEdit(); self.search.setPlaceholderText(tr("geospatial.search"))
        self.kind_filter = QComboBox()
        for key, value in (("geospatial.filter_all", ""), ("geospatial.filter_shared", "SHARED_LOCATION"),
                ("geospatial.filter_declared", "DECLARED_METADATA"), ("geospatial.filter_unknown", "UNKNOWN_LOCATION")):
            self.kind_filter.addItem(tr(key), value)
        self.load_button = QPushButton(tr("geospatial.load"))
        self.cancel_button = QPushButton(tr("common.cancel")); self.cancel_button.setEnabled(False)
        toolbar.addWidget(self.search, 1); toolbar.addWidget(self.kind_filter)
        toolbar.addWidget(self.load_button); toolbar.addWidget(self.cancel_button); root.addLayout(toolbar)

        split = QSplitter(Qt.Orientation.Horizontal)
        inventory_panel = QFrame(); inventory_panel.setObjectName("card")
        inventory_panel.setMinimumWidth(0); inventory_panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        inventory_layout = QVBoxLayout(inventory_panel)
        inventory_title = QLabel(tr("geospatial.inventory")); inventory_title.setObjectName("sectionTitle")
        self.inventory = QTableWidget(0, 4)
        self.inventory.setHorizontalHeaderLabels([tr("geospatial.time"), tr("geospatial.type"),
            tr("geospatial.participant"), tr("geospatial.status")])
        self._configure_table(self.inventory)
        self.inventory.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.inventory.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.inventory.verticalHeader().setDefaultSectionSize(32)
        inventory_layout.addWidget(inventory_title); inventory_layout.addWidget(self.inventory)

        map_panel = QFrame(); map_panel.setObjectName("card")
        map_panel.setMinimumWidth(0); map_panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        map_layout = QVBoxLayout(map_panel)
        self.map_title = QLabel(tr("geospatial.map")); self.map_title.setObjectName("sectionTitle")
        map_controls = QHBoxLayout()
        self.zoom_in_button = QPushButton(tr("geospatial.zoom_in"))
        self.zoom_out_button = QPushButton(tr("geospatial.zoom_out"))
        self.reset_map_button = QPushButton(tr("geospatial.reset_map"))
        self.expanded_map_button = QPushButton(tr("geospatial.expand_map"))
        self.map = OfflineMapView()
        self.map.map_status_changed.connect(self._set_map_status)
        self.map.zoom_label = QLabel()
        self.map._update_zoom_label()
        map_controls.addStretch(); map_controls.addWidget(self.zoom_in_button)
        map_controls.addWidget(self.zoom_out_button); map_controls.addWidget(self.reset_map_button)
        map_controls.addWidget(self.expanded_map_button); map_controls.addWidget(self.map.zoom_label)
        map_layout.addWidget(self.map_title); map_layout.addLayout(map_controls); map_layout.addWidget(self.map, 1)
        self._set_map_status(self.map._cartography_status)

        inspector_panel = QFrame(); inspector_panel.setObjectName("card")
        inspector_panel.setMinimumWidth(0); inspector_panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        inspector_layout = QVBoxLayout(inspector_panel)
        inspector_title = QLabel(tr("geospatial.inspector")); inspector_title.setObjectName("sectionTitle")
        self.inspector = QTextBrowser(); self.inspector.setOpenExternalLinks(False); self.inspector.setOpenLinks(False)
        self.message_button = QPushButton(tr("geospatial.open_message")); self.message_button.setEnabled(False)
        self.attachment_button = QPushButton(tr("geospatial.open_attachment")); self.attachment_button.setEnabled(False)
        inspector_layout.addWidget(inspector_title); inspector_layout.addWidget(self.inspector, 1)
        inspector_layout.addWidget(self.message_button); inspector_layout.addWidget(self.attachment_button)
        split.addWidget(inventory_panel); split.addWidget(map_panel); split.addWidget(inspector_panel)
        split.setStretchFactor(0, 2); split.setStretchFactor(1, 8); split.setStretchFactor(2, 2)
        split.setSizes([240, 860, 240]); root.addWidget(split, 1)

        self.timeline_title = QLabel(tr("geospatial.timeline")); self.timeline_title.setObjectName("sectionTitle")
        self.timeline = QTableWidget(0, 5)
        self.timeline.setHorizontalHeaderLabels([tr("geospatial.time"), tr("geospatial.type"),
            tr("geospatial.participant"), tr("geospatial.coordinates"), tr("geospatial.source")])
        self._configure_table(self.timeline); self.timeline.setMaximumHeight(155)
        root.addWidget(self.timeline_title); root.addWidget(self.timeline)
        self.state = QLabel(tr("geospatial.ready")); self.state.setObjectName("analysisState"); self.state.setWordWrap(True)
        self.progress = QProgressBar(); self.progress.setRange(0, 0); self.progress.setTextVisible(False); self.progress.hide()
        root.addWidget(self.state); root.addWidget(self.progress)

        self.search.textChanged.connect(self._apply_filter)
        self.kind_filter.currentIndexChanged.connect(self._apply_filter)
        self.load_button.clicked.connect(self.load_locations)
        self.cancel_button.clicked.connect(self.cancel_load)
        self.inventory.itemSelectionChanged.connect(self._selection_changed)
        self.timeline.itemSelectionChanged.connect(self._selection_changed)
        self.map.marker_selected.connect(self._select_observation)
        self.map.marker_group_selected.connect(self._select_marker_group)
        self.message_button.clicked.connect(self._open_message)
        self.attachment_button.clicked.connect(self._open_attachment)
        self.zoom_in_button.clicked.connect(self.map.zoom_in)
        self.zoom_out_button.clicked.connect(self.map.zoom_out)
        self.reset_map_button.clicked.connect(self.map.reset_view)
        self.expanded_map_button.clicked.connect(self.map.show_expanded)

    @staticmethod
    def _configure_table(table):
        configure_read_only_table(table)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setAlternatingRowColors(True)
        table.setSortingEnabled(False); table.setWordWrap(False)
        table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.verticalHeader().hide()
        table.horizontalHeader().setStretchLastSection(True)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)

    def get_context(self):
        values = self._context.as_dict()
        values.pop("context_revision", None)
        if values["case_id"] is not None:
            try:
                values["case_id"] = int(values["case_id"])
            except (TypeError, ValueError):
                pass
        return values

    def apply_context(self, raw):
        raw = raw or {}
        next_context = InvestigationContext(**{
            field: (raw.get(field) or None) for field in
            ("case_id", "evidence_id", "work_copy_id", "analysis_id", "intelligence_run_id",
             "conversation_id", "period_start", "period_end")},
            revision=int(raw.get("context_revision", self._context.revision + 1)))
        if next_context != self._context:
            self._context = next_context
            if self._active_operation_id:
                self.operations.request_cancel(self._active_operation_id)
            self._active_operation_id = None
            self.progress.hide(); self.cancel_button.setEnabled(False)
            self.load_button.setEnabled(True)
            self._result = None; self._records.clear(); self._selected_id = None
            self._render_records(()); self._show_inspector(None)
            self.state.setText(tr("geospatial.context_changed"))
        self._refresh_context_label()
        self.context_changed.emit(self.get_context())

    def refresh_view(self):
        self._refresh_context_label()
        if self._result is None:
            self.state.setText(tr("geospatial.ready"))

    def set_theme(self, theme):
        if theme in {"light", "dark"}:
            self._theme = theme; self.map.set_theme(theme)

    def set_language(self):
        self.heading.setText(tr("geospatial.title")); self.subtitle.setText(tr("geospatial.subtitle"))
        self.search.setPlaceholderText(tr("geospatial.search")); self.load_button.setText(tr("geospatial.load"))
        self.cancel_button.setText(tr("common.cancel")); self._set_map_status(self.map._cartography_status)
        self.zoom_in_button.setText(tr("geospatial.zoom_in"))
        self.zoom_out_button.setText(tr("geospatial.zoom_out"))
        self.reset_map_button.setText(tr("geospatial.reset_map"))
        self.expanded_map_button.setText(tr("geospatial.expand_map"))
        self.map.set_language()
        self.map._update_zoom_label()
        self.state.setText(tr("geospatial.ready")); self._refresh_context_label()

    def _set_map_status(self, status):
        self.map_title.setText(_cartography_status_text(status))

    def load_locations(self):
        if self._active_operation_id:
            return
        if any(not getattr(self._context, field) for field in
                ("case_id", "evidence_id", "work_copy_id", "analysis_id", "intelligence_run_id")):
            self.state.setText(tr("geospatial.context_required"))
            return
        actor, accepted = QInputDialog.getText(self, tr("geospatial.operator_title"), tr("geospatial.operator_prompt"))
        if not accepted or not actor.strip():
            return
        submission = self.geospatial_service.submit_inspection(self.operations, self._context,
            actor=actor.strip(), owner_id=self.operation_owner_id)
        if submission.started:
            self._active_operation_id = submission.operation_id
            self.load_button.setEnabled(False); self.cancel_button.setEnabled(True); self.progress.show()
            self.state.setText(tr("geospatial.loading"))
        else:
            self.state.setText(tr("geospatial.not_started", reason=submission.reason or submission.status.value))

    def cancel_load(self):
        if self._active_operation_id:
            self.operations.request_cancel(self._active_operation_id)
            self.state.setText(tr("geospatial.cancelling"))

    def _operation_completed(self, result):
        if result.owner_id != self.operation_owner_id or result.operation_id != self._active_operation_id:
            return
        self._active_operation_id = None; self.progress.hide()
        self.cancel_button.setEnabled(False); self.load_button.setEnabled(True)
        if not self.geospatial_service.result_matches_context(result, context=self._context,
                owner_id=self.operation_owner_id):
            self._result = None; self._records.clear(); self._render_records(())
            self.state.setText(tr("geospatial.obsolete" if result.state.value == "SUCCEEDED"
                else "geospatial.failed", reason=result.error_code or result.state.value))
            return
        self._result = result.value
        self._records = {item.observation_id: item for item in self._result.observations}
        self._render_records(self._result.observations); self._apply_filter()
        suffix = " · " + ", ".join(tr(f"geospatial.limit.{value}") for value in self._result.limits_applied) if self._result.limits_applied else ""
        self.state.setText(tr("geospatial.loaded", count=len(self._records)) + suffix)

    def _render_records(self, records):
        self.inventory.blockSignals(True); self.timeline.blockSignals(True)
        self.inventory.setRowCount(0); self.timeline.setRowCount(0)
        for item in records:
            self._add_row(self.inventory, item, (item.timestamp_local or item.timestamp_original or "",
                _kind(item.observation_type), item.participant_label or "—", _status(item.location_status)))
            coordinates = (f"{item.latitude:.6f}, {item.longitude:.6f}" if item.latitude is not None else tr("geospatial.unknown"))
            self._add_row(self.timeline, item, (item.timestamp_local or item.timestamp_original or "",
                _kind(item.observation_type), item.participant_label or "—", coordinates,
                item.source_name or item.attachment_id or tr("geospatial.unknown")))
        self.inventory.blockSignals(False); self.timeline.blockSignals(False)
        self.map.set_observations(records)

    @staticmethod
    def _add_row(table, record, values):
        row = table.rowCount(); table.insertRow(row)
        for column, value in enumerate(values):
            cell = make_table_item_read_only(QTableWidgetItem(str(value))); cell.setToolTip(str(value))
            if column == 0: cell.setData(Qt.ItemDataRole.UserRole, record.observation_id)
            table.setItem(row, column, cell)

    def _apply_filter(self):
        query = self.search.text().casefold().strip()
        status = self.kind_filter.currentData()
        visible = []
        for row in range(self.inventory.rowCount()):
            item = self._records.get(self.inventory.item(row, 0).data(Qt.ItemDataRole.UserRole))
            if item is None: continue
            haystack = " ".join((item.value_original, item.source_name or "",
                item.participant_label or "", item.observation_type)).casefold()
            match = (not query or query in haystack) and (not status or item.location_status == status)
            self.inventory.setRowHidden(row, not match)
            self.timeline.setRowHidden(row, not match)
            if match: visible.append(item)
        self.map.set_observations(visible)

    def _selection_changed(self):
        table = self.sender()
        if table is None: return
        selected = table.selectionModel().selectedRows()
        if not selected: return
        cell = table.item(selected[0].row(), 0)
        if cell is not None:
            self._select_observation(cell.data(Qt.ItemDataRole.UserRole))

    def _select_observation(self, observation_id):
        item = self._records.get(str(observation_id))
        if item is None: return
        self._selected_id = item.observation_id
        self.map.focus_observation(item.observation_id)
        self.inventory.blockSignals(True); self.timeline.blockSignals(True)
        for table in (self.inventory, self.timeline):
            for row in range(table.rowCount()):
                first = table.item(row, 0)
                if first and first.data(Qt.ItemDataRole.UserRole) == item.observation_id:
                    table.selectRow(row); break
        self.inventory.blockSignals(False); self.timeline.blockSignals(False)
        self._show_inspector(item)

    def _select_marker_group(self, observation_ids):
        choices = []
        for observation_id in observation_ids:
            item = self._records.get(str(observation_id))
            if item is None:
                continue
            label = (f"{item.source_name or item.observation_type} · "
                f"{item.timestamp_original or '—'} · {item.observation_id}")
            choices.append((label, item.observation_id))
        if not choices:
            return
        if len(choices) > 100:
            self.state.setText(tr("geospatial.marker_group_use_inventory", count=len(choices)))
            return
        selected, accepted = QInputDialog.getItem(self, tr("geospatial.marker_choice_title"),
            tr("geospatial.marker_choice_prompt"), [label for label, _ in choices], 0, False)
        if accepted:
            selected_id = dict(choices).get(selected)
            if selected_id is not None:
                self._select_observation(selected_id)

    def _show_inspector(self, item):
        if item is None:
            self.inspector.setPlainText(tr("geospatial.no_selection"))
            self.message_button.setEnabled(False); self.attachment_button.setEnabled(False); return
        coordinate = (f"{item.latitude:.8f}, {item.longitude:.8f}" if item.latitude is not None else tr("geospatial.unknown"))
        lines = [f"{tr('geospatial.type')}: {_kind(item.observation_type)}",
            f"{tr('geospatial.status')}: {_status(item.location_status)}",
            f"{tr('geospatial.coordinates')}: {coordinate}",
            f"{tr('geospatial.validation')}: {item.validation_status}",
            f"{tr('geospatial.participant')}: {item.participant_label or '—'}",
            f"{tr('geospatial.time')}: {item.timestamp_original or '—'} · {item.timestamp_quality or '—'}",
            f"{tr('geospatial.source')}: {item.source_name or '—'}",
            f"{tr('geospatial.source_hash')}: {item.source_sha256 or '—'}",
            f"{tr('geospatial.eie_hash')}: {self._result.intelligence_result_sha256 if self._result else '—'}",
            f"{tr('geospatial.attachment_id')}: {item.attachment_id or '—'}",
            f"{tr('geospatial.attachment_hash')}: {item.attachment_sha256 or '—'}",
            f"message_id: {item.message_id or '—'}",
            f"{tr('geospatial.message_original')}:\n{item.message_text if item.message_text is not None else '—'}",
            f"{tr('geospatial.original')}:\n{item.value_original}",
            f"{tr('geospatial.limitations')}:\n" + "\n".join(
                tr(f"geospatial.limitation.{code}") for code in item.limitations)]
        self.inspector.setPlainText("\n".join(lines))
        self.message_button.setEnabled(bool(item.message_id and item.conversation_id))
        self.attachment_button.setEnabled(bool(item.attachment_id and item.attachment_sha256))

    def _open_message(self):
        item = self._records.get(self._selected_id)
        if item and item.message_id and item.conversation_id:
            self.message_reference_requested.emit({"case_id": item.case_id,
                "evidence_id": item.evidence_id, "work_copy_id": item.work_copy_id,
                "analysis_id": item.analysis_id, "conversation_id": item.conversation_id,
                "message_id": item.message_id})

    def _open_attachment(self):
        item = self._records.get(self._selected_id)
        if item and item.attachment_id and item.attachment_sha256:
            self.attachment_requested.emit({"case_id": item.case_id,
                "evidence_id": item.evidence_id, "work_copy_id": item.work_copy_id,
                "analysis_id": item.analysis_id,
                "intelligence_run_id": item.intelligence_run_id,
                "attachment_ids": (item.attachment_id,)})

    def _refresh_context_label(self):
        values = [self._context.case_id, self._context.evidence_id,
            self._context.work_copy_id, self._context.analysis_id, self._context.intelligence_run_id]
        self.context_label.setText(tr("geospatial.context") + " · " + " / ".join(str(value or "—")[:14] for value in values))


def _kind(value):
    return {"EXIF_GPS": tr("geospatial.kind_exif"),
        "GOOGLE_MAPS_LINK": tr("geospatial.kind_map_link"),
        "COORDINATE_TEXT": tr("geospatial.kind_text"),
        "GEO_URI": tr("geospatial.kind_geo_uri")}.get(value, value)


def _status(value):
    return {"SHARED_LOCATION": tr("geospatial.shared"),
        "DECLARED_METADATA": tr("geospatial.declared"),
        "UNKNOWN_LOCATION": tr("geospatial.unknown")}.get(value, value)
