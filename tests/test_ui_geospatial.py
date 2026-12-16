"""Offline map and shared-context navigation regressions using synthetic state."""

import threading
import zipfile

from PySide6.QtCore import QCoreApplication, QEvent, QRectF, QSettings, QThreadPool, Qt, QElapsedTimer
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QAbstractItemView, QGraphicsScene, QStyleOptionGraphicsItem
from PySide6.QtTest import QTest

import elowen.ui.language_manager as language_module
import elowen.ui.theme_manager as theme_module
from elowen.application.container import ApplicationContainer
from elowen.core.case_manager import CaseManager
from elowen.core.analysis_manager import AnalysisManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.domain.contracts import InvestigationContext
from elowen.domain.geospatial import GeospatialObservation
from elowen.analysis.cartography import CartographyLayer, MapFeature, NaturalEarthData
from elowen.ui.geospatial_page import GeospatialPage, OfflineMapView, _VectorLayerItem
import elowen.ui.geospatial_page as geospatial_ui
from elowen.ui.language_manager import LanguageManager
from elowen.ui.main_window import MainWindow
from elowen.ui.theme_manager import ThemeManager


class _Service:
    pass


def _wait_for(app, predicate, timeout_ms=30_000):
    timer = QElapsedTimer(); timer.start()
    while timer.elapsed() < timeout_ms:
        app.processEvents()
        if predicate():
            return True
        QTest.qWait(10)
    app.processEvents()
    return predicate()


def _observation(observation_id, latitude, longitude, status="SHARED_LOCATION"):
    return GeospatialObservation(observation_id=observation_id, case_id="4",
        evidence_id="evidence-synthetic", work_copy_id="copy-synthetic",
        analysis_id="analysis-synthetic", intelligence_run_id="run-synthetic",
        observation_type="COORDINATE_TEXT", location_status=status,
        latitude=latitude, longitude=longitude, value_original="Synthetic coordinate",
        message_id="message-synthetic", conversation_id="conversation-synthetic",
        source_reference_id="source-synthetic", source_name="chat.txt",
        source_sha256="a" * 64, timestamp_original="08/12/2026 09:15",
        participant_label="Persona sintética")


def test_offline_map_renders_only_geographically_valid_observation_markers(qapplication):
    map_view = OfflineMapView()
    map_view.set_observations((_observation("valid", 19.4, -99.1),))
    markers = [item for item in map_view._scene.items() if hasattr(item, "observation")]
    assert len(markers) == 1
    assert markers[0].data(Qt.ItemDataRole.UserRole) == "valid"
    map_view.set_theme("dark")
    assert len([item for item in map_view._scene.items() if hasattr(item, "observation")]) == 1
    map_view.close(); map_view.deleteLater(); qapplication.processEvents()


def test_offline_map_groups_coincident_points_without_discarding_observations(qapplication):
    map_view = OfflineMapView()
    first = _observation("observation-a", 19.4, -99.1)
    second = _observation("observation-b", 19.4, -99.1)
    distinct = _observation("observation-c", 20.0, -99.1)
    map_view.set_observations((first, second, distinct))
    markers = [item for item in map_view._scene.items() if hasattr(item, "observations")]
    assert len(markers) == 2
    grouped = next(item for item in markers if len(item.observations) == 2)
    assert {item.observation_id for item in grouped.observations} == {"observation-a", "observation-b"}
    assert len(map_view._observations) == 3
    assert "2" in grouped.toolTip()
    single_selections = []; group_selections = []
    map_view.marker_selected.connect(single_selections.append)
    map_view.marker_group_selected.connect(group_selections.append)
    grouped.setSelected(True)
    assert single_selections == []
    assert set(group_selections[-1]) == {"observation-a", "observation-b"}
    initial_scale = map_view.transform().m11()
    map_view.zoom_in()
    assert map_view.transform().m11() > initial_scale
    map_view.reset_view()
    assert map_view.transform().m11() <= initial_scale * 1.05
    map_view.close(); map_view.deleteLater(); qapplication.processEvents()


