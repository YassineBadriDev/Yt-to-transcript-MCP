"""Offline unit tests: python -m pytest tests -q"""

from __future__ import annotations

import json

import pytest

from youtube_mcp import core
from youtube_mcp.formats import format_transcript


@pytest.mark.parametrize(
    "value",
    [
        "dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s&list=PL123",
        "https://youtu.be/dQw4w9WgXcQ?si=xyz",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        "https://www.youtube.com/live/dQw4w9WgXcQ",
        "https://www.youtube.com/embed/dQw4w9WgXcQ",
        "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ",
        "  https://m.youtube.com/watch?v=dQw4w9WgXcQ  ",
    ],
)
def test_extract_video_id(value):
    assert core.extract_video_id(value) == "dQw4w9WgXcQ"


def test_extract_video_id_rejects_bad_input():
    with pytest.raises(core.TranscriptError):
        core.extract_video_id("")
    with pytest.raises(core.TranscriptError):
        core.extract_video_id("https://www.youtube.com/playlist?list=PLabc123")


def _transcript():
    return core.Transcript(
        video_id="dQw4w9WgXcQ",
        language="en",
        title="Demo",
        segments=[
            core.Segment(0.0, 2.5, "Hello world."),
            core.Segment(2.5, 3.0, "Second line."),
            core.Segment(61.0, 1.0, "A minute in."),
        ],
    )


def test_text_and_timestamps():
    assert format_transcript(_transcript(), "text") == "Hello world. Second line. A minute in."
    assert format_transcript(_transcript(), "timestamped").startswith("[00:00] Hello world.")
    assert "[01:01] A minute in." in format_transcript(_transcript(), "timestamped")


def test_subtitle_formats():
    srt = format_transcript(_transcript(), "srt")
    assert srt.startswith("1\n00:00:00,000 --> 00:00:02,500\nHello world.")
    assert "3\n00:01:01,000 --> 00:01:02,000" in srt
    vtt = format_transcript(_transcript(), "vtt")
    assert vtt.startswith("WEBVTT")
    assert "00:00:00.000 --> 00:00:02.500" in vtt


def test_json_format():
    data = json.loads(format_transcript(_transcript(), "json"))
    assert data["segment_count"] == 3
    assert data["segments"][1]["end"] == 5.5
    assert data["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def test_vtt_parser():
    body = """WEBVTT

00:00:01.000 --> 00:00:03.000 align:start
<c>Hello</c> world

00:01.000 --> 00:02.000
Short form
"""
    segments = core._parse_vtt(body)
    assert [seg.text for seg in segments] == ["Hello world", "Short form"]
    assert segments[0].start == 1.0
    assert segments[1].start == 1.0


def test_json3_parser():
    body = json.dumps(
        {
            "events": [
                {"tStartMs": 1200, "dDurationMs": 800, "segs": [{"utf8": "Hi "}, {"utf8": "there"}]},
                {"tStartMs": 2000, "dDurationMs": 500, "segs": [{"utf8": "\n"}]},
            ]
        }
    )
    segments = core._parse_json3(body)
    assert len(segments) == 1
    assert segments[0].text == "Hi there"
    assert segments[0].end == 2.0


def test_seconds_parser():
    assert core._to_seconds("01:02:03,456") == 3723.456
    assert core._to_seconds("00:01.500") == 1.5
