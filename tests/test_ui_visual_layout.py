"""Synthetic, offscreen geometry regressions, not physical multimedia acceptance."""

import os
import json
import uuid
from itertools import combinations
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QPoint, QRect, QSettings, QThreadPool, QTimer, Qt
from PySide6.QtGui import QFontMetrics, QImage, QPalette, QPixmap
from PySide6.QtWidgets import (QApplication, QHeaderView, QInputDialog, QSplitter,
    QStyle, QStyleOptionSpinBox, QWidget)

from elowen.analysis.pattern_detector import RULES
from elowen.application.container import ApplicationContainer
from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.ui.design.metrics import (allocate_panel_sizes, apply_readable_control_metrics,
    media_panel_minimum_widths, media_splitter_available_width, sidebar_expanded_width)
from elowen.ui.language_manager import LanguageManager
from elowen.ui.main_window import MainWindow
from elowen.ui.theme_manager import ThemeManager
import elowen.ui.language_manager as language_module
import elowen.ui.theme_manager as theme_module


RESOLUTIONS = ((1920, 1080), (1600, 900), (1366, 768), (1280, 720))


def _settle(app):
    # Keep Qt's event loop active with a fixed bound; no worker/GIL-blocking waits.
    for _ in range(4):
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)


def _wait_for_qt_predicate(predicate, timeout_ms=15000):
    loop = QEventLoop()
    poll = QTimer(loop)
    deadline = QTimer(loop)
    deadline.setSingleShot(True)
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    deadline.timeout.connect(loop.quit)
    poll.start(10)
    deadline.start(timeout_ms)
    if not predicate():
        loop.exec()
    poll.stop()
    deadline.stop()
    assert predicate(), "Timed out while keeping the Qt event loop active."


def _media_geometry_state(window, page, requested):
    """One read-only snapshot; no text, evidence paths or layout activation."""
    splitter = page.media_splitter
    minima = media_panel_minimum_widths(splitter)
    handles = [{"index": index, "width": splitter.handle(index).width(),
        "hidden": splitter.handle(index).isHidden(),
        "visible": splitter.handle(index).isVisible()}
        for index in range(1, splitter.count())]
    allocated = sum(size for index, size in enumerate(splitter.sizes())
        if not splitter.widget(index).isHidden())
    return {
        "requested_resolution": list(requested),
        "window_size": [window.width(), window.height()],
        "window_frame_size": [window.frameGeometry().width(), window.frameGeometry().height()],
        "device_pixel_ratio": window.devicePixelRatioF(),
        "sidebar_width": window.sidebar.width(),
        "splitter_width": splitter.width(),
        "splitter_contents_width": splitter.contentsRect().width(),
        "available_width": media_splitter_available_width(splitter),
        "allocated_visible_width": allocated,
        "unassigned_width": media_splitter_available_width(splitter) - allocated,
        "two_panel_available_width": media_splitter_available_width(splitter, (0, 1)),
        "three_panel_available_width": media_splitter_available_width(splitter, (0, 1, 2)),
        "nominal_handle_width": splitter.handleWidth(),
        "handles": handles,
        "effective_visible_handle_width": sum(handle["width"] for handle in handles if not handle["hidden"]),
        "sizes": list(splitter.sizes()), "minima": list(minima),
        "two_minima_fit": sum(minima[:2]) <= media_splitter_available_width(splitter),
        "two_panel_deficit": max(0, sum(minima[:2])
            - media_splitter_available_width(splitter, (0, 1))),
        "inspector": {"hidden": page.inspector_panel.isHidden(),
            "checked": page.inspector_toggle.isChecked(),
            "automatic": page._inspector_auto_collapsed, "manual": page._inspector_collapsed},
        "geometry_pending": page._media_layout_pending or page._media_layout_timer.isActive(),
        "allocation": dict(getattr(page, "_media_layout_outcome", {})),
        "video_viewport": [page.video_view.viewport().width(), page.video_view.viewport().height()],
    }


def _settle_media_geometry(window, page, requested):
    """Wait for stable geometry, not for passing geometry, with Qt active."""
    loop = QEventLoop()
    poll = QTimer(loop)
    deadline = QTimer(loop)
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    previous, equal_samples = None, 0

    def sample():
        nonlocal previous, equal_samples
        current = _media_geometry_state(window, page, requested)
        equal_samples = equal_samples + 1 if current == previous and not current["geometry_pending"] else 0
        previous = current
        if equal_samples >= 3:
            loop.quit()

    poll.timeout.connect(sample)
    poll.start(10)
    deadline.start(1000)
    sample()
    loop.exec()
    poll.stop()
    deadline.stop()
    current = _media_geometry_state(window, page, requested)
    current["layout_stable"] = equal_samples >= 3 and current == previous
    return current


