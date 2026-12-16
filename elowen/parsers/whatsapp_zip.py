"""In-memory, bounded reader for WhatsApp export ZIP containers."""

from dataclasses import dataclass
import hashlib
import io
import re
import stat
import zipfile

from elowen.parsers.whatsapp_txt import _validate_parse_options, parse_whatsapp_txt


@dataclass(frozen=True)
class ZipLimits:
    max_entries: int = 2000
    max_entry_bytes: int = 100 * 1024 * 1024
    max_total_bytes: int = 500 * 1024 * 1024
    max_compression_ratio: int = 250


def _validate_name(name: str) -> str:
    normalized = name.replace("\\", "/")
    parts = normalized.split("/")
    if (not normalized or normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized)
            or any(part in {"", ".", ".."} for part in parts if part != "")
            or ":" in normalized or any(ord(ch) < 32 for ch in normalized)):
        raise ValueError("Unsafe ZIP entry path.")
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    windows_parts = [part.rstrip(" .") for part in parts]
    if any(original and not trimmed for original, trimmed in zip(parts, windows_parts)):
        raise ValueError("ZIP contains a path component that is unsafe on Windows.")
    if any(part.split(".", 1)[0].upper() in reserved for part in windows_parts):
        raise ValueError("ZIP contains a reserved Windows path.")
    return normalized


def read_whatsapp_zip(data: bytes, *, date_format="AUTO", owner=None, limits=ZipLimits(),
                      include_attachment_data=False, attachment_names=None,
                      include_document_data=False):
    if not isinstance(data, bytes):
        raise ValueError("WhatsApp ZIP input must be bytes from a verified working copy.")
    date_format, owner = _validate_parse_options(date_format, owner)
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise ValueError("Input is not a valid ZIP archive.")
    result = {"conversations": [], "attachments": [], "warnings": [],
              "archive_sha256": hashlib.sha256(data).hexdigest()}
    seen = set()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > limits.max_entries:
                raise ValueError("ZIP entry count exceeds configured limit.")
            total_declared = 0
            total_actual = 0
            for info in infos:
                name = _validate_name(info.filename)
                if info.is_dir():
                    continue
                collision_key = "/".join(part.rstrip(" .").casefold() for part in name.split("/"))
                if collision_key in seen:
                    raise ValueError("ZIP contains duplicate or case-colliding names.")
                seen.add(collision_key)
                mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode):
                    raise ValueError("ZIP symbolic links are not supported.")
                if info.file_size > limits.max_entry_bytes:
                    raise ValueError("ZIP entry exceeds configured size limit.")
                total_declared += info.file_size
                if total_declared > limits.max_total_bytes:
                    raise ValueError("ZIP expanded size exceeds configured limit.")
                if info.file_size and info.compress_size == 0:
                    raise ValueError("ZIP entry has an invalid compression ratio.")
                if info.compress_size and info.file_size / info.compress_size > limits.max_compression_ratio:
                    raise ValueError("ZIP entry exceeds configured compression ratio.")
                chunks, actual = [], 0
                with archive.open(info, "r") as stream:
                    while True:
                        block = stream.read(min(64 * 1024, limits.max_entry_bytes - actual + 1))
                        if not block:
                            break
                        actual += len(block)
                        if actual > limits.max_entry_bytes or total_actual + actual > limits.max_total_bytes:
                            raise ValueError("ZIP expanded data exceeded configured limit while reading.")
                        chunks.append(block)
                total_actual += actual
                payload = b"".join(chunks)
                is_text = name.casefold().endswith(".txt")
                if is_text:
                    parsed = parse_whatsapp_txt(payload, date_format=date_format, owner=owner)
                    if parsed.messages or name.rsplit("/", 1)[-1].casefold() == "chat.txt":
                        result["conversations"].append({"name": name, "data": payload, "parsed": parsed,
                                                        "sha256": hashlib.sha256(payload).hexdigest()})
                        continue
                kind = _media_type(name)
                if kind:
                    attachment = {"name": name, "media_type": kind,
                        "size_bytes": len(payload), "md5": hashlib.md5(payload).hexdigest(),
                        "sha1": hashlib.sha1(payload).hexdigest(),
                        "sha256": hashlib.sha256(payload).hexdigest()}
                    payload_kinds = {"IMAGE", "VIDEO", "AUDIO"}
                    if include_document_data:
                        payload_kinds.add("DOCUMENT")
                    if (include_attachment_data and kind in payload_kinds
                            and (attachment_names is None or name in attachment_names)):
                        attachment["payload"] = payload
                    result["attachments"].append(attachment)
            if not result["conversations"]:
                raise ValueError("ZIP contains no recognized WhatsApp TXT conversation.")
    except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
        raise ValueError("ZIP could not be read safely.") from exc
    return result


def _media_type(name):
    ext = name.rsplit(".", 1)[-1].casefold() if "." in name else ""
    mapping = {"jpg":"IMAGE", "jpeg":"IMAGE", "png":"IMAGE", "gif":"IMAGE", "webp":"IMAGE",
               "mp4":"VIDEO", "mov":"VIDEO", "3gp":"VIDEO", "opus":"AUDIO", "ogg":"AUDIO",
               "mp3":"AUDIO", "m4a":"AUDIO", "wav":"AUDIO", "pdf":"DOCUMENT", "doc":"DOCUMENT",
               "docx":"DOCUMENT", "xls":"DOCUMENT", "xlsx":"DOCUMENT", "ppt":"DOCUMENT",
               "pptx":"DOCUMENT", "txt":"DOCUMENT", "csv":"DOCUMENT"}
    return mapping.get(ext, "OTHER")
