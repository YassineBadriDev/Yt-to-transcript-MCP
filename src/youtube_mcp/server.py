"""MCP server wiring: tools, resources and prompts.

Transport-agnostic. `__main__.py` decides whether to run stdio (Claude /
Gemini CLI) or Streamable HTTP / SSE (ChatGPT and other remote clients).
"""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from . import core
from .formats import FORMATS, format_transcript, short_clock, truncate

INSTRUCTIONS = """
YouTube transcript server. Turn a YouTube URL or 11-character video ID into
text with timestamps, subtitles (SRT/VTT), JSON, or Markdown.

Typical flow:
  1. get_video_info(video)               -> title, channel, duration, chapters
  2. list_transcript_languages(video)   -> which caption tracks exist
  3. get_transcript(video, language=...) -> the transcript
  4. get_transcript_range / search_transcript for long videos

Always prefer `get_transcript` first; it automatically falls back from the
caption API to yt-dlp. Only use `transcribe_audio` (Whisper) for videos that
have no captions at all. Respect copyright: quote short excerpts rather than
reproducing entire copyrighted works verbatim.
"""

Video = Annotated[
    str,
    Field(description="YouTube URL (watch, youtu.be, /shorts/, /live/, /embed/) or an 11-character video ID."),
]
Language = Annotated[
    str,
    Field(description="BCP-47 caption language code, e.g. 'en', 'fr', 'es', 'de', 'ja'. Empty = server default ('en')."),
]
OutputFormat = Annotated[
    str,
    Field(description="Output format: text | timestamped | markdown | srt | vtt | json (default: text)."),
]
Prefer = Annotated[
    str,
    Field(description="Backend: 'auto' (caption API then yt-dlp), 'api', 'ytdlp', or 'whisper' (default: auto)."),
]


def _make_server() -> FastMCP:
    kwargs = {"name": "youtube-transcript", "instructions": INSTRUCTIONS}
    try:
        return FastMCP(
            **kwargs,
            host=os.getenv("YOUTUBE_MCP_HTTP_HOST", "127.0.0.1"),
            port=int(os.getenv("YOUTUBE_MCP_HTTP_PORT", "8000")),
        )
    except TypeError:
        # Older mcp releases do not accept host/port in the constructor.
        return FastMCP(**kwargs)


mcp = _make_server()


def _error(exc: BaseException) -> str:
    return f"ERROR: {exc}"


def _output_dir() -> Path:
    configured = (os.getenv("YOUTUBE_MCP_OUTPUT_DIR") or "").strip()
    return Path(configured or "transcripts").expanduser().resolve()


def _safe_path(filename: str) -> Path:
    """Only allow writes inside YOUTUBE_MCP_OUTPUT_DIR."""
    root = _output_dir()
    candidate = Path(filename).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(
            f"Refusing to write outside the configured output directory ({root}). "
            "Set YOUTUBE_MCP_OUTPUT_DIR to change it."
        )
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@mcp.tool()
def get_transcript(
    video: Video,
    language: Language = "",
    format: OutputFormat = "text",
    translate_to: Annotated[
        str,
        Field(description="Optional target language code to translate captions into (e.g. 'en'). Empty = no translation."),
    ] = "",
    prefer: Prefer = "auto",
    max_chars: Annotated[
        int,
        Field(description="Clip the output to this many characters. 0 = no limit. Use for long videos."),
    ] = 0,
) -> str:
    """Convert a YouTube video into a transcript.

    Returns human captions when available, otherwise YouTube auto-generated
    captions, with an automatic yt-dlp fallback if the caption API is blocked.
    Use `format='timestamped'` or `format='json'` to keep timing information.
    """
    try:
        transcript = core.fetch_transcript(video, language, translate_to, prefer)
        text = format_transcript(transcript, format)
        return truncate(text, max_chars)
    except Exception as exc:
        return _error(exc)


