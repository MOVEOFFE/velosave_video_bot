"""Asynchronous media downloader (MP4 video & MP3 audio) powered by yt-dlp."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp

import config

logger = logging.getLogger(__name__)

URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)
_TRAILING_URL_PUNCT = ".,;!?)]}>\"'"

SUPPORTED_GROUP_DOMAINS: tuple[str, ...] = (
    "tiktok.com",
    "vm.tiktok.com",
    "vt.tiktok.com",
    "instagram.com",
    "youtube.com",
    "youtu.be",
    "pin.it",
    "pinterest.com",
    "vk.com",
    "vkvideo.ru",
    "x.com",
    "twitter.com",
)


class _FileTooLargeEarlyError(Exception):
    """Raised in progress hook when a file is known to exceed MAX_FILE_SIZE_MB."""

    def __init__(self, size_mb: float) -> None:
        super().__init__(f"File too large: {size_mb:.1f} MB")
        self.size_mb = size_mb


@dataclass
class DownloadResult:
    """Result of a video or audio download operation."""

    success: bool
    file_path: str | None = None
    title: str | None = None
    uploader: str | None = None
    width: int | None = None
    height: int | None = None
    duration: int | None = None
    error_key: str | None = None
    file_size_mb: float | None = None


def extract_url(text: str | None) -> str | None:
    """Extract the first HTTP(S) URL from text, stripping trailing punctuation."""
    if not text:
        return None
    match = URL_PATTERN.search(text)
    if not match:
        return None
    url = match.group(0).rstrip(_TRAILING_URL_PUNCT)
    return url or None


def normalize_url(url: str) -> str:
    """Normalize Instagram reel/post URLs by stripping tracking query parameters."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return url

    host = (parsed.hostname or "").lower().rstrip(".")
    if host == "instagram.com" or host.endswith(".instagram.com"):
        path = parsed.path or ""
        if path.startswith("/reels/"):
            path = "/reel/" + path[len("/reels/") :]
        if any(path.startswith(prefix) for prefix in ("/reel/", "/p/", "/tv/")):
            if not path.endswith("/"):
                path += "/"
            return f"https://www.instagram.com{path}"
    return url


