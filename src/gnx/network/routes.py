"""Прокси, VPN и проверка страны выхода."""

import re
import os
import socket
import aiohttp
import contextlib
from urllib.parse import parse_qs, quote, urlparse
from gnx import net_egress as gnx_net_egress, xray_link as gnx_xray
from ..base import ProxyConnector, _reported, _spawn, logger, types


class NetworkRoutesMixin:
    def _clean_proxy_text(self, value: str) -> str:
        raw = str(value or "").replace("&amp;", "&").replace("：", ":")
        raw = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069]", "", raw)
        return raw.strip().strip("<>\"'")

    def _extract_proxy_candidate(self, value: str) -> str:
        text = self._clean_proxy_text(value)
        if not text:
            return ""
        for pattern in (
            r"tg://(?:proxy|socks)\?[^\s<>'\"]+",
            r"https?://t\.me/(?:proxy|socks)\?[^\s<>'\"]+",
            r"(?:https?|socks4|socks5|socks5h)://[^\s<>'\"]+",
        ):
            match = re.search(pattern, text, flags=re.IGNORECASE)
            if match:
                return match.group(0).rstrip(".,;)]}")
        host_match = re.search(r"(?<![\w/@.-])([A-Za-z0-9.-]+\s*:\s*\d{2,5})(?![\w])", text)
        if host_match:
            return re.sub(r"\s+", "", host_match.group(1))
        return text

    def _normalize_proxy_url(self, value: str) -> tuple:
        raw = self._extract_proxy_candidate(value)
        if not raw:
            return "", None
        low = raw.lower()
        if low in {"off", "none", "no", "0", "-", "disable", "disabled"}:
            return "", None
        if gnx_xray and gnx_xray.is_vless(raw):
            try:
                gnx_xray.parse_vless(raw)
            except gnx_xray.LinkError as exc:
                return None, f"Ссылка vless:// неверна: {exc}"
            runner = getattr(self, "_xray_runner", None)
            return (runner.http_url() if runner is not None and runner.alive and runner.link == raw else ""), None
        if low.startswith("tg://proxy") or "t.me/proxy" in low:
            return None, "MTProto tg://proxy работает только для Telegram, а проверки ключей идут через HTTP API. Используй http://, socks5:// или tg://socks."
        if low.startswith("tg://socks") or "t.me/socks" in low:
            parsed = urlparse(raw)
            params = parse_qs(parsed.query)
            server = (params.get("server") or [""])[0].strip()
            port = (params.get("port") or [""])[0].strip()
            user = (params.get("user") or [""])[0]
            password = (params.get("pass") or params.get("password") or [""])[0]
            if not server or not port:
                return None, "В tg://socks ссылке нет server/port."
            auth = ""
            if user:
                auth = f"{quote(user, safe='')}:{quote(password, safe='')}@"
            return f"socks5://{auth}{server}:{port}", None
        if re.match(r"^[\w.-]+:\d+$", raw):
            return f"http://{raw}", None
        parsed = urlparse(raw)
        if parsed.scheme == "socks":
            return "socks5://" + raw.split("://", 1)[1], None
        if parsed.scheme == "https":
            return None, ("https://-прокси модуль не поддерживает. Часто это адрес панели или ссылка подписки, а не "
                          "прокси. Нужен http://host:port, socks5://host:port или vless://.")
        if parsed.scheme in {"http", "socks4", "socks5", "socks5h"}:
            return raw, None
        return None, "Неподдерживаемый формат. Нужен http://host:port, socks5://host:port или tg://socks?server=...&port=..."

    def _get_ag_unlocker_url(self) -> str:
        url = self._ag_unlocker_candidate_url()
        if not url:
            return ""
        try:
            parsed = urlparse(url)
            host, port = parsed.hostname, parsed.port
        except ValueError:
            return ""
        if not host or not port:
            return ""
        try:
            with socket.create_connection((host, port), timeout=0.3):
                return url
        except OSError:
            return ""

    def _ag_unlocker_candidate_url(self) -> str:
        if not bool(self.config.get("use_ag_unlocker", False)):
            return ""
        custom_url = str(self.config.get("ag_unlocker_proxy", "") or "").strip()
        if custom_url:
            return custom_url
        env_val = os.environ.get("AG_LS_PROXY", "").strip()
        if env_val:
            return env_val
        conf_file = os.path.expanduser("~/.config/environment.d/ag-unlocker.conf")
        if os.path.exists(conf_file):
            try:
                with open(conf_file, "r", encoding="utf-8") as f:
                    for line in f:
                        if line.startswith("AG_LS_PROXY="):
                            return line.split("=", 1)[1].strip()
            except Exception:
                pass
            return "http://127.0.0.1:53129"
        return ""

    def _net_routes(self) -> dict:
        out = {"agy": "auto", "api": "auto", "accounts": "direct"}
        for part in re.split(r"[,;\n]+", str(self.config.get("net_routes", "") or "")):
            name, sep, value = part.partition("=")
            name, value = name.strip().lower(), value.strip().lower()
            if sep and value in self._NET_ROUTE_CHOICES.get(name, ()):
                out[name] = value
        return out

    def _net_set_route(self, name: str, value: str) -> None:
        routes = self._net_routes()
        if value in self._NET_ROUTE_CHOICES.get(name, ()):
            routes[name] = value
        self.config["net_routes"] = ", ".join(f"{k}={v}" for k, v in routes.items())

    def _net_route_for(self, provider: str) -> str:
        p = self._normalize_provider_name(provider) if provider else ""
        if p in {"agy", "antigravity"}:
            return "agy"
        return "accounts" if p in self._NET_ACCOUNT_PROVIDERS else "api"

    def _own_proxy_raw(self) -> str:
        return str(self.config.get("proxy", "") or "").strip()

    def _net_xray(self):
        runner = getattr(self, "_xray_runner", None)
        if runner is None and gnx_xray:
            state = os.path.join(os.path.expanduser("~"), ".gemini", "gnx-net")
            runner = self._xray_runner = gnx_xray.XrayRunner(state)
        return runner

    def _net_xray_binary(self) -> str:
        if not gnx_xray:
            return ""
        own = os.path.join(os.path.expanduser("~"), ".gemini", "gnx-net", "bin", "xray")
        return gnx_xray.find_xray((own,))

    def _own_proxy_url(self) -> str:
        raw = self._own_proxy_raw()
        if not raw:
            return ""
        if gnx_xray and gnx_xray.is_vless(raw):
            runner = self._net_xray()
            if runner is not None and runner.alive and runner.link == raw:
                return runner.http_url()
            with contextlib.suppress(RuntimeError):
                _spawn(self._net_ensure_own())
            raise self.NetRouteError(
                "Свой VPN (vless) ещё не запущен" + (f": {runner.error}" if runner is not None and runner.error else
                                                     " - повторите через пару секунд"))
        url, warning = self._normalize_proxy_url(raw)
        if url is None:
            raise self.NetRouteError(f"Свой прокси задан неверно: {warning}")
        return url or ""

    async def _net_ensure_own(self) -> str:
        raw = self._own_proxy_raw()
        if not raw or not (gnx_xray and gnx_xray.is_vless(raw)):
            return self._own_proxy_url() if raw else ""
        runner = self._net_xray()
        url = await runner.ensure(self._net_xray_binary(), raw)
        if not url:
            raise self.NetRouteError(f"Свой VPN (vless) не запустился: {runner.error}")
        return url

    def _net_proxy(self, route: str) -> str:
        mode = self._net_routes().get(route, "direct")
        own_set = bool(self._own_proxy_raw())
        if route == "accounts" and mode not in {"direct", "own"}:
            mode = "direct"
        if mode == "auto":
            mode = "own" if own_set else ("unlocker" if self._get_ag_unlocker_url() else "direct")
        if mode == "direct":
            return ""
        if mode == "own":
            if not own_set:
                raise self.NetRouteError("Маршрут «свой прокси», но свой прокси не задан (.gcfg → 🌐 Сеть)")
            return self._own_proxy_url()
        url = self._get_ag_unlocker_url()
        if not url:
            raise self.NetRouteError(
                "Маршрут «анлокер», но прокси разработчика выключен или не отвечает (.gcfg → 🌐 Сеть)")
        return url

    async def _net_proxy_async(self, route: str) -> str:
        mode = self._net_routes().get(route, "direct")
        if self._own_proxy_raw() and (mode == "own" or (mode == "auto" and route != "accounts")):
            await self._net_ensure_own()
        return self._net_proxy(route)

    def _net_proxy_env(self, env: dict, proxy_url: str, *, agy: bool = False) -> dict:
        for key in self._NET_PROXY_ENV_KEYS:
            env.pop(key, None)
        if proxy_url:
            env.update({"http_proxy": proxy_url, "https_proxy": proxy_url, "HTTP_PROXY": proxy_url,
                        "HTTPS_PROXY": proxy_url})
            if agy:
                env["AG_LS_PROXY"] = proxy_url
        return env

    def _net_checker(self):
        checker = getattr(self, "_net_egress_checker", None)
        if checker is None and gnx_net_egress:
            async def fetch(url, proxy):
                async with self._aiohttp_session(proxy or "", timeout=aiohttp.ClientTimeout(total=8)) as session:
                    async with session.get(url, headers={"User-Agent": "curl/8"}) as resp:
                        return await resp.text()

            checker = self._net_egress_checker = gnx_net_egress.EgressChecker(fetch)
            with contextlib.suppress(Exception):
                checker.import_history(self.db.get(self.strings["name"], "gnx_net_ip_history", {}) or {})
        return checker

    async def _net_country(self, proxy: str, force: bool = False) -> tuple:
        checker = self._net_checker()
        if checker is None:
            return "", "", "no checker"
        before = checker.export_history()
        result = await checker.country(proxy, force=force)
        after = checker.export_history()
        if after != before:
            with _reported("saving the address history"):
                self.db.set(self.strings["name"], "gnx_net_ip_history", after)
        return result

    def _net_blocked_countries(self) -> frozenset:
        raw = self.config.get("region_guard_countries", "")
        return gnx_net_egress.parse_blocked(raw) if gnx_net_egress else frozenset()

    async def _net_region_guard(self, provider: str) -> None:
        p = self._normalize_provider_name(provider) if provider else ""
        if p == "antigravity":
            p = "agy"
        if not self.config.get("region_guard", True) or p not in self._NET_GUARDED or not gnx_net_egress:
            return
        proxy = await self._net_proxy_async(self._net_route_for(p))
        country, _ip, err = await self._net_country(proxy)
        fail_closed = self._NET_GUARDED[p]
        allowed, why = gnx_net_egress.verdict(country, err, self._net_blocked_countries(), fail_closed)
        label = self._cli_label(p) if p in self.CLI_PROVIDERS else self._provider_label(p)
        if allowed:
            if why == "unknown":
                logger.warning("Gemini: region guard couldn't check the country for %s (%s) - sent anyway", p, err)
            return
        if why.startswith("blocked:"):
            via = "через свой прокси" if proxy else "напрямую"
            raise self.NetRouteError(
                f"🛑 Запрос к {label} не отправлен: выход в интернет ({via}) сейчас из "
                f"{gnx_net_egress.flag(country)} {country} - за такой IP блокируют аккаунт. Включите VPN на сервере/ПК "
                "или задайте свой статичный прокси (.gcfg → 🌐 Сеть)."
            )
        raise self.NetRouteError(
            f"🛑 Запрос к {label} не отправлен: не удалось проверить, из какой страны выход в интернет ({err or 'нет ответа'}). "
            "Без проверки не рискую аккаунтом - проверьте сеть (.gcfg → 🌐 Сеть → «Проверить»)."
        )

    async def _gsubs_region_guard(self, tab: str) -> None:
        await self._net_region_guard("codex" if tab == "codex" else "claude_code")

    def _keycheck_proxy(self) -> str:
        raw = str(self.config.get("keycheck_proxy", "") or "").strip()
        if raw:
            proxy, warning = self._normalize_proxy_url(raw)
            if proxy is None:
                raise self.NetRouteError(f"keycheck_proxy задан неверно: {warning}")
            return proxy
        own = self._own_proxy_url()
        if own:
            return own
        unlocker = self._get_ag_unlocker_url()
        return unlocker or ""

    def _get_proxy_config(self, proxy: str = None):
        raw = self._net_proxy("api") if proxy is None else proxy
        proxy_url, warning = self._normalize_proxy_url(raw)
        if proxy_url is None:
            raise self.NetRouteError(f"Прокси задан неверно: {warning}")
        if not proxy_url:
            return None
        if proxy_url.lower().startswith("socks"):
            raise self.NetRouteError(
                "Gemini SDK не работает через socks-прокси, а напрямую запрос не отправляю. "
                "Задайте http://host:port или vless:// (.gcfg → 🌐 Сеть)."
            )
        return {"proxy": proxy_url}

    def _google_http_options(self, proxy_config=None):
        if not types:
            return None
        if proxy_config is None:
            proxy_config = self._get_proxy_config()
        if not proxy_config:
            return None
        try:
            return types.HttpOptions(client_args=dict(proxy_config), async_client_args=dict(proxy_config))
        except Exception as exc:
            raise self.NetRouteError(f"google-genai не принял настройки прокси ({exc}) - напрямую не отправляю.")

    def _proxy_connector(self, proxy_url: str):
        if not ProxyConnector:
            raise self.NetRouteError("Для прокси нужен пакет aiohttp-socks - напрямую запрос не отправляю.")
        extra = {}
        if proxy_url.lower().startswith("socks5h://"):
            proxy_url, extra = "socks5://" + proxy_url.split("://", 1)[1], {"rdns": True}
        try:
            return ProxyConnector.from_url(proxy_url, **extra)
        except Exception as exc:
            raise self.NetRouteError(f"Прокси не подходит ({str(exc)[:120]}) - напрямую запрос не отправляю.")

    def _aiohttp_session(self, proxy: str = None, **kwargs):
        asked = proxy if proxy is not None else self._keycheck_proxy()
        proxy_url, warning = self._normalize_proxy_url(asked)
        if proxy_url is None:
            raise self.NetRouteError(f"Прокси задан неверно: {warning}")
        if not proxy_url:
            if asked and gnx_xray and gnx_xray.is_vless(str(asked).strip()):
                raise self.NetRouteError("Свой VPN (vless) ещё не запущен - напрямую запрос не отправляю.")
            return aiohttp.ClientSession(**kwargs)
        return aiohttp.ClientSession(connector=self._proxy_connector(proxy_url), **kwargs)