@mcp.tool()
def get_transcript_range(
    video: Video,
    start_seconds: Annotated[float, Field(description="Start of the range, in seconds from the beginning.")],
    end_seconds: Annotated[float, Field(description="End of the range, in seconds from the beginning.")],
    language: Language = "",
    format: OutputFormat = "timestamped",
) -> str:
    """Return only the part of a transcript between two timestamps.

    Useful for long videos: fetch metadata/chapters, then pull just the
    relevant section instead of the whole transcript.
    """
    try:
        if end_seconds <= start_seconds:
            raise ValueError("end_seconds must be greater than start_seconds.")
        transcript = core.fetch_transcript(video, language)
        kept = [
            seg
            for seg in transcript.segments
            if seg.end > start_seconds and seg.start < end_seconds
        ]
        if not kept:
            return (
                f"No transcript segments between {start_seconds}s and {end_seconds}s "
                f"(video transcript ends at {transcript.duration:.1f}s)."
            )
        clipped = replace(
            transcript,
            segments=kept,
            title=f"{transcript.title or transcript.video_id} "
            f"[{short_clock(start_seconds)} - {short_clock(end_seconds)}]",
        )
        return format_transcript(clipped, format)
    except Exception as exc:
        return _error(exc)


@mcp.tool()
def search_transcript(
    video: Video,
    query: Annotated[str, Field(description="Case-insensitive text to find inside the transcript.")],
    language: Language = "",
    context: Annotated[
        int,
        Field(description="Number of neighbouring caption lines to include around each hit (0-3)."),
    ] = 1,
    max_results: Annotated[int, Field(description="Maximum number of matches to return (1-50).")] = 20,
) -> str:
    """Find where a word or phrase is spoken in a video.

    Returns timestamped matches so the model can jump straight to the
    relevant part of a long video with get_transcript_range.
    """
    try:
        needle = (query or "").strip().lower()
        if not needle:
            raise ValueError("query must not be empty.")
        context = max(0, min(int(context), 3))
        max_results = max(1, min(int(max_results), 50))
        transcript = core.fetch_transcript(video, language)
        hits = [
            index
            for index, seg in enumerate(transcript.segments)
            if needle in seg.text.lower()
        ]
        if not hits:
            return f"No matches for {query!r} in the {transcript.language} transcript of {transcript.video_id}."

        shown = 0
        blocks: list[str] = []
        covered: set[int] = set()
        for index in hits:
            if shown >= max_results:
                break
            lo, hi = max(0, index - context), min(len(transcript.segments), index + context + 1)
            span = range(lo, hi)
            if all(pos in covered for pos in span):
                continue
            covered.update(span)
            shown += 1
            blocks.append(
                f"--- match {shown} @ [{short_clock(transcript.segments[index].start)}] ---\n"
                + "\n".join(
                    f"[{short_clock(transcript.segments[pos].start)}] {transcript.segments[pos].text}"
                    for pos in span
                )
            )
        tail = "" if len(hits) <= shown else f"\n\n({len(hits) - shown} more matches not shown.)"
        return (
            f"{len(hits)} match(es) for {query!r} in {transcript.video_id}:\n\n"
            + "\n\n".join(blocks)
            + tail
        )
    except Exception as exc:
        return _error(exc)


@mcp.tool()
def list_transcript_languages(video: Video) -> str:
    """List all caption tracks for a video (language code, human vs auto, translatable targets).

    Call this when get_transcript reports that the requested language is unavailable.
    """
    try:
        return json.dumps(core.list_transcript_languages(video), ensure_ascii=False, indent=2)
    except Exception as exc:
        return _error(exc)


@mcp.tool()
def get_video_info(video: Video) -> str:
    """Get metadata for a YouTube video: title, channel, duration, chapters, upload date, views.

    No transcript is fetched, so this is cheap. Use it before pulling a long transcript.
    """
    try:
        return json.dumps(core.get_video_info(video), ensure_ascii=False, indent=2)
    except Exception as exc:
        return _error(exc)


