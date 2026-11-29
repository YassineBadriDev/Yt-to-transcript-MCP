"""YouTube -> transcript engine.

This module deliberately contains **no MCP imports** so it can be imported,
tested, or reused as a plain Python library.

Retrieval strategy (automatic):
    1. youtube-transcript-api  -> human captions, then auto-generated captions
    2. yt-dlp                  -> direct caption-track fetch (works when (1) is IP-blocked)
    3. Whisper                 -> download audio + speech-to-text (videos with no captions)
"""

from __future__ import annotations

import html
import json
import os
import re
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_LANGUAGE = os.getenv("YOUTUBE_MCP_DEFAULT_LANGUAGE", "en")
DEFAULT_WHISPER_MODEL = os.getenv("YOUTUBE_MCP_WHISPER_MODEL", "base")

_RAW_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_URL_PATTERNS = (
    re.compile(r"[?&]v=([A-Za-z0-9_-]{11})"),
    re.compile(r"youtu\.be/([A-Za-z0-9_-]{11})"),
    re.compile(r"youtube(?:-nocookie)?\.com/(?:embed|shorts|live|v|e)/([A-Za-z0-9_-]{11})"),
    re.compile(r"m\.youtube\.com/watch\?[^#]*[?&]v=([A-Za-z0-9_-]{11})"),
)
_VTT_TIME = re.compile(r"\d{1,3}:\d{2}(?::\d{2})?[.,]\d{3}")


class TranscriptError(Exception):
    """A user-facing, actionable error (no tracebacks leak to the model)."""


@dataclass(frozen=True)
class Segment:
    start: float
    duration: float
    text: str

    @property
    def end(self) -> float:
        return self.start + max(self.duration, 0.0)

    def as_dict(self) -> dict[str, Any]:
        return {
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "text": self.text,
        }


@dataclass
class Transcript:
    video_id: str
    language: str
    segments: list[Segment] = field(default_factory=list)
    source: str = "youtube-transcript-api"
    is_generated: bool = False
    translated_from: str = ""
    title: str = ""

    @property
    def full_text(self) -> str:
        return " ".join(seg.text for seg in self.segments).strip()

    @property
    def duration(self) -> float:
        return self.segments[-1].end if self.segments else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_id": self.video_id,
            "url": video_url(self.video_id),
            "title": self.title,
            "language": self.language,
            "translated_from": self.translated_from or None,
            "source": self.source,
            "is_generated": self.is_generated,
            "duration_seconds": round(self.duration, 3),
            "segment_count": len(self.segments),
            "full_text": self.full_text,
            "segments": [seg.as_dict() for seg in self.segments],
        }


# ---------------------------------------------------------------------------
# URLs / IDs
# ---------------------------------------------------------------------------


def extract_video_id(value: str) -> str:
    """Accept a full YouTube URL, a bare video ID, or a share link."""
    raw = (value or "").strip().strip("<>\"'` ")
    if not raw:
        raise TranscriptError("Empty video reference. Pass a YouTube URL or an 11-character video ID.")
    if _RAW_ID.fullmatch(raw):
        return raw
    for pattern in _URL_PATTERNS:
        match = pattern.search(raw)
        if match:
            return match.group(1)
    raise TranscriptError(
        f"Could not find a video ID in {raw!r}. Supported: youtube.com/watch?v=..., "
        "youtu.be/..., /shorts/..., /live/..., /embed/..., or a bare 11-character ID. "
        "Playlist-only URLs are not supported; pass an individual video URL."
    )


def video_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def _brief(exc: BaseException) -> str:
    text = str(exc).strip() or "no details"
    if len(text) > 320:
        text = text[:317] + "..."
    return f"{type(exc).__name__}: {text}"


def _env(name: str) -> str:
    return (os.getenv(name) or "").strip()


# ---------------------------------------------------------------------------
# youtube-transcript-api (v0.6.x and v1.x compatible)
# ---------------------------------------------------------------------------


