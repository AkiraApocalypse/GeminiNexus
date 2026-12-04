"""Antigravity Unlocker (сторонняя программа): состояние и управление из .gcfg → «🌐 Сеть»."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import tempfile
import time
from typing import Dict, Optional, Tuple

UNIT_PATCH = "ag-unlocker-watchdog.service"
UNIT_PROXY = "ag-unlocker-proxy.service"
DEFAULT_PROXY_URL = "http://127.0.0.1:53129"
GROUP_KEY_URL = "https://t.me/nova_txt"
_GROUP_KEY_RE = re.compile(r"(?<![A-Za-z0-9])agk1\.[A-Za-z0-9_\-+/=.]{16,8192}")


def data_dir(home: str) -> str:
    return os.path.join(home, ".local", "share", "agunlocker")


def unit_path(home: str, unit: str) -> str:
    return os.path.join(home, ".config", "systemd", "user", unit)


def installed(home: str) -> bool:
    d = data_dir(home)
    return (any(os.path.isfile(os.path.join(d, n)) for n in ("ag_proxy", "ag_unlocker", "settings.json"))
            or any(os.path.isfile(unit_path(home, u)) for u in (UNIT_PATCH, UNIT_PROXY)))


def extract_group_key(text: str) -> str:
    found = _GROUP_KEY_RE.search(str(text or ""))
    return found.group(0).rstrip(".") if found else ""


def _settings(home: str) -> Optional[dict]:
    try:
        with open(os.path.join(data_dir(home), "settings.json"), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def has_group_key(home: str) -> bool:
    return bool((_settings(home) or {}).get("group_key"))


def set_group_key(home: str, key: str) -> Tuple[bool, str]:
    path = os.path.join(data_dir(home), "settings.json")
    data = _settings(home)
    if data is None:
        return False, "настройки анлокера не найдены или не читаются - запустите анлокер один раз"
    data.update({"group_key": key, "group_key_at": int(time.time()) if key else 0, "group_proxy": bool(key)})
    tmp = ""
    try:
        old = os.stat(path)
        fd, tmp = tempfile.mkstemp(prefix=".settings-", dir=os.path.dirname(path))
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            os.fchmod(fh.fileno(), stat.S_IMODE(old.st_mode))
        os.replace(tmp, path)
    except OSError as exc:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
        return False, f"не удалось записать настройки анлокера ({type(exc).__name__})"
    return True, ""


def version(home: str) -> str:
    try:
        with open(os.path.join(data_dir(home), "ag_unlocker.version"), encoding="utf-8") as fh:
            v = fh.read().strip()
    except OSError:
        return ""
    return v if re.fullmatch(r"[\w.\-]{1,32}", v) else ""


def last_patch(home: str) -> str:
    try:
        with open(os.path.join(data_dir(home), "watchdog.log"), "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 65536))
            tail = fh.read().decode("utf-8", "replace")
    except OSError:
        return ""
    found = re.findall(r"^(\d{2}:\d{2}:\d{2})\s+patched:.*agy", tail, re.M)
    return found[-1] if found else ""


def _env() -> Dict[str, str]:
    uid = os.getuid() if hasattr(os, "getuid") else 0
    run_dir = f"/run/user/{uid}"
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "XDG_RUNTIME_DIR": run_dir,
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={run_dir}/bus"}


def _systemctl(*args: str, timeout: int = 20) -> Tuple[int, str]:
    try:
        res = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, env=_env(),
                             timeout=timeout)
    except Exception as exc:
        return 1, f"{type(exc).__name__}: {exc}"
    return res.returncode, ((res.stdout or "") + (res.stderr or "")).strip()


def unit_state(home: str, unit: str) -> str:
    if not os.path.isfile(unit_path(home, unit)):
        return "missing"
    _rc, out = _systemctl("is-active", unit, timeout=10)
    state = (out.splitlines() or [""])[0].strip()
    return state if state in {"active", "inactive", "failed", "activating", "deactivating"} else "unknown"


def set_unit(home: str, unit: str, on: bool) -> Tuple[bool, str]:
    if not os.path.isfile(unit_path(home, unit)):
        return False, "служба анлокера не найдена"
    rc, out = _systemctl("enable" if on else "disable", "--now", unit)
    return rc == 0, out[-300:]


def restart_running(home: str) -> None:
    for unit in (UNIT_PROXY, UNIT_PATCH):
        if os.path.isfile(unit_path(home, unit)):
            _systemctl("try-restart", unit)


def status(home: str) -> Dict[str, str]:
    if not installed(home):
        return {"installed": ""}
    return {
        "installed": "1",
        "version": version(home),
        "patch": unit_state(home, UNIT_PATCH),
        "proxy": unit_state(home, UNIT_PROXY),
        "last_patch": last_patch(home),
    }
