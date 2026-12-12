"""Переключение подписки при лимите."""

import time
import hashlib
import contextlib
import nexus_agy_pool
from datetime import datetime
from heroku import utils
from gnx.providers import cli_subs_pool as gnx_cli_subs_pool


class ProvidersSubSwitchMixin:
    @staticmethod
    def _subsw_tag(ident: str) -> str:
        return hashlib.sha1(str(ident or "").encode()).hexdigest()[:6]

    def _sub_switch_candidates(self, provider: str):
        now = time.time()
        out = []
        if provider == "agy":
            pool = getattr(self, "agy_pool", None)
            if not pool:
                return False, []
            model = self._per_cli_model("agy")
            accounts = pool.list_accounts(sync_first=False)
            active = pool.get_active_email()
            active_acc = next((a for a in accounts if a.email == active), None)
            limited = active_acc is None or pool.account_cooldown_for_model(active_acc, model) > now
            for idx, acc in enumerate(accounts, 1):
                if acc.email == active or not acc.enabled or not pool.account_supports_model(acc, model):
                    continue
                if pool.account_cooldown_for_model(acc, model) > now:
                    continue
                tier = (acc.tier_manual or acc.tier or "").upper()
                label = nexus_agy_pool.mask_email(acc.email) + (f" {tier}" if tier and tier != "UNKNOWN" else "")
                out.append((idx, self._subsw_tag(acc.email), label))
            return limited, out
        pool = getattr(self, "cli_subs_pool", None)
        if not pool or provider not in {"claude_code", "codex"}:
            return False, []
        tab = "claude" if provider == "claude_code" else "codex"
        accounts = pool.list_accounts(tab, sync_first=False)
        active = pool.get_active_id(tab)
        active_acc = next((a for a in accounts if a.id == active), None)
        limited = active_acc is None or float(active_acc.cooldown_until or 0.0) > now
        for idx, acc in enumerate(accounts, 1):
            if acc.auth_kind == "apikey" or acc.id == active or not (acc.enabled and acc.logged_in):
                continue
            if float(acc.cooldown_until or 0.0) > now:
                continue
            out.append((idx, self._subsw_tag(acc.id), acc.label))
        return limited, out

    def _sub_switch_rows(self, error_text: str, chat_id, base_message_id, attempt: int, regeneration: bool) -> list:
        provider = self._normalize_provider_name()
        tab = self._SUBSW_TABS.get(provider)
        if not tab or not base_message_id or self._cli_auth_mode(provider) == "api_key":
            return []
        limited, cands = self._sub_switch_candidates(provider)
        low = str(error_text or "").lower()
        if not cands or not (limited or any(m in low for m in self._SUBSW_LIMIT_MARKERS)):
            return []
        flag = "1" if regeneration else "0"
        rows = []
        for idx, tag, label in cands[:6]:
            data = f"gemini:subsw:{tab}:{idx}:{tag}:{flag}:{chat_id}:{base_message_id}:{attempt + 1}"
            if len(data.encode()) > 64:
                continue
            rows.append([{"text": f"🔁 {label}"[:60], "data": data}])
        return rows

    async def _sub_switch_from_error(self, call, parts: list):
        switch_only = len(parts) == 6 and parts[5] == "n"
        if len(parts) < 9 and not switch_only:
            await call.answer("Кнопка устарела.", show_alert=True)
            return None
        tab, idx, tag, flag = parts[2], parts[3], parts[4], parts[5]
        provider = {v: k for k, v in self._SUBSW_TABS.items()}.get(tab)
        acc = None
        if provider == "agy" and getattr(self, "agy_pool", None):
            acc = self.agy_pool.resolve_account_identifier(idx, sync_first=False)
            ident = getattr(acc, "email", "")
        elif provider and getattr(self, "cli_subs_pool", None):
            sub_tab = "claude" if provider == "claude_code" else "codex"
            acc = self.cli_subs_pool.resolve_account_identifier(sub_tab, idx)
            ident = getattr(acc, "id", "")
        if acc is None or self._subsw_tag(ident) != tag:
            await call.answer(f"Список подписок изменился - выберите заново в {self._hint('gsubs', html=False)}.", show_alert=True)
            return None
        _limited, cands = self._sub_switch_candidates(provider)
        if not any(c[1] == tag for c in cands):
            await call.answer("Эта подписка уже недоступна (лимит или выключена).", show_alert=True)
            return None
        if provider == "agy":
            self.agy_pool.set_active_account(ident)
            label = nexus_agy_pool.mask_email(ident)
        else:
            self.cli_subs_pool.set_active_account("claude" if provider == "claude_code" else "codex", ident)
            label = acc.label
        with contextlib.suppress(Exception):
            await call.answer(f"Подписка: {label}" + (" - следующие запросы пойдут на неё." if switch_only else ""), show_alert=switch_only)
        if switch_only:
            return None
        return ["gemini", "regen_att" if flag == "1" else "retry", parts[6], parts[7], parts[8]]

    def _active_sub_quota(self, provider: str):
        now = time.time()
        worst = None
        if provider == "agy":
            pool = getattr(self, "agy_pool", None)
            if not pool or nexus_agy_pool is None:
                return None
            accounts = pool.list_accounts(sync_first=False)
            active = pool.get_active_email()
            acc = next((a for a in accounts if a.email == active), None)
            groups = ((acc.usage_cache or {}).get("groups") or []) if acc else []
            want = nexus_agy_pool.model_quota_group(self._per_cli_model("agy")) or "gemini"
            if want == "argon" and not any(nexus_agy_pool.usage_group_key(g.get("name", "")) == "argon" for g in groups if isinstance(g, dict)):
                want = "gemini"
            for g in groups:
                if not isinstance(g, dict) or nexus_agy_pool.usage_group_key(g.get("name", "")) != want:
                    continue
                for b in g.get("buckets") or []:
                    reset = str(b.get("reset_time") or "")
                    reset_ts = 0.0
                    with contextlib.suppress(Exception):
                        reset_ts = datetime.fromisoformat(reset.replace("Z", "+00:00")).timestamp()
                    if reset_ts and reset_ts <= now:
                        continue
                    rem = float(b.get("remaining_fraction", 0.0) or 0.0) * 100.0
                    win = str(b.get("window") or "")
                    win = "неделя" if win == "weekly" else win
                    if worst is None or rem < worst[0]:
                        worst = (rem, win, reset, nexus_agy_pool.mask_email(acc.email))
            return worst
        pool = getattr(self, "cli_subs_pool", None)
        if not pool or provider not in {"claude_code", "codex"} or gnx_cli_subs_pool is None:
            return None
        tab = "claude" if provider == "claude_code" else "codex"
        active = pool.get_active_id(tab)
        acc = next((a for a in pool.list_accounts(tab, sync_first=False) if a.id == active), None)
        if acc is None or acc.auth_kind == "apikey":
            return None
        for b in (acc.usage_cache or {}).get("buckets") or []:
            if not isinstance(b, dict):
                continue
            reset_ts = gnx_cli_subs_pool._bucket_reset_ts(b)
            if reset_ts and reset_ts <= now:
                continue
            rem = float(b.get("remaining_pct", 100.0) or 0.0)
            if worst is None or rem < worst[0]:
                worst = (rem, str(b.get("window") or ""), str(int(reset_ts or 0)), acc.label)
        return worst

    def _low_quota_notice(self, provider: str):
        tab = self._SUBSW_TABS.get(provider)
        if not tab or self._cli_auth_mode(provider) == "api_key":
            return "", []
        q = None
        with contextlib.suppress(Exception):
            q = self._active_sub_quota(provider)
        if not q or q[0] > self._LOW_QUOTA_PCT:
            return "", []
        rem, win, reset_key, label = q
        warned = getattr(self, "_low_quota_warned", None)
        if warned is None:
            warned = self._low_quota_warned = set()
        key = (provider, label, win, reset_key)
        if key in warned:
            return "", []
        warned.add(key)
        cands = []
        with contextlib.suppress(Exception):
            _limited, cands = self._sub_switch_candidates(provider)
        rows = [
            [{"text": f"🔁 {c_label}"[:60], "data": f"gemini:subsw:{tab}:{idx}:{c_tag}:n"}]
            for idx, c_tag, c_label in cands[:4]
        ]
        line = (
            f"⚠️ <b>Подписка {utils.escape_html(label)}: осталось {rem:.0f}%</b>"
            + (f" ({utils.escape_html(win)})" if win else "")
            + (". Можно переключиться заранее:" if rows else ". Свободных подписок нет - см. <code>.gsubs</code>.")
        )
        return line, rows
