"""Reproducible, synthetic WhatsApp exports for Block E validation."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import zipfile

import av
import numpy as np
from PIL import Image


def _jpeg(seed: int) -> bytes:
    random = np.random.default_rng(seed)
    pixels = random.integers(0, 256, (360, 480, 3), dtype=np.uint8)
    image = Image.fromarray(pixels, "RGB")
    exif = Image.Exif()
    exif[271] = "Elowen Synthetic Generator"
    exif[272] = "SYNTHETIC CAMERA"
    exif[36867] = "2026:11:25 08:00:00"
    output = io.BytesIO()
    image.save(output, "JPEG", quality=88, exif=exif)
    return output.getvalue()


def _opus() -> bytes:
    output = io.BytesIO()
    with av.open(output, "w", format="ogg") as container:
        stream = container.add_stream("libopus", rate=48_000)
        stream.layout = "mono"
        samples = (0.15 * np.sin(2 * np.pi * 440 * np.arange(96_000) / 48_000)).astype(np.float32)
        for offset in range(0, len(samples), 960):
            frame = av.AudioFrame.from_ndarray(samples[offset:offset + 960][None, :], format="fltp", layout="mono")
            frame.sample_rate = 48_000
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    return output.getvalue()


def _video(seed: int, duration_seconds: int) -> bytes:
    """Create a small H.264/AAC fixture with synthetic moving imagery and tone."""
    output = io.BytesIO()
    with av.open(output, "w", format="mp4") as container:
        stream = container.add_stream("libx264", rate=6)
        stream.width = 320
        stream.height = 180
        stream.pix_fmt = "yuv420p"
        stream.bit_rate = 180_000
        stream.options = {"preset": "ultrafast", "crf": "30", "threads": "1", "tune": "zerolatency", "bf": "0"}
        audio = container.add_stream("aac", rate=48_000)
        audio.layout = "mono"
        frame_count = duration_seconds * 6
        sample_count = duration_seconds * 48_000
        frame_index = 0
        for offset in range(0, sample_count, 1024):
            audio_time = offset / 48_000
            while frame_index < frame_count and frame_index / 6 <= audio_time:
                index = frame_index
                pixels = np.zeros((180, 320, 3), dtype=np.uint8)
                pixels[:, :, 0] = (index * 3 + seed) % 96
                pixels[:, :, 1] = 60
                x = (index * 5 + seed) % 280
                pixels[55:125, x:x + 40] = (40, 155, 85)
                frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
                frame.pts = index
                for packet in stream.encode(frame):
                    container.mux(packet)
                frame_index += 1
            count = min(1024, sample_count - offset)
            positions = np.arange(offset, offset + count, dtype=np.float32)
            samples = (0.12 * np.sin(2 * np.pi * 523.25 * positions / 48_000)).astype(np.float32)
            audio_frame = av.AudioFrame.from_ndarray(samples[None, :], format="fltp", layout="mono")
            audio_frame.sample_rate = 48_000
            audio_frame.pts = offset
            for packet in audio.encode(audio_frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
        for packet in audio.encode(None):
            container.mux(packet)
    return output.getvalue()


def _zip(path: Path, members: dict[str, bytes]) -> dict:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name, payload in sorted(members.items()):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, payload)
    return {"file": path.name, "size_bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "members": sorted(members)}


def _individual_transcript() -> str:
    return (
        "25/11/2026, 08:00 - Ana \U0001f338: Inicio de conversación sintética\n"
        "25/11/2026, 08:01 - Jordan: Shared memory from our trip\n"
        "25/11/2026, 08:02 - Ana \U0001f338: family\u200e photo 01.jpg (file attached)\n"
        "25/11/2026, 08:03 - Jordan: <Multimedia omitido>\n"
        "25/11/2026, 08:04 - Ana \U0001f338: note.opus\n"
        "25/11/2026, 08:05 - Jordan: video one.mp4\n"
        "25/11/2026, 08:06 - Ana \U0001f338: second clip.mp4\n"
        "25/11/2026, 08:07 - Jordan: family photo 01.jpg referenced again; no personal data is present\n"
        "25/11/2026, 08:08 - Ana \U0001f338: \U0001f642 Unicode and accents: acción, ñandú; \u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0635\u0637\u0646\u0627\u0639\u064a\u0629\n"
        "25/11/2026, 08:09 - Jordan: A multiline message begins\nsecond synthetic line\n"
        "25/11/2026, 08:10 - Ana \U0001f338: End of synthetic conversation\n"
    )


def generate_e_validation_scenarios(output_directory: str | Path) -> dict:
    """Create A/B/C synthetic ZIPs in a new, empty, explicitly chosen directory."""
    target = Path(output_directory).expanduser().resolve()
    forbidden = {"workspace", "datasets", ".pytest-tmp", ".pytest-local-check"}
    if any(part.casefold() in forbidden for part in target.parts):
        raise ValueError("Choose a destination outside workspace, datasets and test-temp directories.")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError("Output directory must be empty; the generator never overwrites files.")
    target.mkdir(parents=True, exist_ok=True)

    image = _jpeg(104)
    voice = _opus()
    video_one = _video(201, 4)
    video_two = _video(202, 39)
    individual = _individual_transcript()

    scenario_a = _zip(target / "scenario_a_individual.zip", {
        "chat_individual.txt": individual.encode("utf-8"),
        "Media/family photo 01.jpg": image,
        "Media/note.opus": voice,
        "Media/video one.mp4": video_one,
        "Media/second clip.mp4": video_two,
    })

    group = (
        "25/11/2026, 09:00 - Group created\n"
        "25/11/2026, 09:01 - Ana: shared.jpg\n"
        "25/11/2026, 09:02 - Beto: shared.jpg\n"
        "25/11/2026, 09:03 - Cora: First group line\ncontinuation with emoji 🌳\n"
        "25/11/2026, 09:04 - Beto: Team video.mp4\n"
        "25/11/2026, 09:05 - Cora: shared.jpg\n"
    )
    scenario_b = _zip(target / "scenario_b_group.zip", {
        "group_chat.txt": group.encode("utf-8"),
        "Media/one/shared.jpg": image,
        "Media/two/shared.jpg": image,
        "Media/Team video.mp4": video_one,
    })

    damaged = (
        "25/11/2026, 10:00 - Ana: missing-file.jpg\n"
        "25/11/2026, 10:01 - Beto: damaged.opus\n"
        "25/11/2026, 10:02 - Ana: incompatible.mp4\n"
        "25/11/2026, 10:03 - Beto: mislabeled.jpg\n"
        "25/11/2026, 10:04 - Ana: <Media omitted>\n"
        "25/11/2026, 10:05 - Beto: duplicate-copy.jpg\n"
    )
    scenario_c = _zip(target / "scenario_c_problematic.zip", {
        "chat_problematic.txt": damaged.encode("utf-8"),
        "Media/damaged.opus": b"OggS\x00synthetic damaged audio",
        "Media/incompatible.mp4": b"not an MP4 container",
        "Media/mislabeled.jpg": b"not a JPEG image",
        "Media/duplicate-copy.jpg": image,
        "Media/duplicate-copy.png": image,
    })
    manifest = {"scenario_set": "ELOWEN_BLOCK_E_SYNTHETIC_V1", "synthetic_only": True,
        "scope": "Synthetic demonstration; not a real WhatsApp export.",
        "scenarios": [scenario_a, scenario_b, scenario_c]}
    payload = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"
    (target / "manifest.json").write_bytes(payload)
    manifest["manifest_sha256"] = hashlib.sha256(payload).hexdigest()
    return {"output_directory": str(target), **manifest}
