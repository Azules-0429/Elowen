"""In-process image and audiovisual inspection with strict byte/time-shape limits."""

from __future__ import annotations

import hashlib
import importlib.metadata
import io
import math

import av
import exifread
import numpy as np
from defusedxml import ElementTree as SafeElementTree
from PIL import ExifTags, Image, IptcImagePlugin


PIPELINE_VERSION = "1.0.0"
MAX_MEDIA_BYTES = 25 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
MAX_OUTPUT_PNG = 2 * 1024 * 1024
MAX_AUDIO_SECONDS = 60
ANALYSIS_RATE = 16_000
MAX_AUDIO_SAMPLES = MAX_AUDIO_SECONDS * ANALYSIS_RATE
MAX_AUDIO_PCM_BYTES = MAX_AUDIO_SAMPLES * 2
MAX_FRAME_COUNT = 3
MAX_FRAME_PIXELS = 20_000_000
MAX_FRAMES_SCANNED_PER_SAMPLE = 500
MAX_PLAYBACK_VIDEO_SECONDS = 120
MAX_PLAYBACK_VIDEO_FRAMES = 1800
MAX_PLAYBACK_VIDEO_BYTES = 64 * 1024 * 1024
_IMAGE_EXIF_TAGS = (
    "Image Make", "Image Model", "Image Software", "Image Orientation", "Image DateTime",
    "EXIF DateTimeOriginal", "EXIF CreateDate", "EXIF ExposureTime", "EXIF FNumber",
    "EXIF ISOSpeedRatings", "EXIF FocalLength", "EXIF LensModel", "GPS GPSLatitude",
    "GPS GPSLatitudeRef", "GPS GPSLongitude", "GPS GPSLongitudeRef", "GPS GPSAltitude",
    "GPS GPSDate", "GPS GPSTimeStamp",
)
_IPTC_TAGS = {(2, 5): "object_name", (2, 25): "keywords", (2, 80): "byline",
              (2, 90): "city", (2, 95): "state", (2, 101): "country_code",
              (2, 105): "headline", (2, 120): "caption"}


def library_versions() -> dict:
    """Return Python package and bundled FFmpeg library versions, not executable versions."""
    versions = {"PyAV": _version("av"), "Pillow": _version("pillow"),
                "ExifRead": _version("ExifRead"), "defusedxml": _version("defusedxml")}
    versions["FFmpeg libraries via PyAV"] = {
        name: ".".join(str(part) for part in version)
        for name, version in sorted(av.library_versions.items())}
    return versions


def analyze_image_payload(data: bytes, *, max_pixels: int = MAX_IMAGE_PIXELS) -> dict:
    if len(data) > MAX_MEDIA_BYTES:
        return _limit("Image exceeds the configured 25 MiB analysis limit.")
    warnings = []
    metadata = {"pipeline_version": PIPELINE_VERSION, "decoder": "Pillow",
                "tools": {"Pillow": _version("pillow"), "ExifRead": _version("ExifRead"),
                    "defusedxml": _version("defusedxml"), "NumPy": _version("numpy"),
                    "Matplotlib": _version("matplotlib")}}
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.width <= 0 or image.height <= 0 or image.width * image.height > max_pixels:
                return _limit("Image exceeds the configured pixel limit.")
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            metadata.update({"format": image.format, "width": image.width, "height": image.height,
                "mode": image.mode, "color_depth_bits_per_pixel": _image_bit_depth(image.mode),
                "orientation": _pillow_value(image.getexif().get(274)),
                "exif_capture_date": _pillow_value(image.getexif().get(36867) or image.getexif().get(306)),
                "device_make": _pillow_value(image.getexif().get(271)),
                "device_model": _pillow_value(image.getexif().get(272)),
                "gps_coordinates": _gps_coordinates(image.getexif())})
            tags = (exifread.process_file(io.BytesIO(data), details=False,
                extract_thumbnail=False, strict=True) if image.format == "JPEG" else {})
            exif = {name: _bounded_text(tags[name]) for name in _IMAGE_EXIF_TAGS if name in tags}
            metadata["exifread_tags"] = exif
            # Avoid Pillow's XML parser path: only parse the bounded JPEG APP1 XMP
            # packet with defusedxml until equivalent safe parsers are implemented.
            xmp = _jpeg_xmp(data)
            metadata["xmp"] = _bounded_mapping(xmp)
            metadata["xmp_status"] = "READ" if xmp else "NOT_PRESENT_OR_UNSUPPORTED"
            iptc = IptcImagePlugin.getiptcinfo(image)
            selected_iptc = {}
            for key, label in _IPTC_TAGS.items():
                value = iptc.get(key) if iptc else None
                if value is not None:
                    items = value if isinstance(value, list) else [value]
                    selected_iptc[label] = [_bounded_text(item.decode("utf-8", "replace") if isinstance(item, bytes) else item)
                                            for item in items[:16]]
            metadata["iptc"] = selected_iptc
            metadata["iptc_status"] = "READ" if selected_iptc else "NOT_PRESENT_OR_UNSUPPORTED"
            rgb = image.convert("RGB")
            rgb.thumbnail((640, 640), Image.Resampling.LANCZOS)
            histogram = rgb.histogram()
            channels = [histogram[offset:offset + 256] for offset in (0, 256, 512)]
            metadata["histogram_rgb_256"] = channels
            metadata["histogram_luminance_256"] = image.convert("L").histogram()
            metadata["perceptual_hash_method"] = "average-hash 8x8; grayscale; Pillow LANCZOS; threshold is arithmetic mean"
            metadata["perceptual_hash_ahash_8x8"] = _average_hash_8x8(image)
            metadata["preview_available"] = True
            if any(metadata.get(key) for key in ("orientation", "exif_capture_date", "device_make",
                    "device_model", "gps_coordinates", "exifread_tags", "xmp", "iptc")):
                warnings.append("Image metadata is declared by the source; it is not authenticated proof of date, location, device or authorship.")
            artifact = _image_histogram_artifact(channels)
            return {"status": "READABLE", "metadata": metadata, "tools": metadata["tools"],
                    "warnings": warnings, "derived_artifacts": [artifact]}
    except Exception as error:
        # Parser exception strings can contain evidence data; only the exception class is exposed.
        return {"status": "UNREADABLE", "metadata": metadata, "tools": metadata["tools"],
                "warnings": [f"Image metadata or pixel decoding failed safely ({type(error).__name__})."],
                "derived_artifacts": []}


