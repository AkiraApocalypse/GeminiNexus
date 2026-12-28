"""Запуск и гарантированное завершение подпроцессов с таймаутом и очисткой группы процессов."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import sys


def _is_windows() -> bool:
    return sys.platform in ("win32", "cygwin")


SUBPROCESS_GROUP_KWARGS: dict[str, bool] = {} if _is_windows() else {"start_new_session": True}


def _owned_pgid(pid) -> int | None:
    if _is_windows() or not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    try:
        pgid = os.getpgid(pid)
    except OSError:
        return None
    if pgid == pid and pgid != os.getpgrp():
        return pgid
    return None


def _kill_pgid(pgid: int) -> None:
    with contextlib.suppress(OSError):
        os.killpg(pgid, signal.SIGKILL)


def kill_process_tree(proc, pgid: int | None = None) -> None:
    pid = getattr(proc, "pid", None)
    if _is_windows():
        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
            with contextlib.suppress(Exception):
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=10)
    else:
        target_pgid = pgid
        if target_pgid is None and isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
            with contextlib.suppress(OSError):
                cand = os.getpgid(pid)
                if cand != os.getpgrp():
                    target_pgid = cand
        if target_pgid is not None and target_pgid != os.getpgrp():
            _kill_pgid(target_pgid)
    with contextlib.suppress(Exception):
        proc.kill()


async def communicate_or_kill(proc, timeout: float, input_bytes: bytes | None = None):
    pgid = _owned_pgid(getattr(proc, "pid", None))
    coro = proc.communicate() if input_bytes is None else proc.communicate(input_bytes)
    try:
        return await asyncio.wait_for(coro, timeout=timeout)
    except BaseException:
        if _is_windows():
            if getattr(proc, "returncode", None) is None:
                await asyncio.to_thread(kill_process_tree, proc, pgid)
        else:
            if pgid is not None:
                _kill_pgid(pgid)
            if getattr(proc, "returncode", None) is None:
                kill_process_tree(proc, pgid)
        if getattr(proc, "returncode", None) is None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), timeout=2)
        raise
