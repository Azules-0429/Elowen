import hashlib
import io
import wave

import av
import numpy as np
from PIL import Image

from elowen.analysis.media_pipeline import (_align_audio_to_video_origin, analyze_av_payload,
    analyze_image_payload, decode_audio_for_playback, decode_video_for_playback)
from elowen.analysis.multimedia_analyzer import analyze_media, detect_format


def _encode_audio(codec, container_format, samples_per_frame, *, silent=False, frames=3):
    output = io.BytesIO()
    with av.open(output, "w", format=container_format) as container:
        stream = container.add_stream(codec, rate=48_000)
        stream.layout = "mono"
        samples = np.zeros(samples_per_frame * frames, dtype=np.float32)
        if not silent:
            samples[::4] = 0.25
        for offset in range(0, len(samples), samples_per_frame):
            frame = av.AudioFrame.from_ndarray(samples[offset:offset + samples_per_frame][None, :],
                format="fltp", layout="mono")
            frame.sample_rate = 48_000
            for packet in stream.encode(frame): container.mux(packet)
        for packet in stream.encode(None): container.mux(packet)
    return output.getvalue()


def _encode_h264():
    output = io.BytesIO()
    with av.open(output, "w", format="mp4") as container:
        stream = container.add_stream("libx264", rate=2)
        stream.width = 64; stream.height = 48; stream.pix_fmt = "yuv420p"
        for value in range(4):
            pixels = np.full((48, 64, 3), value * 30, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            for packet in stream.encode(frame): container.mux(packet)
        for packet in stream.encode(None): container.mux(packet)
    return output.getvalue()


def test_pyav_synthetic_h264_decode_and_video_frame_derivatives():
    payload = _encode_h264()
    result = analyze_av_payload(payload, "MP4/ISO-BMFF")
    assert result["status"] == "READABLE"
    assert result["metadata"]["video"]["codec"] == "h264"
    assert result["metadata"]["video"]["width"] == 64
    assert result["derived_artifacts"]
    assert {item["artifact_type"] for item in result["derived_artifacts"]} == {"VIDEO_FRAME"}
    assert all("pts" in item["metadata"] and "time_base" in item["metadata"]
        for item in result["derived_artifacts"])
    assert all(hashlib.sha256(item["payload"]).hexdigest() == item["sha256"] for item in result["derived_artifacts"])


def test_silent_wav_remains_readable_and_produces_bounded_visualizations():
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(8000)
        audio.writeframes(b"\x00\x00" * 8000)
    result = analyze_media(output.getvalue(), "silence.wav")
    assert result["status"] == "READABLE"
    assert result["metadata"]["audio_analysis"]["rms_amplitude"] == 0.0
    assert {item["artifact_type"] for item in result["derived_artifacts"]} == {"WAVEFORM", "SPECTROGRAM"}


def test_video_playback_decodes_all_synthetic_frames_and_pcm_within_limits():
    output=io.BytesIO()
    with av.open(output,"w",format="mp4") as container:
        video=container.add_stream("libx264",rate=2); video.width=64; video.height=48; video.pix_fmt="yuv420p"
        audio=container.add_stream("aac",rate=48_000); audio.layout="mono"
        samples=np.zeros(1024*8,dtype=np.float32); samples[::16]=0.2
        for index in range(4):
            pixels=np.full((48,64,3),index*40,dtype=np.uint8)
            frame=av.VideoFrame.from_ndarray(pixels,format="rgb24")
            for packet in video.encode(frame): container.mux(packet)
            for offset in (index*2048,index*2048+1024):
                audio_frame=av.AudioFrame.from_ndarray(samples[offset:offset+1024][None,:],format="fltp",layout="mono")
                audio_frame.sample_rate=48_000
                for packet in audio.encode(audio_frame): container.mux(packet)
        for stream in (video,audio):
            for packet in stream.encode(None): container.mux(packet)
    result=decode_video_for_playback(output.getvalue())
    assert result["audio_stream_present"] is True
    assert result["audio_codec"]=="aac" and result["audio_playback_synchronized"] is True
    assert result["audio_pcm"] and result["audio_sample_rate_hz"] == 48_000
    assert result["audio_start_offset_seconds"] == 0.0
    assert result["playback_method"]=="full_frame_decode_within_memory_caps"
    assert result["frame_count"] == 4
    assert result["duration_seconds"]>=result["playback_duration_seconds"]
    assert all(frame["pts"] is not None and frame["time_base"] for frame in result["frames"])
    assert all(frame["timestamp_basis"]=="PTS*time_base" for frame in result["frames"])


def test_video_playback_truncates_timeline_at_last_decoded_frame():
    result = decode_video_for_playback(_encode_h264(), max_frames=2)
    assert result["truncated"] is True
    assert result["frame_count"] == 2
    assert result["playback_duration_seconds"] <= result["frames"][-1]["timestamp_seconds"] + result["sample_interval_seconds"]


def test_video_audio_pcm_is_aligned_to_first_video_timestamp_within_budget():
    audio={"pcm":b"\x01\x00"*200,"sample_rate_hz":48_000,"channels":1,"sample_format":"s16"}
    delayed=_align_audio_to_video_origin(audio,0.001,max_bytes=500)
    assert delayed["pcm"].startswith(b"\0"*96)
    assert len(delayed["pcm"])==496
    early=_align_audio_to_video_origin(audio,-0.001,max_bytes=500)
    assert len(early["pcm"])==304
    assert early["alignment_offset_seconds"]==-0.001


def test_pyav_synthetic_opus_aac_and_mp3_decode_and_signal_visualizations():
    formats = (("libopus", "ogg", 960, "OGG"), ("aac", "ipod", 1024, "MP4/ISO-BMFF"),
               ("libmp3lame", "mp3", 1152, "MP3"))
    for codec, container, samples, signature in formats:
        payload = _encode_audio(codec, container, samples)
        assert detect_format(payload) == signature
        result = analyze_av_payload(payload, signature)
        assert result["status"] == "READABLE", (codec, result["warnings"])
        assert result["metadata"]["audio"]["codec"] in {"opus", "aac", "mp3float"}
        metrics = result["metadata"]["audio_analysis"]
        assert metrics["analysis_sample_rate_hz"] == 16_000
        assert metrics["dbfs_reference"].startswith("0 dBFS is digital full scale")
        assert metrics["low_amplitude_threshold_dbfs"] == -50
        assert metrics["peak_level_dbfs"] <= 0 and metrics["rms_level_dbfs"] <= 0
        assert {item["artifact_type"] for item in result["derived_artifacts"]} == {"WAVEFORM", "SPECTROGRAM"}
        playback = decode_audio_for_playback(payload)
        assert playback["pcm"] and playback["sample_format"] == "s16"
    assert playback["timestamps_contiguous"] is True
    floating = decode_audio_for_playback(_encode_audio("libopus", "ogg", 960),
        sample_rate=44_100, channels=1, sample_format="flt")
    assert floating["pcm"] and floating["sample_format"] == "flt"
    assert len(floating["pcm"]) % 4 == 0


def test_silence_windows_are_labeled_as_low_amplitude_not_speech_or_editing():
    result = analyze_av_payload(_encode_audio("aac", "ipod", 1024, silent=True, frames=30), "MP4/ISO-BMFF")
    metrics = result["metadata"]["audio_analysis"]
    assert metrics["low_amplitude_segments"]
    assert metrics["low_amplitude_segments"][0]["method"] == "100 ms window RMS <= -50 dBFS"
    assert "not identify a speaker" in metrics["interpretation_limit"]


def test_synthetic_png_has_histogram_and_explicit_metadata_capability_status():
    output = io.BytesIO()
    Image.new("RGB", (12, 8), (40, 80, 120)).save(output, format="PNG")
    result = analyze_image_payload(output.getvalue())
    assert result["status"] == "READABLE"
    assert result["metadata"]["histogram_rgb_256"]
    assert len(result["metadata"]["histogram_luminance_256"]) == 256
    assert result["metadata"]["color_depth_bits_per_pixel"] == 24
    assert result["metadata"]["perceptual_hash_method"].startswith("average-hash 8x8")
    assert len(result["metadata"]["perceptual_hash_ahash_8x8"]) == 16
    assert result["metadata"]["xmp_status"] == "NOT_PRESENT_OR_UNSUPPORTED"
    assert result["metadata"]["iptc_status"] == "NOT_PRESENT_OR_UNSUPPORTED"
    assert result["derived_artifacts"][0]["artifact_type"] == "IMAGE_HISTOGRAM"


def test_pillow_decodes_synthetic_jpeg_png_webp_and_gif():
    for image_format, extension in (("JPEG", "jpg"), ("PNG", "png"), ("WEBP", "webp"), ("GIF", "gif")):
        output = io.BytesIO()
        Image.new("RGB", (10, 7), (25, 75, 125)).save(output, format=image_format)
        result = analyze_media(output.getvalue(), "synthetic." + extension)
        assert result["status"] == "READABLE", (image_format, result["warnings"])
        assert result["metadata"]["width"] == 10
        assert result["metadata"]["height"] == 7


def test_jpeg_xmp_fixture_uses_safe_parser():
    output = io.BytesIO()
    Image.new("RGB", (8, 8), (1, 2, 3)).save(output, format="JPEG")
    xml = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
           b'<rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/" dc:format="synthetic"/></rdf:RDF></x:xmpmeta>')
    marker = b"http://ns.adobe.com/xap/1.0/\x00"
    segment = marker + xml
    app1 = b"\xff\xe1" + (len(segment) + 2).to_bytes(2, "big") + segment
    jpeg = output.getvalue()
    payload = jpeg[:2] + app1 + jpeg[2:]
    result = analyze_image_payload(payload)
    assert result["status"] == "READABLE"
    assert result["metadata"]["xmp_status"] == "READ"
    assert result["metadata"]["xmp"]["format"] == "synthetic"


