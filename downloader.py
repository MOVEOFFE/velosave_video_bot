"""Asynchronous media downloader (MP4, MP3, thumbnails, quality probe, carousels)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp

import config

logger = logging.getLogger(__name__)

URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)
_TRAILING_URL_PUNCT = ".,;!?)]}>\"'"
LONG_YOUTUBE_THRESHOLD_SEC = 300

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
class CarouselItem:
    """Single photo or video slide in a carousel post."""

    file_path: str
    media_type: str = "photo"
    width: int | None = None
    height: int | None = None
    duration: int | None = None


@dataclass
class QualityOption:
    """Selectable quality tier for long YouTube videos."""

    height: int
    est_size_mb: float | None = None


@dataclass
class VideoProbeResult:
    """Metadata probe result for deciding whether to show quality buttons."""

    is_long: bool
    title: str | None = None
    duration: int | None = None
    qualities: list[QualityOption] | None = None


@dataclass
class DownloadResult:
    """Result of a video, audio, or carousel download operation."""

    success: bool
    file_path: str | None = None
    thumbnail_path: str | None = None
    title: str | None = None
    uploader: str | None = None
    width: int | None = None
    height: int | None = None
    duration: int | None = None
    error_key: str | None = None
    file_size_mb: float | None = None
    is_carousel: bool = False
    carousel_items: list[CarouselItem] | None = None
    audio_path: str | None = None
    audio_title: str | None = None
    audio_uploader: str | None = None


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


def is_long_youtube_candidate(url: str) -> bool:
    """Return True if URL is a non-Shorts YouTube video that may be > 5 minutes."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not (
        host == "youtube.com"
        or host.endswith(".youtube.com")
        or host == "youtu.be"
    ):
        return False
    path = (parsed.path or "").lower()
    if path.startswith("/shorts/") or path.startswith("/clip/"):
        return False
    return True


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
    """Locate the downloaded media file inside output_dir, ignoring thumbnails."""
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

    ignored_suffixes = (".part", ".ytdl", ".jpg", ".jpeg", ".png", ".webp", ".json")
    candidates = [
        p
        for p in Path(output_dir).iterdir()
        if p.is_file() and not p.name.lower().endswith(ignored_suffixes)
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


def _prepare_telegram_thumbnail(video_path: str, output_dir: str) -> str | None:
    """Create a <=320px JPEG thumbnail (<200 KB) for Telegram video previews."""
    if not ensure_ffmpeg():
        return None

    thumb_out = os.path.join(output_dir, "_tg_thumb.jpg")
    cover_candidates = [
        p
        for p in Path(output_dir).iterdir()
        if p.is_file()
        and p.name != "_tg_thumb.jpg"
        and p.suffix.lower() in (".webp", ".jpg", ".jpeg", ".png")
    ]

    if cover_candidates:
        src = str(cover_candidates[0])
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-i",
                src,
                "-vf",
                "scale='min(320,iw)':'min(320,ih)':force_original_aspect_ratio=decrease",
                "-frames:v",
                "1",
                "-q:v",
                "5",
                thumb_out,
            ],
            timeout=15,
            check=False,
        )

    if not os.path.isfile(thumb_out) or os.path.getsize(thumb_out) == 0:
        for ts in ("00:00:01", "00:00:00"):
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-loglevel",
                    "error",
                    "-ss",
                    ts,
                    "-i",
                    video_path,
                    "-vf",
                    "scale='min(320,iw)':'min(320,ih)':force_original_aspect_ratio=decrease",
                    "-frames:v",
                    "1",
                    "-q:v",
                    "5",
                    thumb_out,
                ],
                timeout=15,
                check=False,
            )
            if os.path.isfile(thumb_out) and os.path.getsize(thumb_out) > 0:
                break

    if not os.path.isfile(thumb_out) or os.path.getsize(thumb_out) == 0:
        return None

    if os.path.getsize(thumb_out) >= 200 * 1024:
        re_out = os.path.join(output_dir, "_tg_thumb_q10.jpg")
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-i",
                thumb_out,
                "-q:v",
                "10",
                re_out,
            ],
            timeout=10,
            check=False,
        )
        if os.path.isfile(re_out) and 0 < os.path.getsize(re_out) < 200 * 1024:
            return re_out
        return None

    return thumb_out