def analyze_av_payload(data: bytes, detected_format: str) -> dict:
    if len(data) > MAX_MEDIA_BYTES:
        return _limit("Media exceeds the configured 25 MiB analysis limit.")
    metadata = {"pipeline_version": PIPELINE_VERSION, "decoder": "PyAV",
                "tools": {"PyAV": _version("av"),
                    "FFmpeg libraries via PyAV": {name: ".".join(map(str, version))
                        for name, version in sorted(av.library_versions.items())}}}
    warnings: list[str] = []
    derived: list[dict] = []
    try:
        with av.open(io.BytesIO(data), mode="r", buffer_size=64 * 1024) as container:
            if len(container.streams) > 16:
                return _limit("Media stream count exceeds the configured limit.")
            duration = _container_duration(container)
            metadata.update({"container": _bounded_text(container.format.name),
                "duration_seconds": duration, "container_tags": _safe_tags(container.metadata),
                "stream_count": len(container.streams),
                "bit_rate_bps": int(container.bit_rate) if container.bit_rate and container.bit_rate > 0 else None})
            streams = [_stream_metadata(stream) for stream in container.streams]
            metadata["streams"] = streams
            video = next((stream for stream in container.streams.video), None)
            audio = next((stream for stream in container.streams.audio), None)
            if video is not None:
                video_info = next(item for item in streams if item["index"] == video.index)
                metadata["video"] = video_info
                frames, frame_warnings = extract_video_frames(data, video.index, duration)
                derived.extend(frames); warnings.extend(frame_warnings)
            if audio is not None:
                audio_info = next(item for item in streams if item["index"] == audio.index)
                metadata["audio"] = audio_info
                metadata.update({"sample_rate_hz": audio_info.get("sample_rate_hz"),
                    "channels": audio_info.get("channels"), "codec": audio_info.get("codec")})
                pcm, signal_metadata, audio_warnings = decode_audio_signal(data, audio.index)
                metadata["audio_analysis"] = signal_metadata
                metadata["tools"].update({"NumPy": _version("numpy"), "Matplotlib": _version("matplotlib")})
                warnings.extend(audio_warnings)
                if pcm:
                    derived.extend(audio_visualizations(pcm, ANALYSIS_RATE))
            if video is None and audio is None:
                return {"status": "SIGNATURE_ONLY", "metadata": metadata,
                    "tools": metadata["tools"], "warnings": ["PyAV found no supported audio or video stream."],
                    "derived_artifacts": []}
            if duration is None:
                warnings.append("Container duration is unavailable; no absolute duration was inferred.")
            return {"status": "READABLE", "metadata": metadata, "tools": metadata["tools"],
                    "warnings": warnings, "derived_artifacts": derived}
    except Exception as error:
        return {"status": "UNREADABLE", "metadata": metadata, "tools": metadata["tools"],
            "warnings": [f"PyAV could not inspect the in-memory media payload ({type(error).__name__})."],
            "derived_artifacts": []}


