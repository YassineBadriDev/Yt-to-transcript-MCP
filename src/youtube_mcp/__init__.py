"""YouTube -> Transcript MCP server."""

__version__ = "1.0.0"

from .core import (
    Segment,
    Transcript,
    TranscriptError,
    extract_video_id,
    fetch_transcript,
    get_video_info,
    list_transcript_languages,
    transcribe_audio,
    video_url,
)
from .formats import FORMATS, format_transcript, truncate

__all__ = [
    "Segment",
    "Transcript",
    "TranscriptError",
    "extract_video_id",
    "fetch_transcript",
    "get_video_info",
    "list_transcript_languages",
    "transcribe_audio",
    "video_url",
    "FORMATS",
    "format_transcript",
    "truncate",
    "__version__",
]
