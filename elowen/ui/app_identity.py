"""Platform integration for Elowen's application identity and window icon."""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtGui import QIcon

from elowen.config import ICONS_DIR


APP_USER_MODEL_ID = "Elowen.WhatsAppForensicIntelligence"


def set_windows_app_user_model_id(*, platform_name=None, api_call=None) -> bool:
    """Set a stable Windows taskbar identity without changing machine settings."""
    platform_name = sys.platform if platform_name is None else platform_name
    if platform_name != "win32":
        return False

    if api_call is None:
        try:
            shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            api_call = shell32.SetCurrentProcessExplicitAppUserModelID
            api_call.argtypes = [ctypes.c_wchar_p]
            api_call.restype = ctypes.c_long
        except (AttributeError, OSError):
            return False

    result = api_call(APP_USER_MODEL_ID)
    if result != 0:
        raise OSError(f"SetCurrentProcessExplicitAppUserModelID failed with HRESULT 0x{result & 0xffffffff:08x}")
    return True


def application_icon() -> QIcon:
    """Load a path-independent ICO, with the botanical SVG as a fallback."""
    checked = []
    for path in (ICONS_DIR / "elowen.ico", ICONS_DIR / "elowen_logo.svg"):
        checked.append(str(path))
        if path.is_file():
            icon = QIcon(str(path))
            if not icon.isNull():
                return icon
    raise RuntimeError("Elowen botanical icon could not be loaded from: " + ", ".join(checked))