def _api_instance() -> tuple[Any, bool]:
    """Return (api, is_v1). v1 uses instance methods; 0.6 used classmethods."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError as exc:
        raise TranscriptError(
            "Missing dependency 'youtube-transcript-api'. "
            "Install with: python -m pip install -r requirements.txt"
        ) from exc

    proxy = _env("YOUTUBE_MCP_PROXY")
    if proxy:
        try:
            from youtube_transcript_api.proxies import GenericProxyConfig

            api = YouTubeTranscriptApi(
                proxy_config=GenericProxyConfig(http_url=proxy, https_url=proxy)
            )
            return api, hasattr(api, "list")
        except Exception:
            pass  # older release without proxy_config -> fall through

    try:
        api = YouTubeTranscriptApi()
    except Exception:
        api = YouTubeTranscriptApi  # class itself (all methods are classmethods)
    return api, hasattr(api, "list")


def _list_transcripts(api: Any, is_v1: bool, video_id: str) -> list[Any]:
    if is_v1:
        listing = api.list(video_id)
    else:
        proxies = {}
        proxy = _env("YOUTUBE_MCP_PROXY")
        if proxy:
            proxies = {"http": proxy, "https": proxy}
        listing = api.list_transcripts(video_id, proxies=proxies or None)
    return list(listing)


def _code(item: Any) -> str:
    return str(getattr(item, "language_code", "") or "")


def _generated(item: Any) -> bool:
    return bool(getattr(item, "is_generated", False))


def _describe(items: list[Any]) -> str:
    parts = []
    for item in items:
        kind = "auto" if _generated(item) else "manual"
        parts.append(f"{_code(item)} ({kind})")
    return ", ".join(parts) if parts else "none"


def _select(items: list[Any], language: str) -> Any | None:
    """Prefer human captions over auto-generated, exact code over regional code."""
    exact = [item for item in items if _code(item) == language]
    regional = [item for item in items if _code(item).startswith(language + "-")]
    for group in (exact, regional):
        manual = [item for item in group if not _generated(item)]
        if manual:
            return manual[0]
        if group:
            return group[0]
    return None


def _translation_codes(item: Any) -> list[str]:
    codes: list[str] = []
    for entry in getattr(item, "translation_languages", []) or []:
        if isinstance(entry, dict):
            code = entry.get("language_code")
        else:
            code = getattr(entry, "language_code", None)
        if code:
            codes.append(str(code))
    return codes


def _normalize(fetched: Any) -> list[Segment]:
    """Accept FetchedTranscript (v1), list[dict] (0.6), or parsed caption data."""
    raw = getattr(fetched, "snippets", None)
    if raw is None:
        raw = fetched
    segments: list[Segment] = []
    for item in raw:
        if isinstance(item, dict):
            text = str(item.get("text", "") or "")
            start = float(item.get("start", 0) or 0)
            duration = float(item.get("duration", 0) or 0)
        else:
            text = str(getattr(item, "text", "") or "")
            start = float(getattr(item, "start", 0) or 0)
            duration = float(getattr(item, "duration", 0) or 0)
        text = re.sub(r"\s+", " ", html.unescape(text).replace("\n", " ")).strip()
        if not text:
            continue
        # Auto-generated caption tracks frequently repeat the same line.
        if segments and segments[-1].text == text:
            continue
        segments.append(Segment(start, duration, text))
    return segments


def _fetch_via_api(video_id: str, language: str, translate_to: str) -> Transcript:
    api, is_v1 = _api_instance()
    items = _list_transcripts(api, is_v1, video_id)
    if not items:
        raise TranscriptError(
            f"No captions at all for {video_id}. The video may be captions-disabled, "
            "age-restricted, private, or removed. Try the transcribe_audio tool (Whisper)."
        )

    chosen = _select(items, language)
    if chosen is None:
        raise TranscriptError(
            f"No '{language}' captions for {video_id}. Available: {_describe(items)}. "
            "Call list_transcript_languages to inspect, or pass `translate_to`."
        )

    base_code = _code(chosen)
    is_auto = _generated(chosen)
    translated_from = ""
    if translate_to:
        targets = _translation_codes(chosen)
        if translate_to not in targets:
            raise TranscriptError(
                f"Cannot translate '{base_code}' -> '{translate_to}'. "
                f"Available targets: {', '.join(targets) or 'none'}. "
                "Human-authored tracks are usually not translatable; try an auto-generated one."
            )
        chosen = chosen.translate(translate_to)
        translated_from = base_code

    segments = _normalize(chosen.fetch())
    if not segments:
        raise TranscriptError(f"Caption track for {video_id} was empty.")
    return Transcript(
        video_id=video_id,
        language=translate_to or base_code,
        segments=segments,
        source="youtube-transcript-api",
        is_generated=is_auto,
        translated_from=translated_from,
    )


# ---------------------------------------------------------------------------
# yt-dlp fallback (direct caption-track download)
# ---------------------------------------------------------------------------


def _ytdlp_opts(**extra: Any) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
    }
    browser = _env("YOUTUBE_MCP_COOKIES_FROM_BROWSER")
    if browser:
        opts["cookiesfrombrowser"] = (browser,)
    cookie_file = _env("YOUTUBE_MCP_COOKIES_FILE")
    if cookie_file:
        opts["cookiefile"] = cookie_file
    proxy = _env("YOUTUBE_MCP_PROXY")
    if proxy:
        opts["proxy"] = proxy
    opts.update(extra)
    return opts


def _ytdlp_info(video_id: str) -> dict[str, Any]:
    try:
        import yt_dlp
    except ImportError as exc:
        raise TranscriptError(
            "Missing dependency 'yt-dlp'. Install with: python -m pip install -r requirements.txt"
        ) from exc
    with yt_dlp.YoutubeDL(_ytdlp_opts()) as ydl:
        info = ydl.extract_info(video_url(video_id), download=False)
    if not info:
        raise TranscriptError(f"yt-dlp returned no metadata for {video_id}.")
    return info


def _to_seconds(timestamp: str) -> float:
    parts = timestamp.strip().replace(",", ".").split(":")
    if len(parts) == 3:
        hours, minutes, seconds = parts
    elif len(parts) == 2:
        hours, minutes, seconds = "0", parts[0], parts[1]
    else:
        return 0.0
    try:
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    except ValueError:
        return 0.0


def _parse_vtt(body: str) -> list[Segment]:
    lines = body.splitlines()
    segments: list[Segment] = []
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if "-->" in line and _VTT_TIME.search(line):
            left, right = [part.strip() for part in line.split("-->", 1)]
            end_token = right.split(" ", 1)[0]
            start = _to_seconds(left)
            end = _to_seconds(end_token)
            index += 1
            chunks: list[str] = []
            while index < len(lines) and lines[index].strip():
                chunks.append(lines[index].strip())
                index += 1
            text = re.sub(r"<[^>]+>", "", " ".join(chunks))
            text = re.sub(r"\s+", " ", html.unescape(text)).strip()
            if text and (not segments or segments[-1].text != text):
                segments.append(Segment(start, max(end - start, 0.0), text))
            continue
        index += 1
    return segments


def _parse_json3(body: str) -> list[Segment]:
    data = json.loads(body)
    segments: list[Segment] = []
    for event in data.get("events", []) or []:
        chunks = [seg.get("utf8", "") or "" for seg in event.get("segs", []) or []]
        text = re.sub(r"\s+", " ", html.unescape("".join(chunks).replace("\n", " "))).strip()
        if not text:
            continue
        if segments and segments[-1].text == text:
            continue
        start = float(event.get("tStartMs", 0) or 0) / 1000.0
        duration = float(event.get("dDurationMs", 0) or 0) / 1000.0
        segments.append(Segment(start, duration, text))
    return segments


def _caption_lang(mapping: dict[str, Any], language: str) -> tuple[str, list[Any]] | None:
    if not mapping:
        return None
    for key in (language, f"{language}-orig"):
        if key in mapping:
            return key, mapping[key]
    for key, value in mapping.items():
        if key.startswith(language + "-"):
            return key, value
    return None


def _fetch_via_ytdlp(video_id: str, language: str, translate_to: str) -> Transcript:
    info = _ytdlp_info(video_id)
    manual = info.get("subtitles") or {}
    automatic = info.get("automatic_captions") or {}

    target_lang = language
    found = _caption_lang(manual, target_lang) or _caption_lang(automatic, target_lang)
    is_auto = _caption_lang(manual, target_lang) is None
    translated_from = ""

    if translate_to:
        for candidate in (
            translate_to,
            f"{translate_to}-{language}",
            f"{language}-{translate_to}",
        ):
            translated = _caption_lang(automatic, candidate)
            if translated:
                found, is_auto, translated_from = translated, True, language
                target_lang = translate_to
                break
        else:
            raise TranscriptError(
                "Caption translation is only supported by the primary "
                "youtube-transcript-api backend. Retry with prefer='api' or "
                "omit translate_to when using prefer='ytdlp'."
            )

    if not found:
        available = sorted(set(manual) | set(automatic))
        raise TranscriptError(
            f"No '{language}' caption track for {video_id}. Available: "
            f"{', '.join(available[:40]) or 'none'}."
        )

    _key, tracks = found
    chosen_track = None
    for ext in ("json3", "vtt", "srv3", "srv1", "ttml"):
        for track in tracks:
            if str(track.get("ext", "")).lower() == ext:
                chosen_track = track
                break
        if chosen_track:
            break
    chosen_track = chosen_track or (tracks[0] if tracks else None)
    url = (chosen_track or {}).get("url")
    if not url:
        raise TranscriptError(f"No downloadable caption URL for {video_id}.")

    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read().decode("utf-8", "replace")

    if body.lstrip().startswith("{"):
        segments = _parse_json3(body)
    else:
        segments = _parse_vtt(body)
    if not segments:
        raise TranscriptError(f"Caption track for {video_id} could not be parsed.")

    return Transcript(
        video_id=video_id,
        language=target_lang,
        segments=segments,
        source="yt-dlp",
        is_generated=is_auto,
        translated_from=translated_from,
        title=str(info.get("title") or ""),
    )


# ---------------------------------------------------------------------------
# Whisper fallback (no captions -> download audio -> speech to text)
# ---------------------------------------------------------------------------


def _whisper_segments(path: Path, model_size: str, language: str) -> tuple[list[Segment], str]:
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        WhisperModel = None  # type: ignore[assignment]

    if WhisperModel is not None:
        model = WhisperModel(model_size, device="cpu", compute_type="int8")
        iterator, info = model.transcribe(str(path), language=language or None, vad_filter=True)
        segments = [
            Segment(float(item.start), max(float(item.end) - float(item.start), 0.0), item.text.strip())
            for item in iterator
            if item.text.strip()
        ]
        return segments, str(getattr(info, "language", "") or language)

    try:
        import whisper  # openai-whisper (alternative)
    except ImportError as exc:
        raise TranscriptError(
            "Whisper fallback needs a speech-to-text engine and ffmpeg. Install with: "
            "python -m pip install '.[whisper]'  (or: pip install openai-whisper), "
            "plus the ffmpeg binary on PATH."
        ) from exc

    model = whisper.load_model(model_size)
    result = model.transcribe(str(path), language=language or None)
    segments = [
        Segment(float(item["start"]), max(float(item["end"]) - float(item["start"]), 0.0), item["text"].strip())
        for item in result.get("segments", [])
        if item.get("text", "").strip()
    ]
    return segments, str(result.get("language") or language)


def transcribe_audio(video: str, model_size: str = "", language: str = "") -> Transcript:
    """Download a video's audio and transcribe it locally with Whisper."""
    video_id = extract_video_id(video)
    model_size = model_size or DEFAULT_WHISPER_MODEL
    try:
        import yt_dlp
    except ImportError as exc:
        raise TranscriptError(
            "Whisper fallback requires 'yt-dlp' and 'ffmpeg'. "
            "Install with: python -m pip install -r requirements.txt"
        ) from exc

    with tempfile.TemporaryDirectory(prefix="ytmcp-") as tmp:
        opts = _ytdlp_opts(
            skip_download=False,
            format="bestaudio/best",
            outtmpl=os.path.join(tmp, "audio.%(ext)s"),
            postprocessors=[
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "wav",
                    "preferredquality": "96",
                }
            ],
        )
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([video_url(video_id)])
        wav_files = sorted(Path(tmp).glob("audio*.wav"))
        if not wav_files:
            raise TranscriptError(
                "Audio download produced no .wav file. Is ffmpeg installed and on PATH?"
            )
        segments, detected = _whisper_segments(wav_files[0], model_size, language)

    if not segments:
        raise TranscriptError(f"Whisper produced no speech segments for {video_id}.")
    return Transcript(
        video_id=video_id,
        language=language or detected or "unknown",
        segments=segments,
        source="whisper",
    )


