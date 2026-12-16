
import pytest

from string import Formatter

from PySide6.QtCore import QSettings

from elowen.ui.language_manager import (
    LanguageManager,
    LANGUAGES,
)


@pytest.fixture
def manager(tmp_path):

    settings = QSettings(
        str(tmp_path / "settings.ini"),
        QSettings.Format.IniFormat
    )

    return LanguageManager(
        settings=settings
    )


def test_supported_languages():

    assert set(LANGUAGES) == {
        "es",
        "en",
    }


def test_default_language(manager):

    assert manager.current_language == "es"

    assert manager.translate(
        "nav.home"
    ) == "Inicio"


def test_switch_to_english(manager):

    manager.set_language("en")

    assert manager.current_language == "en"

    assert manager.translate(
        "nav.home"
    ) == "Home"

    assert manager.translate(
        "dashboard.welcome"
    ) == "Welcome to Elowen"


def test_switch_back_to_spanish(manager):

    manager.set_language("en")
    manager.set_language("es")

    assert manager.translate(
        "nav.evidence"
    ) == "Evidencias"


def test_language_persistence(manager):

    manager.set_language("en")

    restored = LanguageManager(
        settings=manager.settings
    )

    assert restored.current_language == "en"


def test_catalog_key_consistency(manager):

    spanish = manager.catalogs["es"]
    english = manager.catalogs["en"]

    assert set(spanish) == set(english)

    assert all(
        value.strip()
        for value in spanish.values()
    )

    assert all(
        value.strip()
        for value in english.values()
    )


def test_missing_translation(manager):

    assert manager.translate(
        "unknown.translation"
    ) == "unknown.translation"


def test_invalid_language(manager):

    with pytest.raises(ValueError):

        manager.set_language("invalid")


def test_translation_parameters(manager):

    manager.set_language("en")

    message = manager.translate(
        "case.save_error",
        error="Test error"
    )

    assert message == (
        "The case could not be saved: Test error"
    )


def test_placeholder_consistency(manager):

    formatter = Formatter()

    spanish = manager.catalogs["es"]
    english = manager.catalogs["en"]

    def fields(text):

        return {
            field
            for _, field, _, _ in formatter.parse(text)
            if field is not None
        }

    for key in spanish:

        assert fields(spanish[key]) == fields(
            english[key]
        ), key


def test_language_change_signal(manager):

    received = []

    manager.language_changed.connect(
        received.append
    )

    manager.set_language("en")

    assert received == ["en"]
