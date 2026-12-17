"""Main entry point for @velosave_video_bot."""

from __future__ import annotations

import asyncio
import html
import logging
import os
import socket
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
import yt_dlp
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ChatAction, ChatType, ParseMode
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BotCommand,
    BotCommandScopeChat,
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputMediaVideo,
    Message,
)

import config
from config import (
    ADMIN_ID,
    BOT_TOKEN,
    BOT_USERNAME,
    COOKIES_FILE,
    MAX_CONCURRENT_DOWNLOADS,
    is_admin,
)
from database import db
from downloader import (
    DownloadResult,
    download_audio,
    download_video,
    ensure_ffmpeg,
    extract_url,
    is_long_youtube_candidate,
    is_supported_group_url,
    normalize_url,
    probe_youtube_video,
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
_active_users: set[int] = set()
_embedded_local_mode: bool = False
_started_at = datetime.now(timezone.utc)


class BroadcastStates(StatesGroup):
    waiting_message = State()
    confirming = State()


def _format_uptime() -> str:
    delta = datetime.now(timezone.utc) - _started_at
    total_seconds = int(delta.total_seconds())
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    days, hours = divmod(hours, 24)
    if days > 0:
        return f"{days}d {hours}h {minutes}m"
    if hours > 0:
        return f"{hours}h {minutes}m {seconds}s"
    return f"{minutes}m {seconds}s"


def _format_duration(seconds: int | None) -> str:
    if not seconds or seconds <= 0:
        return "0:00"
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _record_interaction(
    user_id: int | None,
    username: str | None,
    first_name: str | None,
    chat_id: int | None,
    chat_type: str | None,
    chat_title: str | None,
) -> None:
    if user_id:
        db.upsert_user(user_id, username, first_name)
    if chat_id and chat_type in (ChatType.GROUP, ChatType.SUPERGROUP):
        db.upsert_chat(chat_id, chat_title)


def _user_lang(user_id: int | None, language_code: str | None) -> str:
    return get_lang(user_id or 0, language_code)


def _format_error_text(result: DownloadResult, lang: str) -> str:
    key = result.error_key or "download_error"
    if key == "too_large":
        return t(
            "too_large",
            lang,
            size_mb=result.file_size_mb or 0.0,
            limit_mb=config.MAX_FILE_SIZE_MB,
        )
    return t(key, lang)


def _prepare_media_input(file_path: str) -> FSInputFile | str:
    """Use zero-copy file:// URI when embedded Local Bot API is active."""
    if _embedded_local_mode:
        try:
            os.chmod(Path(file_path).parent, 0o755)
            os.chmod(file_path, 0o644)
        except OSError:
            pass
        return Path(file_path).resolve().as_uri()
    return FSInputFile(file_path)


async def _keep_chat_action(bot: Bot, chat_id: int, action: ChatAction) -> None:
    """Periodically send chat action while downloading/uploading large files."""
    try:
        while True:
            try:
                await bot.send_chat_action(chat_id, action)
            except TelegramAPIError:
                pass
            await asyncio.sleep(4)
    except asyncio.CancelledError:
        pass


def _build_admin_text() -> str:
    s = db.get_stats()
    cookies_exists = os.path.isfile(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0
    cookies_status = "✅ загружен" if cookies_exists else "⚪ отсутствует"
    ffmpeg_status = "✅ найден" if ensure_ffmpeg() else "❌ не найден"
    ytdlp_version = getattr(yt_dlp.version, "__version__", "unknown")
    is_local_api = _embedded_local_mode or bool(config.LOCAL_BOT_API_URL)
    api_mode = (
        f"Local Bot API (до {config.MAX_FILE_SIZE_MB} МБ)"
        if is_local_api
        else f"Standard API (до {config.MAX_FILE_SIZE_MB} МБ)"
    )
    upgrade_hint = (
        ""
        if is_local_api
        else "\n💡 <i>Для видео до 2000 МБ (2 ГБ) добавь TELEGRAM_API_ID и TELEGRAM_API_HASH в переменные окружения.</i>"
    )
    return (
        f"🛠 <b>Панель администратора</b> (@{BOT_USERNAME})\n\n"
        f"⏱ Аптайм: <code>{_format_uptime()}</code>\n"
        f"📡 Режим: <code>{api_mode}</code>\n"
        f"👤 Пользователей: <b>{s['users_total']}</b> (24ч: {s['users_24h']} | 7д: {s['users_7d']})\n"
        f"👥 Групп: <b>{s['groups_total']}</b>\n"
        f"🎬 Видео: <b>{s['videos_total']}</b> (24ч: {s['videos_24h']})\n"
        f"📸 Альбомов: <b>{s['carousels_total']}</b>\n"
        f"🎵 MP3: <b>{s['audios_total']}</b> (24ч: {s['audios_24h']})\n"
        f"⚠️ Ошибок: <b>{s['errors_total']}</b>\n\n"
        f"🗂 Кэш (SQLite): ссылок <code>{s['cached_urls_total']}</code> | file_id <code>{s['cached_media_total']}</code>\n"
        f"🍪 cookies.txt: {cookies_status}\n"
        f"🎞 FFmpeg: {ffmpeg_status}\n"
        f"📦 yt-dlp: <code>{ytdlp_version}</code>\n\n"
        "💡 <i>Чтобы обновить cookies, отправь файл <code>cookies.txt</code> сюда в личку.</i>"
        f"{upgrade_hint}"
    )


def _build_admin_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        [
            InlineKeyboardButton(text="🔄 Обновить", callback_data="admin:refresh"),
            InlineKeyboardButton(text="📢 Рассылка", callback_data="admin:broadcast"),
        ]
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


async def _send_carousel_result(
    target_msg: Message,
    status_msg: Message,
    result: DownloadResult,
    caption: str,
    lang: str,
) -> bool:
    """Send photo/video carousel items in groups of 10 + optional slideshow MP3."""
    items = result.carousel_items or []
    if not items:
        return False

    try:
        await status_msg.edit_text(t("uploading_carousel", lang, count=len(items)))
    except TelegramAPIError:
        pass

    try:
        if len(items) == 1 and items[0].media_type == "photo":
            await target_msg.reply_photo(
                photo=FSInputFile(items[0].file_path),
                caption=caption,
            )
        else:
            for chunk_idx in range(0, len(items), 10):
                chunk = items[chunk_idx : chunk_idx + 10]
                media_group: list[InputMediaPhoto | InputMediaVideo] = []
                for idx, item in enumerate(chunk):
                    item_caption = caption if (chunk_idx == 0 and idx == 0) else None
                    if item.media_type == "video":
                        media_group.append(
                            InputMediaVideo(
                                media=_prepare_media_input(item.file_path),
                                caption=item_caption,
                                width=item.width,
                                height=item.height,
                                duration=item.duration,
                                supports_streaming=True,
                            )
                        )
                    else:
                        media_group.append(
                            InputMediaPhoto(
                                media=FSInputFile(item.file_path),
                                caption=item_caption,
                            )
                        )
                await target_msg.reply_media_group(media=media_group)

        if result.audio_path and os.path.isfile(result.audio_path):
            await target_msg.reply_audio(
                audio=_prepare_media_input(result.audio_path),
                caption=caption,
                title=result.audio_title,
                performer=result.audio_uploader,
            )
        return True
    except TelegramAPIError as exc:
        logger.warning("Failed to send carousel: %s", exc)
        return False


async def _execute_video_download(
    target_msg: Message,
    status_msg: Message,
    bot: Bot,
    url: str,
    quality: int,
    lang: str,
    user_id: int | None,
) -> None:
    """Download video/carousel under semaphore + per-user guard and send to Telegram."""
    caption = t("media_caption", lang, bot_username=BOT_USERNAME)
    chat_id = target_msg.chat.id

    async with download_semaphore:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            action_task = asyncio.create_task(
                _keep_chat_action(bot, chat_id, ChatAction.UPLOAD_VIDEO)
            )
            try:
                result = await download_video(url, tmp_dir, max_height=quality)
                if not result.success:
                    db.log_download(user_id, chat_id, "error")
                    try:
                        await status_msg.edit_text(_format_error_text(result, lang))
                    except TelegramAPIError:
                        pass
                    return

                if result.is_carousel:
                    ok = await _send_carousel_result(
                        target_msg, status_msg, result, caption, lang
                    )
                    if ok:
                        db.log_download(user_id, chat_id, "carousel")
                    else:
                        db.log_download(user_id, chat_id, "error")
                        try:
                            await status_msg.edit_text(t("download_error", lang))
                        except TelegramAPIError:
                            pass
                        return
                else:
                    if not result.file_path:
                        db.log_download(user_id, chat_id, "error")
                        try:
                            await status_msg.edit_text(t("download_error", lang))
                        except TelegramAPIError:
                            pass
                        return

                    try:
                        await status_msg.edit_text(
                            t("uploading_video", lang, size_mb=result.file_size_mb or 0.0)
                        )
                    except TelegramAPIError:
                        pass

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
                    thumb_input = (
                        FSInputFile(result.thumbnail_path)
                        if result.thumbnail_path and os.path.isfile(result.thumbnail_path)
                        else None
                    )
                    try:
                        sent_msg = await target_msg.reply_video(
                            video=_prepare_media_input(result.file_path),
                            thumbnail=thumb_input,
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
                                quality=quality,
                            )
                        db.log_download(user_id, chat_id, "video")
                    except TelegramAPIError as exc:
                        db.log_download(user_id, chat_id, "error")
                        logger.warning("Failed to send video: %s", exc)
                        try:
                            await status_msg.edit_text(t("download_error", lang))
                        except TelegramAPIError:
                            pass
                        return
            finally:
                action_task.cancel()

    try:
        await status_msg.delete()
    except TelegramAPIError:
        pass


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    _record_interaction(
        message.from_user.id if message.from_user else None,
        message.from_user.username if message.from_user else None,
        message.from_user.first_name if message.from_user else None,
        message.chat.id,
        message.chat.type,
        message.chat.title,
    )
    lang = _user_lang(
        message.from_user.id if message.from_user else None,
        message.from_user.language_code if message.from_user else None,
    )
    await message.reply(t("start", lang))


@router.message(Command("lang"))
async def cmd_lang(message: Message) -> None:
    _record_interaction(
        message.from_user.id if message.from_user else None,
        message.from_user.username if message.from_user else None,
        message.from_user.first_name if message.from_user else None,
        message.chat.id,
        message.chat.type,
        message.chat.title,
    )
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
    _record_interaction(
        message.from_user.id if message.from_user else None,
        message.from_user.username if message.from_user else None,
        message.from_user.first_name if message.from_user else None,
        message.chat.id,
        message.chat.type,
        message.chat.title,
    )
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
        t("help", lang, limit_mb=config.MAX_FILE_SIZE_MB),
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
async def cb_admin(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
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
    elif action == "broadcast":
        await state.set_state(BroadcastStates.waiting_message)
        await callback.answer()
        if callback.message:
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="❌ Отмена", callback_data="admin:bc_cancel")]
                ]
            )
            await callback.message.reply(
                "📢 Отправь сообщение для рассылки (текст, фото, видео, кружок или пост с разметкой):",
                reply_markup=kb,
            )
        return
    elif action == "bc_cancel":
        await state.clear()
        await callback.answer("Рассылка отменена.")
        if callback.message:
            try:
                await callback.message.edit_text("❌ Рассылка отменена.")
            except TelegramAPIError:
                pass
        return
    elif action == "bc_confirm":
        data = await state.get_data()
        await state.clear()
        src_chat_id = data.get("src_chat_id")
        src_msg_id = data.get("src_msg_id")
        await callback.answer()
        if not src_chat_id or not src_msg_id or not callback.message:
            return

        user_ids = db.get_active_user_ids()
        try:
            await callback.message.edit_text(
                f"🚀 Запускаю рассылку по <b>{len(user_ids)}</b> пользователям..."
            )
        except TelegramAPIError:
            pass

        sent_ok = 0
        blocked = 0
        failed = 0
        for uid in user_ids:
            try:
                await bot.copy_message(
                    chat_id=uid, from_chat_id=src_chat_id, message_id=src_msg_id
                )
                sent_ok += 1
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after)
                try:
                    await bot.copy_message(
                        chat_id=uid, from_chat_id=src_chat_id, message_id=src_msg_id
                    )
                    sent_ok += 1
                except TelegramAPIError:
                    failed += 1
            except TelegramForbiddenError:
                db.mark_user_blocked(uid, True)
                blocked += 1
            except TelegramAPIError:
                failed += 1
            await asyncio.sleep(0.05)

        try:
            await callback.message.edit_text(
                f"✅ <b>Рассылка завершена!</b>\n\n"
                f"📬 Доставлено: <b>{sent_ok}</b>\n"
                f"🚫 Заблокировали бота: <b>{blocked}</b>\n"
                f"⚠️ Ошибок: <b>{failed}</b>"
            )
        except TelegramAPIError:
            pass
        return
    else:
        await callback.answer("🔄 Обновлено")

    if callback.message:
        try:
            await callback.message.edit_text(
                _build_admin_text(), reply_markup=_build_admin_keyboard()
            )
        except TelegramAPIError:
            pass


