
from pathlib import Path
import os
import sys

APP_NAME = "Elowen"
APP_VERSION = "1.0.0 RC"

APP_SUBTITLE = "WhatsApp Forensic Intelligence"
APP_SLOGAN = "Every conversation has roots."

_FROZEN = bool(getattr(sys, "frozen", False))

# PyInstaller's one-dir resource root is immutable application content. Keep
# it separate from user evidence, databases, exports, and working copies.
if _FROZEN:
    BASE_DIR = Path(getattr(sys, "_MEIPASS")).resolve()
    _LOCAL_APP_DATA = Path(
        os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
    ).expanduser()
    WORKSPACE_DIR = (_LOCAL_APP_DATA / "Elowen").resolve()
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
    WORKSPACE_DIR = Path(
        os.environ.get("ELOWEN_DATA_DIR", str(BASE_DIR / "workspace"))
    ).expanduser().resolve()

DATABASE_PATH = WORKSPACE_DIR / "elowen.db"

ASSETS_DIR = BASE_DIR / "assets"
ICONS_DIR = ASSETS_DIR / "icons"

TEMPLATES_DIR = BASE_DIR / "templates"

CHUNK_SIZE = 1024 * 1024

COLORS = {
    "forest": "#24583D",
    "emerald": "#34743B",
    "sage": "#B8D3B1",
    "soft_green": "#E5EDE2",
    "pearl": "#F7F9F5",
    "white": "#FFFFFF",
    "text": "#173D30",
    "muted": "#60796A",
    "border": "#D4E2D0",
}