# ---------------------------------------------------------------------------
# Public façade
# ---------------------------------------------------------------------------


def fetch_transcript(
    video: str,
    language: str = "",
    translate_to: str = "",
    prefer: str = "auto",
    model_size: str = "",
) -> Transcript:
    """Get a transcript.

    prefer: "auto" (api -> yt-dlp), "api", "ytdlp", or "whisper".
    """
    video_id = extract_video_id(video)
    lang = (language or DEFAULT_LANGUAGE).strip() or DEFAULT_LANGUAGE
    mode = (prefer or "auto").strip().lower()
    translate_to = (translate_to or "").strip()

    if mode not in ("auto", "api", "ytdlp", "whisper"):
        raise TranscriptError(f"Unknown prefer={mode!r}. Use auto | api | ytdlp | whisper.")

    if mode == "whisper":
        return transcribe_audio(video_id, model_size, lang)

    failures: list[str] = []
    if mode in ("auto", "api"):
        try:
            return _fetch_via_api(video_id, lang, translate_to)
        except Exception as exc:
            failures.append(f"youtube-transcript-api: {_brief(exc)}")
    if mode in ("auto", "ytdlp"):
        try:
            return _fetch_via_ytdlp(video_id, lang, translate_to)
        except Exception as exc:
            failures.append(f"yt-dlp: {_brief(exc)}")

    detail = " | ".join(failures) or "no backend attempted"
    raise TranscriptError(
        f"Could not retrieve a transcript for {video_id}. {detail}. "
        "Next steps: call list_transcript_languages, try a different `language`, "
        "or use the transcribe_audio tool (Whisper) for videos without captions."
    )


