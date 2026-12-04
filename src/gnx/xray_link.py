"""«Свой VPN»: ссылка vless:// и собственный xray с локальным входом."""

from __future__ import annotations

import asyncio
import contextlib
import glob
import hashlib
import io
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import zipfile
from typing import Dict, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

XRAY_SEARCH = ("/usr/local/x-ui/bin/xray-linux-*", "/usr/local/bin/xray", "/usr/bin/xray", "/opt/xray/xray",
               "/usr/local/share/xray/xray")
RELEASE_API = "https://api.github.com/repos/XTLS/Xray-core/releases/latest"
_ARCH_ASSETS = {
    "x86_64": "Xray-linux-64.zip", "amd64": "Xray-linux-64.zip",
    "aarch64": "Xray-linux-arm64-v8a.zip", "arm64": "Xray-linux-arm64-v8a.zip",
    "armv7l": "Xray-linux-arm32-v7a.zip", "armv8l": "Xray-linux-arm32-v7a.zip",
    "i686": "Xray-linux-32.zip", "i386": "Xray-linux-32.zip",
}


class LinkError(ValueError):
    pass


def is_vless(value: str) -> bool:
    return str(value or "").strip().lower().startswith("vless://")


def parse_vless(link: str) -> Dict:
    raw = str(link or "").strip()
    if not is_vless(raw):
        raise LinkError("ссылка должна начинаться с vless://")
    parsed = urlparse(raw)
    uuid = unquote(parsed.username or "")
    host = parsed.hostname or ""
    try:
        port = parsed.port
    except ValueError:
        port = None
    if not uuid or not re.fullmatch(r"[\w.\-]{1,64}", uuid):
        raise LinkError("в ссылке нет UUID")
    if not host or not port:
        raise LinkError("в ссылке нет адреса или порта сервера")
    q = {k: (v[0] if v else "") for k, v in parse_qs(parsed.query, keep_blank_values=True).items()}
    net = (q.get("type") or "tcp").lower()
    if net == "http":
        net = "xhttp" if q.get("mode") else "h2"
    sec = (q.get("security") or "none").lower()
    if sec not in {"none", "tls", "reality"}:
        raise LinkError(f"security={sec} не поддерживается (нужно none, tls или reality)")
    if sec == "reality" and not q.get("pbk"):
        raise LinkError("для reality в ссылке нужен pbk (публичный ключ)")
    return {
        "uuid": uuid, "host": host, "port": int(port), "network": net, "security": sec,
        "flow": q.get("flow", ""), "sni": q.get("sni") or q.get("peer") or "", "fp": q.get("fp", ""),
        "alpn": [a for a in (q.get("alpn") or "").split(",") if a], "pbk": q.get("pbk", ""), "sid": q.get("sid", ""),
        "spx": q.get("spx", ""), "pqv": q.get("pqv", ""), "path": q.get("path", ""), "host_header": q.get("host", ""),
        "service": q.get("serviceName", ""), "mode": q.get("mode", ""), "header": q.get("headerType", ""),
        "insecure": q.get("allowInsecure", "") in {"1", "true"}, "name": unquote(parsed.fragment or ""),
    }


def _stream(p: Dict) -> Dict:
    s: Dict = {"network": p["network"], "security": p["security"]}
    if p["security"] == "tls":
        tls = {"serverName": p["sni"] or p["host"], "allowInsecure": p["insecure"]}
        if p["fp"]:
            tls["fingerprint"] = p["fp"]
        if p["alpn"]:
            tls["alpn"] = p["alpn"]
        s["tlsSettings"] = tls
    elif p["security"] == "reality":
        r = {"serverName": p["sni"], "fingerprint": p["fp"] or "chrome", "publicKey": p["pbk"], "shortId": p["sid"],
             "spiderX": p["spx"]}
        if p["pqv"]:
            r["mldsa65Verify"] = p["pqv"]
        s["realitySettings"] = r
    net = p["network"]
    if net == "ws":
        s["wsSettings"] = {"path": p["path"] or "/", **({"host": p["host_header"]} if p["host_header"] else {})}
    elif net == "grpc":
        s["grpcSettings"] = {"serviceName": p["service"], "multiMode": p["mode"] == "multi"}
    elif net == "xhttp":
        s["xhttpSettings"] = {"path": p["path"] or "/", "mode": p["mode"] or "auto",
                              **({"host": p["host_header"]} if p["host_header"] else {})}
    elif net == "httpupgrade":
        s["httpupgradeSettings"] = {"path": p["path"] or "/", **({"host": p["host_header"]} if p["host_header"] else {})}
    elif net == "tcp" and p["header"] == "http":
        s["tcpSettings"] = {"header": {"type": "http", "request": {
            "path": [p["path"] or "/"], "headers": {"Host": [p["host_header"] or p["host"]]}}}}
    return s


def build_config(link: str, http_port: int, socks_port: int) -> Dict:
    p = parse_vless(link)
    user = {"id": p["uuid"], "encryption": "none"}
    if p["flow"]:
        user["flow"] = p["flow"]
    return {
        "log": {"loglevel": "warning"},
        "inbounds": [
            {"tag": "http-in", "listen": "127.0.0.1", "port": int(http_port), "protocol": "http"},
            {"tag": "socks-in", "listen": "127.0.0.1", "port": int(socks_port), "protocol": "socks",
             "settings": {"udp": True}},
        ],
        "outbounds": [
            {"tag": "vless-out", "protocol": "vless",
             "settings": {"vnext": [{"address": p["host"], "port": p["port"], "users": [user]}]},
             "streamSettings": _stream(p)},
        ],
    }


