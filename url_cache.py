"""Bounded in-memory caches for callback tokens and Telegram file_id reuse."""

from __future__ import annotations

import secrets
from collections import OrderedDict
from dataclasses import dataclass


class UrlCache:
    """FIFO-evicting OrderedDict cache for Telegram 64-byte callback_data limits."""

    def __init__(self, max_size: int = 2000) -> None:
        if max_size <= 0:
            raise ValueError("max_size must be positive")
        self.max_size = max_size
        self._cache: OrderedDict[str, str] = OrderedDict()

    def put(self, url: str) -> str:
        """Store URL and return a short unique token."""
        token = secrets.token_urlsafe(6)
        while token in self._cache:
            token = secrets.token_urlsafe(6)
        self._cache[token] = url
        if len(self._cache) > self.max_size:
            self._cache.popitem(last=False)
        return token

    def get(self, token: str) -> str | None:
        """Return URL for token, or None if missing/evicted."""
        return self._cache.get(token)

    def __len__(self) -> int:
        return len(self._cache)


@dataclass
class CachedVideo:
    """Cached Telegram video file_id and metadata."""

    file_id: str
    width: int | None = None
    height: int | None = None
    duration: int | None = None


@dataclass
class CachedAudio:
    """Cached Telegram audio file_id and metadata."""

    file_id: str
    title: str | None = None
    uploader: str | None = None
    duration: int | None = None


class MediaCache:
    """FIFO-evicting cache mapping normalized URLs to Telegram file_ids."""

    def __init__(self, max_size: int = 2000) -> None:
        if max_size <= 0:
            raise ValueError("max_size must be positive")
        self.max_size = max_size
        self._videos: OrderedDict[str, CachedVideo] = OrderedDict()
        self._audios: OrderedDict[str, CachedAudio] = OrderedDict()

    def get_video(self, url: str) -> CachedVideo | None:
        return self._videos.get(url)

    def put_video(self, url: str, item: CachedVideo) -> None:
        self._videos[url] = item
        self._videos.move_to_end(url)
        if len(self._videos) > self.max_size:
            self._videos.popitem(last=False)

    def get_audio(self, url: str) -> CachedAudio | None:
        return self._audios.get(url)

    def put_audio(self, url: str, item: CachedAudio) -> None:
        self._audios[url] = item
        self._audios.move_to_end(url)
        if len(self._audios) > self.max_size:
            self._audios.popitem(last=False)

    def __len__(self) -> int:
        return len(self._videos) + len(self._audios)


url_cache = UrlCache(max_size=2000)
media_cache = MediaCache(max_size=2000)
