"""Изоляция CLI-агентов от файлов бота средствами ядра Linux (Landlock)."""

from __future__ import annotations

import json
import os
import sys
from typing import Iterable, List, Optional, Tuple

ENV_KEY = "GNX_LANDLOCK"

LAUNCHER_SRC = r'''
import ctypes, json, os, struct, sys
def main():
    cmd = sys.argv[1:]
    if not cmd:
        sys.exit("[landlock] no command")
    strict = False
    try:
        spec = json.loads(os.environ.pop("GNX_LANDLOCK", "") or "{}")
        strict = bool(spec.get("strict"))
        deny = [os.path.realpath(p) for p in spec.get("deny", []) if p]
        allow_files = [os.path.realpath(p) for p in spec.get("allow_files", []) if p and os.path.exists(p)]
        write_roots = [os.path.realpath(p) for p in spec.get("write_roots", []) if p] if "write_roots" in spec else None
        libc = ctypes.CDLL(None, use_errno=True)
        sc = libc.syscall
        sc.restype = ctypes.c_long
        abi = sc(444, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
        if abi < 1:
            raise OSError(ctypes.get_errno(), "landlock unsupported")
        handled = (1 << 13) - 1
        if abi >= 2: handled |= 1 << 13
        if abi >= 3: handled |= 1 << 14
        if abi >= 5: handled |= 1 << 15
        file_rights = handled & ((1 << 0) | (1 << 1) | (1 << 2) | (1 << 14) | (1 << 15))
        walk_rights = handled & (1 << 3)
        read_rights = handled & ((1 << 0) | (1 << 2) | (1 << 3))
        rest_rights = handled if write_roots is None else read_rights

        isolate = bool(spec.get("isolate"))
        net = 3 if (isolate and abi >= 4) else 0
        scoped = 3 if (isolate and abi >= 6) else 0
        if abi >= 6:
            raw = struct.pack("<QQQ", handled, net, scoped)
        elif abi >= 4:
            raw = struct.pack("<QQ", handled, net)
        else:
            raw = struct.pack("<Q", handled)
        attr = ctypes.create_string_buffer(raw, len(raw))
        rfd = sc(444, attr, ctypes.c_size_t(len(raw)), ctypes.c_uint32(0))
        if rfd < 0:
            raise OSError(ctypes.get_errno(), "landlock_create_ruleset")

        def add(path, rights):
            try:
                fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except OSError:
                return
            try:
                is_dir = os.path.isdir(path)
                pb = ctypes.create_string_buffer(struct.pack("<Qi", rights if is_dir else (rights & file_rights), fd), 12)
                if sc(445, ctypes.c_int(rfd), ctypes.c_int(1), pb, ctypes.c_uint32(0)) < 0:
                    err = ctypes.get_errno()
                    print(f"[landlock] rule {path}: errno {err}", file=sys.stderr)
            finally:
                os.close(fd)

        def under(p, d):
            return p == d or p.startswith(d.rstrip("/") + "/")

        def grant(path):
            if path != "/" and os.path.islink(path):
                return
            if any(under(path, d) for d in deny):
                return
            if any(under(d, path) for d in deny):
                add(path, walk_rights)
                try:
                    names = os.listdir(path)
                except OSError:
                    return
                for name in names:
                    grant(os.path.join(path, name))
                return
            add(path, rest_rights)

        grant("/")
        for f in allow_files:
            add(f, rest_rights)
        for w in write_roots or []:
            if os.path.exists(w):
                add(w, handled)
        if libc.prctl(38, 1, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "no_new_privs")
        if sc(446, ctypes.c_int(rfd), ctypes.c_uint32(0)) < 0:
            raise OSError(ctypes.get_errno(), "landlock_restrict_self")
        os.close(rfd)
    except Exception as exc:
        print(f"[landlock] not applied: {exc}", file=sys.stderr)
        if strict:
            sys.exit(1)
    os.execvp(cmd[0], cmd)
main()
'''

_ABI_CACHE: Optional[int] = None


def supported_abi() -> int:
    global _ABI_CACHE
    if _ABI_CACHE is not None:
        return _ABI_CACHE
    abi = 0
    if sys.platform.startswith("linux"):
        try:
            import ctypes

            libc = ctypes.CDLL(None, use_errno=True)
            libc.syscall.restype = ctypes.c_long
            abi = int(libc.syscall(444, None, ctypes.c_size_t(0), ctypes.c_uint32(1)))
        except Exception:
            abi = 0
    _ABI_CACHE = max(0, abi)
    return _ABI_CACHE


def find_heroku_installs(home: str, extra: Iterable[str] = ()) -> List[str]:
    found = {os.path.realpath(p) for p in extra if p and os.path.isdir(p)}
    try:
        level1 = [os.path.join(home, n) for n in os.listdir(home)]
    except OSError:
        level1 = []
    candidates = []
    for d in level1:
        if os.path.isdir(d) and not os.path.islink(d):
            candidates.append(d)
            try:
                candidates += [os.path.join(d, n) for n in os.listdir(d) if os.path.isdir(os.path.join(d, n))]
            except OSError:
                pass
    for d in candidates:
        try:
            names = set(os.listdir(d))
        except OSError:
            continue
        has_pkg = bool(names & {"heroku", "hikka"})
        has_secret = "sessions" in names or "database.db" in names or any(
            n.startswith("config-") and n.endswith(".json") for n in names
        )
        if has_pkg and has_secret:
            found.add(os.path.realpath(d))
    return sorted(found)


def wrap(cmd: List[str], env: dict, deny: Iterable[str], allow_files: Iterable[str] = (),
         python: str = "", isolate: bool = False, strict: bool = False,
         write_roots: Optional[Iterable[str]] = None) -> Tuple[List[str], dict]:
    spec = {"deny": sorted({p for p in deny if p}), "allow_files": sorted({p for p in allow_files if p}),
            "isolate": bool(isolate), "strict": bool(strict)}
    if write_roots is not None:
        spec["write_roots"] = sorted({p for p in write_roots if p})
    env = dict(env or {})
    env[ENV_KEY] = json.dumps(spec)
    return [python or sys.executable or "python3", "-I", "-c", LAUNCHER_SRC, *cmd], env