def _media_geometry_failure(window, page, state):
    """Failure-only child constraints, deliberately excluding widget text/data."""
    aliases = {}
    for name, widget in vars(page).items():
        if isinstance(widget, QWidget):
            aliases.setdefault(id(widget), []).append(name)
    constraints = []

    def widget_record(widget, path):
        hint, minimum = widget.sizeHint(), widget.minimumSizeHint()
        constraints.append({"path": path, "type": type(widget).__name__,
            "attributes": aliases.get(id(widget), []), "object_name": widget.objectName(),
            "width": widget.width(), "minimum_width": widget.minimumWidth(),
            "maximum_width": widget.maximumWidth(),
            "size_hint": [hint.width(), hint.height()],
            "minimum_size_hint": [minimum.width(), minimum.height()],
            "horizontal_policy": widget.sizePolicy().horizontalPolicy().name,
            "explicit_hidden": widget.isHidden(), "visible": widget.isVisible(),
            "font_height": widget.fontMetrics().height()})
        if widget.layout() is not None:
            layout_record(widget.layout(), path + "/layout")

    def layout_record(layout, path):
        minimum = layout.minimumSize()
        constraints.append({"path": path, "type": type(layout).__name__,
            "minimum_size": [minimum.width(), minimum.height()]})
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item.widget() is not None:
                widget_record(item.widget(), path + f"/{index}")
            elif item.layout() is not None:
                layout_record(item.layout(), path + f"/{index}")

    for index, name in enumerate(("inventory", "viewer", "inspector")):
        widget_record(page.media_splitter.widget(index), name)
    return ("MEDIA_GEOMETRY_SNAPSHOT\n" + json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True)
        + "\nPANEL_AND_CHILD_CONSTRAINTS (no widget text/data)\n"
        + "\n".join(json.dumps(row, ensure_ascii=False, sort_keys=True) for row in constraints))


def _rect(widget, ancestor):
    return QRect(widget.mapTo(ancestor, QPoint(0, 0)), widget.size())


def _no_intersections(widgets, ancestor):
    for first, second in combinations(widgets, 2):
        assert not _rect(first, ancestor).intersects(_rect(second, ancestor)), (
            first.objectName(), second.objectName())


def _full_label(label):
    metrics = QFontMetrics(label.font())
    assert label.contentsRect().width() >= max(
        metrics.horizontalAdvance(label.text()), metrics.boundingRect(label.text()).width())
    assert label.contentsRect().height() >= metrics.height()
    assert label.parentWidget().contentsRect().contains(label.geometry())


@pytest.fixture(scope="session")
def visual_app():
    # Retain a strong reference across parametrized tests. Never quit an app
    # that may also belong to the original GUI regression suite.
    existing = QCoreApplication.instance()
    if existing is not None and not isinstance(existing, QApplication):
        raise RuntimeError("Qt widget tests require QApplication; QCoreApplication is already active.")
    return existing or QApplication([])


