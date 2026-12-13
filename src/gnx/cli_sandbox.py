"""Песочница для agy на пространствах имён: он сам монтирует папки, поэтому правила Landlock на файлы ему не подходят."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from typing import Iterable, List, Optional, Tuple

STAGE1_SH = r'''
set -eu
umask 022
stage=$(mktemp -d /var/tmp/gnx-sb.XXXXXX)
trap 'umount -l "$stage" 2>/dev/null; rmdir "$stage" 2>/dev/null' EXIT
mount -t tmpfs -o size=1m,mode=700 gnx-sb "$stage"
touch "$stage/empty"
plan="$stage/plan"
touch "$plan"
n=0
tab=$(printf '\t')
keep() {
  [ -e "$1" ] || return 0
  n=$((n+1))
  if [ -d "$1" ]; then mkdir "$stage/k$n"; else touch "$stage/k$n"; fi
  mount --bind "$1" "$stage/k$n"
  if [ -n "${3:-}" ] && [ "$(stat -L -c '%d:%i' "$stage/k$n")" != "$3" ]; then
    echo "gnx-sandbox: $1 was replaced while the sandbox was starting" >&2
    exit 97
  fi
  printf '%s\t%s\t%s\n' "$stage/k$n" "$1" "$2" >> "$plan"
}
cover() {
  if [ -d "$1" ] && [ ! -L "$1" ]; then mount -t tmpfs -o size=4m,mode=755 gnx-hidden "$1"
  elif [ -e "$1" ] && [ ! -L "$1" ]; then mount --bind "$stage/empty" "$1"; fi
}
while IFS="$tab" read -r p id; do [ -n "$p" ] && keep "$p" ro "$id"; done <<EOF
${GNX_SB_RO:-}
EOF
while IFS="$tab" read -r p id; do [ -n "$p" ] && keep "$p" rw "$id"; done <<EOF
${GNX_SB_RW:-}
EOF
while IFS="$tab" read -r p id; do [ -n "$p" ] && keep "$p" ro "$id"; done <<EOF
${GNX_SB_ROLATE:-}
EOF
while IFS="$tab" read -r p id; do [ -n "$p" ] && keep "$p" rw "$id"; done <<EOF
${GNX_SB_SOCK:-}
EOF
for dv in null zero full random urandom tty; do keep "/dev/$dv" rw; done
[ -n "${GNX_SB_HOME:-}" ] && cover "$GNX_SB_HOME"
while IFS= read -r p; do [ -n "$p" ] && cover "$p"; done <<EOF
${GNX_SB_HIDE:-}
EOF
mount -t tmpfs -o mode=755,size=1m gnx-dev /dev
mkdir /dev/pts /dev/shm
mount -t devpts -o newinstance,ptmxmode=0666,mode=620 devpts /dev/pts
ln -s pts/ptmx /dev/ptmx
mount -t tmpfs -o mode=1777,size=64m gnx-shm /dev/shm
ln -s /proc/self/fd /dev/fd
ln -s /proc/self/fd/0 /dev/stdin
ln -s /proc/self/fd/1 /dev/stdout
ln -s /proc/self/fd/2 /dev/stderr
mount -t tmpfs -o mode=755,size=8m gnx-run /run
mount -t tmpfs -o mode=1777,size=1g gnx-tmp /tmp
rw_paths=""
tab=$(printf '\t')
while IFS="$tab" read -r src dst mode; do
  [ -n "$src" ] || continue
  parent=$(dirname "$dst")
  [ -d "$parent" ] || mkdir -p "$parent"
  if [ -d "$src" ]; then [ -d "$dst" ] || mkdir -p "$dst"; else [ -e "$dst" ] || touch "$dst"; fi
  mount --bind "$src" "$dst"
  if [ "$mode" = ro ]; then mount -o remount,bind,ro "$dst"; else rw_paths="$rw_paths
$dst"; fi
done < "$plan"
mount --bind /proc/sys /proc/sys
mount -o remount,bind,ro /proc/sys
mount --bind /sys /sys
mount -o remount,bind,ro /sys
[ -n "${GNX_SB_HOME:-}" ] && mount -o remount,ro "$GNX_SB_HOME" 2>/dev/null || true
umount -l "$stage"
rmdir "$stage" 2>/dev/null || true
trap - EXIT
while read -r dev mp fstype rest; do
  case "$fstype" in
    ext2|ext3|ext4|xfs|btrfs|f2fs|vfat|exfat|zfs|overlay|fuseblk|nfs|nfs4|cifs|jfs|reiserfs) ;;
    *) continue ;;
  esac
  mp=$(printf '%b' "$(printf '%s' "$mp" | sed 's/\\0*\([0-7][0-7][0-7]\)/\\0\1/g')")
  case "$rw_paths
" in *"
$mp
"*) continue ;; esac
  mount -o remount,bind,ro "$mp" 2>/dev/null || true
done < /proc/self/mounts
py=$GNX_SB_PY
ports=$GNX_SB_PORTS
netlock=$GNX_SB_NETLOCK
unset GNX_SB_RO GNX_SB_RW GNX_SB_ROLATE GNX_SB_SOCK GNX_SB_HOME GNX_SB_HIDE GNX_SB_PY GNX_SB_PORTS GNX_SB_NETLOCK
exec unshare --user --map-root-user --mount "$py" -I -c "$netlock" "$ports" "$@"
'''

NETLOCK_SRC = r'''
import ctypes, os, struct, sys
ports = [int(p) for p in sys.argv[1].split(",") if p.strip()]
cmd = sys.argv[2:]
try:
    libc = ctypes.CDLL(None, use_errno=True)
    abi = libc.syscall(444, None, 0, 1)
    if abi >= 4:
        scoped = 3 if abi >= 6 else 0
        attr = struct.pack("<QQQ", 0, 2, scoped) if abi >= 6 else struct.pack("<QQ", 0, 2)
        fd = libc.syscall(444, ctypes.c_char_p(attr), len(attr), 0)
        if fd >= 0:
            for p in ports:
                libc.syscall(445, fd, 2, ctypes.c_char_p(struct.pack("<QQ", 2, p)), 0)
            libc.prctl(38, 1, 0, 0, 0)
            libc.syscall(446, fd, 0)
except Exception:
    pass
os.execvp(cmd[0], cmd)
'''

DEFAULT_TCP_PORTS = (443, 80, 53)
SYSTEM_SECRETS = ("/etc/shadow", "/etc/gshadow", "/etc/shadow-", "/etc/gshadow-", "/etc/x-ui", "/usr/local/x-ui/bin",
                  "/etc/ssh/ssh_host_rsa_key", "/etc/ssh/ssh_host_ecdsa_key", "/etc/ssh/ssh_host_ed25519_key",
                  "/etc/ssh/ssh_host_dsa_key", "/etc/sudoers", "/etc/sudoers.d")

_probe_lock = threading.Lock()
_probe_result: Optional[bool] = None
_probe_error = ""


def _lines(paths: Iterable[str]) -> str:
    out = []
    for p in paths or ():
        p = str(p or "")
        if p and "\n" not in p and "\t" not in p:
            out.append(p)
    return "\n".join(dict.fromkeys(out))


class SandboxPathChanged(RuntimeError):
    pass


def _inside(path: str, root: str) -> bool:
    root = root.rstrip(os.sep) or os.sep
    return path == root or path.startswith(root + os.sep)


def _pin(path: str, roots: Optional[List[str]]) -> str:
    flags = (getattr(os, "O_PATH", 0) or os.O_RDONLY) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return ""
    try:
        st = os.fstat(fd)
        if roots is not None:
            try:
                real = os.readlink(f"/proc/self/fd/{fd}")
            except OSError:
                real = os.path.realpath(path)
            if not any(_inside(real, os.path.realpath(r)) for r in roots if r):
                raise SandboxPathChanged(f"{path} leads outside its allowed folders (to {real})")
        return f"{st.st_dev}:{st.st_ino}"
    finally:
        os.close(fd)


def _pinned_lines(paths: Iterable[str], roots: Optional[List[str]] = None) -> str:
    out = {}
    for p in paths or ():
        p = str(p or "")
        if p and "\n" not in p and "\t" not in p and p not in out:
            pid = _pin(p, roots)
            if pid:
                out[p] = pid
    return "\n".join(f"{p}\t{pid}" for p, pid in out.items())


def _resolver_target(path: str = "/etc/resolv.conf", run: str = "/run") -> str:
    try:
        if not os.path.islink(path):
            return ""
        real = os.path.realpath(path)
        return real if os.path.isfile(real) and _inside(real, os.path.realpath(run)) else ""
    except OSError:
        return ""


def wrap(cmd: List[str], env: dict, *, home: str = "", keep_ro: Iterable[str] = (), keep_rw: Iterable[str] = (),
         hide: Iterable[str] = (), sockets: Iterable[str] = (), tcp_ports: Iterable[int] = DEFAULT_TCP_PORTS,
         python: str = "", rw_roots: Optional[Iterable[str]] = None,
         keep_ro_late: Iterable[str] = ()) -> Tuple[List[str], dict]:
    unshare = shutil.which("unshare") or "unshare"
    python = python or shutil.which("python3") or "/usr/bin/python3"
    keep_ro = [*list(keep_ro or ()), python, os.path.realpath(python)]
    resolver = _resolver_target()
    if resolver:
        keep_ro.append(resolver)
    new_env = dict(env or {})
    new_env.update({
        "GNX_SB_HOME": str(home or ""),
        "GNX_SB_RO": _pinned_lines(keep_ro),
        "GNX_SB_RW": _pinned_lines(keep_rw, None if rw_roots is None else [str(r) for r in rw_roots if r]),
        "GNX_SB_ROLATE": _pinned_lines(keep_ro_late),
        "GNX_SB_SOCK": _pinned_lines(sockets),
        "GNX_SB_HIDE": _lines(hide),
        "GNX_SB_PY": python,
        "GNX_SB_PORTS": ",".join(str(int(p)) for p in dict.fromkeys(tcp_ports or ()) if 0 < int(p) < 65536),
        "GNX_SB_NETLOCK": NETLOCK_SRC,
    })
    full = [unshare, "--mount", "--pid", "--kill-child", "--mount-proc", "sh", "-c", STAGE1_SH, "gnx-sandbox",
            *list(cmd)]
    return full, new_env


def available(python: str = "") -> bool:
    global _probe_result, _probe_error
    with _probe_lock:
        if _probe_result is not None:
            return _probe_result
        ok = False
        if os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0 and shutil.which("unshare") \
                and os.path.isdir("/var/tmp"):
            cmd, env = wrap(["sh", "-c", "test -w /tmp && ! test -w /etc && echo gnx-sandbox-ok"],
                            {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}, python=python)
            try:
                res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=20)
                ok = res.returncode == 0 and "gnx-sandbox-ok" in res.stdout
                _probe_error = "" if ok else (res.stderr or res.stdout or f"exit {res.returncode}").strip()[-300:]
            except Exception as exc:
                _probe_error = f"{type(exc).__name__}: {exc}"[:300]
        else:
            _probe_error = "needs root and util-linux unshare"
        _probe_result = ok
        return ok


def probe_error() -> str:
    return _probe_error


def known() -> Optional[bool]:
    return _probe_result
