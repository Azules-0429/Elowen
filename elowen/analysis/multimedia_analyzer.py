"""Self-contained, bounded media analysis for verified WhatsApp ZIP payloads."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ExifTags, UnidentifiedImageError

from elowen.analysis.media_pipeline import analyze_image_payload, analyze_av_payload


ENGINE_VERSION = "2.0"
MAX_MEDIA_BYTES = 25 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
MAX_PREVIEW_EDGE = 2048
MAX_PREVIEW_BYTES = 8 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


def detect_format(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "GIF"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12].decode("ascii", "ignore").strip().upper()
        if brand in {"3GP4", "3GP5", "3GP6", "3G2A", "3G2B"}:
            return "3GPP"
        return "MP4/ISO-BMFF"
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return "WAV"
    if data.startswith(b"OggS"):
        return "OGG"
    if data.startswith(b"ID3") or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return "MP3"
    if data.startswith(b"fLaC"):
        return "FLAC"
    if len(data) >= 12 and data[4:8] == b"FORM" and data[8:12] in {b"AIFF", b"AIFC"}:
        return "AIFF"
    # AAC ADTS sync word: 12 bits all set, followed by layer bits 00.
    if len(data) >= 2 and data[0] == 0xFF and data[1] & 0xF6 == 0xF0:
        return "AAC/ADTS"
    return "UNKNOWN"


def analyze_media(data: bytes, filename: str, *, allow_external_tools: bool | None = None) -> dict:
    """Analyze bounded bytes only. ``allow_external_tools`` remains a no-op API shim."""
    detected = detect_format(data)
    declared = _extension_format(Path(filename).suffix.casefold())
    result = {"format_detected": detected, "extension_declared": declared,
        "size_bytes": len(data), "status": "READABLE", "metadata": {},
        "warnings": [], "tools": {}, "derived_artifacts": []}
    if len(data) > MAX_MEDIA_BYTES:
        result["status"] = "LIMIT_EXCEEDED"
        result["warnings"].append("Media exceeds the configured 25 MiB analysis limit.")
        return result
    if detected == "UNKNOWN":
        result["status"] = "UNKNOWN_FORMAT"
        result["warnings"].append("No supported content signature was recognized.")
        return result
    if declared != "UNKNOWN" and not _compatible(declared, detected):
        result["warnings"].append("Declared extension does not match the detected content signature.")
    if detected in {"JPEG", "PNG", "GIF", "WEBP"}:
        inspected = analyze_image_payload(data, max_pixels=MAX_IMAGE_PIXELS)
    else:
        inspected = analyze_av_payload(data, detected)
    result["status"] = inspected["status"]
    result["metadata"].update(inspected.get("metadata", {}))
    result["tools"].update(inspected.get("tools", {}))
    result["derived_artifacts"].extend(inspected.get("derived_artifacts", []))
    result["warnings"].extend(inspected.get("warnings", []))
    return result


def create_safe_preview(data: bytes) -> bytes:
    """Return a bounded high-resolution PNG view in memory for internal zoom."""
    if len(data) > MAX_MEDIA_BYTES:
        raise ValueError("Preview source exceeds the configured size limit.")
    if detect_format(data) not in {"JPEG", "PNG", "GIF", "WEBP"}:
        raise ValueError("Preview is only available for recognized raster images.")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise ValueError("Image exceeds the configured pixel limit.")
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.thumbnail((MAX_PREVIEW_EDGE, MAX_PREVIEW_EDGE), Image.Resampling.LANCZOS)
            if image.mode not in {"RGB", "RGBA"}:
                image = image.convert("RGBA" if "transparency" in image.info else "RGB")
            output = io.BytesIO()
            image.save(output, format="PNG", optimize=True)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ValueError("Image cannot be decoded safely.") from error
    if output.tell() > MAX_PREVIEW_BYTES:
        raise ValueError("Generated preview exceeds the configured byte limit.")
    return output.getvalue()


def _extension_format(extension):
    return {".jpg":"JPEG", ".jpeg":"JPEG", ".png":"PNG", ".gif":"GIF", ".webp":"WEBP",
        ".wav":"WAV", ".mp3":"MP3", ".aac":"AAC/ADTS", ".opus":"OGG", ".ogg":"OGG",
        ".mp4":"MP4/ISO-BMFF", ".mov":"MP4/ISO-BMFF", ".3gp":"3GPP", ".m4a":"MP4/ISO-BMFF",
        ".flac":"FLAC", ".aiff":"AIFF"}.get(extension, "UNKNOWN")


def _compatible(declared, detected):
    return declared == detected or declared == "OGG" and detected == "OGG"
