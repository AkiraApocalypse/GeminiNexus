"""Первый запуск, добавление и проверка ключей."""

import re
import asyncio
import aiohttp
import contextlib
from heroku import utils
from heroku.inline.types import InlineCall
from typing import Optional
from ..base import MODULE_TITLE, PRIVACY_CLI_PROVIDERS


class ProvidersKeyChecksMixin:
    async def _run_generation_with_retries(self, func, *, provider_name: str = "", progress_state=None):
        retries = max(0, int(self.config.get("generation_retries") or 0))
        last_error = None
        for attempt in range(retries + 1):
            try:
                return await func()
            except Exception as e:
                last_error = e
                if attempt >= retries or not self._is_retryable_generation_error(e):
                    raise
                if isinstance(progress_state, dict):
                    progress_state["phase"] = f"retrying {provider_name or 'generation'} {attempt + 1}/{retries}"
                await asyncio.sleep(min(2 + attempt, 5))
        raise last_error or RuntimeError("generation failed")

    def _gcheck_status_text(self, state: dict) -> str:
        lines = [f"{self._ui_icon('keys', '🔑')} <b>Проверка ключей</b>"]
        current_provider = state.get("current_provider") or ""
        current_key = state.get("current_key") or ""
        if current_provider:
            lines.append(
                f"Now: <code>{utils.escape_html(self._provider_label(current_provider))}</code>"
                + (f" · <code>{utils.escape_html(current_key)}</code>" if current_key else "")
            )
            lines.append("")
        total_done = 0
        total_all = 0
        for provider in state.get("providers_order") or []:
            info = state.get("providers", {}).get(provider, {})
            done = int(info.get("done") or 0)
            total = int(info.get("total") or 0)
            running = int(info.get("running") or 0)
            total_done += done
            total_all += total
            line = f"• {utils.escape_html(self._provider_label(provider))}: <code>{done}/{total}</code>"
            if running > 0:
                line += f" · running <code>{running}</code>"
            lines.append(line)
        if total_all:
            lines.append("")
            lines.append(f"Progress: <code>{total_done}/{total_all}</code>")
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True)

    async def _run_gcheck_status(self, status_ref: dict, state: dict):
        while not state.get("done"):
            with contextlib.suppress(Exception):
                status_ref["entity"] = await self._ui_answer(
                    status_ref["entity"],
                    self._gcheck_status_text(state),
                )
            await asyncio.sleep(2)

    async def _check_google_key(self, key: str) -> dict:
        model = self._provider_check_model("google") or "gemini-2.5-flash"
        payload = {"contents": [{"role": "user", "parts": [{"text": "hi"}]}]}
        status, _data, text = await self._http_json_simple(
            "POST",
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
            headers={"Content-Type": "application/json"},
            json_body=payload,
        )
        return {
            "ok": status == 200,
            "models": [(model, status == 200, text[:160])],
            "error": text[:160] if status != 200 else "",
        }

    async def _check_openrouter_key(self, key: str) -> dict:
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/SenkoGuardian",
            "X-Title": "GeminiNexus",
        }
        status, data, text = await self._http_json_simple(
            "GET",
            self._provider_base_url("openrouter").rstrip("/") + "/credits",
            headers=headers,
        )
        balance = ""
        if isinstance(data, dict):
            balance = str((data.get("data") or {}).get("total_credits") or (data.get("data") or {}).get("credit_balance") or "").strip()
        return {
            "ok": status == 200,
            "extra": balance or "",
            "models": [],
            "error": text[:160] if status != 200 else "",
        }

    async def _check_deepseek_key(self, key: str) -> dict:
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
        balance_status, balance_data, balance_text = await self._http_json_simple(
            "GET",
            "https://api.deepseek.com/user/balance",
            headers=headers,
        )
        checks = []
        for model_name in ("deepseek-chat", "deepseek-reasoner"):
            status, _data, text = await self._http_json_simple(
                "POST",
                "https://api.deepseek.com/chat/completions",
                headers=headers,
                json_body={
                    "model": model_name,
                    "messages": [{"role": "user", "content": "hi"}],
                    "max_tokens": 1,
                },
            )
            checks.append((model_name, status == 200, text[:160]))
        balances = []
        if isinstance(balance_data, dict):
            for item in balance_data.get("balance_infos") or []:
                currency = str(item.get("currency") or "").strip()
                total = str(item.get("total_balance") or "").strip()
                if currency and total:
                    balances.append(f"{currency} {total}")
        extra = ", ".join(balances) or ""
        if isinstance(balance_data, dict) and "is_available" in balance_data:
            available = "available" if balance_data.get("is_available") else "unavailable"
            extra = f"{extra} · {available}".strip(" ·") if extra else available
        return {
            "ok": balance_status == 200,
            "extra": extra,
            "models": checks,
            "error": balance_text[:160] if balance_status != 200 else "",
        }

    async def _check_huggingface_key(self, key: str) -> dict:
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
        status, data, text = await self._http_json_simple(
            "GET",
            "https://huggingface.co/api/whoami-v2",
            headers=headers,
        )
        identity = ""
        if isinstance(data, dict):
            identity = str(data.get("name") or data.get("fullname") or data.get("email") or "").strip()
        return {
            "ok": status == 200,
            "extra": identity or "",
            "models": [],
            "error": text[:160] if status != 200 else "",
        }

    async def _check_openai_key(self, key: str) -> dict:
        model = self._provider_check_model("openai") or "gpt-4.1-mini"
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
        status, _data, text = await self._http_json_simple(
            "POST",
            self._provider_base_url("openai").rstrip("/") + "/chat/completions",
            provider="openai",
            headers=headers,
            json_body={
                "model": model,
                "messages": [{"role": "user", "content": "hi"}],
                **(
                    {"max_completion_tokens": 16}
                    if re.match(r"^(o\d|gpt-5)", model.lower())
                    else {"max_tokens": 1}
                ),
            },
        )
        return {
            "ok": status == 200,
            "models": [(model, status == 200, text[:160])],
            "error": text[:160] if status != 200 else "",
        }

    async def _check_openai_compatible_key(self, provider: str, key: str) -> dict:
        provider = self._normalize_provider_name(provider)
        base_url = self._provider_base_url(provider)
        if not base_url:
            raise ValueError(f"Base URL for {provider} is empty")
        model = self._provider_check_model(provider)
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
        if provider == "openrouter":
            headers.update({
                "HTTP-Referer": "https://github.com/SenkoGuardian",
                "X-Title": "GeminiNexus",
            })
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 1,
        }
        status, data, text = await self._http_json_simple(
            "POST",
            base_url.rstrip("/") + "/chat/completions",
            provider=provider,
            headers=headers,
            json_body=payload,
        )
        extra = ""
        if provider == "openrouter":
            with contextlib.suppress(Exception):
                c_status, c_data, _ = await self._http_json_simple(
                    "GET",
                    base_url.rstrip("/") + "/credits",
                    provider=provider,
                    headers=headers,
                )
                if c_status == 200 and isinstance(c_data, dict):
                    balance = str(
                        (c_data.get("data") or {}).get("total_credits")
                        or (c_data.get("data") or {}).get("credit_balance")
                        or ""
                    ).strip()
                    if balance:
                        extra = balance
        return {
            "ok": status == 200,
            "models": [(model, status == 200, text[:160])],
            "extra": extra,
            "error": text[:160] if status != 200 else "",
        }

    async def _check_anthropic_key(self, key: str) -> dict:
        model = self._provider_check_model("anthropic")
        headers = {
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        payload = {
            "model": model,
            "max_tokens": 1,
            "messages": [{"role": "user", "content": "hi"}],
        }
        status, _data, text = await self._http_json_simple(
            "POST",
            self._provider_base_url("anthropic").rstrip("/") + "/v1/messages",
            provider="anthropic",
            headers=headers,
            json_body=payload,
        )
        return {
            "ok": status == 200,
            "models": [(model, status == 200, text[:160])],
            "error": text[:160] if status != 200 else "",
        }

    def _provider_request_keys(self, provider: str) -> list:
        keys = self._get_provider_keys(provider)
        if not keys and self._normalize_provider_name(provider) == "custom" and self._provider_base_url("custom"):
            return [""]
        return keys

    def _custom_provider_problem(self, model: str = "") -> str:
        missing = []
        if not self._provider_base_url("custom"):
            missing.append("Base URL (например <code>http://127.0.0.1:11434/v1</code> для Ollama)")
        if not str(model or "").strip():
            missing.append("модель")
        if not missing:
            return ""
        return (
            "🧩 <b>Custom ещё не настроен:</b> укажите " + " и ".join(missing) + ".\n"
            "<code>.gcfg custom</code> → ✏️ Base URL, затем 📋 Модели (список с сервера) или ✏️ Модель. "
            "➕ Ключ - только если сервер его требует."
        )

    def _provider_missing_key_text(self, provider: str) -> str:
        provider = self._normalize_provider_name(provider)
        if provider == "google":
            return self.strings["no_api_key"]
        if provider == "openrouter":
            return self.strings["no_api_key_Openrouter"]
        return (
            f"❗️ <b>API ключ для {self._provider_label(provider)} не настроен.</b>\n"
            f"<b>Укажите его в конфиге:</b> <code>.cfg gemini {self._provider_primary_key_name(provider)}</code>"
        )

    def _has_any_model_access(self) -> bool:
        if self._normalize_provider_name() in PRIVACY_CLI_PROVIDERS:
            return True
        for prov in list(self.CORE_PROVIDER_ORDER) + list(self.EXTRA_PROVIDER_ORDER):
            if prov != "orchestrator":
                with contextlib.suppress(Exception):
                    if self._provider_request_keys(prov):
                        return True
        with contextlib.suppress(Exception):
            if getattr(self, "agy_pool", None) and self.agy_pool.list_accounts(sync_first=False):
                return True
        pool = getattr(self, "cli_subs_pool", None)
        for tab in ("claude", "codex"):
            with contextlib.suppress(Exception):
                if pool and pool.list_accounts(tab, sync_first=False):
                    return True
        return False

    def _onboarding_view(self, notice: str = ""):
        lines = [
            f"🚀 <b>{MODULE_TITLE} ещё не подключён к модели</b>",
            "Выберите, как подключиться. Проще всего - бесплатный ключ Gemini: "
            "<code>aistudio.google.com/apikey</code> → Create API key → вставьте его кнопкой ниже.",
            "<i>Подписки (Antigravity, Claude Code, Codex) - через кнопку «Подписка», "
            "а бесплатный CLI-агент OpenCode - через кнопку «CLI-агенты».</i>",
        ]
        if notice:
            lines.extend(["", notice])
        btns = [
            [{
                "text": label,
                "input": f"Вставьте API-ключ ({url})",
                "handler": self._onboard_key_input,
                "kwargs": {"provider": prov},
            }]
            for prov, label, url in self._ONBOARD_PROVIDERS
        ]
        btns.append([{"text": "💸 Подписка: agy / Claude / Codex", "callback": self._onboard_subs_cb}])
        btns.append([{"text": "🖥 CLI-агенты (бесплатный OpenCode)", "callback": self._gcfg_cli_home_cb}])
        btns.append([{"text": "❌ Закрыть", "callback": self._gcfg_close_cb}])
        return "\n".join(lines), btns

    async def _onboard_subs_cb(self, call: InlineCall):
        text, btns = self._gsubs_view()
        await self._panel_edit(call, text, btns)

    async def _onboard_check_key(self, provider: str, key: str) -> Optional[bool]:
        return await self._check_provider_key(provider, key)

    async def _check_provider_key(self, provider: str, key: str) -> Optional[bool]:
        provider = self._normalize_provider_name(provider)
        reject = {401, 403}
        if provider == "google":
            url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1"
            headers = {"x-goog-api-key": key}
            reject = {400, 401, 403}
        elif provider == "anthropic":
            base = self._provider_base_url(provider)
            if not base:
                return None
            url = base.rstrip("/") + "/v1/models?limit=1"
            headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        else:
            base = self._provider_base_url(provider)
            if not base:
                return None
            url = base.rstrip("/") + ("/key" if provider == "openrouter" else "/models")
            headers = {"Authorization": f"Bearer {key}"}
        try:
            try:
                _proxy = self._net_proxy(self._net_route_for(provider))
            except self.NetRouteError:
                return None
            async with self._aiohttp_session(_proxy) as session:
                async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    if resp.status == 200:
                        return True
                    if resp.status in reject:
                        return False
                    return None
        except Exception:
            return None

    async def _onboard_key_input(self, call: InlineCall, query: str = None, *args, provider: str = None, **kwargs):
        provider = self._normalize_provider_name(provider or kwargs.get("provider") or "")
        key = str(query or kwargs.get("query") or kwargs.get("text") or "").strip()
        if not provider or not key or " " in key:
            text, btns = self._onboarding_view("⚠️ Пустой или неверный ключ - вставьте его целиком.")
            return await self._ui_edit(call, text, reply_markup=btns)
        ok = await self._onboard_check_key(provider, key)
        if ok is False:
            text, btns = self._onboarding_view(
                f"⛔ {utils.escape_html(self._provider_label(provider))} не принял ключ. Проверьте его и вставьте снова."
            )
            return await self._ui_edit(call, text, reply_markup=btns)
        cfg_name = self._provider_primary_key_name(provider)
        current = [k.strip() for k in str(self.config.get(cfg_name, "") or "").split(",") if k.strip()]
        if key not in current:
            self.config[cfg_name] = ",".join([key, *current])
        if provider == "google":
            self._sync_google_keys_cache()
        try:
            model = self._switch_provider(provider)
        except Exception as e:
            text, btns = self._onboarding_view(f"⚠️ Ключ сохранён, но провайдер не переключился: {utils.escape_html(str(e)[:150])}")
            return await self._ui_edit(call, text, reply_markup=btns)
        check = "ключ работает" if ok else "проверить ключ не удалось (сеть), но он сохранён"
        text, btns = self._connected_view(self._provider_label(provider), check, str(model))
        await self._ui_edit(call, text, reply_markup=btns)

    def _provider_switch_buttons(self):
        providers = list(self.CORE_PROVIDER_ORDER) + list(self.EXTRA_PROVIDER_ORDER)
        current = self._normalize_provider_name()
        rows = []
        row = []
        for provider in providers:
            label = self._provider_label(provider)
            prefix = "✓ " if provider == current else ""
            row.append({
                "text": f"{prefix}{label}",
                "callback": self._gprovider_cb,
                "args": (provider,),
            })
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        return rows

    def _provider_switch_text(self) -> str:
        current_provider = self._normalize_provider_name()
        effective = self._resolve_effective_model(current_provider, self.config.get("model_name"), [], "")
        return (
            f"<b>Текущий провайдер:</b> <code>{self._provider_label(current_provider)}</code>\n"
            f"<b>Configured model:</b> <code>{utils.escape_html(str(self.config['model_name']))}</code>\n"
            f"<b>Модель:</b> <code>{utils.escape_html(effective)}</code>\n"
            f"<b>Profile:</b> <code>{utils.escape_html(str(self.config.get('model_profile') or 'manual'))}</code>"
        )
