"""Main entry point for @velosave_video_bot."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone

import yt_dlp
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ChatAction, ChatType, ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    BotCommandScopeChat,
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from config import (
    ADMIN_ID,
    BOT_TOKEN,
    BOT_USERNAME,
    COOKIES_FILE,
    LOCAL_BOT_API_URL,
    MAX_CONCURRENT_DOWNLOADS,
    MAX_FILE_SIZE_MB,
    is_admin,
)
from downloader import (
    DownloadResult,
    download_audio,
    download_video,
    ensure_ffmpeg,
    extract_url,
    is_supported_group_url,
    normalize_url,
)
from locales import get_lang, set_lang, t
from url_cache import CachedAudio, CachedVideo, media_cache, url_cache

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)

router = Router()
download_semaphore = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)


@dataclass
class BotStats:
    """In-memory runtime statistics for the admin panel."""

    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    users: set[int] = field(default_factory=set)
    groups: set[int] = field(default_factory=set)
    videos_downloaded: int = 0
    audios_downloaded: int = 0
    errors_count: int = 0

    def record_chat(self, message: Message) -> None:
        if message.from_user:
            self.users.add(message.from_user.id)
        if message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
            self.groups.add(message.chat.id)

    def format_uptime(self) -> str:
        delta = datetime.now(timezone.utc) - self.started_at
        total_seconds = int(delta.total_seconds())
        hours, rem = divmod(total_seconds, 3600)
        minutes, seconds = divmod(rem, 60)
        days, hours = divmod(hours, 24)
        if days > 0:
            return f"{days}d {hours}h {minutes}m"
        if hours > 0:
            return f"{hours}h {minutes}m {seconds}s"
        return f"{minutes}m {seconds}s"


stats = BotStats()


def _user_lang(user_id: int | None, language_code: str | None) -> str:
    return get_lang(user_id or 0, language_code)


def _format_error_text(result: DownloadResult, lang: str) -> str:
    key = result.error_key or "download_error"
    if key == "too_large":
        return t(
            "too_large",
            lang,
            size_mb=result.file_size_mb or 0.0,
            limit_mb=MAX_FILE_SIZE_MB,
        )
    return t(key, lang)


def _build_admin_text() -> str:
    cookies_exists = os.path.isfile(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0
    cookies_status = "✅ загружен" if cookies_exists else "⚪ отсутствует"
    ffmpeg_status = "✅ найден" if ensure_ffmpeg() else "❌ не найден"
    ytdlp_version = getattr(yt_dlp.version, "__version__", "unknown")
    api_mode = (
        f"Local Bot API (до {MAX_FILE_SIZE_MB} МБ)"
        if LOCAL_BOT_API_URL
        else f"Standard API (до {MAX_FILE_SIZE_MB} МБ)"
    )
    return (
        f"🛠 <b>Панель администратора</b> (@{BOT_USERNAME})\n\n"
        f"⏱ Аптайм: <code>{stats.format_uptime()}</code>\n"
        f"📡 Режим: <code>{api_mode}</code>\n"
        f"👤 Уникальных пользователей: <b>{len(stats.users)}</b>\n"
        f"👥 Активных групп: <b>{len(stats.groups)}</b>\n"
        f"🎬 Скачано видео: <b>{stats.videos_downloaded}</b>\n"
        f"🎵 Скачано MP3: <b>{stats.audios_downloaded}</b>\n"
        f"⚠️ Ошибок: <b>{stats.errors_count}</b>\n\n"
        f"🗂 Кэш ссылок: <code>{len(url_cache)}</code> | file_id: <code>{len(media_cache)}</code>\n"
        f"🍪 cookies.txt: {cookies_status}\n"
        f"🎞 FFmpeg: {ffmpeg_status}\n"
        f"📦 yt-dlp: <code>{ytdlp_version}</code>\n\n"
        "💡 <i>Чтобы обновить cookies, отправь файл <code>cookies.txt</code> сюда в личку.</i>"
    )


def _build_admin_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(text="🔄 Обновить", callback_data="admin:refresh")]
    ]
    if os.path.isfile(COOKIES_FILE):
        buttons.append(
            [
                InlineKeyboardButton(
                    text="🗑 Удалить cookies.txt", callback_data="admin:del_cookies"
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=buttons)


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    stats.record_chat(message)
    lang = _user_lang(
        message.from_user.id if message.from_user else None,
        message.from_user.language_code if message.from_user else None,
    )
    await message.reply(t("start", lang))


@router.message(Command("lang"))
async def cmd_lang(message: Message) -> None:
    stats.record_chat(message)
    lang = _user_lang(
        message.from_user.id if message.from_user else None,
        message.from_user.language_code if message.from_user else None,
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🇷🇺 Русский", callback_data="lang:ru"),
                InlineKeyboardButton(text="🇬🇧 English", callback_data="lang:en"),
            ]
        ]
    )
    await message.reply(t("choose_lang", lang), reply_markup=kb)


@router.callback_query(F.data.startswith("lang:"))
async def cb_lang(callback: CallbackQuery) -> None:
    new_lang = callback.data.split(":", 1)[1]
    set_lang(callback.from_user.id, new_lang)
    await callback.answer()
    if callback.message:
        try:
            await callback.message.edit_text(t("lang_changed", new_lang))
        except TelegramAPIError:
            pass


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    stats.record_chat(message)
    lang = _user_lang(
        message.from_user.id if message.from_user else None,
        message.from_user.language_code if message.from_user else None,
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=t("btn_add_to_group", lang),
                    url=f"https://t.me/{BOT_USERNAME}?startgroup=true",
                )
            ]
        ]
    )
    await message.reply(
        t("help", lang, limit_mb=MAX_FILE_SIZE_MB),
        reply_markup=kb,
    )


@router.message(Command("admin", "stats"))
async def cmd_admin(message: Message) -> None:
    user_id = message.from_user.id if message.from_user else None
    if not is_admin(user_id):
        if message.chat.type == ChatType.PRIVATE:
            await message.reply("⛔ Доступ запрещён.")
        return
    await message.reply(_build_admin_text(), reply_markup=_build_admin_keyboard())


@router.callback_query(F.data.startswith("admin:"))
async def cb_admin(callback: CallbackQuery) -> None:
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ запрещён.", show_alert=True)
        return

    action = callback.data.split(":", 1)[1]
    if action == "del_cookies":
        if os.path.isfile(COOKIES_FILE):
            try:
                os.remove(COOKIES_FILE)
                await callback.answer("🗑 cookies.txt удалён.")
            except OSError as exc:
                await callback.answer(f"Ошибка удаления: {exc}", show_alert=True)
                return
        else:
            await callback.answer("Файл cookies.txt уже отсутствует.")
    else:
        await callback.answer("🔄 Обновлено")

    if callback.message:
        try:
            await callback.message.edit_text(
                _build_admin_text(), reply_markup=_build_admin_keyboard()
            )
        except TelegramAPIError:
            pass


@router.message(F.chat.type == ChatType.PRIVATE, F.document)
async def handle_admin_cookies_upload(message: Message, bot: Bot) -> None:
    user_id = message.from_user.id if message.from_user else None
    if not is_admin(user_id) or not message.document:
        return
    if message.document.file_name != "cookies.txt":
        return

    await bot.download(message.document, destination=COOKIES_FILE)
    await message.reply("✅ Файл <code>cookies.txt</code> успешно обновлён.")


@router.message(F.text & ~F.text.startswith("/"))
async def handle_text_message(message: Message, bot: Bot) -> None:
    stats.record_chat(message)
    lang = _user_lang(
        message.from_user.id if message.from_user else None,
        message.from_user.language_code if message.from_user else None,
    )
    raw_url = extract_url(message.text)

    if message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        if not raw_url or not is_supported_group_url(raw_url):
            return
    elif not raw_url:
        await message.reply(t("send_link_prompt", lang))
        return

    url = normalize_url(raw_url)
    caption = t("media_caption", lang, bot_username=BOT_USERNAME)

    cached_vid = media_cache.get_video(url)
    if cached_vid:
        token = url_cache.put(url)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=t("btn_download_mp3", lang),
                        callback_data=f"audio:{token}",
                    )
                ]
            ]
        )
        try:
            await message.reply_video(
                video=cached_vid.file_id,
                caption=caption,
                width=cached_vid.width,
                height=cached_vid.height,
                duration=cached_vid.duration,
                supports_streaming=True,
                reply_markup=kb,
            )
            stats.videos_downloaded += 1
            return
        except TelegramAPIError:
            pass

    status_msg = await message.reply(t("downloading_video", lang))

    async with download_semaphore:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            try:
                await bot.send_chat_action(message.chat.id, ChatAction.UPLOAD_VIDEO)
            except TelegramAPIError:
                pass

            result = await download_video(url, tmp_dir)
            if not result.success or not result.file_path:
                stats.errors_count += 1
                try:
                    await status_msg.edit_text(_format_error_text(result, lang))
                except TelegramAPIError:
                    pass
                return

            token = url_cache.put(url)
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text=t("btn_download_mp3", lang),
                            callback_data=f"audio:{token}",
                        )
                    ]
                ]
            )
            try:
                sent_msg = await message.reply_video(
                    video=FSInputFile(result.file_path),
                    caption=caption,
                    width=result.width,
                    height=result.height,
                    duration=result.duration,
                    supports_streaming=True,
                    reply_markup=kb,
                )
                if sent_msg.video:
                    media_cache.put_video(
                        url,
                        CachedVideo(
                            file_id=sent_msg.video.file_id,
                            width=result.width,
                            height=result.height,
                            duration=result.duration,
                        ),
                    )
                stats.videos_downloaded += 1
            except TelegramAPIError as exc:
                stats.errors_count += 1
                logger.warning("Failed to send video: %s", exc)
                try:
                    await status_msg.edit_text(t("download_error", lang))
                except TelegramAPIError:
                    pass
                return

    try:
        await status_msg.delete()
    except TelegramAPIError:
        pass


@router.callback_query(F.data.startswith("audio:"))
async def cb_download_audio(callback: CallbackQuery, bot: Bot) -> None:
    lang = _user_lang(
        callback.from_user.id,
        callback.from_user.language_code,
    )
    token = callback.data.split(":", 1)[1]
    url = url_cache.get(token)
    if not url:
        await callback.answer(t("link_expired", lang), show_alert=True)
        return

    await callback.answer()
    if not callback.message:
        return

    caption = t("media_caption", lang, bot_username=BOT_USERNAME)
    cached_aud = media_cache.get_audio(url)
    if cached_aud:
        try:
            await callback.message.reply_audio(
                audio=cached_aud.file_id,
                caption=caption,
                title=cached_aud.title,
                performer=cached_aud.uploader,
                duration=cached_aud.duration,
            )
            stats.audios_downloaded += 1
            return
        except TelegramAPIError:
            pass

    status_msg = await callback.message.reply(t("downloading_audio", lang))

    async with download_semaphore:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            try:
                await bot.send_chat_action(
                    callback.message.chat.id, ChatAction.UPLOAD_DOCUMENT
                )
            except TelegramAPIError:
                pass

            result = await download_audio(url, tmp_dir)
            if not result.success or not result.file_path:
                stats.errors_count += 1
                try:
                    await status_msg.edit_text(_format_error_text(result, lang))
                except TelegramAPIError:
                    pass
                return

            try:
                sent_aud = await callback.message.reply_audio(
                    audio=FSInputFile(result.file_path),
                    caption=caption,
                    title=result.title,
                    performer=result.uploader,
                    duration=result.duration,
                )
                if sent_aud.audio:
                    media_cache.put_audio(
                        url,
                        CachedAudio(
                            file_id=sent_aud.audio.file_id,
                            title=result.title,
                            uploader=result.uploader,
                            duration=result.duration,
                        ),
                    )
                stats.audios_downloaded += 1
            except TelegramAPIError as exc:
                stats.errors_count += 1
                logger.warning("Failed to send audio: %s", exc)
                try:
                    await status_msg.edit_text(t("download_error", lang))
                except TelegramAPIError:
                    pass
                return

    try:
        await status_msg.delete()
    except TelegramAPIError:
        pass


async def _setup_commands(bot: Bot) -> None:
    base_commands = [
        BotCommand(command="start", description="Запустить бота / Start"),
        BotCommand(command="lang", description="Поменять язык / Change language"),
        BotCommand(command="help", description="Список площадок и помощь"),
    ]
    await bot.set_my_commands(base_commands)

    if ADMIN_ID > 0:
        admin_commands = [
            *base_commands,
            BotCommand(command="admin", description="Панель администратора"),
        ]
        try:
            await bot.set_my_commands(
                admin_commands, scope=BotCommandScopeChat(chat_id=ADMIN_ID)
            )
        except TelegramAPIError:
            pass


async def main() -> None:
    session_kwargs: dict = {"timeout": 300}
    if LOCAL_BOT_API_URL:
        session_kwargs["api"] = TelegramAPIServer.from_base(
            LOCAL_BOT_API_URL, is_local=True
        )
    session = AiohttpSession(**session_kwargs)
    session._connector_init["family"] = socket.AF_INET

    bot = Bot(
        token=BOT_TOKEN,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()
    dp.include_router(router)

    await bot.delete_webhook(drop_pending_updates=True)
    await _setup_commands(bot)
    logger.info("Starting @%s polling (admin_id=%s)...", BOT_USERNAME, ADMIN_ID)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