@pytest.fixture(params=(("es", "light"), ("es", "dark"), ("en", "light"), ("en", "dark")))
def studio(request, tmp_path, monkeypatch, visual_app):
    app = visual_app
    previous_stylesheet = app.styleSheet()
    previous_palette = QPalette(app.palette())
    previous_scheme = app.styleHints().colorScheme()
    settings = QSettings(str(tmp_path / "appearance.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(theme_module, "QSettings", lambda *_args, **_kwargs: settings)
    language = LanguageManager(settings=QSettings(
        str(tmp_path / "language.ini"), QSettings.Format.IniFormat))
    language.set_language(request.param[0])
    monkeypatch.setattr(language_module, "_manager", language)
    theme = ThemeManager(app)
    theme.apply_theme(request.param[1])
    db = tmp_path / "visual-only.db"
    cases = CaseManager(db)
    evidence = EvidenceManager(db, tmp_path / "synthetic-preserved")
    copies = WorkCopyManager(db, tmp_path / "synthetic-preserved", tmp_path / "synthetic-copies")
    container = ApplicationContainer.compose(case_factory=lambda: cases,
        evidence_factory=lambda: evidence, work_copy_factory=lambda **_: copies, pool=QThreadPool())
    window = MainWindow(theme, language, container=container)
    window.set_sidebar_collapsed(False, persist=False)
    window.resize(1366, 768)
    window.show()
    _settle(app)
    try:
        yield SimpleNamespace(app=app, window=window, language=language, theme=theme)
    finally:
        try:
            assert not window.task_runner.active_tasks
        finally:
            try:
                window.close()
                window.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                _settle(app)
            finally:
                app.setStyleSheet(previous_stylesheet)
                app.setPalette(previous_palette)
                app.styleHints().setColorScheme(previous_scheme)


def test_sidebar_full_wordmark_and_all_navigation_rows_fit(studio):
    window, app = studio.window, studio.app
    word, subtitle = window.sidebar_brand_labels
    assert word.text() == "Elowen"
    assert subtitle.text() == "FORENSIC INTELLIGENCE"
    assert not window.sidebar_logo.pixmap().isNull()
    for width, height in RESOLUTIONS:
        window.resize(width, height)
        _settle(app)
        _full_label(word)
        _full_label(subtitle)
        assert window.sidebar.width() == sidebar_expanded_width(window.sidebar,
            window.sidebar_brand_labels, window.navigation.values(),
            window.sidebar_navigation_scroll, window.sidebar_preferences)
        assert window.sidebar_navigation_scroll.horizontalScrollBar().maximum() == 0
        _no_intersections((word, subtitle, window.sidebar_toggle), window.sidebar)
        assert window.sidebar.contentsRect().contains(_rect(window.sidebar_brand_widget, window.sidebar))
        assert window.sidebar.contentsRect().contains(_rect(window.sidebar_preferences, window.sidebar))
        assert window.sidebar.contentsRect().contains(_rect(window.sidebar_footer, window.sidebar))
    assert len(window.navigation) == 14 and set(window.navigation) == set(range(14))
    assert window.navigation[13].text() == language_module.tr("nav.geospatial")
    assert window.navigation[13].isEnabled()
    scroll = window.sidebar_navigation_scroll
    assert scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
    for button in window.navigation.values():
        scroll.ensureWidgetVisible(button, 0, 0)
        _settle(app)
        assert button.text() == language_module.tr(button.property("navigationLabelKey"))
        assert not button.icon().isNull()
        assert scroll.viewport().rect().contains(_rect(button, scroll.viewport()))
        assert button.width() >= button.minimumSizeHint().width()
        assert button.height() >= QFontMetrics(button.font()).height() + 12
    window.set_sidebar_collapsed(True, persist=False)
    _settle(app)
    assert window.sidebar.width() == 76 and window.sidebar_brand_widget.isHidden()
    assert not window.compact_preferences.isHidden()
    assert window.sidebar.rect().contains(_rect(window.sidebar_logo, window.sidebar))
    assert window.sidebar.rect().contains(_rect(window.sidebar_toggle, window.sidebar))
    assert not _rect(window.sidebar_logo, window.sidebar).intersects(_rect(window.sidebar_toggle, window.sidebar))
    window.set_sidebar_collapsed(False, persist=False)
    _settle(app)
    _full_label(word)
    assert not window.theme_selector.isHidden() and not window.language_selector.isHidden()


def test_document_workspace_navigation_and_adaptive_panels(studio):
    window, app = studio.window, studio.app
    window.navigate_section(12)
    _settle(app)
    page = window.documents_page
    assert window.pages.currentWidget() is page
    assert window.current_navigation_index == 12
    assert page.heading.text() == language_module.tr("documents.title")
    assert window.navigation[12].text() == language_module.tr("nav.documents")
    splitters = page.findChildren(QSplitter)
    assert len(splitters) == 2
    upper_splitter = next(splitter for splitter in splitters
                          if splitter.orientation() == Qt.Orientation.Horizontal)
    for width, height in RESOLUTIONS:
        window.resize(width, height)
        _settle(app)
        assert page.width() > 0 and page.height() > 0
        assert page.viewer_stack.width() > 0 and page.viewer_stack.height() > 0
        assert all(splitter.width() > 0 for splitter in splitters)
        assert upper_splitter.widget(1).width() > upper_splitter.widget(0).width()
        assert upper_splitter.widget(1).width() > upper_splitter.widget(2).width()
        assert page.inventory.isVisible() and page.inspector.isVisible()
        assert page.detail_tabs.width() > 0 and page.detail_tabs.height() > 0


def test_conversation_document_route_preserves_context_and_stable_attachment_ids(
        studio, tmp_path, monkeypatch):
    import zipfile

    from elowen.core.analysis_manager import AnalysisManager
    from scripts.generate_synthetic_documents import build_fixture_files

    window, app = studio.window, studio.app
    case_id = window.manager.create_case(case_number=f"DOC-NAV-{uuid.uuid4().hex[:8]}",
        name="Synthetic document navigation", investigator="Synthetic operator",
        analysis_date="2026-12-08", description="Synthetic-only navigation regression")
    window.active_case_id = case_id
    files = build_fixture_files()
    names = {
        "DOC-20261208-WA0040.docx": files["documents/contract.docx"],
        "DOC-20261208-WA0039.pdf": files["documents/report.pdf"],
        "Inventory.xlsx": files["documents/inventory.xlsx"],
        "Presentation.pptx": files["documents/slides.pptx"],
        "Notes.txt": files["documents/notes.txt"],
        "Records.csv": files["documents/records.csv"],
        "Damaged.pdf": files["documents/damaged.pdf"],
        "Encrypted.pdf": files["documents/encrypted.pdf"],
        "Unsupported.pdf": b"synthetic content without a supported document signature",
        "left/shared.pdf": files["left/shared.pdf"],
        "right/shared.pdf": files["right/shared.pdf"],
    }
    archive_path = tmp_path / "document-navigation-synthetic.zip"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("chat.txt", (
            "08/12/2026, 10:00 - Synthetic operator: DOC-20261208-WA0040.docx (archivo adjunto)\n"
            "08/12/2026, 10:01 - Synthetic operator: DOC-20261208-WA0039.pdf (archivo adjunto)\n"
            "08/12/2026, 10:02 - Synthetic operator: absent.pdf (archivo adjunto)\n"
            "08/12/2026, 10:03 - Synthetic operator: shared.pdf (archivo adjunto)\n"
        ))
        for member_name, payload in names.items():
            archive.writestr(member_name, payload)
    evidence = window.evidence_manager.import_evidence(case_id, archive_path, "Synthetic operator")
    copy = window.work_copy_manager.create_work_copy(evidence["id"], "Synthetic operator")
    analysis = AnalysisManager(window.manager.db_path, window.evidence_manager.storage_dir,
        window.work_copy_manager.storage_dir).analyze(evidence["id"], copy["id"],
        actor="Synthetic operator", date_format="DMY")
    inventory = window.container.multimedia_service.list_analysis_attachments(case_id=case_id,
        evidence_id=evidence["id"], work_copy_id=copy["id"],
        analysis_id=analysis["analysis_id"])
    record = next(item for item in inventory if item.original_name == "DOC-20261208-WA0040.docx")
    reference = next(item for item in record.references if item.message_id)
    context = {"case_id": case_id, "evidence_id": evidence["id"],
        "work_copy_id": copy["id"], "analysis_id": analysis["analysis_id"],
        "conversation_id": reference.conversation_id, "message_id": reference.message_id}

    # Load the real case and select its persisted WhatsApp message as an investigator would.
    window.refresh_forensic_pages()
    window.navigate_section(4)
    assert window.analysis_page.select_message_reference(context)
    window.analysis_page.open_documents_button.click()
    page = window.documents_page
    assert window.pages.currentWidget() is page
    assert page.get_context()["case_id"] == case_id
    assert page.get_context()["evidence_id"] == evidence["id"]
    assert page.get_context()["work_copy_id"] == copy["id"]
    assert page.get_context()["analysis_id"] == analysis["analysis_id"]
    assert page.inventory.rowCount() == len(names)
    assert page._selected_attachment_id == record.attachment_id
    case_contexts = [(type(candidate).__name__, case_id, type(case_id).__name__,
                      candidate.get_context().get("case_id"),
                      type(candidate.get_context().get("case_id")).__name__)
                     for candidate in window._context_pages]
    assert all(actual == case_id for _page, case_id, _expected_type, actual, _actual_type
               in case_contexts), (
        "case_id by page (class, expected, expected_type, actual, actual_type): "
        f"{case_contexts!r}")
    selected_row = next(row for row in range(page.inventory.rowCount())
                        if page.inventory.item(row, 0).data(Qt.ItemDataRole.UserRole)
                        == record.attachment_id)
    assert page.inventory.item(selected_row, 0).data(Qt.ItemDataRole.UserRole) == record.attachment_id
    assert window.investigation_context.current.analysis_id == analysis["analysis_id"]

    # References remain separate from the physical inventory: exact, missing and ambiguous.
    references = [reference for item in inventory for reference in item.references]
    assert any(ref.declared_name == "DOC-20261208-WA0040.docx"
               and ref.match_status == "EXACT_NAME_MATCH" for ref in references)
    assert any(ref.declared_name == "DOC-20261208-WA0039.pdf"
               and ref.match_status == "EXACT_NAME_MATCH" for ref in references)
    assert record.availability == "AVAILABLE" and record.sha256
    unresolved = window.container.document_service.list_unresolved_references(
        window.investigation_context.current)
    assert any(row["declared_name"] == "absent.pdf"
               and row["match_status"] == "REFERENCED_MISSING" for row in unresolved)
    assert sum(row["declared_name"] == "shared.pdf"
               and row["match_status"] == "AMBIGUOUS_MATCH" for row in unresolved) == 2
    assert not any(item.original_name == "absent.pdf" for item in inventory)
    displayed_matches = {page.references.item(row, 1).text()
                         for row in range(page.references.rowCount())}
    assert language_module.tr("documents.match.exact") in displayed_matches
    assert language_module.tr("documents.match.missing") in displayed_matches
    assert language_module.tr("documents.match.ambiguous") in displayed_matches

    # Direct sidebar navigation reuses the shared snapshot and refreshes the same inventory.
    snapshot = window.investigation_context.current
    window.navigation[12].click()
    _settle(app)
    assert window.navigation[12].isChecked()
    assert sum(button.isChecked() for button in window.navigation.values()) == 1
    assert page.get_context()["evidence_id"] == snapshot.evidence_id
    assert page.get_context()["work_copy_id"] == snapshot.work_copy_id
    assert page.get_context()["analysis_id"] == snapshot.analysis_id
    assert window.investigation_context.current == snapshot
    assert page.inventory.rowCount() == len(names)

    # Exercise the six viewers through inventory selection, explicit verified analysis,
    # and append-only history recovery while the Qt event loop remains responsive.
    monkeypatch.setattr(QInputDialog, "getText",
        lambda *_args, **_kwargs: ("Synthetic operator", True))
    expected_views = {
        "DOC-20261208-WA0039.pdf": (0, "Synthetic PDF document text"),
        "DOC-20261208-WA0040.docx": (1, "Synthetic DOCX paragraph."),
        "Inventory.xlsx": (2, "synthetic sample"),
        "Presentation.pptx": (3, "Synthetic PPTX slide text"),
        "Notes.txt": (4, "Synthetic TXT document."),
        "Records.csv": (5, "synthetic"),
        "Damaged.pdf": (0, language_module.tr("documents.status.damaged")),
        "Encrypted.pdf": (0, language_module.tr("documents.status.encrypted")),
        "Unsupported.pdf": (4, language_module.tr("documents.status.unsupported")),
    }
    for name, (expected_index, expected_text) in expected_views.items():
        item = next(item for item in inventory if item.original_name == name)
        assert page.select_attachments((item.attachment_id,))
        assert language_module.tr("documents.select_analyze") in page.state.text()
        page.inspect_selected()
        _wait_for_qt_predicate(lambda: page._active_operation_id is None)
        assert page.viewer_stack.currentIndex() == expected_index
        if expected_index == 0:
            pixmap = page.pdf_image.pixmap()
            if name in {"Damaged.pdf", "Encrypted.pdf"}:
                assert pixmap is None or pixmap.isNull()
                assert expected_text in page.pdf_image.text()
            else:
                assert pixmap is not None and not pixmap.isNull()
                assert pixmap.toImage().pixelColor(0, 0).name() == "#ffffff"
                assert expected_text in page.extracted.toPlainText()
        else:
            view = page.viewer_stack.widget(expected_index)
            assert expected_text in view.toPlainText()
        assert page.history.count() > 0
        status_key = (f"documents.status.{name.rsplit('.', 1)[0].casefold()}"
                      if name in {"Damaged.pdf", "Encrypted.pdf"}
                      else "documents.status.unsupported" if name == "Unsupported.pdf"
                      else "documents.status.analyzed")
        assert language_module.tr(status_key) in page.history.itemText(0)
        page.history.setCurrentIndex(0)
        if expected_index == 0:
            if name in {"Damaged.pdf", "Encrypted.pdf"}:
                assert expected_text in page.pdf_image.text()
            else:
                historical_pixmap = page.pdf_image.pixmap()
                assert historical_pixmap is not None and not historical_pixmap.isNull()
                assert historical_pixmap.toImage().pixelColor(0, 0).name() == "#ffffff"
        else:
            assert expected_text in page.viewer_stack.widget(expected_index).toPlainText()

    current = window.investigation_context.current
    invalid = {**context, "attachment_ids": ("synthetic-missing-attachment-id",)}
    assert not window.open_documents_from_message(invalid)
    assert window.investigation_context.current.analysis_id == current.analysis_id
    assert page.get_context()["analysis_id"] == analysis["analysis_id"]


def test_eie_two_columns_labels_and_controls_do_not_overlap(studio):
    window, app = studio.window, studio.app
    window.navigate_section(9)
    page = window.intelligence_page
    expected = (("intelligence.case", page.case_box, 0, 0),
        ("intelligence.analysis", page.analysis_box, 0, 1),
        ("intelligence.operator", page.actor_edit, 1, 0),
        ("intelligence.keywords", page.keyword_edit, 1, 1),
        ("intelligence.activity_threshold", page.threshold, 2, 0),
        ("intelligence.conversation_scope", page.conversation_box, 2, 1))
    for width, height in RESOLUTIONS:
        window.resize(width, height)
        _settle(app)
        for key, control, row, column in expected:
            field = page.configuration_fields[key]
            assert page.configuration_grid.itemAtPosition(row, column).widget() is field
            assert field.control is control and field.label.buddy() is control
            assert field.rect().contains(field.label.geometry())
            assert field.rect().contains(control.geometry())
            required = field.label.heightForWidth(field.label.width())
            assert field.label.height() >= max(QFontMetrics(field.label.font()).height(), required)
            assert control.y() - field.label.geometry().bottom() >= 4
            assert control.height() >= QFontMetrics(control.font()).height() + 10
            page.configuration_scroll.ensureWidgetVisible(field, 0, 0)
            _settle(app)
        fields = tuple(page.configuration_fields.values())
        _no_intersections(fields, page.configuration_scroll.widget())
        _no_intersections((page.intelligence_run_box, page.run_button, page.cancel_button, page.progress), page)
        assert page.configuration_grid.horizontalSpacing() >= 16
        assert page.configuration_grid.verticalSpacing() >= 8
        assert not _rect(page.execution_section, page).intersects(_rect(page.tabs, page))
    assert not page.runner.active_tasks


def test_advanced_rules_and_spinbox_subcontrols_are_readable(studio):
    window, app = studio.window, studio.app
    window.navigate_section(9)
    page = window.intelligence_page
    assert (page.threshold.minimum(), page.threshold.maximum(), page.threshold.value()) == (2, 10000, 25)
    assert (page.perceptual_distance.minimum(), page.perceptual_distance.maximum(), page.perceptual_distance.value()) == (0, 16, 4)
    page.advanced_section.set_expanded(True)
    _settle(app)
    for spin in (page.threshold, page.perceptual_distance):
        page.configuration_scroll.ensureWidgetVisible(spin, 0, 0)
        for enabled in (True, False):
            spin.setEnabled(enabled)
            _settle(app)
            option = QStyleOptionSpinBox()
            spin.initStyleOption(option)
            rectangles = [spin.style().subControlRect(QStyle.ComplexControl.CC_SpinBox,
                option, subcontrol, spin) for subcontrol in (
                QStyle.SubControl.SC_SpinBoxUp, QStyle.SubControl.SC_SpinBoxDown,
                QStyle.SubControl.SC_SpinBoxEditField)]
            up, down, edit = rectangles
            assert all(spin.rect().contains(rect) for rect in rectangles)
            assert up.width() >= 9 and down.width() >= 9
            assert up.height() >= 6 and down.height() >= 6
            assert not up.intersects(down)
            # Some QStyleSheetStyle builds setRight(button.x()), although
            # QRect's right edge is inclusive. Only that exact shared border is
            # legitimate; the actual editable content must never overlap.
            for button in (up, down):
                shared = edit.intersected(button)
                if not shared.isEmpty():
                    assert shared.width() == 1
                    assert (edit.right() == button.left() == shared.left()
                        or edit.left() == button.right() == shared.right())
            editor = spin.lineEdit()
            assert editor.textMargins().left() >= 2 and editor.textMargins().right() >= 2
            assert editor.minimumHeight() <= edit.height()
            content = editor.contentsRect().marginsRemoved(editor.textMargins())
            content = QRect(editor.mapTo(spin, content.topLeft()), content.size())
            assert spin.rect().contains(content)
            assert not content.intersects(up) and not content.intersects(down)
            assert content.width() >= QFontMetrics(editor.font()).horizontalAdvance(str(spin.maximum()))
            assert content.height() >= QFontMetrics(editor.font()).height()
            assert edit.width() >= QFontMetrics(spin.font()).horizontalAdvance(str(spin.maximum()))
            assert edit.height() >= QFontMetrics(spin.font()).height()
        spin.setEnabled(True)
    rules = page.rules_list
    page.configuration_scroll.ensureWidgetVisible(rules, 0, 0)
    assert rules.count() == len(RULES)
    for index, rule_id in enumerate(sorted(RULES)):
        item = rules.item(index)
        assert item.data(Qt.ItemDataRole.UserRole) == rule_id
        assert item.checkState() == Qt.CheckState.Checked
        rules.scrollToItem(item)
        _settle(app)
        rect = rules.visualItemRect(item)
        assert rect.height() >= QFontMetrics(rules.font()).height()
        assert rules.viewport().rect().contains(rect)
    assert not page.runner.active_tasks


def test_configuration_foldouts_preserve_controls_and_values(studio):
    window, app = studio.window, studio.app
    window.navigate_section(9)
    page = window.intelligence_page
    controls = tuple(field.control for field in page.configuration_fields.values())
    page.actor_edit.setText("Synthetic visual operator")
    page.keyword_edit.setText("synthetic, fixture")
    page.advanced_section.set_expanded(True)
    _settle(app)
    expanded_minimum = page.configuration_scroll.widget().minimumSizeHint().height()
    page.advanced_section.set_expanded(False)
    _settle(app)
    assert page.configuration_scroll.widget().minimumSizeHint().height() < expanded_minimum
    before = page.configuration_section.height()
    page.configuration_section.set_expanded(False)
    _settle(app)
    assert page.configuration_section.content.isHidden()
    assert page.configuration_section.height() < before
    assert page.configuration_section.height() <= page.configuration_section.toggle.height() + 4
    assert not page.run_button.isHidden() and page.run_button.isVisible()
    assert page.intelligence_run_box.isVisible() and page.progress.isVisible()
    page.configuration_section.set_expanded(True)
    page.advanced_section.set_expanded(True)
    _settle(app)
    assert tuple(field.control for field in page.configuration_fields.values()) == controls
    assert page.actor_edit.text() == "Synthetic visual operator"
    assert page.keyword_edit.text() == "synthetic, fixture"
    assert page.threshold.value() == 25 and page.perceptual_distance.value() == 4
    assert not page.runner.active_tasks


def test_table_headers_have_measured_widths_and_manual_scrolling(studio):
    window, app = studio.window, studio.app
    page = window.intelligence_page
    for navigation, table, columns in ((9, page.findings_table, 5), (6, page.media_table, 4)):
        window.navigate_section(navigation)
        _settle(app)
        header = table.horizontalHeader()
        assert table.columnCount() == columns
        metrics = QFontMetrics(header.font())
        assert header.height() >= metrics.height() + 12
        for column in range(columns):
            text = table.horizontalHeaderItem(column).text()
            assert header.sectionSize(column) >= metrics.horizontalAdvance(text) + 24
            assert header.sectionResizeMode(column) == QHeaderView.ResizeMode.Interactive
            previous = header.sectionSize(column)
            header.resizeSection(column, previous + 16)
            assert header.sectionSize(column) == previous + 16
        _settle(app)
        if header.length() > table.viewport().width():
            assert table.horizontalScrollBar().maximum() > 0
    assert page.media_table.horizontalHeaderItem(0).text() == language_module.tr("analysis.file")
    assert page.media_table.horizontalHeaderItem(3).text() == language_module.tr("analysis.availability")
    assert page.findings_table.horizontalHeaderItem(4).text() == language_module.tr("studio.associated_evidences")


def test_multimedia_layout_prioritizes_viewport_without_decoding_or_autoplay(studio):
    window, app = studio.window, studio.app
    window.navigate_section(6)
    page = window.intelligence_page
    assert page.media_context_tabs.isHidden()
    assert page.video_frame_gallery.isHidden() and not page.video_gallery_toggle.isChecked()
    assert page.media_summary.isHidden() and not page.media_summary_toggle.isChecked()
    assert not page.execution_section.toggle.isHidden()
    page.media_viewer_stack.setCurrentWidget(page.video_controls)
    page.audio_device_panel.show()
    for width, height in RESOLUTIONS:
        window.resize(width, height)
        page._ensure_media_layout(prefer_proportions=True)
        state = _settle_media_geometry(window, page, (width, height))
        assert state["layout_stable"], _media_geometry_failure(window, page, state)
        sizes, minima = state["sizes"], state["minima"]
        assert state["allocated_visible_width"] == state["available_width"], _media_geometry_failure(window, page, state)
        available = state["three_panel_available_width"]
        if available >= sum(minima):
            assert all(size >= minimum for size, minimum in zip(sizes, minima)), _media_geometry_failure(window, page, state)
            assert page.inspector_toggle.isChecked() and not page.inspector_panel.isHidden(), _media_geometry_failure(window, page, state)
            assert not page._inspector_auto_collapsed, _media_geometry_failure(window, page, state)
        else:
            # A folded inspector is not a 104 px "visible" inspector. Require
            # an explicit responsive state, useful remaining panes and recovery.
            assert page._inspector_auto_collapsed and not page._inspector_collapsed, _media_geometry_failure(window, page, state)
            assert not page.inspector_toggle.isChecked() and page.inspector_panel.isHidden(), _media_geometry_failure(window, page, state)
            assert sizes[2] == 0, _media_geometry_failure(window, page, state)
            assert state["two_minima_fit"], _media_geometry_failure(window, page, state)
            assert all(size >= minimum for size, minimum in zip(sizes[:2], minima[:2])), _media_geometry_failure(window, page, state)
        assert sizes[0] >= 200, _media_geometry_failure(window, page, state)
        assert sizes[1] >= int(sum(sizes) * 0.47), _media_geometry_failure(window, page, state)
        viewport = page.video_view.viewport().size()
        assert viewport.width() >= 320 and viewport.height() >= 200, _media_geometry_failure(window, page, state)
        assert window.size().width() == width and window.size().height() == height, _media_geometry_failure(window, page, state)
        before = (page.size(), page.video_view.size(), page.media_splitter.sizes())
        for image_width, image_height in ((320, 180), (180, 320)):
            image = QImage(image_width, image_height, QImage.Format.Format_RGB32)
            image.fill(0xff335577)
            page._video_current_pixmap = QPixmap.fromImage(image)
            page._render_video_pixmap()
            _settle(app)
            assert not page.video_item.pixmap().isNull()
            assert (page.size(), page.video_view.size(), page.media_splitter.sizes()) == before, _media_geometry_failure(window, page, _media_geometry_state(window, page, (width, height)))
    window.resize(1920, 1080)
    page._ensure_media_layout(prefer_proportions=True)
    state = _settle_media_geometry(window, page, (1920, 1080))
    assert state["layout_stable"], _media_geometry_failure(window, page, state)
    assert page.inspector_toggle.isChecked() and not page.inspector_panel.isHidden(), _media_geometry_failure(window, page, state)
    assert not page._inspector_auto_collapsed and page.media_splitter.sizes()[2] >= 190, _media_geometry_failure(window, page, state)
    # Synthetic constraint example (not a measurement of the user's device):
    # nominal 25/50/25 is infeasible if the native viewer requires 538 px.
    assert allocate_panel_sizes(856, (200, 538, 190), (1, 2, 1)) is None
    allocation = allocate_panel_sizes(960, (200, 538, 190), (1, 2, 1))
    assert sum(allocation) == 960
    assert all(size >= minimum for size, minimum in zip(allocation, (200, 538, 190)))
    assert not page._video_timer.isActive() and page._video_audio_sink is None
    assert page._audio_sink is None and not page.runner.active_tasks
    # Foldouts keep the in-memory content/display ID. Source provenance is
    # covered separately by the unchanged service/forensic regression suite.
    page.media_viewer_stack.setCurrentWidget(page.image_controls)
    page.audio_device_panel.hide()
    image = QImage(120, 80, QImage.Format.Format_RGB32)
    image.fill(0xff335577)
    page._preview_pixmap = QPixmap.fromImage(image)
    page._preview_attachment_id = "synthetic-visual-image"
    page._image_fit_mode = False
    page._set_image_item_from_source()
    page._rotate_image(90)
    source = page._preview_pixmap.toImage()
    page.media_context_toggle.setChecked(True)
    _settle(app)
    page.media_context_toggle.setChecked(False)
    page.inspector_toggle.setChecked(False)
    _settle(app)
    assert page._inspector_collapsed and not page._inspector_auto_collapsed
    window.resize(1600, 900)
    state = _settle_media_geometry(window, page, (1600, 900))
    assert state["layout_stable"], _media_geometry_failure(window, page, state)
    assert page.inspector_panel.isHidden() and not page.inspector_toggle.isChecked(), _media_geometry_failure(window, page, state)
    page.inspector_toggle.setChecked(True)
    state = _settle_media_geometry(window, page, (1600, 900))
    assert state["layout_stable"], _media_geometry_failure(window, page, state)
    assert page.inspector_toggle.isChecked() and not page.inspector_panel.isHidden(), _media_geometry_failure(window, page, state)
    assert page._preview_attachment_id == "synthetic-visual-image"
    assert page._preview_pixmap.toImage() == source and page._preview_rotation == 90
    assert not page.preview_item.pixmap().isNull()
    assert page._audio_sink is None and page._video_audio_sink is None
    assert not page.runner.active_tasks


def test_theme_and_language_changes_keep_visual_controls_accessible(studio):
    window, app = studio.window, studio.app
    next_theme = "dark" if studio.theme.current_theme == "light" else "light"
    window.theme_selector.setCurrentIndex(window.theme_selector.findData(next_theme))
    _settle(app)
    assert studio.theme.current_theme == next_theme
    _full_label(window.sidebar_brand_labels[0])
    next_language = "en" if studio.language.current_language == "es" else "es"
    window.language_selector.setCurrentIndex(window.language_selector.findData(next_language))
    _settle(app)
    assert studio.language.current_language == next_language
    window.navigate_section(9)
    _settle(app)
    page = window.intelligence_page
    assert page.configuration_section.toggle.text() == language_module.tr("studio.eie_configuration")
    assert page.advanced_section.toggle.text() == language_module.tr("studio.eie_advanced")
    assert len(page.configuration_fields) == 6 and len(window.navigation) == 14
    _full_label(window.sidebar_brand_labels[0])
    assert not window.task_runner.active_tasks


@pytest.mark.parametrize("text_scale", (1.0, 1.25, 1.5))
def test_scaled_font_metrics_do_not_clip_brand_or_field_labels(studio, text_scale):
    # A font-size stress test, not a claim of actual Windows DPI acceptance.
    app, window = studio.app, studio.window
    app.setStyleSheet(app.styleSheet() + (
        f"\nQWidget {{ font-size: {round(13 * text_scale)}px; }}"
        f"\nQLabel#brand {{ font-size: {round(30 * text_scale)}px; }}"
        f"\nQLabel#brandSubtitle {{ font-size: {round(9 * text_scale)}px; }}"))
    window.rebuild_translated_interface()
    window.set_sidebar_collapsed(False, persist=False)
    window.resize(1280, 720)
    window.navigate_section(9)
    apply_readable_control_metrics(window)
    _settle(app)
    assert window.sidebar_brand_labels[0].font().pixelSize() == round(30 * text_scale)
    assert window.sidebar_brand_labels[1].font().pixelSize() == round(9 * text_scale)
    _full_label(window.sidebar_brand_labels[0])
    _full_label(window.sidebar_brand_labels[1])
    page = window.intelligence_page
    for field in page.configuration_fields.values():
        label, control = field.label, field.control
        assert label.height() >= max(QFontMetrics(label.font()).height(), label.heightForWidth(label.width()))
        assert not label.geometry().intersects(control.geometry())
        assert control.height() >= QFontMetrics(control.font()).height() + 10
    _no_intersections(tuple(page.configuration_fields.values()), page.configuration_scroll.widget())
    assert not page.runner.active_tasks
