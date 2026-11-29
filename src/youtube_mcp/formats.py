"""Transcript rendering helpers."""

from __future__ import annotations

import json
import re

from .core import Transcript

FORMATS = ("text", "timestamped", "markdown", "srt", "vtt", "json")


def clock(seconds: float, sep: str = ".") -> str:
    """HH:MM:SS.mmm (sep='.' for VTT, sep=',' for SRT)."""
    millis = max(int(round(float(seconds) * 1000)), 0)
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{sep}{millis:03d}"


def short_clock(seconds: float) -> str:
    total = max(int(float(seconds)), 0)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def format_transcript(transcript: Transcript, fmt: str = "text") -> str:
    """Render a Transcript into one of FORMATS."""
    mode = (fmt or "text").strip().lower()
    if mode not in FORMATS:
        raise ValueError(f"Unknown format {fmt!r}. Choose one of: {', '.join(FORMATS)}")

    segments = transcript.segments
    if mode == "json":
        return json.dumps(transcript.to_dict(), ensure_ascii=False, indent=2)
    if mode == "text":
        return re.sub(r"\s+", " ", " ".join(seg.text for seg in segments)).strip()
    if mode == "timestamped":
        return "\n".join(f"[{short_clock(seg.start)}] {seg.text}" for seg in segments)
    if mode == "markdown":
        header = [
            f"# {transcript.title or transcript.video_id}",
            "",
            f"- **URL:** https://www.youtube.com/watch?v={transcript.video_id}",
            f"- **Language:** {transcript.language}"
            + (f" (translated from {transcript.translated_from})" if transcript.translated_from else ""),
            f"- **Source:** {transcript.source}"
            + (" (auto-generated)" if transcript.is_generated else " (human captions)"),
            f"- **Segments:** {len(segments)}  |  **Duration:** {short_clock(transcript.duration)}",
            "",
            "## Transcript",
            "",
        ]
        return "\n".join(header) + "\n\n".join(
            f"**[{short_clock(seg.start)}]** {seg.text}" for seg in segments
        )
    if mode in ("srt", "vtt"):
        sep = "," if mode == "srt" else "."
        blocks = [
            f"{index}\n{clock(seg.start, sep)} --> {clock(seg.end, sep)}\n{seg.text}"
            for index, seg in enumerate(segments, start=1)
        ]
        if mode == "vtt":
            return "WEBVTT\n\n" + "\n\n".join(blocks) + "\n"
        return "\n\n".join(blocks) + "\n"

    raise AssertionError("unreachable")


def truncate(text: str, max_chars: int) -> str:
    """Clip long output so it does not blow up the model's context window."""
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    notice = (
        f"\n\n[TRUNCATED: showing {max_chars:,} of {len(text):,} characters. "
        "Use get_transcript_range, search_transcript, or a larger max_chars to get more.]"
    )
    return text[:max_chars] + notice