def test_offline_map_loads_real_local_layers_and_keeps_observation_markers(qapplication):
    map_view = OfflineMapView()
    map_view.set_observations((_observation("synthetic-map-marker", 19.432608, -99.133209),))
    map_view.show()
    assert _wait_for(qapplication, lambda: map_view._cartography_status != "loading", timeout_ms=120_000)
    assert map_view._cartography is not None, map_view._cartography_error
    vector_items = [item for item in map_view._scene.items() if isinstance(item, _VectorLayerItem)]
    assert {item.kind for item in vector_items} == {"countries", "provinces", "places"}
    markers = [item for item in map_view._scene.items() if hasattr(item, "observations")]
    assert len(markers) == 1
    assert markers[0].observations[0].observation_id == "synthetic-map-marker"
    fitted_scale = map_view.transform().m11()
    assert map_view.focus_observation("synthetic-map-marker") is True
    assert map_view.transform().m11() > fitted_scale
    map_view.zoom_in()
    assert map_view.transform().m11() > 0
    map_view.reset_view()
    map_view.close(); map_view.deleteLater(); qapplication.processEvents()


def test_vector_layer_spatial_query_and_path_batches_run_off_gui_thread(qapplication, monkeypatch):
    main_thread = threading.get_ident()
    query_threads = []
    simplify_threads = []
    feature = MapFeature("Synthetic", "Sintetico", (0.0, 0.0, 2.0, 1.0),
        (((0.0, 0.0), (1.0, 1.0), (2.0, 0.0), (0.0, 0.0)),))

    class RecordingLayer(CartographyLayer):
        def query(self, bounds):
            query_threads.append(threading.get_ident())
            return tuple(range(len(self.features)))

    layer = RecordingLayer(features=(feature,) * 97, grid={}, grid_reference_count=0)
    original_simplify = geospatial_ui.simplify_coordinates

    def record_simplification(points, tolerance):
        simplify_threads.append(threading.get_ident())
        return original_simplify(points, tolerance)

    monkeypatch.setattr(geospatial_ui, "simplify_coordinates", record_simplification)
    item = _VectorLayerItem(layer, "countries", "light", "en")
    scene = QGraphicsScene(); scene.addItem(item)
    option = QStyleOptionGraphicsItem(); option.exposedRect = QRectF(0, 0, 1200, 580)
    image = QImage(1200, 580, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    item.paint(painter, option)
    painter.end()

    assert all(thread_id != main_thread for thread_id in query_threads)
    assert _wait_for(qapplication, lambda: item._render_complete, timeout_ms=30_000)
    assert query_threads and all(thread_id != main_thread for thread_id in query_threads)
    assert simplify_threads and all(thread_id != main_thread for thread_id in simplify_threads)
    assert len(item._render_chunks) == 3

    query_count = len(query_threads)
    painter.begin(image); item.paint(painter, option); painter.end()
    assert len(query_threads) == query_count
    scene.clear(); qapplication.processEvents()


def test_observation_filter_theme_and_language_reuse_static_vector_layers(qapplication):
    layer = CartographyLayer(features=(), grid={}, grid_reference_count=0)
    view = OfflineMapView()
    view._cartography_loaded(NaturalEarthData(layer, layer, layer), "")
    original_items = tuple(view._vector_items)
    assert len(original_items) == 3

    view.set_observations((_observation("one", 19.4, -99.1),))
    view.set_observations((_observation("two", 20.0, -100.0),))
    view.set_theme("dark")
    view.set_language()
    assert tuple(view._vector_items) == original_items
    assert all(item._render_key is None for item in original_items)
    view.close(); view.deleteLater(); qapplication.processEvents()


def test_geospatial_result_tables_are_read_only_and_keep_selection_ids(qapplication):
    from elowen.application.operation_coordinator import OperationCoordinator
    from PySide6.QtCore import QThreadPool

    page = GeospatialPage(_Service(), OperationCoordinator(pool=QThreadPool()))
    record = _observation("stable-observation-id", 19.4, -99.1)
    page._records[record.observation_id] = record
    page._render_records((record,))
    for table in (page.inventory, page.timeline):
        assert table.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
        item = table.item(0, 0)
        assert not (item.flags() & Qt.ItemFlag.ItemIsEditable)
        assert item.data(Qt.ItemDataRole.UserRole) == record.observation_id
    page.close(); page.deleteLater(); qapplication.processEvents()


def test_geospatial_page_keeps_stable_observation_ids_and_clears_results_on_context_change(qapplication):
    from PySide6.QtCore import QThreadPool
    from elowen.application.operation_coordinator import OperationCoordinator

    page = GeospatialPage(_Service(), OperationCoordinator(pool=QThreadPool()))
    context = InvestigationContext(case_id="4", evidence_id="evidence-synthetic",
        work_copy_id="copy-synthetic", analysis_id="analysis-synthetic",
        intelligence_run_id="run-synthetic")
    page.apply_context(context.as_dict())
    record = _observation("stable-observation", 19.4, -99.1)
    page._records[record.observation_id] = record
    page._selected_id = record.observation_id
    emitted = []
    page.message_reference_requested.connect(emitted.append)
    page._open_message()
    assert emitted[0]["message_id"] == "message-synthetic"
    assert emitted[0]["conversation_id"] == "conversation-synthetic"
    assert page.get_context()["intelligence_run_id"] == "run-synthetic"

    page.apply_context({**context.as_dict(), "analysis_id": "different-analysis",
        "intelligence_run_id": "different-run"})
    assert page._records == {}
    assert page._selected_id is None
    page.close(); page.deleteLater(); qapplication.processEvents()


def test_main_window_direct_geospatial_navigation_preserves_shared_run_context(
        qapplication, tmp_path, monkeypatch):
    appearance = QSettings(str(tmp_path / "appearance.ini"), QSettings.Format.IniFormat)
    language_settings = QSettings(str(tmp_path / "language.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(theme_module, "QSettings", lambda *_args, **_kwargs: appearance)
    language = LanguageManager(settings=language_settings)
    monkeypatch.setattr(language_module, "_manager", language)
    theme = ThemeManager(qapplication)
    database = tmp_path / "geospatial-navigation.db"
    cases = CaseManager(database)
    case_id = cases.create_case(case_number="GEO-SYNTHETIC", name="Synthetic location review",
        investigator="Tester", analysis_date="2026-12-08", description="Synthetic only")
    evidence = EvidenceManager(database, tmp_path / "preserved")
    copies = WorkCopyManager(database, tmp_path / "preserved", tmp_path / "copies")
    container = ApplicationContainer.compose(case_factory=lambda: cases,
        evidence_factory=lambda: evidence, work_copy_factory=lambda **_: copies,
        pool=QThreadPool())
    window = MainWindow(theme, language, container=container)
    snapshot = window.investigation_context.set(case_id=str(case_id),
        evidence_id="evidence-synthetic", work_copy_id="copy-synthetic",
        analysis_id="analysis-synthetic", intelligence_run_id="run-synthetic")
    window.active_case_id = case_id
    window.navigate_section(13)
    assert window.pages.currentWidget() is window.geospatial_page
    assert window.navigation[13].isChecked()
    assert window.geospatial_page.get_context()["case_id"] == case_id
    assert window.geospatial_page.get_context()["evidence_id"] == snapshot.evidence_id
    assert window.geospatial_page.get_context()["work_copy_id"] == snapshot.work_copy_id
    assert window.geospatial_page.get_context()["analysis_id"] == snapshot.analysis_id
    assert window.geospatial_page.get_context()["intelligence_run_id"] == snapshot.intelligence_run_id

    source = GeospatialObservation(observation_id="gps-observation", case_id=str(case_id),
        evidence_id="evidence-synthetic", work_copy_id="copy-synthetic",
        analysis_id="analysis-synthetic", intelligence_run_id="run-synthetic",
        observation_type="EXIF_GPS", location_status="DECLARED_METADATA",
        latitude=19.4, longitude=-99.1, value_original="Synthetic EXIF GPS",
        attachment_id="attachment-synthetic", attachment_sha256="b" * 64)
    window.geospatial_page._records[source.observation_id] = source
    window.geospatial_page._selected_id = source.observation_id
    routed = []
    monkeypatch.setattr(window.intelligence_page, "open_media_from_analysis",
        lambda case, analysis, attachments, intelligence_run_id=None: routed.append(
            (case, analysis, attachments, intelligence_run_id)) or True)
    window.geospatial_page._open_attachment()
    assert routed == [(case_id, "analysis-synthetic", ("attachment-synthetic",), "run-synthetic")]
    assert window.investigation_context.current.evidence_id == "evidence-synthetic"
    assert window.investigation_context.current.work_copy_id == "copy-synthetic"
    assert window.investigation_context.current.analysis_id == "analysis-synthetic"
    assert window.investigation_context.current.intelligence_run_id == "run-synthetic"
    window.close(); window.deleteLater(); qapplication.processEvents()


def test_real_navigation_runs_eie_selects_persisted_scope_and_loads_verified_locations(
        qapplication, tmp_path, monkeypatch, request):
    appearance = QSettings(str(tmp_path / "appearance-eie.ini"), QSettings.Format.IniFormat)
    language_settings = QSettings(str(tmp_path / "language-eie.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(theme_module, "QSettings", lambda *_args, **_kwargs: appearance)
    language = LanguageManager(settings=language_settings)
    monkeypatch.setattr(language_module, "_manager", language)
    theme = ThemeManager(qapplication)

    database = tmp_path / "global-eie-context.db"
    cases = CaseManager(database)
    case_id = cases.create_case(case_number="EIE-GEO-SYNTHETIC", name="Synthetic GPS case",
        investigator="Synthetic examiner", analysis_date="2026-12-08", description="Synthetic only")
    preserved = tmp_path / "preserved"
    copies_root = tmp_path / "working-copies"
    evidence_manager = EvidenceManager(database, preserved)
    copies = WorkCopyManager(database, preserved, copies_root)
    archive_path = tmp_path / "synthetic-location-export.zip"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Chat.txt",
            "08/12/2026, 09:15 - Participante sintético: Ubicación 19.432608, -99.133209\n")
    evidence = evidence_manager.import_evidence(case_id, archive_path, "Synthetic examiner")

    first_copy = copies.create_work_copy(evidence["id"], "Synthetic examiner", "COPY_ONE")
    analysis_manager = AnalysisManager(database, preserved, copies_root)
    first_analysis = analysis_manager.analyze(evidence["id"], first_copy["id"], actor="Synthetic examiner",
        date_format="DMY")
    second_copy = copies.create_work_copy(evidence["id"], "Synthetic examiner", "COPY_TWO")
    second_analysis = analysis_manager.analyze(evidence["id"], second_copy["id"], actor="Synthetic examiner",
        date_format="DMY")

    container = ApplicationContainer.compose(case_factory=lambda: cases,
        evidence_factory=lambda: evidence_manager, work_copy_factory=lambda **_: copies,
        pool=QThreadPool())
    window = MainWindow(theme, language, container=container)
    def cleanup_window():
        window.close(); window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qapplication.processEvents()
    request.addfinalizer(cleanup_window)

    page = window.analysis_page
    page.case_box.setCurrentIndex(page.case_box.findData(case_id))
    page.evidence_box.setCurrentIndex(page.evidence_box.findData(evidence["id"]))
    page.copy_box.setCurrentIndex(page.copy_box.findData(second_copy["id"]))
    assert [page.analysis_box.itemData(i) for i in range(page.analysis_box.count())] == [second_analysis["analysis_id"]]
    assert first_analysis["analysis_id"] not in [page.analysis_box.itemData(i)
        for i in range(page.analysis_box.count())]
    page.analysis_box.setCurrentIndex(page.analysis_box.findData(second_analysis["analysis_id"]))
    expected = {"case_id": str(case_id), "evidence_id": evidence["id"],
        "work_copy_id": second_copy["id"], "analysis_id": second_analysis["analysis_id"]}
    assert {name: getattr(window.investigation_context.current, name) for name in expected} == expected

    window.navigation[4].click()  # Conversations
    assert window.pages.currentWidget().widget() is window.analysis_page
    window.navigation[8].click()  # EIE network
    assert window.pages.currentWidget() is window.intelligence_page
    assert {name: getattr(window.investigation_context.current, name) for name in expected} == expected
    assert page.copy_box.currentData() == second_copy["id"]
    assert page.analysis_box.currentData() == second_analysis["analysis_id"]

    intelligence = window.intelligence_page
    intelligence.actor_edit.setText("Synthetic examiner")
    completed = []
    window.task_runner.completed.connect(completed.append)
    before = len(completed)
    assert intelligence.run_button.isEnabled()
    intelligence.run_button.click()
    assert _wait_for(qapplication, lambda: any(item.key == "intelligence" for item in completed[before:])), \
        "The real EIE action did not finish within the bounded wait."
    operation = next(item for item in completed[before:] if item.key == "intelligence")
    assert operation.state.value == "SUCCEEDED", operation.error_code
    run_id = operation.value["intelligence_run_id"]
    assert intelligence.intelligence_run_box.currentData() == run_id
    assert window.investigation_context.current.intelligence_run_id == run_id
    assert run_id in window.context_values["intelligence_run_id"][0].toolTip()
    document_context = window.documents_page.get_context()
    document_expected = {**expected, "case_id": case_id}
    assert {name: document_context[name] for name in expected} == document_expected
    report_context = window.reports_page.get_context()
    assert {name: report_context[name] for name in
        ("case_id", "evidence_id", "analysis_id", "intelligence_run_id")} == {
            "case_id": case_id, "evidence_id": evidence["id"],
            "analysis_id": second_analysis["analysis_id"], "intelligence_run_id": run_id}

    # Explicitly reselect the stored run to cover historical selector publication.
    intelligence.intelligence_run_box.setCurrentIndex(0)
    intelligence.intelligence_run_box.setCurrentIndex(
        intelligence.intelligence_run_box.findData(run_id))
    assert window.investigation_context.current.intelligence_run_id == run_id

    window.navigation[13].click()  # Ubicaciones
    geo = window.geospatial_page
    assert window.pages.currentWidget() is geo
    assert {name: getattr(window.investigation_context.current, name) for name in expected} == expected
    assert window.investigation_context.current.intelligence_run_id == run_id
    monkeypatch.setattr(geospatial_ui.QInputDialog, "getText",
        staticmethod(lambda *_args, **_kwargs: ("Synthetic examiner", True)))
    geo.load_button.click()
    assert _wait_for(qapplication, lambda: geo._active_operation_id is None and geo._result is not None), \
        "The real Locations load action did not finish within the bounded wait."
    assert any(item.latitude == 19.432608 and item.longitude == -99.133209
        for item in geo._result.observations)
    assert window.investigation_context.current.intelligence_run_id == run_id
    assert window.investigation_context.current.work_copy_id == second_copy["id"]
    assert window.investigation_context.current.analysis_id == second_analysis["analysis_id"]
    window.navigation[8].click()
    assert intelligence.intelligence_run_box.currentData() == run_id
    assert window.investigation_context.current.intelligence_run_id == run_id
    window.navigation[13].click()
    assert window.geospatial_page.get_context()["intelligence_run_id"] == run_id
