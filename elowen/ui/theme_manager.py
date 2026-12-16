
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor, QPalette

from elowen.config import ASSETS_DIR
from elowen.ui.design.tokens import THEMES

class ThemeManager:

    def __init__(self, app):
        self.app = app

        self.settings = QSettings(
            "Elowen",
            "Elowen Forensics"
        )

        self.current_theme = self.settings.value(
            "appearance/theme",
            "light",
            type=str
        )

        if self.current_theme not in THEMES:
            self.current_theme = "light"

    def apply_theme(self, theme=None):
        if theme is None:
            theme = self.current_theme

        if theme not in THEMES:
            raise ValueError("Tema no compatible.")

        colors = THEMES[theme]

        scheme = (
            Qt.ColorScheme.Dark
            if theme == "dark"
            else Qt.ColorScheme.Light
        )

        self.app.styleHints().setColorScheme(scheme)

        palette = QPalette()

        roles = {
            QPalette.ColorRole.Window: "BG",
            QPalette.ColorRole.WindowText: "TEXT",
            QPalette.ColorRole.Base: "INPUT",
            QPalette.ColorRole.AlternateBase: "ALTERNATE",
            QPalette.ColorRole.Text: "TEXT",
            QPalette.ColorRole.Button: "PRIMARY",
            QPalette.ColorRole.ButtonText: "BUTTON_TEXT",
            QPalette.ColorRole.Highlight: "SELECTED",
            QPalette.ColorRole.HighlightedText: "SELECTED_TEXT",
            QPalette.ColorRole.PlaceholderText: "MUTED",
            QPalette.ColorRole.ToolTipBase: "CARD",
            QPalette.ColorRole.ToolTipText: "TEXT",
            QPalette.ColorRole.Link: "PRIMARY",
        }

        for role, color_name in roles.items():
            palette.setColor(
                role,
                QColor(colors[color_name])
            )

        self.app.setPalette(palette)

        stylesheet_path = (
            ASSETS_DIR / "styles" / "main.qss"
        )

        stylesheet = stylesheet_path.read_text(
            encoding="utf-8"
        )
        studio_path = ASSETS_DIR / "styles" / "forensic_studio.qss"
        stylesheet += "\n" + studio_path.read_text(encoding="utf-8")

        for key, value in colors.items():
            stylesheet = stylesheet.replace(
                f"@{key}@",
                value
            )

        self.app.setStyleSheet(stylesheet)

        self.current_theme = theme

        self.settings.setValue(
            "appearance/theme",
            theme
        )

        self.settings.sync()
