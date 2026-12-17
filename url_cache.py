"""Bounded in-memory + SQLite-backed caches for callback tokens and Telegram file_ids."""

from __future__ import annotations

import secrets
from collections import OrderedDict
from dataclasses import dataclass

from database import db


class UrlCache:
    """FIFO-evicting OrderedDict cache with optional SQLite persistence."""

    def __init__(self, max_size: int = 2000, use_db: bool = False) -> None:
        if max_size <= 0:
            raise ValueError("max_size must be positive")
        self.max_size = max_size
        self.use_db = use_db
        self._cache: OrderedDict[str, str] = OrderedDict()

    def put(self, url: str) -> str:
        """Store URL and return a short unique token."""
        token = secrets.token_urlsafe(6)
        while token in self._cache:
            token = secrets.token_urlsafe(6)
        self._cache[token] = url
        if len(self._cache) > self.max_size:
            self._cache.popitem(last=False)
        if self.use_db:
            db.put_url_token(token, url, max_size=self.max_size)
        return token

    def get(self, token: str) -> str | None:
        """Return URL for token, or None if missing/evicted."""
        val = self._cache.get(token)
        if val is not None:
            return val
        if self.use_db:
            val = db.get_url_token(token)
            if val is not None:
                self._cache[token] = val
            return val
        return None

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
    """FIFO-evicting cache mapping normalized URLs (+ quality) to Telegram file_ids."""

    def __init__(self, max_size: int = 2000, use_db: bool = False) -> None:
        if max_size <= 0:
            raise ValueError("max_size must be positive")
        self.max_size = max_size
        self.use_db = use_db
        self._videos: OrderedDict[str, CachedVideo] = OrderedDict()
        self._audios: OrderedDict[str, CachedAudio] = OrderedDict()

    @staticmethod
    def _video_key(url: str, quality: int | str) -> str:
        return f"v:{quality}:{url}"

    @staticmethod
    def _audio_key(url: str) -> str:
        return f"a:{url}"

    def get_video(self, url: str, quality: int | str = "default") -> CachedVideo | None:
        key = self._video_key(url, quality)
        item = self._videos.get(key)
        if item is not None:
            return item
        if self.use_db:
            row = db.get_cached_video(key)
            if row:
                item = CachedVideo(
                    file_id=row["file_id"],
                    width=row["width"],
                    height=row["height"],
                    duration=row["duration"],
                )
                self._videos[key] = item
                return item
        return None

    def put_video(
        self, url: str, item: CachedVideo, quality: int | str = "default"
    ) -> None:
        key = self._video_key(url, quality)
        self._videos[key] = item
        self._videos.move_to_end(key)
        if len(self._videos) > self.max_size:
            self._videos.popitem(last=False)
        if self.use_db:
            db.put_cached_video(
                key, item.file_id, item.width, item.height, item.duration
            )

    def get_audio(self, url: str) -> CachedAudio | None:
        key = self._audio_key(url)
        item = self._audios.get(key)
        if item is not None:
            return item
        if self.use_db:
            row = db.get_cached_audio(key)
            if row:
                item = CachedAudio(
                    file_id=row["file_id"],
                    title=row["title"],
                    uploader=row["uploader"],
                    duration=row["duration"],
                )
                self._audios[key] = item
                return item
        return None

    def put_audio(self, url: str, item: CachedAudio) -> None:
        key = self._audio_key(url)
        self._audios[key] = item
        self._audios.move_to_end(key)
        if len(self._audios) > self.max_size:
            self._audios.popitem(last=False)
        if self.use_db:
            db.put_cached_audio(
                key, item.file_id, item.title, item.uploader, item.duration
            )

    def __len__(self) -> int:
        return len(self._videos) + len(self._audios)


url_cache = UrlCache(max_size=10000, use_db=True)
media_cache = MediaCache(max_size=5000, use_db=True)
