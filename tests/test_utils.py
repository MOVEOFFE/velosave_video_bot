"""Unit tests for @velosave_video_bot utilities and downloader."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("BOT_TOKEN", "000000:test_token_for_unit_tests")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import downloader  # noqa: E402
import locales  # noqa: E402
from database import Database  # noqa: E402
from url_cache import CachedAudio, CachedVideo, MediaCache, UrlCache  # noqa: E402


class TestUrlExtractionAndDomains(unittest.TestCase):
    def test_extract_url(self) -> None:
        self.assertEqual(
            downloader.extract_url("https://www.tiktok.com/@user/video/123"),
            "https://www.tiktok.com/@user/video/123",
        )
        self.assertEqual(
            downloader.extract_url("Смотри (https://youtu.be/dQw4w9WgXcQ)!"),
            "https://youtu.be/dQw4w9WgXcQ",
        )
        self.assertEqual(
            downloader.extract_url("First https://x.com/a/status/1 and https://vk.com/v1"),
            "https://x.com/a/status/1",
        )
        self.assertIsNone(downloader.extract_url("просто текст без ссылки"))
        self.assertIsNone(downloader.extract_url(None))

    def test_normalize_url(self) -> None:
        self.assertEqual(
            downloader.normalize_url(
                "https://www.instagram.com/reel/DfoRaa5uPyu/?dmpr=MTU5ZGZ2cDkzNHA0Zg=="
            ),
            "https://www.instagram.com/reel/DfoRaa5uPyu/",
        )
        self.assertEqual(
            downloader.normalize_url(
                "https://instagram.com/reels/DfoRaa5uPyu?igsh=abc"
            ),
            "https://www.instagram.com/reel/DfoRaa5uPyu/",
        )
        self.assertEqual(
            downloader.normalize_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )

    def test_is_long_youtube_candidate(self) -> None:
        self.assertTrue(
            downloader.is_long_youtube_candidate("https://www.youtube.com/watch?v=abc")
        )
        self.assertTrue(
            downloader.is_long_youtube_candidate("https://youtu.be/abc")
        )
        self.assertFalse(
            downloader.is_long_youtube_candidate("https://www.youtube.com/shorts/abc")
        )
        self.assertFalse(
            downloader.is_long_youtube_candidate("https://www.tiktok.com/@a/video/1")
        )
        self.assertFalse(
            downloader.is_long_youtube_candidate("https://www.instagram.com/reel/abc/")
        )

    def test_supported_group_domains(self) -> None:
        valid_urls = [
            "https://tiktok.com/@a/video/1",
            "https://vm.tiktok.com/ZM123/",
            "https://vt.tiktok.com/ZS123/",
            "https://www.instagram.com/reel/abc/",
            "https://m.youtube.com/shorts/xyz",
            "https://youtu.be/xyz",
            "https://pin.it/12345",
            "https://ru.pinterest.com/pin/123/",
            "https://vk.com/video-1_2",
            "https://vkvideo.ru/video-1_2",
            "https://x.com/user/status/1",
            "https://twitter.com/user/status/1",
        ]
        for url in valid_urls:
            with self.subTest(url=url):
                self.assertTrue(downloader.is_supported_group_url(url))

        invalid_urls = [
            "https://example.com/video.mp4",
            "https://faketiktok.com/video/1",
            "https://evil.com/?next=https://tiktok.com/1",
            "not-a-url",
        ]
        for url in invalid_urls:
            with self.subTest(url=url):
                self.assertFalse(downloader.is_supported_group_url(url))


class TestUrlCache(unittest.TestCase):
    def test_put_get_and_callback_size(self) -> None:
        cache = UrlCache(max_size=10)
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        token = cache.put(url)
        self.assertEqual(cache.get(token), url)
        self.assertIsNone(cache.get("nonexistent"))
        self.assertLessEqual(len(f"audio:{token}".encode("utf-8")), 64)

    def test_fifo_eviction(self) -> None:
        cache = UrlCache(max_size=2)
        t1 = cache.put("https://example.com/1")
        t2 = cache.put("https://example.com/2")
        t3 = cache.put("https://example.com/3")
        self.assertIsNone(cache.get(t1))
        self.assertEqual(cache.get(t2), "https://example.com/2")
        self.assertEqual(cache.get(t3), "https://example.com/3")
        self.assertEqual(len(cache), 2)

    def test_media_cache(self) -> None:
        mc = MediaCache(max_size=2)
        v1 = CachedVideo(file_id="vid1", width=720, height=1280, duration=15)
        a1 = CachedAudio(file_id="aud1", title="Track", uploader="Artist", duration=15)
        mc.put_video("https://example.com/1", v1)
        mc.put_audio("https://example.com/1", a1)
        self.assertEqual(mc.get_video("https://example.com/1"), v1)
        self.assertEqual(mc.get_audio("https://example.com/1"), a1)
        self.assertEqual(len(mc), 2)


class TestLocalesAndConfig(unittest.TestCase):
    def test_detect_lang(self) -> None:
        for code in ("ru", "ru-RU", "uk", "be", "kk"):
            self.assertEqual(locales.detect_lang(code), "ru")
        for code in ("en", "en-US", "de", None, ""):
            self.assertEqual(locales.detect_lang(code), "en")

    def test_set_and_get_lang(self) -> None:
        uid = 999999999
        locales.set_lang(uid, "en")
        self.assertEqual(locales.get_lang(uid, "ru"), "en")
        locales.set_lang(uid, "ru")
        self.assertEqual(locales.get_lang(uid, "en"), "ru")

    def test_required_keys_present(self) -> None:
        required = (
            "start",
            "help",
            "choose_lang",
            "lang_changed",
            "send_link_prompt",
            "downloading_video",
            "downloading_video_q",
            "uploading_video",
            "uploading_carousel",
            "select_quality",
            "already_downloading",
            "already_downloading_short",
            "btn_download_mp3",
            "downloading_audio",
            "link_expired",
            "btn_add_to_group",
            "media_caption",
            "too_large",
            "auth_or_private",
            "download_error",
        )
        for lang in ("ru", "en"):
            for key in required:
                self.assertIn(key, locales.TEXTS[lang])
                self.assertTrue(locales.TEXTS[lang][key])

        self.assertEqual(
            locales.t("media_caption", "ru", bot_username="velosave_video_bot"),
            "❤️ Скачано в @velosave_video_bot",
        )
        self.assertEqual(
            locales.t("media_caption", "en", bot_username="velosave_video_bot"),
            "❤️ Downloaded via @velosave_video_bot",
        )

    def test_is_admin(self) -> None:
        self.assertFalse(config.is_admin(None))
        self.assertFalse(config.is_admin(0))
        if config.ADMIN_ID > 0:
            self.assertTrue(config.is_admin(config.ADMIN_ID))


class TestDownloaderMocked(unittest.TestCase):
    def test_download_video_success_and_too_large(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            video_path = os.path.join(tmp_dir, "abc.mp4")
            with open(video_path, "wb") as f:
                f.write(b"0" * 1024)

            mock_ydl = MagicMock()
            mock_ydl.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.return_value = {
                "id": "abc",
                "title": "Test Video",
                "uploader": "Tester",
                "width": 720,
                "height": 1280,
                "duration": 15,
                "requested_downloads": [{"filepath": video_path}],
            }

            with patch("downloader.yt_dlp.YoutubeDL", return_value=mock_ydl):
                res = downloader._download_video_sync("https://youtu.be/abc", tmp_dir)
                self.assertTrue(res.success)
                self.assertEqual(res.file_path, video_path)
                self.assertEqual(res.width, 720)
                self.assertEqual(res.height, 1280)

            with patch("downloader.yt_dlp.YoutubeDL", return_value=mock_ydl), patch(
                "downloader.config.MAX_FILE_SIZE_MB", 0
            ):
                res_large = downloader._download_video_sync("https://youtu.be/abc", tmp_dir)
                self.assertFalse(res_large.success)
                self.assertEqual(res_large.error_key, "too_large")

    def test_probe_youtube_sync_short_and_long(self) -> None:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.extract_info.return_value = {
            "title": "Short Clip",
            "duration": 120,
            "is_live": False,
        }
        with patch("downloader.yt_dlp.YoutubeDL", return_value=mock_ydl):
            res = downloader._probe_youtube_sync("https://youtu.be/short")
            self.assertFalse(res.is_long)

        mock_ydl.extract_info.return_value = {
            "title": "Long Podcast",
            "duration": 1800,
            "is_live": False,
            "formats": [
                {"vcodec": "none", "acodec": "mp4a.40.2", "ext": "m4a", "filesize": 15_000_000},
                {"vcodec": "avc1", "ext": "mp4", "width": 640, "height": 360, "fps": 30, "filesize": 60_000_000},
                {"vcodec": "avc1", "ext": "mp4", "width": 1280, "height": 720, "fps": 30, "filesize": 200_000_000},
            ],
        }
        with patch("downloader.yt_dlp.YoutubeDL", return_value=mock_ydl), patch(
            "downloader.config.MAX_FILE_SIZE_MB", 1950
        ):
            res_long = downloader._probe_youtube_sync("https://youtu.be/long")
            self.assertTrue(res_long.is_long)
            heights = [q.height for q in (res_long.qualities or [])]
            self.assertEqual(heights, [360, 720])

    def test_resolve_downloaded_file_skips_thumbnails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            thumb_path = os.path.join(tmp_dir, "abc.webp")
            video_path = os.path.join(tmp_dir, "abc.mp4")
            with open(thumb_path, "wb") as f:
                f.write(b"1" * 50000)
            with open(video_path, "wb") as f:
                f.write(b"2" * 1000)

            mock_ydl = MagicMock()
            mock_ydl.prepare_filename.return_value = os.path.join(tmp_dir, "abc.webm")
            resolved = downloader._resolve_downloaded_file(mock_ydl, {}, tmp_dir)
            self.assertEqual(resolved, video_path)


class TestDatabase(unittest.TestCase):
    def test_database_persistence_and_stats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            test_db = Database(Path(tmp_dir) / "test.db")
            try:
                test_db.upsert_user(101, "alice", "Alice")
                test_db.upsert_user(102, "bob", "Bob")
                test_db.set_user_lang(101, "en")
                self.assertEqual(test_db.get_user_lang(101), "en")

                test_db.mark_user_blocked(102, True)
                self.assertEqual(test_db.get_active_user_ids(), [101])

                test_db.upsert_chat(-1001, "Test Group")
                test_db.log_download(101, 101, "video")
                test_db.log_download(101, -1001, "carousel")
                test_db.log_download(101, 101, "audio")

                test_db.put_url_token("tok1", "https://youtu.be/abc")
                self.assertEqual(test_db.get_url_token("tok1"), "https://youtu.be/abc")

                test_db.put_cached_video("v:720:https://youtu.be/abc", "file_123", 1280, 720, 60)
                cached = test_db.get_cached_video("v:720:https://youtu.be/abc")
                self.assertIsNotNone(cached)
                self.assertEqual(cached["file_id"], "file_123")

                s = test_db.get_stats()
                self.assertEqual(s["users_total"], 2)
                self.assertEqual(s["groups_total"], 1)
                self.assertEqual(s["videos_total"], 1)
                self.assertEqual(s["carousels_total"], 1)
                self.assertEqual(s["audios_total"], 1)
                self.assertEqual(s["cached_media_total"], 1)
                self.assertEqual(s["cached_urls_total"], 1)
            finally:
                test_db.close()


if __name__ == "__main__":
    unittest.main()
