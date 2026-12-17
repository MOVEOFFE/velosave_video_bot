"""Configuration loader for @velosave_video_bot."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _parse_int(value: str | None, default: int) -> int:
    """Safely parse an integer environment variable."""
    if value is None or not value.strip():
        return default
    try:
        return int(value.strip())
    except ValueError:
        return default


BOT_TOKEN: str = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise RuntimeError(
        "BOT_TOKEN environment variable is not set. Define it in .env or environment."
    )

BOT_USERNAME: str = (
    os.getenv("BOT_USERNAME", "velosave_video_bot").strip().lstrip("@")
    or "velosave_video_bot"
)

ADMIN_ID: int = _parse_int(os.getenv("ADMIN_ID"), 0)

ADMIN_IDS: set[int] = set()
if ADMIN_ID > 0:
    ADMIN_IDS.add(ADMIN_ID)

for raw_id in os.getenv("ADMIN_IDS", "").split(","):
    parsed = _parse_int(raw_id, 0)
    if parsed > 0:
        ADMIN_IDS.add(parsed)


def is_admin(user_id: int | None) -> bool:
    """Return True if the given Telegram user_id belongs to a configured admin."""
    return bool(user_id and user_id in ADMIN_IDS)


TELEGRAM_API_ID: str = (
    os.getenv("TELEGRAM_API_ID") or os.getenv("API_ID") or ""
).strip()
TELEGRAM_API_HASH: str = (
    os.getenv("TELEGRAM_API_HASH") or os.getenv("API_HASH") or ""
).strip()
LOCAL_BOT_API_URL: str = os.getenv("LOCAL_BOT_API_URL", "").strip()
TELEGRAM_BOT_API_BIN: str | None = shutil.which("telegram-bot-api") or (
    "/usr/local/bin/telegram-bot-api"
    if os.path.isfile("/usr/local/bin/telegram-bot-api")
    else None
)
CAN_START_EMBEDDED_API: bool = bool(
    not LOCAL_BOT_API_URL
    and TELEGRAM_API_ID
    and TELEGRAM_API_HASH
    and TELEGRAM_BOT_API_BIN
)
USE_LOCAL_BOT_API: bool = bool(LOCAL_BOT_API_URL or CAN_START_EMBEDDED_API)

COOKIES_FROM_BROWSER: str = os.getenv("COOKIES_FROM_BROWSER", "").strip().lower()

_raw_max_mb = _parse_int(os.getenv("MAX_FILE_SIZE_MB"), 0)
if USE_LOCAL_BOT_API:
    MAX_FILE_SIZE_MB: int = _raw_max_mb if _raw_max_mb > 50 else 1950
else:
    MAX_FILE_SIZE_MB: int = _raw_max_mb if _raw_max_mb > 0 else 49
MAX_CONCURRENT_DOWNLOADS: int = _parse_int(os.getenv("MAX_CONCURRENT_DOWNLOADS"), 4)

_data_dir_env = os.getenv("DATA_DIR", "").strip()
DATA_DIR: Path = (
    Path(_data_dir_env)
    if (_data_dir_env and Path(_data_dir_env).is_dir())
    else BASE_DIR
)
_raw_cookies_env = os.getenv("COOKIES_FILE", "").strip()
if _raw_cookies_env and _raw_cookies_env != "cookies.txt":
    _cookies_path = Path(_raw_cookies_env)
    if not _cookies_path.is_absolute():
        _cookies_path = BASE_DIR / _cookies_path
elif _data_dir_env and Path(_data_dir_env).is_dir():
    _cookies_path = Path(_data_dir_env) / "cookies.txt"
else:
    _cookies_path = BASE_DIR / "cookies.txt"
COOKIES_FILE: str = str(_cookies_path)
