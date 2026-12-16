
import json

from pathlib import Path

from PySide6.QtCore import QObject, QSettings, Signal

from elowen.config import ASSETS_DIR


LANGUAGES = {
    "es": "Español",
    "en": "English",
}

DEFAULT_LANGUAGE = "es"

LANGUAGES_DIR = ASSETS_DIR / "languages"


class LanguageManager(QObject):

    language_changed = Signal(str)

    def __init__(
        self,
        languages_dir=None,
        settings=None
    ):
        super().__init__()

        self.languages_dir = Path(
            languages_dir or LANGUAGES_DIR
        )

        self.settings = (
            settings
            if settings is not None
            else QSettings(
                "Elowen",
                "Elowen Forensics"
            )
        )

        self.catalogs = {}

        for language in LANGUAGES:
            self.catalogs[language] = (
                self.load_catalog(language)
            )

        self.current_language = self.settings.value(
            "appearance/language",
            DEFAULT_LANGUAGE,
            type=str
        )

        if self.current_language not in LANGUAGES:
            self.current_language = DEFAULT_LANGUAGE

    def load_catalog(self, language):

        path = self.languages_dir / f"{language}.json"

        with path.open(
            "r",
            encoding="utf-8"
        ) as file:

            catalog = json.load(file)

        if not isinstance(catalog, dict):
            raise ValueError(
                f"Invalid language catalog: {language}"
            )

        if not all(
            isinstance(key, str)
            and isinstance(value, str)
            for key, value in catalog.items()
        ):
            raise ValueError(
                f"Invalid translation values: {language}"
            )

        return catalog

    def translate(self, key, **values):

        catalog = self.catalogs[
            self.current_language
        ]

        fallback = self.catalogs[
            DEFAULT_LANGUAGE
        ]

        text = catalog.get(
            key,
            fallback.get(key, key)
        )

        if values:
            return text.format(**values)

        return text

    def set_language(self, language):

        if language not in LANGUAGES:
            raise ValueError(
                f"Unsupported language: {language}"
            )

        if language == self.current_language:
            return

        self.current_language = language

        self.settings.setValue(
            "appearance/language",
            language
        )

        self.settings.sync()

        self.language_changed.emit(language)


_manager = None


def initialize_language_manager():

    global _manager

    _manager = LanguageManager()

    return _manager


def get_language_manager():

    global _manager

    if _manager is None:
        _manager = LanguageManager()

    return _manager


def tr(key, **values):

    return get_language_manager().translate(
        key,
        **values
    )