def test_jpeg_iptc_fixture_is_read_without_external_tools():
    output = io.BytesIO(); Image.new("RGB", (8, 8), (2, 3, 4)).save(output, format="JPEG")
    iim = b"\x1c\x02\x05\x00\x0bSynthetic"
    resource = b"8BIM\x04\x04\x00\x00" + len(iim).to_bytes(4, "big") + iim
    if len(iim) % 2: resource += b"\x00"
    app13 = b"Photoshop 3.0\x00" + resource
    segment = b"\xff\xed" + (len(app13) + 2).to_bytes(2, "big") + app13
    source = output.getvalue(); payload = source[:2] + segment + source[2:]
    result = analyze_image_payload(payload)
    assert result["status"] == "READABLE"
    assert result["metadata"]["iptc"]["object_name"] == ["Synthetic"]
    assert result["metadata"]["iptc_status"] == "READ"


def test_external_executable_is_not_used_for_multimedia_analysis(monkeypatch):
    import subprocess

    def forbidden(*args, **kwargs):
        raise AssertionError("External process invocation is forbidden.")
    monkeypatch.setattr(subprocess, "run", forbidden)
    payload = _encode_audio("libopus", "ogg", 960)
    result = analyze_media(payload, "sample.opus", allow_external_tools=True)
    assert result["status"] == "READABLE"
    assert "PyAV" in result["tools"]
    assert "FFprobe" not in result["tools"]