def list_transcript_languages(video: str) -> dict[str, Any]:
    """List every caption track available for a video."""
    video_id = extract_video_id(video)
    tracks: list[dict[str, Any]] = []
    backend = ""

    try:
        api, is_v1 = _api_instance()
        for item in _list_transcripts(api, is_v1, video_id):
            tracks.append(
                {
                    "language_code": _code(item),
                    "language": str(getattr(item, "language", "") or ""),
                    "is_generated": _generated(item),
                    "is_translatable": bool(getattr(item, "is_translatable", False)),
                    "translation_languages": _translation_codes(item),
                }
            )
        backend = "youtube-transcript-api"
    except Exception:
        try:
            info = _ytdlp_info(video_id)
            manual = set(info.get("subtitles") or {})
            automatic = info.get("automatic_captions") or {}
            for code in sorted(manual | set(automatic)):
                tracks.append(
                    {
                        "language_code": code,
                        "language": code,
                        "is_generated": code not in manual,
                        "is_translatable": False,
                        "translation_languages": [],
                    }
                )
            backend = "yt-dlp"
        except Exception as exc:
            raise TranscriptError(
                f"Could not list caption tracks for {video_id}: {_brief(exc)}"
            ) from exc

    return {
        "video_id": video_id,
        "url": video_url(video_id),
        "backend": backend,
        "count": len(tracks),
        "transcripts": tracks,
    }


