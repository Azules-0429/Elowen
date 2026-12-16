"""Shared Qt application fixture for tests that need Qt Widgets/Gui."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qapplication():
    """Provide one QApplication, rejecting an incompatible earlier core app."""
    existing = QCoreApplication.instance()
    if existing is None:
        existing = QApplication([])
    if not isinstance(existing, QApplication):
        pytest.fail(
            "A QCoreApplication was created before QApplication; Qt GUI tests need QApplication.",
            pytrace=False,
        )
    return existing
