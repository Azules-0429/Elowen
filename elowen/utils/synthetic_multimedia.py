"""Create a deterministic, clearly synthetic WhatsApp multimedia export using in-process libraries."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import struct
import wave
import zipfile

import av
import numpy as np
from PIL import Image, ImageDraw

from elowen.analysis.multimedia_analyzer import MAX_MEDIA_BYTES


_FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)
_GPS_LATITUDE = (37, 48, 1234, 100)
_GPS_LONGITUDE = (122, 24, 4012, 100)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _jpeg(color, *, label):
    image = Image.new("RGB", (480, 320), color)
    draw = ImageDraw.Draw(image)
    draw.text((24, 24), f"SYNTHETIC · {label}", fill="white")
    output = io.BytesIO(); image.save(output, format="JPEG", quality=88, optimize=False)
    return output.getvalue()


def _ascii_entry(tag, text, data_offset):
    value = text.encode("ascii") + b"\x00"
    field = value.ljust(4, b"\x00") if len(value) <= 4 else struct.pack("<I", data_offset)
    return struct.pack("<HHI", tag, 2, len(value)) + field, (value if len(value) > 4 else b"")


def _gps_exif_jpeg():
    """Build a minimal TIFF/EXIF APP1 segment with synthetic camera and GPS values."""
    base = _jpeg((40, 105, 70), label="EXIF AND GPS TEST")
    make, model, date = b"ElowenSynthetic\x00", b"DemoCamera\x00", b"2026:11:25 10:00:00\x00"
    ifd0_start = 8
    ifd0_end = ifd0_start + 2 + 4 * 12 + 4
    gps_ifd_start = ifd0_end
    gps_ifd_end = gps_ifd_start + 2 + 4 * 12 + 4
    make_offset = gps_ifd_end
    model_offset = make_offset + len(make)
    date_offset = model_offset + len(model)
    gps_values_offset = date_offset + len(date)
    make_entry, _ = _ascii_entry(0x010F, "ElowenSynthetic", make_offset)
    model_entry, _ = _ascii_entry(0x0110, "DemoCamera", model_offset)
    date_entry, _ = _ascii_entry(0x0132, "2026:11:25 10:00:00", date_offset)
    gps_pointer = struct.pack("<HHII", 0x8825, 4, 1, gps_ifd_start)
    ifd0 = struct.pack("<H", 4) + make_entry + model_entry + date_entry + gps_pointer + b"\x00\x00\x00\x00"
    latitude_offset = gps_values_offset
    longitude_offset = latitude_offset + 24
    gps_entries = b"".join((
        struct.pack("<HHI", 1, 2, 2) + b"N\x00\x00\x00",
        struct.pack("<HHII", 2, 5, 3, latitude_offset),
        struct.pack("<HHI", 3, 2, 2) + b"W\x00\x00\x00",
        struct.pack("<HHII", 4, 5, 3, longitude_offset),
    ))
    gps_ifd = struct.pack("<H", 4) + gps_entries + b"\x00\x00\x00\x00"
    ratios = b"".join(struct.pack("<II", value, denominator) for value, denominator in
        ((37, 1), (48, 1), (1234, 100), (122, 1), (24, 1), (4012, 100)))
    tiff = b"II\x2a\x00" + struct.pack("<I", ifd0_start) + ifd0 + gps_ifd + make + model + date + ratios
    app1 = b"Exif\x00\x00" + tiff
    segment = b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1
    return base[:2] + segment + base[2:]


def _xmp_iptc_jpeg():
    base = _jpeg((115, 72, 150), label="XMP IPTC TEST")
    xmp = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/" dc:format="synthetic" '
        b'dc:description="SYNTHETIC XMP METADATA ONLY"/></rdf:RDF></x:xmpmeta>')
    xmp_packet = b"http://ns.adobe.com/xap/1.0/\x00" + xmp
    xmp_segment = b"\xff\xe1" + struct.pack(">H", len(xmp_packet) + 2) + xmp_packet
    iim = b"\x1c\x02\x05\x00\x12SYNTHETIC IPTC"
    resource = b"8BIM\x04\x04\x00\x00" + struct.pack(">I", len(iim)) + iim
    if len(iim) % 2: resource += b"\x00"
    app13 = b"Photoshop 3.0\x00" + resource
    iptc_segment = b"\xff\xed" + struct.pack(">H", len(app13) + 2) + app13
    return base[:2] + xmp_segment + iptc_segment + base[2:]


def _png(color):
    output = io.BytesIO()
    image = Image.new("RGBA", (320, 200), (*color, 255))
    ImageDraw.Draw(image).text((16, 16), "SYNTHETIC PNG", fill="white")
    image.save(output, format="PNG", optimize=False)
    return output.getvalue()


def _webp(color):
    output = io.BytesIO()
    Image.new("RGB", (300, 180), color).save(output, format="WEBP", quality=85, method=4)
    return output.getvalue()


def _video_mp4_h264():
    output = io.BytesIO()
    with av.open(output, "w", format="mp4") as container:
        container.metadata["creation_time"] = "2026-01-01T00:00:00Z"
        stream = container.add_stream("libx264", rate=12)
        stream.width = 320; stream.height = 180; stream.pix_fmt = "yuv420p"
        stream.options = {"preset": "ultrafast", "crf": "28", "threads": "1"}
        for number in range(36):
            array = np.zeros((180, 320, 3), dtype=np.uint8)
            x = (number * 7) % 260
            array[50:100, x:x + 60] = (35, 125, 75)
            frame = av.VideoFrame.from_ndarray(array, format="rgb24")
            frame.pts = number
            for packet in stream.encode(frame): container.mux(packet)
        for packet in stream.encode(None): container.mux(packet)
    return output.getvalue()


def _audio_bytes(codec, format_name, samples_per_frame):
    output = io.BytesIO()
    options = {"serial_offset": "0"} if format_name == "ogg" else None
    with av.open(output, "w", format=format_name, options=options) as container:
        container.metadata["creation_time"] = "2026-01-01T00:00:00Z"
        stream = container.add_stream(codec, rate=48_000)
        stream.layout = "mono"
        total = samples_per_frame * 50
        samples = np.zeros(total, dtype=np.float32)
        for index in range(0, total, 2400):
            end = min(total, index + 2400)
            phase = np.arange(index, end, dtype=np.float32) / 48_000
            samples[index:end] = 0.22 * np.sin(2 * np.pi * 440 * phase)
        for offset in range(0, len(samples), samples_per_frame):
            part = samples[offset:offset + samples_per_frame]
            if len(part) < samples_per_frame:
                part = np.pad(part, (0, samples_per_frame - len(part)))
            frame = av.AudioFrame.from_ndarray(part[None, :], format="fltp", layout="mono")
            frame.sample_rate = 48_000
            for packet in stream.encode(frame): container.mux(packet)
        for packet in stream.encode(None): container.mux(packet)
    data = output.getvalue()
    return _normalize_ogg_serial(data) if format_name == "ogg" else data


def _ogg_crc(data):
    crc = 0
    for value in data:
        crc ^= value << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc


def _normalize_ogg_serial(data):
    """Set a stable Ogg stream serial and recalculate page CRCs for reproducible fixtures."""
    output = bytearray(data); offset = 0
    while offset < len(output):
        if output[offset:offset + 4] != b"OggS" or offset + 27 > len(output):
            raise ValueError("PyAV returned a malformed Ogg fixture.")
        segment_count = output[offset + 26]
        header_end = offset + 27 + segment_count
        if header_end > len(output): raise ValueError("PyAV returned a truncated Ogg page.")
        page_end = header_end + sum(output[offset + 27:header_end])
        if page_end > len(output): raise ValueError("PyAV returned a truncated Ogg page body.")
        output[offset + 14:offset + 18] = (1).to_bytes(4, "little")
        output[offset + 22:offset + 26] = b"\x00\x00\x00\x00"
        output[offset + 22:offset + 26] = _ogg_crc(output[offset:page_end]).to_bytes(4, "little")
        offset = page_end
    return bytes(output)


def _wav():
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1); stream.setsampwidth(2); stream.setframerate(16_000)
        samples = np.arange(16_000, dtype=np.float64) / 16_000
        values = (np.sin(2 * np.pi * 660 * samples) * 7000).astype("<i2")
        stream.writeframes(values.tobytes())
    return output.getvalue()


def _zip_entry(name, data):
    info = zipfile.ZipInfo(name, date_time=_FIXED_ZIP_TIME)
    info.compress_type = zipfile.ZIP_STORED; info.create_system = 0; info.external_attr = 0
    return info, data


def _ensure_output_directory(output_dir):
    target = Path(output_dir).expanduser().resolve()
    if not str(output_dir).strip():
        raise ValueError("An explicit output directory is required.")
    target.mkdir(parents=True, exist_ok=True)
    if any(target.iterdir()):
        raise FileExistsError("Output directory must be empty; the generator never overwrites files.")
    return target


def generate_multimedia_scenario(output_dir):
    """Write one deterministic synthetic WhatsApp ZIP and a SHA-256 sidecar manifest."""
    target = _ensure_output_directory(output_dir)
    media = {
        "gps_photo.jpg": _gps_exif_jpeg(),
        "xmp_iptc_photo.jpg": _xmp_iptc_jpeg(),
        "photo.png": _png((45, 115, 75)),
        "group_photo.png": _png((70, 130, 85)),
        "photo.webp": _webp((80, 90, 160)),
        "duplicate_a.jpg": _jpeg((120, 60, 70), label="DUPLICATE PHOTO"),
        "mislabeled_jpeg.png": _jpeg((130, 75, 40), label="JPEG DECLARED AS PNG"),
        "video_h264.mp4": _video_mp4_h264(),
        "voice_opus.ogg": _audio_bytes("libopus", "ogg", 960),
        "voice.wav": _wav(),
        "voice_aac.m4a": _audio_bytes("aac", "ipod", 1024),
        "voice_mp3.mp3": _audio_bytes("libmp3lame", "mp3", 1152),
        "damaged_audio.ogg": b"OggS\x00SYNTHETIC-DAMAGED-OGG-FIXTURE",
    }
    media["duplicate_b.jpg"] = media["duplicate_a.jpg"]
    individual = (
        "25/11/2026, 10:00 - Ana (sintética): gps_photo.jpg (archivo adjunto)\n"
        "25/11/2026, 10:01 - Ana (sintética): xmp_iptc_photo.jpg (archivo adjunto)\n"
        "25/11/2026, 10:02 - Ana (sintética): photo.png (archivo adjunto)\n"
        "25/11/2026, 10:03 - Ana (sintética): photo.webp (archivo adjunto)\n"
        "25/11/2026, 10:04 - Ana (sintética): duplicate_a.jpg (archivo adjunto)\n"
        "25/11/2026, 10:05 - Ana (sintética): duplicate_b.jpg (archivo adjunto)\n"
        "25/11/2026, 10:06 - Ana (sintética): mislabeled_jpeg.png (archivo adjunto)\n"
        "25/11/2026, 10:07 - Ana (sintética): video_h264.mp4 (archivo adjunto)\n"
        "25/11/2026, 10:08 - Ana (sintética): voice_opus.ogg (archivo adjunto)\n"
        "25/11/2026, 10:09 - Ana (sintética): voice.wav (archivo adjunto)\n"
        "25/11/2026, 10:10 - Ana (sintética): voice_aac.m4a (archivo adjunto)\n"
        "25/11/2026, 10:11 - Ana (sintética): voice_mp3.mp3 (archivo adjunto)\n"
        "25/11/2026, 10:12 - Ana (sintética): damaged_audio.ogg (archivo adjunto)\n"
        "25/11/2026, 10:13 - Ana (sintética): absent_photo.jpg (archivo adjunto)\n"
        "25/11/2026, 10:14 - Ana (sintética): <Media omitted>\n"
    ).encode("utf-8")
    group = (
        "25/11/2026, 11:00 - Ana (sintética): group_photo.png (archivo adjunto)\n"
        "25/11/2026, 11:01 - Bruno (sintético): Conversación grupal de demostración\n"
        "25/11/2026, 11:02 - Carla (sintética): Segundo mensaje del grupo\n"
        "25/11/2026, 11:03 - Bruno (sintético): video_h264.mp4 (archivo adjunto)\n"
    ).encode("utf-8")
    chats = {"chat_individual.txt": individual, "chat_grupal.txt": group}
    entries = [*sorted(chats.items()), *sorted(media.items())]
    zip_path = target / "elowen_whatsapp_multimedia_synthetic.zip"
    with zipfile.ZipFile(zip_path, "w", allowZip64=False) as archive:
        for name, data in entries:
            if len(data) > MAX_MEDIA_BYTES and name not in chats:
                raise ValueError(f"Synthetic multimedia fixture exceeds the application's per-file limit: {name}")
            info, payload = _zip_entry(name, data)
            archive.writestr(info, payload)
    zip_bytes = zip_path.read_bytes()
    manifest = {
        "synthetic_only": True,
        "notice": "All people, messages, timestamps, metadata, GPS coordinates, media and codecs in this archive are synthetic test fixtures.",
        "generator": "elowen.utils.synthetic_multimedia.generate_multimedia_scenario",
        "generator_version": "1.0.0",
        "python_library_versions": {"PyAV": av.__version__, "Pillow": Image.__version__, "NumPy": np.__version__},
        "archive": {"filename": zip_path.name, "size_bytes": len(zip_bytes), "sha256": _sha(zip_bytes)},
        "conversations": {"chat_individual.txt": "one observed sender; should be classified as individual/unknown", 
            "chat_grupal.txt": "three observed sender labels; AUTO classification is limited sender-count inference"},
        "fixture_descriptions": {"gps_photo.jpg": "JPEG with synthetic EXIF make/model/date and synthetic GPS 37.80342778, -122.41114444",
            "xmp_iptc_photo.jpg": "JPEG with synthetic XMP and IPTC object name",
            "video_h264.mp4": "36-frame, silent H.264 MP4 generated with PyAV/libx264",
            "voice_opus.ogg": "Synthetic Opus in OGG", "voice.wav": "Synthetic PCM WAV",
            "voice_aac.m4a": "Synthetic AAC in M4A", "voice_mp3.mp3": "Synthetic MP3",
            "mislabeled_jpeg.png": "JPEG bytes with .png extension",
            "duplicate_a.jpg and duplicate_b.jpg": "Two names with byte-identical image payloads"},
        "fixtures": {name: {"size_bytes": len(data), "sha256": _sha(data)} for name, data in sorted(media.items())},
        "expected_checks": ["EXIF/GPS/XMP/IPTC are synthetic, unauthenticated metadata",
            "duplicate_a.jpg and duplicate_b.jpg have equal SHA-256",
            "mislabeled_jpeg.png contains JPEG bytes under a PNG extension",
            "damaged_audio.ogg is intentionally unreadable", "absent_photo.jpg is referenced but absent",
            "the export contains an omitted-media marker", "no external process is required"],
    }
    (target / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"output_directory": target, **manifest}