def extract_video_frames(data: bytes, stream_index: int, duration: float | None) -> tuple[list[dict], list[str]]:
    targets = _sample_points(duration)
    output, warnings = [], []
    for sequence, target in enumerate(targets[:MAX_FRAME_COUNT]):
        try:
            with av.open(io.BytesIO(data), mode="r", buffer_size=64 * 1024) as container:
                stream = next((item for item in container.streams.video if item.index == stream_index), None)
                if stream is None:
                    continue
                time_base = float(stream.time_base) if stream.time_base else None
                if time_base and target > 0:
                    container.seek(max(0, int(target / time_base)), stream=stream, backward=True)
                chosen = None
                scanned = 0
                for frame in container.decode(stream):
                    scanned += 1
                    if frame.width <= 0 or frame.height <= 0 or frame.width * frame.height > MAX_FRAME_PIXELS:
                        warnings.append("A video frame exceeded the configured dimension limit and was omitted.")
                        break
                    current_time = frame.time
                    if current_time is None or current_time >= target - 0.08:
                        chosen = frame
                        break
                    if scanned >= MAX_FRAMES_SCANNED_PER_SAMPLE:
                        break
                if chosen is None:
                    continue
                image = chosen.to_image()
                image.thumbnail((640, 640), Image.Resampling.LANCZOS)
                buffer = io.BytesIO()
                image.save(buffer, format="PNG", optimize=True)
                payload = buffer.getvalue()
                artifact = _png_artifact("VIDEO_FRAME", sequence, chosen.time, payload,
                    {"width": chosen.width, "height": chosen.height,
                     "timestamp_basis": "PyAV frame PTS/time_base; sample near target",
                     "pts": int(chosen.pts) if chosen.pts is not None else None,
                     "time_base": _bounded_text(chosen.time_base or stream.time_base)})
                if artifact:
                    output.append(artifact)
                else:
                    warnings.append("A decoded frame exceeded the PNG output limit and was omitted.")
        except Exception:
            warnings.append("PyAV could not extract one bounded frame sample from this video stream.")
    return output, warnings


