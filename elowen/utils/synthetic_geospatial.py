"""Deterministic synthetic WhatsApp location evidence for local validation."""

from __future__ import annotations

import io
import hashlib
import json
import zipfile


FIXED_ZIP_TIME = (2020, 1, 1, 0, 0, 0)
SYNTHETIC_CHAT = (
    "13/12/2026, 09:15 - Persona de prueba: Punto textual 19.432608, -99.133209\n"
    "13/12/2026, 09:16 - Persona de prueba: https://www.google.com/maps?q=19.432608,-99.133209\n"
    "13/12/2026, 09:17 - Persona de prueba: https://maps.app.goo.gl/SYNTHETIC-ONLY\n"
    "13/12/2026, 09:18 - Persona de prueba: geo:37.80342778,-122.41114444\n"
    "13/12/2026, 09:19 - Persona de prueba: gps_photo.jpg (archivo adjunto)\n"
)


def build_synthetic_geospatial_zip() -> bytes:
    """Return a byte-identical ZIP with chat locations and a synthetic GPS JPEG."""
    from elowen.utils.synthetic_multimedia import _gps_exif_jpeg

    members = {
        "chat.txt": SYNTHETIC_CHAT.encode("utf-8"),
        "gps_photo.jpg": _gps_exif_jpeg(),
        "SYNTHETIC_NOTICE.json": json.dumps({
            "notice": "All names, messages, dates, coordinates, and image metadata in this fixture are synthetic.",
            "coordinates_are_unauthenticated": True,
            "map_links_must_not_be_opened": True,
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"),
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=9) as archive:
        for name in sorted(members):
            info = zipfile.ZipInfo(name, FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o600 << 16
            archive.writestr(info, members[name], compress_type=zipfile.ZIP_DEFLATED,
                             compresslevel=9)
    return output.getvalue()


def synthetic_manifest(archive_bytes: bytes) -> dict:
    """Describe this generated archive without asserting authenticity."""
    with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as archive:
        files = [{"path": name, "size_bytes": len(payload),
                  "sha256": hashlib.sha256(payload).hexdigest()}
                 for name in sorted(archive.namelist())
                 for payload in (archive.read(name),)]
    return {"notice": "Synthetic test evidence; no real people or location data.",
        "archive_sha256": hashlib.sha256(archive_bytes).hexdigest(),
        "files": files,
        "limitations": ["Declared coordinates are not authenticated.",
            "A location share does not establish physical presence.",
            "Map links are never resolved online."]}
