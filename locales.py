"""Localization strings (RU/EN) and in-memory user language preferences."""

from __future__ import annotations

from database import db

_RU_LANG_PREFIXES = ("ru", "uk", "be", "kk")

TEXTS: dict[str, dict[str, str]] = {
    "ru": {
        "start": (
            "✅ Отлично! Просто пришли ссылку на видео, и я скачаю его без водяных знаков.\n\n"
            "• Бесплатно, без рекламы и обязательных подписок\n"
            "• Под каждым видео есть кнопка <b>🎵 Скачать аудио (MP3)</b>\n"
            "• Работает в личке и в групповых чатах\n\n"
            "Список площадок и помощь: /help\n"
            "Сменить язык: /lang"
        ),
        "help": (
            "🎬 <b>Как пользоваться ботом</b>\n\n"
            "Просто отправь ссылку в чат:\n"
            "• TikTok (без водяного знака)\n"
            "• Instagram Reels\n"
            "• YouTube Shorts и видео\n"
            "• Pinterest, VK, X (Twitter) и ещё 1000+ площадок\n\n"
            "🎵 <b>Аудио (MP3):</b> под каждым скачанным видео есть кнопка для извлечения MP3 в один клик.\n"
            "📦 <b>Лимит размера:</b> до {limit_mb} МБ.\n\n"
            "👥 <b>Как добавить в группу:</b>\n"
            "1. Нажми кнопку ниже и выбери нужный чат.\n"
            "2. В группах бот реагирует только на ссылки с поддерживаемых площадок и не спамит на обычные сообщения."
        ),
        "choose_lang": "🌐 Выбери язык интерфейса:",
        "lang_changed": "✅ Язык изменён на <b>Русский</b>.",
        "send_link_prompt": "🔗 Пожалуйста, пришли ссылку на видео (например, из TikTok, Instagram Reels или YouTube Shorts).",
        "downloading_video": "⏳ Скачиваю видео...",
        "downloading_video_q": "⏳ Скачиваю видео ({quality}p)...",
        "uploading_video": "📤 Отправляю видео в Telegram ({size_mb:.1f} МБ)...",
        "uploading_carousel": "📤 Отправляю альбом ({count} шт.)...",
        "select_quality": "🎬 <b>{title}</b>\n⏱ Длительность: <code>{duration_str}</code>\n\nВыбери качество для скачивания:",
        "already_downloading": "⏳ Подожди завершения текущей загрузки, прежде чем запускать новую.",
        "already_downloading_short": "⏳ Дождись завершения текущей загрузки!",
        "btn_download_mp3": "🎵 Скачать аудио (MP3)",
        "downloading_audio": "🎵 Извлекаю аудио (MP3)...",
        "link_expired": "⚠️ Ссылка устарела. Отправь её заново, чтобы скачать MP3.",
        "btn_add_to_group": "➕ Добавить бота в группу",
        "media_caption": "❤️ Скачано в @{bot_username}",
        "too_large": "❌ Файл слишком большой ({size_mb:.1f} МБ). Текущий лимит — {limit_mb} МБ.",
        "auth_or_private": "❌ Площадка ограничила доступ к ролику (приватный аккаунт, 18+ или лимит запросов). Попробуй позже.",
        "download_error": "❌ Не удалось скачать медиа. Проверь ссылку или попробуй позже.",
        "ffmpeg_missing_audio": "❌ Для извлечения MP3 на сервере не найден FFmpeg.",
    },
    "en": {
        "start": (
            "✅ Ready! Just send me a video link and I will download it without watermarks.\n\n"
            "• Free, no ads, no mandatory channel subscriptions\n"
            "• Every video includes a <b>🎵 Download Audio (MP3)</b> button\n"
            "• Works in private chats and groups\n\n"
            "Supported platforms & help: /help\n"
            "Change language: /lang"
        ),
        "help": (
            "🎬 <b>How to use the bot</b>\n\n"
            "Just send a link to the chat:\n"
            "• TikTok (no watermark)\n"
            "• Instagram Reels\n"
            "• YouTube Shorts & videos\n"
            "• Pinterest, VK, X (Twitter) and 1000+ other sites\n\n"
            "🎵 <b>Audio (MP3):</b> every downloaded video has a one-click button to extract MP3.\n"
            "📦 <b>Size limit:</b> up to {limit_mb} MB.\n\n"
            "👥 <b>How to add to a group:</b>\n"
            "1. Tap the button below and select your group.\n"
            "2. In groups, the bot only responds to links from supported platforms and stays silent on normal chat messages."
        ),
        "choose_lang": "🌐 Choose your interface language:",
        "lang_changed": "✅ Language changed to <b>English</b>.",
        "send_link_prompt": "🔗 Please send a video link (for example, from TikTok, Instagram Reels, or YouTube Shorts).",
        "downloading_video": "⏳ Downloading video...",
        "downloading_video_q": "⏳ Downloading video ({quality}p)...",
        "uploading_video": "📤 Uploading video to Telegram ({size_mb:.1f} MB)...",
        "uploading_carousel": "📤 Uploading album ({count} items)...",
        "select_quality": "🎬 <b>{title}</b>\n⏱ Duration: <code>{duration_str}</code>\n\nChoose download quality:",
        "already_downloading": "⏳ Please wait for your current download to finish before starting a new one.",
        "already_downloading_short": "⏳ Wait for your current download to finish!",
        "btn_download_mp3": "🎵 Download Audio (MP3)",
        "downloading_audio": "🎵 Extracting audio (MP3)...",
        "link_expired": "⚠️ Link expired. Please resend it to download MP3.",
        "btn_add_to_group": "➕ Add Bot to Group",
        "media_caption": "❤️ Downloaded via @{bot_username}",
        "too_large": "❌ File is too large ({size_mb:.1f} MB). Current limit is {limit_mb} MB.",
        "auth_or_private": "❌ Platform restricted access to this video (private account, 18+, or rate limit). Please try again later.",
        "download_error": "❌ Failed to download media. Please check the link or try again later.",
        "ffmpeg_missing_audio": "❌ FFmpeg is not available on the server to extract MP3.",
    },
}

_user_langs: dict[int, str] = {}


def detect_lang(language_code: str | None) -> str:
    """Detect default bot language ('ru' or 'en') from Telegram language_code."""
    if not language_code:
        return "en"
    normalized = language_code.strip().lower()
    if normalized.startswith(_RU_LANG_PREFIXES):
        return "ru"
    return "en"


def get_lang(user_id: int, language_code: str | None = None) -> str:
    """Return user's saved language or auto-detect from language_code."""
    if user_id in _user_langs:
        return _user_langs[user_id]
    if user_id:
        saved = db.get_user_lang(user_id)
        if saved in ("ru", "en"):
            _user_langs[user_id] = saved
            return saved
    return detect_lang(language_code)


def set_lang(user_id: int, lang: str) -> None:
    """Persist user's chosen language in memory and SQLite."""
    normalized = "ru" if lang == "ru" else "en"
    _user_langs[user_id] = normalized
    if user_id:
        db.set_user_lang(user_id, normalized)


def t(key: str, lang: str = "ru", **kwargs: object) -> str:
    """Fetch and format a localized string."""
    lang_dict = TEXTS.get(lang, TEXTS["en"])
    template = lang_dict.get(key, TEXTS["en"].get(key, key))
    if kwargs:
        return template.format(**kwargs)
    return template
