
from PySide6.QtCore import Qt, QSize, QTimer
from PySide6.QtGui import QIcon, QAction

from PySide6.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QFrame,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
    QStackedWidget,
    QDialog,
    QMessageBox,
    QScrollArea,
    QComboBox,
    QToolButton,
    QMenu,
    QBoxLayout,
    QSizePolicy,
)

from elowen.config import (
    APP_NAME,
    APP_VERSION,
    ICONS_DIR,
)

from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.application.container import ApplicationContainer
from elowen.application.operation_coordinator import OperationCoordinator

from elowen.ui.case_dialog import CaseDialog
from elowen.ui.evidence_page import EvidencePage
from elowen.ui.audit_page import AuditPage
from elowen.ui.analysis_page import AnalysisPage
from elowen.ui.intelligence_page import IntelligencePage
from elowen.ui.reports_page import ReportsPage
from elowen.ui.documents_page import DocumentsPage
from elowen.ui.geospatial_page import GeospatialPage
from elowen.ui.app_identity import application_icon
from elowen.ui.design.metrics import apply_readable_control_metrics
from elowen.ui.design.layout_widgets import SidebarGeometryController

from elowen.ui.language_manager import tr, LANGUAGES
from elowen.ui.table_utils import make_table_item_read_only


class MainWindow(QMainWindow):

    def __init__(
        self,
        theme_manager,
        language_manager,
        container: ApplicationContainer | None = None,
    ):

        super().__init__()

        # Assign the icon immediately after the native window base is created.
        self.setWindowIcon(application_icon())

        self.theme_manager = theme_manager
        self.language_manager = language_manager

        self.container = container or ApplicationContainer.compose(
            parent=self,
            case_factory=CaseManager,
            evidence_factory=EvidenceManager,
            work_copy_factory=WorkCopyManager,
        )
        self.manager = self.container.cases
        self.evidence_manager = self.container.evidence
        self.audit_manager = self.container.audit
        self.work_copy_manager = self.container.work_copies
        self.investigation_context = self.container.context
        self.investigation_context.changed.connect(self._refresh_context_header)

        self.navigation_to_page = {0: 0, 1: 1, 2: 2, 3: 3, 4: 5, 5: 5, 6: 6, 7: 5, 8: 6, 9: 6, 10: 7, 11: 4, 12: 8, 13: 9}
        self.current_navigation_index = 0
        self.active_case_id = None
        self._case_context_syncing = False
        self.task_runner: OperationCoordinator = self.container.operations

        self.setWindowTitle(
            f"{APP_NAME} — WhatsApp Forensic Intelligence"
        )

        self.resize(1280, 800)
        self.setMinimumSize(680, 500)

        self.build_interface()

        self.language_manager.language_changed.connect(
            self.reload_language
        )

    # Construcción de la interfaz

    def build_interface(self):

        self.navigation = {}
        self.navigation_icons = {}
        self.stat_values = {}
        self.content_icons = []

        central = QWidget()
        central.setObjectName("mainContent")

        root = QHBoxLayout(central)

        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self.build_sidebar())

        workspace = QWidget(); workspace.setObjectName("studioWorkspace")
        workspace_layout = QVBoxLayout(workspace)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.setSpacing(0)

        self.context_header = QWidget(); self.context_header.setObjectName("studioContextHeader")
        context_layout = QHBoxLayout(self.context_header)
        context_layout.setContentsMargins(10, 6, 10, 6)
        context_layout.setSpacing(8)
        self.context_values = {}
        for field, label_key in (("case_id", "studio.context_case"),
                ("evidence_id", "studio.context_evidence"),
                ("work_copy_id", "studio.context_work_copy"),
                ("analysis_id", "studio.context_analysis"),
                ("intelligence_run_id", "studio.context_eie")):
            chip = QLabel()
            chip.setObjectName("studioContextChip")
            chip.setMinimumWidth(0)
            chip.setWordWrap(True)
            chip.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            chip.setToolTip(tr(label_key))
            context_layout.addWidget(chip, 1)
            self.context_values[field] = (chip, label_key)
        self.context_operator = QLabel()
        self.context_operator.setObjectName("studioContextOperator")
        self.context_operator.setWordWrap(True)
        self.context_operator.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        context_layout.addWidget(self.context_operator)
        workspace_layout.addWidget(self.context_header)

        self.pages = QStackedWidget()

        self.pages.addWidget(
            self.scroll_page(
                self.build_dashboard()
            )
        )

        self.pages.addWidget(
            self.scroll_page(
                self.build_cases_page()
            )
        )

        self.evidence_page = EvidencePage(
            self.manager,
            self.evidence_manager,
            mode="evidence",
            work_copy_manager=self.work_copy_manager,
            task_runner=self.task_runner,
        )

        self.integrity_page = EvidencePage(
            self.manager,
            self.evidence_manager,
            mode="integrity",
            work_copy_manager=self.work_copy_manager,
            task_runner=self.task_runner,
        )

        self.evidence_page.data_changed.connect(
            self.refresh_forensic_pages
        )

        self.integrity_page.data_changed.connect(
            self.refresh_forensic_pages
        )

        self.pages.addWidget(
            self.scroll_page(self.evidence_page)
        )

        self.pages.addWidget(
            self.scroll_page(self.integrity_page)
        )

        self.audit_page = AuditPage(
            self.audit_manager,
            case_manager=self.manager,
            evidence_manager=self.evidence_manager,
            task_runner=self.task_runner,
        )
        self.pages.addWidget(
            self.scroll_page(self.audit_page)
        )

        self.analysis_page = AnalysisPage(
            self.manager,
            self.evidence_manager,
            self.work_copy_manager,
            self.task_runner,
        )
        self.analysis_page.open_multimedia_requested.connect(self.open_multimedia_from_message)
        self.analysis_page.data_changed.connect(self.refresh_forensic_pages)
        self.pages.addWidget(self.scroll_page(self.analysis_page))

        self.intelligence_page = IntelligencePage(
            self.manager, self.evidence_manager, self.work_copy_manager, self.task_runner,
            multimedia_repository=self.container.multimedia_repository,
            media_navigation=self.container.multimedia_navigation,
            multimedia_service=self.container.multimedia_service,
        )
        self.intelligence_page.set_theme(self.theme_manager.current_theme)
        self.intelligence_page.message_reference_requested.connect(self.open_message_reference_from_media)
        self.analysis_page.open_documents_requested.connect(self.open_documents_from_message)
        # IntelligencePage scrolls its non-media tabs internally. The multimedia
        # studio owns the available viewport so splitters and viewers stay stable.
        self.pages.addWidget(self.intelligence_page)

        self.reports_page = ReportsPage(
            self.manager, self.evidence_manager, self.work_copy_manager, self.task_runner
        )
        self.documents_page = DocumentsPage(self.container.document_service,
            self.container.multimedia_service, self.task_runner)
        self.documents_page.set_theme(self.theme_manager.current_theme)
        self.documents_page.message_reference_requested.connect(self.open_message_reference_from_media)
        self.geospatial_page = GeospatialPage(self.container.geospatial_service, self.task_runner)
        self.geospatial_page.set_theme(self.theme_manager.current_theme)
        self.geospatial_page.message_reference_requested.connect(self.open_message_reference_from_media)
        self.geospatial_page.attachment_requested.connect(self.open_geospatial_attachment)
        self._context_pages = (self.evidence_page, self.integrity_page, self.audit_page,
            self.analysis_page, self.intelligence_page, self.reports_page, self.documents_page,
            self.geospatial_page)
        self.intelligence_page.actor_edit.textChanged.connect(self._refresh_context_header)
        for page in self._context_pages:
            page.context_changed.connect(lambda context, source=page: self._page_context_changed(source, context))
        self.pages.addWidget(self.scroll_page(self.reports_page))
        self.pages.addWidget(self.documents_page)
        self.pages.addWidget(self.geospatial_page)

        workspace_layout.addWidget(self.pages, 1)
        root.addWidget(workspace, 1)

        self.setCentralWidget(central)

        self.show_page(0)
        self.refresh_data()
        self._refresh_context_header()
        apply_readable_control_metrics(self)
        self._sidebar_geometry.refresh()

    # Recursos gráficos

    def icon(self, name, variant="green"):

        return QIcon(
            str(
                ICONS_DIR /
                f"{name}_{variant}.svg"
            )
        )

    def icon_label(self, name, size=24):

        label = QLabel()

        variant = (
            "light"
            if self.theme_manager.current_theme == "dark"
            else "green"
        )

        label.setPixmap(
            self.icon(
                name,
                variant
            ).pixmap(size, size)
        )

        label.setFixedSize(size, size)

        self.content_icons.append(
            (label, name, size)
        )

        return label

    def refresh_icons(self):

        variant = (
            "light"
            if self.theme_manager.current_theme == "dark"
            else "green"
        )

        for label, name, size in self.content_icons:

            label.setPixmap(
                self.icon(
                    name,
                    variant
                ).pixmap(size, size)
            )

    def scroll_page(self, page):

        scroll = QScrollArea()

        scroll.setWidgetResizable(True)
        scroll.setWidget(page)

        scroll.setFrameShape(
            QFrame.Shape.NoFrame
        )

        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        return scroll

    # Menú lateral

    def build_sidebar(self):

        sidebar = QWidget()

        sidebar.setObjectName("sidebar")
        sidebar.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.sidebar = sidebar
        self._sidebar_geometry = None

        layout = QVBoxLayout(sidebar)

        layout.setContentsMargins(
            12, 16, 12, 12
        )

        layout.setSpacing(7)

        branding = QVBoxLayout()
        branding.setSpacing(6)
        self.sidebar_identity_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.sidebar_identity_row.setSpacing(6)

        logo = QLabel()

        logo.setPixmap(
            QIcon(
                str(
                    ICONS_DIR /
                    "elowen_logo.svg"
                )
            ).pixmap(44, 48)
        )

        logo.setFixedSize(44, 48)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)

        brand_layout = QVBoxLayout()
        brand_layout.setContentsMargins(0, 0, 0, 0)
        brand_layout.setSpacing(2)

        brand = QLabel("Elowen")
        brand.setObjectName("brand")
        brand.setMinimumWidth(0)
        brand.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

        subtitle = QLabel(
            "FORENSIC INTELLIGENCE"
        )

        subtitle.setObjectName(
            "brandSubtitle"
        )

        brand_layout.addWidget(brand)
        brand_layout.addWidget(subtitle)

        brand_widget = QWidget()
        brand_widget.setLayout(brand_layout)
        # The full wordmark owns its row; neither symbol nor fold button can
        # consume the width needed by the final 'n' or the subtitle.
        self.sidebar_identity_row.addWidget(logo)
        self.sidebar_identity_row.addStretch(1)
        self.sidebar_logo = logo
        self.sidebar_brand_labels = (brand, subtitle)
        self.sidebar_brand_widget = brand_widget
        self.sidebar_brand_layout = brand_layout
        self.sidebar_toggle = QToolButton()
        self.sidebar_toggle.setText("‹")
        self.sidebar_toggle.setFixedWidth(36)
        self.sidebar_toggle.setToolTip(tr("studio.sidebar_collapse"))
        self.sidebar_toggle.clicked.connect(lambda: self.set_sidebar_collapsed(not self._sidebar_collapsed))
        self.sidebar_identity_row.addWidget(self.sidebar_toggle)
        branding.addLayout(self.sidebar_identity_row)
        branding.addWidget(brand_widget)
        layout.addLayout(branding)
        layout.addSpacing(4)

        section = QLabel(
            tr("sidebar.investigation")
        )

        section.setObjectName(
            "sidebarSection"
        )

        layout.addWidget(section)
        self.sidebar_investigation_label = section

        nav_container = QWidget()

        nav_container.setObjectName(
            "navContainer"
        )

        nav_layout = QVBoxLayout(nav_container)

        nav_layout.setContentsMargins(
            0, 0, 0, 0
        )

        nav_layout.setSpacing(2)

        sections = [
            ("nav.home", "home"),
            ("nav.cases", "briefcase"),
            ("nav.evidence", "layers"),
            ("nav.integrity", "shield"),
            ("nav.conversations", "chat"),
            ("nav.contacts", "users"),
            ("nav.media", "image"),
            ("nav.timeline", "calendar"),
            ("nav.network", "network"),
            ("nav.findings", "search"),
            ("nav.reports", "report"),
            ("nav.audit", "history"),
            ("nav.documents", "folder"),
            ("nav.geospatial", "network"),
        ]

        for index, (key, icon_name) in enumerate(
            sections
        ):

            button = QPushButton(tr(key))

            button.setObjectName("navigation")

            button.setIcon(
                self.icon(
                    icon_name,
                    "light"
                )
            )

            button.setIconSize(QSize(19, 19))
            button.setMinimumHeight(36)

            button.setCursor(
                Qt.CursorShape.PointingHandCursor
            )

            if index in self.navigation_to_page:

                button.setCheckable(True)

                button.clicked.connect(
                    lambda checked=False, i=index: self.navigate_section(i)
                )

            else:

                button.setEnabled(False)

                button.setToolTip(
                    tr("sidebar.pending")
                )

            self.navigation[index] = button
            button.setToolTip(tr(key))
            button.setProperty("navigationLabelKey", key)

            self.navigation_icons[index] = (
                icon_name
            )

            nav_layout.addWidget(button)

        nav_layout.addStretch()

        nav_scroll = QScrollArea()

        nav_scroll.setWidgetResizable(True)
        nav_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        nav_scroll.setWidget(nav_container)
        nav_scroll.setMinimumHeight(80)
        self.sidebar_navigation_scroll = nav_scroll

        nav_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        nav_scroll.setFrameShape(
            QFrame.Shape.NoFrame
        )

        nav_scroll.setStyleSheet(
            "QScrollArea {"
            "background: transparent;"
            "}"
        )

        nav_scroll.viewport().setAutoFillBackground(
            False
        )

        layout.addWidget(nav_scroll, 1)

        separator = QFrame()
        separator.setFixedHeight(1)

        separator.setStyleSheet(
            "background-color: #75A380;"
        )

        layout.addWidget(separator)

        self.compact_preferences = QToolButton()
        self.compact_preferences.setText("⚙")
        self.compact_preferences.setToolTip(tr("studio.sidebar_settings"))
        self.compact_preferences.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        preferences_menu = QMenu(self.compact_preferences)
        theme_menu = preferences_menu.addMenu(tr("sidebar.appearance"))
        for theme_name, theme_value in (("theme.light", "light"), ("theme.dark", "dark")):
            action = QAction(tr(theme_name), theme_menu)
            action.triggered.connect(lambda _checked=False, value=theme_value:
                self.theme_selector.setCurrentIndex(self.theme_selector.findData(value)))
            theme_menu.addAction(action)
        language_menu = preferences_menu.addMenu(tr("sidebar.language"))
        for language_code, language_name in LANGUAGES.items():
            action = QAction(language_name, language_menu)
            action.triggered.connect(lambda _checked=False, value=language_code:
                self.language_selector.setCurrentIndex(self.language_selector.findData(value)))
            language_menu.addAction(action)
        self.compact_preferences.setMenu(preferences_menu)
        layout.addWidget(self.compact_preferences)

        self.sidebar_preferences = QWidget()
        preferences_layout = QVBoxLayout(self.sidebar_preferences)
        preferences_layout.setContentsMargins(0, 0, 0, 0)
        preferences_layout.setSpacing(6)
        layout.addWidget(self.sidebar_preferences)

        # Selector de apariencia

        appearance = QLabel(
            tr("sidebar.appearance")
        )

        appearance.setObjectName(
            "sidebarSection"
        )

        preferences_layout.addWidget(appearance)
        self.sidebar_appearance_label = appearance

        self.theme_selector = QComboBox()

        self.theme_selector.setObjectName(
            "themeSelector"
        )

        self.theme_selector.addItem(
            tr("theme.light"),
            "light"
        )

        self.theme_selector.addItem(
            tr("theme.dark"),
            "dark"
        )

        self.theme_selector.setCursor(
            Qt.CursorShape.PointingHandCursor
        )

        theme_index = self.theme_selector.findData(
            self.theme_manager.current_theme
        )

        self.theme_selector.setCurrentIndex(
            max(theme_index, 0)
        )

        self.theme_selector.currentIndexChanged.connect(
            self.change_theme
        )

        preferences_layout.addWidget(self.theme_selector)

        # Selector de idioma

        language_label = QLabel(
            tr("sidebar.language")
        )

        language_label.setObjectName(
            "sidebarSection"
        )

        preferences_layout.addWidget(language_label)
        self.sidebar_language_label = language_label

        self.language_selector = QComboBox()

        self.language_selector.setObjectName(
            "themeSelector"
        )

        self.language_selector.setCursor(
            Qt.CursorShape.PointingHandCursor
        )

        for code, name in LANGUAGES.items():

            self.language_selector.addItem(
                name,
                code
            )

        language_index = (
            self.language_selector.findData(
                self.language_manager.current_language
            )
        )

        self.language_selector.setCurrentIndex(
            max(language_index, 0)
        )

        self.language_selector.currentIndexChanged.connect(
            self.change_language
        )

        preferences_layout.addWidget(
            self.language_selector
        )

        # Información de la aplicación

        footer = QLabel(
            f"●  {tr('sidebar.local')}\n\n"
            f"Elowen v{APP_VERSION}"
        )

        footer.setObjectName(
            "sidebarFooter"
        )
        footer.setWordWrap(True)

        layout.addWidget(footer)
        self.sidebar_footer = footer

        self._sidebar_collapsed = self.theme_manager.settings.value(
            "layout/sidebar_collapsed", False, type=bool)
        self._sidebar_geometry = SidebarGeometryController(sidebar, self.sidebar_brand_labels,
            self.navigation.values(), nav_scroll, self.sidebar_preferences)
        self.set_sidebar_collapsed(self._sidebar_collapsed, persist=False)

        return sidebar

    def set_sidebar_collapsed(self, collapsed, *, persist=True):
        if not hasattr(self, "sidebar"):
            return
        self._sidebar_collapsed = bool(collapsed)
        self.sidebar.layout().setContentsMargins(4, 12, 4, 12) if self._sidebar_collapsed else \
            self.sidebar.layout().setContentsMargins(12, 16, 12, 12)
        self.sidebar_identity_row.setDirection(QBoxLayout.Direction.TopToBottom if self._sidebar_collapsed
            else QBoxLayout.Direction.LeftToRight)
        logo_size = QSize(34, 42) if self._sidebar_collapsed else QSize(44, 48)
        self.sidebar_logo.setFixedSize(logo_size)
        self.sidebar_logo.setPixmap(QIcon(str(ICONS_DIR / "elowen_logo.svg")).pixmap(logo_size))
        self.sidebar_logo.setToolTip(
            tr("studio.sidebar_expand") if self._sidebar_collapsed else APP_NAME)
        for label in self.sidebar_brand_labels:
            label.setVisible(not self._sidebar_collapsed)
        self.sidebar_brand_widget.setVisible(not self._sidebar_collapsed)
        self.sidebar_toggle.setText("›" if self._sidebar_collapsed else "‹")
        self.sidebar_toggle.setToolTip(tr(
            "studio.sidebar_expand" if self._sidebar_collapsed else "studio.sidebar_collapse"))
        for button in self.navigation.values():
            key = button.property("navigationLabelKey")
            button.setText("" if self._sidebar_collapsed else tr(key))
            button.setToolTip(tr(key) if self._sidebar_collapsed else "")
            button.setProperty("collapsed", self._sidebar_collapsed)
            button.setMinimumWidth(0)
            button.setSizePolicy(QSizePolicy.Policy.Ignored if self._sidebar_collapsed
                else QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.style().unpolish(button); button.style().polish(button)
        for widget in (self.sidebar_investigation_label, self.sidebar_appearance_label,
                       self.theme_selector, self.sidebar_language_label,
                       self.language_selector, self.sidebar_footer):
            widget.setVisible(not self._sidebar_collapsed)
        self.compact_preferences.setVisible(self._sidebar_collapsed)
        self.sidebar_preferences.setVisible(not self._sidebar_collapsed)
        if self._sidebar_geometry is not None:
            self._sidebar_geometry.set_collapsed(self._sidebar_collapsed)
        if persist:
            self.theme_manager.settings.setValue("layout/sidebar_collapsed", self._sidebar_collapsed)
            self.theme_manager.settings.sync()

    # Tarjetas de estadísticas

    def create_stat_card(
        self,
        key,
        title,
        icon_name
    ):

        card = QFrame()
        card.setObjectName("card")

        layout = QVBoxLayout(card)

        layout.setContentsMargins(
            18, 16, 18, 16
        )

        layout.setSpacing(10)

        header = QHBoxLayout()

        header.addWidget(
            self.icon_label(icon_name, 23)
        )

        label = QLabel(title)

        label.setObjectName("statTitle")
        label.setWordWrap(True)

        header.addWidget(label, 1)

        value = QLabel("0")

        value.setObjectName("statValue")

        layout.addLayout(header)
        layout.addWidget(value)

        self.stat_values[key] = value

        return card

    # Tablas de casos

    def create_table(self):

        table = QTableWidget()

        table.setColumnCount(5)

        table.setHorizontalHeaderLabels([
            tr("case.number"),
            tr("case.investigation"),
            tr("common.investigator"),
            tr("common.date"),
            tr("common.status"),
        ])

        table.verticalHeader().hide()

        table.setAlternatingRowColors(True)

        table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )

        table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )

        table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )

        table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )

        table.horizontalHeader().setMinimumSectionSize(
            90
        )

        table.verticalHeader().setDefaultSectionSize(
            38
        )

        table.cellDoubleClicked.connect(
            lambda row, column:
            self.show_case_details(table, row)
        )

        return table

    # Encabezados

    def create_header(
        self,
        title,
        subtitle,
        page_name
    ):

        container = QWidget()

        layout = QHBoxLayout(container)

        layout.setContentsMargins(
            0, 0, 0, 0
        )

        layout.setSpacing(15)

        text_layout = QVBoxLayout()

        breadcrumb = QLabel(
            f"{tr('common.workspace')} / {page_name}"
        )

        breadcrumb.setObjectName(
            "breadcrumb"
        )

        heading = QLabel(title)

        heading.setObjectName("pageTitle")
        heading.setWordWrap(True)

        description = QLabel(subtitle)

        description.setObjectName("subtitle")
        description.setWordWrap(True)

        text_layout.addWidget(breadcrumb)
        text_layout.addSpacing(8)
        text_layout.addWidget(heading)
        text_layout.addWidget(description)

        button = QPushButton(
            "+ " + tr("case.new")
        )

        button.setCursor(
            Qt.CursorShape.PointingHandCursor
        )

        button.clicked.connect(
            self.open_new_case
        )

        layout.addLayout(text_layout, 1)

        layout.addWidget(
            button,
            alignment=Qt.AlignmentFlag.AlignVCenter
        )

        return container

    # Dashboard principal

    def build_dashboard(self):

        page = QWidget()
        page.setObjectName("contentPage")

        layout = QVBoxLayout(page)

        layout.setContentsMargins(
            28, 26, 28, 24
        )

        layout.setSpacing(20)

        layout.addWidget(
            self.create_header(
                tr("dashboard.welcome"),
                tr("dashboard.slogan"),
                tr("nav.home")
            )
        )

        stats = QHBoxLayout()
        stats.setSpacing(12)

        stats.addWidget(
            self.create_stat_card(
                "total",
                tr("dashboard.total"),
                "layers"
            )
        )

        stats.addWidget(
            self.create_stat_card(
                "open",
                tr("dashboard.open"),
                "folder"
            )
        )

        stats.addWidget(
            self.create_stat_card(
                "closed",
                tr("dashboard.closed"),
                "check"
            )
        )

        layout.addLayout(stats)

        card = QFrame()
        card.setObjectName("card")

        card_layout = QVBoxLayout(card)

        card_layout.setContentsMargins(
            20, 20, 20, 20
        )

        card_layout.setSpacing(14)

        title = QLabel(
            tr("dashboard.recent")
        )

        title.setObjectName(
            "sectionTitle"
        )

        card_layout.addWidget(title)

        self.empty_container = QWidget()

        empty_layout = QHBoxLayout(
            self.empty_container
        )

        empty_layout.setContentsMargins(
            0, 0, 0, 0
        )

        content = QWidget()

        content_layout = QVBoxLayout(content)

        content_layout.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        content_layout.setSpacing(12)

        content_layout.addWidget(
            self.icon_label("folder", 55),
            alignment=Qt.AlignmentFlag.AlignCenter
        )

        empty_title = QLabel(
            tr("dashboard.empty_title")
        )

        empty_title.setObjectName("emptyTitle")

        empty_title.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        empty_title.setWordWrap(True)

        description = QLabel(
            tr("dashboard.empty_description")
        )

        description.setObjectName("subtitle")

        description.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        description.setWordWrap(True)

        content_layout.addWidget(empty_title)
        content_layout.addWidget(description)

        first_case = QPushButton(
            tr("dashboard.create_first")
        )

        first_case.clicked.connect(
            self.open_new_case
        )

        content_layout.addWidget(
            first_case,
            alignment=Qt.AlignmentFlag.AlignCenter
        )

        botanical = QLabel()

        botanical.setPixmap(
            QIcon(
                str(
                    ICONS_DIR /
                    "botanical.svg"
                )
            ).pixmap(125, 170)
        )

        botanical.setAlignment(
            Qt.AlignmentFlag.AlignRight |
            Qt.AlignmentFlag.AlignBottom
        )

        empty_layout.addWidget(content, 1)
        empty_layout.addWidget(botanical)

        card_layout.addWidget(
            self.empty_container,
            1
        )

        self.recent_table = self.create_table()

        card_layout.addWidget(
            self.recent_table,
            1
        )

        layout.addWidget(card, 1)

        footer = QFrame()
        footer.setObjectName("footer")

        footer_layout = QHBoxLayout(footer)

        footer_layout.setContentsMargins(
            12, 10, 12, 10
        )

        footer_layout.addWidget(
            self.icon_label("shield", 20)
        )

        footer_text = QLabel(
            tr("dashboard.footer")
        )

        footer_text.setObjectName("subtitle")
        footer_text.setWordWrap(True)

        footer_layout.addWidget(footer_text, 1)

        layout.addWidget(footer)

        return page

    # Casos forenses

    def build_cases_page(self):

        page = QWidget()
        page.setObjectName("contentPage")

        layout = QVBoxLayout(page)

        layout.setContentsMargins(
            28, 26, 28, 24
        )

        layout.setSpacing(20)

        layout.addWidget(
            self.create_header(
                tr("case.page_title"),
                tr("case.page_subtitle"),
                tr("nav.cases")
            )
        )

        card = QFrame()
        card.setObjectName("card")

        card_layout = QVBoxLayout(card)

        card_layout.setContentsMargins(
            18, 18, 18, 18
        )

        title = QLabel(
            tr("case.registered")
        )

        title.setObjectName("sectionTitle")

        card_layout.addWidget(title)

        self.cases_empty = QWidget()

        empty_layout = QVBoxLayout(
            self.cases_empty
        )

        empty_layout.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        empty_layout.setSpacing(12)

        empty_layout.addWidget(
            self.icon_label("briefcase", 55),
            alignment=Qt.AlignmentFlag.AlignCenter
        )

        empty_title = QLabel(
            tr("case.empty_title")
        )

        empty_title.setObjectName("emptyTitle")

        empty_title.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        empty_title.setWordWrap(True)

        empty_description = QLabel(
            tr("case.empty_description")
        )

        empty_description.setObjectName("subtitle")

        empty_description.setWordWrap(True)

        empty_description.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        create_button = QPushButton(
            tr("case.create_new")
        )

        create_button.clicked.connect(
            self.open_new_case
        )

        empty_layout.addWidget(empty_title)
        empty_layout.addWidget(empty_description)

        empty_layout.addWidget(
            create_button,
            alignment=Qt.AlignmentFlag.AlignCenter
        )

        card_layout.addWidget(
            self.cases_empty,
            1
        )

        self.cases_table = self.create_table()

        card_layout.addWidget(
            self.cases_table,
            1
        )

        layout.addWidget(card, 1)

        hint = QLabel(
            tr("case.hint")
        )

        hint.setObjectName("subtitle")
        hint.setWordWrap(True)

        layout.addWidget(hint)

        return page

    # Navegación

    def show_page(self, index):

        if not 0 <= index < self.pages.count():
            return

        self.pages.setCurrentIndex(index)

        if index not in {5, 6}:
            self.current_navigation_index = next(
                (i for i, page_index in self.navigation_to_page.items() if page_index == index),
                self.current_navigation_index,
            )

        for i, page_index in self.navigation_to_page.items():

            selected = i == self.current_navigation_index

            self.navigation[i].setChecked(
                selected
            )

            variant = (
                "dark"
                if selected
                else "light"
            )

            self.navigation[i].setIcon(
                self.icon(
                    self.navigation_icons[i],
                    variant
                )
            )

        publish_active_page_context = True
        context_snapshot = self.investigation_context.current
        if index in {5, 6, 7, 8, 9} and self.active_case_id is not None:
            if context_snapshot.case_id != str(self.active_case_id):
                context_snapshot = self.investigation_context.set(case_id=self.active_case_id)

        self._case_context_syncing = True
        try:
            if index == 2:
                self.evidence_page.refresh_view()
            elif index == 3:
                self.integrity_page.refresh_view()
            elif index == 4:
                self.audit_page.refresh_view()
            elif index == 5:
                self.analysis_page.refresh_view()
                self.analysis_page.apply_context(context_snapshot.as_dict())
                publish_active_page_context = False
            elif index == 6:
                self.intelligence_page.refresh_view()
                self.intelligence_page.apply_context(context_snapshot.as_dict())
                publish_active_page_context = False
            elif index == 7:
                self.reports_page.refresh_view()
                self.reports_page.apply_context(context_snapshot.as_dict())
                publish_active_page_context = False
            elif index == 8:
                # The shared store is authoritative on direct sidebar entry.
                # Do not publish a potentially stale page-local selection back
                # over a valid evidence/copy/analysis snapshot after refresh.
                self.documents_page.apply_context(context_snapshot.as_dict())
                self.documents_page.refresh_view()
                publish_active_page_context = False
            elif index == 9:
                self.geospatial_page.apply_context(context_snapshot.as_dict())
                self.geospatial_page.refresh_view()
                publish_active_page_context = False
        finally:
            self._case_context_syncing = False

        if publish_active_page_context:
            self._sync_investigation_context(index)
        self._refresh_context_header()

    def _sync_investigation_context(self, page_index=None):
        """Publish the active page's stable selections as an immutable snapshot."""
        if self._case_context_syncing:
            return
        page_index = self.pages.currentIndex() if page_index is None else page_index
        page_for_index = {2:self.evidence_page, 3:self.integrity_page, 4:self.audit_page,
            5:self.analysis_page, 6:self.intelligence_page, 7:self.reports_page,
            8:self.documents_page, 9:self.geospatial_page}.get(page_index)
        if page_for_index is None:
            return
        fields = page_for_index.get_context()
        fields["case_id"] = self.active_case_id
        self.investigation_context.set(**fields)

    def _refresh_context_header(self, _previous=None, current=None):
        if not hasattr(self, "context_values"):
            return
        snapshot = current or self.investigation_context.current
        values = snapshot.as_dict()
        for field, (label, label_key) in self.context_values.items():
            value = values.get(field)
            display = str(value)[:14] if value else tr("studio.context_empty")
            label.setText(f"{tr(label_key)}  {display}")
            label.setToolTip(f"{tr(label_key)}: {value}" if value else tr("studio.context_empty"))
        operator = ""
        if self.pages.currentWidget() is self.intelligence_page:
            operator = self.intelligence_page.actor_edit.text().strip()
        self.context_operator.setText(
            f"{tr('studio.context_operator')}  {operator or tr('studio.context_empty')}")

    def navigate_section(self, navigation_index):
        if navigation_index in {4, 5, 7}:
            self.current_navigation_index = navigation_index
            self.analysis_page.set_section({4: 0, 5: 1, 7: 3}[navigation_index])
            self.show_page(5)
            for i in self.navigation:
                selected = i == navigation_index
                self.navigation[i].setChecked(selected)
                self.navigation[i].setIcon(self.icon(self.navigation_icons[i], "dark" if selected else "light"))
        elif navigation_index in {6, 8, 9}:
            self.current_navigation_index = navigation_index
            self.intelligence_page.set_section({6: 3, 8: 0, 9: 2}[navigation_index])
            self.show_page(6)
            for i in self.navigation:
                selected = i == navigation_index
                self.navigation[i].setChecked(selected)
                self.navigation[i].setIcon(self.icon(self.navigation_icons[i], "dark" if selected else "light"))
        elif navigation_index == 13:
            self.current_navigation_index = navigation_index
            self.show_page(9)
        else:
            self.show_page(self.navigation_to_page[navigation_index])

    def open_multimedia_from_message(self, case_id, analysis_id, attachment_ids):
        self.current_navigation_index = 6
        self.show_page(6)
        intelligence_run_id = self.intelligence_page.get_context().get("intelligence_run_id")
        if self.intelligence_page.open_media_from_analysis(
                case_id, analysis_id, attachment_ids, intelligence_run_id=intelligence_run_id):
            self.intelligence_page.set_section(3)
            for index in self.navigation:
                selected = index == 6
                self.navigation[index].setChecked(selected)
                self.navigation[index].setIcon(self.icon(self.navigation_icons[index], "dark" if selected else "light"))

    def open_geospatial_attachment(self, context):
        """Open an EXIF source by physical attachment ID and its exact EIE context."""
        if not isinstance(context, dict):
            return False
        required = ("case_id", "evidence_id", "work_copy_id", "analysis_id",
                    "intelligence_run_id")
        attachment_ids = context.get("attachment_ids")
        if (any(not context.get(field) for field in required)
                or not isinstance(attachment_ids, (tuple, list))
                or len(attachment_ids) != 1
                or not isinstance(attachment_ids[0], str) or not attachment_ids[0]):
            return False
        try:
            case_id = int(context["case_id"])
        except (TypeError, ValueError):
            return False
        previous = self.investigation_context.current
        try:
            snapshot = self.investigation_context.set(**{
                field: context.get(field) for field in (
                    "case_id", "evidence_id", "work_copy_id", "analysis_id",
                    "intelligence_run_id", "conversation_id", "period_start", "period_end")})
            self.active_case_id = case_id
            self.current_navigation_index = 6
            self.show_page(6)
            opened = self.intelligence_page.open_media_from_analysis(
                case_id, snapshot.analysis_id, tuple(attachment_ids),
                intelligence_run_id=snapshot.intelligence_run_id)
        except (TypeError, ValueError, OSError):
            opened = False
        if not opened:
            self._restore_investigation_context(previous)
            return False
        self.intelligence_page.set_section(3)
        return True

    def open_documents_from_message(self, context):
        """Navigate from a selected message using physical attachment IDs and full context."""
        if not isinstance(context, dict):
            return False
        required = ("case_id", "evidence_id", "work_copy_id", "analysis_id",
                    "conversation_id", "message_id")
        if any(not context.get(key) for key in required):
            return False
        fields = {key: context.get(key) for key in (
            "case_id", "evidence_id", "work_copy_id", "analysis_id",
            "intelligence_run_id", "conversation_id", "period_start", "period_end")}
        previous = self.investigation_context.current
        try:
            snapshot = self.investigation_context.set(**fields)
            records = self.container.document_service.list_document_inventory(snapshot)
        except (TypeError, ValueError, OSError):
            return self._restore_investigation_context(previous)

        raw_attachment_ids = context.get("attachment_ids")
        if not isinstance(raw_attachment_ids, (tuple, list)):
            self._restore_investigation_context(previous)
            return False
        requested = tuple(dict.fromkeys(str(item) for item in raw_attachment_ids
                                        if item not in (None, "")))
        by_id = {record.attachment_id: record for record in records}
        if not requested or any(attachment_id not in by_id for attachment_id in requested):
            self._restore_investigation_context(previous)
            return False

        message_id = context.get("message_id")
        conversation_id = context.get("conversation_id")
        if message_id:
            referenced = {record.attachment_id for record in records
                if any(reference.message_id == message_id
                    and (conversation_id is None or reference.conversation_id == conversation_id)
                    for reference in record.references)}
            if not set(requested).issubset(referenced):
                self._restore_investigation_context(previous)
                return False

        case_changed = previous.case_id != snapshot.case_id
        try:
            self.active_case_id = int(snapshot.case_id)
        except (TypeError, ValueError):
            self._restore_investigation_context(previous)
            return False
        if case_changed:
            self._apply_case_context(source=self.documents_page)
        self._case_context_syncing = True
        try:
            self.documents_page.apply_context(snapshot.as_dict())
            self.geospatial_page.apply_context(snapshot.as_dict())
        finally:
            self._case_context_syncing = False
        self.current_navigation_index = 12
        self.show_page(8)
        selected = self.documents_page.select_attachments(requested)
        for index in self.navigation:
            active = index == 12
            self.navigation[index].setChecked(active)
            self.navigation[index].setIcon(self.icon(self.navigation_icons[index], "dark" if active else "light"))
        return selected

    def _restore_investigation_context(self, previous):
        fields = previous.as_dict()
        fields.pop("context_revision", None)
        self.investigation_context.set(**fields)
        return False

    def open_message_reference_from_media(self, context):
        """Navigate from a physical attachment reference to its exact observed message."""
        if not isinstance(context, dict):
            return False
        self.current_navigation_index = 4
        self.navigate_section(4)
        if self.analysis_page.select_message_reference(context):
            return True
        self.task_runner.record_event("MESSAGE_REFERENCE_NAVIGATION_FAILED",
            component="MainWindow", context={key: context.get(key) for key in
                ("case_id", "evidence_id", "work_copy_id", "analysis_id")},
            reason="MESSAGE_NOT_PRESENT_IN_SELECTED_ANALYSIS")
        return False

    # Gestión de casos

    def open_new_case(self):

        dialog = CaseDialog(
            self.manager,
            self
        )

        if dialog.exec() == QDialog.DialogCode.Accepted:

            self.refresh_data()

    def populate_table(self, table, cases):

        table.setRowCount(len(cases))

        for row, case in enumerate(cases):

            status = tr(
                "common.open"
                if case["status"] == "OPEN"
                else "common.closed"
            )

            values = [
                case["case_number"],
                case["name"],
                case["investigator"],
                case["analysis_date"],
                status,
            ]

            for column, value in enumerate(values):

                item = make_table_item_read_only(QTableWidgetItem(
                    str(value)
                ))

                if column == 0:

                    item.setData(
                        Qt.ItemDataRole.UserRole,
                        case["id"]
                    )

                if column in (3, 4):

                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignCenter
                    )

                item.setToolTip(str(value))

                table.setItem(
                    row,
                    column,
                    item
                )

    def refresh_data(self):

        cases = self.manager.list_cases()

        total = len(cases)

        open_cases = sum(
            case["status"] == "OPEN"
            for case in cases
        )

        closed_cases = sum(
            case["status"] == "CLOSED"
            for case in cases
        )

        self.stat_values["total"].setText(
            str(total)
        )

        self.stat_values["open"].setText(
            str(open_cases)
        )

        self.stat_values["closed"].setText(
            str(closed_cases)
        )

        self.populate_table(
            self.recent_table,
            cases[:5]
        )

        self.populate_table(
            self.cases_table,
            cases
        )

        self.empty_container.setVisible(
            total == 0
        )

        self.recent_table.setVisible(
            total > 0
        )

        self.cases_empty.setVisible(
            total == 0
        )

        self.cases_table.setVisible(
            total > 0
        )

        self.refresh_forensic_pages()

    def refresh_forensic_pages(self):
        cases = self.manager.list_cases()
        valid_ids = {case["id"] for case in cases}
        if self.active_case_id not in valid_ids:
            self.active_case_id = cases[0]["id"] if cases else None
        self._case_context_syncing = True
        try:
            for page in self._context_pages:
                page.refresh_view()
            self._apply_case_context()
        finally:
            self._case_context_syncing = False

    def _page_context_changed(self, source, context):
        if self._case_context_syncing:
            return
        if source is self.reports_page:
            # Report selectors consume the shared snapshot, but their narrower
            # contract must not publish null copy/scope IDs back to the store.
            return
        selected = (context or {}).get("case_id")
        if selected is None:
            return
        previous_case = self.investigation_context.current.case_id
        self.active_case_id = selected
        self._case_context_syncing = True
        try:
            snapshot = self.investigation_context.set(**context)
            if previous_case != snapshot.case_id:
                for page in self._context_pages:
                    if page is not source:
                        page.apply_context({"case_id": selected})
            self.documents_page.apply_context(snapshot.as_dict())
            self.geospatial_page.apply_context(snapshot.as_dict())
            self.reports_page.apply_context(snapshot.as_dict())
        finally:
            self._case_context_syncing = False

    def _apply_case_context(self, source=None):
        if not hasattr(self, "_context_pages"):
            return
        was_syncing = self._case_context_syncing
        self._case_context_syncing = True
        try:
            for page in self._context_pages:
                if page is not source:
                    page.apply_context({"case_id": self.active_case_id})
        finally:
            self._case_context_syncing = was_syncing

    def show_case_details(self, table, row):

        item = table.item(row, 0)

        if item is None:
            return

        case_id = item.data(
            Qt.ItemDataRole.UserRole
        )

        case = self.manager.get_case(case_id)

        if case is None:
            return

        status = tr(
            "common.open"
            if case["status"] == "OPEN"
            else "common.closed"
        )

        evidence_count = len(
            self.evidence_manager.list_evidences(
                case_id
            )
        )

        details = "\n".join([
            f"{tr('case.number')}: {case['case_number']}",
            f"{tr('case.name')}: {case['name']}",
            f"{tr('common.investigator')}: {case['investigator']}",
            f"{tr('common.date')}: {case['analysis_date']}",
            f"{tr('case.evidence_type')}: {case['evidence_type']}",
            f"{tr('common.status')}: {status}",
            f"{tr('case.evidence_count')}: {evidence_count}",
            "",
            tr("common.description") + ":",
            case["description"],
            "",
            tr("common.observations") + ":",
            case["observations"],
        ])

        dialog = QMessageBox(self)

        dialog.setWindowTitle(
            f"Elowen | {tr('case.information')}"
        )

        dialog.setTextFormat(
            Qt.TextFormat.PlainText
        )

        dialog.setText(details)

        dialog.exec()

    # Cambio de apariencia

    def change_theme(self, index):

        theme = self.theme_selector.itemData(
            index
        )

        if theme in ("light", "dark"):

            self.theme_manager.apply_theme(
                theme
            )

            apply_readable_control_metrics(self)

            self.analysis_page.set_theme(theme)
            self.intelligence_page.set_theme(theme)
            self.documents_page.set_theme(theme)
            self.geospatial_page.set_theme(theme)

            self.refresh_icons()

    # Cambio de idioma

    def change_language(self, index):

        if self.task_runner.active_tasks:
            QMessageBox.information(
                self,
                tr("common.validation"),
                tr("workcopy.busy"),
            )
            current = self.language_selector.findData(
                self.language_manager.current_language
            )
            self.language_selector.blockSignals(True)
            self.language_selector.setCurrentIndex(max(current, 0))
            self.language_selector.blockSignals(False)
            return

        language = self.language_selector.itemData(
            index
        )

        if language in LANGUAGES:

            self.language_manager.set_language(
                language
            )

    def reload_language(self, language):

        QTimer.singleShot(
            0,
            self.rebuild_translated_interface
        )

    def rebuild_translated_interface(self):

        previous_page = self.pages.currentIndex()
        previous_navigation = self.current_navigation_index
        page_contexts = [page.get_context() for page in self._context_pages]

        old_widget = self.takeCentralWidget()

        self.build_interface()

        for page, context in zip(self._context_pages, page_contexts):
            page.apply_context(context)

        if previous_page == 5 and previous_navigation in {4, 5, 6, 7}:
            self.navigate_section(previous_navigation)
        elif previous_page == 6 and previous_navigation in {8, 9}:
            self.navigate_section(previous_navigation)
        else:
            self.show_page(previous_page)

        if old_widget is not None:

            old_widget.deleteLater()
