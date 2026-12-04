"""Из какой страны выходит маршрут и не меняется ли IP: проверка перед запросами к Claude, Codex, Copilot и их API."""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

TRACE_URLS = ("https://www.cloudflare.com/cdn-cgi/trace", "https://1.1.1.1/cdn-cgi/trace")
FALLBACK_URL = "https://api.country.is/"
DEFAULT_BLOCKED = ("RU", "BY", "CN", "HK", "IR", "KP", "SY", "CU")
OK_TTL = 600
FAIL_TTL = 60
HISTORY_WINDOW = 24 * 3600

FLAGS_SKIP = {"XX", "T1", ""}


def flag(cc: str) -> str:
    cc = str(cc or "").upper()
    if len(cc) != 2 or not cc.isalpha() or cc in FLAGS_SKIP:
        return "🏳"
    return "".join(chr(0x1F1E6 + ord(ch) - ord("A")) for ch in cc)


def parse_trace(text: str) -> Tuple[str, str]:
    data = {}
    for line in str(text or "").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            data[key.strip()] = value.strip()
    return data.get("loc", "").upper(), data.get("ip", "")


MASK = "•••"


def _proxy_endpoint(raw: str) -> Tuple[str, str, str, str]:
    raw = str(raw or "").strip()
    found = re.search(r"[A-Za-z0-9+.\-]+://\S+", raw)
    url = found.group(0) if found else ("http://" + raw if raw else "")
    try:
        p = urlparse(url)
        query = parse_qs(p.query)
        if p.scheme == "tg" or "t.me/socks" in url.lower():
            return ("socks5", (query.get("server") or [""])[0], (query.get("port") or [""])[0],
                    (query.get("pass") or query.get("password") or [""])[0])
        return p.scheme, p.hostname or "", str(p.port or ""), p.password or ""
    except ValueError:
        return "", "", "", ""


def _is_local(host: str) -> bool:
    return host in ("localhost", "::1") or host.startswith("127.")


def mask_proxy(raw: str) -> str:
    scheme, host, port, _password = _proxy_endpoint(raw)
    if not host:
        return MASK
    return f"{scheme}://{host if _is_local(host) else MASK}" + (f":{port}" if port else "")


def hide_proxy_address(text, raws) -> str:
    out = str(text or "")
    for raw in raws:
        _scheme, host, port, password = _proxy_endpoint(raw)
        if not host or _is_local(host):
            continue
        out = re.sub(r"(?<=://)[^/@\s'\"<>]+(?=@)", MASK, out)
        if len(password) >= 4:
            out = out.replace(password, MASK)
        forms = [host]
        embedded = re.match(r"(\d{1,3})[-.](\d{1,3})[-.](\d{1,3})[-.](\d{1,3})\.(?:nip|sslip)\.io$", host, re.I)
        if embedded:
            forms.append(".".join(embedded.groups()))
        for form in forms:
            out = re.sub(re.escape(form), MASK, out, flags=re.I)
        if port and re.search(r"[A-Za-z]", host):
            out = re.sub(rf"(?<![\d.])(?!127\.)(?:\d{{1,3}}\.){{3}}\d{{1,3}}:{port}(?!\d)", f"{MASK}:{port}", out)
    return out


def parse_blocked(raw) -> frozenset:
    items = raw if isinstance(raw, (list, tuple, set)) else str(raw or "").replace(";", ",").split(",")
    return frozenset(str(x).strip().upper() for x in items if len(str(x).strip()) == 2)


class EgressChecker:

    def __init__(self, fetch: Callable, clock: Callable[[], float] = time.time):
        self._fetch = fetch
        self._clock = clock
        self._cache: Dict[str, Tuple[float, str, str, str]] = {}
        self.history: Dict[str, List[Tuple[float, str]]] = {}
        self._locks: Dict[str, asyncio.Lock] = {}

    @staticmethod
    def key(proxy: str) -> str:
        return proxy or "direct"

    def forget(self, proxy: str = None):
        if proxy is None:
            self._cache.clear()
        else:
            self._cache.pop(self.key(proxy), None)

    def cached(self, proxy: str) -> Optional[Tuple[str, str, str]]:
        hit = self._cache.get(self.key(proxy))
        if not hit:
            return None
        ts, country, ip, err = hit
        ttl = OK_TTL if country else FAIL_TTL
        return (country, ip, err) if self._clock() - ts < ttl else None

    async def country(self, proxy: str = "", force: bool = False) -> Tuple[str, str, str]:
        k = self.key(proxy)
        lock = self._locks.setdefault(k, asyncio.Lock())
        async with lock:
            if not force:
                hit = self.cached(proxy)
                if hit:
                    return hit
            country, ip, err = "", "", ""
            for url in TRACE_URLS:
                try:
                    country, ip = parse_trace(await self._fetch(url, proxy))
                except Exception as exc:
                    err = f"{type(exc).__name__}: {str(exc)[:120]}"
                    continue
                if country:
                    break
            if not country:
                try:
                    data = json.loads(await self._fetch(FALLBACK_URL, proxy))
                    country, ip = str(data.get("country") or "").upper(), str(data.get("ip") or "")
                except Exception as exc:
                    err = err or f"{type(exc).__name__}: {str(exc)[:120]}"
            if country:
                err = ""
                self._remember_ip(k, ip)
            self._cache[k] = (self._clock(), country, ip, err)
            return country, ip, err

    def _remember_ip(self, k: str, ip: str):
        if not ip:
            return
        now = self._clock()
        seen = [item for item in self.history.get(k, []) if now - item[0] < HISTORY_WINDOW]
        if not seen or seen[-1][1] != ip:
            seen.append((now, ip))
        self.history[k] = seen[-20:]

    def changes(self, proxy: str = "") -> int:
        now = self._clock()
        seen = [item for item in self.history.get(self.key(proxy), []) if now - item[0] < HISTORY_WINDOW]
        return max(0, len(seen) - 1)

    def export_history(self) -> dict:
        return {k: [[ts, ip] for ts, ip in v] for k, v in self.history.items()}

    def import_history(self, data) -> None:
        if isinstance(data, dict):
            for k, items in data.items():
                with_ts = [(float(ts), str(ip)) for ts, ip in (items or []) if ip]
                if with_ts:
                    self.history[str(k)] = with_ts[-20:]


def verdict(country: str, err: str, blocked: frozenset, fail_closed: bool) -> Tuple[bool, str]:
    if country:
        if country in blocked:
            return False, f"blocked:{country}"
        return True, ""
    return (not fail_closed), "unknown"
