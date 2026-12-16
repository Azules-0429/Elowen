import os
import ast
import json
import hashlib
import uuid
import zipfile
import io
from contextlib import closing
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QSize, QThreadPool, QCoreApplication, QEvent, QByteArray, QBuffer, QIODevice, QEventLoop, QTimer
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QScrollArea, QTableWidgetItem, QSplitter,
    QSizePolicy, QWidget, QComboBox, QLineEdit, QPushButton, QVBoxLayout, QStyle)
from PySide6.QtCore import QSettings
from PySide6.QtGui import QIcon, QImage, QPixmap, QFont, QFontMetrics, QPainter
from PySide6.QtMultimedia import QAudio, QAudioFormat
from PIL import Image

import elowen.ui.language_manager as language_module
import elowen.ui.analysis_page as analysis_ui
from elowen.core.audit_manager import AuditManager
from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.database.connection import get_connection
from elowen.ui.audit_page import AuditPage
from elowen.core.analysis_manager import AnalysisManager
from elowen.analysis.intelligence_engine import IntelligenceEngine
from elowen.application.multimedia_service import MultimediaService
from elowen.ui.analysis_page import AnalysisPage
from elowen.ui.intelligence_page import IntelligencePage, _format_reference_summary
from elowen.ui.reports_page import ReportsPage
from elowen.ui.evidence_page import EvidencePage
from elowen.ui.language_manager import LanguageManager
from elowen.utils.synthetic_multimedia import generate_multimedia_scenario
from elowen.ui.task_runner import ForensicTaskRunner
from elowen.ui.app_identity import APP_USER_MODEL_ID, application_icon, set_windows_app_user_model_id
from elowen.config import ICONS_DIR
from elowen.ui.main_window import MainWindow
from elowen.ui.theme_manager import ThemeManager

_APPLICATION = None

def _app():
    global _APPLICATION
    existing = QCoreApplication.instance()
    if existing is not None and not isinstance(existing, QApplication):
        raise RuntimeError("Qt widget tests require QApplication; QCoreApplication is already active.")
    _APPLICATION = existing or QApplication([])
    return _APPLICATION


def _wait_for_signal(signal, predicate, timeout_ms=5000):
    """Wait with Qt's event loop active and a fixed test deadline."""
    if predicate():
        return True
    loop = QEventLoop()
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    def check(*_):
        if predicate():
            loop.quit()
    signal.connect(check)
    if not predicate():
        timeout.start(timeout_ms)
        loop.exec()
    try:
        signal.disconnect(check)
    except (RuntimeError, TypeError):
        pass
    timeout.stop()
    return bool(predicate())


def _wait_for_condition(predicate, timeout_ms=5000):
    loop = QEventLoop()
    poll = QTimer()
    poll.setInterval(5)
    timeout = QTimer()
    timeout.setSingleShot(True)
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    timeout.timeout.connect(loop.quit)
    if not predicate():
        poll.start()
        timeout.start(timeout_ms)
        loop.exec()
    poll.stop()
    timeout.stop()
    return bool(predicate())


def test_windows_icon_is_multires_transparent_and_loadable():
    _app()
    path = ICONS_DIR / "elowen.ico"
    assert path.is_file()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == "c112495233c64e6a926e75ba964d4d2baaa6856300e2ff8cd46fd7b9ee6ac38f"
    with Image.open(path) as icon_file:
        sizes = icon_file.ico.sizes()
        assert {(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)} <= sizes
        for size in sizes:
            alpha = icon_file.ico.getimage(size).getchannel("A")
            assert alpha.getextrema()[0] == 0
            assert alpha.getextrema()[1] == 255
    icon = QIcon(str(path))
    assert not icon.isNull()
    assert not application_icon().isNull()


def test_application_and_main_window_keep_botanical_icon_and_initialize_in_order(tmp_path):
    app = _app()
    expected_icon = application_icon()
    app.setWindowIcon(expected_icon)
    expected_pixels = expected_icon.pixmap(QSize(64, 64)).toImage()
    assert not app.windowIcon().isNull()
    assert app.windowIcon().pixmap(QSize(64, 64)).toImage() == expected_pixels

    window = MainWindow(ThemeManager(app), _language_manager(tmp_path))
    assert not window.windowIcon().isNull()
    assert window.windowIcon().pixmap(QSize(64, 64)).toImage() == expected_pixels
    assert len(window._context_pages) == 8
    assert window.geospatial_page in window._context_pages
    for page in window._context_pages:
        assert callable(page.get_context) and callable(page.apply_context) and callable(page.refresh_view)
        assert hasattr(page, "context_changed")
    assert not hasattr(window.intelligence_page, "evidence_box")

    main_source = (Path(__file__).parents[1] / "main.py").read_text(encoding="utf-8")
    main_function = next(node for node in ast.walk(ast.parse(main_source))
        if isinstance(node, ast.FunctionDef) and node.name == "main")
    calls = [node for node in ast.walk(main_function) if isinstance(node, ast.Call)]
    line = lambda name: min(node.lineno for node in calls
        if isinstance(node.func, ast.Name) and node.func.id == name)
    assert line("set_windows_app_user_model_id") < line("QApplication")
    assert line("QApplication") < next(node.lineno for node in calls
        if isinstance(node.func, ast.Attribute) and node.func.attr == "setWindowIcon"
        and isinstance(node.func.value, ast.Name) and node.func.value.id == "app")
    app_icon_line = next(node.lineno for node in calls
        if isinstance(node.func, ast.Attribute) and node.func.attr == "setWindowIcon"
        and isinstance(node.func.value, ast.Name) and node.func.value.id == "app")
    window_creation_line = line("MainWindow")
    assert app_icon_line < window_creation_line

    window.close(); window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_main_window_keeps_one_active_case_across_forensic_modules(tmp_path):
    app = _app(); window = MainWindow(ThemeManager(app), _language_manager(tmp_path))
    cases = []
    for label in ("one", "two"):
        cases.append(window.manager.create_case(
            case_number=f"CTX-{uuid.uuid4().hex[:10]}", name=f"Synthetic {label}",
            investigator="Tester", analysis_date="2026-11-26", description="Synthetic context test"))
    window.refresh_forensic_pages()
    target = cases[-1]
    assert all(page.get_context().get("case_id") == window.active_case_id for page in window._context_pages)
    window.reports_page.case_box.setCurrentIndex(window.reports_page.case_box.findData(target))
    assert window.active_case_id == target
    assert all(page.get_context().get("case_id") == target for page in window._context_pages)
    window.close(); window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete); app.processEvents()
    app.processEvents()


def test_main_window_refreshes_dependent_pages_when_shared_case_changes(tmp_path, monkeypatch):
    app = _app(); window = MainWindow(ThemeManager(app), _language_manager(tmp_path))
    cases = [window.manager.create_case(
        case_number=f"CTX-DEP-{uuid.uuid4().hex[:8]}", name=f"Synthetic {label}",
        investigator="Tester", analysis_date="2026-11-26", description="Synthetic context test")
        for label in ("one", "two")]
    window.refresh_forensic_pages()
    old_case, new_case = cases
    for page in window._context_pages:
        page.apply_context({"case_id": old_case})
    window.active_case_id = new_case

    refreshed = []
    for name, page in zip(("evidence", "integrity", "audit", "analysis", "intelligence", "reports"),
                          window._context_pages):
        original = page.apply_context
        monkeypatch.setattr(page, "apply_context", lambda context, original=original, name=name:
            (refreshed.append(name), original(context))[1])

    window._apply_case_context()
    assert all(page.get_context().get("case_id") == new_case for page in window._context_pages)
    assert set(refreshed) == {"evidence", "integrity", "audit", "analysis", "intelligence", "reports"}
    window.close(); window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete); app.processEvents()


