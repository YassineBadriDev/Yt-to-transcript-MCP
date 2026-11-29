# Remote deployment for ChatGPT / any HTTP-based MCP client.
# Build:  docker build -t yt-transcript-mcp .
# Run:    docker run -p 8000:8000 -e YOUTUBE_MCP_AUTH_TOKEN=secret yt-transcript-mcp
FROM python:3.12-slim

# ffmpeg is only needed for the optional Whisper audio fallback.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN python -m pip install --no-cache-dir .

ENV YOUTUBE_MCP_TRANSPORT=streamable-http \
    YOUTUBE_MCP_HTTP_HOST=0.0.0.0 \
    YOUTUBE_MCP_HTTP_PORT=8000 \
    YOUTUBE_MCP_OUTPUT_DIR=/app/transcripts \
    PYTHONUNBUFFERED=1

RUN mkdir -p /app/transcripts
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

ENTRYPOINT ["python", "-m", "youtube_mcp"]
CMD ["--transport", "streamable-http"]
