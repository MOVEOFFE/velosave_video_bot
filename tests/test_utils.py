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
            "uploading_video",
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


if __name__ == "__main__":
    unittest.main()
