"""Диагностика и просмотр логов."""

import time
import asyncio
import contextlib
from heroku import loader, utils
from herokutl.tl.types import Message
from gnx import xray_link as gnx_xray
from ..base import (
    DOCX_AVAILABLE,
    GOOGLE_AVAILABLE,
    PDF_AVAILABLE,
    PW_AVAILABLE,
    ProxyConnector,
    _scrub_secrets,
    genai,
    types,
)


class CommandsDiagnosticsMixin:
    async def gperf(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip().lower()
        if not args:
            cur = self.config.get("resource_profile", "medium")
            desc = {"off": "быстро / мало токенов", "medium": "сбалансированно", "max": "медленно / много токенов"}
            icons = {"off": "🪫", "medium": "⚡", "max": "🔥"}
            return await self._ui_answer(message,
                f"{icons.get(cur,'⚡')} <b>gperf:</b> <code>{cur}</code> - {desc.get(cur, cur)}\n\n"
                f"Использование: <code>.gcfg perf off|medium|max</code>")
        if args not in {"off", "medium", "max"}:
            return await self._ui_answer(message, "⚠️ Допустимые значения: <code>off</code>, <code>medium</code>, <code>max</code>")
        self.config["resource_profile"] = args
        await self._ui_answer(message, {"off": "🪫", "medium": "⚡", "max": "🔥"}[args] + f" <b>gperf:</b> → <code>{args}</code>")

    async def gprod(self, message: Message, raw_args: str = ""):
        provider = self._normalize_provider_name()
        with contextlib.suppress(Exception):
            cur_model = self._resolve_effective_model(provider, self.config.get("model_name"), [], "")
        cur_model = cur_model if 'cur_model' in dir() else str(self.config.get("model_name", "auto"))
        lines = [
            "🏭 <b>Gemini - Production Status</b>",
            f"• <b>provider:</b> <code>{utils.escape_html(provider)}</code>",
            f"• <b>model:</b> <code>{utils.escape_html(str(cur_model))}</code>",
            f"• <b>active_requests:</b> <code>{len(self._request_sessions)}</code>",
            f"• <b>running_chats:</b> <code>{len(self._chat_running)}</code>",
            f"• <b>resource_profile:</b> <code>{self.config.get('resource_profile', 'medium')}</code>",
            f"• <b>thinking_preview:</b> <code>{bool(self.config.get('thinking_preview', True))}</code>",
            f"• <b>show_agent_log:</b> <code>{bool(self.config.get('show_agent_log', True))}</code>",
            f"• <b>automod_chats:</b> <code>{len(self.automod_chats)}</code>",
            f"• <b>gauto_chats:</b> <code>{len(getattr(self, 'impersonation_chats', set()))}</code>",
            f"• <b>memory_off_chats:</b> <code>{len(getattr(self, 'memory_disabled_chats', set()))}</code>",
        ]
        await self._ui_answer(message, "\n".join(lines))

    async def gautomod(self, message: Message):
        return await self._gautomod_command(message, utils.get_args_raw(message))

    async def gcfgcheck(self, message: Message, raw_args: str = ""):
        provider = self._normalize_provider_name()
        google_keys = len(getattr(self, "api_keys", []))
        lines = [
            "🔍 <b>gcfgcheck - Gemini config snapshot</b>",
            f"• <b>provider:</b> <code>{utils.escape_html(provider)}</code>",
            f"• <b>model_name:</b> <code>{utils.escape_html(str(self.config.get('model_name') or 'auto'))}</code>",
            f"• <b>model_profile:</b> <code>{self.config.get('model_profile', 'auto')}</code>",
            f"• <b>resource_profile:</b> <code>{self.config.get('resource_profile', 'medium')}</code>",
            f"• <b>temperature:</b> <code>{self.config.get('temperature', 1.0)}</code>",
            f"• <b>max_history_length:</b> <code>{self.config.get('max_history_length', 40)}</code>",
            f"• <b>sliding_window:</b> <code>{bool(self.config.get('sliding_window', False))}</code> (size: <code>{self.config.get('sliding_window_size', 5)}</code>)",
            f"• <b>thinking_preview:</b> <code>{bool(self.config.get('thinking_preview', True))}</code>",
            f"• <b>show_agent_log:</b> <code>{bool(self.config.get('show_agent_log', True))}</code>",
            f"• <b>show_agent_commands:</b> <code>{bool(self.config.get('show_agent_commands', False))}</code>",
            "",
            "<b>API Keys:</b>",
            f"• Google: <code>{google_keys}</code>"
            f"  OpenAI: <code>{len(self._get_provider_keys('openai'))}</code>"
            f"  Anthropic: <code>{len(self._get_provider_keys('anthropic'))}</code>",
            f"• Perplexity: <code>{len(self._get_provider_keys('perplexity'))}</code>"
            f"  Groq: <code>{len(self._get_provider_keys('groq'))}</code>"
            f"  xAI: <code>{len(self._get_provider_keys('xai'))}</code>",
            f"• DeepSeek: <code>{len(self._get_provider_keys('deepseek'))}</code>"
            f"  OpenRouter: <code>{len(self._get_provider_keys('openrouter'))}</code>"
            f"  Qwen: <code>{len(self._get_provider_keys('qwen'))}</code>",
            "",
            "<b>Runtime state:</b>",
            f"• gauto chats: <code>{len(getattr(self, 'impersonation_chats', set()))}</code>",
            f"• memory-off chats: <code>{len(getattr(self, 'memory_disabled_chats', set()))}</code>",
            f"• automod chats: <code>{len(self.automod_chats)}</code>",
            f"• active requests: <code>{len(self._request_sessions)}</code>",
            f"• kb entries: <code>{len(getattr(self, 'knowledge_base', []))}</code>",
        ]
        await self._ui_answer(message, "\n".join(lines))

    @loader.command(ru_doc="Диагностика: ключи, CLI-агенты, прокси.")
    async def gdoctor(self, message: Message, raw_args: str = ""):
        """- глубокая диагностика: окружение, SDK, ping всех настроенных провайдеров, проверка CLI."""
        status = await utils.answer(message, self._apply_ui_theme_text(f"{self._ui_icon('wait', '⏳')} <b>Запускаю диагностику…</b>"))
        lines = [f"{self._ui_icon('med', '🩺')} <b>Gemini Doctor</b>"]

        try:
            import sys as _sys
            lines.append(f"• <b>Python:</b> <code>{utils.escape_html(_sys.version.split()[0])}</code>")
        except Exception:
            pass
        sdk_version = "не установлен"
        if GOOGLE_AVAILABLE and genai is not None:
            try:
                sdk_version = str(getattr(genai, "__version__", None) or "unknown")
            except Exception:
                sdk_version = "unknown"
        lines.append(f"• <b>google-genai SDK:</b> <code>{utils.escape_html(sdk_version)}</code>")

        dep_suggestions = []
        if not ProxyConnector:
            dep_suggestions.append(("aiohttp_socks", "pip install aiohttp-socks"))
        if not PDF_AVAILABLE:
            dep_suggestions.append(("pypdf", "pip install pypdf"))
        if not DOCX_AVAILABLE:
            dep_suggestions.append(("python-docx", "pip install python-docx"))
        if not PW_AVAILABLE:
            dep_suggestions.append(("playwright", "pip install playwright && playwright install chromium"))
        import importlib.util as _ilu
        rlottie_ok = _ilu.find_spec("rlottie_python") is not None
        if not rlottie_ok:
            dep_suggestions.append(("rlottie-python", "pip install rlottie-python"))
        lines.append(
            f"• <b>aiohttp_socks:</b> <code>{'ok' if ProxyConnector else 'missing'}</code>"
        )
        lines.append(
            f"• <b>rlottie (анимированные премиум-эмодзи):</b> <code>{'ok' if rlottie_ok else 'missing'}</code>"
        )
        lines.append(
            f"• <b>pypdf/docx:</b> "
            f"<code>{'ok' if PDF_AVAILABLE else 'missing'}</code> / "
            f"<code>{'ok' if DOCX_AVAILABLE else 'missing'}</code>"
        )
        lines.append(
            f"• <b>playwright:</b> <code>{'ok' if PW_AVAILABLE else 'missing'}</code>"
        )
        try:
            ff_v = await asyncio.create_subprocess_exec(
                "ffmpeg", "-version", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            ffmpeg_out, _ = await ff_v.communicate()
            ffmpeg_v = ffmpeg_out.decode("utf-8", errors="replace").splitlines()[0] if ffmpeg_out else "?"
            lines.append(f"• <b>ffmpeg:</b> <code>{utils.escape_html(ffmpeg_v[:80])}</code>")
        except FileNotFoundError:
            lines.append("• <b>ffmpeg:</b> <code>missing</code>")
            dep_suggestions.append(("ffmpeg", "apt install ffmpeg  (или brew install ffmpeg)"))
        except Exception:
            lines.append("• <b>ffmpeg:</b> <code>?</code>")

        fresh_bits = []
        for attr in ("ThinkingConfig", "GoogleSearch", "UrlContext", "HttpOptions"):
            fresh_bits.append(
                f"<code>{attr}:{'✓' if types and hasattr(types, attr) else '✗'}</code>"
            )
        lines.append("• <b>types:</b> " + " ".join(fresh_bits))

        lines.append("")
        lines.append(f"{self._ui_icon('globe', '🛰')} <b>Provider pings:</b>")
        timeout_s = int(self.config.get("check_keys_timeout", 20) or 20)
        provider_check_specs = (
            ("google", lambda k: self._check_google_key(k)),
            ("openrouter", lambda k: self._check_openrouter_key(k)),
            ("openai", lambda k: self._check_openai_key(k)),
            ("deepseek", lambda k: self._check_deepseek_key(k)),
            ("huggingface", lambda k: self._check_huggingface_key(k)),
            ("anthropic", lambda k: self._check_anthropic_key(k)),
            ("qwen", lambda k: self._check_openai_compatible_key("qwen", k)),
            ("perplexity", lambda k: self._check_openai_compatible_key("perplexity", k)),
            ("groq", lambda k: self._check_openai_compatible_key("groq", k)),
            ("xai", lambda k: self._check_openai_compatible_key("xai", k)),
        )
        for provider, fn in provider_check_specs:
            keys = self._get_provider_keys(provider)
            if not keys:
                continue
            label = self._provider_label(provider)
            t0 = time.time()
            try:
                result = await asyncio.wait_for(fn(keys[0]), timeout=timeout_s)
                dt = round(time.time() - t0, 2)
                ok = bool(result.get("ok"))
                extra = result.get("extra") or ""
                badge = "ok" if ok else "fail"
                line = f"• <b>{utils.escape_html(label)}:</b> <code>{badge}</code> ({dt}s)"
                if extra:
                    line += f" · <i>{utils.escape_html(_scrub_secrets(str(extra))[:60])}</i>"
                if not ok and result.get("error"):
                    line += f" - <code>{utils.escape_html(_scrub_secrets(str(result['error']))[:120])}</code>"
                lines.append(line)
            except asyncio.TimeoutError:
                lines.append(f"• <b>{utils.escape_html(label)}:</b> <code>timeout</code>")
            except Exception as exc:
                err_short = _scrub_secrets(str(exc)).splitlines()[0][:140]
                lines.append(f"• <b>{utils.escape_html(label)}:</b> <code>fail</code> - <code>{utils.escape_html(err_short)}</code>")

        cli_specs = tuple(
            (p, self.CLI_BOOTSTRAP_SPECS[p]["path_cfg"]) for p in self.CLI_PROVIDERS if p in self.CLI_BOOTSTRAP_SPECS
        )
        lines.append("")
        lines.append(f"{self._ui_icon('cli', '🖥')} <b>CLI backends:</b>")
        for provider, path_key in cli_specs:
            cli_bin = (
                self._get_cli_binary(provider)
                or str(self.config.get(path_key, "") or "").strip()
                or self.CLI_BOOTSTRAP_SPECS[provider]["binary_name"]
            )
            workdir = self._resolve_cli_workdir(provider)
            yolo = self.config.get(f"{provider}_yolo", provider == "agy")
            try:
                proc = await asyncio.create_subprocess_exec(
                    cli_bin, "--version",
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
                out, err = await asyncio.wait_for(proc.communicate(), timeout=8)
                version_line = (out.decode("utf-8", errors="replace") or err.decode("utf-8", errors="replace") or "").splitlines()
                version_line = (version_line[0] if version_line else "?")[:80]
                if proc.returncode == 0:
                    auth_note = ""
                    if provider == "agy":
                        auth_note = (
                            f" · вход=<code>API-ключи ({len(self.api_keys)})</code>"
                            if self._agy_uses_api_keys()
                            else " · вход=<code>подписка</code>"
                        )
                    lines.append(
                        f"• <b>{provider}:</b> <code>{utils.escape_html(version_line)}</code> · "
                        f"workdir=<code>{utils.escape_html(workdir)}</code> · "
                        f"yolo=<code>{'on' if yolo else 'off'}</code>{auth_note}"
                    )
                else:
                    lines.append(f"• <b>{provider}:</b> <code>not found ({cli_bin})</code>")
            except FileNotFoundError:
                lines.append(f"• <b>{provider}:</b> <code>not found</code> - <i>установите CLI и пропишите .cfg gemini {path_key}</i>")
            except (asyncio.TimeoutError, Exception):
                lines.append(f"• <b>{provider}:</b> <code>timeout/fail</code>")

        proxy_raw = self._own_proxy_raw()
        lines.append("")
        if proxy_raw and gnx_xray and gnx_xray.is_vless(proxy_raw):
            runner = getattr(self, "_xray_runner", None)
            up = runner is not None and runner.alive and runner.link == proxy_raw
            lines.append(f"• <b>proxy:</b> <code>{utils.escape_html(gnx_xray.describe(proxy_raw))}</code> - "
                         f"xray {'запущен' if up else 'не запущен'} (.gcfg → 🌐 Сеть)")
        elif proxy_raw:
            _, warning = self._normalize_proxy_url(proxy_raw)
            if warning:
                lines.append(f"• <b>proxy:</b> <code>ошибка</code> - {utils.escape_html(warning)}")
            else:
                try:
                    used = self._get_proxy_config()
                    lines.append("• <b>proxy:</b> <code>http передаётся в SDK</code>" if used else
                                 "• <b>proxy:</b> <code>маршрут API - напрямую</code>")
                except self.NetRouteError as exc:
                    lines.append(f"• <b>proxy:</b> <code>не работает</code> - {utils.escape_html(str(exc)[:200])}")
        else:
            lines.append("• <b>proxy:</b> <code>off</code>")

        if dep_suggestions:
            lines.append("")
            lines.append(f"{self._ui_icon('info', '💡')} <b>Suggestions:</b>")
            for name, cmd in dep_suggestions:
                lines.append(f"• <code>{utils.escape_html(name)}</code> → <code>{utils.escape_html(cmd)}</code>")

        await utils.answer(status, self._apply_ui_theme_text("\n".join(lines)))

    async def gpreview(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip().lower()
        if not args or args == "status":
            state = "on" if self.config.get("thinking_preview", True) else "off"
            return await self._ui_answer(message, f"👁 <b>gpreview:</b> <code>{state}</code>")
        if args in {"on", "1", "true", "вкл"}:
            self.config["thinking_preview"] = True
            return await self._ui_answer(message, "👁 <b>gpreview:</b> thinking-preview <b>включён</b>.")
        if args in {"off", "0", "false", "выкл"}:
            self.config["thinking_preview"] = False
            return await self._ui_answer(message, "👁 <b>gpreview:</b> thinking-preview <b>выключен</b>.")
        await self._ui_answer(message, "⚠️ Использование: <code>.gcfg preview on|off</code>")

    async def glog(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip().lower()
        if not args or args == "status":
            state = "on" if self.config.get("show_agent_log", True) else "off"
            return await self._ui_answer(message, f"📋 <b>glog:</b> <code>{state}</code>")
        if args in {"on", "1", "true", "вкл"}:
            self.config["show_agent_log"] = True
            return await self._ui_answer(message, "📋 <b>glog:</b> Agent Log <b>включён</b>.")
        if args in {"off", "0", "false", "выкл"}:
            self.config["show_agent_log"] = False
            return await self._ui_answer(message, "📋 <b>glog:</b> Agent Log <b>выключен</b>.")
        await self._ui_answer(message, "⚠️ Использование: <code>.gcfg log on|off</code>")

    async def gcmdlog(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip().lower()
        if not args or args == "status":
            state = "on" if self.config.get("show_agent_commands", False) else "off"
            return await self._ui_answer(message, f"🖥 <b>gcmdlog:</b> <code>{state}</code>")
        if args in {"on", "1", "true", "вкл"}:
            self.config["show_agent_commands"] = True
            return await self._ui_answer(message, "🖥 <b>gcmdlog:</b> shell-команды <b>включены</b>.")
        if args in {"off", "0", "false", "выкл"}:
            self.config["show_agent_commands"] = False
            return await self._ui_answer(message, "🖥 <b>gcmdlog:</b> shell-команды <b>выключены</b>.")
        await self._ui_answer(message, "⚠️ Использование: <code>.gcfg cmdlog on|off</code>")