@router.message(BroadcastStates.waiting_message, F.chat.type == ChatType.PRIVATE)
async def handle_broadcast_message(message: Message, state: FSMContext) -> None:
    if not is_admin(message.from_user.id if message.from_user else None):
        await state.clear()
        return

    await state.update_data(src_chat_id=message.chat.id, src_msg_id=message.message_id)
    await state.set_state(BroadcastStates.confirming)
    count = len(db.get_active_user_ids())
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Начать рассылку", callback_data="admin:bc_confirm"
                ),
                InlineKeyboardButton(text="❌ Отмена", callback_data="admin:bc_cancel"),
            ]
        ]
    )
    await message.reply(
        f"Отправить это сообщение <b>{count}</b> активным пользователям?",
        reply_markup=kb,
    )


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
    user_id = message.from_user.id if message.from_user else None
    _record_interaction(
        user_id,
        message.from_user.username if message.from_user else None,
        message.from_user.first_name if message.from_user else None,
        message.chat.id,
        message.chat.type,
        message.chat.title,
    )
    lang = _user_lang(
        user_id,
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

    if is_long_youtube_candidate(url):
        probe = await probe_youtube_video(url)
        if probe.is_long and probe.qualities:
            token = url_cache.put(url)
            rows: list[list[InlineKeyboardButton]] = []
            current_row: list[InlineKeyboardButton] = []
            for opt in probe.qualities:
                size_str = f" (~{opt.est_size_mb:.0f} МБ)" if opt.est_size_mb else ""
                btn = InlineKeyboardButton(
                    text=f"📹 {opt.height}p{size_str}",
                    callback_data=f"vq:{opt.height}:{token}",
                )
                current_row.append(btn)
                if len(current_row) == 2:
                    rows.append(current_row)
                    current_row = []
            if current_row:
                rows.append(current_row)
            rows.append(
                [
                    InlineKeyboardButton(
                        text=t("btn_download_mp3", lang),
                        callback_data=f"audio:{token}",
                    )
                ]
            )
            kb = InlineKeyboardMarkup(inline_keyboard=rows)
            safe_title = html.escape((probe.title or "YouTube")[:120])
            dur_str = _format_duration(probe.duration)
            await message.reply(
                t("select_quality", lang, title=safe_title, duration_str=dur_str),
                reply_markup=kb,
            )
            return

    cached_vid = media_cache.get_video(url, quality=720)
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
            db.log_download(user_id, message.chat.id, "video")
            return
        except TelegramAPIError:
            pass

    if user_id and not is_admin(user_id) and user_id in _active_users:
        warn = await message.reply(t("already_downloading", lang))
        if message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
            await asyncio.sleep(8)
            try:
                await warn.delete()
            except TelegramAPIError:
                pass
        return

    status_msg = await message.reply(t("downloading_video", lang))
    if user_id:
        _active_users.add(user_id)
    try:
        await _execute_video_download(
            target_msg=message,
            status_msg=status_msg,
            bot=bot,
            url=url,
            quality=720,
            lang=lang,
            user_id=user_id,
        )
    finally:
        if user_id:
            _active_users.discard(user_id)


@router.callback_query(F.data.startswith("vq:"))
async def cb_select_quality(callback: CallbackQuery, bot: Bot) -> None:
    user_id = callback.from_user.id
    _record_interaction(
        user_id,
        callback.from_user.username,
        callback.from_user.first_name,
        callback.message.chat.id if callback.message else None,
        callback.message.chat.type if callback.message else None,
        callback.message.chat.title if callback.message else None,
    )
    lang = _user_lang(user_id, callback.from_user.language_code)

    parts = callback.data.split(":", 2)
    if len(parts) != 3:
        await callback.answer()
        return
    try:
        quality = int(parts[1])
    except ValueError:
        quality = 720
    token = parts[2]

    url = url_cache.get(token)
    if not url:
        await callback.answer(t("link_expired", lang), show_alert=True)
        return

    if not callback.message:
        await callback.answer()
        return

    target_msg = callback.message.reply_to_message or callback.message
    caption = t("media_caption", lang, bot_username=BOT_USERNAME)

    cached_vid = media_cache.get_video(url, quality=quality)
    if cached_vid:
        await callback.answer()
        mp3_token = url_cache.put(url)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=t("btn_download_mp3", lang),
                        callback_data=f"audio:{mp3_token}",
                    )
                ]
            ]
        )
        try:
            await target_msg.reply_video(
                video=cached_vid.file_id,
                caption=caption,
                width=cached_vid.width,
                height=cached_vid.height,
                duration=cached_vid.duration,
                supports_streaming=True,
                reply_markup=kb,
            )
            db.log_download(user_id, target_msg.chat.id, "video")
            try:
                await callback.message.delete()
            except TelegramAPIError:
                pass
            return
        except TelegramAPIError:
            pass

    if not is_admin(user_id) and user_id in _active_users:
        await callback.answer(t("already_downloading_short", lang), show_alert=True)
        return

    await callback.answer()
    try:
        await callback.message.edit_text(t("downloading_video_q", lang, quality=quality))
    except TelegramAPIError:
        pass

    _active_users.add(user_id)
    try:
        await _execute_video_download(
            target_msg=target_msg,
            status_msg=callback.message,
            bot=bot,
            url=url,
            quality=quality,
            lang=lang,
            user_id=user_id,
        )
    finally:
        _active_users.discard(user_id)


