"""Configuration loader for @velosave_video_bot."""

from __future__ import annotations

import os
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


LOCAL_BOT_API_URL: str = os.getenv("LOCAL_BOT_API_URL", "").strip()
COOKIES_FROM_BROWSER: str = os.getenv("COOKIES_FROM_BROWSER", "").strip().lower()

_default_max_mb = 1950 if LOCAL_BOT_API_URL else 49
_parsed_max_mb = _parse_int(os.getenv("MAX_FILE_SIZE_MB"), _default_max_mb)
MAX_FILE_SIZE_MB: int = _parsed_max_mb if _parsed_max_mb > 0 else _default_max_mb
MAX_CONCURRENT_DOWNLOADS: int = _parse_int(os.getenv("MAX_CONCURRENT_DOWNLOADS"), 4)

_data_dir_env = os.getenv("DATA_DIR", "").strip()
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
