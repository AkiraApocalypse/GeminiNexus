"""Сколько памяти свободно: чтобы тяжёлые задачи не убивали юзербота на слабых серверах."""

from __future__ import annotations

import os
from typing import Optional

LIGHT_MODE_BELOW_MB = 2048
CLI_MIN_HEADROOM_MB = 450


def _read(path: str) -> str:
    try:
        with open(path, "r", encoding="ascii") as fh:
            return fh.read().strip()
    except Exception:
        return ""


def _cgroup_dir(root: str = "") -> str:
    for line in _read(root + "/proc/self/cgroup").splitlines():
        if line.startswith("0::"):
            rel = line[3:].strip() or "/"
            path = os.path.normpath(root + "/sys/fs/cgroup" + rel)
            if os.path.isfile(os.path.join(path, "memory.current")):
                return path
    return ""


def _cgroup_limit_bytes(cg: str) -> Optional[int]:
    best = None
    path = cg
    for _ in range(16):
        if not path:
            break
        raw = _read(os.path.join(path, "memory.max"))
        if raw.isdigit():
            best = int(raw) if best is None else min(best, int(raw))
        parent = os.path.dirname(path)
        if parent == path or not os.path.isfile(os.path.join(parent, "memory.max")):
            break
        path = parent
    return best


def _cgroup_v1(root: str = ""):
    for line in _read(root + "/proc/self/cgroup").splitlines():
        parts = line.split(":", 2)
        if len(parts) == 3 and "memory" in parts[1].split(","):
            rel = parts[2].strip() or "/"
            for base in (root + "/sys/fs/cgroup/memory" + rel, root + "/sys/fs/cgroup/memory"):
                limit = _read(os.path.join(os.path.normpath(base), "memory.limit_in_bytes"))
                if limit.isdigit():
                    usage = _read(os.path.join(os.path.normpath(base), "memory.usage_in_bytes"))
                    lim = int(limit) if int(limit) < 2**50 else None
                    return lim, (int(usage) if usage.isdigit() else None)
    return None, None


def _meminfo_kb(field: str, root: str = "") -> Optional[int]:
    for line in _read(root + "/proc/meminfo").splitlines():
        if line.startswith(field + ":"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1])
    return None


def detect_limit_mb(root: str = "") -> Optional[int]:
    try:
        cg = _cgroup_dir(root)
        limit = _cgroup_limit_bytes(cg) if cg else _cgroup_v1(root)[0]
        total_kb = _meminfo_kb("MemTotal", root)
        values = [v for v in (limit // 2**20 if limit else None, total_kb // 1024 if total_kb else None) if v]
        return min(values) if values else None
    except Exception:
        return None


def headroom_mb(root: str = "") -> Optional[int]:
    try:
        values = []
        cg = _cgroup_dir(root)
        if cg:
            limit = _cgroup_limit_bytes(cg)
            current = _read(os.path.join(cg, "memory.current"))
            if limit and current.isdigit():
                values.append(max(0, limit - int(current)) // 2**20)
        else:
            limit, usage = _cgroup_v1(root)
            if limit and usage is not None:
                values.append(max(0, limit - usage) // 2**20)
        avail_kb = _meminfo_kb("MemAvailable", root)
        if avail_kb is not None:
            values.append(avail_kb // 1024)
        return min(values) if values else None
    except Exception:
        return None


def is_light(mode: str, limit_mb: Optional[int]) -> bool:
    mode = str(mode or "auto").strip().lower()
    if mode == "light":
        return True
    if mode == "normal":
        return False
    return bool(limit_mb) and limit_mb < LIGHT_MODE_BELOW_MB
