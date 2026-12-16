import io
import re
import av
from elowen.utils.e_validation_scenarios import _individual_transcript, _video


def test_integral_validation_fixture_has_synthetic_h264_aac_video_and_scope():
    transcript = _individual_transcript()
    assert len(re.findall(r"(?m)^\d{2}/\d{2}/\d{4},", transcript)) == 11
    assert "\U0001f642" in transcript
    assert "\u0628\u064a\u0627\u0646\u0627\u062a" in transcript
    assert "\u200e" in transcript
    assert transcript.replace("\u200e", "").count("family photo 01.jpg") == 2
    for expected_seconds in (4, 39):
        payload = _video(201 + expected_seconds, expected_seconds)
        with av.open(io.BytesIO(payload), "r", format="mp4") as container:
            video = next(stream for stream in container.streams if stream.type == "video")
            audio = next(stream for stream in container.streams if stream.type == "audio")
            assert video.codec_context.name == "h264"
            assert audio.codec_context.name == "aac"
            assert abs(container.duration / av.time_base - expected_seconds) < 0.15
            assert next(container.decode(video=video.index)) is not None