def decode_audio_signal(data: bytes, stream_index: int = 0) -> tuple[bytes, dict, list[str]]:
    pcm = bytearray()
    warnings = []
    source_sample_rate = None
    source_channels = None
    truncated = False
    try:
        with av.open(io.BytesIO(data), mode="r", buffer_size=64 * 1024) as container:
            stream = next((item for item in container.streams.audio if item.index == stream_index), None)
            if stream is None:
                return b"", {}, ["No decodable audio stream was found."]
            source_sample_rate = stream.codec_context.sample_rate
            source_channels = len(stream.codec_context.layout.channels) if stream.codec_context.layout else None
            resampler = av.AudioResampler(format="s16", layout="mono", rate=ANALYSIS_RATE)
            for frame in container.decode(stream):
                for converted in resampler.resample(frame):
                    values = converted.to_ndarray().reshape(-1)
                    remaining = MAX_AUDIO_PCM_BYTES - len(pcm)
                    if remaining <= 0:
                        truncated = True; break
                    pcm.extend(values[:remaining // 2].astype("<i2", copy=False).tobytes())
                if truncated:
                    break
            if not truncated:
                for converted in resampler.resample(None):
                    remaining = MAX_AUDIO_PCM_BYTES - len(pcm)
                    if remaining <= 0:
                        truncated = True; break
                    pcm.extend(converted.to_ndarray().reshape(-1)[:remaining // 2].astype("<i2", copy=False).tobytes())
    except Exception as error:
        return b"", {}, [f"Audio decoding failed safely ({type(error).__name__})."]
    if truncated:
        warnings.append("Audio signal analysis was capped at 60 seconds.")
    if not pcm:
        return b"", {}, warnings + ["The selected audio stream produced no bounded PCM samples."]
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768.0
    duration = len(samples) / ANALYSIS_RATE
    peak = float(np.max(np.abs(samples)))
    rms = float(np.sqrt(np.mean(np.square(samples))))
    dbfs_floor = 20 * math.log10(1 / 32768)
    silence_threshold = 10 ** (-50 / 20)
    silence_segments = _silence_segments(samples, ANALYSIS_RATE, silence_threshold, 0.5)
    metrics = {"source_sample_rate_hz": source_sample_rate, "source_channels": source_channels,
        "analysis_sample_rate_hz": ANALYSIS_RATE, "analysis_channels": 1,
        "sample_count": int(len(samples)), "analyzed_duration_seconds": round(duration, 6),
        "truncated": truncated,
        "peak_absolute_amplitude": round(peak, 8),
        "rms_amplitude": round(rms, 8),
        "peak_level_dbfs": round(max(dbfs_floor, 20 * math.log10(max(peak, 1e-12))), 4),
        "rms_level_dbfs": round(max(dbfs_floor, 20 * math.log10(max(rms, 1e-12))), 4),
        "clipped_sample_fraction": round(float(np.mean(np.abs(samples) >= 0.999)), 8),
        "dbfs_reference": "0 dBFS is digital full scale (normalized sample amplitude 1.0); floor is one s16 LSB.",
        "low_amplitude_threshold_dbfs": -50,
        "low_amplitude_minimum_duration_seconds": 0.5,
        "low_amplitude_segments": silence_segments,
        "low_amplitude_segments_truncated": len(silence_segments) >= 64,
        "interpretation_limit": "Signal levels do not identify a speaker or establish authenticity, editing or intent."}
    return bytes(pcm), metrics, warnings


def _silence_segments(samples, sample_rate, threshold, minimum_duration):
    """Return at most 64 contiguous low-RMS windows; this is not speech detection."""
    window = max(1, int(sample_rate * 0.1))
    segments = []
    start = None
    for offset in range(0, len(samples), window):
        chunk = samples[offset:offset + window]
        is_low = bool(chunk.size and np.sqrt(np.mean(np.square(chunk))) <= threshold)
        if is_low and start is None:
            start = offset
        if start is not None and (not is_low or offset + window >= len(samples)):
            end = offset if not is_low else min(len(samples), offset + len(chunk))
            if (end - start) / sample_rate >= minimum_duration:
                segments.append({"start_seconds": round(start / sample_rate, 4),
                    "end_seconds": round(end / sample_rate, 4), "method": "100 ms window RMS <= -50 dBFS"})
                if len(segments) >= 64:
                    return segments
            start = None
    return segments


def decode_audio_for_playback(data: bytes, *, max_seconds: int = 120,
                              sample_rate: int = 48_000, channels: int = 2,
                              sample_format: str = "s16", max_output_bytes: int | None = None) -> dict:
    """Decode verified media in process to PCM for explicit QAudioSink playback."""
    if (len(data) > MAX_MEDIA_BYTES or not 1 <= max_seconds <= 120
            or sample_rate not in {8_000, 11_025, 16_000, 22_050, 24_000, 32_000, 44_100, 48_000, 96_000}
            or channels not in {1, 2} or sample_format not in {"s16", "flt"}):
        raise ValueError("Audio playback input exceeds configured limits.")
    pcm = bytearray()
    first_timestamp_seconds = None
    audio_timestamps_contiguous = True
    previous_audio_end = None
    try:
        with av.open(io.BytesIO(data), mode="r", buffer_size=64 * 1024) as container:
            stream = next(iter(container.streams.audio), None)
            if stream is None:
                raise ValueError("No audio stream exists in this attachment.")
            detected_codec = str(stream.codec_context.name or "")
            detected_container = str(container.format.name or "")
            layout = "stereo" if channels == 2 else "mono"
            resampler = av.AudioResampler(format=sample_format, layout=layout, rate=sample_rate)
            bytes_per_sample = 2 if sample_format == "s16" else 4
            duration_cap = max_seconds * sample_rate * channels * bytes_per_sample
            max_bytes = min(duration_cap, max_output_bytes) if max_output_bytes is not None else duration_cap
            if max_bytes < channels * bytes_per_sample:
                raise ValueError("No playback memory budget remains for the audio stream.")
            for frame in container.decode(stream):
                if frame.time is None or not frame.sample_rate:
                    audio_timestamps_contiguous = False
                else:
                    frame_start = float(frame.time)
                    if first_timestamp_seconds is None:
                        first_timestamp_seconds = frame_start
                    if previous_audio_end is not None and abs(frame_start - previous_audio_end) > max(
                            0.002, 2 / float(frame.sample_rate)):
                        audio_timestamps_contiguous = False
                    previous_audio_end = frame_start + frame.samples / float(frame.sample_rate)
                for converted in resampler.resample(frame):
                    dtype = "<i2" if sample_format == "s16" else "<f4"
                    part = converted.to_ndarray().astype(dtype, copy=False).tobytes()
                    pcm.extend(part[:max_bytes - len(pcm)])
                if len(pcm) >= max_bytes:
                    break
            if len(pcm) < max_bytes:
                for converted in resampler.resample(None):
                    dtype = "<i2" if sample_format == "s16" else "<f4"
                    part = converted.to_ndarray().astype(dtype, copy=False).tobytes()
                    pcm.extend(part[:max_bytes - len(pcm)])
                    if len(pcm) >= max_bytes:
                        break
    except ValueError:
        raise
    except Exception as error:
        raise ValueError(f"PyAV could not decode this audio safely ({type(error).__name__}).") from error
    if not pcm:
        raise ValueError("The selected audio stream produced no PCM samples.")
    return {"pcm": bytes(pcm), "sample_rate_hz": sample_rate, "channels": channels,
            "sample_format": sample_format, "duration_seconds": len(pcm) / (sample_rate * channels * bytes_per_sample),
            "truncated": len(pcm) >= max_bytes, "first_timestamp_seconds": first_timestamp_seconds,
            "timestamps_contiguous": audio_timestamps_contiguous,
            "codec": detected_codec, "container": detected_container}


def _align_audio_to_video_origin(audio: dict, offset_seconds: float, *, max_bytes: int) -> dict:
    """Prefix or trim PCM so sample zero corresponds to the first presented video frame."""
    pcm = audio["pcm"]
    sample_rate = audio["sample_rate_hz"]
    channels = audio["channels"]
    bytes_per_sample = 2 if audio["sample_format"] == "s16" else 4
    frame_bytes = channels * bytes_per_sample
    offset_samples = int(round(offset_seconds * sample_rate))
    if offset_samples > 0:
        silence_bytes = offset_samples * frame_bytes
        if silence_bytes >= max_bytes:
            pcm = b""
        else:
            pcm = (b"\0" * silence_bytes) + pcm[:max_bytes - silence_bytes]
    elif offset_samples < 0:
        pcm = pcm[min(len(pcm), -offset_samples * frame_bytes):]
        pcm = pcm[:max_bytes]
    else:
        pcm = pcm[:max_bytes]
    pcm = pcm[:len(pcm) - (len(pcm) % frame_bytes)]
    return {**audio, "pcm": pcm,
        "duration_seconds": len(pcm) / (sample_rate * channels * bytes_per_sample),
        "alignment_offset_seconds": round(offset_seconds, 6)}


def decode_video_for_playback(data: bytes, *, max_seconds: int = MAX_PLAYBACK_VIDEO_SECONDS,
                              max_frames: int = MAX_PLAYBACK_VIDEO_FRAMES,
                              max_total_bytes: int = MAX_PLAYBACK_VIDEO_BYTES,
                              audio_sample_rate: int = 48_000, audio_channels: int = 2,
                              audio_sample_format: str = "s16") -> dict:
    """Decode a bounded full-frame video sequence and optional PCM track for Qt playback."""
    if len(data) > MAX_MEDIA_BYTES or not 1 <= max_seconds <= MAX_PLAYBACK_VIDEO_SECONDS:
        raise ValueError("Video playback input exceeds configured limits.")
    if not 1 <= max_frames <= MAX_PLAYBACK_VIDEO_FRAMES or not 1 <= max_total_bytes <= MAX_PLAYBACK_VIDEO_BYTES:
        raise ValueError("Video playback output limits are invalid.")
    output, total_bytes, last_time = [], 0, -1.0
    first_video_timestamp = None
    video_timestamps_reliable = True
    truncated = False
    try:
        with av.open(io.BytesIO(data), mode="r", buffer_size=64 * 1024) as container:
            stream = next(iter(container.streams.video), None)
            if stream is None:
                raise ValueError("No video stream exists in this attachment.")
            rate = float(stream.average_rate) if stream.average_rate else 15.0
            interval = 1.0 / max(rate, 1.0)
            container_duration = None
            if container.duration is not None:
                candidate_duration = float(container.duration / av.time_base)
                if math.isfinite(candidate_duration) and 0 < candidate_duration <= 7 * 24 * 3600:
                    container_duration = candidate_duration
            playback_duration = min(container_duration, float(max_seconds)) if container_duration else None
            audio_stream = next(iter(container.streams.audio), None)
            video_codec = _bounded_text(stream.codec_context.name)
            audio_codec = _bounded_text(audio_stream.codec_context.name) if audio_stream else None
            video_time_base = _bounded_text(stream.time_base)
            video_byte_budget = max_total_bytes - (24 * 1024 * 1024 if audio_stream else 0)
            for index, frame in enumerate(container.decode(stream)):
                timestamp_is_real = frame.time is not None
                raw_timestamp = float(frame.time) if timestamp_is_real else index / max(rate, 1.0)
                if first_video_timestamp is None:
                    first_video_timestamp = raw_timestamp
                    video_timestamps_reliable = timestamp_is_real
                elif not timestamp_is_real:
                    video_timestamps_reliable = False
                timestamp = max(0.0, raw_timestamp - first_video_timestamp)
                if timestamp > max_seconds:
                    truncated = True; break
                if frame.width <= 0 or frame.height <= 0 or frame.width * frame.height > MAX_FRAME_PIXELS:
                    raise ValueError("Video frame exceeds the configured pixel limit.")
                image = frame.to_image()
                image.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
                encoded = io.BytesIO(); image.save(encoded, format="JPEG", quality=82, optimize=True)
                payload = encoded.getvalue()
                if len(output) >= max_frames or total_bytes + len(payload) > video_byte_budget:
                    truncated = True; break
                frame_time_base = frame.time_base or stream.time_base
                output.append({"timestamp_seconds": round(timestamp, 6),
                    "source_timestamp_seconds": round(raw_timestamp, 6),
                    "pts": int(frame.pts) if frame.pts is not None else None,
                    "time_base": _bounded_text(frame_time_base),
                    "timestamp_basis": "PTS*time_base" if timestamp_is_real else "estimated_frame_index/average_rate",
                    "jpeg": payload, "sha256": hashlib.sha256(payload).hexdigest(),
                    "width": image.width, "height": image.height})
                total_bytes += len(payload); last_time = timestamp
    except ValueError:
        raise
    except Exception as error:
        raise ValueError(f"PyAV could not decode this video safely ({type(error).__name__}).") from error
    if not output:
        raise ValueError("The selected video produced no bounded frames.")
    if playback_duration is None:
        playback_duration = min(float(max_seconds), output[-1]["timestamp_seconds"])
    if container_duration is None:
        truncated = True
    if truncated:
        # End playback at the last decoded frame rather than leaving a dead interval
        # when a safety limit truncates the source before its declared duration.
        decoded_end = min(float(max_seconds), last_time + interval)
        playback_duration = min(playback_duration, decoded_end) if playback_duration else decoded_end
    audio_playback = {"pcm": b"", "duration_seconds": 0.0, "sample_rate_hz": audio_sample_rate,
        "channels": audio_channels, "sample_format": audio_sample_format, "truncated": False}
    audio_warnings = []
    audio_synchronized = False
    audio_start_offset_seconds = None
    if audio_stream is not None:
        try:
            bytes_per_sample = 2 if audio_sample_format == "s16" else 4
            audio_duration_budget = int(playback_duration * audio_sample_rate * audio_channels * bytes_per_sample)
            audio_playback = decode_audio_for_playback(data, max_seconds=max_seconds,
                sample_rate=audio_sample_rate, channels=audio_channels,
                sample_format=audio_sample_format,
                max_output_bytes=min(max_total_bytes - total_bytes, audio_duration_budget))
            audio_timestamp = audio_playback.get("first_timestamp_seconds")
            if (video_timestamps_reliable and audio_timestamp is not None and first_video_timestamp is not None
                    and audio_playback.get("timestamps_contiguous")):
                audio_start_offset_seconds = float(audio_timestamp - first_video_timestamp)
                audio_playback = _align_audio_to_video_origin(audio_playback, audio_start_offset_seconds,
                    max_bytes=max_total_bytes - total_bytes)
                audio_synchronized = bool(audio_playback["pcm"])
                if not audio_synchronized:
                    audio_warnings.append("The aligned audio track did not fit within the playback memory budget.")
            else:
                audio_warnings.append("Audio/video timestamps could not be aligned reliably; synchronized playback is unavailable.")
        except ValueError as error:
            audio_warnings.append(str(error))
    return {"frames": output, "duration_seconds": container_duration or output[-1]["timestamp_seconds"],
            "playback_duration_seconds": playback_duration,
            "frame_count": len(output), "sample_interval_seconds": round(interval, 6),
            "truncated": truncated, "decoder": "PyAV", "video_codec": video_codec,
            "video_time_base": video_time_base, "average_frame_rate": round(rate, 6),
            "audio_stream_present": audio_stream is not None, "audio_codec": audio_codec,
            "audio_pcm": audio_playback["pcm"], "audio_duration_seconds": audio_playback["duration_seconds"],
            "audio_sample_rate_hz": audio_playback["sample_rate_hz"], "audio_channels": audio_playback["channels"],
            "audio_sample_format": audio_playback["sample_format"], "audio_truncated": audio_playback["truncated"],
            "audio_warnings": audio_warnings,
            "audio_playback_synchronized": audio_synchronized,
            "audio_start_offset_seconds": audio_start_offset_seconds,
            "total_output_bytes": total_bytes + len(audio_playback["pcm"]),
            "playback_method": "full_frame_decode_within_memory_caps"}


def audio_visualizations(pcm: bytes, sample_rate: int) -> list[dict]:
    if not pcm or len(pcm) > MAX_AUDIO_PCM_BYTES or len(pcm) % 2:
        return []
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768.0
    return [_waveform_artifact(samples, sample_rate), _spectrogram_artifact(samples, sample_rate)]


def _stream_metadata(stream) -> dict:
    context = stream.codec_context
    value = {"index": stream.index, "type": stream.type,
        "codec": _bounded_text(context.name), "codec_long_name": _bounded_text(context.codec.long_name),
        "time_base": _bounded_text(stream.time_base), "duration_seconds": _stream_duration(stream),
        "tags": _safe_tags(stream.metadata)}
    if stream.type == "video":
        value.update({"width": int(context.width or 0), "height": int(context.height or 0),
            "pixel_format": _bounded_text(context.pix_fmt), "frame_rate": _bounded_text(stream.average_rate)})
    elif stream.type == "audio":
        value.update({"sample_rate_hz": int(context.sample_rate or 0),
            "channels": len(context.layout.channels) if context.layout else 0,
            "channel_layout": _bounded_text(context.layout.name) if context.layout else None,
            "sample_format": _bounded_text(context.format.name) if context.format else None})
    return value


def _container_duration(container):
    if container.duration is not None:
        duration = float(container.duration / av.time_base)
        if math.isfinite(duration) and 0 <= duration <= 7 * 24 * 3600:
            return round(duration, 6)
    return None


def _stream_duration(stream):
    try:
        if stream.duration is not None and stream.time_base:
            duration = float(stream.duration * stream.time_base)
            return round(duration, 6) if math.isfinite(duration) and 0 <= duration <= 7 * 24 * 3600 else None
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _sample_points(duration):
    if duration is None or duration <= 0:
        return [0.0, 0.5, 1.0]
    return sorted({0.0, round(duration * 0.5, 3), round(duration * 0.9, 3)})[:MAX_FRAME_COUNT]


def _image_histogram_artifact(channels):
    from matplotlib.figure import Figure
    fig = Figure(figsize=(6.4, 2.4), dpi=100); axis = fig.subplots()
    for values, color, label in zip(channels, ("#bd4b43", "#438553", "#426fbb"), ("R", "G", "B")):
        axis.plot(range(256), values, color=color, linewidth=0.8, label=label)
    axis.set(xlim=(0, 255), xlabel="Pixel value", ylabel="Pixel count")
    axis.grid(alpha=.2); axis.legend(loc="upper right"); fig.tight_layout()
    payload = _figure_png(fig)
    return _artifact("IMAGE_HISTOGRAM", 0, None, payload, {"bins": 256, "channels": ["R", "G", "B"]})


def _waveform_artifact(samples, rate):
    from matplotlib.figure import Figure
    width = 640
    bins = min(width, max(1, len(samples)))
    edges = np.linspace(0, len(samples), bins + 1, dtype=np.int64)
    envelope = np.array([np.max(np.abs(samples[edges[i]:max(edges[i] + 1, edges[i + 1])]))
                         for i in range(bins)], dtype=np.float64)
    times = (edges[:-1] + np.maximum(0, edges[1:] - edges[:-1]) / 2) / rate
    fig = Figure(figsize=(6.4, 2.2), dpi=100); axis = fig.subplots()
    axis.fill_between(times, -envelope, envelope, color="#477b54", linewidth=0)
    axis.axhline(0, color="#37443a", linewidth=.5)
    axis.set(xlabel="Time (s)", ylabel="Relative amplitude", ylim=(-1.05, 1.05))
    fig.tight_layout()
    return _artifact("WAVEFORM", 0, None, _figure_png(fig), {"bins": bins, "sample_rate_hz": rate})


def _spectrogram_artifact(samples, rate):
    from matplotlib.figure import Figure
    size, hop = 1024, 512
    source = samples if len(samples) >= size else np.pad(samples, (0, size - len(samples)))
    frames = np.lib.stride_tricks.sliding_window_view(source, size)[::hop]
    spectrum = np.abs(np.fft.rfft(frames * np.hanning(size), axis=1)).T
    db = 20 * np.log10(np.maximum(spectrum, 1e-8))
    # Silent/near-silent audio can produce a constant spectrogram. Matplotlib
    # requires an ordered normalization range, so use a fixed display ceiling
    # while preserving the measured spectrum and source data unchanged.
    vmax = max(float(db.max()), -100.0)
    fig = Figure(figsize=(6.4, 2.8), dpi=100); axis = fig.subplots()
    axis.imshow(db, origin="lower", aspect="auto", extent=(0, len(samples) / rate, 0, rate / 2),
        cmap="magma", vmin=vmax - 80.0, vmax=vmax)
    axis.set(xlabel="Time (s)", ylabel="Frequency (Hz)"); fig.tight_layout()
    return _artifact("SPECTROGRAM", 0, None, _figure_png(fig), {"fft_window": size, "hop_samples": hop})


def _figure_png(fig):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    output = io.BytesIO()
    FigureCanvasAgg(fig).print_png(output, metadata={"Software": "Elowen"})
    payload = output.getvalue()
    if len(payload) > MAX_OUTPUT_PNG or not payload.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Derived visualization exceeds the configured output limit.")
    return payload


def _artifact(kind, sequence, timestamp, payload, metadata):
    if not payload or len(payload) > MAX_OUTPUT_PNG:
        return None
    return {"artifact_type": kind, "sequence": sequence,
        "timestamp_seconds": round(float(timestamp), 6) if timestamp is not None else None,
        "mime_type": "image/png", "payload": payload,
        "sha256": hashlib.sha256(payload).hexdigest(), "metadata": metadata}


def _png_artifact(kind, sequence, timestamp, payload, metadata):
    if len(payload) > MAX_OUTPUT_PNG or not payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    with Image.open(io.BytesIO(payload)) as image:
        if image.format != "PNG" or image.width > 640 or image.height > 640:
            return None
    return _artifact(kind, sequence, timestamp, payload, metadata)


def _gps_coordinates(exif):
    try:
        gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
        lat, lon = gps.get(2), gps.get(4)
        if not lat or not lon:
            return None
        latitude = _dms(lat) * (-1 if gps.get(1) == "S" else 1)
        longitude = _dms(lon) * (-1 if gps.get(3) == "W" else 1)
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            return None
        return {"latitude": round(latitude, 8), "longitude": round(longitude, 8),
                "basis": "EXIF_DECLARED_NOT_AUTHENTICATED"}
    except (KeyError, TypeError, ValueError, ZeroDivisionError, AttributeError):
        return None


def _image_bit_depth(mode):
    return {"1": 1, "L": 8, "P": 8, "LA": 16, "RGB": 24, "RGBA": 32,
            "I;16": 16, "I;16B": 16, "I;16L": 16, "I": 32, "F": 32}.get(mode)


def _average_hash_8x8(image):
    resized = image.convert("L").resize((8, 8), Image.Resampling.LANCZOS)
    values = np.asarray(resized, dtype=np.float64).reshape(-1)
    mean = float(np.mean(values))
    result = 0
    for value in values:
        result = (result << 1) | int(value >= mean)
    return f"{result:016x}"


def _jpeg_xmp(data: bytes) -> dict:
    """Parse the bounded standard JPEG XMP APP1 packet with defusedxml."""
    marker = b"http://ns.adobe.com/xap/1.0/\x00"
    offset = 2 if data.startswith(b"\xff\xd8") else 0
    while offset + 4 <= len(data) and offset < 2 * 1024 * 1024:
        if data[offset] != 0xFF:
            break
        marker_code = data[offset + 1]
        if marker_code in (0xDA, 0xD9):
            break
        length = int.from_bytes(data[offset + 2:offset + 4], "big")
        if length < 2 or offset + 2 + length > len(data):
            break
        segment = data[offset + 4:offset + 2 + length]
        if marker_code == 0xE1 and segment.startswith(marker):
            xml_bytes = segment[len(marker):]
            if len(xml_bytes) > 1_000_000:
                return {}
            try:
                root = SafeElementTree.fromstring(xml_bytes)
            except Exception:
                return {}
            output = {}
            for element in root.iter():
                if element.text and element.text.strip():
                    key = element.tag.rsplit("}", 1)[-1][:96]
                    output[key] = _bounded_text(element.text.strip())
                for key, value in element.attrib.items():
                    output[key.rsplit("}", 1)[-1][:96]] = _bounded_text(value)
                if len(output) >= 64:
                    break
            return output
        offset += 2 + length
    return {}


def _dms(values):
    return float(values[0]) + float(values[1]) / 60 + float(values[2]) / 3600


def _safe_tags(tags):
    if not tags:
        return {}
    return {str(key)[:64]: _bounded_text(value) for key, value in sorted(tags.items(), key=lambda item: str(item[0]))[:32]}


def _bounded_mapping(value, *, depth=0):
    if depth >= 4:
        return "[nested metadata limit]"
    if isinstance(value, dict):
        return {str(key)[:96]: _bounded_mapping(item, depth=depth + 1)
                for key, item in list(value.items())[:64]}
    if isinstance(value, (list, tuple)):
        return [_bounded_mapping(item, depth=depth + 1) for item in value[:64]]
    return _bounded_text(value)


def _bounded_text(value):
    if value is None:
        return None
    text = str(value)
    return text[:512]


def _pillow_value(value):
    return _bounded_text(value)


def _version(package):
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return "unavailable"


def _limit(warning):
    return {"status": "LIMIT_EXCEEDED", "metadata": {}, "tools": {},
            "warnings": [warning], "derived_artifacts": []}
