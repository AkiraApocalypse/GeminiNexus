"""Поиск и проверка списков ключей (.gskey)."""

import io
import time
import random
import asyncio
import aiohttp
import contextlib
from heroku import utils
from herokutl.tl.types import Message
from gnx import net_egress as gnx_net_egress
from gnx.ui import theme_engine as gnx_theme_engine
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

    def _gskey_scan_in_progress(self) -> bool:
        lock = getattr(self, "_gskey_scan_lock", None)
        return bool(lock is not None and lock.locked())

    def _get_gskey_scan_lock(self) -> asyncio.Lock:
        lock = getattr(self, "_gskey_scan_lock", None)
        if lock is None:
            lock = asyncio.Lock()
            self._gskey_scan_lock = lock
        return lock
    def _gskey_counts(self) -> dict:
        api_key_str = str(self.config.get("api_key", "") or "")
        self.api_keys = [k.strip() for k in api_key_str.split(",") if k.strip()] if api_key_str else []
        for k in list(self.key_model_map.keys()):
            if k not in self.api_keys:
                del self.key_model_map[k]
        invalid_set = set(self.gskey_invalid_keys or [])
        active = sum(1 for k in self.api_keys if self.key_model_map.get(k) == 1 and k not in invalid_set)
        limited = sum(1 for k in self.api_keys if self.key_model_map.get(k) == 0 and k not in invalid_set)
        unknown = sum(1 for k in self.api_keys if k not in self.key_model_map and k not in invalid_set)
        dead = sum(1 for k in self.api_keys if k in invalid_set)
        external = []
        for provider, keys in self._provider_scan_key_map().items():
            if provider == "google":
                continue
            cached = (self.gskey_provider_status or {}).get(provider) or {}
            key_set = set(keys)
            if cached and any(k in cached for k in ("active_keys", "limited_keys", "dead_keys")):
                norm_cached = {
                    "active": sum(1 for k in cached.get("active_keys", []) if k in key_set),
                    "limited": sum(1 for k in cached.get("limited_keys", []) if k in key_set),
                    "dead": sum(1 for k in cached.get("dead_keys", []) if k in key_set),
                }
            elif cached:
                norm_cached = {
                    "active": min(int(cached.get("active", 0) or 0), len(keys)),
                    "limited": min(int(cached.get("limited", 0) or 0), len(keys)),
                    "dead": min(int(cached.get("dead", 0) or 0), len(keys)),
                }
            else:
                norm_cached = {}
            external.append((provider, self._provider_label(provider), len(keys), norm_cached))
        return {
            "total": len(self.api_keys),
            "active": active,
            "limited": limited,
            "unknown": unknown,
            "dead": dead,
            "invalid_total": len(invalid_set),
            "proxy": self._masked_proxy_text(),
            "external": external,
        }

    _GSKEY_PROVIDER_FALLBACK_EMOJIS = {
        "google": "✨",
        "openai": "🧠",
        "openrouter": "🌐",
        "deepseek": "🔷",
        "anthropic": "🔮",
        "huggingface": "⭐",
        "qwen": "🌊",
        "perplexity": "🔍",
        "groq": "⚡",
        "xai": "🚀",
    }

    def _gskey_provider_icon(self, provider: str) -> str:
        key = str(provider or "").strip().lower()
        fallback = self._GSKEY_PROVIDER_FALLBACK_EMOJIS.get(key, "🔑")
        mode = self._ui_theme_mode()
        is_prem = self._user_is_premium()
        if mode == "minimal" and not is_prem:
            return "·"
        icon_mode = "premium" if (mode == "minimal" and is_prem) else mode
        return gnx_theme_engine.resolve_provider_icon(key, fallback, icon_mode, is_premium=is_prem)

    def _gskey_rich_providers_table(self, counts: dict, *, limit: int | None = None) -> tuple:
        ic_ok = self._ui_icon("ok", "✅")
        ic_wait = self._ui_icon("wait", "⏳")
        ic_dead = self._ui_icon("trash", "🗑️")
        rows = [
            f'<tr><th>Провайдер</th><th align="center">Всего</th>'
            f'<th align="center">{ic_ok}</th><th align="center">{ic_wait}</th>'
            f'<th align="center">{ic_dead}</th></tr>'
        ]
        g_icon = self._gskey_provider_icon("google")
        if counts["total"] == 0 and counts["dead"] == 0:
            rows.append(
                f'<tr><td>{g_icon} <b>Google</b></td><td align="center"><code>0</code></td>'
                f'<td align="center" colspan="3"><i>нет ключей</i></td></tr>'
            )
        else:
            rows.append(
                f'<tr><td>{g_icon} <b>Google</b></td><td align="center"><code>{counts["total"]}</code></td>'
                f'<td align="center"><b>{counts["active"]}</b></td>'
                f'<td align="center">{counts["limited"]}</td>'
                f'<td align="center">{counts["dead"]}</td></tr>'
            )
        ext = counts["external"]
        shown = ext if limit is None else ext[:limit]
        hidden = max(0, len(ext) - len(shown))
        for prov, label, total, cached in shown:
            p_icon = self._gskey_provider_icon(prov)
            safe_label = utils.escape_html(label)
            if cached:
                rows.append(
                    f'<tr><td>{p_icon} <b>{safe_label}</b></td><td align="center"><code>{total}</code></td>'
                    f'<td align="center"><b>{cached.get("active", 0)}</b></td>'
                    f'<td align="center">{cached.get("limited", 0)}</td>'
                    f'<td align="center">{cached.get("dead", 0)}</td></tr>'
                )
            else:
                rows.append(
                    f'<tr><td>{p_icon} <b>{safe_label}</b></td><td align="center"><code>{total}</code></td>'
                    f'<td align="center" colspan="3"><i>не проверен</i></td></tr>'
                )
        return f'<table bordered striped compact>{"".join(rows)}</table>', hidden

    def _gskey_format_ext_line(self, prov: str, label: str, total: int, cached: dict) -> str:
        safe_label = utils.escape_html(label)
        p_icon = self._gskey_provider_icon(prov)
        if cached:
            ic_ok = self._ui_icon("ok", "✅")
            ic_wait = self._ui_icon("wait", "⏳")
            ic_dead = self._ui_icon("trash", "🗑️")
            return (
                f"• {p_icon} <b>{safe_label}:</b> "
                f"{ic_ok} <code>{cached.get('active', 0)}</code> · "
                f"{ic_wait} <code>{cached.get('limited', 0)}</code> · "
                f"{ic_dead} <code>{cached.get('dead', 0)}</code> / <code>{total}</code>"
            )
        return f"• {p_icon} <b>{safe_label}:</b> <code>{total}</code> · не проверялись"

    def _gskey_buttons(self, tab: str = "overview") -> list:
        active_tab = tab if tab in {"overview", "providers", "help"} else "overview"
        invalid_count = len(self.gskey_invalid_keys or [])
        del_btn = {"text": f"🗑 Удалить невалид ({invalid_count})", "data": "gemini:gskey_delete_invalid"}
        if invalid_count:
            del_btn["style"] = "danger"

        def _tab_btn(tab_id: str, label: str) -> dict:
            mark = "✓ " if tab_id == active_tab else ""
            return {"text": f"{mark}{label}", "data": f"gemini:gskey_tab:{tab_id}"}

        return [
            [
                {"text": "🔄 Скан", "data": "gemini:gskey_scan", "style": "primary"},
                {"text": "📤 Валидные", "data": "gemini:gskey_export_valid"},
            ],
            [del_btn],
            [
                _tab_btn("overview", "📊 Обзор"),
                _tab_btn("providers", "🌐 Провайдеры"),
                _tab_btn("help", "❓ Команды"),
            ],
            [
                {"text": "⬅️ Назад", "data": "gemini:ggen_open:tools"},
                {"text": "✖️ Закрыть", "data": "gemini:gskey_close"},
            ],
        ]

    def _gskey_view(self, tab: str = "overview", notice: str = "", scan_summary: str = "") -> tuple:
        active_tab = tab if tab in {"overview", "providers", "help"} else "overview"
        counts = self._gskey_counts()
        ext = counts["external"]
        raw_btns = self._gskey_buttons(active_tab)
        rich_on = self._rich_enabled()
        rich_blocks = []

        ic_ok = self._ui_icon("ok", "✅")
        ic_wait = self._ui_icon("wait", "⏳")
        ic_dead = self._ui_icon("trash", "🗑️")
        ic_globe = self._ui_icon("globe", "🌐")
        ic_question = self._ui_icon("question", "?")
        ic_stats = self._ui_icon("stats", "📊")

        google_summary = (
            f"• {self._gskey_provider_icon('google')} <b>Google (Gemini):</b> не добавлены"
            if counts["total"] == 0
            else (
                f"• {self._gskey_provider_icon('google')} <b>Google (Gemini):</b> <code>{counts['total']}</code> шт. · "
                f"{ic_ok} <code>{counts['active']}</code> · "
                f"{ic_wait} <code>{counts['limited']}</code> · "
                f"{ic_question} <code>{counts['unknown']}</code>"
            )
        )
        proxy_line = f"• {ic_globe} <b>Прокси проверки:</b> {counts['proxy']}"

        if active_tab == "providers":
            title_icon = ic_globe
            title_plain = "Ключи по провайдерам"
            items = [google_summary]
            if counts["dead"] or counts["invalid_total"]:
                items.append(f"• {ic_dead} <b>Невалид в кеше:</b> <code>{counts['invalid_total']}</code>")
            if ext:
                for prov, label, total, cached in ext:
                    items.append(self._gskey_format_ext_line(prov, label, total, cached))
            else:
                items.append("<i>Другие провайдеры не добавлены. Импорт: <code>.gcfg</code> или <code>.ggen skey -add</code> реплаем на файл.</i>")
            items.append(proxy_line)
            plain_blocks = [f"{title_icon} <b>{title_plain}</b>", "", "\n".join(items)]
            if rich_on:
                full_table, _ = self._gskey_rich_providers_table(counts, limit=None)
                rich_blocks = [
                    f"<h3>{title_icon} {title_plain}</h3>",
                    full_table,
                ]
                if not ext:
                    rich_blocks.append("<p><i>Другие провайдеры не добавлены. Импорт: <code>.gcfg</code> или <code>.ggen skey -add</code> реплаем на файл.</i></p>")
                rich_blocks.append(f"<p>{ic_globe} <b>Прокси проверки:</b> {counts['proxy']}</p>")
            ascii_sections = [items]
        elif active_tab == "help":
            title_icon = self._ui_icon("info", "❓")
            title_plain = "Команды skey"
            cmd_pairs = [
                ("<code>.ggen skey</code>", "полный скан всех ключей (или <code>.gcfg keys</code>)"),
                ("<code>.ggen skey -h</code>", "открыть панель без скана"),
                ("<code>.ggen skey check all</code>", "точечная проверка по провайдерам"),
                ("<code>.ggen skey check openrouter</code>", "проверить один провайдер"),
                ("<code>.ggen skey -add</code>", "импорт ключей из reply-файла"),
                ("<code>.ggen skey export</code>", "выгрузить валидные ключи в Избранное"),
                ("<code>.ggen skey delinvalid</code>", "удалить невалидные ключи из конфига"),
                ("<code>.ggen proxy &lt;url|off&gt;</code>", "отдельный прокси для проверки"),
            ]
            cmd_lines = [f"• {cmd} - {desc}" for cmd, desc in cmd_pairs]
            note_line = "<i>Панель показывает кеш последнего скана. Ключи не удаляются сами - только по кнопке или команде.</i>"
            plain_blocks = [f"{title_icon} <b>{title_plain}</b>", "", "\n".join(cmd_lines), "", note_line]
            if rich_on:
                cmd_rows = ['<tr><th>Команда</th><th>Действие</th></tr>'] + [
                    f"<tr><td>{cmd}</td><td>{desc}</td></tr>" for cmd, desc in cmd_pairs
                ]
                rich_blocks = [
                    f"<h3>{title_icon} {title_plain}</h3>",
                    f'<table bordered striped compact>{"".join(cmd_rows)}</table>',
                    f"<blockquote>{note_line}</blockquote>",
                ]
            ascii_sections = [cmd_lines, [note_line]]
        else:
            title_icon = self._ui_icon("keys", "🔑")
            title_plain = "Ключи API"
            summary_lines = [google_summary]
            if counts["dead"] or counts["invalid_total"]:
                summary_lines.append(f"• {ic_dead} <b>Невалид в кеше:</b> <code>{counts['invalid_total']}</code>")
            if ext:
                if len(ext) <= 3:
                    for prov, label, total, cached in ext:
                        summary_lines.append(self._gskey_format_ext_line(prov, label, total, cached))
                else:
                    ext_keys = sum(total for _prov, _label, total, _cached in ext)
                    summary_lines.append(
                        f"• <b>Другие провайдеры:</b> <code>{len(ext)}</code> · "
                        f"ключей <code>{ext_keys}</code> (подробнее во вкладке «Провайдеры»)"
                    )
            summary_lines.append(proxy_line)
            plain_blocks = [f"{title_icon} <b>{title_plain}</b>", "", "\n".join(summary_lines)]
            if rich_on:
                preview_table, hidden = self._gskey_rich_providers_table(counts, limit=4)
                meta_rows = [
                    f"<tr><td>{ic_globe} Прокси</td><td>{counts['proxy']}</td></tr>",
                    f"<tr><td>{ic_dead} Невалид в кеше</td><td><code>{counts['invalid_total']}</code></td></tr>",
                ]
                if counts["unknown"] > 0:
                    meta_rows.append(
                        f"<tr><td>{ic_question} Не проверено (Google)</td><td><code>{counts['unknown']}</code></td></tr>"
                    )
                rich_blocks = [
                    f"<h3>{title_icon} {title_plain}</h3>",
                    preview_table,
                ]
                if hidden > 0:
                    rich_blocks.append(f"<p><i>И ещё {hidden} провайдеров во вкладке «Провайдеры».</i></p>")
                rich_blocks.append(f'<table bordered compact>{"".join(meta_rows)}</table>')
            ascii_sections = [summary_lines]

        if scan_summary:
            clean_scan = str(scan_summary).strip()
            plain_blocks.extend(["", clean_scan])
            if rich_on:
                rich_blocks.append(f"<h4>{ic_stats} Результат скана</h4>")
                rich_blocks.append(f"<blockquote>{clean_scan.replace(chr(10), '<br>')}</blockquote>")
            ascii_sections.append(clean_scan.splitlines())
        if notice:
            clean_notice = str(notice).strip()
            plain_blocks.extend(["", clean_notice])
            if rich_on:
                rich_blocks.append(f"<blockquote>{clean_notice.replace(chr(10), '<br>')}</blockquote>")
            ascii_sections.append([clean_notice])

        if self._is_ascii_layout():
            body = self._ui_ascii_panel("A P I  •  K E Y S", ascii_sections)
        else:
            body = "\n".join(plain_blocks)

        text = self._apply_ui_theme_text(body, promote_leading=True)
        if rich_on:
            themed_rich_blocks = [
                self._apply_ui_theme_text(blk, promote_leading=False) for blk in rich_blocks
            ]
            rich_sections = themed_rich_blocks + [
                [raw_btns[0], raw_btns[1]],
                [raw_btns[2]],
                [raw_btns[3]],
            ]
            if active_tab == "overview":
                quick_cmds = (
                    "<details><summary>Быстрые команды</summary>\n\n"
                    "<p><code>.ggen skey</code> · <code>.ggen skey -h</code> · "
                    "<code>.ggen skey check all</code> · <code>.ggen skey -add</code> · "
                    "<code>.ggen proxy ...</code></p>\n\n</details>"
                )
                rich_sections.append(self._apply_ui_theme_text(quick_cmds, promote_leading=False))
            text = self._rich_panel_text(text, rich_sections)
        return text, self._theme_buttons(raw_btns)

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
            "# GeminiNexus valid keys export",
            "# Только active/валидные по последнему .ggen skey скану.",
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
            notice = "ℹ️ <b>В кеше нет active/валидных ключей.</b>\nЗапусти <code>.ggen skey</code>, потом выгружай."
            if hasattr(entity, "answer"):
                try:
                    return await entity.answer("Нет active/валидных ключей в кеше.", show_alert=True)
                except Exception:
                    pass
            return await self._ui_answer(entity, notice)
        file = io.BytesIO(text.encode("utf-8"))
        file.name = "gemini_valid_keys.txt"
        await self.client.send_file("me", file, caption=f"📤 <b>Валидные ключи:</b> <code>{total}</code>")
        if hasattr(entity, "answer"):
            with contextlib.suppress(Exception):
                await entity.answer(f"Валидные ключи ({total}) отправлены в Избранное.")
        else:
            await self._ui_answer(entity, f"📤 <b>Валидные ключи ({total}) отправлены в Избранное.</b>")

    def _remove_gskey_invalid_keys(self) -> int:
        doomed = set(self.gskey_invalid_keys or [])
        if not doomed:
            return 0
        removed = 0
        providers = (
            "google", "openai", "deepseek", "openrouter", "huggingface",
            "anthropic", "qwen", "perplexity", "groq", "xai",
        )
        cfg_names = list(dict.fromkeys(
            cfg_name
            for provider in providers
            for cfg_name in self._provider_key_candidates(provider)
        ))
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
            for provider in providers:
                if provider != "google":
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
        text, btns = self._gskey_view("overview")
        try:
            await self._panel_form(
                text=text,
                message=message,
                reply_markup=btns,
            )
        except Exception:
            await self._ui_answer(message, str(text))

    async def gskey(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip()
        args_lower = args.lower()
        if args_lower in {"help", "--help", "-help"}:
            return await self._show_gskey_stats_inline(message)
        if args_lower.startswith("check"):
            provider_arg = args.split(maxsplit=1)[1] if len(args.split(maxsplit=1)) > 1 else "all"
            return await self._run_key_check_command(message, provider_arg)
        if args.startswith("-add"):
            reply = await self._rich_file_reply(await message.get_reply_message())
            if not reply or not reply.file:
                return await self._ui_answer(message, "❗️ <b>Ответьте на текстовый файл с ключами командой <code>.ggen skey -add</code></b>")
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
        if args_lower in {"-h", "--having", "having", "panel", "menu", "status"}:
            return await self._show_gskey_stats_inline(message)
        if self._gskey_scan_in_progress():
            return await self._ui_answer(message, "⏳ <b>Скан ключей уже выполняется, подождите.</b>")
        await self._ui_answer(message, '<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji> <b>Сканирую ключи...</b>\n<i>Это может занять время.</i>')
        async with self._get_gskey_scan_lock():
            try:
                report, invalid_keys = await self._scan_keys(force=True)
            except Exception as exc:
                logger.warning("gskey scan failed: %s", type(exc).__name__)
                text, btns = self._gskey_view("overview", notice=f"⚠️ <b>Ошибка скана:</b> <code>{type(exc).__name__}</code>")
                return await self._open_fast_panel(message, text, btns)
        if invalid_keys:
            txt_keys = "\n".join(invalid_keys)
            try:
                await self.client.send_message("me", f"🚫 <b>Gemini: Найден(ы) невалидный(/е) ключ(и):</b>\nНайди и удали из конфига:\n\n<code>{txt_keys}</code>")
                report += "\n\n⚠️ <b>Невалидные ключи отправлены в Избранное!</b>"
            except Exception:
                report += "\n\n⚠️ <b>Найдены невалидные ключи.</b>"
        text, btns = self._gskey_view("overview", scan_summary=report)
        await self._open_fast_panel(message, text, btns)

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
