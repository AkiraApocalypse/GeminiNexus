"""Панели .gsubs: пулы подписок Antigravity, Claude Code и Codex."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import time
import nexus_agy_pool
from heroku import utils
from heroku.inline.types import InlineCall
from gnx import paths as gnx_paths
from gnx.providers import cli_subs_pool as gnx_cli_subs_pool
from ..base import _scrub_secrets, _spawn, logger


class GsubsPanelsMixin:
    async def _claude_token_tick(self) -> None:
        pool = getattr(self, "cli_subs_pool", None)
        if not pool or self._cli_pool_auth_kind("claude_code") != "oauth":
            return
        binary = self._get_cli_binary("claude_code")
        acc_id = pool.claim_claude_renewal() if binary else ""
        if not acc_id:
            return
        try:
            await self._gsubs_region_guard("claude")
            proxy = await self._net_proxy_async("accounts")
        except Exception:
            pool.retry_claude_renewal_soon(acc_id)
            raise
        ok, note = await pool.renew_claude_token(acc_id, claude_bin=binary, proxy=proxy)
        logger.log(logging.INFO if ok else logging.WARNING, "Gemini: вход Claude: %s", note)

    async def _claude_token_loop(self) -> None:
        while True:
            await asyncio.sleep(120)
            try:
                await self._claude_token_tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Gemini: вход Claude не обновлён: %s", _scrub_secrets(str(exc)))

    async def _gsubs_close_cb(self, call: InlineCall):
        await self._close_fast_panel_call(call, "<b>Панель подписок закрыта.</b>")

    def _gsubs_default_tab(self) -> str:
        cur_p = str(self.config.get("provider") or "").strip().lower()
        if cur_p in {"claude_code", "anthropic"}:
            return "claude"
        if cur_p in {"codex", "openai", "chatgpt"}:
            return "codex"
        if cur_p == "agy":
            return "agy"
        agy_pool = getattr(self, "agy_pool", None)
        if agy_pool and agy_pool.list_accounts(sync_first=False):
            return "agy"
        return "claude"

    def _gsubs_agy_auto_refresh_target(self) -> str:
        agy_pool = getattr(self, "agy_pool", None)
        if not agy_pool or not agy_pool.get_auto_refresh():
            return ""
        accounts = agy_pool.list_accounts(sync_first=True)
        if not accounts:
            return ""
        active_email = agy_pool.get_active_email()
        target_acc = next((a for a in accounts if a.email == active_email), accounts[0])
        uc = target_acc.usage_cache or {}
        checked_at = float(uc.get("checked_at") or uc.get("ts") or 0)
        if time.time() - checked_at >= 300:
            return target_acc.email
        return ""

    async def _gsubs_agy_auto_refresh_task(self, target_entity, agy_pool, target_email: str):
        try:
            agy_bin = self.config.get("agy_path") or (gnx_paths.agy_bin_path() if gnx_paths else "agy")
            acc, _ = await agy_pool.refresh_usage_for_account(
                ref=target_email,
                agy_path=agy_bin,
                extra_env=self._glimits_agy_env(),
                timeout=25,
            )
            self._model_catalog_cache.pop("agy", None)
            notice = f"Авто-лимит: квоты <code>{utils.escape_html(nexus_agy_pool.mask_email(acc.email))}</code> обновлены."
        except Exception as e:
            notice = f"Авто-лимит: ошибка - <code>{utils.escape_html(_scrub_secrets(str(e))[:140])}</code>"
        with contextlib.suppress(Exception):
            new_text, new_btns = self._gsubs_view(tab="agy", notice=notice)
            if hasattr(target_entity, "edit"):
                await self._panel_edit(target_entity, new_text, new_btns)

    def _gsubs_tab_row(self, tab: str) -> list:
        return [
            {"text": f"{'✓ ' if tab == 'agy' else ''}Antigravity", "data": "gemini:gsubs_tab:agy"},
            {"text": f"{'✓ ' if tab == 'claude' else ''}Claude", "data": "gemini:gsubs_tab:claude"},
            {"text": f"{'✓ ' if tab == 'codex' else ''}Codex", "data": "gemini:gsubs_tab:codex"},
        ]

    @staticmethod
    def _gsubs_acc_hash(acc_id: str) -> str:
        return hashlib.sha1(str(acc_id or "").encode("utf-8")).hexdigest()[:6]

    def _gsubs_account_buttons(self, tab: str, acc_ids: list, active_id: str, del_mode: bool) -> list:
        rows = []
        if not acc_ids:
            return rows
        limit = 12 if del_mode else 6
        row = []
        for idx, acc_id in enumerate(acc_ids[:limit], 1):
            if del_mode:
                row.append({"text": f"🗑 #{idx}", "data": f"gemini:gsubs_delask:{tab}:{idx}:{self._gsubs_acc_hash(acc_id)}"})
            else:
                mark = "✓ " if acc_id == active_id else ""
                row.append({"text": f"{mark}#{idx}", "data": f"gemini:gsubs_use:{tab}:{idx}:{self._gsubs_acc_hash(acc_id)}"})
            if len(row) == 3:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        if del_mode:
            rows.append([{"text": "← Готово", "data": f"gemini:gsubs_tab:{tab}"}])
        else:
            rows.append([{"text": "🗑 Удалить аккаунт…", "data": f"gemini:gsubs_delmode:{tab}"}])
        return rows

    def _gsubs_agy_view(self, tab_row: list, notice: str = "", del_mode: bool = False, tier_mode: bool = False) -> tuple:
        pool = getattr(self, "agy_pool", None)
        is_min = self._is_minimal_layout()
        close_btn = [{"text": ("× Закрыть" if is_min else "✖️ Закрыть"), "callback": self._gsubs_close_cb}]
        if not pool:
            return self._apply_ui_theme_text("❌ Движок OAuth-пула <code>nexus_agy_pool</code> не загружен."), [tab_row, close_btn]

        accounts = pool.list_accounts(sync_first=True)
        active_email = pool.get_active_email()
        auto_refresh = pool.get_auto_refresh()
        now = time.time()
        mode_short = "ТОЛЬКО ВЫБРАННЫЙ"
        auto_short = "ON" if auto_refresh else "OFF"
        hint_html = f"<i>{self._hint('gsubs')} agy sync · check [№] · auto [on|off] · use № · add</i>"

        if is_min:
            lines = [
                f"{self._ui_icon('ufo', '◈')} <b>Antigravity</b> · <code>{mode_short.lower()}</code> · auto <code>{auto_short.lower()}</code> · {len(accounts)}",
            ]
            if not accounts:
                lines.append("<i>Пул пуст - выполните вход в</i> <code>agy</code> <i>или</i> <code>.gsubs agy add</code>.")
            else:
                lines.append("")
                for idx, acc in enumerate(accounts, 1):
                    marker = "› " if acc.email == active_email else "  "
                    tier_badge = (
                        f"{self._ui_icon('ultra', '★')} ULTRA"
                        if acc.tier == "ultra"
                        else ("PRO" if acc.tier == "pro" else ("STD" if acc.tier == "standard" else "?"))
                    )
                    active_g_cds = {gk: ts for gk, ts in (getattr(acc, "group_cooldowns", None) or {}).items() if float(ts or 0.0) > now}
                    if not acc.enabled:
                        st_str = "off"
                    elif acc.cooldown_until > now:
                        st_str = f"кд {max(1, int((acc.cooldown_until - now) // 60))}м"
                    elif active_g_cds:
                        cd_parts = [f"{gk}:{max(1, int((float(ts) - now) // 60))}м" for gk, ts in sorted(active_g_cds.items())]
                        st_str = f"кд {','.join(cd_parts)}"
                    else:
                        st_str = "ok"
                    masked = nexus_agy_pool.mask_email(acc.email)
                    lines.append(f"{marker}<b>#{idx}</b> <code>{utils.escape_html(masked)}</code> · {tier_badge} · {st_str}")
                    lines.extend(self._format_glimits_usage_minimal(acc.usage_cache))
            if notice:
                lines.append(f"\n· {notice}")
            lines.append(f"\n{hint_html}")
            body = "\n".join(lines)
        elif self._is_ascii_layout():
            meta_sec = [
                f"{self._ui_icon('ufo', '◈')} <b>CLI:</b> <code>Antigravity</code> · <b>Режим:</b> <code>{mode_short}</code> · <b>Авто:</b> <code>{auto_short}</code> · <b>Аккаунтов:</b> <code>{len(accounts)}</code>",
            ]
            sections = [meta_sec]
            if not accounts:
                sections.append([
                    "<i>Пул пуст. Выполните вход через</i> <code>agy</code> <i>на сервере "
                    "или импортируйте токен через</i> <code>.gsubs agy add</code>."
                ])
            else:
                for idx, acc in enumerate(accounts, 1):
                    marker = f"{self._ui_icon('pin', '▸')} " if acc.email == active_email else ""
                    tier_badge = (
                        f"{self._ui_icon('ultra', '★')} ULTRA"
                        if acc.tier == "ultra"
                        else (
                            f"{self._ui_icon('diamond', '◆')} PRO"
                            if acc.tier == "pro"
                            else (f"{self._ui_icon('gray_dot', '○')} STD" if acc.tier == "standard" else "❓ ?")
                        )
                    )
                    active_g_cds = {gk: ts for gk, ts in (getattr(acc, "group_cooldowns", None) or {}).items() if float(ts or 0.0) > now}
                    if not acc.enabled:
                        st_str = "⏸ выкл"
                    elif acc.cooldown_until > now:
                        st_str = f"{self._ui_icon('wait', '~')} кд {max(1, int((acc.cooldown_until - now) // 60))}м"
                    elif active_g_cds:
                        cd_parts = []
                        for gk, ts in sorted(active_g_cds.items()):
                            rem_m = max(1, int((float(ts) - now) // 60))
                            cd_parts.append(f"{gk}:{f'{rem_m // 60}ч' if rem_m >= 90 else f'{rem_m}м'}")
                        st_str = f"{self._ui_icon('ok', '✓')} готов (кд {', '.join(cd_parts)})"
                    else:
                        st_str = f"{self._ui_icon('ok', '✓')} готов"
                    masked = nexus_agy_pool.mask_email(acc.email)
                    mid_short = (getattr(acc, "machine_id", "") or "")[:8]
                    mid_tag = f" · id:<code>{mid_short}</code>" if mid_short else ""
                    acc_lines = [f"{marker}<b>#{idx}</b> <code>{utils.escape_html(masked)}</code>{mid_tag} · {tier_badge} · {st_str}"]
                    acc_lines.extend(self._format_glimits_usage_ascii(acc.usage_cache))
                    sections.append(acc_lines)
            body = self._ui_ascii_panel("A N T I G R A V I T Y  •  S U B S", sections, footer="ANTIGRAVITY")
            if notice:
                body += f"\n\n{self._ui_icon('info', '[i]')} {notice}"
            body += f"\n\n{hint_html}"
        else:
            lines = [
                f"{self._ui_icon('ufo', '🛸')} <b>Подписки · Antigravity</b>",
                f"• <b>Режим:</b> <code>{mode_short}</code> · <b>Авто-лимит:</b> <code>{auto_short}</code> · <b>Аккаунтов:</b> <code>{len(accounts)}</code>",
            ]
            if not accounts:
                lines.append(
                    "\n<i>Пул пуст. Выполните вход через</i> <code>agy</code> <i>на сервере "
                    "или импортируйте токен через</i> <code>.gsubs agy add</code>."
                )
            else:
                lines.append("")
                for idx, acc in enumerate(accounts, 1):
                    marker = f"{self._ui_icon('pin', '👉')} " if acc.email == active_email else ""
                    tier_badge = (
                        f"{self._ui_icon('ultra', '💎')} ULTRA"
                        if acc.tier == "ultra"
                        else (
                            f"{self._ui_icon('diamond', '💎')} PRO"
                            if acc.tier == "pro"
                            else (f"{self._ui_icon('gray_dot', '⚪')} STD" if acc.tier == "standard" else "❓ ?")
                        )
                    )
                    active_g_cds = {gk: ts for gk, ts in (getattr(acc, "group_cooldowns", None) or {}).items() if float(ts or 0.0) > now}
                    if not acc.enabled:
                        st_str = "⏸ выкл"
                    elif acc.cooldown_until > now:
                        st_str = f"{self._ui_icon('wait', '⏳')} кд {max(1, int((acc.cooldown_until - now) // 60))}м"
                    elif active_g_cds:
                        cd_parts = []
                        for gk, ts in sorted(active_g_cds.items()):
                            rem_m = max(1, int((float(ts) - now) // 60))
                            cd_parts.append(f"{gk}:{f'{rem_m // 60}ч' if rem_m >= 90 else f'{rem_m}м'}")
                        st_str = f"{self._ui_icon('ok', '✅')} готов (кд {', '.join(cd_parts)})"
                    else:
                        st_str = f"{self._ui_icon('ok', '✅')} готов"
                    masked = nexus_agy_pool.mask_email(acc.email)
                    mid_short = (getattr(acc, "machine_id", "") or "")[:8]
                    mid_tag = f" · id:<code>{mid_short}</code>" if mid_short else ""
                    usage_line = pool.format_usage_summary(acc.usage_cache)
                    lines.append(
                        f"{marker}<b>#{idx}</b> <code>{utils.escape_html(masked)}</code>{mid_tag} · {tier_badge} · {st_str}\n"
                        f"   └ {usage_line}"
                    )
            if notice:
                lines.append(f"\n{self._ui_icon('info', 'ℹ️')} {notice}")
            lines.append(f"\n{hint_html}")
            body = "\n".join(lines)

        btns = [
            tab_row,
            [
                {"text": ("↻ Проверить" if is_min else "🔄 Проверить активный"), "data": "gemini:gsubs_check:agy:0"},
                {"text": ("↓ С сервера" if is_min else "📥 С сервера"), "data": "gemini:gsubs_sync:agy"},
            ],
            [
                {"text": "🔒 Только выбранный", "data": "gemini:gsubs_mode:agy"},
                {"text": (f"Авто: {auto_short}" if is_min else f"⏱ Авто-лимит: {auto_short}"), "data": "gemini:gsubs_auto:agy"},
            ],
        ]
        if tier_mode:
            btns.extend(self._gsubs_tier_buttons(accounts))
        else:
            btns.extend(self._gsubs_account_buttons("agy", [a.email for a in accounts], active_email, del_mode))
            if accounts and not del_mode:
                btns.append([{"text": "🏷 Тариф вручную…", "data": "gemini:gsubs_tiermode:agy"}])
        btns.append(close_btn)
        text = self._apply_ui_theme_text(body)
        if self._rich_enabled():
            entries = []
            for idx, acc in enumerate(accounts, 1):
                active_g_cds = {gk: ts for gk, ts in (getattr(acc, "group_cooldowns", None) or {}).items() if float(ts or 0.0) > now}
                if not acc.enabled:
                    st = "выкл"
                elif acc.cooldown_until > now:
                    st = f"кд {max(1, int((acc.cooldown_until - now) // 60))}м"
                elif active_g_cds:
                    st = "готов (кд " + ", ".join(
                        f"{gk} {self._rich_minutes(float(ts) - now)}" for gk, ts in sorted(active_g_cds.items())) + ")"
                else:
                    st = "готов"
                quotas = []
                cache = acc.usage_cache if isinstance(acc.usage_cache, dict) else {}
                for g in cache.get("groups") or []:
                    low = str(g.get("name") or "").lower()
                    name = "Argon" if "argon" in low else ("Gemini" if "gemini" in low else (
                        "Claude/GPT" if ("claude" in low or "gpt" in low) else str(g.get("name") or "")[:16]))
                    vals = []
                    for b in g.get("buckets") or []:
                        w = str(b.get("window") or "")
                        w = "5h" if w == "5h" else ("7d" if w == "weekly" else w)
                        pct, when = nexus_agy_pool.usage_bucket_view(b)
                        r_ts = float(nexus_agy_pool._bucket_reset_ts({"resets_at": b.get("reset_time")}) or 0.0)
                        vals.append((w, round(pct), when, r_ts))
                    if vals:
                        quotas.append((name, vals, ""))
                entries.append({
                    "idx": idx, "label": nexus_agy_pool.mask_email(acc.email),
                    "tier": {"ultra": "ULTRA", "pro": "PRO", "standard": "STD"}.get(acc.tier, "?"),
                    "status": st, "active": acc.email == active_email, "quotas": quotas,
                    "age": self._rich_age(cache.get("ts")), "age_ts": cache.get("ts"), "note": "",
                })
            meta = f"Только выбранный · авто-лимит <b>{auto_short}</b> · аккаунтов <b>{len(accounts)}</b>"
            empty = "Пул пуст. Войдите через <code>agy</code> на сервере или <code>.gsubs agy add</code>."
            text = self._rich_panel_text(text, self._gsubs_rich_sections(
                self._ui_icon("ufo", "🛸"), "Antigravity", meta, entries, notice, hint_html, btns, empty))
        return text, self._theme_buttons(btns)

    @staticmethod
    def _rich_minutes(seconds: float) -> str:
        m = max(1, int(seconds // 60))
        return f"{m // 60}ч" if m >= 90 else f"{m}м"

    @staticmethod
    def _rich_age(ts) -> str:
        try:
            ts = float(ts or 0)
        except (TypeError, ValueError):
            return ""
        if ts <= 0:
            return ""
        mins = int(max(0, time.time() - ts) // 60)
        if mins < 1:
            return "только что"
        if mins < 60:
            return f"{mins}м назад"
        if mins < 48 * 60:
            return f"{mins // 60}ч назад"
        return f"{mins // 1440}д назад"

    def _gsubs_rich_sections(self, icon, title, meta, entries, notice, hint_html, btns, empty_text):
        esc = utils.escape_html

        def short_quotas(quotas):
            parts = []
            for name, vals, tail in quotas:
                if len(vals) == 1 and not vals[0][0]:
                    when = tail.split(" · ")[0]
                    parts.append(f"{name} {vals[0][1]}%" + (f" {when}" if when else ""))
                elif vals:
                    low = min(vals, key=lambda v: v[1])
                    when = low[2] if len(low) > 2 else ""
                    parts.append(f"{name.split('/')[0]} {low[1]}%" + (f" {when}" if when else ""))
            return " · ".join(parts)

        out = [f"<h3>{icon} Подписки · {esc(title)}</h3>", [btns[0]] if btns else [], f"<p>{meta}</p>"]
        active = [e for e in entries if e["active"]]
        others = [e for e in entries if not e["active"]]
        if not entries:
            out.append(f"<p><i>{empty_text}</i></p>")
        for e in active:
            out.append(f"<h4>Активный · #{e['idx']}</h4>")
            out.append(f"<p><code>{esc(e['label'])}</code> · <b>{esc(e['tier'])}</b> · {esc(e['status'])}</p>")
            if e["quotas"]:
                rows = []
                now_ts = time.time()
                for name, vals, tail in e["quotas"]:
                    for w, pct, *own in vals:
                        label = f"{name} {w}".strip()
                        when = own[0] if own else tail
                        r_ts = own[1] if len(own) > 1 and isinstance(own[1], (int, float)) else 0.0
                        when_html = esc(when) if when else ""
                        if when and r_ts > now_ts and "сброшен" not in when:
                            when_html = f'<tg-time unix="{int(r_ts)}" format="r">{esc(when)}</tg-time>'
                        rows.append(
                            f"<tr><td>{esc(label)}</td><td>{self._ascii_bar(pct, width=10)} <b>{pct}%</b>"
                            + (f" {when_html}" if when_html else "") + "</td></tr>"
                        )
                out.append(f'<table bordered striped compact>{"".join(rows)}</table>')
            age_label = ""
            if e["age"]:
                raw_age_ts = e.get("age_ts")
                if isinstance(raw_age_ts, (int, float)) and raw_age_ts > 0:
                    age_label = f'<tg-time unix="{int(raw_age_ts)}" format="r">{esc(e["age"])}</tg-time>'
                else:
                    age_label = esc(e["age"])
            foot = [f"обновлено {age_label}"] if age_label else []
            if e["note"]:
                foot.append(esc(e["note"]))
            if foot:
                out.append(f"<p><i>{' · '.join(foot)}</i></p>")
        if others:
            lines = []
            for e in others[:40]:
                q = short_quotas(e["quotas"])
                lines.append(
                    f"<b>#{e['idx']}</b> <code>{esc(e['label'])}</code> · {esc(e['tier'])} · {esc(e['status'])}"
                    + (f" · {esc(q)}" if q else "")
                )
            if len(others) > 40:
                lines.append(f"<i>… и ещё {len(others) - 40}</i>")
            summary = "Аккаунты" if not active else "Остальные аккаунты"
            out.append(f"<details><summary>{summary} · {len(others)}</summary>\n\n<p>{'<br>'.join(lines)}</p>\n\n</details>")
        if notice:
            out.append(f"<blockquote>{notice}</blockquote>")
        out.append([list(r) for r in btns[1:]])
        out.append(f"<details><summary>Команды</summary>\n\n<p>{hint_html}</p>\n\n</details>")
        return out

    def _gsubs_tier_buttons(self, accounts: list) -> list:
        rows, row = [], []
        for idx, acc in enumerate(accounts[:12], 1):
            manual = str(getattr(acc, "tier_manual", "") or "")
            label = self._TIER_SHORT.get(acc.tier, acc.tier.upper())
            if manual:
                text = f"#{idx}: {label} ✎"
            elif getattr(acc, "plan_label", ""):
                text = f"#{idx}: {label} (agy)"
            else:
                text = f"#{idx}: {label} (авто)"
            row.append({"text": text, "data": f"gemini:gsubs_tierset:agy:{idx}:{self._gsubs_acc_hash(acc.email)}"})
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        rows.append([{"text": "← Готово", "data": "gemini:gsubs_tab:agy"}])
        return rows

    def _gsubs_config_keys(self, tab: str) -> list:
        prov = {"codex": "openai", "claude": "anthropic"}.get(tab)
        if not prov:
            return []
        with contextlib.suppress(Exception):
            keys = self._get_provider_keys(prov)
            if tab == "codex":
                return [k for k in keys if k.startswith("sk-") and not k.startswith("sk-ant-")]
            return [k for k in keys if k.startswith("sk-ant-")]
        return []

    async def _gsubs_run_key_check(self, entity, tab: str) -> str:
        pool = getattr(self, "cli_subs_pool", None)
        if not pool:
            return "cli_subs_pool не загружен"
        try:
            await self._gsubs_region_guard(tab)
        except self.NetRouteError as exc:
            return utils.escape_html(str(exc))

        async def _progress(done, total):
            if hasattr(entity, "edit"):
                with contextlib.suppress(Exception):
                    await self._ui_edit(entity, f"⏳ <b>Проверяю API-ключи {tab}:</b> {done}/{total}…", reply_markup=None)

        stats = await pool.check_api_keys(
            tab,
            proxy=await self._net_proxy_async("accounts"),
            concurrency=8,
            on_progress=_progress,
        )
        return (
            f"Проверено {stats.get('total', 0)}: ✅ рабочих {stats.get('ok', 0)}, ⛔ недействительных {stats.get('invalid', 0)}, "
            f"💸 без баланса {stats.get('no_balance', 0)}, ❔ не удалось проверить {stats.get('unknown', 0)}."
        )

    def _gsubs_view(self, tab: str = "", notice: str = "", del_mode: bool = False, tier_mode: bool = False) -> tuple:
        tab = self._normalize_gsubs_tab(tab) or self._gsubs_default_tab()
        tab_row = self._gsubs_tab_row(tab)
        if del_mode and not notice:
            notice = "Режим удаления: нажмите 🗑 #N - потребуется подтверждение."
        if tier_mode and not notice:
            notice = (
                "Тариф вручную: нажимайте #N - авто → STD → PRO → ULTRA. "
                "✎ = выставлен вами; (agy) = тариф, который сообщил сам agy (обновляется при «Проверить»); "
                "(авто) = угадан по доступным моделям."
            )
        if tab == "agy":
            return self._gsubs_agy_view(tab_row, notice=notice, del_mode=del_mode, tier_mode=tier_mode)

        pool = getattr(self, "cli_subs_pool", None)
        if not pool:
            return self._apply_ui_theme_text("❌ Движок пула подписок <code>cli_subs_pool</code> не загружен.", promote_leading=True), self._theme_buttons([tab_row])
        accounts = pool.list_accounts(tab, sync_first=True)
        mode = pool.get_rotation_mode(tab)
        active_id = pool.get_active_id(tab)
        server_hint = pool.get_server_hint(tab)
        now = time.time()
        is_min = self._is_minimal_layout()
        is_ascii = self._is_ascii_layout() and not is_min
        title_txt = "Claude Code" if tab == "claude" else "Codex CLI"
        cli_prov = "claude_code" if tab == "claude" else "codex"
        keys_in_use = self._cli_pool_auth_kind(cli_prov) != "oauth"
        mode_short = f"{'FAILOVER' if mode == 'failover' else 'RR'} (ключи)" if keys_in_use else "ТОЛЬКО ВЫБРАННЫЙ"
        auto_short = ("ON" if pool.get_claude_renewal() else "OFF") if tab == "claude" and not keys_in_use else ""
        auto_hint = " · auto [on|off]" if auto_short else ""

        key_stats = (pool.key_stats(tab) if hasattr(pool, "key_stats") else {}) if keys_in_use else {}
        cfg_keys = self._gsubs_config_keys(tab) if keys_in_use else []
        pooled_ids = {a.id for a in accounts}
        cfg_new = 0
        if cfg_keys:
            cfg_new = sum(
                1 for k in cfg_keys
                if f"key_{hashlib.sha1(k.encode()).hexdigest()[:10]}" not in pooled_ids
            )

        meta_extra = []
        if key_stats.get("total", 0) > 0:
            if is_min or is_ascii:
                meta_extra.append(
                    f"{self._ui_icon('keys', '#')} <b>API-ключи:</b> <code>{key_stats['total']}</code>"
                    f" (ok <code>{key_stats['ok']}</code> · bad <code>{key_stats['invalid']}</code>"
                    f" · $0 <code>{key_stats['no_balance']}</code> · ? <code>{key_stats['unknown']}</code>)"
                )
            else:
                meta_extra.append(
                    f"{self._ui_icon('keys', '🔑')} <b>API-ключи:</b> <code>{key_stats['total']}</code>"
                    f" · {self._ui_icon('ok', '✅')} {key_stats['ok']} · {self._ui_icon('err', '⛔')} {key_stats['invalid']}"
                    f" · {self._ui_icon('wallet', '💸')} {key_stats['no_balance']} · {self._ui_icon('question', '❔')} {key_stats['unknown']}"
                )
        if cfg_new:
            meta_extra.append(f"<i>В конфиге ещё {cfg_new} ключ(ей) не в пуле - нажмите «Из конфига».</i>")

        if is_min:
            lines = [
                f"{self._ui_icon('cli', '#')} <b>{title_txt} Subs</b> · <code>{mode_short.lower()}</code>"
                + (f" · token <code>{auto_short.lower()}</code>" if auto_short else "") + f" · {len(accounts)}",
                *meta_extra,
            ]
        elif is_ascii:
            meta = [
                f"{self._ui_icon('cli', '>')} <b>CLI:</b> <code>{title_txt}</code> · <b>Режим:</b> <code>{mode_short}</code>"
                + (f" · <b>Авто-токен:</b> <code>{auto_short}</code>" if auto_short else "")
                + f" · <b>Аккаунтов:</b> <code>{len(accounts)}</code>",
                *meta_extra,
            ]
            sections = [meta]
        else:
            lines = [
                f"{self._ui_icon('cli', '🖥')} <b>Подписки · {title_txt}</b>",
                f"• <b>Режим:</b> <code>{mode_short}</code>"
                + (f" · <b>Авто-токен:</b> <code>{auto_short}</code>" if auto_short else "")
                + f" · <b>Аккаунтов:</b> <code>{len(accounts)}</code>",
                *meta_extra,
            ]

        acc_entries = []
        hidden = 0
        if not accounts:
            if server_hint:
                acc_entries.append((False, f"<i>{utils.escape_html(server_hint)}</i>"))
            else:
                acc_entries.append((
                    False,
                    f"<i>Пул {title_txt} пуст. Добавьте токен/ключ через</i> <code>.gsubs {tab} add</code>"
                    + (
                        " <i>или войдите по коду кнопкой ниже.</i>"
                        if tab == "codex"
                        else f" <i>или выполните</i> <code>{tab} auth login</code> <i>на сервере.</i>"
                    )
                ))
        else:
            max_shown = 8
            def _rank(item):
                i, a = item
                dead = (not a.logged_in) or getattr(a, "key_status", "") in {"invalid", "no_balance"}
                return (a.id != active_id, a.auth_kind == "apikey", dead, i)
            shown = sorted(enumerate(accounts, 1), key=_rank)[:max_shown]
            hidden = len(accounts) - len(shown)
            for idx, acc in shown:
                is_active = acc.id == active_id
                marker = ("› " if is_min else f"{self._ui_icon('pin', '▸')} ") if is_active else ("  " if is_min else "")
                tier_str = acc.tier.upper()
                if not acc.enabled:
                    st = "off" if is_min else f"{self._ui_icon('pause', '||')} выкл"
                elif not acc.logged_in:
                    if acc.auth_kind == "apikey":
                        st = "key✗" if is_min else f"{self._ui_icon('warn', '!')} ключ недействителен"
                    else:
                        st = "auth?" if is_min else f"{self._ui_icon('warn', '!')} нужен вход"
                elif acc.cooldown_until > now:
                    rem_m = max(1, int((acc.cooldown_until - now) // 60))
                    st = f"кд {rem_m}м" if is_min else f"{self._ui_icon('wait', '~')} кд {rem_m}м"
                elif acc.auth_kind == "apikey" and getattr(acc, "key_status", "") == "no_balance":
                    st = "$0" if is_min else f"{self._ui_icon('wallet', '$')} нет баланса"
                elif acc.auth_kind == "apikey" and getattr(acc, "key_status", "") == "invalid":
                    st = "key✗" if is_min else f"{self._ui_icon('warn', '!')} ключ недействителен"
                elif acc.auth_kind == "apikey" and getattr(acc, "key_status", "") != "ok":
                    st = "?" if is_min else f"{self._ui_icon('question', '?')} не проверен"
                elif acc.auth_kind == "apikey":
                    st = "ok" if is_min else f"{self._ui_icon('ok', '✓')} рабочий"
                else:
                    st = "ok" if is_min else f"{self._ui_icon('ok', '✓')} готов"
                usage_lines = self._format_cli_sub_usage_lines(pool, acc, minimal=is_min, ascii_mode=is_ascii)
                if is_min:
                    head = f"{marker}<b>#{idx}</b> <code>{utils.escape_html(acc.label)}</code> · {tier_str} · {st}"
                else:
                    head = f"{marker}<b>#{idx}</b> <code>{utils.escape_html(acc.label)}</code> · <b>{utils.escape_html(tier_str)}</b> · {st}"
                acc_entries.append((bool(usage_lines), "\n".join([head, *usage_lines])))

        if is_ascii:
            compact_group = []
            for is_multi, blk in acc_entries:
                if is_multi:
                    if compact_group:
                        sections.append(compact_group)
                        compact_group = []
                    sections.append([blk])
                else:
                    compact_group.append(blk)
            if compact_group:
                sections.append(compact_group)
            if hidden > 0 and sections:
                sections[-1].append(f"<i>… и ещё {hidden} (см. счётчики ключей выше)</i>")
            panel_title = "C L A U D E  •  S U B S" if tab == "claude" else "C O D E X  •  S U B S"
            panel_footer = "C L A U D E   C O D E" if tab == "claude" else "C O D E X   C L I"
            body = self._ui_ascii_panel(panel_title, sections, footer=panel_footer)
            if notice:
                body += f"\n\n{self._ui_icon('info', '[i]')} {notice}"
            body += f"\n\n<i>{self._hint('gsubs')} {tab} sync · check [№]{auto_hint} · use № · add" + (" · login" if tab == "codex" else "") + "</i>"
        else:
            if acc_entries:
                lines.append("")
                lines.extend(blk for _, blk in acc_entries)
            if hidden > 0:
                lines.append(f"<i>… и ещё {hidden} (полный список не помещается; см. счётчики ключей выше)</i>")
            if notice:
                lines.append(f"\n{'·' if is_min else self._ui_icon('info', 'ℹ️')} {notice}")
            lines.append(
                f"\n<i>{self._hint('gsubs')} {tab} sync · check [№]{auto_hint} · use № · add" + (" · login" if tab == "codex" else "") + "</i>"
            )
            body = "\n".join(lines)

        btns = [
            tab_row,
            [
                {"text": ("↻ Проверить" if is_min else "🔄 Проверить активный"), "data": f"gemini:gsubs_check:{tab}:0"},
                {"text": ("↓ С сервера" if is_min else "📥 С сервера"), "data": f"gemini:gsubs_sync:{tab}"},
            ],
        ]
        ctrl_row = [{"text": f"⇄ {mode_short}", "data": f"gemini:gsubs_mode:{tab}"}] if keys_in_use else []
        if auto_short:
            ctrl_row.append({"text": (f"Токен: {auto_short}" if is_min else f"⏱ Авто-токен: {auto_short}"), "data": f"gemini:gsubs_auto:{tab}"})
        if tab == "codex":
            ctrl_row.append({"text": ("Войти по коду" if is_min else "🔑 Войти по коду"), "data": "gemini:gsubs_login:codex"})
        if ctrl_row:
            btns.append(ctrl_row)
        key_row = []
        if cfg_new:
            key_row.append({"text": f"📥 Из конфига ({cfg_new})", "data": f"gemini:gsubs_import:{tab}"})
        if key_stats.get("total", 0) > 0:
            key_row.append({"text": f"🔑 Проверить ключи ({key_stats['total']})", "data": f"gemini:gsubs_keycheck:{tab}"})
        if key_row:
            btns.append(key_row)
        dead_n = key_stats.get("invalid", 0) + key_stats.get("no_balance", 0)
        if dead_n:
            btns.append([{"text": f"🗑 Удалить мёртвые ({dead_n})", "data": f"gemini:gsubs_purge:{tab}"}])
        btns.extend(self._gsubs_account_buttons(tab, [a.id for a in accounts], active_id, del_mode))
        btns.append([{"text": ("× Закрыть" if is_min else "✖️ Закрыть"), "callback": self._gsubs_close_cb}])
        text = self._apply_ui_theme_text(body)
        if self._rich_enabled():
            entries = []
            for idx, acc in enumerate(accounts, 1):
                ks = getattr(acc, "key_status", "")
                if not acc.enabled:
                    st = "выкл"
                elif not acc.logged_in:
                    st = "ключ недействителен" if acc.auth_kind == "apikey" else "нужен вход"
                elif acc.cooldown_until > now:
                    st = f"кд {self._rich_minutes(acc.cooldown_until - now)}"
                elif acc.auth_kind == "apikey":
                    st = {"no_balance": "нет баланса", "invalid": "ключ недействителен", "ok": "рабочий"}.get(ks, "не проверен")
                else:
                    st = "готов"
                rows, age = (pool.usage_rows(acc) if hasattr(pool, "usage_rows") and acc.logged_in else ([], ""))
                quotas = []
                for r in rows[:4]:
                    tail = "↻ сброшен" if r.get("reset") else (f"↻ {r['eta']}" if r.get("eta") else "")
                    if r.get("limited"):
                        tail = (tail + " · лимит").strip(" ·")
                    quotas.append((str(r["window"]), [("", round(float(r["remaining"])), tail, float(r.get("reset_ts") or 0.0))], tail))
                note = ""
                last_err = str(getattr(acc, "last_error", "") or "").strip()
                if last_err and (not acc.logged_in or float(getattr(acc, "cooldown_until", 0) or 0) > now):
                    note = _scrub_secrets(" ".join(last_err.split()))[:110]
                entries.append({
                    "idx": idx, "label": acc.label, "tier": acc.tier.upper(), "status": st,
                    "active": acc.id == active_id, "quotas": quotas, "age": age or "", "note": note,
                })
            meta_bits = [utils.escape_html(mode_short.lower().capitalize()), f"аккаунтов <b>{len(accounts)}</b>"]
            if auto_short:
                meta_bits.insert(1, f"авто-токен <b>{auto_short}</b>")
            if key_stats.get("total", 0) > 0:
                meta_bits.append(
                    f"ключей <b>{key_stats['total']}</b> (ok {key_stats['ok']} · bad {key_stats['invalid']}"
                    f" · $0 {key_stats['no_balance']} · ? {key_stats['unknown']})")
            meta = " · ".join(meta_bits)
            if cfg_new:
                meta += f"<br><i>В конфиге ещё {cfg_new} ключ(ей) не в пуле - «Из конфига».</i>"
            hint = f"<i>{self._hint('gsubs')} {tab} sync · check [№]{auto_hint} · use № · add" + (" · login" if tab == "codex" else "") + "</i>"
            empty = utils.escape_html(server_hint) if server_hint and not accounts else (
                f"Пул пуст. Добавьте токен/ключ: <code>.gsubs {tab} add</code>.")
            text = self._rich_panel_text(text, self._gsubs_rich_sections(
                self._ui_icon("cli", "🖥"), title_txt, meta, entries, notice, hint, btns, empty))
        return text, self._theme_buttons(btns)

    async def _gsubs_codex_device_login_task(self, target_entity, pool, staging_dir: str, proc):
        try:
            acc = await pool.finalize_codex_device_login(staging_dir, proc, timeout=300.0)
            text, btns = self._gsubs_view(
                tab="codex",
                notice=f"Подписка <code>{utils.escape_html(acc.label)}</code> ({acc.tier.upper()}) успешно добавлена!",
            )
            if hasattr(target_entity, "edit"):
                with contextlib.suppress(Exception):
                    await self._panel_edit(target_entity, text, btns)
        except Exception as e:
            with contextlib.suppress(Exception):
                text, btns = self._gsubs_view(
                    tab="codex",
                    notice=f"Вход не завершён: <code>{utils.escape_html(_scrub_secrets(str(e))[:160])}</code>",
                )
                if hasattr(target_entity, "edit"):
                    await self._panel_edit(target_entity, text, btns)

    def _gsubs_resolve_for_delete(self, tab: str, idx_s: str, h: str):
        try:
            idx = int(idx_s)
        except (TypeError, ValueError):
            return None, None
        if tab == "agy":
            pool = getattr(self, "agy_pool", None)
            accs = pool.list_accounts(sync_first=False) if pool else []
            if 1 <= idx <= len(accs) and self._gsubs_acc_hash(accs[idx - 1].email) == h:
                return accs[idx - 1].email, nexus_agy_pool.mask_email(accs[idx - 1].email)
            return None, None
        pool = getattr(self, "cli_subs_pool", None)
        accs = pool.list_accounts(tab, sync_first=False) if pool else []
        if 1 <= idx <= len(accs) and self._gsubs_acc_hash(accs[idx - 1].id) == h:
            return accs[idx - 1].id, accs[idx - 1].label
        return None, None

    async def _gsubs_delete_flow(self, call: InlineCall, action: str, tab: str, parts: list):
        if action == "gsubs_delmode":
            text, btns = self._gsubs_view(tab=tab, del_mode=True)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return
        idx_s = parts[3] if len(parts) > 3 else ""
        h = parts[4] if len(parts) > 4 else ""
        acc_id, label = self._gsubs_resolve_for_delete(tab, idx_s, h)
        if not acc_id:
            text, btns = self._gsubs_view(tab=tab, del_mode=True, notice="Список изменился - выберите аккаунт заново.")
            await self._panel_edit(call, text, btns)
            return
        if action == "gsubs_delask":
            await self._ui_edit(call, 
                f"🗑 <b>Удалить аккаунт #{utils.escape_html(idx_s)}</b> <code>{utils.escape_html(label)}</code> из пула?\n\n"
                "<i>Токен/ключ будет удалён из пула. Если это текущий вход на сервере, автоматическая синхронизация "
                f"больше не будет его добавлять (вернуть: «📥 С сервера» или {self._hint('gsubs add')}).</i>",
                reply_markup=[
                    [
                        {"text": "✅ Да, удалить", "data": f"gemini:gsubs_del:{tab}:{idx_s}:{h}"},
                        {"text": "Отмена", "data": f"gemini:gsubs_delmode:{tab}"},
                    ]
                ],
            )
            return
        if tab == "agy":
            removed = self.agy_pool.remove_account(acc_id) if getattr(self, "agy_pool", None) else None
            removed_label = nexus_agy_pool.mask_email(removed) if removed else ""
        else:
            removed_label = self.cli_subs_pool.remove_account(tab, acc_id) if getattr(self, "cli_subs_pool", None) else None
        notice = f"Удалён: <code>{utils.escape_html(removed_label)}</code>." if removed_label else "Аккаунт не найден."
        text, btns = self._gsubs_view(tab=tab, notice=notice)
        await self._panel_edit(call, text, btns)
        with contextlib.suppress(Exception):
            await call.answer("🗑 Удалён" if removed_label else "Не найден")

    async def _gsubs_callback_dispatch(self, call: InlineCall, action: str, parts: list):
        if action == "gsubs_close":
            await self._gsubs_close_cb(call)
            return

        tab = self._normalize_gsubs_tab(parts[2] if len(parts) > 2 else "") or self._gsubs_default_tab()

        if action in {"gsubs_delmode", "gsubs_delask", "gsubs_del"}:
            return await self._gsubs_delete_flow(call, action, tab, parts)

        if action in {"gsubs_tiermode", "gsubs_tierset"} and tab == "agy":
            notice = ""
            if action == "gsubs_tierset":
                agy_pool = getattr(self, "agy_pool", None)
                email, _lbl = self._gsubs_resolve_for_delete("agy", parts[3] if len(parts) > 3 else "", parts[4] if len(parts) > 4 else "")
                acc = next((a for a in agy_pool.list_accounts(sync_first=False) if a.email == email), None) if (agy_pool and email) else None
                if acc is None:
                    notice = "Список изменился - выберите аккаунт заново."
                else:
                    cur = str(getattr(acc, "tier_manual", "") or "") or "auto"
                    nxt = self._TIER_CYCLE[(self._TIER_CYCLE.index(cur) + 1) % len(self._TIER_CYCLE)] if cur in self._TIER_CYCLE else "auto"
                    acc = agy_pool.set_tier_override(acc.email, None if nxt == "auto" else nxt)
                    shown = self._TIER_SHORT.get(acc.tier, acc.tier.upper()) if acc else "?"
                    notice = (
                        f"{utils.escape_html(nexus_agy_pool.mask_email(email))}: "
                        + (f"авто-определение → <b>{shown}</b>" if nxt == "auto" else f"тариф выставлен вручную: <b>{shown}</b>")
                    )
            text, btns = self._gsubs_view(tab="agy", notice=notice, tier_mode=True)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return

        if action == "gsubs_tab":
            auto_target = self._gsubs_agy_auto_refresh_target() if tab == "agy" else ""
            notice = "⏳ Авто-лимит: обновляю данные активного аккаунта..." if auto_target else ""
            text, btns = self._gsubs_view(tab=tab, notice=notice)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            if auto_target and getattr(self, "agy_pool", None):
                _spawn(self._gsubs_agy_auto_refresh_task(call, self.agy_pool, auto_target))
            return

        if tab == "agy":
            agy_pool = getattr(self, "agy_pool", None)
            if not agy_pool:
                return await call.answer("❌ nexus_agy_pool не загружен", show_alert=True)

            if action == "gsubs_sync":
                email, changed = agy_pool.sync_server_active_account(force=True)
                notice = (
                    f"Синхронизирован аккаунт <code>{utils.escape_html(nexus_agy_pool.mask_email(email))}</code>."
                    if email else "Файл активного OAuth на сервере не найден."
                )
                text, btns = self._gsubs_view(tab="agy", notice=notice)
                await self._panel_edit(call, text, btns)
                with contextlib.suppress(Exception):
                    await call.answer("✅ Синхронизировано" if changed else "Без изменений")
                return

            if action == "gsubs_mode":
                with contextlib.suppress(Exception):
                    await call.answer("Подписки не переключаются автоматически (риск бана). Сменить аккаунт: кнопки #N.", show_alert=True)
                return

            if action == "gsubs_auto":
                new_val = agy_pool.set_auto_refresh()
                state_txt = "ВКЛ (активный при открытии, TTL 5м)" if new_val else "ВЫКЛ (вручную)"
                text, btns = self._gsubs_view(tab="agy", notice=f"Авто-лимит: <code>{state_txt}</code>")
                await self._panel_edit(call, text, btns)
                with contextlib.suppress(Exception):
                    await call.answer(f"Авто-лимит: {'ON' if new_val else 'OFF'}")
                return

            if action == "gsubs_use":
                ref = parts[3] if len(parts) > 3 else "1"
                if len(parts) > 4:
                    ref, _lbl = self._gsubs_resolve_for_delete("agy", parts[3], parts[4])
                acc = agy_pool.set_active_account(ref) if ref else None
                notice = (
                    f"Основной аккаунт пула: <code>{utils.escape_html(nexus_agy_pool.mask_email(acc.email))}</code>"
                    if acc else "Список изменился - выберите аккаунт заново."
                )
                text, btns = self._gsubs_view(tab="agy", notice=notice)
                await self._panel_edit(call, text, btns)
                with contextlib.suppress(Exception):
                    await call.answer("✅ Выбран" if acc else "Не найден")
                return

            if action == "gsubs_check":
                ref = parts[3] if len(parts) > 3 and parts[3] != "0" else ""
                with contextlib.suppress(Exception):
                    await call.answer("⏳ Запрашиваю лимиты для одного активного аккаунта...")
                await self._ui_edit(call, "⏳ <b>Запрос квот Antigravity (1 выбранный аккаунт)...</b>", reply_markup=None)
                agy_bin = self.config.get("agy_path") or (gnx_paths.agy_bin_path() if gnx_paths else "agy")
                try:
                    acc, _ = await agy_pool.refresh_usage_for_account(
                        ref=ref,
                        agy_path=agy_bin,
                        extra_env=self._glimits_agy_env(),
                        timeout=25,
                    )
                    self._model_catalog_cache.pop("agy", None)
                    notice = f"Лимиты <code>{utils.escape_html(nexus_agy_pool.mask_email(acc.email))}</code> обновлены."
                except Exception as e:
                    notice = f"Ошибка проверки лимитов: <code>{utils.escape_html(_scrub_secrets(str(e))[:160])}</code>"
                text, btns = self._gsubs_view(tab="agy", notice=notice)
                await self._panel_edit(call, text, btns)
                return
            return

        pool = getattr(self, "cli_subs_pool", None)
        if not pool:
            return await call.answer("❌ cli_subs_pool не загружен", show_alert=True)

        if action == "gsubs_sync":
            acc_id, changed = pool.sync_server_claude(force=True) if tab == "claude" else pool.sync_server_codex(force=True)
            notice = (
                f"Синхронизирован профиль <code>{utils.escape_html(gnx_cli_subs_pool.mask_label(acc_id))}</code>."
                if acc_id else (utils.escape_html(str(pool.get_server_hint(tab) or '')) or "Активная авторизация на сервере не найдена.")
            )
            text, btns = self._gsubs_view(tab=tab, notice=notice)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("✅ Синхронизировано" if changed else "Обновлено")
            return

        if action == "gsubs_auto" and tab == "claude":
            new_val = pool.set_claude_renewal()
            state_txt = "ВКЛ (выбранный аккаунт, перед окончанием срока)" if new_val else "ВЫКЛ"
            text, btns = self._gsubs_view(tab=tab, notice=f"Авто-токен: <code>{state_txt}</code>")
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer(f"Авто-токен: {'ON' if new_val else 'OFF'}")
            return

        if action == "gsubs_mode":
            cur = pool.get_rotation_mode(tab)
            nxt = "round_robin" if cur == "failover" else "failover"
            pool.set_rotation_mode(tab, nxt)
            text, btns = self._gsubs_view(tab=tab, notice=f"Режим {tab}: <code>{nxt}</code>")
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer(f"Режим: {nxt}")
            return

        if action == "gsubs_use":
            ref = parts[3] if len(parts) > 3 else "1"
            if len(parts) > 4:
                ref, _lbl = self._gsubs_resolve_for_delete(tab, parts[3], parts[4])
            acc = pool.set_active_account(tab, ref) if ref else None
            notice = (
                f"Активен: <code>{utils.escape_html(acc.label)}</code>"
                if acc else "Список изменился - выберите аккаунт заново."
            )
            text, btns = self._gsubs_view(tab=tab, notice=notice)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("✅ Выбран" if acc else "Не найден")
            return

        if action == "gsubs_check":
            ref = parts[3] if len(parts) > 3 and parts[3] != "0" else ""
            with contextlib.suppress(Exception):
                await call.answer("Проверяю активный аккаунт...")
            await self._ui_edit(call, "<i>Проверяю статус и квоты 1 выбранного аккаунта...</i>", reply_markup=None)
            try:
                await self._gsubs_region_guard(tab)
                acc, detail = await pool.refresh_account(
                    tab,
                    ref=ref,
                    claude_bin=self._get_cli_binary("claude_code") or (gnx_paths.claude_bin_path() if gnx_paths else "claude"),
                    codex_bin=self._get_cli_binary("codex") or (gnx_paths.codex_bin_path() if gnx_paths else "codex"),
                    proxy=await self._net_proxy_async("accounts"),
                    timeout=18,
                )
                notice = f"<code>{utils.escape_html(acc.label)}</code>: {utils.escape_html(detail)}"
            except self.NetRouteError as e:
                notice = utils.escape_html(str(e))
            except Exception as e:
                notice = f"Ошибка проверки: <code>{utils.escape_html(_scrub_secrets(str(e))[:160])}</code>"
            text, btns = self._gsubs_view(tab=tab, notice=notice)
            await self._panel_edit(call, text, btns)
            return

        if action == "gsubs_import":
            added, dup = pool.import_api_keys(tab, self._gsubs_config_keys(tab))
            text, btns = self._gsubs_view(tab=tab, notice=f"Импортировано ключей: <code>{added}</code> (уже были: {dup}). Нажмите «Проверить ключи».")
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer(f"+{added}")
            return

        if action == "gsubs_keycheck":
            with contextlib.suppress(Exception):
                await call.answer("Проверяю ключи...")
            try:
                notice = await self._gsubs_run_key_check(call, tab)
            except Exception as e:
                notice = f"Ошибка проверки: <code>{utils.escape_html(_scrub_secrets(str(e))[:160])}</code>"
            text, btns = self._gsubs_view(tab=tab, notice=notice)
            await self._panel_edit(call, text, btns)
            return

        if action == "gsubs_purge":
            removed = pool.purge_dead_keys(tab)
            text, btns = self._gsubs_view(tab=tab, notice=f"Удалено мёртвых ключей: <code>{removed}</code>.")
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer(f"Удалено: {removed}")
            return

        if action == "gsubs_login":
            with contextlib.suppress(Exception):
                await call.answer("Запускаю device-auth Codex...")
            codex_bin = self._get_cli_binary("codex") or (gnx_paths.codex_bin_path() if gnx_paths else "codex")
            try:
                staging_dir, proc, url, code = await pool.start_codex_device_login(
                    codex_bin=codex_bin,
                    proxy=await self._net_proxy_async("accounts"),
                )
                msg_txt = (
                    "<b>Вход в ChatGPT / Codex по коду</b>\n\n"
                    f"1. Откройте ссылку: {utils.escape_html(url)}\n"
                    f"2. Введите код: <code>{utils.escape_html(code or 'см. консоль')}</code>\n\n"
                    "<i>Ожидаю подтверждение (до 5 мин)... Панель обновится сама.</i>"
                )
                await self._panel_edit(call, msg_txt, [[{"text": "← Назад", "data": "gemini:gsubs_tab:codex"}]])
                _spawn(self._gsubs_codex_device_login_task(call, pool, staging_dir, proc))
            except Exception as e:
                text, btns = self._gsubs_view(tab="codex", notice=f"Ошибка device-auth: <code>{utils.escape_html(str(e)[:150])}</code>")
                await self._panel_edit(call, text, btns)
            return