def test_main_window_routes_selected_persisted_eie_media_by_stable_attachment_id(tmp_path, monkeypatch):
    _app(); language_manager=_language_manager(tmp_path)
    import elowen.ui.main_window as main_window_module
    db=tmp_path/"mainwindow-eie-media.db"
    preserved=tmp_path/"mainwindow-preserved"; working=tmp_path/"mainwindow-copies"
    cases=CaseManager(db); evidence_manager=EvidenceManager(db,preserved)
    copies=WorkCopyManager(db,preserved,working)
    monkeypatch.setattr(main_window_module,"CaseManager",lambda:cases)
    monkeypatch.setattr(main_window_module,"EvidenceManager",lambda:evidence_manager)
    monkeypatch.setattr(main_window_module,"WorkCopyManager",lambda **_:copies)
    window=MainWindow(ThemeManager(_APPLICATION),language_manager)
    case_id=cases.create_case(case_number=f"UI-MAIN-EIE-{uuid.uuid4().hex[:8]}",name="Synthetic media route",
        investigator="Tester",analysis_date="2026-11-26",description="Synthetic only")
    source=tmp_path/"mainwindow-media.zip"
    with zipfile.ZipFile(source,"w",zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("one.txt","25/11/2026, 08:00 - Ana: photo-1.png photo-2.png\n")
        archive.writestr("two.txt","25/11/2026, 09:00 - Beto: photo-3.png photo-4.png\n")
        for index in range(1,5):
            image=io.BytesIO(); Image.new("RGB",(24,16),(index*30,80,110)).save(image,format="PNG")
            archive.writestr(f"Media/photo-{index}.png",image.getvalue())
    evidence=evidence_manager.import_evidence(case_id,source,"Tester")
    copy=copies.create_work_copy(evidence["id"],"Tester")
    analysis=AnalysisManager(db,preserved,working).analyze(evidence["id"],copy["id"],actor="Tester",date_format="DMY")
    engine=IntelligenceEngine(db,preserved,working)
    result=engine.run(analysis["analysis_id"],actor="Tester")
    with get_connection(db) as connection:
        attachment_id=connection.execute("SELECT id FROM attachments WHERE analysis_id=? ORDER BY original_name LIMIT 1",
            (analysis["analysis_id"],)).fetchone()["id"]
    window.active_case_id=case_id; window.refresh_forensic_pages(); window._apply_case_context()
    page=window.intelligence_page
    page.case_box.setCurrentIndex(page.case_box.findData(case_id))
    page.analysis_box.setCurrentIndex(page.analysis_box.findData(analysis["analysis_id"]))
    page.intelligence_run_box.setCurrentIndex(page.intelligence_run_box.findData(result["intelligence_run_id"]))
    page.actor_edit.setText("Synthetic examiner")
    assert page.media_table.rowCount()==4 and page.network_table.rowCount()>=2
    # Refreshing and selecting a copy is presentation-only. Integrity remains
    # mandatory inside AnalysisManager before the copy is actually analyzed.
    assert not any(operation["operation_type"]=="work_copy_verification"
        for operation in page.runner.active_operations)
    finished=QSignalSpy(page.runner.finished); succeeded=QSignalSpy(page.runner.succeeded)
    failed=QSignalSpy(page.runner.failed)
    window.open_multimedia_from_message(case_id,analysis["analysis_id"],[attachment_id])
    assert window.current_navigation_index==6
    assert all(page.get_context().get("case_id") == case_id for page in window._context_pages)
    assert page.media_table.item(page.media_table.currentRow(),0).data(Qt.ItemDataRole.UserRole)==attachment_id
    assert page.media_table.selectionModel().selectedRows(0)
    assert page._selected_media_attachment_id==attachment_id
    assert page._last_media_navigation_resolution.reason=="PREVIEW_STARTED"
    assert _wait_for_signal(page.runner.finished,
        lambda:any(finished.at(index)[0]=="preview" for index in range(finished.count())),
        timeout_ms=15_000), "ID-based navigation did not finish its bounded preview task"
    preview_successes=[succeeded.at(index)[1] for index in range(succeeded.count())
        if succeeded.at(index)[0]=="preview"]
    preview_failures=[failed.at(index)[1] for index in range(failed.count())
        if failed.at(index)[0]=="preview"]
    assert len(preview_successes)==1 and not preview_failures
    assert preview_successes[0]["attachment_id"]==attachment_id
    assert preview_successes[0]["intelligence_run_id"]==result["intelligence_run_id"]
    assert page._preview_attachment_id==attachment_id and not page._preview_pixmap.isNull()
    assert page._last_media_navigation_resolution.reason=="PREVIEW_COMPLETED"
    window.close(); window.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_multimedia_navigation_to_video_does_not_start_playback_automatically(tmp_path, monkeypatch):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"video-navigation.db"
    cases=CaseManager(db)
    cases.create_case(case_number="UI-VIDEO-NAV-1",name="Synthetic",investigator="Tester",
        analysis_date="2026-11-26",description="Synthetic only")
    evidence=EvidenceManager(db,tmp_path/"preserved")
    copies=WorkCopyManager(db,tmp_path/"preserved",tmp_path/"copies")
    page=IntelligencePage(cases,evidence,copies,ForensicTaskRunner(pool=QThreadPool()))
    page.actor_edit.setText("Synthetic examiner")
    page._current_intelligence_run=lambda:"synthetic-run"
    attachment_id="synthetic-video-attachment"
    page.media_table.setRowCount(1)
    item=QTableWidgetItem("synthetic.mp4")
    item.setData(Qt.ItemDataRole.UserRole,attachment_id)
    item.setData(Qt.ItemDataRole.UserRole+1,"VIDEO")
    item.setData(Qt.ItemDataRole.UserRole+2,"READABLE")
    item.setData(Qt.ItemDataRole.UserRole+3,"AVAILABLE")
    page.media_table.setItem(0,0,item)
    page._media_metadata_by_attachment[attachment_id]={"sha256":"a"*64}
    from elowen.ui.media_navigation import MediaNavigationResolution, MediaNavigationTarget
    target=MediaNavigationTarget(case_id=page.case_box.currentData(),analysis_id="synthetic-analysis",
        intelligence_run_id="synthetic-run",attachment_id=attachment_id,media_type="VIDEO",
        content_status="READABLE",availability="AVAILABLE",sha256="a"*64)
    monkeypatch.setattr(page.media_navigation,"resolve",
        lambda **_:MediaNavigationResolution(target,"READY"))
    started=[]
    monkeypatch.setattr(page,"start_video_decode",lambda:started.append(attachment_id))
    page._pending_media_attachment_ids=[attachment_id]
    page._select_pending_media()
    assert page.media_table.item(page.media_table.currentRow(),0).data(Qt.ItemDataRole.UserRole)==attachment_id
    assert started==[] and not page._video_autoplay_requested and not page._video_timer.isActive()
    assert page.video_status_label.text()==language_module.tr("intelligence.video_ready")
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_media_reference_summary_treats_null_relationships_as_empty(tmp_path):
    _app(); _language_manager(tmp_path)
    assert _format_reference_summary(None)==language_module.tr("intelligence.media_details_empty")
    assert _format_reference_summary(())==language_module.tr("intelligence.media_details_empty")


def test_task_controller_tracks_idempotency_lifecycle_failures_and_viewer_busy():
    import threading
    from elowen.ui.task_runner import ForensicTaskRunner, TaskCancelled

    _app()
    pool=QThreadPool(); pool.setMaxThreadCount(1)
    runner=ForensicTaskRunner(pool=pool)
    finished=QSignalSpy(runner.finished); failed=QSignalSpy(runner.failed)
    entered=threading.Event(); release=threading.Event()
    def blocked_operation():
        entered.set()
        if not release.wait(5):
            raise TimeoutError("synthetic test gate timed out")
        return {"synthetic":"result"}

    context={"case_id":"synthetic-case","analysis_id":"synthetic-analysis",
        "intelligence_run_id":"synthetic-run","attachment_id":"synthetic-attachment"}
    first=runner.submit("preview",blocked_operation,operation_type="image_preview",
        component="IntelligencePage",channel="media_viewer",context=context,
        idempotency_key="synthetic-preview")
    assert first.status=="STARTED" and _wait_for_condition(entered.is_set)
    duplicate=runner.submit("preview",lambda:{"should":"not run"},operation_type="image_preview",
        component="IntelligencePage",channel="media_viewer",context=context,
        idempotency_key="synthetic-preview")
    assert duplicate.status=="ALREADY_RUNNING" and duplicate.operation_id==first.operation_id
    blocker=runner.submit("video_decode",lambda:None,operation_type="video_decode",
        component="IntelligencePage",channel="media_viewer",context=context,
        idempotency_key="synthetic-video")
    assert blocker.status=="BUSY" and blocker.blocking_operation_id==first.operation_id
    from elowen.domain.contracts import OperationAdmissionReason
    assert blocker.reason_code is OperationAdmissionReason.CHANNEL_BUSY_DIFFERENT_REQUEST
    rejection=runner.transition_history[-1]
    assert rejection["reason"]=="CHANNEL_BUSY_DIFFERENT_REQUEST"
    assert rejection["blocking_operation"]["operation_type"]=="image_preview"
    release.set()
    assert _wait_for_signal(runner.finished,lambda:finished.count()>=1)
    assert "preview" not in runner.active_tasks
    transitions=[event["state"] for event in runner.transition_history
        if event.get("operation_id")==first.operation_id]
    assert transitions==["CREATED","VALIDATING","RUNNING","RUNNING","SUCCEEDED","RELEASED"]

    failed_result=runner.submit("synthetic_error",lambda:(_ for _ in ()).throw(ValueError("synthetic failure")),
        operation_type="synthetic_error",component="test",context=context)
    assert failed_result.status=="STARTED"
    assert _wait_for_signal(runner.finished,lambda:finished.count()>=2)
    assert any(event["state"]=="FAILED" and event.get("operation_id")==failed_result.operation_id
        for event in runner.transition_history)
    assert failed.count()==1 and "synthetic_error" not in runner.active_tasks

    cancel_started=threading.Event()
    def cancellable(cancel_event):
        cancel_started.set()
        if not cancel_event.wait(5):
            raise TimeoutError("synthetic cancellation gate timed out")
        raise TaskCancelled("synthetic cancellation")
    cancellation=runner.submit("synthetic_cancel",cancellable,operation_type="synthetic_cancel",
        component="test",cancel_aware=True)
    assert cancellation.status=="STARTED" and _wait_for_condition(cancel_started.is_set)
    assert runner.request_cancel(cancellation.operation_id)
    assert "synthetic_cancel" in runner.active_tasks
    assert _wait_for_signal(runner.finished,lambda:finished.count()>=3)
    assert any(event["state"]=="CANCELLED" and event.get("operation_id")==cancellation.operation_id
        for event in runner.transition_history)
    assert "synthetic_cancel" not in runner.active_tasks


def test_task_controller_releases_reservation_when_worker_cannot_start():
    from elowen.ui.task_runner import ForensicTaskRunner
    class BrokenPool:
        def start(self, _task):
            raise RuntimeError("synthetic worker start failure")
    _app()
    runner=ForensicTaskRunner(pool=BrokenPool())
    failed=QSignalSpy(runner.failed); finished=QSignalSpy(runner.finished)
    result=runner.submit("synthetic_start_failure",lambda:None,component="test")
    assert result.status=="FAILED"
    assert not runner.active_tasks and not runner.active_operations
    assert failed.count()==1 and failed.at(0)[0]=="synthetic_start_failure"
    assert finished.count()==1 and finished.at(0)[0]=="synthetic_start_failure"
    assert any(event["state"]=="FAILED" and event["reason"]=="WORKER_START_FAILED"
        for event in runner.transition_history)


def test_pending_preview_runs_once_after_viewer_task_finishes(tmp_path):
    import threading
    from elowen.ui.task_runner import ForensicTaskRunner

    _app(); _language_manager(tmp_path)
    db=tmp_path/"pending-preview.db"; cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-PENDING-PREVIEW",name="Synthetic",
        investigator="Tester",analysis_date="2026-11-26",description="Synthetic")
    evidence=EvidenceManager(db,tmp_path/"pending-preserved")
    copies=WorkCopyManager(db,tmp_path/"pending-preserved",tmp_path/"pending-copies")
    pool=QThreadPool(); pool.setMaxThreadCount(1); runner=ForensicTaskRunner(pool=pool)
    image=io.BytesIO(); Image.new("RGB",(6,4),(20,80,120)).save(image,format="PNG")
    source=tmp_path/"pending-preview.zip"
    with zipfile.ZipFile(source,"w",zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("chat.txt","25/11/2026, 08:00 - Ana: pending.png (archivo adjunto)\n")
        archive.writestr("pending.png",image.getvalue())
    evidence_record=evidence.import_evidence(case_id,source,"Synthetic examiner")
    work_copy=copies.create_work_copy(evidence_record["id"],"Synthetic examiner")
    analysis=AnalysisManager(db,tmp_path/"pending-preserved",tmp_path/"pending-copies").analyze(
        evidence_record["id"],work_copy["id"],actor="Synthetic examiner",date_format="DMY")
    page=IntelligencePage(cases,evidence,copies,runner); page.actor_edit.setText("Synthetic examiner")
    assert page.apply_context({"case_id":case_id,"analysis_id":analysis["analysis_id"],
        "evidence_id":evidence_record["id"],"work_copy_id":work_copy["id"]})
    assert page.media_table.rowCount()==1
    attachment_id=page.media_table.item(0,0).data(Qt.ItemDataRole.UserRole)
    page.media_table.setCurrentCell(0,0); page._media_selection_changed()
    entered=threading.Event(); release=threading.Event()
    def busy_viewer_task():
        entered.set()
        if not release.wait(5):
            raise TimeoutError("synthetic viewer gate timed out")
    blocker=runner.submit("audio_decode",busy_viewer_task,operation_type="audio_decode",
        component="test",channel="media_viewer",context={"case_id":case_id},
        idempotency_key="synthetic-audio")
    assert blocker.status=="STARTED" and _wait_for_condition(entered.is_set)
    queued=page.preview_selected_image(attachment_id)
    assert queued.status=="QUEUED" and queued.request_id
    assert page._last_media_navigation_resolution.reason=="PREVIEW_QUEUED"
    assert page._pending_preview_request["request_id"]==queued.request_id
    assert any(event["state"]=="QUEUED" and event["request_id"]==queued.request_id
        for event in runner.transition_history)
    finished=QSignalSpy(runner.finished)
    completed=QSignalSpy(runner.completed)
    release.set()
    assert _wait_for_signal(runner.finished,lambda:finished.count()==2)
    assert _wait_for_signal(runner.completed,lambda:completed.count()==2)
    assert all(completed.at(index)[0].state.value=="SUCCEEDED" for index in range(2))
    assert not runner.active_operations
    assert page._pending_preview_request is None
    assert page._preview_attachment_id==attachment_id and not page._preview_pixmap.isNull()
    assert page._last_media_navigation_resolution.reason=="PREVIEW_COMPLETED"
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_image_from_whatsapp_work_copy_previews_in_gui_without_eie(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"standalone-image-ui.db"
    source=tmp_path/"synthetic-image-export.zip"
    image=io.BytesIO(); Image.new("RGB",(7,5),(25,95,55)).save(image,format="PNG")
    with zipfile.ZipFile(source,"w",zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("chat.txt","25/11/2026, 08:00 - Ana: photo.png (archivo adjunto)\n")
        archive.writestr("photo.png",image.getvalue())
    cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-STANDALONE-IMAGE",name="Synthetic image",
        investigator="Tester",analysis_date="2026-11-27",description="Synthetic only")
    preserved=tmp_path/"standalone-preserved"; copies_root=tmp_path/"standalone-copies"
    evidence_manager=EvidenceManager(db,preserved)
    evidence=evidence_manager.import_evidence(case_id,source,"Tester")
    copies=WorkCopyManager(db,preserved,copies_root)
    copy=copies.create_work_copy(evidence["id"],"Tester")
    analysis=AnalysisManager(db,preserved,copies_root).analyze(evidence["id"],copy["id"],
        actor="Tester",date_format="DMY")
    from elowen.application.container import ApplicationContainer
    container=ApplicationContainer.compose(parent=None,case_factory=lambda:cases,
        evidence_factory=lambda:evidence_manager,work_copy_factory=lambda **_:copies,pool=QThreadPool())
    window=MainWindow(ThemeManager(_APPLICATION),_language_manager(tmp_path),container=container)
    window.active_case_id=case_id; window._apply_case_context()
    page=window.intelligence_page
    from elowen.domain.contracts import OperationAdmissionStatus
    assert page.preview_selected_image().status is OperationAdmissionStatus.INVALID_CONTEXT
    assert page._refresh_standalone_media(None)==()
    assert page.media_table.rowCount()==0
    assert page.media_summary.text()==language_module.tr("intelligence.select_analysis")
    assert page.apply_context({"case_id": case_id, "analysis_id": analysis["analysis_id"],
        "evidence_id": evidence["id"], "work_copy_id": copy["id"]})
    page.actor_edit.setText("Synthetic examiner")
    context=page._current_context()
    assert context and page._current_intelligence_run() is None
    page._clear_run_views()
    page._refresh_standalone_media(context)
    page.set_section(3)
    assert page.intelligence_config_panel.isHidden()
    assert page.page_title.isHidden()
    assert page.media_table.rowCount()==1
    page.media_table.setCurrentCell(0,0); page._media_selection_changed()
    assert page.preview_button.isEnabled()
    finished=QSignalSpy(page.runner.finished)
    submission=page.preview_selected_image()
    assert submission.status=="STARTED"
    assert _wait_for_signal(page.runner.finished,lambda:finished.count()==1)
    assert not page._preview_pixmap.isNull()
    assert page._preview_attachment_id==page.media_table.item(0,0).data(Qt.ItemDataRole.UserRole)
    assert not page.preview_item.pixmap().isNull()
    assert page.preview_item.scene() is page.image_scene
    # Task completion refreshes selection controls; it must not clear the rendered preview.
    page.actor_edit.setText("Second synthetic examiner")
    assert not page.preview_item.pixmap().isNull()
    assert isinstance(page.media_splitter, QSplitter)
    assert page.media_splitter.count() == 3
    assert window.pages.widget(6) is page
    assert page.video_label.minimumWidth() == 0 and page.video_label.minimumHeight() == 0
    assert page.video_view.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding
    assert page.media_context_tabs.count() == 3
    assert page.media_references_table.rowCount() == 1
    assert page.media_references_table.item(0, 0).data(Qt.ItemDataRole.UserRole + 2) == (
        page._media_metadata_by_attachment[page._selected_media_attachment_id]["references"][0].message_id)
    assert page._last_media_navigation_resolution.reason=="PREVIEW_COMPLETED"
    preview_attachment=page._preview_attachment_id
    preview_size=page._preview_pixmap.size()
    preview_record=dict(page._media_metadata_by_attachment[preview_attachment])
    preview_state=page._capture_media_view_state()
    page._selected_intelligence_run_id="different-selected-run"
    assert page._capture_media_view_state()["intelligence_run_id"]==preview_state["intelligence_run_id"]
    assert not page._restore_media_view_state(page._capture_media_view_state())
    page._selected_intelligence_run_id=preview_state["intelligence_run_id"]
    # Rebuilding the inventory must reattach the in-memory preview without
    # reading evidence bytes again or starting a second preview operation.
    page.refresh_results(); _APPLICATION.processEvents()
    assert page._preview_attachment_id==preview_attachment
    assert page._preview_pixmap.size()==preview_size and not page._preview_pixmap.isNull()
    assert not page.preview_item.pixmap().isNull()
    assert page._active_preview_target is None
    restored_record=page._media_metadata_by_attachment[preview_attachment]
    assert restored_record["decoding_status"]=="PREVIEWED"
    assert restored_record["preview_dimensions"]==preview_record["preview_dimensions"]
    assert restored_record["preview_dimensions"]==(page._preview_pixmap.width(),page._preview_pixmap.height())
    assert restored_record["preview_format"]==preview_record["preview_format"]=="PNG"
    assert restored_record["format_detected"]=="PNG"
    assert finished.count()==1 and not page.runner.active_tasks
    # Only presentation fields survive a refresh. A changed reference/context
    # or a hidden row must never reattach the old image.
    assert not page._restore_media_view_state({**preview_state,"analysis_id":"different-analysis"})
    assert not page._restore_media_view_state({**preview_state,"intelligence_run_id":"different-run"})
    reference_sha=restored_record["sha256"]
    restored_record["sha256"]="0"*64
    assert not page._restore_media_view_state(preview_state)
    restored_record["sha256"]=reference_sha
    page.media_search.setText("not-a-synthetic-member")
    assert page._preview_pixmap.isNull()
    assert not page._restore_media_view_state(preview_state)
    window.set_sidebar_collapsed(True, persist=False)
    assert window.sidebar.width() == 76
    assert not window.sidebar_toggle.isHidden()
    assert not window.compact_preferences.isHidden()
    assert window.theme_selector.isHidden() and window.language_selector.isHidden()
    window.set_sidebar_collapsed(False, persist=False)
    from elowen.ui.design.metrics import sidebar_expanded_width
    assert window.sidebar.width() == sidebar_expanded_width(window.sidebar,
        window.sidebar_brand_labels, window.navigation.values(),
        window.sidebar_navigation_scroll, window.sidebar_preferences)
    assert window.sidebar.width() >= 220
    for label in window.sidebar_brand_labels:
        assert label.contentsRect().width() >= max(QFontMetrics(label.font()).horizontalAdvance(label.text()),
            QFontMetrics(label.font()).boundingRect(label.text()).width())
    assert not window.theme_selector.isHidden() and not window.language_selector.isHidden()
    window.close(); window.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_audio_and_video_are_prepared_from_verified_inventory_without_eie_or_autoplay(tmp_path, monkeypatch):
    _app(); _language_manager(tmp_path)
    generated=generate_multimedia_scenario(tmp_path/"synthetic audio video gui")
    archive=generated["output_directory"]/generated["archive"]["filename"]
    db=tmp_path/"media-controls-no-eie.db"; cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-MEDIA-CONTROLS-SYN",name="Synthetic media",
        investigator="Tester",analysis_date="2026-11-27",description="Synthetic only")
    preserved=tmp_path/"media-controls-preserved"; copies_root=tmp_path/"media-controls-copies"
    evidence_manager=EvidenceManager(db,preserved)
    evidence=evidence_manager.import_evidence(case_id,archive,"Tester")
    copies=WorkCopyManager(db,preserved,copies_root)
    copy=copies.create_work_copy(evidence["id"],"Tester")
    analysis=AnalysisManager(db,preserved,copies_root).analyze(evidence["id"],copy["id"],
        actor="Tester",date_format="DMY",conversation_type="AUTO")
    page=IntelligencePage(cases,evidence_manager,copies,ForensicTaskRunner(pool=QThreadPool()))
    page.actor_edit.setText("Synthetic examiner")
    assert page.apply_context({"case_id":case_id,"analysis_id":analysis["analysis_id"],
        "evidence_id":evidence["id"],"work_copy_id":copy["id"]})
    assert page._current_intelligence_run() is None
    by_name={page.media_table.item(row,0).text():page.media_table.item(row,0).data(Qt.ItemDataRole.UserRole)
        for row in range(page.media_table.rowCount())}
    assert "voice_opus.ogg" in by_name and "video_h264.mp4" in by_name
    assert page.open_media_from_analysis(case_id,analysis["analysis_id"],[by_name["voice_opus.ogg"]])
    assert page._current_intelligence_run() is None
    assert page.media_table.currentItem().data(Qt.ItemDataRole.UserRole)==by_name["voice_opus.ogg"]
    assert page.play_audio_button.isEnabled()
    assert page._audio_sink is None
    class SyntheticOutput:
        def isNull(self): return False
        def id(self): return b"synthetic-audio-output"
    output=SyntheticOutput(); decoded_audio=[]
    page._selected_audio_device=lambda:output
    page._audio_format_for_device=lambda _device:(48000,1,"s16")
    page._start_audio_playback=lambda decoded:decoded_audio.append(decoded)
    finished=QSignalSpy(page.runner.finished)
    page.play_audio_button.click()
    assert _wait_for_signal(page.runner.finished,lambda:finished.count()==1)
    assert decoded_audio and decoded_audio[0]["pcm"]
    assert decoded_audio[0]["media_sha256"]==page._media_metadata_by_attachment[
        by_name["voice_opus.ogg"]]["sha256"]
    assert page._audio_sink is None  # the test verifies decoding/routing, not physical output
    assert page.open_media_from_analysis(case_id,analysis["analysis_id"],[by_name["video_h264.mp4"]])
    assert page._current_intelligence_run() is None
    assert page.media_table.currentItem().data(Qt.ItemDataRole.UserRole)==by_name["video_h264.mp4"]
    assert page.video_play_button.isEnabled()
    assert not page._video_frames
    assert page._video_timer.isActive() is False
    monkeypatch.setattr(page,"_prepare_video_audio",lambda _result:None)
    page.video_play_button.click()
    assert _wait_for_signal(page.runner.finished,lambda:finished.count()==2)
    assert page._video_frames and not page._video_current_pixmap.isNull()
    assert page._video_source_sha256==page._media_metadata_by_attachment[
        by_name["video_h264.mp4"]]["sha256"]
    page.stop_video(discard_audio=True)
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_async_media_failure_notifies_without_blocking_and_releases_resources(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"async-media-failure.db"; cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-ASYNC-FAILURE",name="Synthetic",investigator="Tester",
        analysis_date="2026-11-27",description="Synthetic error-path regression")
    preserved=tmp_path/"async-media-preserved"
    evidence=EvidenceManager(db,preserved); copies=WorkCopyManager(db,preserved,tmp_path/"async-media-copies")
    runner=ForensicTaskRunner(pool=QThreadPool())
    page=IntelligencePage(cases,evidence,copies,runner)
    resource="synthetic-media-resource"
    error_text="Synthetic decoder failure used only by this regression."
    def fail_synthetically():
        raise RuntimeError(error_text)
    completed=QSignalSpy(runner.completed)
    failed=runner.submit("video_decode",fail_synthetically,operation_type="video_decode",
        component="IntelligencePage",owner_id=page.operation_owner_id,channel="media_viewer",
        context={"case_id":case_id},resource_keys=(resource,))
    assert failed.status=="STARTED"
    assert _wait_for_signal(runner.completed,lambda:completed.count()==1)
    terminal=completed.at(0)[0]
    assert terminal.state.value=="FAILED"
    assert terminal.error_code=="OPERATION_EXCEPTION"
    assert terminal.error_type=="RuntimeError" and terminal.error_message==error_text
    assert terminal.error_details and "Sanitized traceback" in terminal.error_details
    assert error_text not in terminal.error_details
    assert "source lines, local values" in terminal.error_details
    assert failed.operation_id==terminal.operation_id
    assert terminal.error_module=="test_ui_forensics"
    assert terminal.error_function=="fail_synthetically"
    assert terminal.error_line and terminal.error_line>0
    assert terminal.context.case_id==str(case_id)
    assert terminal.owner_id==page.operation_owner_id
    assert not runner.active_operations and not runner.is_resource_busy(resource)
    assert page.media_table.rowCount()==0
    notice=page._async_notification_dialog
    assert notice is not None and notice.isVisible() and not notice.isModal()
    assert "RuntimeError: " + error_text in notice.detailedText()

    retry=runner.submit("synthetic_retry",lambda:{"ok":True},operation_type="synthetic_retry",
        component="IntelligencePage",owner_id=page.operation_owner_id,channel="media_viewer",
        context={"case_id":case_id},resource_keys=(resource,))
    assert retry.status=="STARTED"
    assert _wait_for_signal(runner.completed,lambda:completed.count()==2)
    assert completed.at(1)[0].state.value=="SUCCEEDED"
    assert not runner.active_operations and not runner.is_resource_busy(resource)
    notice.close()
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_pending_preview_is_discarded_when_selection_or_context_changes(tmp_path):
    import threading
    from elowen.ui.task_runner import ForensicTaskRunner

    _app(); _language_manager(tmp_path)
    db=tmp_path/"discard-preview.db"; cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-DISCARD-PREVIEW",name="Synthetic",
        investigator="Tester",analysis_date="2026-11-26",description="Synthetic")
    preserved=tmp_path/"discard-preserved"; copies_root=tmp_path/"discard-copies"
    evidence=EvidenceManager(db,preserved)
    copies=WorkCopyManager(db,preserved,copies_root)
    source=tmp_path/"discard-preview.zip"
    image=io.BytesIO(); Image.new("RGB",(5,4),(30,90,60)).save(image,format="PNG")
    with zipfile.ZipFile(source,"w",zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("chat.txt","25/11/2026, 08:00 - Ana: first.png second.png\n")
        archive.writestr("first.png",image.getvalue()); archive.writestr("second.png",image.getvalue())
    imported=evidence.import_evidence(case_id,source,"Tester")
    copy=copies.create_work_copy(imported["id"],"Tester")
    analysis=AnalysisManager(db,preserved,copies_root).analyze(imported["id"],copy["id"],
        actor="Tester",date_format="DMY")
    second_case_id=cases.create_case(case_number="UI-DISCARD-PREVIEW-2",name="Synthetic second",
        investigator="Tester",analysis_date="2026-11-27",description="Synthetic context change")
    second_source=tmp_path/"discard-preview-second.zip"
    with zipfile.ZipFile(second_source,"w",zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("chat.txt","26/11/2026, 08:00 - Ana: other.png (archivo adjunto)\n")
        archive.writestr("other.png",image.getvalue())
    second_evidence=evidence.import_evidence(second_case_id,second_source,"Tester")
    second_copy=copies.create_work_copy(second_evidence["id"],"Tester")
    second_analysis=AnalysisManager(db,preserved,copies_root).analyze(second_evidence["id"],second_copy["id"],
        actor="Tester",date_format="DMY")
    pool=QThreadPool(); pool.setMaxThreadCount(1); runner=ForensicTaskRunner(pool=pool)
    page=IntelligencePage(cases,evidence,copies,runner)
    page.actor_edit.setText("Synthetic examiner")
    assert page.apply_context({"case_id":case_id,"analysis_id":analysis["analysis_id"],
        "evidence_id":imported["id"],"work_copy_id":copy["id"]})
    context=page._current_context()
    page._clear_run_views(); page._refresh_standalone_media(context)
    assert page.media_table.rowCount()==2
    attachment_ids=[page.media_table.item(row,0).data(Qt.ItemDataRole.UserRole) for row in range(2)]
    page.media_table.setCurrentCell(0,0); page._media_selection_changed()
    entered=threading.Event(); release=threading.Event()
    blocker=runner.submit("video_decode",lambda:(entered.set(),release.wait(5)),
        operation_type="video_decode",component="test",channel="media_viewer",
        context={"case_id":case_id},idempotency_key="synthetic-video")
    assert blocker.status=="STARTED" and _wait_for_condition(entered.is_set)
    queued=page.preview_selected_image()
    assert queued.status=="QUEUED"
    page.media_table.setCurrentCell(1,0); page._media_selection_changed()
    assert page._pending_preview_request is None
    page.media_table.setCurrentCell(0,0); page._media_selection_changed()
    queued=page.preview_selected_image()
    assert queued.status=="QUEUED"
    assert page.apply_context({"case_id":second_case_id,"analysis_id":second_analysis["analysis_id"],
        "evidence_id":second_evidence["id"],"work_copy_id":second_copy["id"]})
    finished=QSignalSpy(runner.finished)
    release.set()
    assert _wait_for_signal(runner.finished,lambda:finished.count()==1)
    assert page._pending_preview_request is None
    assert page._preview_pixmap.isNull()
    assert any(event["state"]=="DISCARDED" and event["reason"] in {"CONTEXT_CHANGED","PRECONDITION_FAILED"}
        for event in runner.transition_history)
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_windows_app_user_model_id_is_set_through_platform_api_only():
    calls = []
    assert set_windows_app_user_model_id(platform_name="linux", api_call=lambda value: calls.append(value) or 0) is False
    assert calls == []
    assert set_windows_app_user_model_id(platform_name="win32", api_call=lambda value: calls.append(value) or 0) is True
    assert calls == [APP_USER_MODEL_ID]


def _language_manager(tmp_path):
    manager = LanguageManager(
        settings=QSettings(
            str(tmp_path / "ui-settings.ini"),
            QSettings.Format.IniFormat,
        )
    )
    language_module._manager = manager
    return manager


def test_audit_page_displays_and_filters_synthetic_events(tmp_path):
    _app()
    _language_manager(tmp_path)
    manager = AuditManager(tmp_path / "ui-audit.db")
    cases = CaseManager(tmp_path / "ui-audit.db")
    case_id = cases.create_case(
        case_number="UI-SYN-001",
        name="Synthetic UI case",
        investigator="Test operator",
        analysis_date="2026-11-26",
        description="Synthetic test only",
    )
    manager.record_event(
        "AUDIT_BASELINE", "Declared tester", case_id=case_id
    )
    manager.record_event(
        "INTEGRITY_MODIFIED", "Declared tester", outcome="WARNING", case_id=case_id
    )

    page = AuditPage(manager)
    assert page.total_value.text() == "3"
    assert page.success_value.text() == "2"
    assert page.warning_value.text() == "1"
    assert page.table.rowCount() == 3

    page.outcome_filter.setCurrentIndex(
        page.outcome_filter.findData("WARNING")
    )
    assert page.table.rowCount() == 1
    page.close(); page.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_evidence_page_exposes_work_copy_actions_with_isolated_storage(tmp_path):
    _app()
    _language_manager(tmp_path)
    db_path = tmp_path / "ui-evidence.db"
    cases = CaseManager(db_path)
    case_id = cases.create_case(
        case_number="UI-SYN-002",
        name="Synthetic evidence case",
        investigator="Test operator",
        analysis_date="2026-11-26",
        description="Synthetic test only",
    )
    evidences = EvidenceManager(db_path, tmp_path / "preserved")
    work_copies = WorkCopyManager(
        db_path,
        evidence_dir=tmp_path / "preserved",
        storage_dir=tmp_path / "working-copies",
    )
    source = tmp_path / "synthetic.txt"
    source.write_text("synthetic only", encoding="utf-8")
    evidence = evidences.import_evidence(case_id, source, "Test operator")

    page = EvidencePage(
        cases,
        evidences,
        work_copy_manager=work_copies,
        task_runner=ForensicTaskRunner(),
    )
    assert page.work_copy_button.text()
    assert page.copies_button.text()
    assert page.table.rowCount() == 1
    assert page.table.item(0, 0).text() == evidence["filename"]
    page.close(); page.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_task_runner_rejects_duplicate_active_job():
    import threading

    _app()
    pool = QThreadPool()
    pool.setMaxThreadCount(1)
    runner = ForensicTaskRunner(pool=pool)
    finished = QSignalSpy(runner.finished)
    gate = threading.Event()
    main_thread = threading.get_ident()
    worker_threads = []

    def synthetic_operation():
        gate.wait(2)
        worker_threads.append(threading.get_ident())

    assert runner.start("synthetic", synthetic_operation) is True
    assert runner.start("synthetic", lambda: None) is False
    gate.set()

    assert pool.waitForDone(5000)
    _APPLICATION.processEvents()
    assert finished.count() == 1
    assert worker_threads
    assert worker_threads[0] != main_thread
    assert "synthetic" not in runner.active_tasks


def test_analysis_page_shows_persisted_synthetic_results_and_sections(tmp_path):
    _app()
    _language_manager(tmp_path)
    db_path = tmp_path / "analysis-ui.db"
    cases = CaseManager(db_path)
    case_id = cases.create_case(case_number="UI-AN-001", name="Synthetic analysis", investigator="Tester",
                                analysis_date="2026-11-26", description="Synthetic only")
    evidence = EvidenceManager(db_path, tmp_path / "preserved-ui")
    source = tmp_path / "synthetic-chat.txt"
    source.write_text("25/11/2026, 08:05 - Ana: 🌱\n25/11/2026, 08:06 - Tú: listo\n", encoding="utf-8")
    evidence_record = evidence.import_evidence(case_id, source, "Tester")
    workcopies = WorkCopyManager(db_path, tmp_path / "preserved-ui", tmp_path / "workcopies-ui")
    workcopy = workcopies.create_work_copy(evidence_record["id"], "Tester")
    AnalysisManager(db_path, tmp_path / "preserved-ui", tmp_path / "workcopies-ui").analyze(
        evidence_record["id"], workcopy["id"], actor="Tester", owner="Tú"
    )
    page = AnalysisPage(cases, evidence, workcopies, ForensicTaskRunner())
    assert page.tabs.count() == 6
    assert page.message_table.rowCount() == 2
    assert page.message_table.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
    assert all(not (page.message_table.item(row, column).flags() & Qt.ItemFlag.ItemIsEditable)
        for row in range(page.message_table.rowCount())
        for column in range(page.message_table.columnCount())
        if page.message_table.item(row, column) is not None)
    assert page.participant_table.rowCount() == 2
    assert page.chart_layout.count() == 1
    page.set_theme("dark")
    page.set_theme("light")
    viewport=QScrollArea(); viewport.setWidgetResizable(True); viewport.setWidget(page)
    viewport.show()
    for width,height in ((1280,720),(1366,768),(1920,1080),(680,500)):
        viewport.resize(width,height)
        _APPLICATION.processEvents()
        assert viewport.horizontalScrollBar().maximum()==0
        assert page.width()<=viewport.viewport().width()
    viewport.close()
    page.close()
    page.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_analysis_completion_summary_tracks_selected_historical_run_and_empty_context(tmp_path, qapplication):
    for language in ("es", "en"):
        case_dir = tmp_path / language
        case_dir.mkdir()
        manager = _language_manager(case_dir)
        manager.current_language = language
        db = case_dir / "conversation-context.db"
        cases = CaseManager(db)
        first_case = cases.create_case(case_number=f"CTX-{language}-1", name="Synthetic populated case",
            investigator="Synthetic examiner", analysis_date="2026-12-01", description="Synthetic only")
        second_case = cases.create_case(case_number=f"CTX-{language}-2", name="Synthetic empty case",
            investigator="Synthetic examiner", analysis_date="2026-12-01", description="Synthetic only")
        preserved = case_dir / "preserved"
        evidence_manager = EvidenceManager(db, preserved)
        populated_source = case_dir / "synthetic-populated.txt"
        populated_source.write_text(
            "synthetic orphan line\n"
            "01/02/2026, 08:00 - Ana Synthetic: first\n"
            "01/02/2026, 08:01 - Bob Synthetic: second\n", encoding="utf-8")
        alternate_source = case_dir / "synthetic-alternate.txt"
        alternate_source.write_text("25/11/2026, 08:00 - Cara Synthetic: alternate\n", encoding="utf-8")
        empty_source = case_dir / "synthetic-empty.txt"
        empty_source.write_text("", encoding="utf-8")
        populated = evidence_manager.import_evidence(first_case, populated_source, "Synthetic examiner")
        alternate = evidence_manager.import_evidence(first_case, alternate_source, "Synthetic examiner")
        empty = evidence_manager.import_evidence(second_case, empty_source, "Synthetic examiner")
        copies = WorkCopyManager(db, preserved, case_dir / "workcopies")
        populated_copy = copies.create_work_copy(populated["id"], "Synthetic examiner")
        alternate_copy = copies.create_work_copy(alternate["id"], "Synthetic examiner")
        empty_copy = copies.create_work_copy(empty["id"], "Synthetic examiner")
        analysis_manager = AnalysisManager(db, preserved, copies.storage_dir)
        older_run = analysis_manager.analyze(populated["id"], populated_copy["id"],
            actor="Synthetic examiner", date_format="DMY")
        newer_run = analysis_manager.analyze(populated["id"], populated_copy["id"],
            actor="Synthetic examiner", date_format="AUTO")
        alternate_run = analysis_manager.analyze(alternate["id"], alternate_copy["id"],
            actor="Synthetic examiner", date_format="DMY")
        empty_run = analysis_manager.analyze(empty["id"], empty_copy["id"], actor="Synthetic examiner")
        assert older_run["analysis_id"] != newer_run["analysis_id"]

        def persisted_summary(analysis_id):
            with closing(get_connection(db)) as connection:
                run = connection.execute("""SELECT case_id,evidence_id,work_copy_id,status
                    FROM analysis_runs WHERE id=?""", (analysis_id,)).fetchone()
                assert run is not None and run["status"] == "COMPLETED"
                counts = tuple(connection.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE analysis_id=?", (analysis_id,)).fetchone()[0]
                    for table in ("messages", "participants", "parser_warnings"))
            return run, counts

        def assert_summary(analysis_id, expected_context):
            run, counts = persisted_summary(analysis_id)
            assert (run["case_id"], run["evidence_id"], run["work_copy_id"]) == expected_context
            current = page.get_context()
            assert (current["case_id"], current["evidence_id"], current["work_copy_id"],
                current["analysis_id"]) == expected_context + (analysis_id,)
            assert page.status.text() == language_module.tr(
                "analysis.completed", messages=counts[0], participants=counts[1], warnings=counts[2])
            return counts

        page = AnalysisPage(cases, evidence_manager, copies, ForensicTaskRunner())
        assert page.apply_context({"case_id": first_case, "evidence_id": populated["id"],
            "work_copy_id": populated_copy["id"], "analysis_id": older_run["analysis_id"]})
        assert assert_summary(older_run["analysis_id"],
            (first_case, populated["id"], populated_copy["id"])) == (2, 2, 1)
        assert page.participant_table.rowCount() == 2
        assert {page.participant_table.item(row, 0).text() for row in range(2)} == {
            "Ana Synthetic", "Bob Synthetic"}
        assert page.message_table.rowCount() == 2
        assert page.warning_table.rowCount() == 1
        assert page.warning_table.item(0, 0).text() == "UNRECOGNIZED_LINE"

        page.evidence_box.setCurrentIndex(page.evidence_box.findData(alternate["id"]))
        assert page.get_context()["case_id"] == first_case
        assert assert_summary(alternate_run["analysis_id"],
            (first_case, alternate["id"], alternate_copy["id"])) == (1, 1, 0)
        assert page.participant_table.rowCount() == 1
        assert page.participant_table.item(0, 0).text() == "Cara Synthetic"
        assert page.message_table.rowCount() == 1
        assert page.warning_table.rowCount() == 0

        page.case_box.setCurrentIndex(page.case_box.findData(second_case))
        assert page.get_context()["case_id"] == second_case
        assert assert_summary(empty_run["analysis_id"],
            (second_case, empty["id"], empty_copy["id"])) == (0, 0, 0)
        assert page.participant_table.rowCount() == 0
        assert page.warning_table.rowCount() == 0

        assert page.apply_context({"case_id": first_case, "evidence_id": populated["id"],
            "work_copy_id": populated_copy["id"], "analysis_id": newer_run["analysis_id"]})
        assert assert_summary(newer_run["analysis_id"],
            (first_case, populated["id"], populated_copy["id"])) == (2, 2, 3)
        assert page.warning_table.rowCount() == 3
        assert {page.warning_table.item(row, 0).text() for row in range(3)} == {
            "UNRECOGNIZED_LINE", "AMBIGUOUS_DATE"}

        assert page.apply_context({"case_id": first_case, "evidence_id": populated["id"],
            "work_copy_id": populated_copy["id"], "analysis_id": older_run["analysis_id"]})
        assert assert_summary(older_run["analysis_id"],
            (first_case, populated["id"], populated_copy["id"])) == (2, 2, 1)
        assert page.warning_table.rowCount() == 1

        assert page.apply_context({"case_id": second_case, "evidence_id": empty["id"],
            "work_copy_id": empty_copy["id"], "analysis_id": None})
        assert page.analysis_box.currentData() is None
        assert page.status.text() == language_module.tr("analysis.stats_empty")
        assert page.participant_table.rowCount() == 0
        assert page.warning_table.rowCount() == 0
        assert not page.open_media_button.isEnabled()
        assert not page.open_documents_button.isEnabled()
        page.close()
        page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qapplication.processEvents()


def _finish_analysis_ui_tasks(runner, page):
    for _ in range(10):
        runner.pool.waitForDone(1000)
        _APPLICATION.processEvents()
        if page._active_task is None and page._copy_verification_id is None:
            return
    assert page._active_task is None and page._copy_verification_id is None


def test_analysis_copy_selector_refresh_and_button_states(tmp_path):
    _app(); _language_manager(tmp_path)
    db_path=tmp_path/"copy-selector.db"
    cases=CaseManager(db_path)
    case_one=cases.create_case(case_number="UI-COPY-1",name="First synthetic",investigator="Tester",analysis_date="2026-11-26",description="Synthetic")
    case_two=cases.create_case(case_number="UI-COPY-2",name="Second synthetic",investigator="Tester",analysis_date="2026-11-26",description="Synthetic")
    evidence=EvidenceManager(db_path,tmp_path/"preserved")
    first_file=tmp_path/"first.txt"; first_file.write_text("25/11/2026, 08:00 - Ana: one",encoding="utf-8")
    second_file=tmp_path/"second.txt"; second_file.write_text("25/11/2026, 08:01 - Ana: two",encoding="utf-8")
    first=evidence.import_evidence(case_one,first_file,"Tester")
    second=evidence.import_evidence(case_two,second_file,"Tester")
    copies=WorkCopyManager(db_path,tmp_path/"preserved",tmp_path/"workcopies")
    runner=ForensicTaskRunner()
    page=AnalysisPage(cases,evidence,copies,runner)
    page.case_box.setCurrentIndex(page.case_box.findData(case_one))
    page.evidence_box.setCurrentIndex(page.evidence_box.findData(first["id"]))
    assert not page.run_button.isEnabled()
    assert page.create_copy_button.isEnabled()
    assert page.copy_box.currentData() is None

    assert page._queue_work_copy(first["id"],"Declared tester","Analysis copy","DECLARED_NAME")
    _finish_analysis_ui_tasks(runner,page)
    created=copies.list_work_copies(first["id"])
    assert len(created)==1
    assert page.copy_box.currentData()==created[0]["id"]
    assert page._copy_verified_id is None
    assert page.copy_status.text()==language_module.tr("analysis.copy_selected_unchecked")
    assert page.run_button.isEnabled()

    second_copy=copies.create_work_copy(first["id"],"Declared tester")
    page.refresh_copies(); _finish_analysis_ui_tasks(runner,page)
    listed={page.copy_box.itemData(i) for i in range(page.copy_box.count())}
    assert {created[0]["id"],second_copy["id"]}<=listed

    page.case_box.setCurrentIndex(page.case_box.findData(case_two))
    assert page.evidence_box.currentData()==second["id"]
    assert page.copy_box.currentData() is None
    assert not page.run_button.isEnabled()
    assert page.create_copy_button.isEnabled()
    second_work=copies.create_work_copy(second["id"],"Declared tester")
    page.refresh_copies(); _finish_analysis_ui_tasks(runner,page)
    assert page.copy_box.currentData()==second_work["id"]
    assert page.run_button.isEnabled()
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_analysis_page_translation_keys_exist_in_both_catalogs():
    source_path=Path(__file__).parents[1]/"elowen"/"ui"/"analysis_page.py"
    tree=ast.parse(source_path.read_text(encoding="utf-8"))
    used=set()
    for node in ast.walk(tree):
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=="tr" and node.args:
                used.update(value.value for value in ast.walk(node.args[0]) if isinstance(value,ast.Constant) and isinstance(value.value,str) and "." in value.value and not value.value.endswith("."))
    catalogs={language:json.loads((source_path.parents[2]/"assets"/"languages"/f"{language}.json").read_text(encoding="utf-8")) for language in ("es","en")}
    assert used<=set(catalogs["es"])
    assert used<=set(catalogs["en"])
    dynamic_statuses={"analysis.reference_status."+status for status in
        ("EXACT_NAME_MATCH","AMBIGUOUS_MATCH","REFERENCED_MISSING")}
    assert dynamic_statuses<=set(catalogs["es"])
    assert dynamic_statuses<=set(catalogs["en"])
    assert catalogs["es"]["analysis.warnings"]!="analysis.warnings"
    assert catalogs["en"]["analysis.warnings"]!="analysis.warnings"


def test_analysis_owner_selector_uses_stable_observed_participant_ids(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"observed-owner-ui.db"
    cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-OWNER-1",name="Synthetic owner",investigator="OS-User",
        analysis_date="2026-11-26",description="Synthetic only")
    evidence_manager=EvidenceManager(db,tmp_path/"owner-preserved")
    source=tmp_path/"owner-chat.txt"
    source.write_text("25/11/2026, 08:00 - Observed Alice: first\n25/11/2026, 08:01 - Observed Bob: second\n",encoding="utf-8")
    evidence=evidence_manager.import_evidence(case_id,source,"OS-User")
    copies=WorkCopyManager(db,tmp_path/"owner-preserved",tmp_path/"owner-copies")
    copy=copies.create_work_copy(evidence["id"],"OS-User")
    parsed=AnalysisManager(db,tmp_path/"owner-preserved",tmp_path/"owner-copies").analyze(
        evidence["id"],copy["id"],actor="OS-User",date_format="DMY")
    page=AnalysisPage(cases,evidence_manager,copies,ForensicTaskRunner())
    page.case_box.setCurrentIndex(page.case_box.findData(case_id))
    page.evidence_box.setCurrentIndex(page.evidence_box.findData(evidence["id"]))
    page._refresh_owner_choices()
    participant_ids={page.owner_box.itemData(index) for index in range(1,page.owner_box.count())}
    with closing(get_connection(db)) as connection:
        expected_ids={row[0] for row in connection.execute(
            "SELECT id FROM participants WHERE analysis_id=?",(parsed["analysis_id"],))}
    assert participant_ids == expected_ids
    assert page.owner_box.currentData() is None
    alice_id=next(page.owner_box.itemData(index) for index in range(1,page.owner_box.count())
        if page.owner_box.itemText(index)=="Observed Alice")
    page.owner_box.setCurrentIndex(page.owner_box.findData(alice_id))
    assert page._selected_owner_label()=="Observed Alice"
    assert page._selected_owner_label()!="OS-User"
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_analysis_run_stays_disabled_for_modified_working_copy(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"tampered-copy-ui.db"
    cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-TAMPER-1",name="Synthetic",investigator="Tester",analysis_date="2026-11-26",description="Synthetic")
    evidence_manager=EvidenceManager(db,tmp_path/"preserved-tampered")
    source=tmp_path/"chat.txt"; source.write_text("25/11/2026, 08:00 - Ana: test",encoding="utf-8")
    evidence=evidence_manager.import_evidence(case_id,source,"Tester")
    copies=WorkCopyManager(db,tmp_path/"preserved-tampered",tmp_path/"copies-tampered")
    copy=copies.create_work_copy(evidence["id"],"Tester")
    copies.get_work_copy_path(copy["id"]).write_text("changed synthetic copy",encoding="utf-8")
    page=AnalysisPage(cases,evidence_manager,copies,ForensicTaskRunner())
    page.case_box.setCurrentIndex(page.case_box.findData(case_id))
    page._verify_selected_copy()
    _finish_analysis_ui_tasks(page.task_runner,page)
    assert page.copy_box.currentData()==copy["id"]
    assert page._copy_verified_id is None
    assert not page.run_button.isEnabled()
    assert page.copy_status.text()==language_module.tr("analysis.copy_integrity_error")
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_intelligence_page_integrates_analysis_and_fits_small_windows(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"intelligence-ui.db"
    cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-EIE-1",name="Synthetic EIE",investigator="Tester",analysis_date="2026-11-26",description="Synthetic only")
    evidence_manager=EvidenceManager(db,tmp_path/"preserved")
    source=tmp_path/"conversation.txt"; source.write_text("25/11/2026, 08:00 - Ana: local test@example.test",encoding="utf-8")
    evidence=evidence_manager.import_evidence(case_id,source,"Tester")
    copies=WorkCopyManager(db,tmp_path/"preserved",tmp_path/"copies")
    copy=copies.create_work_copy(evidence["id"],"Tester")
    run=AnalysisManager(db,tmp_path/"preserved",tmp_path/"copies").analyze(evidence["id"],copy["id"],actor="Tester",date_format="DMY")
    runner=ForensicTaskRunner(pool=QThreadPool())
    page=IntelligencePage(cases,evidence_manager,copies,runner)
    page.case_box.setCurrentIndex(page.case_box.findData(case_id))
    page.analysis_box.setCurrentIndex(page.analysis_box.findData(run["analysis_id"]))
    assert page.tabs.count()==5
    assert page.run_button.isEnabled()
    viewport=QScrollArea(); viewport.setWidgetResizable(True); viewport.setWidget(page); viewport.show()
    for width,height in ((1280,720),(1366,768),(1920,1080),(680,500)):
        viewport.resize(width,height); _APPLICATION.processEvents()
        assert viewport.horizontalScrollBar().maximum()==0
    page.actor_edit.setText("Tester")
    page.run_intelligence()
    assert runner.pool.waitForDone(10000)
    _APPLICATION.processEvents(); _APPLICATION.processEvents()
    assert page._current_intelligence_run() is not None
    assert page.network_table.rowCount() >= 2
    assert page.progress.value() == 100
    assert not page.cancel_button.isEnabled()
    viewport.close(); page.close(); page.deleteLater()
    QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_intelligence_page_selects_results_for_the_selected_conversation_scope(tmp_path):
    _app(); language_manager=_language_manager(tmp_path)
    db=tmp_path/"scope-ui.db"; preserved=tmp_path/"preserved-scope"; copies_dir=tmp_path/"copies-scope"
    cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-SCOPE-1",name="Synthetic scope",investigator="Tester",
        analysis_date="2026-11-26",description="Synthetic only")
    source=tmp_path/"scoped-export.zip"
    with zipfile.ZipFile(source,"w",zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("one.txt","25/11/2026, 08:00 - Ana: photo-1.png photo-2.png\n")
        archive.writestr("two.txt","25/11/2026, 09:00 - Beto: photo-3.png photo-4.png\n")
        for index in range(1,5):
            image=io.BytesIO(); Image.new("RGB",(24,16),(index*30,80,110)).save(image,format="PNG")
            archive.writestr(f"Media/photo-{index}.png",image.getvalue())
    evidence=EvidenceManager(db,preserved).import_evidence(case_id,source,"Tester")
    copies=WorkCopyManager(db,preserved,copies_dir); copy=copies.create_work_copy(evidence["id"],"Tester")
    analysis=AnalysisManager(db,preserved,copies_dir).analyze(evidence["id"],copy["id"],actor="Tester",date_format="DMY")
    engine=IntelligenceEngine(db,preserved,copies_dir)
    all_run=engine.run(analysis["analysis_id"],actor="Tester")
    from elowen.database.connection import get_connection
    from contextlib import closing
    with closing(get_connection(db)) as connection:
        conversation=connection.execute("SELECT id FROM conversations WHERE analysis_id=? ORDER BY source_name LIMIT 1",
            (analysis["analysis_id"],)).fetchone()["id"]
    scoped_run=engine.run(analysis["analysis_id"],actor="Tester",configuration={"conversation_id":conversation})
    page=IntelligencePage(cases,EvidenceManager(db,preserved),copies,ForensicTaskRunner(pool=QThreadPool()))
    page.case_box.setCurrentIndex(page.case_box.findData(case_id))
    page.analysis_box.setCurrentIndex(page.analysis_box.findData(analysis["analysis_id"]))
    page.intelligence_run_box.setCurrentIndex(page.intelligence_run_box.findData(all_run["intelligence_run_id"]))
    assert page._current_intelligence_run()==all_run["intelligence_run_id"]
    assert page.media_table.rowCount()==4
    expected_references=language_module.tr("intelligence.media_reference_summary",total=1,exact=1,ambiguous=0)
    assert all(expected_references in page.media_table.item(row,0).toolTip() for row in range(4))
    assert page.network_table.rowCount()>=2
    page.conversation_box.setCurrentIndex(page.conversation_box.findData(conversation))
    assert page._current_intelligence_run() is None
    page.intelligence_run_box.setCurrentIndex(page.intelligence_run_box.findData(scoped_run["intelligence_run_id"]))
    assert page._current_intelligence_run()==scoped_run["intelligence_run_id"]
    assert page.media_table.rowCount()==2
    context=page._current_context()
    selected_run=next(item for item in engine.list_runs(case_id)
        if item["id"]==scoped_run["intelligence_run_id"])
    assert page._run_matches_context(selected_run,context)
    wrong_evidence={**selected_run,"evidence_id":"different-synthetic-evidence"}
    assert not page._run_matches_context(wrong_evidence,context)
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()

    reopened=IntelligencePage(cases,EvidenceManager(db,preserved),copies,ForensicTaskRunner(pool=QThreadPool()))
    reopened.case_box.setCurrentIndex(reopened.case_box.findData(case_id))
    reopened.analysis_box.setCurrentIndex(reopened.analysis_box.findData(analysis["analysis_id"]))
    reopened.conversation_box.setCurrentIndex(reopened.conversation_box.findData(conversation))
    assert reopened._current_intelligence_run()==scoped_run["intelligence_run_id"]
    assert reopened.media_table.rowCount()==2
    reopened.close(); reopened.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents(); language_manager.settings.sync()


def test_intelligence_audio_controls_require_audio_selection(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"audio-ui.db"
    cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-AUDIO-1",name="Synthetic",investigator="Tester",
        analysis_date="2026-11-26",description="Synthetic")
    evidence_manager=EvidenceManager(db,tmp_path/"preserved-audio")
    copies=WorkCopyManager(db,tmp_path/"preserved-audio",tmp_path/"copies-audio")
    page=IntelligencePage(cases,evidence_manager,copies,ForensicTaskRunner(pool=QThreadPool()))
    page.actor_edit.setText("Tester"); page._current_intelligence_run=lambda: "synthetic-run"
    page.media_table.setRowCount(1)
    item=QTableWidgetItem("synthetic.ogg"); item.setData(256, "attachment-id"); item.setData(257, "AUDIO")
    item.setData(258,"READABLE"); item.setData(259,"AMBIGUOUS_MATCH")
    page.media_table.setItem(0,0,item); page.media_table.setItem(0,1,QTableWidgetItem("OGG"))
    page.media_table.setCurrentCell(0,0); _APPLICATION.processEvents()
    assert page.play_audio_button.isEnabled()
    assert not page.preview_button.isEnabled()
    item.setData(257, "IMAGE"); page._media_selection_changed()
    assert not page.play_audio_button.isEnabled()
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_media_table_sorting_keeps_attachment_metadata_and_preview_selection_aligned(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"media-table-sort.db"; cases=CaseManager(db)
    cases.create_case(case_number="UI-MEDIA-SORT-1",name="Synthetic",investigator="Tester",
        analysis_date="2026-11-26",description="Synthetic")
    preserved=tmp_path/"preserved-sort"; evidence=EvidenceManager(db,preserved)
    copies=WorkCopyManager(db,preserved,tmp_path/"copies-sort")
    page=IntelligencePage(cases,evidence,copies,ForensicTaskRunner(pool=QThreadPool()))
    page.actor_edit.setText("Tester"); page._current_intelligence_run=lambda: "synthetic-run"
    page.media_table.sortItems(0, Qt.SortOrder.AscendingOrder)
    rows=(
        ("z_synthetic_voice.ogg","OGG",".ogg","Readable","Available","codec: opus","attachment-audio","AUDIO"),
        ("a_synthetic_photo.jpg","JPEG",".jpg","Readable","Available","gps: synthetic","attachment-image","IMAGE"),
    )
    for name,fmt,extension,status,availability,details,identifier,media_type in rows:
        first=page._append_row(page.media_table,(name,fmt,status,availability),identifier)
        first.setToolTip(details)
        first.setData(Qt.ItemDataRole.UserRole+1,media_type)
        first.setData(Qt.ItemDataRole.UserRole+2,"READABLE")
        first.setData(Qt.ItemDataRole.UserRole+3,"AVAILABLE")
    observed={}
    for row in range(page.media_table.rowCount()):
        name=page.media_table.item(row,0)
        observed[name.data(Qt.ItemDataRole.UserRole)]=(name.text(),page.media_table.item(row,1).text(),
            name.toolTip(),name.data(Qt.ItemDataRole.UserRole+1))
    assert observed=={
        "attachment-audio":("z_synthetic_voice.ogg","OGG","codec: opus","AUDIO"),
        "attachment-image":("a_synthetic_photo.jpg","JPEG","gps: synthetic","IMAGE"),
    }
    image_row=next(row for row in range(page.media_table.rowCount())
        if page.media_table.item(row,0).data(Qt.ItemDataRole.UserRole)=="attachment-image")
    page.media_table.setCurrentCell(image_row,0); _APPLICATION.processEvents()
    assert page.preview_button.isEnabled() and not page.play_audio_button.isEnabled()
    page._preview_pixmap=QPixmap(2,2); page._set_image_item_from_source()
    audio_row=next(row for row in range(page.media_table.rowCount())
        if page.media_table.item(row,0).data(Qt.ItemDataRole.UserRole)=="attachment-audio")
    page.media_table.setCurrentCell(audio_row,0); _APPLICATION.processEvents()
    assert page.play_audio_button.isEnabled() and not page.preview_button.isEnabled()
    assert page._preview_pixmap.isNull() and page.preview_item.pixmap().isNull()
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_media_inventory_cells_are_read_only_without_losing_stable_rows(qapplication, tmp_path):
    _language_manager(tmp_path)
    db=tmp_path/"media-read-only.db"; cases=CaseManager(db)
    cases.create_case(case_number="UI-MEDIA-READONLY",name="Synthetic",investigator="Tester",
        analysis_date="2026-12-08",description="Synthetic only")
    preserved=tmp_path/"preserved-read-only"; evidence=EvidenceManager(db,preserved)
    copies=WorkCopyManager(db,preserved,tmp_path/"copies-read-only")
    page=IntelligencePage(cases,evidence,copies,ForensicTaskRunner(pool=QThreadPool()))
    item=page._append_row(page.media_table,
        ("synthetic-original.jpg","JPEG","Readable","Available"),"stable-attachment-id")
    assert page.media_table.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
    assert not (item.flags() & Qt.ItemFlag.ItemIsEditable)
    page.resize(1100, 720); page.set_section(3); page.show(); qapplication.processEvents()
    assert page.media_table.isVisible()
    rect=page.media_table.visualItemRect(item)
    QTest.mouseDClick(page.media_table.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    QTest.keyClicks(page.media_table, "replacement-name.jpg")
    qapplication.processEvents()
    assert item.text() == "synthetic-original.jpg"
    assert item.data(Qt.ItemDataRole.UserRole) == "stable-attachment-id"
    page.media_table.setSortingEnabled(True)
    page.media_table.sortItems(0, Qt.SortOrder.AscendingOrder)
    assert page.media_table.item(0, 0).text() == "synthetic-original.jpg"
    assert page.media_table.item(0, 0).data(Qt.ItemDataRole.UserRole) == "stable-attachment-id"
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); qapplication.processEvents()


def test_media_preview_button_click_uses_selected_attachment_without_boolean_argument(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"preview-button-click.db"; cases=CaseManager(db)
    cases.create_case(case_number="UI-PREVIEW-CLICK-1",name="Synthetic",
        investigator="Tester",analysis_date="2026-11-26",description="Synthetic")
    page=IntelligencePage(cases,EvidenceManager(db,tmp_path/"preserved-preview-click"),
        WorkCopyManager(db,tmp_path/"preserved-preview-click",tmp_path/"copies-preview-click"),
        ForensicTaskRunner(pool=QThreadPool()))
    page.actor_edit.setText("Tester"); page._current_intelligence_run=lambda: "synthetic-run"
    page.media_table.setRowCount(1)
    item=QTableWidgetItem("photo.jpg"); item.setData(256,"attachment-image")
    item.setData(257,"IMAGE"); item.setData(258,"READABLE"); item.setData(259,"AVAILABLE")
    page.media_table.setItem(0,0,item); page.media_table.setItem(0,1,QTableWidgetItem("JPEG"))
    page.media_table.setCurrentCell(0,0); _APPLICATION.processEvents()
    assert page.preview_button.isEnabled()
    calls=[]
    page.preview_selected_image=lambda *args,**kwargs: calls.append((args,kwargs))
    page.preview_button.click()
    # QPushButton.clicked carries a bool.  The slot must not receive it as an
    # attachment identifier or the selected image is rejected as False.
    assert calls == [((),{})]
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_media_layout_migration_restores_visible_inspector_and_sane_volumes(tmp_path):
    _app(); manager=_language_manager(tmp_path); settings=manager.settings
    settings.setValue("media/layout_version",1)
    settings.setValue("media/inspector_collapsed",True)
    settings.setValue("media/studio_splitter",[352,618,0])
    settings.setValue("media/context_splitter",[520,150])
    settings.setValue("media/audio_volume",10)
    settings.setValue("media/video_volume",5)
    db=tmp_path/"layout-migration.db"; cases=CaseManager(db)
    cases.create_case(case_number="UI-LAYOUT-MIGRATION-1",name="Synthetic",
        investigator="Tester",analysis_date="2026-11-26",description="Synthetic")
    page=IntelligencePage(cases,EvidenceManager(db,tmp_path/"preserved-layout"),
        WorkCopyManager(db,tmp_path/"preserved-layout",tmp_path/"copies-layout"),
        ForensicTaskRunner(pool=QThreadPool()))
    page.resize(1240,750); page.show(); page.set_section(3); _APPLICATION.processEvents()
    page._restore_media_preferences(); page._ensure_media_layout(prefer_proportions=True)
    _APPLICATION.processEvents()
    sizes=page.media_splitter.sizes()
    assert len(sizes)==3 and all(size>0 for size in sizes)
    assert page.inspector_toggle.isChecked() and not page._inspector_collapsed
    assert page.audio_volume_slider.value()>=25 and page.video_volume_slider.value()>=25
    page._save_media_preferences()
    assert settings.value("media/layout_version",0,type=int)==2
    saved=settings.value("media/studio_splitter")
    assert isinstance(saved,(list,tuple)) and len(saved)==3 and all(int(size)>0 for size in saved)
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_media_studio_compact_controls_keep_viewer_and_inspector_visible(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"compact-media.db"; cases=CaseManager(db)
    cases.create_case(case_number="UI-COMPACT-MEDIA-1",name="Synthetic",
        investigator="Tester",analysis_date="2026-11-26",description="Synthetic")
    page=IntelligencePage(cases,EvidenceManager(db,tmp_path/"preserved-compact"),
        WorkCopyManager(db,tmp_path/"preserved-compact",tmp_path/"copies-compact"),
        ForensicTaskRunner(pool=QThreadPool()))
    page.resize(1240,750); page.show(); page.set_section(3)
    page._ensure_media_layout(prefer_proportions=True); _APPLICATION.processEvents()
    sizes=page.media_splitter.sizes()
    assert sizes[0]>=200 and sizes[1]>=500 and sizes[2]>=190
    assert page.media_viewer_empty.wordWrap()
    # QStackedWidget reports the maximum page hint (566 px for the video
    # controls); the responsive contract is the allocated, usable geometry.
    assert page.media_viewer_stack.width()>=500
    assert page.image_controls.minimumSizeHint().width()<=500
    assert page.audio_controls.minimumSizeHint().width()<=500
    page.media_viewer_stack.setCurrentWidget(page.video_controls)
    _APPLICATION.processEvents()
    assert page.video_controls.width()>=500
    for control in (page.video_play_button, page.video_pause_button,
                    page.video_stop_button, page.video_fullscreen_button,
                    page.video_previous_frame_button, page.video_next_frame_button,
                    page.video_export_button, page.video_gallery_toggle,
                    page.video_mute_button):
        assert control.isVisible()
        assert page.video_controls.rect().contains(control.geometry())
    assert page.width()>=page.minimumSizeHint().width()
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_audio_selection_shows_known_duration_before_decode(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"audio-duration-hint.db"; cases=CaseManager(db)
    cases.create_case(case_number="UI-AUDIO-HINT-1",name="Synthetic",
        investigator="Tester",analysis_date="2026-11-26",description="Synthetic")
    page=IntelligencePage(cases,EvidenceManager(db,tmp_path/"preserved-audio-hint"),
        WorkCopyManager(db,tmp_path/"preserved-audio-hint",tmp_path/"copies-audio-hint"),
        ForensicTaskRunner(pool=QThreadPool()))
    page.actor_edit.setText("Tester"); page._current_intelligence_run=lambda: "synthetic-run"
    page.media_table.setRowCount(1)
    item=QTableWidgetItem("voice.ogg"); item.setData(256,"attachment-audio")
    item.setData(257,"AUDIO"); item.setData(258,"READABLE"); item.setData(259,"AVAILABLE")
    page.media_table.setItem(0,0,item); page.media_table.setItem(0,1,QTableWidgetItem("OGG"))
    page._media_metadata_by_attachment["attachment-audio"]={
        "metadata":{"audio":{"duration_seconds":2.5}},"references":()}
    page.media_table.setCurrentCell(0,0); page._media_selection_changed()
    assert page._audio_sink is None
    assert page.audio_position_slider.maximum()==2500
    assert page.audio_time_label.text()=="00:00 / 00:03"
    assert not page.audio_position_slider.isEnabled()
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_media_preview_restores_rendered_dimensions_and_id_after_format_sort(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"preview-presentation.db"; cases=CaseManager(db)
    page=IntelligencePage(cases,EvidenceManager(db,tmp_path/"preserved-preview-presentation"),
        WorkCopyManager(db,tmp_path/"preserved-preview-presentation",tmp_path/"copies-preview-presentation"),
        ForensicTaskRunner(pool=QThreadPool()))
    context={"case_id":1,"evidence_id":"synthetic-evidence","work_copy_id":"synthetic-copy",
        "analysis_id":"synthetic-analysis"}
    page._current_context=lambda: context
    page.actor_edit.setText("Synthetic examiner")
    def seed_inventory(first_format):
        for identifier,fmt in (("attachment-image",first_format),("attachment-other","JPEG")):
            page._media_metadata_by_attachment[identifier]={**context,"intelligence_run_id":None,
                "original_name":f"Media/{identifier}.png","media_type":"IMAGE","status":"NOT_ANALYZED",
                "availability":"AVAILABLE","metadata":{},"references":(),"sha256":"a"*64,
                "format_detected":fmt,"decoding_status":"NOT_REQUESTED"}
            item=page._append_row(page.media_table,(identifier,fmt,"", ""),identifier)
            item.setData(Qt.ItemDataRole.UserRole+1,"IMAGE")
            item.setData(Qt.ItemDataRole.UserRole+2,"NOT_ANALYZED")
            item.setData(Qt.ItemDataRole.UserRole+3,"AVAILABLE")
    seed_inventory("AAA")
    row=next(row for row in range(page.media_table.rowCount())
        if page.media_table.item(row,0).data(Qt.ItemDataRole.UserRole)=="attachment-image")
    page.media_table.setCurrentCell(row,0); page._media_selection_changed()
    preview=io.BytesIO(); Image.new("RGB",(7,5),(25,95,55)).save(preview,format="PNG")
    # Application result dimensions describe the source; the decoded PNG is
    # a smaller presentation derivative, not a source image of that size.
    page._task_succeeded("preview",{**context,"attachment_id":"attachment-image",
        "intelligence_run_id":None,"media_sha256":"a"*64,"png":preview.getvalue(),
        "format":"PNG","width":3072,"height":2048})
    assert page._media_metadata_by_attachment["attachment-image"]["preview_dimensions"]==(7,5)
    state=page._capture_media_view_state()
    page._clear_run_views(); seed_inventory("AAA")
    page.media_table.sortItems(1,Qt.SortOrder.AscendingOrder)
    page.media_search.setText("attachment-image")
    assert page.media_table.item(0,0).data(Qt.ItemDataRole.UserRole)=="attachment-image"
    assert page._restore_media_view_state(state)
    assert page.media_table.currentRow()==1
    assert page.media_table.currentItem().data(Qt.ItemDataRole.UserRole)=="attachment-image"
    assert not page.media_table.isRowHidden(1) and page.media_table.isRowHidden(0)
    record=page._media_metadata_by_attachment["attachment-image"]
    assert record["decoding_status"]=="PREVIEWED" and record["preview_dimensions"]==(7,5)
    assert record["format_detected"]=="PNG" and record["metadata"]=={}
    assert not page.preview_item.pixmap().isNull() and not page.runner.active_tasks
    _APPLICATION.processEvents()
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_audio_duration_hint_rejects_nonfinite_and_bounds_qt_slider_range(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"audio-duration-bounds.db"; cases=CaseManager(db)
    page=IntelligencePage(cases,EvidenceManager(db,tmp_path/"preserved-duration-bounds"),
        WorkCopyManager(db,tmp_path/"preserved-duration-bounds",tmp_path/"copies-duration-bounds"),
        ForensicTaskRunner(pool=QThreadPool()))
    for duration,expected in ((None,0),("invalid",0),(-3,0),(float("nan"),0),
            (float("inf"),0),(float("-inf"),0),(10**12,2_147_483_647),(1.012,1012)):
        page._media_metadata_by_attachment["attachment-audio"]={
            "metadata":{"duration_seconds":duration}}
        page._apply_audio_duration_hint("attachment-audio")
        assert page.audio_position_slider.maximum()==expected
        assert not page.audio_position_slider.isEnabled()
        assert page._audio_sink is None
        assert page._media_metadata_by_attachment["attachment-audio"]["metadata"]["duration_seconds"] is duration
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_media_search_preserves_literal_member_paths_and_duplicate_basename_ids(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"member-path-search.db"; cases=CaseManager(db)
    page=IntelligencePage(cases,EvidenceManager(db,tmp_path/"preserved-member-search"),
        WorkCopyManager(db,tmp_path/"preserved-member-search",tmp_path/"copies-member-search"),
        ForensicTaskRunner(pool=QThreadPool()))
    page.actor_edit.setText("Synthetic examiner")
    for identifier,name in (("attachment-one","Media/one/photo.png"),
            ("attachment-two","Media/two/photo.png")):
        page._media_metadata_by_attachment[identifier]={"original_name":name,
            "media_type":"IMAGE","status":"NOT_ANALYZED","availability":"AMBIGUOUS_MATCH",
            "metadata":{},"references":(),"sha256":"a"*64}
        item=page._append_row(page.media_table,("photo.png","PNG","", ""),identifier)
        item.setToolTip(name)
        item.setData(Qt.ItemDataRole.UserRole+1,"IMAGE")
        item.setData(Qt.ItemDataRole.UserRole+2,"NOT_ANALYZED")
        item.setData(Qt.ItemDataRole.UserRole+3,"AMBIGUOUS_MATCH")
    page.media_table.sortItems(0,Qt.SortOrder.DescendingOrder)
    page.media_search.setText("media/one/")
    visible=[page.media_table.item(row,0) for row in range(page.media_table.rowCount())
        if not page.media_table.isRowHidden(row)]
    assert len(visible)==1 and visible[0].data(Qt.ItemDataRole.UserRole)=="attachment-one"
    assert visible[0].text()=="photo.png" and visible[0].toolTip()=="Media/one/photo.png"
    page.media_table.setCurrentItem(visible[0]); page._media_selection_changed()
    assert page.preview_button.isEnabled()
    page.media_search.setText("Media/two/")
    assert page.media_table.currentRow()==-1 and not page.preview_button.isEnabled()
    visible_ids={page.media_table.item(row,0).data(Qt.ItemDataRole.UserRole)
        for row in range(page.media_table.rowCount()) if not page.media_table.isRowHidden(row)}
    assert visible_ids=={"attachment-two"}
    assert page._media_metadata_by_attachment["attachment-one"]["original_name"]=="Media/one/photo.png"
    assert not page.runner.active_tasks
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_media_playback_buttons_keep_preferred_widths_in_compact_viewer(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"playback-button-widths.db"; cases=CaseManager(db)
    page=IntelligencePage(cases,EvidenceManager(db,tmp_path/"preserved-button-widths"),
        WorkCopyManager(db,tmp_path/"preserved-button-widths",tmp_path/"copies-button-widths"),
        ForensicTaskRunner(pool=QThreadPool()))
    page.resize(1020,708); page.show(); page.set_section(3)
    for controls,buttons in ((page.audio_controls,(page.play_audio_button,page.pause_audio_button,
            page.resume_audio_button,page.stop_audio_button,page.audio_test_button)),
            (page.video_controls,(page.video_play_button,page.video_pause_button,
            page.video_stop_button,page.video_fullscreen_button,page.video_previous_frame_button,
            page.video_next_frame_button,page.video_export_button))):
        page.media_viewer_stack.setCurrentWidget(controls)
        page._ensure_media_layout(prefer_proportions=True); _APPLICATION.processEvents()
        for button in buttons:
            assert button.sizePolicy().horizontalPolicy()==QSizePolicy.Policy.Preferred
            assert not button.isHidden() and button.width()>0
            assert button.geometry().right()<button.parentWidget().width()
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()


def test_media_display_name_uses_member_basename_only():
    from elowen.ui.intelligence_page import _media_display_name
    assert _media_display_name("Media/one/photo.jpg")=="photo.jpg"
    assert _media_display_name("Media\\two\\voice.ogg")=="voice.ogg"
    assert _media_display_name("")==""


def test_audio_format_negotiation_uses_only_device_supported_pcm_formats():
    class Device:
        def isNull(self): return False
        def preferredFormat(self):
            fmt=QAudioFormat(); fmt.setSampleRate(48000); fmt.setChannelCount(2)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Float); return fmt
        def supportedSampleFormats(self): return [QAudioFormat.SampleFormat.Float]
        def isFormatSupported(self,fmt):
            return (fmt.sampleRate(),fmt.channelCount(),fmt.sampleFormat()) == (44100,1,QAudioFormat.SampleFormat.Float)

    assert IntelligencePage._audio_format_for_device(Device()) == (44100,1,"flt")


def test_audio_format_negotiation_prefers_the_verified_video_pcm_route():
    class Device:
        def isNull(self): return False
        def preferredFormat(self):
            fmt=QAudioFormat(); fmt.setSampleRate(44100); fmt.setChannelCount(1)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Float); return fmt
        def supportedSampleFormats(self):
            return [QAudioFormat.SampleFormat.Float, QAudioFormat.SampleFormat.Int16]
        def isFormatSupported(self,fmt):
            return (fmt.sampleRate(),fmt.channelCount(),fmt.sampleFormat()) == (
                48000,2,QAudioFormat.SampleFormat.Int16)

    assert IntelligencePage._audio_format_for_device(Device()) == (48000,2,"s16")


def test_audio_sink_pause_resume_seek_volume_and_buffer_lifetime(tmp_path,monkeypatch):
    _app(); _language_manager(tmp_path)
    import elowen.ui.intelligence_page as intelligence_ui

    class Signal:
        def __init__(self): self.callbacks=[]
        def connect(self,callback): self.callbacks.append(callback)
        def emit(self,value):
            for callback in tuple(self.callbacks): callback(value)
    class Device:
        def isNull(self): return False
        def id(self): return b"synthetic-output"
        def isFormatSupported(self,fmt): return True
    class Sink:
        instances=[]
        def __init__(self,device,audio_format,parent):
            self.device=device; self.audio_format=audio_format; self._state=QAudio.State.ActiveState
            self.stateChanged=Signal(); self._volume=0.0; self.buffer=None; self.processed=250_000
            self.__class__.instances.append(self)
        def error(self): return QAudio.Error.NoError
        def state(self): return self._state
        def volume(self): return self._volume
        def setVolume(self,value): self._volume=value
        def start(self,buffer):
            self.buffer=buffer; self._state=QAudio.State.ActiveState
            self.stateChanged.emit(self._state)
        def suspend(self):
            self._state=QAudio.State.SuspendedState; self.stateChanged.emit(self._state)
        def resume(self):
            self._state=QAudio.State.ActiveState; self.stateChanged.emit(self._state)
        def processedUSecs(self): return self.processed
        def stop(self):
            self._state=QAudio.State.StoppedState; self.stateChanged.emit(self._state)
        def deleteLater(self): pass

    monkeypatch.setattr(intelligence_ui,"QAudioSink",Sink)
    db=tmp_path/"audio-sink-ui.db"; cases=CaseManager(db)
    cases.create_case(case_number="UI-AUDIO-SINK-1",name="Synthetic",investigator="Tester",
        analysis_date="2026-11-26",description="Synthetic")
    preserved=tmp_path/"preserved-audio-sink"; evidence=EvidenceManager(db,preserved)
    copies=WorkCopyManager(db,preserved,tmp_path/"copies-audio-sink")
    page=IntelligencePage(cases,evidence,copies,ForensicTaskRunner(pool=QThreadPool()))
    page._selected_audio_device=lambda:Device()
    page._start_audio_playback({"pcm":b"\x00\x00"*96000,"sample_rate_hz":48000,
        "channels":1,"sample_format":"s16","duration_seconds":2.0,"output_device_id":b"synthetic-output"})
    sink=Sink.instances[-1]
    assert sink.buffer is page._audio_buffer and page._audio_buffer.isOpen()
    assert sink.volume()==0.8 and page.pause_audio_button.isEnabled()
    page.pause_audio(); assert sink.state()==QAudio.State.SuspendedState and page.resume_audio_button.isEnabled()
    page.resume_audio(); assert sink.state()==QAudio.State.ActiveState and page.pause_audio_button.isEnabled()
    page.audio_volume_slider.setValue(35); assert sink.volume()==0.35
    page.audio_position_slider.setValue(1000); page._seek_audio()
    assert sink.buffer.pos()==48000*2
    sink.processed=0
    sink.stateChanged.emit(QAudio.State.IdleState)
    assert page._audio_sink is sink
    assert "00:01 / 00:02" in page.audio_time_label.text()
    assert "sin error Qt" in page.audio_diagnostic_label.text() or "without Qt error" in page.audio_diagnostic_label.text()
    old_callback=sink.stateChanged.callbacks[0]
    page._start_audio_playback({"pcm":b"\x00\x00"*96000,"sample_rate_hz":48000,
        "channels":1,"sample_format":"s16","duration_seconds":2.0,
        "output_device_id":b"synthetic-output"})
    replacement=Sink.instances[-1]
    old_callback(QAudio.State.StoppedState)
    assert page._audio_sink is replacement
    page._audio_buffer.seek(page._audio_buffer.size())
    replacement.processed=2_000_000
    replacement.stateChanged.callbacks[0](QAudio.State.IdleState)
    assert page._audio_sink is None
    assert page.audio_time_label.text()=="00:02 / 00:02"
    assert "Qt reported an audio output error" not in page.audio_diagnostic_label.text()
    page.stop_audio(); assert page._audio_sink is None and not page.audio_position_slider.isEnabled()
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_selected_message_opens_its_synthetic_attachment_with_original_text(tmp_path):
    _app(); _language_manager(tmp_path)
    generated=generate_multimedia_scenario(tmp_path/"synthetic media route")
    archive=generated["output_directory"]/generated["archive"]["filename"]
    db=tmp_path/"message-media-route.db"; cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-MEDIA-ROUTE-1",name="Synthetic",investigator="Tester",
        analysis_date="2026-11-27",description="Synthetic only")
    preserved=tmp_path/"preserved-route"; copies_root=tmp_path/"copies-route"
    evidence_manager=EvidenceManager(db,preserved)
    evidence=evidence_manager.import_evidence(case_id,archive,"Tester")
    copies=WorkCopyManager(db,preserved,copies_root)
    copy=copies.create_work_copy(evidence["id"],"Tester")
    analysis=AnalysisManager(db,preserved,copies_root).analyze(evidence["id"],copy["id"],
        actor="Tester",date_format="DMY",conversation_type="AUTO")
    page=AnalysisPage(cases,evidence_manager,copies,ForensicTaskRunner(pool=QThreadPool()))
    page.case_box.addItem("Synthetic case",case_id)
    page.case_box.setCurrentIndex(page.case_box.findData(case_id))
    page.analysis_box.addItem("Synthetic analysis",analysis["analysis_id"])
    page.analysis_box.setCurrentIndex(page.analysis_box.findData(analysis["analysis_id"]))
    page.refresh_results()
    message_row=next(row for row in range(page.message_table.rowCount())
        if "gps_photo.jpg" in page.message_table.item(row,4).text())
    message_item=page.message_table.item(message_row,0)
    page.message_table.setCurrentCell(message_row,0); _APPLICATION.processEvents()
    assert message_item.data(Qt.ItemDataRole.UserRole)
    assert page.open_media_button.isEnabled()
    attachment_row=next(row for row in range(page.attachment_table.rowCount())
        if page.attachment_table.item(row,0).text()=="gps_photo.jpg")
    assert "gps_photo.jpg" in page.attachment_table.item(attachment_row,7).text()
    assert page.attachment_table.item(attachment_row,7).text()!=page.attachment_table.item(attachment_row,0).data(Qt.ItemDataRole.UserRole)
    spy=QSignalSpy(page.open_multimedia_requested)
    page.open_media_button.click()
    assert spy.count()==1
    args=spy.at(0)
    assert args[0]==case_id and args[1]==analysis["analysis_id"]
    assert isinstance(args[2],list) and len(args[2])==1
    intelligence=IntelligencePage(cases,evidence_manager,copies,ForensicTaskRunner(pool=QThreadPool()))
    intelligence.actor_edit.setText("Synthetic examiner")
    assert intelligence.apply_context({"case_id":case_id,"analysis_id":analysis["analysis_id"],
        "evidence_id":evidence["id"],"work_copy_id":copy["id"]})
    finished=QSignalSpy(intelligence.runner.finished)
    assert intelligence.open_media_from_analysis(args[0],args[1],args[2])
    assert intelligence.tabs.currentIndex()==3
    assert intelligence._current_intelligence_run() is None
    assert _wait_for_signal(intelligence.runner.finished,lambda:finished.count()==1)
    assert not intelligence._preview_pixmap.isNull()
    assert intelligence._last_media_navigation_resolution.reason=="PREVIEW_COMPLETED"
    with closing(get_connection(db)) as connection:
        source_message=connection.execute("SELECT text_original FROM messages WHERE id=?",
            (message_item.data(Qt.ItemDataRole.UserRole),)).fetchone()
    assert source_message and source_message["text_original"]=="gps_photo.jpg (archivo adjunto)"
    intelligence.close(); intelligence.deleteLater()
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_selected_message_opens_a_physical_attachment_referenced_by_multiple_messages(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"multi-reference-route.db"; cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-MEDIA-REPEAT-1",name="Synthetic",investigator="Tester",
        analysis_date="2026-11-27",description="Synthetic only")
    source=tmp_path/"repeated-reference.zip"
    pixels=Image.new("RGB",(24,18),(40,120,60)); image_io=io.BytesIO(); pixels.save(image_io,"JPEG")
    with zipfile.ZipFile(source,"w",zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("chat.txt","25/11/2026, 08:00 - Ana: shared.jpg\n25/11/2026, 08:01 - Beto: shared.jpg\n")
        archive.writestr("Media/shared.jpg",image_io.getvalue())
    preserved=tmp_path/"preserved-repeat"; copies_root=tmp_path/"copies-repeat"
    evidence=EvidenceManager(db,preserved).import_evidence(case_id,source,"Tester")
    copies=WorkCopyManager(db,preserved,copies_root); copy=copies.create_work_copy(evidence["id"],"Tester")
    analysis=AnalysisManager(db,preserved,copies_root).analyze(evidence["id"],copy["id"],actor="Tester",date_format="DMY")
    page=AnalysisPage(cases,EvidenceManager(db,preserved),copies,ForensicTaskRunner(pool=QThreadPool()))
    page.case_box.addItem("Synthetic case",case_id); page.case_box.setCurrentIndex(page.case_box.findData(case_id))
    page.analysis_box.addItem("Synthetic analysis",analysis["analysis_id"]); page.analysis_box.setCurrentIndex(page.analysis_box.findData(analysis["analysis_id"]))
    page.refresh_results()
    row=next(row for row in range(page.message_table.rowCount()) if "shared.jpg" in page.message_table.item(row,4).text())
    message=page.message_table.item(row,0); page.message_table.setCurrentCell(row,0); _APPLICATION.processEvents()
    assert page.open_media_button.isEnabled()
    spy=QSignalSpy(page.open_multimedia_requested); page.open_media_button.click()
    assert spy.count()==1 and len(spy.at(0)[2])==1
    with closing(get_connection(db)) as connection:
        physical=connection.execute("SELECT COUNT(*) FROM attachments WHERE analysis_id=? AND sha256 IS NOT NULL",
            (analysis["analysis_id"],)).fetchone()[0]
        relation_count=connection.execute("SELECT COUNT(*) FROM attachment_message_references WHERE analysis_id=? AND message_id=?",
            (analysis["analysis_id"],message.data(Qt.ItemDataRole.UserRole))).fetchone()[0]
    assert physical==1 and relation_count==1
    assert page.attachment_table.rowCount()==1
    assert page.attachment_reference_table.rowCount()==2
    statuses={page.attachment_reference_table.item(i,1).text() for i in range(page.attachment_reference_table.rowCount())}
    assert statuses=={language_module.tr("analysis.reference_status.EXACT_NAME_MATCH")}
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_internal_video_controls_play_pause_seek_stop_and_export_state(tmp_path, monkeypatch):
    _app(); _language_manager(tmp_path)
    generated=generate_multimedia_scenario(tmp_path/"video-source-synthetic")
    generated_zip=generated["output_directory"]/generated["archive"]["filename"]
    with zipfile.ZipFile(generated_zip) as source_archive:
        video_payload=source_archive.read("video_h264.mp4")
    source=tmp_path/"ambiguous-video-synthetic.zip"
    with zipfile.ZipFile(source,"w",zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("chat_individual.txt",
            "25/11/2026, 10:00 - Ana sintética: video_h264.mp4 (archivo adjunto)\n")
        archive.writestr("chat_grupal.txt",
            "25/11/2026, 11:00 - Bruno sintético: video_h264.mp4 (archivo adjunto)\n")
        archive.writestr("Media/one/video_h264.mp4",video_payload)
        archive.writestr("Media/two/video_h264.mp4",video_payload)

    db=tmp_path/"video-ui.db"; cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-VIDEO-1",name="Synthetic",investigator="Tester",
        analysis_date="2026-11-26",description="Synthetic")
    preserved=tmp_path/"preserved-video"; evidence=EvidenceManager(db,preserved)
    imported=evidence.import_evidence(case_id,source,"Tester")
    copies_root=tmp_path/"copies-video"; copies=WorkCopyManager(db,preserved,copies_root)
    work_copy=copies.create_work_copy(imported["id"],"Tester")
    analysis=AnalysisManager(db,preserved,copies_root).analyze(imported["id"],work_copy["id"],
        actor="Tester",date_format="DMY",conversation_type="AUTO")
    service=MultimediaService(db,evidence,copies)
    inventory=service.list_analysis_attachments(case_id=case_id,evidence_id=imported["id"],
        work_copy_id=work_copy["id"],analysis_id=analysis["analysis_id"])
    selected=next(record for record in inventory if record.original_name=="Media/one/video_h264.mp4")
    assert selected.availability=="AVAILABLE"
    assert any(reference.match_status=="AMBIGUOUS_MATCH" for reference in selected.references)

    eie=IntelligenceEngine(db,preserved,copies_root).run(analysis["analysis_id"],actor="Tester")
    assert eie["status"]=="COMPLETED"
    page=IntelligencePage(cases,evidence,copies,ForensicTaskRunner(pool=QThreadPool()))
    page.actor_edit.setText("Tester")
    context={"case_id":case_id,"analysis_id":analysis["analysis_id"],
        "evidence_id":imported["id"],"work_copy_id":work_copy["id"],
        "intelligence_run_id":eie["intelligence_run_id"]}
    assert page.apply_context(context)
    assert page._current_intelligence_run()==eie["intelligence_run_id"]
    video_row=next(row for row in range(page.media_table.rowCount())
        if page.media_table.item(row,0).data(Qt.ItemDataRole.UserRole)==selected.attachment_id)
    page.media_table.setCurrentCell(video_row,0); _APPLICATION.processEvents()
    item=page.media_table.item(video_row,0)
    assert item.data(Qt.ItemDataRole.UserRole+3)=="AVAILABLE"
    assert item.data(Qt.ItemDataRole.UserRole+2)=="READABLE"
    assert any(reference.match_status=="AMBIGUOUS_MATCH"
        for reference in page._media_metadata_by_attachment[selected.attachment_id]["references"])
    assert "ambigu" in page.video_status_label.text().casefold()
    assert page.video_play_button.isEnabled()

    finished=QSignalSpy(page.runner.completed)
    page.video_play_button.click()
    assert _wait_for_signal(page.runner.completed,lambda:finished.count()==1)
    terminal=finished.at(0)[0]
    assert terminal.state.value=="SUCCEEDED" and terminal.error_message is None
    assert page._video_attachment_id==selected.attachment_id
    assert page._video_run_id==eie["intelligence_run_id"]
    assert page._video_source_sha256==selected.sha256
    assert page.video_frame_gallery.count()==len(page._video_frames)>0
    assert not page._video_current_pixmap.isNull()
    assert page._video_timer.isActive() and page.video_pause_button.isEnabled()
    page.set_section(3)
    page.resize(1280, 720)
    page.show()
    _APPLICATION.processEvents()
    viewer_geometry = page.video_label.geometry()
    for frame_index in range(len(page._video_frames)):
        page._display_video_frame(frame_index)
        _APPLICATION.processEvents()
        assert page.video_label.geometry() == viewer_geometry
    for frame_size in (QSize(640, 360), QSize(360, 640), QSize(960, 540)):
        frame = QPixmap(frame_size)
        frame.fill(Qt.GlobalColor.darkGreen)
        page._video_current_pixmap = frame
        page._render_video_pixmap()
        _APPLICATION.processEvents()
        assert page.video_label.geometry() == viewer_geometry

    page.pause_video()
    assert not page._video_timer.isActive() and page.video_play_button.isEnabled()
    page.play_video()
    assert page._video_timer.isActive()
    page.pause_video()
    page._seek_video(page.video_slider.maximum()*3//4)
    assert page._video_position_ms==page.video_slider.value()
    assert page._video_frame_index>0
    page.stop_video()
    assert page.video_slider.value()==0 and page._video_frame_index==0
    assert page.video_export_button.isEnabled()

    from PySide6.QtWidgets import QFileDialog
    export_path=tmp_path/"verified-synthetic-frame.png"
    monkeypatch.setattr(QFileDialog,"getSaveFileName",lambda *_args,**_kwargs:
        (str(export_path),"PNG (*.png)"))
    page.export_video_frame()
    assert export_path.is_file() and not QImage(str(export_path)).isNull()
    with closing(get_connection(db)) as connection:
        export_event=connection.execute("SELECT details_json FROM audit_events "
            "WHERE event_type='MEDIA_VIDEO_FRAME_EXPORTED' ORDER BY id DESC LIMIT 1").fetchone()
    assert export_event
    export_details=json.loads(export_event["details_json"])
    assert export_details["attachment_id"]==selected.attachment_id
    assert export_details["media_sha256"]==selected.sha256
    assert evidence.audit.verify_chain()["valid"]
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_multimedia_properties_are_localized_readable_and_bounded(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"media-properties.db"; cases=CaseManager(db)
    cases.create_case(case_number="UI-META-1",name="Synthetic",investigator="Tester",
        analysis_date="2026-11-26",description="Synthetic")
    evidence=EvidenceManager(db,tmp_path/"preserved-meta")
    copies=WorkCopyManager(db,tmp_path/"preserved-meta",tmp_path/"copies-meta")
    page=IntelligencePage(cases,evidence,copies,ForensicTaskRunner(pool=QThreadPool()))
    page._media_metadata_by_attachment["media-1"]={"metadata":{"width":640,"height":480,"gps_coordinates":{"latitude":1.25,"longitude":-2.5},
        "sample_rate_hz":48000,"duration_seconds":1.25,"bit_rate_bps":128000},
        "warnings":[],"sha256":"a"*64,"size_bytes":1234,"status":"READABLE",
        "availability":"AMBIGUOUS_MATCH","media_type":"IMAGE","original_name":"synthetic image.jpg",
        "format_detected":"JPEG","declared_extension":".jpg","evidence_id":"synthetic-evidence",
        "analysis_id":"synthetic-analysis","intelligence_run_id":"synthetic-run"}
    page._show_media_properties("media-1")
    rendered=" ".join(page.media_properties.topLevelItem(group).child(child).text(1)
        for group in range(page.media_properties.topLevelItemCount())
        for child in range(page.media_properties.topLevelItem(group).childCount()))
    groups=" ".join(page.media_properties.topLevelItem(group).text(0)
        for group in range(page.media_properties.topLevelItemCount()))
    assert "Latitud: 1.25" in rendered and "Longitud: -2.5" in rendered
    assert "1.21 KiB" in rendered and "640 x 480 px" in rendered
    assert "synthetic-evidence" in rendered and "synthetic-run" in rendered
    assert "Integridad" in groups and "Procedencia" in groups and "Limitaciones" in groups
    assert "{" not in rendered
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_multimedia_property_units_and_video_modes_are_distinct():
    import elowen.ui.intelligence_page as intelligence_ui
    from elowen.ui.language_manager import tr

    assert intelligence_ui._format_bytes(512) == "512 B"
    assert intelligence_ui._format_bytes(1536) == "1.50 KiB"
    assert intelligence_ui._format_frequency(48000) == "48 kHz"
    assert intelligence_ui._format_bitrate(128000) == "128 kbit/s"
    assert intelligence_ui._format_duration(2.5) == "2.5 s"
    assert intelligence_ui._format_frame_rate("30000/1001") == "29.97 FPS"
    assert intelligence_ui._format_dimensions(640, 480) == "640 x 480 px"
    assert tr("intelligence.video_play") == "Reproducir video"
    assert tr("intelligence.video_playback_limit") != tr("intelligence.video_play")


def test_video_clock_uses_audio_processed_delta_after_seek_and_pause(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"video-clock.db"; cases=CaseManager(db)
    cases.create_case(case_number="UI-VIDEO-CLOCK",name="Synthetic",investigator="Tester",
        analysis_date="2026-11-26",description="Synthetic")
    evidence=EvidenceManager(db,tmp_path/"preserved-clock")
    copies=WorkCopyManager(db,tmp_path/"preserved-clock",tmp_path/"copies-clock")
    page=IntelligencePage(cases,evidence,copies,ForensicTaskRunner(pool=QThreadPool()))
    class ClockSink:
        def __init__(self): self.processed=350_000; self.current_state=QAudio.State.ActiveState
        def processedUSecs(self): return self.processed
        def state(self): return self.current_state
        def suspend(self): self.current_state=QAudio.State.SuspendedState
        def resume(self): self.current_state=QAudio.State.ActiveState
        def stop(self): self.current_state=QAudio.State.StoppedState
    page._video_audio_sink=ClockSink(); page._video_audio_duration_ms=2000
    page.video_slider.setRange(0,2000)
    page._video_audio_processed_base_us=100_000; page._video_clock_base_ms=500
    assert page._video_audio_position_ms()==750
    page.pause_video()
    assert page._video_position_ms==750
    assert page._video_audio_sink.state()==QAudio.State.SuspendedState
    page._video_audio_sink.processed=900_000
    page._video_frames=[{"timestamp_seconds":0.0,"jpeg":b""}]
    page._video_position_ms=750; page.video_slider.setRange(0,2000)
    page.play_video()
    assert page._video_audio_position_ms()==750
    page.pause_video()
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_image_viewer_fit_zoom_and_rotation_are_display_only(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"image-controls.db"; cases=CaseManager(db)
    cases.create_case(case_number="UI-IMAGE-1",name="Synthetic",investigator="Tester",
        analysis_date="2026-11-26",description="Synthetic")
    evidence=EvidenceManager(db,tmp_path/"preserved-image")
    copies=WorkCopyManager(db,tmp_path/"preserved-image",tmp_path/"copies-image")
    page=IntelligencePage(cases,evidence,copies,ForensicTaskRunner(pool=QThreadPool()))
    page.resize(900,650); page.show(); _APPLICATION.processEvents()
    page.media_viewer_stack.setCurrentWidget(page.image_controls)
    original=QImage(120,60,QImage.Format.Format_RGB32); original.fill(0xff335577)
    page._preview_pixmap=QPixmap.fromImage(original)
    page._preview_attachment_id="synthetic-image"
    assert page._set_image_item_from_source()
    page.zoom_slider.setValue(100); page._set_zoom(100)
    assert page.preview_item.pixmap().size()==QSize(120,60)
    assert page.preview_item.scene() is page.image_scene and page.preview_item.isVisible()
    assert page.preview_view.viewport().width()>1 and page.preview_view.viewport().height()>1
    rendered=page.preview_view.viewport().grab().toImage()
    assert not rendered.isNull()
    assert rendered.pixelColor(rendered.width()//2, rendered.height()//2).rgb()==0xff335577
    page._rotate_image(90)
    assert page._preview_rotation==90
    assert page.preview_item.pixmap().size()==QSize(60,120)
    assert page._preview_pixmap.size()==QSize(120,60)  # view transforms never rewrite source pixels
    page._rotate_image(-90)
    assert page._preview_rotation==0
    page._fit_image()
    assert page.zoom_slider.minimum() <= page.zoom_slider.value() <= page.zoom_slider.maximum()
    page.set_section(3)
    assert page.tabs.currentIndex()==3
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_text_control_minimum_metrics_prevent_vertical_clipping():
    _app()
    from elowen.ui.design.metrics import apply_readable_control_metrics

    root=QWidget(); layout=QVBoxLayout(root)
    controls=(QComboBox(),QLineEdit(),QPushButton("Árbol con acento"))
    large_font=QFont("Segoe UI"); large_font.setPixelSize(24)
    for control in controls:
        control.setFont(large_font); layout.addWidget(control)
    assert apply_readable_control_metrics(root)>=len(controls)
    for control in controls:
        frame=max(1,control.style().pixelMetric(
            QStyle.PixelMetric.PM_DefaultFrameWidth,None,control))
        inset=12 if isinstance(control,QPushButton) else 10
        assert control.minimumHeight()>=QFontMetrics(control.font()).height()+inset+2*frame
    root.deleteLater()


def test_intelligence_page_translation_keys_exist_in_both_catalogs():
    source_path=Path(__file__).parents[1]/"elowen"/"ui"/"intelligence_page.py"
    tree=ast.parse(source_path.read_text(encoding="utf-8"))
    used=set(); dynamic_prefixes=set()
    for node in ast.walk(tree):
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=="tr" and node.args:
            for value in ast.walk(node.args[0]):
                if isinstance(value,ast.Constant) and isinstance(value.value,str) and "." in value.value:
                    (dynamic_prefixes if value.value.endswith(".") else used).add(value.value)
    catalogs={language:json.loads((source_path.parents[2]/"assets"/"languages"/f"{language}.json").read_text(encoding="utf-8")) for language in ("es","en")}
    assert used<=set(catalogs["es"])
    assert used<=set(catalogs["en"])
    assert all(any(key.startswith(prefix) for key in catalogs["es"]) and any(key.startswith(prefix) for key in catalogs["en"]) for prefix in dynamic_prefixes)
    assert len(catalogs["es"])==len(catalogs["en"])


def test_reports_page_is_responsive_and_has_consistent_translations(tmp_path):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"reports-ui.db"
    cases=CaseManager(db)
    case_id=cases.create_case(case_number="UI-REPORT-1",name="Synthetic report",investigator="Tester",analysis_date="2026-11-26",description="Synthetic only")
    evidence_manager=EvidenceManager(db,tmp_path/"preserved")
    source=tmp_path/"conversation.txt"; source.write_text("25/11/2026, 08:00 - Ana: synthetic",encoding="utf-8")
    evidence=evidence_manager.import_evidence(case_id,source,"Tester")
    copies=WorkCopyManager(db,tmp_path/"preserved",tmp_path/"copies")
    copy=copies.create_work_copy(evidence["id"],"Tester")
    analysis=AnalysisManager(db,tmp_path/"preserved",tmp_path/"copies").analyze(evidence["id"],copy["id"],actor="Tester",date_format="DMY")
    page=ReportsPage(cases,evidence_manager,copies,ForensicTaskRunner(pool=QThreadPool()))
    assert page.case_box.currentData()==case_id
    assert page.evidence_box.currentData()==evidence["id"]
    assert page.analysis_box.currentData()==analysis["analysis_id"]
    assert page.run_box.count()==0 and not page.generate_button.isEnabled()
    viewport=QScrollArea(); viewport.setWidgetResizable(True); viewport.setWidget(page); viewport.show()
    for width,height in ((1280,720),(1366,768),(1920,1080),(680,500)):
        viewport.resize(width,height); _APPLICATION.processEvents()
        assert viewport.horizontalScrollBar().maximum()==0
    source_path=Path(__file__).parents[1]/"elowen"/"ui"/"reports_page.py"
    tree=ast.parse(source_path.read_text(encoding="utf-8")); used=set()
    for node in ast.walk(tree):
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=="tr" and node.args and isinstance(node.args[0],ast.Constant):
            used.add(node.args[0].value)
    catalogs={language:json.loads((source_path.parents[2]/"assets"/"languages"/f"{language}.json").read_text(encoding="utf-8")) for language in ("es","en")}
    assert used<=set(catalogs["es"]) and used<=set(catalogs["en"])
    assert len(catalogs["es"])==len(catalogs["en"])
    viewport.close(); page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); _APPLICATION.processEvents()


def test_analysis_page_runs_synthetic_zip_with_unselected_optional_owner_and_timezone(tmp_path, monkeypatch):
    _app(); _language_manager(tmp_path)
    db=tmp_path/"analysis-null-optionals.db"
    cases=CaseManager(db)
    case_id=cases.create_case(case_number="R4-NULL-1",name="Synthetic R4",investigator="Tester",
        analysis_date="2026-12-01",description="Synthetic regression only")
    archive_path=tmp_path/"synthetic-whatsapp.zip"
    with zipfile.ZipFile(archive_path,"w",zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Chat Ana.txt",
            "25/11/2026, 08:00 - Ana sintética: saludo\n"
            "25/11/2026, 08:01 - Se cambió el asunto\n")
    preserved=tmp_path/"preserved-r4"; copy_root=tmp_path/"copies-r4"
    evidence=EvidenceManager(db,preserved)
    imported=evidence.import_evidence(case_id,archive_path,"Synthetic examiner")
    copies=WorkCopyManager(db,preserved,copy_root)
    work_copy=copies.create_work_copy(imported["id"],"Synthetic examiner")
    runner=ForensicTaskRunner(pool=QThreadPool())
    page=AnalysisPage(cases,evidence,copies,runner)
    page.case_box.setCurrentIndex(page.case_box.findData(case_id))
    page.evidence_box.setCurrentIndex(page.evidence_box.findData(imported["id"]))
    page.copy_box.setCurrentIndex(page.copy_box.findData(work_copy["id"]))
    assert page.owner_box.currentData() is None
    assert page.timezone_edit.text()==""
    completed=QSignalSpy(runner.completed)
    page.verify_copy_button.click()
    assert _wait_for_signal(runner.completed,lambda:completed.count()==1,timeout_ms=10000)
    assert page._copy_verified_id==work_copy["id"]
    class SyntheticOperatorDialog:
        @staticmethod
        def getText(*_args,**_kwargs):
            return "Synthetic examiner", True
    monkeypatch.setattr(analysis_ui,"QInputDialog",SyntheticOperatorDialog)
    assert page.run_button.isEnabled()
    page.run_button.click()
    assert _wait_for_signal(runner.completed,lambda:completed.count()==2,timeout_ms=20000)
    terminal=completed.at(1)[0]
    assert terminal.state.value=="SUCCEEDED"
    assert page.status.text()==language_module.tr("analysis.completed",messages=2,participants=1,warnings=0)
    with closing(get_connection(db)) as connection:
        directions=connection.execute("SELECT direction,message_type FROM messages WHERE analysis_id=? ORDER BY line_start",
            (terminal.value["analysis_id"],)).fetchall()
    assert [tuple(row) for row in directions]==[("UNKNOWN","TEXT"),("SYSTEM","SYSTEM")]
    assert page.message_table.rowCount()==2
    assert page.analysis_box.currentData()==terminal.value["analysis_id"]
    page.close(); page.deleteLater(); QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    _APPLICATION.processEvents()