@mcp.tool()
def save_transcript(
    video: Video,
    filename: Annotated[
        str,
        Field(description="Output file name or path. Relative paths are resolved inside YOUTUBE_MCP_OUTPUT_DIR."),
    ],
    language: Language = "",
    format: OutputFormat = "srt",
    prefer: Prefer = "auto",
) -> str:
    """Fetch a transcript and write it to a file (txt / srt / vtt / md / json).

    Returns the absolute path written. Writes are restricted to the
    YOUTUBE_MCP_OUTPUT_DIR directory for safety.
    """
    try:
        transcript = core.fetch_transcript(video, language, "", prefer)
        mode = (format or "srt").strip().lower()
        if mode not in FORMATS:
            raise ValueError(f"Unknown format {format!r}. Choose one of: {', '.join(FORMATS)}")
        extensions = {
            "text": ".txt",
            "timestamped": ".txt",
            "markdown": ".md",
            "srt": ".srt",
            "vtt": ".vtt",
            "json": ".json",
        }
        path = _safe_path(filename)
        if not path.suffix:
            path = path.with_suffix(extensions[mode])
        path.write_text(format_transcript(transcript, mode), encoding="utf-8")
        return (
            f"Saved {len(transcript.segments)} segments ({transcript.language}, {mode}) "
            f"to {path} ({path.stat().st_size:,} bytes)."
        )
    except Exception as exc:
        return _error(exc)


@mcp.tool()
def transcribe_audio(
    video: Video,
    model_size: Annotated[
        str,
        Field(description="Whisper model size: tiny | base | small | medium | large-v3 (default: base)."),
    ] = "",
    language: Language = "",
    format: OutputFormat = "timestamped",
) -> str:
    """Speech-to-text fallback for videos with NO captions.

    Downloads the audio with yt-dlp and transcribes it locally with Whisper.
    Requires `pip install '.[whisper]'` and the ffmpeg binary on PATH.
    This is slow (minutes for a long video) - only use it when get_transcript fails.
    """
    try:
        transcript = core.transcribe_audio(video, model_size, language)
        return format_transcript(transcript, format)
    except Exception as exc:
        return _error(exc)


# ---------------------------------------------------------------------------
# Resources (Claude / Gemini can reference these with @youtube://...)
# ---------------------------------------------------------------------------


@mcp.resource("youtube://video/{video_id}/info")
def video_info_resource(video_id: str) -> str:
    """JSON metadata for a YouTube video."""
    try:
        return json.dumps(core.get_video_info(video_id), ensure_ascii=False, indent=2)
    except Exception as exc:
        return _error(exc)


@mcp.resource("youtube://video/{video_id}/transcript/{language}")
def transcript_resource(video_id: str, language: str) -> str:
    """Timestamped plain-text transcript for a video in a given language."""
    try:
        return format_transcript(core.fetch_transcript(video_id, language), "timestamped")
    except Exception as exc:
        return _error(exc)


# ---------------------------------------------------------------------------
# Prompts (surface as slash commands in Gemini CLI / Claude)
# ---------------------------------------------------------------------------


@mcp.prompt()
def summarize_video(
    video: Annotated[str, Field(description="YouTube URL or video ID to summarize.")],
    style: Annotated[str, Field(description="Output style: 'bullet points', 'short paragraph', or 'chapter notes'.")] = "bullet points",
) -> str:
    """Build a prompt that summarizes a YouTube video using this server's tools."""
    return (
        f"Summarize the YouTube video {video!r}.\n\n"
        "1. Call get_video_info to get the title, channel, duration and chapters.\n"
        "2. Call list_transcript_languages, then get_transcript with the best available language.\n"
        "3. For videos longer than 30 minutes, use get_video_info chapters plus "
        "get_transcript_range for each chapter instead of loading the whole transcript.\n"
        f"4. Produce the summary as: {style}.\n"
        "5. Include 3-5 timestamped key moments and quote no more than a sentence at a time.\n"
        "If the transcript is unavailable, say so explicitly instead of guessing."
    )
