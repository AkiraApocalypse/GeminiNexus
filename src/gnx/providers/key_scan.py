"""Поиск и проверка списков ключей (.gskey)."""

import io
import time
import random
import asyncio
import aiohttp
import contextlib
from heroku import loader, utils
from herokutl.tl.types import Message
from gnx import net_egress as gnx_net_egress
from ..base import (
    CHECK_MODEL,
    DB_GSKEY_INVALID_KEY,
    DB_GSKEY_PROVIDER_STATUS_KEY,
    DB_KEY_MAP_KEY,
    GOOGLE_AVAILABLE,
    logger,
)


class ProvidersKeyScanMixin:
    def _find_preset(self, query):
        if not query: return None
        if str(query).isdigit():
            idx = int(query) - 1
            if 0 <= idx < len(self.prompt_presets):
                return self.prompt_presets[idx]
        for p in self.prompt_presets:
            if p['name'].lower() == str(query).lower():
                return p
        return None

    def _provider_scan_model(self, provider: str) -> str:
        provider = self._normalize_provider_name(provider)
        return {
            "openai": "gpt-4.1-mini",
            "deepseek": "deepseek-chat",
            "openrouter": "google/gemini-2.5-flash",
            "huggingface": "meta-llama/Llama-3.3-70B-Instruct",
            "anthropic": "claude-haiku-5-5",
            "qwen": "qwen-plus",
        }.get(provider, self._provider_default_model(provider))

    def _provider_scan_key_map(self) -> dict:
        result = {"google": list(self.api_keys)}
        for provider in ("openai", "deepseek", "openrouter", "huggingface", "anthropic", "qwen",
                         "perplexity", "groq", "xai"):
            keys = self._get_provider_keys(provider)
            if keys:
                result[provider] = keys
        return result

    def _classify_provider_scan_error(self, status: int, text: str) -> tuple:
        low = str(text or "").lower()
        if status in (402, 429) or any(token in low for token in ("quota", "credit", "balance", "billing", "rate limit", "too many requests", "insufficient")):
            return "limited", "quota/rate"
        if status in (401, 403) or any(token in low for token in ("invalid api key", "incorrect api key", "unauthorized", "authentication", "revoked", "suspended", "disabled")):
            return "dead", "auth"
        if status in (400, 404, 405):
            return "limited", "model/request"
        if status >= 500:
            return "limited", f"http {status}"
        return "limited", f"http {status}"

    async def _scan_external_provider_key(self, session, provider: str, api_key: str) -> dict:
        provider = self._normalize_provider_name(provider)
        model = self._provider_scan_model(provider)
        timeout = aiohttp.ClientTimeout(total=18)
        try:
            if provider == "anthropic":
                headers = {
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                }
                payload = {"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]}
                async with session.post(self._provider_base_url(provider).rstrip("/") + "/v1/messages", headers=headers, json=payload, timeout=timeout) as resp:
                    text = await resp.text()
                    if resp.status == 200:
                        return {"provider": provider, "key": api_key, "state": "active", "reason": "ok"}
                    state, reason = self._classify_provider_scan_error(resp.status, text)
                    return {"provider": provider, "key": api_key, "state": state, "reason": reason}
            headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
            if provider == "openrouter":
                headers.update({"HTTP-Referer": "https://github.com/SenkoGuardian", "X-Title": "Gemini Module"})
            payload = {"model": model, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1}
            if provider == "openai":
                payload = {"model": model, "messages": [{"role": "user", "content": "hi"}], "max_completion_tokens": 1}
            url = self._provider_base_url(provider).rstrip("/") + "/chat/completions"
            async with session.post(url, headers=headers, json=payload, timeout=timeout) as resp:
                text = await resp.text()
                if resp.status == 200:
                    return {"provider": provider, "key": api_key, "state": "active", "reason": "ok"}
                state, reason = self._classify_provider_scan_error(resp.status, text)
                return {"provider": provider, "key": api_key, "state": state, "reason": reason}
        except Exception as e:
            return {"provider": provider, "key": api_key, "state": "limited", "reason": str(e)[:80] or "network"}

    async def _scan_external_provider_keys(self) -> dict:
        key_map = self._provider_scan_key_map()
        key_map.pop("google", None)
        summary = {
            provider: {"total": len(keys), "active": 0, "limited": 0, "dead": 0, "active_keys": [], "limited_keys": [], "dead_keys": []}
            for provider, keys in key_map.items()
        }
        if not key_map:
            return summary
        sem = asyncio.Semaphore(8)
        async with self._aiohttp_session() as session:
            async def runner(provider, key):
                async with sem:
                    try:
                        proxy = await self._key_check_route(provider)
                    except self.NetRouteError as exc:
                        logger.warning("Gemini: %s key not checked: %s", provider, exc)
                        return None
                    if proxy is None:
                        return await self._scan_external_provider_key(session, provider, key)
                    async with self._aiohttp_session(proxy) as own_session:
                        return await self._scan_external_provider_key(own_session, provider, key)
            tasks = [runner(provider, key) for provider, keys in key_map.items() for key in keys]
            for result in await asyncio.gather(*tasks):
                if result is None:
                    continue
                item = summary.setdefault(
                    result["provider"],
                    {"total": 0, "active": 0, "limited": 0, "dead": 0, "active_keys": [], "limited_keys": [], "dead_keys": []},
                )
                state = result.get("state") or "limited"
                if state not in {"active", "limited", "dead"}:
                    state = "limited"
                item[state] += 1
                item.setdefault(f"{state}_keys", []).append(result["key"])
        return summary

    def _format_external_scan_summary(self, summary: dict) -> str:
        lines = []
        for provider, data in sorted(summary.items()):
            total = data.get("total", 0)
            if not total:
                continue
            lines.append(
                f"• <b>{self._provider_label(provider)}:</b> "
                f"✅ <code>{data.get('active', 0)}</code> · "
                f"⏳ <code>{data.get('limited', 0)}</code> · "
                f"🗑 <code>{data.get('dead', 0)}</code> / <code>{total}</code>"
            )
        return "\n".join(lines) if lines else "• <i>Других провайдеров в конфиге нет.</i>"

    async def _scan_google_key(self, session, api_key: str) -> dict:
        payload = {
            "contents": [{"parts": [{"text": "Hi"}]}],
            "generationConfig": {
                "temperature": 0,
                "maxOutputTokens": 1,
                "candidateCount": 1,
            },
            "safetySettings": [
                {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
            ],
        }
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{CHECK_MODEL}:generateContent?key={api_key}"
        try:
            async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=18)) as resp:
                text = await resp.text()
                err = text.lower()
                if resp.status == 200:
                    return {"state": "active", "reason": "ok"}
                if "api key not valid" in err or "api_key_invalid" in err:
                    return {"state": "dead", "reason": "400: Invalid Key"}
                if "project_not_found" in err or "deleted" in err:
                    return {"state": "dead", "reason": "400: Project Deleted"}
                if "service_disabled" in err:
                    return {"state": "dead", "reason": "403: Service Disabled"}
                if "client application" in err and "blocked" in err:
                    return {"state": "dead", "reason": "403: Client App Blocked"}
                if resp.status in (401, 403) and any(x in err for x in ("unauthorized", "permission_denied", "suspended", "disabled", "revoked")):
                    return {"state": "dead", "reason": f"{resp.status}: Unauthorized/Suspended"}
                reason = f"HTTP {resp.status}"
                if resp.status == 429 or "exhausted" in err or "quota" in err:
                    reason = "429: Quota Exceeded (Free Tier)"
                elif "location" in err or "leaked" in err:
                    reason = "403: Location Not Supported/Key Suspended or leaked"
                elif resp.status == 500:
                    reason = "500: Google Server Error"
                elif resp.status == 503:
                    reason = "503: Service Unavailable"
                return {"state": "limited", "reason": reason}
        except Exception as e:
            return {"state": "limited", "reason": str(e)[:80] or "Network Timeout"}

    def _masked_proxy_text(self) -> str:
        try:
            proxy = self._keycheck_proxy()
        except self.NetRouteError as exc:
            return f"<code>не работает</code> - {utils.escape_html(str(exc)[:160])}"
        if not proxy:
            return "<code>off</code>"
        masked = gnx_net_egress.mask_proxy(proxy) if gnx_net_egress else "•••"
        return f"<code>{utils.escape_html(masked)}</code>"

    def _gskey_stats_text(self) -> str:
        api_key_str = self.config["api_key"]
        self.api_keys = [k.strip() for k in api_key_str.split(",") if k.strip()] if api_key_str else []
        current_map = list(self.key_model_map.keys())
        for k in current_map:
            if k not in self.api_keys:
                del self.key_model_map[k]
        invalid_set = set(self.gskey_invalid_keys or [])
        premium = sum(1 for k, v in self.key_model_map.items() if v == 1 and k in self.api_keys and k not in invalid_set)
        free = sum(1 for k, v in self.key_model_map.items() if v == 0 and k in self.api_keys and k not in invalid_set)
        unknown = sum(1 for k in self.api_keys if k not in self.key_model_map and k not in invalid_set)
        report = (
            f"{self.strings['gskey_status_cache']}\n"
            f"{self.strings['gskey_premium'].format(premium)}\n"
            f"{self.strings['gskey_free'].format(free)}\n"
            f"❔ <b>Unknown:</b> {unknown}\n"
            f"🗑 <b>Invalid cache:</b> {len(invalid_set)}\n"
            f"{self.strings['gskey_total_active'].format(len(self.api_keys))}\n"
            f"🌐 <b>Check proxy:</b> {self._masked_proxy_text()}"
        )
        provider_lines = []
        for provider, keys in self._provider_scan_key_map().items():
            if provider == "google":
                continue
            cached = self.gskey_provider_status.get(provider, {})
            if cached:
                provider_lines.append(
                    f"• <b>{self._provider_label(provider)}:</b> "
                    f"✅ <code>{cached.get('active', 0)}</code> · "
                    f"⏳ <code>{cached.get('limited', 0)}</code> · "
                    f"🗑 <code>{cached.get('dead', 0)}</code> / <code>{len(keys)}</code>"
                )
            else:
                provider_lines.append(f"• <b>{self._provider_label(provider)}:</b> <code>{len(keys)}</code> · not scanned")
        if provider_lines:
            report += "\n\n🌐 <b>Другие провайдеры:</b>\n" + "\n".join(provider_lines)
        return report

    def _gskey_help_text(self) -> str:
        return "\n\n".join(
            [
                self._help_block(
                    "Как пользоваться gskey",
                    "<code>.gskey</code> - полный скан Gemini-ключей.",
                    "<code>.gskey -h</code> - статистика и панель управления.",
                    "<code>.gskey check all</code> - быстрая проверка по провайдерам.",
                    "<code>.gskey check openrouter</code> - проверить только один провайдер.",
                ),
                self._help_block(
                    "Доп. действия",
                    "<code>.gskey -add</code> - импорт ключей из reply-файла.",
                    "<code>.gskey export</code> - выгрузить валидные ключи из кеша.",
                    "<code>.gskey delinvalid</code> - удалить невалидные ключи из конфига.",
                    "<code>.gproxy ...</code> - отдельная настройка proxy для key-check.",
                ),
                self._help_block(
                    "Важно",
                    "<i>Панель работает с кешем последнего скана. Сами ключи не удаляются, пока вы явно не жмете удаление.</i>",
                ),
            ]
        )

    def _gskey_panel_text(self, extra: str = "") -> str:
        text = self._gskey_stats_text() + "\n\n" + self._gskey_help_text()
        if extra:
            text += "\n\n" + extra
        return self._apply_ui_theme_text(text, promote_leading=True)

    def _gskey_control_buttons(self) -> list:
        invalid_count = len(self.gskey_invalid_keys or [])
        return self._theme_buttons([
            [{"text": "🔄 Скан", "data": "gemini:gskey_scan"}, {"text": "📤 Валидные", "data": "gemini:gskey_export_valid"}],
            [{"text": f"🗑 Удалить невалид ({invalid_count})", "data": "gemini:gskey_delete_invalid"}],
            [{"text": "✖️ Закрыть", "data": "gemini:gskey_close"}],
        ])

    def _collect_gskey_valid_export(self) -> tuple:
        api_key_str = self.config["api_key"]
        self.api_keys = [k.strip() for k in api_key_str.split(",") if k.strip()] if api_key_str else []
        invalid = set(self.gskey_invalid_keys or [])
        sections = []
        google_active = [k for k in self.api_keys if self.key_model_map.get(k) == 1 and k not in invalid]
        if google_active:
            sections.append(("Gemini", google_active))
        for provider, data in sorted((self.gskey_provider_status or {}).items()):
            active_keys = [k for k in data.get("active_keys", []) if k not in invalid]
            if active_keys:
                sections.append((self._provider_label(provider), active_keys))
        if not sections:
            return "", 0
        lines = [
            "# Senko Gemini valid keys export",
            "# Только active/валидные по последнему .gskey скану.",
            "",
        ]
        total = 0
        for title, keys in sections:
            total += len(keys)
            lines.append(f"[{title}]")
            lines.extend(keys)
            lines.append("")
        return "\n".join(lines).strip() + "\n", total

    async def _send_gskey_valid_export(self, entity):
        text, total = self._collect_gskey_valid_export()
        if not total:
            notice = "ℹ️ <b>В кеше нет active/валидных ключей.</b>\nЗапусти <code>.gskey</code>, потом выгружай."
            if hasattr(entity, "answer"):
                try:
                    return await entity.answer("Нет active/валидных ключей в кеше.", show_alert=True)
                except Exception:
                    pass
            return await self._ui_answer(entity, notice)
        file = io.BytesIO(text.encode("utf-8"))
        file.name = "gemini_valid_keys.txt"
        target = getattr(entity, "chat_id", None) or "me"
        await self.client.send_file(target, file, caption=f"📤 <b>Валидные ключи:</b> <code>{total}</code>")
        if hasattr(entity, "answer"):
            with contextlib.suppress(Exception):
                await entity.answer(f"Выгружено валидных ключей: {total}")

    def _remove_gskey_invalid_keys(self) -> int:
        doomed = set(self.gskey_invalid_keys or [])
        if not doomed:
            return 0
        removed = 0
        cfg_names = (
            "api_key",
            "Openrouter_api_key",
            "Openai_api_key",
            "Deepseek_api_key",
            "Huggingface_api_key",
            "Anthropic_api_key",
            "Chatgpt_api_key",
            "Qwen_api_key",
        )
        for cfg_name in cfg_names:
            current = [k.strip() for k in str(self.config.get(cfg_name, "") or "").split(",") if k.strip()]
            if not current:
                continue
            kept = [k for k in current if k not in doomed]
            removed += len(current) - len(kept)
            if len(kept) != len(current):
                self.config[cfg_name] = ",".join(kept)
        self.api_keys = [k.strip() for k in str(self.config.get("api_key", "") or "").split(",") if k.strip()]
        for key in doomed:
            self.key_model_map.pop(key, None)
            self.key_cooldowns.pop(key, None)
            for provider in ("openai", "deepseek", "openrouter", "huggingface", "anthropic", "qwen"):
                self.key_cooldowns.pop(f"{provider}:{key}", None)
        for data in (self.gskey_provider_status or {}).values():
            for state in ("active", "limited", "dead"):
                key_name = f"{state}_keys"
                keys = [k for k in data.get(key_name, []) if k not in doomed]
                data[key_name] = keys
                data[state] = len(keys)
            data["total"] = data.get("active", 0) + data.get("limited", 0) + data.get("dead", 0)
        self.gskey_invalid_keys = [k for k in (self.gskey_invalid_keys or []) if k not in doomed]
        self.db.set(self.strings["name"], DB_KEY_MAP_KEY, self.key_model_map)
        self.db.set(self.strings["name"], DB_GSKEY_INVALID_KEY, self.gskey_invalid_keys)
        self.db.set(self.strings["name"], DB_GSKEY_PROVIDER_STATUS_KEY, self.gskey_provider_status)
        return removed

    async def _show_gskey_stats_inline(self, message):
        try:
            await self._panel_form(
                text=self._gskey_panel_text(),
                message=message,
                reply_markup=self._gskey_control_buttons(),
            )
        except Exception:
            await self._ui_answer(message, self._gskey_panel_text())

    @loader.command()
    async def gskey(self, message: Message):
        """[-h/-add/check] - сканировать, проверить или добавить API ключи."""
        args = utils.get_args_raw(message).strip()
        args_lower = args.lower()
        if args_lower in {"help", "--help", "-help"}:
            return await self._show_gskey_stats_inline(message)
        if args_lower.startswith("check"):
            provider_arg = args.split(maxsplit=1)[1] if len(args.split(maxsplit=1)) > 1 else "all"
            return await self._run_key_check_command(message, provider_arg)
        if args.startswith("-add"):
            reply = await self._rich_file_reply(await message.get_reply_message())
            if not reply or not reply.file:
                return await self._ui_answer(message, "❗️ <b>Ответьте на текстовый файл с ключами командой <code>.gskey -add</code></b>")
            if reply.file.size > 2 * 1024 * 1024:
                return await self._ui_answer(message, "❗️ <b>Файл слишком большой</b>")
            try:
                file_data = await self.client.download_file(reply.media, bytes)
                text_data = file_data.decode("utf-8")
            except Exception as e:
                return await self._ui_answer(message, f"❗️ <b>Ошибка чтения файла:</b> {e}")
            import re
            google_keys = set(re.findall(r"AIzaSy[0-9a-zA-Z_-]{33}", text_data))
            anthropic_keys = set(re.findall(r"sk-ant-[a-zA-Z0-9_-]+", text_data))
            openrouter_keys = set(re.findall(r"sk-or-v1-[a-f0-9]+", text_data))
            huggingface_keys = set(re.findall(r"hf_[a-zA-Z0-9]+", text_data))
            other_sk_keys = set(re.findall(r"sk-[a-zA-Z0-9_-]+", text_data))
            deepseek_keys = set()
            openai_keys = set()
            for k in other_sk_keys:
                if k in anthropic_keys or k in openrouter_keys:
                    continue
                if len(k) == 35 and k.startswith("sk-"):
                    deepseek_keys.add(k)
                else:
                    openai_keys.add(k)
            def add_keys(cfg_key, new_keys):
                if not new_keys: return 0
                current = [k.strip() for k in str(self.config.get(cfg_key, "")).split(",") if k.strip()]
                added = 0
                for k in new_keys:
                    if k not in current:
                        current.append(k)
                        added += 1
                if added > 0:
                    self.config[cfg_key] = ",".join(current)
                return added

            added_google = add_keys("api_key", google_keys)
            added_anthropic = add_keys("Anthropic_api_key", anthropic_keys)
            added_or = add_keys("Openrouter_api_key", openrouter_keys)
            added_hf = add_keys("Huggingface_api_key", huggingface_keys)
            added_ds = add_keys("Deepseek_api_key", deepseek_keys)
            added_oa = add_keys("Openai_api_key", openai_keys)
            added_pplx = add_keys("Perplexity_api_key", set(re.findall(r"pplx-[A-Za-z0-9]{20,}", text_data)))
            added_groq = add_keys("Groq_api_key", set(re.findall(r"gsk_[A-Za-z0-9]{20,}", text_data)))
            added_xai = add_keys("Xai_api_key", set(re.findall(r"xai-[A-Za-z0-9_\-]{20,}", text_data)))
            report = "<b>✅ Ключи успешно импортированы:</b>\n"
            if added_google: report += f"• Google (Gemini): {added_google}\n"
            if added_anthropic: report += f"• Anthropic: {added_anthropic}\n"
            if added_or: report += f"• OpenRouter: {added_or}\n"
            if added_hf: report += f"• HuggingFace: {added_hf}\n"
            if added_ds: report += f"• DeepSeek: {added_ds}\n"
            if added_oa: report += f"• OpenAI / ChatGPT: {added_oa}\n"
            if added_pplx: report += f"• Perplexity: {added_pplx}\n"
            if added_groq: report += f"• Groq: {added_groq}\n"
            if added_xai: report += f"• xAI / Grok: {added_xai}\n"
            if not any([added_google, added_anthropic, added_or, added_hf, added_ds, added_oa, added_pplx, added_groq, added_xai]):
                report = "<b>ℹ️ Новых ключей не найдено (или они уже есть в конфиге).</b>"
            return await self._ui_answer(message, report)
        if args in ["-export", "--export", "export", "valid", "-valid"]:
            return await self._send_gskey_valid_export(message)
        if args in ["-delinvalid", "--delinvalid", "delinvalid", "-delete-invalid"]:
            removed = self._remove_gskey_invalid_keys()
            return await self._ui_answer(message, f"🗑 <b>Удалено невалидных ключей:</b> <code>{removed}</code>")
        api_key_str = self.config["api_key"]
        self.api_keys = [k.strip() for k in api_key_str.split(",") if k.strip()] if api_key_str else []
        if args in ["-h", "--having", "having"]:
            return await self._show_gskey_stats_inline(message)
        await self._ui_answer(message, '<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji> <b>Сканирую ключи...</b>\n<i>Это может занять время.</i>')
        report, invalid_keys = await self._scan_keys(force=True)
        if invalid_keys:
            txt_keys = "\n".join(invalid_keys)
            try:
                await self.client.send_message("me", f"🚫 <b>Gemini: Найден(ы) невалидный(/е) ключ(и):</b>\nНайди и удали из конфига:\n\n<code>{txt_keys}</code>")
                report += "\n\n⚠️ <b>Невалидные ключи отправлены в Избранное!</b>"
            except Exception:
                report += "\n\n⚠️ <b>Найдены невалидные ключи.</b>"
        await self._ui_answer(message, report, reply_markup=self._gskey_control_buttons())

    async def _scan_keys(self, force=False):
        if not GOOGLE_AVAILABLE: return "Library 'google-genai' missing", []
        api_key_str = self.config["api_key"]
        self.api_keys = [k.strip() for k in api_key_str.split(",") if k.strip()] if api_key_str else []
        current_map_keys = list(self.key_model_map.keys())
        for k in current_map_keys:
            if k not in self.api_keys: del self.key_model_map[k]
        if not force and all(k in self.key_model_map for k in self.api_keys):
            return "Loaded from cache", []
        if force: self.key_model_map = {}
        active_keys = []
        limited_keys = []
        dead_keys_info = []
        keys_to_scan = []
        for key in self.api_keys:
            if not force and key in self.key_model_map:
                val = self.key_model_map[key]
                if val == 1: active_keys.append(key)
                else: limited_keys.append((key, "Cached"))
                continue
            keys_to_scan.append(key)
        if keys_to_scan:
            sem = asyncio.Semaphore(8)
            async with self._aiohttp_session() as session:
                async def runner(key):
                    async with sem:
                        return key, await self._scan_google_key(session, key)

                for key, result in await asyncio.gather(*[runner(key) for key in keys_to_scan]):
                    state = result.get("state")
                    reason = result.get("reason") or "Unknown"
                    if state == "active":
                        active_keys.append(key)
                        self.key_model_map[key] = 1
                    elif state == "dead":
                        dead_keys_info.append((key, reason))
                    else:
                        limited_keys.append((key, reason))
                        self.key_model_map[key] = 0
        self.db.set(self.strings["name"], DB_KEY_MAP_KEY, self.key_model_map)
        external_summary = await self._scan_external_provider_keys() if force else {}
        if force:
            self.gskey_provider_status = external_summary
            self.db.set(self.strings["name"], DB_GSKEY_PROVIDER_STATUS_KEY, self.gskey_provider_status)
        external_dead = [
            key
            for data in external_summary.values()
            for key in data.get("dead_keys", [])
        ]
        count_total = len(self.api_keys)
        count_paid = len(active_keys)
        count_free = len(limited_keys)
        count_dead = len(dead_keys_info)
        report_text = f"{self.strings['gskey_scan_title']}\n"
        report_text += f"{self.strings['gskey_scan_total'].format(count_total)}\n"
        report_text += f"{self.strings['gskey_scan_paid'].format(count_paid)}\n"
        report_text += f"{self.strings['gskey_scan_free'].format(count_free)}\n"
        report_text += f"{self.strings['gskey_scan_dead'].format(count_dead)}\n\n"
        if active_keys:
            report_text += f"{self.strings['gskey_scan_active_list'].format(count_paid)}\n"
            report_text += "\n".join([f"<code>{k}</code>" for k in active_keys]) + "\n\n"
        if limited_keys:
            report_text += f"{self.strings['gskey_scan_free_list'].format(count_free)}\n"
            report_text += "\n".join([f"<code>{k}</code> ({r})" for k, r in limited_keys]) + "\n\n"
        if dead_keys_info:
            report_text += f"{self.strings['gskey_scan_dead_list'].format(count_dead)}\n"
            report_text += "\n".join([f"<code>{k}</code> - <i>{r}</i>" for k, r in dead_keys_info]) + "\n"
        if external_summary:
            report_text += "\n🌐 <b>Other providers:</b>\n"
            report_text += self._format_external_scan_summary(external_summary) + "\n"
        if force:
            try:
                if self.config["report_as_file"] or len(report_text) > 4096:
                    file = io.BytesIO(report_text.encode("utf-8"))
                    file.name = "gemini_scan_report.txt"
                    await self.client.send_file("me", file, caption=self.strings['gskey_scan_title'])
                else:
                    await self.client.send_message("me", report_text)
            except Exception: pass
        short_report = self.strings['gskey_scan_short_report'].format(
            total=count_total,
            paid=count_paid,
            free=count_free,
            dead=count_dead
        )
        if external_summary:
            short_report += "\n\n🌐 <b>Другие провайдеры:</b>\n" + self._format_external_scan_summary(external_summary)
        invalid_keys = list(dict.fromkeys([k for k, r in dead_keys_info] + external_dead))
        self.gskey_invalid_keys = invalid_keys
        self.db.set(self.strings["name"], DB_GSKEY_INVALID_KEY, self.gskey_invalid_keys)
        return short_report, invalid_keys

    def _get_sorted_keys(self):
        valid_keys = []
        now = time.time()
        is_pro_model = "pro" in str(self.config.get("model_name", "")).lower()
        for key in self.api_keys:
            if key in self.key_cooldowns and self.key_cooldowns[key] > now:
                continue
            if key not in self.key_model_map:
                valid_keys.append((key, 0.5, random.random()))
                continue
            tier = self.key_model_map[key]
            valid_keys.append((key, tier, random.random()))
        if is_pro_model:
            valid_keys.sort(key=lambda x: (-x[1], x[2]))
        else:
            valid_keys.sort(key=lambda x: (x[1], x[2]))
        return [item[0] for item in valid_keys]

    def _set_key_cooldown(self, key, seconds):
        self.key_cooldowns[key] = time.time() + seconds
