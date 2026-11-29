"""Offline smoke test, plus an optional live check.

    python examples/smoke_test.py                    # offline only
    python examples/smoke_test.py dQw4w9WgXcQ       # also hits YouTube once
"""

from __future__ import annotations

import sys

# Windows consoles default to cp1252, which cannot print many caption characters.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, "src")

from youtube_mcp import core, format_transcript  # noqa: E402

fake = core.Transcript(
    video_id="dQw4w9WgXcQ",
    language="en",
    title="Demo video",
    segments=[
        core.Segment(0.0, 2.5, "Never gonna give you up."),
        core.Segment(2.5, 3.2, "Never gonna let you down."),
        core.Segment(61.5, 4.0, "A minute later."),
    ],
)

print("--- text ---")
print(format_transcript(fake, "text"))
print("\n--- timestamped ---")
print(format_transcript(fake, "timestamped"))
print("\n--- srt ---")
print(format_transcript(fake, "srt"))
print("\n--- markdown ---")
print(format_transcript(fake, "markdown"))

if len(sys.argv) > 1:
    print(f"\n--- live fetch: {sys.argv[1]} ---")
    info = core.get_video_info(sys.argv[1])
    print("title:", info.get("title"))
    print("languages:", core.list_transcript_languages(sys.argv[1]))
    transcript = core.fetch_transcript(sys.argv[1], "en")
    print("source:", transcript.source, "| segments:", len(transcript.segments))
    print("first 300 chars:", transcript.full_text[:300])
