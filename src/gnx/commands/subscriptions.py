""".gsubs и остатки лимитов подписок."""

import os
import time
import json
import contextlib
import nexus_agy_pool
from heroku import loader, utils
from heroku.inline.types import InlineCall
from herokutl.tl.types import Message
from gnx import paths as gnx_paths
from gnx.providers import cli_subs_pool as gnx_cli_subs_pool
from ..base import _parse_switch, _scrub_secrets, _spawn


class CommandsSubscriptionsMixin:
    def _glimits_agy_env(self) -> dict:
        extra_env = {
            "PATH": gnx_paths.build_cli_path_env() if gnx_paths else os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "TERM": "dumb",
            "CI": "true",
            "PYTHONIOENCODING": "utf-8",
        }
        self._net_proxy_env(extra_env, self._net_proxy("agy"), agy=True)
        return extra_env

    def _format_glimits_usage_ascii(self, usage_cache) -> list:
        if not isinstance(usage_cache, dict) or not usage_cache.get("groups"):
            return ["  <i>кэш лимитов пуст (обновляется по кнопке)</i>"]
        out = []
        for g in usage_cache.get("groups", []):
            g_name = str(g.get("name") or "")
            low = g_name.lower()
            if "argon" in low:
                label = "Argon"
            elif "gemini" in low:
                label = "Gemini"
            elif "claude" in low or "gpt" in low:
                label = "Claude / GPT"
            else:
                label = g_name[:16]
            buckets = g.get("buckets", [])
            if len(buckets) == 1:
                b = buckets[0]
                pct, tail = nexus_agy_pool.usage_bucket_view(b)
                bar = self._ascii_bar(pct)
                w = str(b.get("window") or "")
                w_lbl = "5h" if w == "5h" else ("7d" if w == "weekly" else w)
                st = tail or (f"{self._ui_icon('spark', '◈')} Ready" if pct >= 99.5 else f"{pct:.1f}%")
                out.append(f"  <code>{label:<12}</code> {bar} <code>{pct:5.1f}%</code> ({w_lbl}) {st}")
            else:
                out.append(f"  {self._ui_icon('spark', '◈')} <b>{utils.escape_html(label)}</b>")
                for b in buckets:
                    w = str(b.get("window") or "")
                    w_lbl = "5-Hour" if w == "5h" else ("Weekly" if w == "weekly" else w)
                    pct, tail = nexus_agy_pool.usage_bucket_view(b)
                    bar = self._ascii_bar(pct)
                    st = tail or (f"{self._ui_icon('ok', '✓')} Ready" if pct >= 99.5 else "")
                    out.append(f"    <code>{w_lbl:<7}</code> {bar} <code>{pct:5.1f}%</code> {st}".rstrip())
        return out or ["  <i>нет данных</i>"]

    def _format_glimits_usage_minimal(self, usage_cache) -> list:
        if not isinstance(usage_cache, dict) or not usage_cache.get("groups"):
            return ["   <i>нет кэша</i>"]
        out = []
        for g in usage_cache.get("groups", []):
            g_name = str(g.get("name") or "")
            low = g_name.lower()
            label = "Argon" if "argon" in low else ("Gemini" if "gemini" in low else ("Claude/GPT" if ("claude" in low or "gpt" in low) else g_name[:12]))
            buckets = g.get("buckets", [])
            parts = []
            for b in buckets[:2]:
                w = str(b.get("window") or "")
                w_lbl = "5h" if w == "5h" else ("7d" if w == "weekly" else w)
                pct, tail = nexus_agy_pool.usage_bucket_view(b)
                bar = self._minimal_bar(pct, width=6)
                parts.append(f"{w_lbl} {bar} <code>{pct:.0f}%</code>" + (f" {tail}" if tail else ""))
            if parts:
                out.append(f"   <code>{label:<10}</code> · " + " · ".join(parts))
        return out or ["   <i>нет данных</i>"]

    async def _close_fast_panel_call(self, call: InlineCall, fallback_html: str):
        with contextlib.suppress(Exception):
            await call.answer("Закрыто")
        deleted = False
        if getattr(call, "unit_id", None):
            with contextlib.suppress(Exception):
                deleted = bool(await call.delete())
        if not deleted:
            inline_mid = getattr(call, "inline_message_id", None)
            if inline_mid is not None:
                units = getattr(self.inline, "_units", {}) or {}
                for u in list(units.values()):
                    if isinstance(u, dict) and u.get("inline_message_id") == inline_mid and u.get("chat") and u.get("message_id"):
                        with contextlib.suppress(Exception):
                            await self.client.delete_messages(u["chat"], u["message_id"])
                            deleted = True
                        break
        if not deleted and getattr(call, "chat_id", None) and getattr(call, "message_id", None):
            with contextlib.suppress(Exception):
                await self.client.delete_messages(call.chat_id, call.message_id)
                deleted = True
        if not deleted:
            with contextlib.suppress(Exception):
                await call.edit(self._own_prefix(fallback_html), reply_markup=None)

    @staticmethod
    def _normalize_gsubs_tab(raw: object) -> str:
        val = str(raw or "").strip().lower()
        if val in {"agy", "antigravity", "ag"}:
            return "agy"
        if val in {"claude", "claude_code", "anthropic", "claudecli"}:
            return "claude"
        if val in {"codex", "openai", "chatgpt"}:
            return "codex"
        return ""

    def _format_cli_sub_usage_lines(self, pool, acc, minimal: bool = False, ascii_mode: bool = False) -> list:
        err_line = []
        last_err = str(getattr(acc, "last_error", "") or "").strip()
        if last_err and (not acc.logged_in or float(getattr(acc, "cooldown_until", 0) or 0) > time.time()):
            err_short = _scrub_secrets(" ".join(last_err.split()))[:110]
            err_line = [f"   <i>{utils.escape_html(err_short)}</i>"]
        if not acc.logged_in:
            if acc.auth_kind == "apikey":
                return err_line or [f"   <i>ключ недействителен - замените через {self._hint('gsubs add')}</i>"]
            return ["   <i>не авторизован - войдите заново</i>", *err_line]
        rows, age = pool.usage_rows(acc) if hasattr(pool, "usage_rows") else ([], "")
        if not rows:
            if acc.auth_kind == "apikey":
                return err_line
            return ["   <i>нет данных о квотах - нажмите «Проверить» или сделайте запрос</i>", *err_line]
        out = []
        for r in rows[: (2 if minimal else 4)]:
            pct = float(r["remaining"])
            if ascii_mode and not minimal:
                bar = self._ascii_bar(pct, width=10)
            else:
                bar = self._minimal_bar(pct, width=6 if minimal else 8)
            if r["reset"]:
                tail = " ↻ сброшен"
            elif r["eta"]:
                tail = f" ↻ {utils.escape_html(r['eta'])}"
            else:
                tail = ""
            flag = " [limit]" if r.get("limited") else ""
            if ascii_mode and not minimal:
                out.append(f"  <code>{utils.escape_html(r['window']):<9}</code> {bar} <code>{pct:5.1f}%</code>{tail}{flag}")
            else:
                out.append(f"   <code>{utils.escape_html(r['window']):<9}</code> {bar} <code>{pct:.0f}%</code>{tail}{flag}")
        if age:
            indent = "  " if (ascii_mode and not minimal) else "   "
            out.append(f"{indent}<i>ост. квоты · обновлено {utils.escape_html(age)}</i>")
        return out + err_line

    @loader.command(alias="гсабы", aliases=["гсабы", "gclilimits"])
    async def gsubs(self, message: Message, raw_args: str = None):
        """[agy|claude|codex] [sync|check [№]|auto [on|off]|use <№>|mode <failover|rr>|toggle <№>|add|del <№>|login|import|keys|purge] - подписки Antigravity / Claude Code / Codex."""
        args = (raw_args if raw_args is not None else utils.get_args_raw(message) or "").strip()
        tokens = args.split()
        parsed_tab = self._normalize_gsubs_tab(tokens[0]) if tokens else ""
        explicit_tab = bool(parsed_tab)
        if explicit_tab:
            tab = parsed_tab
            tokens = tokens[1:]
        else:
            tab = self._gsubs_default_tab()

        if not tokens:
            auto_target = self._gsubs_agy_auto_refresh_target() if tab == "agy" else ""
            notice = "⏳ Авто-лимит: обновляю данные активного аккаунта..." if auto_target else ""
            text, btns = self._gsubs_view(tab=tab, notice=notice)
            form = await self._open_fast_panel(message, text, btns)
            if form and auto_target and getattr(self, "agy_pool", None):
                _spawn(self._gsubs_agy_auto_refresh_task(form, self.agy_pool, auto_target))
            return

        sub = tokens[0].lower()
        rest = " ".join(tokens[1:]).strip()

        if sub == "add":
            raw_payload = rest
            if not raw_payload and message.is_reply:
                reply = await self._rich_file_reply(await message.get_reply_message())
                if reply and getattr(reply, "file", None):
                    data_bytes = await reply.download_media(bytes)
                    raw_payload = data_bytes.decode("utf-8", errors="replace") if data_bytes else ""
                elif reply and getattr(reply, "raw_text", None):
                    raw_payload = reply.raw_text
            parsed_json = None
            if (raw_payload or "").lstrip().startswith("{"):
                with contextlib.suppress(Exception):
                    cand = json.loads(raw_payload)
                    if isinstance(cand, dict):
                        parsed_json = cand
            has_agy_token = isinstance(parsed_json, dict) and isinstance(parsed_json.get("token"), dict)
            is_agy_payload = (explicit_tab and tab == "agy") or (not explicit_tab and has_agy_token)
            if is_agy_payload:
                agy_pool = getattr(self, "agy_pool", None)
                if not agy_pool:
                    return await self._ui_answer(message, "❌ Движок OAuth-пула <code>nexus_agy_pool</code> не загружен.")
                if not isinstance(parsed_json, dict) or not isinstance(parsed_json.get("token"), dict):
                    return await self._ui_answer(
                        message,
                        "❌ Неверный формат OAuth-токена Antigravity (ожидается JSON с полем <code>token</code>).",
                    )
                email, changed = agy_pool.upsert_token_data(parsed_json, source_mtime=time.time(), make_active=False)
                if email and hasattr(agy_pool, "unhide_server_email"):
                    agy_pool.unhide_server_email(email)
                if not email:
                    return await self._ui_answer(message, "❌ Не удалось распознать OAuth-токен Antigravity.")
                return await self._ui_answer(
                    message,
                    f"✅ Аккаунт <code>{utils.escape_html(nexus_agy_pool.mask_email(email))}</code> "
                    f"{'добавлен/обновлён' if changed else 'уже есть'} в пуле Antigravity."
                )
            cli_pool = getattr(self, "cli_subs_pool", None)
            if not cli_pool:
                return await self._ui_answer(message, "❌ Движок пула подписок <code>cli_subs_pool</code> не загружен.")
            if parsed_json is None and tab in {"claude", "codex"}:
                bulk_keys = cli_pool.extract_api_keys(tab, raw_payload)
                if len(bulk_keys) > 1:
                    added, dup = cli_pool.import_api_keys(tab, bulk_keys)
                    return await self._ui_answer(
                        message,
                        f"✅ <b>{tab}:</b> найдено ключей <code>{len(bulk_keys)}</code>, добавлено <code>{added}</code>, "
                        f"уже были <code>{dup}</code>.\nПроверить: <code>.gsubs {tab} keys</code> · удалить мёртвые: <code>.gsubs {tab} purge</code>"
                    )
            try:
                prov_added, acc = cli_pool.upsert_credentials_payload(raw_payload, provider_hint=tab, make_active=False)
                return await self._ui_answer(
                    message,
                    f"✅ Подписка <code>{utils.escape_html(acc.label)}</code> ({acc.tier.upper()}) "
                    f"добавлена в пул <code>{prov_added}</code>."
                )
            except Exception as e:
                return await self._ui_answer(
                    message,
                    f"❌ <b>Не удалось импортировать:</b> <code>{utils.escape_html(str(e))}</code>\n"
                    "Ответьте на JSON-файл учётных данных или передайте API-ключ."
                )

        if tab == "agy":
            agy_pool = getattr(self, "agy_pool", None)
            if not agy_pool:
                return await self._ui_answer(message, "❌ Движок OAuth-пула <code>nexus_agy_pool</code> не загружен.")

            if sub in {"auto", "autorefresh"}:
                val_s = rest.lower()
                if _parse_switch(val_s) is True:
                    new_val = agy_pool.set_auto_refresh(True)
                elif _parse_switch(val_s) is False:
                    new_val = agy_pool.set_auto_refresh(False)
                elif not val_s:
                    new_val = agy_pool.set_auto_refresh()
                else:
                    return await self._ui_answer(message, "⚠️ Использование: <code>.gsubs agy auto on|off</code>")
                state_txt = "ВКЛ (1 активный аккаунт при открытии, TTL 5м)" if new_val else "ВЫКЛ (только вручную)"
                return await self._ui_answer(message, f"⏱ <b>Авто-обновление Antigravity:</b> <code>{state_txt}</code>")

            if sub == "sync":
                email, changed = agy_pool.sync_server_active_account(force=True)
                if not email:
                    return await self._ui_answer(message, "⚠️ Файл входа agy (<code>antigravity-oauth-token</code> или <code>antigravity-oauth-token-unified</code>) на сервере не найден.")
                masked = nexus_agy_pool.mask_email(email)
                return await self._ui_answer(
                    message,
                    f"✅ <b>Antigravity OAuth синхронизирован:</b> <code>{utils.escape_html(masked)}</code> "
                    f"({'добавлен/обновлён' if changed else 'уже актуален'})."
                )

            if sub == "check":
                st_msg = await self._ui_answer(message, "⏳ <b>Проверка квот Antigravity выбранного аккаунта...</b>")
                agy_bin = self.config.get("agy_path") or (gnx_paths.agy_bin_path() if gnx_paths else "agy")
                try:
                    acc, _ = await agy_pool.refresh_usage_for_account(
                        ref=rest,
                        agy_path=agy_bin,
                        extra_env=self._glimits_agy_env(),
                        timeout=25,
                    )
                    self._model_catalog_cache.pop("agy", None)
                    text, _ = self._gsubs_view(
                        tab="agy",
                        notice=f"Квота <code>{utils.escape_html(nexus_agy_pool.mask_email(acc.email))}</code> обновлена.",
                    )
                    return await self._ui_answer(st_msg, text)
                except Exception as e:
                    return await self._ui_answer(
                        st_msg,
                        f"❌ <b>Не удалось получить квоту:</b> <code>{utils.escape_html(_scrub_secrets(str(e))[:220])}</code>",
                    )

            if sub in {"use", "switch", "active"}:
                if not rest:
                    return await self._ui_answer(message, "⚠️ Укажите номер или email: <code>.gsubs agy use 1</code>")
                acc = agy_pool.set_active_account(rest)
                if not acc:
                    return await self._ui_answer(message, "❌ Аккаунт Antigravity в пуле не найден.")
                return await self._ui_answer(
                    message,
                    f"✅ <b>Основной аккаунт Antigravity:</b> <code>{utils.escape_html(nexus_agy_pool.mask_email(acc.email))}</code>"
                )

            if sub == "mode":
                if rest.lower() not in {"failover", "rr", "round_robin", "round-robin"}:
                    return await self._ui_answer(message, "⚠️ Укажите режим: <code>.gsubs agy mode failover|rr</code>")
                new_m = agy_pool.set_rotation_mode(rest)
                return await self._ui_answer(message, f"🔀 <b>Режим ротации Antigravity:</b> <code>{new_m}</code>")

            if sub == "toggle":
                if not rest:
                    return await self._ui_answer(message, "⚠️ Укажите номер или email: <code>.gsubs agy toggle 2</code>")
                acc = agy_pool.toggle_account(rest)
                if not acc:
                    return await self._ui_answer(message, "❌ Аккаунт Antigravity не найден.")
                return await self._ui_answer(
                    message,
                    f"⚙️ <code>{utils.escape_html(nexus_agy_pool.mask_email(acc.email))}</code>: <code>{'ВКЛ' if acc.enabled else 'ВЫКЛ'}</code>"
                )

            if sub in {"del", "delete", "rm"}:
                if not rest:
                    return await self._ui_answer(message, "⚠️ Укажите номер или email: <code>.gsubs agy del 2</code>")
                removed = agy_pool.remove_account(rest)
                if not removed:
                    return await self._ui_answer(message, "❌ Аккаунт Antigravity не найден.")
                return await self._ui_answer(
                    message,
                    f"🗑️ Аккаунт <code>{utils.escape_html(nexus_agy_pool.mask_email(removed))}</code> удалён из пула Antigravity."
                )

            if sub == "login":
                return await self._ui_answer(
                    message,
                    "ℹ️ Для Antigravity выполните <code>agy login</code> на сервере (затем <code>.gsubs agy sync</code>) "
                    "или ответьте на JSON файла входа (<code>antigravity-oauth-token</code> или <code>-unified</code>) командой <code>.gsubs agy add</code>."
                )

            return await self._ui_answer(
                message,
                "⚠️ Использование: <code>.gsubs agy</code>, <code>sync</code>, <code>check [№]</code>, "
                "<code>auto [on|off]</code>, <code>use №</code>, <code>mode failover|rr</code>, <code>add</code>"
            )

        pool = getattr(self, "cli_subs_pool", None)
        if not pool:
            return await self._ui_answer(message, "❌ Движок пула подписок <code>cli_subs_pool</code> не загружен.")

        if sub in {"auto", "autorefresh"} and tab == "claude":
            want = _parse_switch(rest.lower())
            if rest and want is None:
                return await self._ui_answer(message, "⚠️ Использование: <code>.gsubs claude auto on|off</code>")
            new_val = pool.set_claude_renewal(want)
            state_txt = "ВКЛ (выбранный аккаунт, перед окончанием срока)" if new_val else "ВЫКЛ"
            return await self._ui_answer(message, f"⏱ <b>Авто-обновление токена Claude:</b> <code>{state_txt}</code>")

        if sub == "sync":
            acc_id, changed = pool.sync_server_claude(force=True) if tab == "claude" else pool.sync_server_codex(force=True)
            if not acc_id:
                return await self._ui_answer(message, utils.escape_html(str(pool.get_server_hint(tab) or '')) or f"⚠️ Валидный профиль <code>{tab}</code> на сервере не найден.")
            return await self._ui_answer(
                message,
                f"✅ <b>{tab.capitalize()}:</b> профиль <code>{utils.escape_html(gnx_cli_subs_pool.mask_label(acc_id))}</code> "
                f"{'добавлен/обновлён' if changed else 'уже актуален'}."
            )

        if sub == "check":
            st_msg = await self._ui_answer(message, f"<i>Проверяю квоты {tab} для 1 выбранного аккаунта...</i>")
            try:
                await self._gsubs_region_guard(tab)
                acc, detail = await pool.refresh_account(
                    tab,
                    ref=rest,
                    claude_bin=self._get_cli_binary("claude_code") or (gnx_paths.claude_bin_path() if gnx_paths else "claude"),
                    codex_bin=self._get_cli_binary("codex") or (gnx_paths.codex_bin_path() if gnx_paths else "codex"),
                    proxy=await self._net_proxy_async("accounts"),
                    timeout=18,
                )
                text, _ = self._gsubs_view(tab=tab, notice=f"<code>{utils.escape_html(acc.label)}</code>: {utils.escape_html(detail)}")
                return await self._ui_answer(st_msg, text)
            except Exception as e:
                return await self._ui_answer(st_msg, f"❌ <b>Ошибка:</b> <code>{utils.escape_html(_scrub_secrets(str(e))[:220])}</code>")

        if sub in {"import", "импорт"}:
            added, dup = pool.import_api_keys(tab, self._gsubs_config_keys(tab))
            src = "Openai_api_key" if tab == "codex" else "Anthropic_api_key"
            return await self._ui_answer(
                message,
                f"📥 <b>{tab}:</b> из <code>{src}</code> добавлено <code>{added}</code>, уже были <code>{dup}</code>."
            )

        if sub in {"keys", "checkkeys", "keycheck"}:
            st_msg = await self._ui_answer(message, f"⏳ <b>Проверяю API-ключи {tab}…</b>")
            if isinstance(st_msg, list) and st_msg:
                st_msg = st_msg[0]
            try:
                notice = await self._gsubs_run_key_check(st_msg, tab)
            except Exception as e:
                notice = f"Ошибка: <code>{utils.escape_html(_scrub_secrets(str(e))[:200])}</code>"
            text, _ = self._gsubs_view(tab=tab, notice=notice)
            return await self._ui_answer(st_msg, text)

        if sub in {"purge", "clean"}:
            removed = pool.purge_dead_keys(tab)
            return await self._ui_answer(message, f"🗑 <b>{tab}:</b> удалено мёртвых ключей <code>{removed}</code>.")

        if sub in {"use", "switch", "active"}:
            if not rest:
                return await self._ui_answer(message, f"⚠️ Укажите номер: <code>.gsubs {tab} use 1</code>")
            acc = pool.set_active_account(tab, rest)
            if not acc:
                return await self._ui_answer(message, "❌ Подписка не найдена.")
            return await self._ui_answer(message, f"✅ <b>Активная подписка {tab}:</b> <code>{utils.escape_html(acc.label)}</code>")

        if sub == "mode":
            if rest.lower() not in {"failover", "rr", "round_robin", "round-robin"}:
                return await self._ui_answer(message, f"⚠️ Укажите режим: <code>.gsubs {tab} mode failover|rr</code>")
            new_m = pool.set_rotation_mode(tab, rest)
            return await self._ui_answer(message, f"🔀 <b>Режим ротации {tab}:</b> <code>{new_m}</code>")

        if sub == "toggle":
            if not rest:
                return await self._ui_answer(message, f"⚠️ Укажите номер: <code>.gsubs {tab} toggle 1</code>")
            acc = pool.toggle_account(tab, rest)
            if not acc:
                return await self._ui_answer(message, "❌ Подписка не найдена.")
            return await self._ui_answer(message, f"⚙️ <code>{utils.escape_html(acc.label)}</code>: <code>{'ВКЛ' if acc.enabled else 'ВЫКЛ'}</code>")

        if sub in {"del", "delete", "rm"}:
            if not rest:
                return await self._ui_answer(message, f"⚠️ Укажите номер: <code>.gsubs {tab} del 1</code>")
            removed = pool.remove_account(tab, rest)
            if not removed:
                return await self._ui_answer(message, "❌ Подписка не найдена.")
            return await self._ui_answer(message, f"🗑️ Подписка <code>{utils.escape_html(removed)}</code> удалена из пула {tab}.")

        if sub == "login":
            if tab != "codex":
                return await self._ui_answer(
                    message,
                    "ℹ️ Для Claude Code выполните <code>claude auth login</code> на сервере (и <code>.gsubs claude sync</code>) "
                    "или отправьте <code>~/.claude/.credentials.json</code> командой <code>.gsubs claude add</code>."
                )
            codex_bin = self._get_cli_binary("codex") or (gnx_paths.codex_bin_path() if gnx_paths else "codex")
            try:
                staging_dir, proc, url, code = await pool.start_codex_device_login(
                    codex_bin=codex_bin,
                    proxy=await self._net_proxy_async("accounts"),
                )
                sent = await self._ui_answer(
                    message,
                    "<b>Вход в ChatGPT / Codex по коду</b>\n\n"
                    f"1. Откройте ссылку: {utils.escape_html(url)}\n"
                    f"2. Введите код: <code>{utils.escape_html(code or 'см. консоль')}</code>\n\n"
                    "<i>Ожидаю подтверждение (до 5 мин)...</i>"
                )
                _spawn(self._gsubs_codex_device_login_task(sent, pool, staging_dir, proc))
                return
            except Exception as e:
                return await self._ui_answer(message, f"❌ <b>Ошибка device-auth:</b> <code>{utils.escape_html(str(e)[:220])}</code>")

        await self._ui_answer(
            message,
            "⚠️ Использование: <code>.gsubs [agy|claude|codex]</code>, <code>sync</code>, <code>check [№]</code>, "
            "<code>auto [on|off]</code>, <code>use №</code>, <code>mode failover|rr</code>, <code>add</code>, <code>login</code>, "
            "<code>import</code> (ключи из конфига), <code>keys</code> (проверить все ключи), <code>purge</code> (удалить мёртвые)"
        )
