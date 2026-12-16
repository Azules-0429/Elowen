"""Generate deterministic, wholly synthetic WhatsApp demonstration inputs."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import struct
import wave
import zipfile
import zlib


ANDROID = (
    "25/11/2026, 08:05 - Ana: Hola 🌱\n"
    "Esta es una segunda línea.\n"
    "25/11/2026, 08:06 - Bruno: IMG_20261125-WA0001.png (archivo adjunto)\n"
    "25/11/2026, 08:07 - Ana: <Media omitted>\n"
    "25/11/2026, 08:08 - Se cambió el asunto\n"
    "03/04/26, 8:09 PM - Bruno: Fecha ambigua de demostración\n"
    "25/11/2026, 08:10 - Ana: missing_demo.jpg (archivo adjunto)\n"
)
IOS = (
    "[25/11/2026, 08:05:30] Ana: Conversación individual sintética\n"
    "[25/11/2026, 08:06:00] Bruno: Audio_20261125-WA0002.wav (archivo adjunto)\n"
)
GROUP = (
    "25/11/2026, 09:00 - Ana: Mensaje de prueba grupal\n"
    "25/11/2026, 09:01 - Bruno: Segundo remitente observado\n"
    "25/11/2026, 09:02 - Carla: Tercer remitente observado\n"
)


def _png_1x1():
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
    header = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    scanline = bytes((0, 36, 139, 12, 255))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(scanline)) + chunk(b"IEND", b"")


def _sha(data):
    return {"md5": hashlib.md5(data).hexdigest(), "sha1": hashlib.sha1(data).hexdigest(), "sha256": hashlib.sha256(data).hexdigest()}


def _pdf():
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 100] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length 41 >>\nstream\nBT /F1 10 Tf 10 50 Td (Synthetic) Tj ET\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    body = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for idx, obj in enumerate(objects, 1):
        offsets.append(len(body)); body.extend(f"{idx} 0 obj\n".encode()); body.extend(obj); body.extend(b"\nendobj\n")
    xref = len(body); body.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]: body.extend(f"{offset:010d} 00000 n \n".encode())
    body.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(body)


def generate_scenarios(output_dir):
    target = Path(output_dir).expanduser().resolve()
    if not str(output_dir).strip():
        raise ValueError("An explicit output directory is required.")
    target.mkdir(parents=True, exist_ok=True)
    if any(target.iterdir()):
        raise FileExistsError("Output directory must be empty to prevent overwriting user files.")
    android = ANDROID.encode("utf-8")
    ios = IOS.encode("utf-8-sig")
    group = GROUP.encode("utf-8")
    wav_stream = io.BytesIO()
    with wave.open(wav_stream, "wb") as audio:
        audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(8000)
        audio.writeframes(b"\0\0" * 800)
    audio_bytes = wav_stream.getvalue()
    document = _pdf()
    files = {
        "chat_android.txt": android,
        "chat_ios.txt": ios,
        "chat_group.txt": group,
        "demo.png": _png_1x1(),
        "demo.wav": audio_bytes,
        "notes.pdf": document,
    }
    for name, data in files.items(): (target / name).write_bytes(data)
    zip_path = target / "whatsapp_export_synthetic.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in (("chat_android.txt", android), ("chat_ios.txt", ios), ("chat_group.txt", group),
                           ("IMG_20261125-WA0001.png", _png_1x1()),
                           ("Audio_20261125-WA0002.wav", audio_bytes), ("documents/notes.pdf", document)):
            info = zipfile.ZipInfo(name, date_time=(2026, 11, 26, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    con_path = target / "synthetic_incompatible.sqlite"
    with sqlite3.connect(con_path) as connection:
        connection.execute("CREATE TABLE synthetic_fixture_notice (message TEXT NOT NULL)")
        connection.execute("INSERT INTO synthetic_fixture_notice VALUES (?)", ("Not a WhatsApp database; deliberate unsupported fixture",))
    zip_data = zip_path.read_bytes()
    files[zip_path.name] = zip_data
    files[con_path.name] = con_path.read_bytes()
    manifest = {
        "synthetic_only": True,
        "generator": "elowen.utils.synthetic_scenarios",
        "expected": {
            "android_messages": 6,
            "ios_messages": 2,
            "group_messages": 3,
            "zip_txt_files": 3,
            "group_classification": "limited sender-count inference; sender list is not complete membership",
            "zip_media": ["IMAGE", "AUDIO", "DOCUMENT"],
            "missing_attachment_reference": "missing_demo.jpg",
            "ambiguous_date_in_android": "03/04/26",
            "sqlite_fixture": "intentionally incompatible; no WhatsApp schema claimed",
            "video_fixture": "not generated; no suitable fixture tooling configured",
        },
        "files": {name: {"size_bytes": len(data), **_sha(data)} for name, data in sorted(files.items())},
    }
    (target / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", help="explicit empty output directory for synthetic files")
    args = parser.parse_args()
    manifest = generate_scenarios(args.output_dir)
    print(json.dumps({"output": str(Path(args.output_dir).resolve()), "files": len(manifest["files"]), "synthetic_only": True}, indent=2))


if __name__ == "__main__":
    main()