def _probe_youtube_sync(url: str) -> VideoProbeResult:
    """Probe YouTube video duration and available quality tiers without downloading."""
    opts = {
        "skip_download": True,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 15,
        "source_address": "0.0.0.0",
    }
    if (
        config.COOKIES_FILE
        and os.path.isfile(config.COOKIES_FILE)
        and os.path.getsize(config.COOKIES_FILE) > 0
    ):
        opts["cookiefile"] = config.COOKIES_FILE

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        logger.debug("YouTube probe failed for %s: %s", url, exc)
        return VideoProbeResult(is_long=False)

    if not isinstance(info, dict) or info.get("is_live"):
        return VideoProbeResult(is_long=False)

    duration = _to_int(info.get("duration"))
    title = info.get("title")
    if not duration or duration <= LONG_YOUTUBE_THRESHOLD_SEC:
        return VideoProbeResult(is_long=False, title=title, duration=duration)

    formats = info.get("formats") or []
    audio_sizes = [
        f.get("filesize") or f.get("filesize_approx")
        for f in formats
        if f.get("vcodec") == "none"
        and f.get("acodec") not in (None, "none")
        and f.get("ext") == "m4a"
        and (f.get("filesize") or f.get("filesize_approx"))
    ]
    audio_bytes = min(audio_sizes) if audio_sizes else duration * 16000

    options: list[QualityOption] = []
    limit_mb = config.MAX_FILE_SIZE_MB
    for target_h in (360, 480, 720, 1080):
        matching = []
        for f in formats:
            if f.get("vcodec") in (None, "none"):
                continue
            w = f.get("width") or 0
            h = f.get("height") or 0
            res = min(w, h) if (w and h) else h
            if not res:
                continue
            if abs(res - target_h) <= 40:
                matching.append(f)

        if not matching:
            continue

        matching.sort(
            key=lambda f: (
                1 if f.get("ext") == "mp4" else 0,
                1 if (f.get("fps") or 30) <= 30 else 0,
                1 if str(f.get("vcodec", "")).startswith("avc1") else 0,
            ),
            reverse=True,
        )
        best = matching[0]
        v_bytes = best.get("filesize") or best.get("filesize_approx")
        est_mb = round((v_bytes + audio_bytes) / (1024 * 1024), 1) if v_bytes else None
        if est_mb is None or est_mb <= limit_mb:
            options.append(QualityOption(height=target_h, est_size_mb=est_mb))

    if not options:
        options = [QualityOption(height=360), QualityOption(height=720)]

    return VideoProbeResult(
        is_long=True,
        title=title,
        duration=duration,
        qualities=options,
    )


async def probe_youtube_video(url: str) -> VideoProbeResult:
    """Asynchronously probe YouTube video metadata."""
    return await asyncio.to_thread(_probe_youtube_sync, url)


def _download_http_file(url: str, dest_path: str, referer: str | None = None) -> bool:
    """Download a direct HTTP media URL to disk."""
    headers = {"User-Agent": "Mozilla/5.0"}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            with open(dest_path, "wb") as out:
                shutil.copyfileobj(resp, out)
        return os.path.isfile(dest_path) and os.path.getsize(dest_path) > 0
    except Exception as exc:
        logger.warning("HTTP download failed for %s: %s", url, exc)
        return False


