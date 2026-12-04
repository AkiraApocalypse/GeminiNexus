"""Проверка TLS и защита веб-инструментов от обращений к внутренним адресам (SSRF)."""

from __future__ import annotations

import ipaddress
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, Optional

_BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata",
    "ip6-localhost",
    "ip6-loopback",
}
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")


def build_ssl_context() -> ssl.SSLContext:
    cafile = None
    try:
        import certifi

        cafile = certifi.where()
    except Exception:
        cafile = None
    return ssl.create_default_context(cafile=cafile)


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:
        ip_obj = ip_obj.ipv4_mapped
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    )


def validate_public_http_url(url: str, *, resolve_dns: bool = True) -> str:
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("URL cannot be empty")
    parsed = urllib.parse.urlsplit(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme: {scheme or '<empty>'}")
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("URL must include a hostname")

    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith(_BLOCKED_SUFFIXES):
        raise ValueError(f"Blocked internal/local hostname: {hostname}")

    try:
        ip_lit = ipaddress.ip_address(hostname)
        if _is_forbidden_ip(ip_lit):
            raise ValueError(f"Blocked non-public IP address: {hostname}")
        return raw
    except ValueError as exc:
        if "Blocked non-public IP" in str(exc):
            raise

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(hostname, parsed.port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
        except OSError:
            return raw
        for info in infos:
            addr = info[4][0]
            addr_clean = addr.split("%", 1)[0]
            try:
                ip_obj = ipaddress.ip_address(addr_clean)
            except ValueError:
                continue
            if _is_forbidden_ip(ip_obj):
                raise ValueError(f"Hostname {hostname!r} resolves to blocked non-public IP {addr_clean}")

    return raw


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        abs_url = urllib.parse.urljoin(req.full_url, newurl)
        validate_public_http_url(abs_url, resolve_dns=True)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urlopen_public(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 15.0,
    context: Optional[ssl.SSLContext] = None,
):
    safe_url = validate_public_http_url(url, resolve_dns=True)
    ctx = context or build_ssl_context()
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ctx),
        _SafeRedirectHandler(),
    )
    req = urllib.request.Request(safe_url, headers=headers or {})
    return opener.open(req, timeout=timeout)
