
import sys

from PySide6.QtWidgets import QApplication
from elowen.config import APP_NAME
from elowen.application.container import ApplicationContainer

from elowen.ui.main_window import MainWindow
from elowen.ui.theme_manager import ThemeManager
from elowen.ui.app_identity import application_icon, set_windows_app_user_model_id

from elowen.ui.language_manager import (
    initialize_language_manager,
)


def main():

    # Windows uses this process identity for taskbar grouping and icon selection.
    # It must be set before QApplication or any native window is created.
    set_windows_app_user_model_id()

    app = QApplication(sys.argv)

    # Set the botanical identity before initializing other Qt services or
    # creating any top-level widgets so Windows can associate the window icon.
    app.setWindowIcon(application_icon())

    app.setApplicationName(APP_NAME)
    app.setOrganizationName("Elowen")
    app.setStyle("Fusion")

    language_manager = initialize_language_manager()

    theme_manager = ThemeManager(app)
    theme_manager.apply_theme()
    container = ApplicationContainer.compose()

    window = MainWindow(
        theme_manager,
        language_manager,
        container=container,
    )

    window.show()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
