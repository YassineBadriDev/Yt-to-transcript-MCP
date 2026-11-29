"""CLI entry point.

    python -m youtube_mcp                              # stdio (Claude / Gemini CLI)
    python -m youtube_mcp --transport streamable-http  # remote (ChatGPT)
    python -m youtube_mcp --transport sse              # legacy remote
    python -m youtube_mcp --selftest                  # offline sanity check
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys

from .server import mcp


class BearerAuthMiddleware:
    """Minimal ASGI auth wrapper for HTTP transports.

    Accepts either `Authorization: Bearer <token>` or `Authorization: <token>`,
    so it works with the Responses API `authorization` field and with reverse
    proxies alike. `/health` is always public.
    """

    def __init__(self, app, token: str):
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path == "/health":
            body = json.dumps({"status": "ok", "server": "youtube-transcript-mcp"}).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"application/json")],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        supplied = ""
        for key, value in scope.get("headers", []):
            if key.lower() == b"authorization":
                supplied = value.decode("latin-1")
                break
        accepted = (self.token, f"Bearer {self.token}")
        if not any(secrets.compare_digest(supplied, candidate) for candidate in accepted):
            body = b'{"error": "unauthorized"}'
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"www-authenticate", b'Bearer realm="youtube-transcript-mcp"'),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        await self.app(scope, receive, send)


def _selftest() -> int:
    """Offline check: no network, no YouTube access required."""
    from . import core
    from .formats import format_transcript

    cases = {
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s": "dQw4w9WgXcQ",
        "https://youtu.be/dQw4w9WgXcQ?si=abc": "dQw4w9WgXcQ",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ": "dQw4w9WgXcQ",
        "https://www.youtube.com/live/dQw4w9WgXcQ": "dQw4w9WgXcQ",
        "https://www.youtube.com/embed/dQw4w9WgXcQ": "dQw4w9WgXcQ",
        "dQw4w9WgXcQ": "dQw4w9WgXcQ",
    }
    for value, expected in cases.items():
        assert core.extract_video_id(value) == expected, value

    fake = core.Transcript(
        video_id="dQw4w9WgXcQ",
        language="en",
        segments=[
            core.Segment(0.0, 2.5, "Hello world."),
            core.Segment(2.5, 3.0, "Second line."),
        ],
        title="Demo",
    )
    assert format_transcript(fake, "text") == "Hello world. Second line."
    assert format_transcript(fake, "srt").startswith("1\n00:00:00,000 --> 00:00:02,500")
    assert format_transcript(fake, "vtt").startswith("WEBVTT")
    assert json.loads(format_transcript(fake, "json"))["segment_count"] == 2
    print("OK: ID parsing and all output formats work offline.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="youtube-transcript-mcp",
        description="MCP server that converts YouTube videos into transcripts.",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http", "sse"),
        default=os.getenv("YOUTUBE_MCP_TRANSPORT", "stdio"),
        help="stdio for desktop clients; streamable-http/sse for remote clients.",
    )
    parser.add_argument("--host", default=os.getenv("YOUTUBE_MCP_HTTP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("YOUTUBE_MCP_HTTP_PORT", "8000")))
    parser.add_argument(
        "--auth-token",
        default=os.getenv("YOUTUBE_MCP_AUTH_TOKEN", ""),
        help="Require this bearer token on HTTP transports (recommended when exposing publicly).",
    )
    parser.add_argument("--selftest", action="store_true", help="Run offline checks and exit.")
    args = parser.parse_args(argv)

    if args.selftest:
        return _selftest()

    if args.transport == "stdio":
        # IMPORTANT: stdout is the MCP protocol channel. Never print here.
        mcp.run(transport="stdio")
        return 0

    app = None
    if args.transport == "sse" and hasattr(mcp, "sse_app"):
        app = mcp.sse_app()
    elif args.transport == "streamable-http" and hasattr(mcp, "streamable_http_app"):
        app = mcp.streamable_http_app()

    if app is None:
        # Older mcp releases: fall back to the built-in runner (uses constructor host/port).
        print(
            f"[youtube-transcript-mcp] mcp SDK lacks app factory for {args.transport}; "
            "falling back to built-in runner.",
            file=sys.stderr,
        )
        mcp.run(transport=args.transport)
        return 0

    if args.auth_token:
        app = BearerAuthMiddleware(app, args.auth_token)

    endpoint = "/mcp" if args.transport == "streamable-http" else "/sse"
    print(
        f"[youtube-transcript-mcp] {args.transport} listening on "
        f"http://{args.host}:{args.port}{endpoint}"
        + (" (bearer auth enabled)" if args.auth_token else " (no auth)"),
        file=sys.stderr,
    )

    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
