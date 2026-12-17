"""Часовой пояс только для процесса бота, без изменения настроек сервера."""

from __future__ import annotations

import contextlib
import os
import time
from datetime import timezone
from zoneinfo import ZoneInfo


def resolve_tz(tz_name: str | None, default: str = "Europe/Moscow"):
    name = str(tz_name or default).strip() or default
    try:
        import pytz

        return pytz.timezone(name)
    except Exception:
        pass
    try:
        return ZoneInfo(name)
    except Exception:
        return timezone.utc


CLI_TZ = "UTC"


def cli_env(env: dict) -> dict:
    env["TZ"] = CLI_TZ
    return env


def apply_process_timezone(tz_name: str | None, default: str = "Europe/Moscow") -> str:
    name = str(tz_name or default).strip() or default
    os.environ["TZ"] = name
    with contextlib.suppress(Exception):
        if hasattr(time, "tzset"):
            time.tzset()
    return name