@router.callback_query(F.data.startswith("audio:"))
async def cb_download_audio(callback: CallbackQuery, bot: Bot) -> None:
    user_id = callback.from_user.id
    _record_interaction(
        user_id,
        callback.from_user.username,
        callback.from_user.first_name,
        callback.message.chat.id if callback.message else None,
        callback.message.chat.type if callback.message else None,
        callback.message.chat.title if callback.message else None,
    )
    lang = _user_lang(user_id, callback.from_user.language_code)
    token = callback.data.split(":", 1)[1]
    url = url_cache.get(token)
    if not url:
        await callback.answer(t("link_expired", lang), show_alert=True)
        return

    if not callback.message:
        await callback.answer()
        return

    caption = t("media_caption", lang, bot_username=BOT_USERNAME)
    cached_aud = media_cache.get_audio(url)
    if cached_aud:
        await callback.answer()
        try:
            await callback.message.reply_audio(
                audio=cached_aud.file_id,
                caption=caption,
                title=cached_aud.title,
                performer=cached_aud.uploader,
                duration=cached_aud.duration,
            )
            db.log_download(user_id, callback.message.chat.id, "audio")
            return
        except TelegramAPIError:
            pass

    if not is_admin(user_id) and user_id in _active_users:
        await callback.answer(t("already_downloading_short", lang), show_alert=True)
        return

    await callback.answer()
    status_msg = await callback.message.reply(t("downloading_audio", lang))
    _active_users.add(user_id)

    try:
        async with download_semaphore:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
                action_task = asyncio.create_task(
                    _keep_chat_action(
                        bot, callback.message.chat.id, ChatAction.UPLOAD_DOCUMENT
                    )
                )
                try:
                    result = await download_audio(url, tmp_dir)
                    if not result.success or not result.file_path:
                        db.log_download(user_id, callback.message.chat.id, "error")
                        try:
                            await status_msg.edit_text(_format_error_text(result, lang))
                        except TelegramAPIError:
                            pass
                        return

                    try:
                        sent_aud = await callback.message.reply_audio(
                            audio=_prepare_media_input(result.file_path),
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
                        db.log_download(user_id, callback.message.chat.id, "audio")
                    except TelegramAPIError as exc:
                        db.log_download(user_id, callback.message.chat.id, "error")
                        logger.warning("Failed to send audio: %s", exc)
                        try:
                            await status_msg.edit_text(t("download_error", lang))
                        except TelegramAPIError:
                            pass
                        return
                finally:
                    action_task.cancel()
    finally:
        _active_users.discard(user_id)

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


async def _start_embedded_bot_api() -> tuple[asyncio.subprocess.Process | None, str]:
    """Start local telegram-bot-api binary if configured, else return external/empty URL."""
    if config.LOCAL_BOT_API_URL:
        return None, config.LOCAL_BOT_API_URL
    if not config.CAN_START_EMBEDDED_API or not config.TELEGRAM_BOT_API_BIN:
        return None, ""

    api_dir = config.DATA_DIR / "tg-bot-api"
    api_dir.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.gettempdir()) / "tg-bot-api"
    temp_dir.mkdir(parents=True, exist_ok=True)

    bot_id = BOT_TOKEN.split(":", 1)[0]
    marker = api_dir / f".cloud_logout_{bot_id}"
    if not marker.exists():
        logger.info("Performing one-time cloud logOut before starting Local Bot API...")
        try:
            async with aiohttp.ClientSession() as http:
                async with http.post(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/logOut",
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    body = await resp.text()
                    logger.info("Cloud logOut response (%s): %s", resp.status, body)
                    if resp.status in (200, 400, 401):
                        marker.write_text("ok", encoding="utf-8")
                        await asyncio.sleep(2)
        except Exception as exc:
            logger.warning("Cloud logOut request failed: %s", exc)

    proc = await asyncio.create_subprocess_exec(
        config.TELEGRAM_BOT_API_BIN,
        "--local",
        f"--api-id={config.TELEGRAM_API_ID}",
        f"--api-hash={config.TELEGRAM_API_HASH}",
        "--http-port=8081",
        "--http-ip-address=127.0.0.1",
        f"--dir={api_dir}",
        f"--temp-dir={temp_dir}",
        "--verbosity=1",
    )

    for _ in range(48):
        if proc.returncode is not None:
            break
        try:
            _, writer = await asyncio.open_connection("127.0.0.1", 8081)
            writer.close()
            await writer.wait_closed()
            logger.info(
                "Embedded Local Telegram Bot API started on http://127.0.0.1:8081 (max file size: %d MB)",
                config.MAX_FILE_SIZE_MB,
            )
            return proc, "http://127.0.0.1:8081"
        except OSError:
            await asyncio.sleep(0.25)

    logger.error("Embedded telegram-bot-api failed to start; falling back to Standard API (49 MB).")
    if proc.returncode is None:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            proc.kill()
    config.MAX_FILE_SIZE_MB = 49
    return None, ""


async def main() -> None:
    global _embedded_local_mode
    embedded_proc, active_api_url = await _start_embedded_bot_api()
    _embedded_local_mode = bool(embedded_proc is not None and active_api_url)

    session_kwargs: dict = {"timeout": 900 if active_api_url else 300}
    if active_api_url:
        session_kwargs["api"] = TelegramAPIServer.from_base(
            active_api_url, is_local=True
        )
    session = AiohttpSession(**session_kwargs)
    session._connector_init["family"] = socket.AF_INET

    bot = Bot(
        token=BOT_TOKEN,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    try:
        for attempt in range(1, 4):
            try:
                await bot.delete_webhook(drop_pending_updates=True)
                await _setup_commands(bot)
                break
            except TelegramAPIError as exc:
                if attempt == 3:
                    raise
                logger.warning("Telegram startup attempt %d failed (%s), retrying...", attempt, exc)
                await asyncio.sleep(2)

        logger.info(
            "Starting @%s polling (admin_id=%s, max_size=%d MB)...",
            BOT_USERNAME,
            ADMIN_ID,
            config.MAX_FILE_SIZE_MB,
        )
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        if embedded_proc is not None and embedded_proc.returncode is None:
            embedded_proc.terminate()
            try:
                await asyncio.wait_for(embedded_proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                embedded_proc.kill()


if __name__ == "__main__":
    asyncio.run(main())