def is_supported_group_url(url: str) -> bool:
    """Return True if the URL's hostname matches a supported group domain."""
    try:
        host = (urlparse(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    if not host:
        return False
    return any(
        host == domain or host.endswith(f".{domain}")
        for domain in SUPPORTED_GROUP_DOMAINS
    )


def ensure_ffmpeg() -> bool:
    """Ensure ffmpeg is available in PATH (falling back to static_ffmpeg if installed)."""
    if shutil.which("ffmpeg"):
        return True
    try:
        import static_ffmpeg  # type: ignore

        static_ffmpeg.add_paths()
    except Exception:
        return False
    return bool(shutil.which("ffmpeg"))


def _resolve_downloaded_file(
    ydl: yt_dlp.YoutubeDL,
    info: dict,
    output_dir: str,
    preferred_ext: str | None = None,
) -> str | None:
    """Locate the downloaded media file inside output_dir."""
    requested = info.get("requested_downloads")
    if isinstance(requested, list):
        for item in requested:
            filepath = item.get("filepath") if isinstance(item, dict) else None
            if filepath and os.path.isfile(filepath):
                return filepath

    prepared = ydl.prepare_filename(info)
    if preferred_ext:
        ext_candidate = str(Path(prepared).with_suffix(f".{preferred_ext}"))
        if os.path.isfile(ext_candidate):
            return ext_candidate

    if os.path.isfile(prepared):
        return prepared

    candidates = [
        p
        for p in Path(output_dir).iterdir()
        if p.is_file() and not p.name.endswith(".part")
    ]
    if candidates:
        candidates.sort(key=lambda p: p.stat().st_size, reverse=True)
        return str(candidates[0])
    return None


def _base_ydl_opts(output_dir: str) -> dict:
    """Build common yt-dlp options tuned for IPv4 speed and reliability."""
    opts: dict = {
        "outtmpl": os.path.join(output_dir, "%(id)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "windowsfilenames": True,
        "socket_timeout": 20,
        "retries": 3,
        "fragment_retries": 3,
        "concurrent_fragment_downloads": 8,
        "http_chunk_size": 10485760,
        "source_address": "0.0.0.0",
    }
    if (
        config.COOKIES_FILE
        and os.path.isfile(config.COOKIES_FILE)
        and os.path.getsize(config.COOKIES_FILE) > 0
    ):
        opts["cookiefile"] = config.COOKIES_FILE
    elif config.COOKIES_FROM_BROWSER:
        opts["cookiesfrombrowser"] = (config.COOKIES_FROM_BROWSER,)
    return opts


def _to_int(value: object) -> int | None:
    """Convert numeric metadata to int if valid."""
    if isinstance(value, (int, float)) and value > 0:
        return int(round(value))
    return None


def _classify_download_error(exc: Exception) -> str:
    """Map yt-dlp error messages to localized error keys."""
    msg = str(exc).lower()
    if any(
        marker in msg
        for marker in (
            "login required",
            "rate-limit",
            "not granting access",
            "sign in to confirm",
            "private video",
            "private account",
            "age-restricted",
            "content isn't available",
        )
    ):
        return "auth_or_private"
    if "larger than max-filesize" in msg:
        return "too_large"
    return "download_error"


def _make_size_guard_hook(limit_mb: int):
    """Abort download early if a single stream already exceeds limit_mb."""
    limit_bytes = limit_mb * 1024 * 1024

    def _hook(d: dict) -> None:
        if d.get("status") != "downloading":
            return
        total = d.get("total_bytes")
        if isinstance(total, (int, float)) and total > limit_bytes:
            raise _FileTooLargeEarlyError(total / (1024 * 1024))

    return _hook


def _download_video_sync(url: str, output_dir: str) -> DownloadResult:
    """Synchronous video download worker executed in a thread."""
    has_ffmpeg = ensure_ffmpeg()
    ydl_opts = _base_ydl_opts(output_dir)
    limit = config.MAX_FILE_SIZE_MB

    ydl_opts["progress_hooks"] = [_make_size_guard_hook(limit)]

    if has_ffmpeg:
        ydl_opts["format_sort"] = [
            "res:720",
            "fps:30",
            "vcodec:h264",
            "acodec:aac",
            "ext:mp4:m4a",
        ]
        if limit > 100:
            v_limit = max(100, limit - 100)
            ydl_opts["format"] = (
                "best[ext=mp4][filesize<800M]/"
                "best[ext=mp4][filesize_approx<800M]/"
                "bestvideo[ext=mp4][filesize<700M]+bestaudio[ext=m4a][filesize<100M]/"
                "bestvideo[ext=mp4][filesize_approx<700M]+bestaudio[ext=m4a][filesize_approx<100M]/"
                f"bestvideo[ext=mp4][filesize<{v_limit}M]+bestaudio[ext=m4a][filesize<100M]/"
                "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
            )
        else:
            tier1_v = max(5, limit - 9)
            tier2_v = max(5, limit - 15)
            ydl_opts["format"] = (
                f"best[ext=mp4][filesize<{limit}M]/"
                f"best[ext=mp4][filesize_approx<{limit}M]/"
                f"bestvideo[ext=mp4][filesize<{tier1_v}M]+bestaudio[ext=m4a][filesize<9M]/"
                f"bestvideo[ext=mp4][filesize<{tier2_v}M]+bestaudio[ext=m4a][filesize<15M]/"
                f"bestvideo[ext=mp4][filesize_approx<{tier1_v}M]+bestaudio[ext=m4a][filesize_approx<9M]/"
                f"bestvideo[ext=mp4][filesize_approx<{tier2_v}M]+bestaudio[ext=m4a][filesize_approx<15M]/"
                f"bestvideo[filesize<{tier2_v}M]+bestaudio[filesize<15M]/"
                "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
            )
        ydl_opts["merge_output_format"] = "mp4"
    else:
        ydl_opts["format"] = f"best[ext=mp4][filesize<{limit}M]/best[ext=mp4]/best"

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if not isinstance(info, dict):
                return DownloadResult(success=False, error_key="download_error")
            file_path = _resolve_downloaded_file(ydl, info, output_dir, preferred_ext="mp4")
    except _FileTooLargeEarlyError as exc:
        logger.info("Aborted oversized video early (%.1f MB > %d MB) for %s", exc.size_mb, limit, url)
        return DownloadResult(
            success=False,
            error_key="too_large",
            file_size_mb=exc.size_mb,
        )
    except yt_dlp.utils.DownloadError as exc:
        logger.warning("yt-dlp video download failed for %s: %s", url, exc)
        return DownloadResult(success=False, error_key=_classify_download_error(exc))
    except Exception:
        logger.exception("Unexpected error downloading video from %s", url)
        return DownloadResult(success=False, error_key="download_error")

    if not file_path or not os.path.isfile(file_path):
        return DownloadResult(success=False, error_key="download_error")

    size_mb = os.path.getsize(file_path) / (1024 * 1024)
    if size_mb > config.MAX_FILE_SIZE_MB:
        return DownloadResult(
            success=False,
            error_key="too_large",
            file_size_mb=size_mb,
        )

    return DownloadResult(
        success=True,
        file_path=file_path,
        title=info.get("title"),
        uploader=info.get("uploader") or info.get("channel"),
        width=_to_int(info.get("width")),
        height=_to_int(info.get("height")),
        duration=_to_int(info.get("duration")),
        file_size_mb=size_mb,
    )


def _download_audio_sync(url: str, output_dir: str) -> DownloadResult:
    """Synchronous MP3 audio extraction worker executed in a thread."""
    if not ensure_ffmpeg():
        logger.error("FFmpeg not found; cannot extract MP3 audio.")
        return DownloadResult(success=False, error_key="ffmpeg_missing_audio")

    ydl_opts = _base_ydl_opts(output_dir)
    ydl_opts["format"] = "bestaudio/best"
    ydl_opts["postprocessors"] = [
        {
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }
    ]

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if not isinstance(info, dict):
                return DownloadResult(success=False, error_key="download_error")
            file_path = _resolve_downloaded_file(ydl, info, output_dir, preferred_ext="mp3")
    except yt_dlp.utils.DownloadError as exc:
        logger.warning("yt-dlp audio download failed for %s: %s", url, exc)
        return DownloadResult(success=False, error_key=_classify_download_error(exc))
    except Exception:
        logger.exception("Unexpected error downloading audio from %s", url)
        return DownloadResult(success=False, error_key="download_error")

    if not file_path or not os.path.isfile(file_path):
        return DownloadResult(success=False, error_key="download_error")

    size_mb = os.path.getsize(file_path) / (1024 * 1024)
    if size_mb > config.MAX_FILE_SIZE_MB:
        return DownloadResult(
            success=False,
            error_key="too_large",
            file_size_mb=size_mb,
        )

    return DownloadResult(
        success=True,
        file_path=file_path,
        title=info.get("track") or info.get("title"),
        uploader=info.get("artist") or info.get("uploader") or info.get("channel"),
        duration=_to_int(info.get("duration")),
        file_size_mb=size_mb,
    )


async def download_video(url: str, output_dir: str) -> DownloadResult:
    """Asynchronously download a video (MP4) into output_dir."""
    return await asyncio.to_thread(_download_video_sync, url, output_dir)


async def download_audio(url: str, output_dir: str) -> DownloadResult:
    """Asynchronously extract MP3 audio into output_dir."""
    return await asyncio.to_thread(_download_audio_sync, url, output_dir)