def describe(link: str) -> str:
    try:
        p = parse_vless(link)
    except LinkError:
        return "vless"
    name = re.sub(re.escape(p["host"]), "•••", p["name"] or "", flags=re.I)
    name = re.sub(r"(?<!\d)(?:\d{1,3}[.\-]){3}\d{1,3}(?!\d)", "•••", name)
    return f"vless · {name or '•••'} · {p['network']}/{p['security']}"


def free_port() -> int:
    with contextlib.closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def find_xray(extra: Tuple[str, ...] = ()) -> str:
    for cand in (*extra, shutil.which("xray") or ""):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    for pattern in XRAY_SEARCH:
        for cand in sorted(glob.glob(pattern)):
            if os.path.isfile(cand) and os.access(cand, os.X_OK) and not cand.endswith((".dat", ".json")):
                return cand
    return ""


def xray_version(binary: str) -> str:
    try:
        out = subprocess.run([binary, "version"], capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return ""
    m = re.search(r"Xray\s+([\w.\-]+)", out or "")
    return m.group(1) if m else ""


def test_config(binary: str, config: Dict) -> Tuple[bool, str]:
    try:
        res = subprocess.run([binary, "run", "-test", "-config", "stdin:"], input=json.dumps(config),
                             capture_output=True, text=True, timeout=20)
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    text = (res.stdout or "") + (res.stderr or "")
    ok = res.returncode == 0 and "Configuration OK" in text
    return ok, "" if ok else text.strip()[-400:]


def asset_name(machine: str = "") -> str:
    return _ARCH_ASSETS.get((machine or platform.machine()).lower(), "")


def download_xray(dest_dir: str, fetch_json, fetch_bytes, machine: str = "") -> str:
    name = asset_name(machine)
    if not name:
        raise RuntimeError(f"нет сборки Xray для процессора {machine or platform.machine()}")
    release = fetch_json(RELEASE_API)
    assets = {a.get("name"): a.get("browser_download_url") for a in (release or {}).get("assets", [])}
    if name not in assets or f"{name}.dgst" not in assets:
        raise RuntimeError(f"в последнем релизе Xray нет {name} или его .dgst")
    digest_text = fetch_bytes(assets[f"{name}.dgst"]).decode("utf-8", "replace")
    m = re.search(r"SHA2?-?256\s*=\s*([0-9a-fA-F]{64})", digest_text)
    if not m:
        raise RuntimeError("в .dgst нет SHA-256")
    data = fetch_bytes(assets[name])
    if hashlib.sha256(data).hexdigest().lower() != m.group(1).lower():
        raise RuntimeError("контрольная сумма архива Xray не совпала - файл не установлен")
    os.makedirs(dest_dir, mode=0o700, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        member = next((n for n in zf.namelist() if os.path.basename(n) == "xray"), None)
        if not member:
            raise RuntimeError("в архиве нет файла xray")
        target = os.path.join(dest_dir, "xray")
        tmp = target + ".tmp"
        with zf.open(member) as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst)
        os.chmod(tmp, 0o755)
        os.replace(tmp, target)
    return os.path.join(dest_dir, "xray")


class XrayRunner:

    def __init__(self, state_dir: str):
        self.state_dir = state_dir
        self.proc: Optional[asyncio.subprocess.Process] = None
        self.link = ""
        self.http_port = 0
        self.socks_port = 0
        self.error = ""
        self._lock = asyncio.Lock()

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    def http_url(self) -> str:
        return f"http://127.0.0.1:{self.http_port}" if self.alive and self.http_port else ""

    async def ensure(self, binary: str, link: str) -> str:
        async with self._lock:
            if self.alive and self.link == link:
                return self.http_url()
            await self._stop_locked()
            if not binary:
                self.error = "xray не найден на сервере"
                return ""
            http_port, socks_port = free_port(), free_port()
            try:
                config = build_config(link, http_port, socks_port)
            except LinkError as exc:
                self.error = str(exc)
                return ""
            ok, err = await asyncio.to_thread(test_config, binary, config)
            if not ok:
                self.error = f"xray не принял конфиг: {err}"
                return ""
            os.makedirs(self.state_dir, mode=0o700, exist_ok=True)
            path = os.path.join(self.state_dir, "xray.json")
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(config, fh)
            log = open(os.path.join(self.state_dir, "xray.log"), "ab")
            try:
                self.proc = await asyncio.create_subprocess_exec(
                    binary, "run", "-config", path, stdout=log, stderr=log, stdin=asyncio.subprocess.DEVNULL,
                    start_new_session=True)
            finally:
                log.close()
            self.link, self.http_port, self.socks_port, self.error = link, http_port, socks_port, ""
            for _ in range(40):
                if not self.alive:
                    break
                with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", http_port), timeout=0.2):
                    return self.http_url()
                await asyncio.sleep(0.1)
            self.error = "xray не запустился (см. xray.log)"
            await self._stop_locked()
            return ""

    async def _stop_locked(self):
        proc, self.proc = self.proc, None
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.terminate()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 5)
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
        self.link, self.http_port, self.socks_port = "", 0, 0

    async def stop(self):
        async with self._lock:
            await self._stop_locked()

