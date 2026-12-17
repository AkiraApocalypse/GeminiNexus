"""Чистка старых диалогов Antigravity: его собственная команда и брошенные папки brain с копиями медиа."""

import os
import re
import shutil
import stat
import subprocess
import time
from typing import Optional

from gnx import timezone_utils

DAYS = 7
BATCH = 200
_ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_ID_RE = re.compile(rf"^{_ID}$")
_ROW_RE = re.compile(rf"(?m)^[ \t]+({_ID})[ \t]")
_ENV_KEYS = ("PATH", "LANG", "LC_ALL", "TMPDIR", "USERPROFILE", "SYSTEMROOT", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")


def maintenance_env(home: str) -> dict:
    env = {key: os.environ[key] for key in _ENV_KEYS if os.environ.get(key)}
    env["HOME"] = home
    return timezone_utils.cli_env(env)


def matched_ids(listing: str) -> list:
    return list(dict.fromkeys(_ROW_RE.findall(listing or "")))


def clean_commands(binary: str, matched, keep, days: int = DAYS) -> list:
    matched = list(matched or ())
    keep = {str(cid) for cid in keep or ()}
    if not matched:
        return []
    if not keep:
        return [[binary, "conversations", "clean", "--older-than", f"{days}d", "--yes"]]
    rest = [cid for cid in matched if cid not in keep]
    return [[binary, "conversations", "clean", "--yes", *rest[i:i + BATCH]] for i in range(0, len(rest), BATCH)]


def _disk_bytes(st) -> int:
    blocks = getattr(st, "st_blocks", None)
    return blocks * 512 if blocks is not None else st.st_size


def _tree_stats(path: str) -> tuple:
    newest = os.lstat(path).st_mtime
    size = 0

    def failed(err):
        raise err

    for dirpath, dirnames, filenames in os.walk(path, onerror=failed):
        for name in dirnames + filenames:
            st = os.lstat(os.path.join(dirpath, name))
            newest = max(newest, st.st_mtime)
            if stat.S_ISREG(st.st_mode):
                size += _disk_bytes(st)
    return newest, size


def _real_dir(path: str) -> Optional[int]:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    if stat.S_ISDIR(os.fstat(fd).st_mode):
        return fd
    os.close(fd)
    return None


def _conversation_bytes(conversations: str, cid: str) -> int:
    total = 0
    for suffix in (".db", ".db-wal", ".db-shm"):
        try:
            total += _disk_bytes(os.lstat(os.path.join(conversations, cid + suffix)))
        except OSError:
            pass
    return total


def sweep_brain(root: str, keep, days: int = DAYS, now: Optional[float] = None) -> tuple:
    brain = os.path.join(root, "brain")
    conversations = os.path.join(root, "conversations")
    conv_fd = _real_dir(conversations)
    brain_fd = _real_dir(brain) if conv_fd is not None else None
    try:
        if conv_fd is None or brain_fd is None:
            return 0, 0
        pinned = os.path.isdir(f"/proc/self/fd/{brain_fd}") and os.stat in os.supports_dir_fd
        names = os.listdir(brain_fd if pinned else brain)
        cutoff = (time.time() if now is None else now) - days * 86400
        keep = {str(cid) for cid in keep or ()}
        removed = freed = 0
        for name in names:
            if name in keep or not _ID_RE.match(name):
                continue
            try:
                if pinned:
                    os.stat(name + ".db", dir_fd=conv_fd, follow_symlinks=False)
                elif os.path.lexists(os.path.join(conversations, name + ".db")):
                    continue
                else:
                    raise FileNotFoundError
                continue
            except FileNotFoundError:
                pass
            except OSError:
                continue
            path = f"/proc/self/fd/{brain_fd}/{name}" if pinned else os.path.join(brain, name)
            try:
                if not stat.S_ISDIR(os.lstat(path).st_mode):
                    continue
                newest, size = _tree_stats(path)
                if newest > cutoff:
                    continue
                shutil.rmtree(path)
            except OSError:
                continue
            removed += 1
            freed += size
        return removed, freed
    finally:
        for fd in (conv_fd, brain_fd):
            if fd is not None:
                os.close(fd)


def _agy_error(done) -> str:
    return " ".join(str(done.stderr or done.stdout or "").split())[:300] or f"agy exit {done.returncode}"


def run_cleanup(binary: str, root: str, home: str, keep, days: int = DAYS, run=subprocess.run, now: Optional[float] = None) -> dict:
    env = maintenance_env(home)
    result = {"conversations": 0, "brain": 0, "freed": 0, "error": ""}
    conversations = os.path.join(root, "conversations")

    def agy(cmd):
        return run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=300, env=env, cwd=home,
                   stdin=subprocess.DEVNULL)

    try:
        listing = agy([binary, "conversations", "clean", "--older-than", f"{days}d", "--dry-run"])
        if listing.returncode != 0:
            result["error"] = _agy_error(listing)
        else:
            matched = matched_ids(listing.stdout)
            sizes = {cid: _conversation_bytes(conversations, cid) for cid in matched}
            for cmd in clean_commands(binary, matched, keep, days):
                done = agy(cmd)
                if done.returncode != 0:
                    result["error"] = _agy_error(done)
            gone = [cid for cid in matched if not os.path.lexists(os.path.join(conversations, cid + ".db"))]
            result["conversations"] = len(gone)
            result["freed"] = sum(sizes[cid] for cid in gone)
    except (OSError, subprocess.SubprocessError) as e:
        result["error"] = f"{type(e).__name__}: {e}"[:300]
    folders, freed = sweep_brain(root, keep, days, now)
    result["brain"] = folders
    result["freed"] += freed
    return result
