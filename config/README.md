# Client configuration templates

These are **examples**. Every path below is a placeholder — replace it with the
real paths on your machine before use.

| File | Client | Where to put it |
| --- | --- | --- |
| `claude_desktop_config.json` | Claude Desktop | `%APPDATA%\Claude\claude_desktop_config.json` (Windows) / `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) |
| `claude_code.mcp.json` | Claude Code | copy to your project root as `.mcp.json` |
| `gemini_settings.json` | Gemini CLI | `~/.gemini/settings.json` (global) or `<project>/.gemini/settings.json` |
| `gemini_http_settings.json` | Gemini CLI (remote HTTP) | same, instead of the stdio block |
| `chatgpt.md` | ChatGPT web / OpenAI API | documentation, not a config file |

## Before you edit

Install the package once so `python -m youtube_mcp` resolves from anywhere:

```bash
git clone https://github.com/YassineBadriDev/Yt-to-transcript-MCP.git
cd Yt-to-transcript-MCP
python -m venv .venv
.venv\Scripts\activate          # Windows  |  source .venv/bin/activate on Unix
python -m pip install -e .
python -m youtube_mcp --selftest
```

Then replace:

1. `C:/path/to/Yt-to-transcript-MCP` → the absolute path to your clone.
2. `"command": "python"` → an absolute interpreter path if the client cannot
   find `python` on its `PATH`. This is common for Claude Desktop on Windows.
   Use a venv interpreter for isolation, e.g.
   `C:/Users/<you>/.../Yt-to-transcript-MCP/.venv/Scripts/python.exe`.
3. `YOUTUBE_MCP_OUTPUT_DIR` → the directory `save_transcript` may write into.
   The server refuses to write outside it.

If you prefer **no editable install**, keep the interpreter absolute and add
`"PYTHONPATH": "C:/path/to/Yt-to-transcript-MCP/src"` to the `env` block.

## Registering without editing JSON

```bash
# Claude Code
claude mcp add youtube-transcript -- python -m youtube_mcp

# Gemini CLI
gemini mcp add youtube-transcript python -- -m youtube_mcp

# Gemini CLI (remote HTTP mode)
gemini mcp add --transport http \
  --header "Authorization: Bearer YOUR_TOKEN" \
  youtube-transcript http://127.0.0.1:8000/mcp
```

Verify with `claude mcp list` or `/mcp` inside Gemini CLI.

> Do not use underscores in the Gemini CLI **server name** — use
> `youtube-transcript`, not `youtube_transcript`.
