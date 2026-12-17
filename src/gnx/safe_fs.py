"""Запись файлов, которую нельзя перенаправить ссылками из песочницы агента."""

from __future__ import annotations

import contextlib
import errno
import os
import secrets
import stat
from typing import IO, Optional

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_DIRECTORY = getattr(os, "O_DIRECTORY", 0)


class UnsafePath(PermissionError):
    pass


def _inside(path: str, root: str) -> bool:
    root = root.rstrip(os.sep) or os.sep
    return path == root or path.startswith(root + os.sep)


def _check_name(name: str) -> str:
    name = str(name or "")
    if not name or name in {".", ".."} or "/" in name or "\x00" in name:
        raise UnsafePath(f"bad file name {name!r}")
    return name


def _relative_parts(dir_path: str, root: str) -> list:
    target = os.path.abspath(dir_path)
    for base in (os.path.abspath(root), os.path.realpath(root)):
        if _inside(target, base):
            rel = os.path.relpath(target, base)
            parts = [] if rel == os.curdir else rel.split(os.sep)
            if any(p in ("", os.curdir, os.pardir) for p in parts):
                raise UnsafePath(f"{dir_path} leaves {root}")
            return parts
    raise UnsafePath(f"{dir_path} leaves {root}")


def open_dir(dir_path: str, root: str, *, create: bool = True, mode: int = 0o700) -> int:
    parts = _relative_parts(dir_path, root)
    fd = os.open(os.path.realpath(root), os.O_RDONLY | _DIRECTORY | _CLOEXEC)
    try:
        for part in parts:
            if create:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, mode, dir_fd=fd)
            try:
                nfd = os.open(part, os.O_RDONLY | _DIRECTORY | _NOFOLLOW | _CLOEXEC, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise UnsafePath(f"{dir_path}: '{part}' is a link or not a folder") from exc
                raise
            os.close(fd)
            fd = nfd
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_new(dir_path: str, name: str, root: str, *, mode: int = 0o600) -> IO[bytes]:
    name = _check_name(name)
    dfd = open_dir(dir_path, root)
    try:
        fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | _NOFOLLOW | _CLOEXEC, mode, dir_fd=dfd)
    finally:
        os.close(dfd)
    return os.fdopen(fd, "w+b")


def write_bytes(path: str, data: bytes, root: str, *, mode: int = 0o600) -> str:
    dir_path, name = os.path.split(os.path.abspath(path))
    name = _check_name(name)
    dfd = open_dir(dir_path, root)
    tmp = f".{name[:80]}.{secrets.token_hex(6)}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW | _CLOEXEC, mode, dir_fd=dfd)
        with os.fdopen(fd, "wb") as fh:
            fh.write(bytes(data))
        os.replace(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp, dir_fd=dfd)
        raise
    finally:
        os.close(dfd)
    return path


def write_text(path: str, text: str, root: str, *, mode: int = 0o600, encoding: str = "utf-8") -> str:
    return write_bytes(path, str(text).encode(encoding), root, mode=mode)


def read_bytes(path: str, root: str, *, max_bytes: int = 4 * 1024 * 1024) -> Optional[bytes]:
    fh = _open_plain(path, root)
    if fh is None:
        return None
    with fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            return None
        return fh.read(max_bytes + 1)[:max_bytes]


def head_bytes(path: str, root: str, size: int = 16) -> Optional[bytes]:
    fh = _open_plain(path, root)
    if fh is None:
        return None
    with fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            return None
        return fh.read(max(0, int(size)))


def _open_plain(path: str, root: str):
    dir_path, name = os.path.split(os.path.abspath(path))
    try:
        name = _check_name(name)
        dfd = open_dir(dir_path, root, create=False)
    except (OSError, UnsafePath):
        return None
    try:
        fd = os.open(name, os.O_RDONLY | _NOFOLLOW | _CLOEXEC | getattr(os, "O_NONBLOCK", 0), dir_fd=dfd)
    except OSError:
        return None
    finally:
        os.close(dfd)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None
    return os.fdopen(fd, "rb")


def open_plain(path: str, root: str) -> Optional[IO[bytes]]:
    return _open_plain(path, root)


def copy_new(src: str, dir_path: str, name: str, root: str, *, mode: int = 0o600) -> str:
    with open(src, "rb") as source, open_new(dir_path, name, root, mode=mode) as target:
        try:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                target.write(chunk)
        except BaseException:
            with contextlib.suppress(Exception):
                remove(os.path.join(dir_path, name), root)
            raise
    return os.path.join(dir_path, name)


def read_text(path: str, root: str, *, max_bytes: int = 4 * 1024 * 1024, encoding: str = "utf-8") -> Optional[str]:
    data = read_bytes(path, root, max_bytes=max_bytes)
    return None if data is None else data.decode(encoding, errors="replace")


def remove(path: str, root: str) -> bool:
    dir_path, name = os.path.split(os.path.abspath(path))
    name = _check_name(name)
    try:
        dfd = open_dir(dir_path, root, create=False)
    except (FileNotFoundError, UnsafePath):
        return False
    try:
        os.unlink(name, dir_fd=dfd)
        return True
    except OSError:
        return False
    finally:
        os.close(dfd)


def symlink(target: str, path: str, root: str) -> None:
    dir_path, name = os.path.split(os.path.abspath(path))
    name = _check_name(name)
    dfd = open_dir(dir_path, root)
    try:
        os.symlink(target, name, dir_fd=dfd)
    finally:
        os.close(dfd)


def private_dir(path: str, *, mode: int = 0o700) -> str:
    with contextlib.suppress(FileExistsError):
        os.mkdir(path, mode)
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode):
        raise UnsafePath(f"{path} is not a plain folder")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        raise UnsafePath(f"{path} belongs to another user")
    if stat.S_IMODE(st.st_mode) != mode:
        os.chmod(path, mode)
    return os.path.realpath(path)