def get_video_info(video: str) -> dict[str, Any]:
    """Metadata for a video (title, channel, duration, chapters, ...)."""
    video_id = extract_video_id(video)
    base = {"video_id": video_id, "url": video_url(video_id)}
    try:
        info = _ytdlp_info(video_id)
    except Exception:
        # Lightweight oEmbed fallback, no extra dependency and no YouTube scraping.
        endpoint = (
            "https://www.youtube.com/oembed?format=json&url="
            + urllib.parse.quote(video_url(video_id), safe="")
        )
        try:
            request = urllib.request.Request(endpoint, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(request, timeout=15) as response:
                data = json.loads(response.read().decode("utf-8", "replace"))
            base.update(
                {
                    "title": data.get("title", ""),
                    "channel": data.get("author_name", ""),
                    "thumbnail": data.get("thumbnail_url", ""),
                    "source": "oembed",
                }
            )
            return base
        except Exception as exc:
            base.update(
                {
                    "error": f"Metadata unavailable: {_brief(exc)}",
                    "hint": "Install yt-dlp for full metadata: python -m pip install -r requirements.txt",
                    "source": "none",
                }
            )
            return base

    duration = float(info.get("duration") or 0)
    chapters = [
        {
            "title": c.get("title", ""),
            "start": c.get("start_time", 0),
            "end": c.get("end_time", 0),
        }
        for c in (info.get("chapters") or [])
    ]
    description = str(info.get("description") or "")
    base.update(
        {
            "title": info.get("title", ""),
            "channel": info.get("channel") or info.get("uploader", ""),
            "channel_url": info.get("channel_url", ""),
            "duration_seconds": duration,
            "duration_human": _human_duration(duration),
            "upload_date": info.get("upload_date", ""),
            "view_count": info.get("view_count"),
            "like_count": info.get("like_count"),
            "thumbnail": info.get("thumbnail", ""),
            "tags": (info.get("tags") or [])[:25],
            "chapters": chapters,
            "description": description[:2000],
            "is_live": bool(info.get("is_live")),
            "source": "yt-dlp",
        }
    )
    return base


def _human_duration(seconds: float) -> str:
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"
