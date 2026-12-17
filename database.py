"""Persistent SQLite storage for users, stats, URL tokens, and file_id cache."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

import config


class Database:
    """Thread-safe SQLite database wrapper with WAL mode."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    first_name TEXT,
                    lang TEXT,
                    is_blocked INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    last_active_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS chats (
                    chat_id INTEGER PRIMARY KEY,
                    title TEXT,
                    created_at INTEGER NOT NULL,
                    last_active_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS downloads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    chat_id INTEGER,
                    media_type TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_downloads_created_at ON downloads(created_at);

                CREATE TABLE IF NOT EXISTS url_tokens (
                    token TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS media_cache (
                    cache_key TEXT PRIMARY KEY,
                    media_type TEXT NOT NULL,
                    file_id TEXT NOT NULL,
                    width INTEGER,
                    height INTEGER,
                    duration INTEGER,
                    title TEXT,
                    uploader TEXT,
                    created_at INTEGER NOT NULL
                );
                """
            )
            self._conn.commit()

    def upsert_user(
        self,
        user_id: int,
        username: str | None = None,
        first_name: str | None = None,
    ) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO users (user_id, username, first_name, is_blocked, created_at, last_active_at)
                VALUES (?, ?, ?, 0, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = COALESCE(excluded.username, users.username),
                    first_name = COALESCE(excluded.first_name, users.first_name),
                    is_blocked = 0,
                    last_active_at = excluded.last_active_at
                """,
                (user_id, username, first_name, now, now),
            )
            self._conn.commit()

    def upsert_chat(self, chat_id: int, title: str | None = None) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO chats (chat_id, title, created_at, last_active_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    title = COALESCE(excluded.title, chats.title),
                    last_active_at = excluded.last_active_at
                """,
                (chat_id, title, now, now),
            )
            self._conn.commit()

    def get_user_lang(self, user_id: int) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT lang FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()
            return row["lang"] if row and row["lang"] else None

    def set_user_lang(self, user_id: int, lang: str) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO users (user_id, lang, is_blocked, created_at, last_active_at)
                VALUES (?, ?, 0, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    lang = excluded.lang,
                    last_active_at = excluded.last_active_at
                """,
                (user_id, lang, now, now),
            )
            self._conn.commit()

    def mark_user_blocked(self, user_id: int, blocked: bool = True) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE users SET is_blocked = ? WHERE user_id = ?",
                (1 if blocked else 0, user_id),
            )
            self._conn.commit()

    def get_active_user_ids(self) -> list[int]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT user_id FROM users WHERE is_blocked = 0"
            ).fetchall()
            return [int(r["user_id"]) for r in rows]

    def log_download(
        self,
        user_id: int | None,
        chat_id: int | None,
        media_type: str,
    ) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                "INSERT INTO downloads (user_id, chat_id, media_type, created_at) VALUES (?, ?, ?, ?)",
                (user_id, chat_id, media_type, now),
            )
            self._conn.commit()

    def get_stats(self) -> dict[str, int]:
        now = int(time.time())
        day_ago = now - 86400
        week_ago = now - 7 * 86400
        with self._lock:
            users_total = self._conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            users_24h = self._conn.execute(
                "SELECT COUNT(*) FROM users WHERE last_active_at >= ?", (day_ago,)
            ).fetchone()[0]
            users_7d = self._conn.execute(
                "SELECT COUNT(*) FROM users WHERE last_active_at >= ?", (week_ago,)
            ).fetchone()[0]
            groups_total = self._conn.execute("SELECT COUNT(*) FROM chats").fetchone()[0]

            videos_total = self._conn.execute(
                "SELECT COUNT(*) FROM downloads WHERE media_type = 'video'"
            ).fetchone()[0]
            videos_24h = self._conn.execute(
                "SELECT COUNT(*) FROM downloads WHERE media_type = 'video' AND created_at >= ?",
                (day_ago,),
            ).fetchone()[0]
            carousels_total = self._conn.execute(
                "SELECT COUNT(*) FROM downloads WHERE media_type = 'carousel'"
            ).fetchone()[0]
            audios_total = self._conn.execute(
                "SELECT COUNT(*) FROM downloads WHERE media_type = 'audio'"
            ).fetchone()[0]
            audios_24h = self._conn.execute(
                "SELECT COUNT(*) FROM downloads WHERE media_type = 'audio' AND created_at >= ?",
                (day_ago,),
            ).fetchone()[0]
            errors_total = self._conn.execute(
                "SELECT COUNT(*) FROM downloads WHERE media_type = 'error'"
            ).fetchone()[0]

            cached_media_total = self._conn.execute(
                "SELECT COUNT(*) FROM media_cache"
            ).fetchone()[0]
            cached_urls_total = self._conn.execute(
                "SELECT COUNT(*) FROM url_tokens"
            ).fetchone()[0]

        return {
            "users_total": int(users_total),
            "users_24h": int(users_24h),
            "users_7d": int(users_7d),
            "groups_total": int(groups_total),
            "videos_total": int(videos_total),
            "videos_24h": int(videos_24h),
            "carousels_total": int(carousels_total),
            "audios_total": int(audios_total),
            "audios_24h": int(audios_24h),
            "errors_total": int(errors_total),
            "cached_media_total": int(cached_media_total),
            "cached_urls_total": int(cached_urls_total),
        }

    def put_url_token(self, token: str, url: str, max_size: int = 10000) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO url_tokens (token, url, created_at) VALUES (?, ?, ?)",
                (token, url, now),
            )
            self._conn.execute(
                """
                DELETE FROM url_tokens WHERE token IN (
                    SELECT token FROM url_tokens ORDER BY created_at DESC LIMIT -1 OFFSET ?
                )
                """,
                (max_size,),
            )
            self._conn.commit()

    def get_url_token(self, token: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT url FROM url_tokens WHERE token = ?", (token,)
            ).fetchone()
            return str(row["url"]) if row else None

    def put_cached_video(
        self,
        cache_key: str,
        file_id: str,
        width: int | None,
        height: int | None,
        duration: int | None,
    ) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO media_cache
                (cache_key, media_type, file_id, width, height, duration, created_at)
                VALUES (?, 'video', ?, ?, ?, ?, ?)
                """,
                (cache_key, file_id, width, height, duration, now),
            )
            self._conn.commit()

    def get_cached_video(self, cache_key: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT file_id, width, height, duration FROM media_cache WHERE cache_key = ? AND media_type = 'video'",
                (cache_key,),
            ).fetchone()
            return dict(row) if row else None

    def put_cached_audio(
        self,
        cache_key: str,
        file_id: str,
        title: str | None,
        uploader: str | None,
        duration: int | None,
    ) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO media_cache
                (cache_key, media_type, file_id, title, uploader, duration, created_at)
                VALUES (?, 'audio', ?, ?, ?, ?, ?)
                """,
                (cache_key, file_id, title, uploader, duration, now),
            )
            self._conn.commit()

    def get_cached_audio(self, cache_key: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT file_id, title, uploader, duration FROM media_cache WHERE cache_key = ? AND media_type = 'audio'",
                (cache_key,),
            ).fetchone()
            return dict(row) if row else None

    def close(self) -> None:
        with self._lock:
            self._conn.close()


db = Database(config.DATA_DIR / "bot.db")
