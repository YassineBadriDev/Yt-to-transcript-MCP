"""Use the YouTube Transcript MCP server from an OpenAI model (Responses API).

Setup:
    pip install openai
    set OPENAI_API_KEY=...
    set YOUTUBE_MCP_SERVER_URL=https://<tunnel-host>/mcp
    set YOUTUBE_MCP_AUTH_TOKEN=...        # optional
    python examples/openai_responses_api.py "https://youtu.be/VIDEO_ID"
"""

from __future__ import annotations

import os
import sys

from openai import OpenAI

VIDEO = sys.argv[1] if len(sys.argv) > 1 else "https://youtu.be/dQw4w9WgXcQ"
SERVER_URL = os.environ.get("YOUTUBE_MCP_SERVER_URL", "http://127.0.0.1:8000/mcp")

tool: dict = {
    "type": "mcp",
    "server_label": "youtube_transcript",
    "server_description": "Fetch transcripts, metadata and captions for YouTube videos.",
    "server_url": SERVER_URL,
    "require_approval": "never",
    "allowed_tools": [
        "get_video_info",
        "get_transcript",
        "get_transcript_range",
        "search_transcript",
        "list_transcript_languages",
    ],
}

token = os.environ.get("YOUTUBE_MCP_AUTH_TOKEN")
if token:
    tool["authorization"] = token

response = OpenAI().responses.create(
    model=os.environ.get("OPENAI_MODEL", "gpt-5.2"),
    tools=[tool],
    input=(
        f"Using the YouTube transcript tools, summarize {VIDEO}. "
        "Include the title, channel, duration, and 3 key moments with timestamps."
    ),
)

print(response.output_text)
