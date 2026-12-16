"""Compatibility exports for the application multimedia-navigation use case."""

from elowen.application.multimedia_navigation import MultimediaNavigationService
from elowen.domain.contracts import MediaNavigationResolution, MediaNavigationTarget

MultimediaNavigationController = MultimediaNavigationService

__all__ = ["MediaNavigationResolution", "MediaNavigationTarget", "MultimediaNavigationController"]
