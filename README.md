# @velosave_video_bot

Асинхронный Telegram-бот на **Python 3.11+**, **aiogram 3** и **yt-dlp** для скачивания видео без водяных знаков и извлечения аудио (MP3) в один клик.

## Возможности
- Скачивание видео без водяных знаков (TikTok, Instagram Reels, YouTube Shorts/видео, Pinterest, VK, X/Twitter и 1000+ площадок).
- Кнопка **🎵 Скачать аудио (MP3)** под каждым видео.
- Поддержка личных сообщений и групповых чатов (в группах бот реагирует только на поддерживаемые ссылки).
- Двуязычный интерфейс (**RU / EN**) с автоопределением и командой `/lang`.
- Панель администратора (`/admin`, `/stats`) и загрузка `cookies.txt` прямо через личку бота.

## Настройка в `@BotFather`
- **Username:** `velosave_video_bot`
- **About (до 120 символов):**
  ```text
  Скачиваю видео из TikTok, Reels, Shorts без знаков и подписок + MP3. Работает в группах.
  ```
- **Commands (`Set Commands`):**
  ```text
  start - Запустить бота / Start
  lang - Поменять язык / Change language
  help - Список площадок и помощь
  ```
- **Группы:** `Bot Settings` → `Allow Groups` → `Turn groups on`, затем `Group Privacy` → `Turn off`.

## Локальный запуск
1. Установите зависимости:
   ```bash
   pip install -r requirements.txt
   ```
   *(Для локального запуска на Windows без системного FFmpeg можно также установить `pip install static-ffmpeg`.)*
2. Настройте `.env` на основе `.env.example` (`BOT_TOKEN`, `ADMIN_ID`).
3. Запустите бота:
   ```bash
   python bot.py
   ```

## Деплой в Docker (Bothost / VPS)
Обычный запуск (лимит Telegram 50 МБ):
```bash
docker build -t velosave-video-bot .
docker run -d --name velosave_bot --env-file .env --restart unless-stopped velosave-video-bot
```

### Снятие лимита 50 МБ → до 2000 МБ (2 ГБ) через Local Bot API Server
Чтобы отправлять длинные видео (300+ МБ, до 2 ГБ), используйте [docker-compose.yml](docker-compose.yml):
1. Получите `TELEGRAM_API_ID` и `TELEGRAM_API_HASH` на https://my.telegram.org.
2. Добавьте их в `.env`.
3. Запустите:
   ```bash
   docker compose up -d --build
   ```