def _download_tiktok_tikwm(
    url: str, output_dir: str, audio_only: bool = False
) -> DownloadResult:
    """Download TikTok photo slideshows, audio, or fallback videos via tikwm API."""
    body = urllib.parse.urlencode({"url": url, "hd": "1"}).encode("utf-8")
    req = urllib.request.Request(
        "https://www.tikwm.com/api/",
        data=body,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        logger.warning("tikwm API request failed for %s: %s", url, exc)
        return DownloadResult(success=False, error_key="download_error")

    if not isinstance(payload, dict) or payload.get("code") != 0:
        return DownloadResult(success=False, error_key="download_error")

    data = payload.get("data") or {}
    music_url = data.get("music")
    music_info = data.get("music_info") or {}
    music_title = music_info.get("title") or data.get("title")
    music_author = music_info.get("author") or (data.get("author") or {}).get("nickname")

    if audio_only:
        if not music_url:
            return DownloadResult(success=False, error_key="download_error")
        mp3_path = os.path.join(output_dir, "tiktok_audio.mp3")
        if not _download_http_file(music_url, mp3_path):
            return DownloadResult(success=False, error_key="download_error")
        size_mb = os.path.getsize(mp3_path) / (1024 * 1024)
        if size_mb > config.MAX_FILE_SIZE_MB:
            return DownloadResult(
                success=False, error_key="too_large", file_size_mb=size_mb
            )
        return DownloadResult(
            success=True,
            file_path=mp3_path,
            title=music_title,
            uploader=music_author,
            file_size_mb=size_mb,
        )

    images = data.get("images")
    if isinstance(images, list) and images:
        items: list[CarouselItem] = []
        for idx, img_url in enumerate(images[:30], start=1):
            slide_path = os.path.join(output_dir, f"slide_{idx:02d}.jpg")
            if _download_http_file(img_url, slide_path):
                items.append(CarouselItem(file_path=slide_path, media_type="photo"))
        if not items:
            return DownloadResult(success=False, error_key="download_error")

        audio_path = None
        if music_url:
            candidate_mp3 = os.path.join(output_dir, "slideshow_audio.mp3")
            if _download_http_file(music_url, candidate_mp3):
                if (
                    os.path.getsize(candidate_mp3) / (1024 * 1024)
                    <= config.MAX_FILE_SIZE_MB
                ):
                    audio_path = candidate_mp3

        return DownloadResult(
            success=True,
            is_carousel=True,
            carousel_items=items,
            audio_path=audio_path,
            audio_title=music_title,
            audio_uploader=music_author,
            title=data.get("title"),
        )

    video_url = data.get("hdplay") or data.get("play")
    if not video_url:
        return DownloadResult(success=False, error_key="download_error")

    video_path = os.path.join(output_dir, "tiktok_video.mp4")
    if not _download_http_file(video_url, video_path):
        return DownloadResult(success=False, error_key="download_error")

    size_mb = os.path.getsize(video_path) / (1024 * 1024)
    if size_mb > config.MAX_FILE_SIZE_MB:
        return DownloadResult(
            success=False, error_key="too_large", file_size_mb=size_mb
        )

    thumb_path = _prepare_telegram_thumbnail(video_path, output_dir)
    return DownloadResult(
        success=True,
        file_path=video_path,
        thumbnail_path=thumb_path,
        title=data.get("title"),
        uploader=(data.get("author") or {}).get("nickname"),
        duration=_to_int(data.get("duration")),
        file_size_mb=size_mb,
    )


def _download_instagram_carousel(url: str, output_dir: str) -> DownloadResult:
    """Download Instagram single-photo or multi-slide photo/video carousel posts."""
    opts = _base_ydl_opts(output_dir)
    opts["noplaylist"] = False
    opts["ignore_no_formats_error"] = True
    opts["skip_download"] = True

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        logger.warning("Instagram carousel probe failed for %s: %s", url, exc)
        return DownloadResult(success=False, error_key=_classify_download_error(exc))
    except Exception:
        logger.exception("Unexpected error probing Instagram carousel %s", url)
        return DownloadResult(success=False, error_key="download_error")

    if not isinstance(info, dict):
        return DownloadResult(success=False, error_key="download_error")

    entries = (
        list(info.get("entries") or [])
        if info.get("_type") == "playlist"
        else [info]
    )
    if not entries:
        return DownloadResult(success=False, error_key="download_error")

    items: list[CarouselItem] = []
    for idx, entry in enumerate(entries[:20], start=1):
        if not isinstance(entry, dict):
            continue
        if entry.get("formats"):
            slide_opts = _base_ydl_opts(output_dir)
            slide_opts["outtmpl"] = os.path.join(
                output_dir, f"ig_slide_{idx:02d}.%(ext)s"
            )
            slide_opts["format"] = "best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best"
            slide_opts["merge_output_format"] = "mp4"
            slide_url = entry.get("webpage_url") or entry.get("url") or url
            try:
                with yt_dlp.YoutubeDL(slide_opts) as ydl:
                    s_info = ydl.extract_info(slide_url, download=True)
                    if isinstance(s_info, dict):
                        fpath = _resolve_downloaded_file(
                            ydl, s_info, output_dir, preferred_ext="mp4"
                        )
                        if fpath and os.path.isfile(fpath):
                            items.append(
                                CarouselItem(
                                    file_path=fpath,
                                    media_type="video",
                                    width=_to_int(s_info.get("width")),
                                    height=_to_int(s_info.get("height")),
                                    duration=_to_int(s_info.get("duration")),
                                )
                            )
                            continue
            except Exception as exc:
                logger.debug("IG video slide %d failed: %s", idx, exc)

        thumb_url = entry.get("thumbnail")
        if not thumb_url and isinstance(entry.get("thumbnails"), list) and entry["thumbnails"]:
            thumb_url = entry["thumbnails"][-1].get("url")
        if thumb_url:
            img_path = os.path.join(output_dir, f"ig_slide_{idx:02d}.jpg")
            if _download_http_file(thumb_url, img_path, referer="https://www.instagram.com/"):
                items.append(CarouselItem(file_path=img_path, media_type="photo"))

    if not items:
        return DownloadResult(success=False, error_key="download_error")

    if len(items) == 1 and items[0].media_type == "video":
        v = items[0]
        size_mb = os.path.getsize(v.file_path) / (1024 * 1024)
        if size_mb > config.MAX_FILE_SIZE_MB:
            return DownloadResult(
                success=False, error_key="too_large", file_size_mb=size_mb
            )
        return DownloadResult(
            success=True,
            file_path=v.file_path,
            thumbnail_path=_prepare_telegram_thumbnail(v.file_path, output_dir),
            width=v.width,
            height=v.height,
            duration=v.duration,
            file_size_mb=size_mb,
        )

    return DownloadResult(
        success=True,
        is_carousel=True,
        carousel_items=items,
        title=info.get("title"),
    )


def _download_video_sync(
    url: str, output_dir: str, max_height: int = 720
) -> DownloadResult:
    """Synchronous video download worker executed in a thread."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()

    if "tiktok.com" in host and "/photo/" in path:
        return _download_tiktok_tikwm(url, output_dir)
    if "instagram.com" in host and path.startswith("/p/"):
        return _download_instagram_carousel(url, output_dir)

    has_ffmpeg = ensure_ffmpeg()
    ydl_opts = _base_ydl_opts(output_dir)
    limit = config.MAX_FILE_SIZE_MB

    ydl_opts["progress_hooks"] = [_make_size_guard_hook(limit)]
    ydl_opts["writethumbnail"] = True

    if has_ffmpeg:
        ydl_opts["format_sort"] = [
            f"res:{max_height}",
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
        ydl_opts["postprocessor_args"] = {"merger": ["-movflags", "+faststart"]}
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
        if "tiktok.com" in host:
            tikwm_res = _download_tiktok_tikwm(url, output_dir)
            if tikwm_res.success:
                return tikwm_res
        if "instagram.com" in host and "there is no video in this post" in str(exc).lower():
            return _download_instagram_carousel(url, output_dir)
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

    thumb_path = _prepare_telegram_thumbnail(file_path, output_dir)
    return DownloadResult(
        success=True,
        file_path=file_path,
        thumbnail_path=thumb_path,
        title=info.get("title"),
        uploader=info.get("uploader") or info.get("channel"),
        width=_to_int(info.get("width")),
        height=_to_int(info.get("height")),
        duration=_to_int(info.get("duration")),
        file_size_mb=size_mb,
    )


def _download_audio_sync(url: str, output_dir: str) -> DownloadResult:
    """Synchronous MP3 audio extraction worker executed in a thread."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()

    if "tiktok.com" in host and "/photo/" in path:
        return _download_tiktok_tikwm(url, output_dir, audio_only=True)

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
        if "tiktok.com" in host:
            tikwm_res = _download_tiktok_tikwm(url, output_dir, audio_only=True)
            if tikwm_res.success:
                return tikwm_res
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


async def download_video(
    url: str, output_dir: str, max_height: int = 720
) -> DownloadResult:
    """Asynchronously download a video (MP4) into output_dir."""
    return await asyncio.to_thread(_download_video_sync, url, output_dir, max_height)


async def download_audio(url: str, output_dir: str) -> DownloadResult:
    """Asynchronously extract MP3 audio into output_dir."""
    return await asyncio.to_thread(_download_audio_sync, url, output_dir)
