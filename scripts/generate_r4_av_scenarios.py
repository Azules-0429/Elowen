"""Create isolated synthetic H.264/AAC WhatsApp ZIPs for R4 GUI acceptance."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import zipfile


def _validate_target(output_dir: str | Path) -> Path:
    target = Path(output_dir).expanduser().resolve()
    project_root = Path(__file__).resolve().parents[1]
    for protected_name in (".pytest-tmp", "workspace", "datasets"):
        protected = (project_root / protected_name).resolve()
        try:
            target.relative_to(protected)
        except ValueError:
            continue
        raise ValueError("Choose an output folder outside .pytest-tmp, workspace and datasets.")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise FileExistsError("Output directory must be empty; existing content is never overwritten.")
    target.mkdir(parents=True, exist_ok=True)
    return target


def _encode_av_clip(duration_seconds: int, *, av, np) -> bytes:
    from fractions import Fraction
    import io

    frame_rate = 12
    sample_rate = 48_000
    frame_size = 1024
    width, height = 320, 180
    frame_count = duration_seconds * frame_rate
    samples_total = duration_seconds * sample_rate
    output = io.BytesIO()

    with av.open(output, mode="w", format="mp4") as container:
        container.metadata["creation_time"] = "2026-12-01T00:00:00Z"
        video = container.add_stream("libx264", rate=frame_rate)
        video.width = width
        video.height = height
        video.pix_fmt = "yuv420p"
        video.options = {"preset": "ultrafast", "crf": "30", "threads": "1"}
        audio = container.add_stream("aac", rate=sample_rate)
        audio.layout = "mono"
        audio.format = "fltp"

        audio_sample_start = 0
        for frame_index in range(frame_count):
            midpoint = frame_index >= frame_count // 2
            pixels = np.zeros((height, width, 3), dtype=np.uint8)
            pixels[:, :] = (24, 43, 34)
            cue_color = (50, 200, 105) if midpoint else (230, 175, 45)
            center_x = width // 2
            pixels[40:140, center_x - 24:center_x + 24] = cue_color
            marker_x = (frame_index * 5) % (width - 20)
            pixels[150:166, marker_x:marker_x + 20] = (225, 235, 220)
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            frame.pts = frame_index
            frame.time_base = Fraction(1, frame_rate)
            for packet in video.encode(frame):
                container.mux(packet)

            frame_end_samples = min(
                samples_total,
                ((frame_index + 1) * sample_rate + frame_rate - 1) // frame_rate,
            )
            while audio_sample_start < frame_end_samples:
                valid_samples = min(frame_size, samples_total - audio_sample_start)
                sample_positions = audio_sample_start + np.arange(frame_size, dtype=np.int64)
                frequencies = np.where(sample_positions < samples_total // 2, 440.0, 880.0)
                signal = 0.16 * np.sin(2.0 * np.pi * frequencies * sample_positions / sample_rate)
                signal[valid_samples:] = 0.0
                samples = signal.astype(np.float32, copy=False).reshape(1, frame_size)
                audio_frame = av.AudioFrame.from_ndarray(samples, format="fltp", layout="mono")
                audio_frame.sample_rate = sample_rate
                audio_frame.pts = audio_sample_start
                audio_frame.time_base = Fraction(1, sample_rate)
                for packet in audio.encode(audio_frame):
                    container.mux(packet)
                audio_sample_start += frame_size

        for packet in video.encode(None):
            container.mux(packet)
        for packet in audio.encode(None):
            container.mux(packet)

    return output.getvalue()


def generate_r4_av_scenarios(output_dir: str | Path) -> dict:
    """Write synthetic 4 s and 39 s H.264/AAC clips and a WhatsApp TXT ZIP."""
    import av
    import numpy as np

    target = _validate_target(output_dir)
    clips = {
        "synthetic_av_4s.mp4": _encode_av_clip(4, av=av, np=np),
        "synthetic_av_39s.mp4": _encode_av_clip(39, av=av, np=np),
    }
    chat = (
        "01/12/2026, 09:00 - Ana sintética: synthetic_av_4s.mp4 (archivo adjunto)\n"
        "01/12/2026, 09:01 - Ana sintética: synthetic_av_39s.mp4 (archivo adjunto)\n"
    ).encode("utf-8")
    zip_path = target / "elowen_r4_synthetic_av.zip"
    with zip_path.open("xb") as stream:
        with zipfile.ZipFile(stream, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("chat_r4_synthetic.txt", chat)
            for name, payload in clips.items():
                archive.writestr(name, payload)

    manifest = {
        "synthetic_only": True,
        "generator": "scripts/generate_r4_av_scenarios.py",
        "container": "MP4/ISO-BMFF",
        "video_codec": "H.264/libx264",
        "audio_codec": "AAC",
        "nominal_frame_rate_hz": 12,
        "sample_rate_hz": 48000,
        "synthetic_sync_cue": (
            "At the midpoint the center marker changes color while the generated tone changes from 440 Hz to 880 Hz."
        ),
        "clips": {
            name: {
                "duration_seconds_nominal": seconds,
                "size_bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
            for (name, payload), seconds in zip(clips.items(), (4, 39), strict=True)
        },
        "archive": {
            "filename": zip_path.name,
            "size_bytes": zip_path.stat().st_size,
            "sha256": hashlib.sha256(zip_path.read_bytes()).hexdigest(),
        },
    }
    (target / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {"output_directory": str(target), **manifest}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output_dir",
        help="new or empty output folder, for example a folder under the user's Documents directory",
    )
    args = parser.parse_args()
    try:
        result = generate_r4_av_scenarios(args.output_dir)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