def test_legacy_external_tools_configuration_is_forced_off():
    from elowen.analysis.intelligence_engine import _configuration
    assert _configuration({"allow_external_tools": True})["allow_external_tools"] is False


def test_perceptual_image_rule_threshold_is_bounded_and_versioned():
    from elowen.analysis.intelligence_engine import ENGINE_VERSION, _configuration
    from elowen.analysis.pattern_detector import RULES, detect_findings

    assert ENGINE_VERSION == "1.7.0"
    assert "PERCEPTUAL_IMAGE_MATCH_CANDIDATE" in _configuration({})["active_rules"]
    assert _configuration({"perceptual_distance_threshold": 0})["perceptual_distance_threshold"] == 0
    for invalid in (-1, 17, True, 1.5):
        try:
            _configuration({"perceptual_distance_threshold": invalid})
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid perceptual distance accepted: {invalid!r}")

    media = [
        {"status": "READABLE", "format_detected": "JPEG", "filename": "one.jpg",
         "metadata": {"perceptual_hash_ahash_8x8": "0000000000000000"},
         "reference_hashes": {"sha256": "a" * 64}, "evidence_id": "ev-one", "message_id": "msg-one"},
        {"status": "READABLE", "format_detected": "JPEG", "filename": "two.jpg",
         "metadata": {"perceptual_hash_ahash_8x8": "0000000000000001"},
         "reference_hashes": {"sha256": "b" * 64}, "evidence_id": "ev-two", "message_id": "msg-two"},
    ]
    candidate = next(item for item in detect_findings([], [], [], media, [], perceptual_distance_threshold=1)
                     if item["rule_id"] == "PERCEPTUAL_IMAGE_MATCH_CANDIDATE")
    assert candidate["rule_version"] == RULES["PERCEPTUAL_IMAGE_MATCH_CANDIDATE"]
    assert candidate["message_ids"] == ["msg-one", "msg-two"]
    assert candidate["evidence_ids"] == ["ev-one", "ev-two"]
    assert candidate["detail"]["hamming_distance"] == 1
    exact_hash_match = [dict(media[0]), {**media[1], "metadata": {"perceptual_hash_ahash_8x8": "0000000000000000"}}]
    exact_candidate = next(item for item in detect_findings([], [], [], exact_hash_match, [],
        perceptual_distance_threshold=0) if item["rule_id"] == "PERCEPTUAL_IMAGE_MATCH_CANDIDATE")
    assert exact_candidate["detail"]["hamming_distance"] == 0
