# Using this MCP server with ChatGPT / OpenAI

> **Key difference from Claude and Gemini CLI:** ChatGPT connects to **remote** MCP
> servers only. It cannot launch a local `stdio` process. You must run this
> server in `streamable-http` mode and give ChatGPT a public HTTPS URL (or an
> [OpenAI Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)).

## 1. Start the server in HTTP mode

```bash
python -m youtube_mcp --transport streamable-http --host 127.0.0.1 --port 8000
```

With a bearer token (recommended whenever the endpoint is reachable by others):

```bash
export YOUTUBE_MCP_AUTH_TOKEN="a-long-random-secret"     # PowerShell: $env:YOUTUBE_MCP_AUTH_TOKEN = "..."
python -m youtube_mcp --transport streamable-http --port 8000 --auth-token "$YOUTUBE_MCP_AUTH_TOKEN"
```

Health check (always public):

```bash
curl http://127.0.0.1:8000/health
```

| Transport | MCP endpoint |
| --- | --- |
| `streamable-http` | `http://127.0.0.1:8000/mcp`  ← **use this one** |
| `sse` (legacy) | `http://127.0.0.1:8000/sse` |

Or run the included `Dockerfile` and deploy it to any HTTPS host
(Cloud Run, Fly.io, Render, a VPS behind Caddy, ...).

## 2. Give it a public HTTPS URL

ChatGPT cannot reach `127.0.0.1`. Pick one:

```bash
# Cloudflare Tunnel (quickest, no account needed for a quick test)
cloudflared tunnel --url http://127.0.0.1:8000

# or ngrok
ngrok http 8000
```

Use `https://<your-tunnel-host>/mcp` as the MCP endpoint.

Alternatively, OpenAI offers a **Secure MCP Tunnel** that connects a local
server without exposing it publicly — see
<https://developers.openai.com/api/docs/guides/secure-mcp-tunnels>.

## 3A. ChatGPT web (custom connector)

Availability: full custom MCP support on **Business / Enterprise / Edu**
(admins & owners create and publish; Pro users can connect read/fetch-only
custom servers). Web only, not mobile.

1. Go to **Settings → Plugins** (or **Plugins → "+" → Add custom MCP server**).
2. Name: `YouTube Transcript`.
3. **Connection → URL:** `https://<your-tunnel-host>/mcp`
   (or choose **Tunnel** and enter your `tunnel_id`).
4. **Authentication:** choose "No authentication" for a quick local test.
   For production, put the server behind an OAuth 2.0 / OIDC provider and
   configure it here — ChatGPT's connector UI expects OAuth discovery
   (`.well-known/openid-configuration` / `oauth-authorization-server`) and,
   for persistent connections, refresh tokens via the `offline_access` scope.
5. Acknowledge the risk warning → **Create as a plugin** → **Scan Tools**.
6. In a new chat, type `@` and select the app.

Once approved, ChatGPT freezes the tool list. If you later change the tools,
an admin must **Refresh** the tool list in workspace settings.

### A note on bearer tokens

The static `YOUTUBE_MCP_AUTH_TOKEN` on this server is a plain bearer token,
which the ChatGPT connector UI does not have a simple "API key" field for.
Use it with:

- the **Responses API** (below), which forwards it via `authorization`;
- **Gemini CLI** via `headers` (see `gemini_http_settings.json`);
- or a reverse proxy (e.g. oauth2-proxy) that turns it into an OAuth flow
  for the ChatGPT UI.

## 3B. OpenAI Responses API (works on any plan, no admin required)

This is the most reliable way to "use it with ChatGPT-class models" from code.
Requires `pip install openai`. See `examples/openai_responses_api.py`.

```python
import os
from openai import OpenAI

client = OpenAI()

resp = client.responses.create(
    model="gpt-5.2",
    tools=[
        {
            "type": "mcp",
            "server_label": "youtube_transcript",
            "server_description": "Fetch transcripts and metadata for YouTube videos.",
            "server_url": "https://<your-tunnel-host>/mcp",
            "authorization": os.environ["YOUTUBE_MCP_AUTH_TOKEN"],  # omit if no token
            "require_approval": "never",
            "allowed_tools": [
                "get_video_info",
                "get_transcript",
                "get_transcript_range",
                "search_transcript",
                "list_transcript_languages",
            ],
        }
    ],
    input="Summarize https://www.youtube.com/watch?v=dQw4w9WgXcQ and give 3 timestamped highlights.",
)

print(resp.output_text)
```

- `server_url` must be a public HTTPS URL, or use `tunnel_id` with a Secure MCP Tunnel.
- `authorization` is sent as `Authorization: Bearer <value>`; OpenAI does not
  store it, so pass it on every request.
- `require_approval` defaults to asking for approval on every call; set
  `"never"` only for servers you trust.
- Streamable HTTP and SSE transports are both supported by the Responses API.

## 3C. OpenAI Agents SDK (local, no tunnel)

The Python Agents SDK supports local MCP servers directly, so you can use the
exact same `stdio` config as Claude/Gemini:

```python
from agents.mcp import MCPServerStdio

async with MCPServerStdio(
    name="YouTube Transcript",
    params={
        "command": "python",
        "args": ["-m", "youtube_mcp"],
        "env": {"PYTHONPATH": "/abs/path/to/Yt-to-transcript-MCP/src"},
    },
) as server:
    await server.list_tools()
```
