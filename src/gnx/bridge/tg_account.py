"""Мост, действия: профиль, настройки аккаунта, истории, подарки и бизнес-функции."""

import re
import os
import time
import aiohttp
import tempfile
import contextlib
import inspect
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.utils import get_peer_id
from gnx.bridge.catalog import BridgeActionError


class BridgeTgAccountMixin:
    async def _tg_act_self_profile_update(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        kwargs = {}
        for field in ("first_name", "last_name", "about"):
            if field in action and action.get(field) is not None:
                kwargs[field] = str(action.get(field) or "").strip()
        if not kwargs:
            raise RuntimeError(
                "telegram_self_profile_update requires at least one of: first_name, last_name, about"
            )
        for field, value in list(kwargs.items()):
            limit = 70 if field in {"first_name", "last_name"} else 140
            if len(value) > limit:
                kwargs[field] = value[:limit]
        request_cls = self._get_codex_account_request_cls("UpdateProfileRequest")
        if request_cls is None:
            raise RuntimeError("UpdateProfileRequest unavailable on this client")
        await self._call_codex_tl_request(request_cls, **kwargs)
        details = "\n".join(
            f"• {k}: <code>{utils.escape_html(v)}</code>" for k, v in kwargs.items()
        )
        fallback = self.strings["codex_tg_action_done"].format(
            "self_profile_update:" + ",".join(kwargs.keys())
        )
        return self._merge_codex_bridge_result(user_summary, details) or fallback

    async def _tg_act_self_username_check(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        username = str(action.get("username") or "").strip().lstrip("@")
        request_cls = self._get_codex_account_request_cls("CheckUsernameRequest")
        if request_cls is None:
            raise RuntimeError("CheckUsernameRequest unavailable on this client")
        available = bool(
            await self._call_codex_tl_request(request_cls, username=username)
        )
        tech = (
            f"• username <code>@{utils.escape_html(username)}</code>: "
            f"<code>{'available' if available else 'unavailable'}</code>"
        )
        return self._merge_codex_bridge_result(user_summary, tech) or tech

    async def _tg_act_self_username_set(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        username = str(action.get("username") or "").strip().lstrip("@")
        if not username and action.get("remove") is not True:
            raise BridgeActionError(
                "USERNAME_REQUIRED", "Give the new username; to remove the owner's username pass remove: true."
            )
        request_cls = self._get_codex_account_request_cls("UpdateUsernameRequest")
        if request_cls is None:
            raise RuntimeError("UpdateUsernameRequest unavailable on this client")
        await self._call_codex_tl_request(request_cls, username=username)
        label = f"self_username_set:{username}" if username else "self_username_clear"
        tech = (
            f"• self username: <code>@{utils.escape_html(username)}</code>"
            if username
            else "• self username: <code>cleared</code>"
        )
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format(label)

    async def _tg_act_account_status_set(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("UpdateStatusRequest")
        if request_cls is None:
            raise RuntimeError("UpdateStatusRequest unavailable on this client")
        value = (
            str(
                action.get("mode")
                or action.get("operation")
                or action.get("status")
                or ""
            )
            .strip()
            .lower()
        )
        offline = value not in {"online", "on", "visible", "active", "false", "0"}
        await self._call_codex_tl_request(request_cls, offline=bool(offline))
        tech = f"• account status: <code>{'offline' if offline else 'online'}</code>"
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format("account_status_set")

    async def _tg_act_account_ttl_get(self, ctx) -> str:
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("GetAccountTTLRequest")
        if request_cls is None:
            raise RuntimeError("GetAccountTTLRequest unavailable on this client")
        result = await self._call_codex_tl_request(request_cls)
        days = getattr(result, "days", None)
        tech = f"• account TTL: <code>{utils.escape_html(str(days if days is not None else '?'))}</code> days"
        return self._merge_codex_bridge_result(user_summary, tech) or tech

    async def _tg_act_account_ttl_set(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        days = max(30, min(int(action.get("days") or 180), 366))
        request_cls = self._get_codex_account_request_cls("SetAccountTTLRequest")
        ttl_cls = self._get_codex_type_cls("AccountDaysTTL")
        if request_cls is None or ttl_cls is None:
            raise RuntimeError(
                "SetAccountTTLRequest/AccountDaysTTL unavailable on this client"
            )
        await self._call_codex_tl_request(
            request_cls,
            ttl=self._build_codex_tl_object(ttl_cls, days=days),
        )
        tech = f"• account TTL set: <code>{days}</code> days"
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format("account_ttl_set")

    async def _tg_act_account_privacy_get(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("GetPrivacyRequest")
        if request_cls is None:
            raise RuntimeError("GetPrivacyRequest unavailable on this client")
        key_obj = self._build_codex_account_privacy_key(action.get("key"))
        result = await self._call_codex_tl_request(request_cls, key=key_obj)
        header = f"<b>Privacy:</b> <code>{utils.escape_html(str(action.get('key') or ''))}</code>"
        return self._merge_codex_bridge_result(
            user_summary,
            f"{header}\n{self._format_codex_account_privacy_rules(result)}",
        )

    async def _tg_act_account_privacy_set(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("SetPrivacyRequest")
        if request_cls is None:
            raise RuntimeError("SetPrivacyRequest unavailable on this client")
        key_obj = self._build_codex_account_privacy_key(action.get("key"))
        rules = self._build_codex_account_privacy_rules(action.get("mode"))
        await self._call_codex_tl_request(request_cls, key=key_obj, rules=rules)
        tech = (
            f"• privacy <code>{utils.escape_html(str(action.get('key') or ''))}</code>: "
            f"<code>{utils.escape_html(str(action.get('mode') or ''))}</code>"
        )
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format("account_privacy_set")

    async def _tg_act_account_notify_settings_get(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("GetNotifySettingsRequest")
        if request_cls is None:
            raise RuntimeError("GetNotifySettingsRequest unavailable on this client")
        notify_peer, label = await self._build_codex_account_notify_peer(
            action, target_peer
        )
        result = await self._call_codex_tl_request(request_cls, peer=notify_peer)
        details = self._format_codex_bridge_object_fields(
            result,
            ("show_previews", "silent", "mute_until", "sound"),
            item_limit=8,
            char_limit=160,
        ) or self._format_codex_bridge_generic_value(
            result, item_limit=8, char_limit=220
        )
        tech = f"<b>Notify settings:</b> <code>{utils.escape_html(str(label))}</code>\n• {details}"
        return self._merge_codex_bridge_result(user_summary, tech)

    async def _tg_act_account_notify_settings_set(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("UpdateNotifySettingsRequest")
        settings_cls = self._get_codex_type_cls("InputPeerNotifySettings")
        if request_cls is None or settings_cls is None:
            raise RuntimeError(
                "UpdateNotifySettingsRequest/InputPeerNotifySettings unavailable on this client"
            )
        notify_peer, label = await self._build_codex_account_notify_peer(
            action, target_peer
        )
        mode = str(action.get("mode") or action.get("operation") or "").strip().lower()
        muted = mode in {"mute", "muted", "off", "disable", "disabled", "silent"}
        unmuted = mode in {"unmute", "on", "enable", "enabled"}
        mute_until = None
        if muted:
            mute_until = int(
                self._resolve_codex_bridge_expire_date(action.get("until_date"))
                or (time.time() + 365 * 24 * 3600)
            )
        elif unmuted:
            mute_until = 0
        settings = self._build_codex_tl_object(
            settings_cls,
            show_previews=None,
            silent=(
                None
                if not action.get("notify_explicit")
                else (not bool(action.get("notify")))
            ),
            mute_until=mute_until,
            sound=None,
        )
        await self._call_codex_tl_request(
            request_cls, peer=notify_peer, settings=settings
        )
        rendered_mode = "mute" if muted else ("unmute" if unmuted else "update")
        tech = f"• notify <code>{utils.escape_html(str(label))}</code>: <code>{rendered_mode}</code>"
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format("account_notify_settings_set")

    async def _tg_act_account_notify_settings_reset(self, ctx) -> str:
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("ResetNotifySettingsRequest")
        if request_cls is None:
            raise RuntimeError("ResetNotifySettingsRequest unavailable on this client")
        await self._call_codex_tl_request(request_cls)
        tech = "• notify settings: <code>reset</code>"
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format("account_notify_settings_reset")

    async def _tg_act_account_content_settings_get(self, ctx) -> str:
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("GetContentSettingsRequest")
        if request_cls is None:
            raise RuntimeError("GetContentSettingsRequest unavailable on this client")
        result = await self._call_codex_tl_request(request_cls)
        details = self._format_codex_bridge_object_fields(
            result,
            ("sensitive_enabled", "sensitive_can_change"),
            item_limit=8,
            char_limit=160,
        ) or self._format_codex_bridge_generic_value(
            result, item_limit=8, char_limit=220
        )
        tech = f"<b>Content settings:</b>\n• {details}"
        return self._merge_codex_bridge_result(user_summary, tech)

    async def _tg_act_account_content_settings_set(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("SetContentSettingsRequest")
        if request_cls is None:
            raise RuntimeError("SetContentSettingsRequest unavailable on this client")
        value = action.get("sensitive_enabled")
        if value is None:
            raw = (
                str(action.get("mode") or action.get("operation") or "").strip().lower()
            )
            if raw in {"on", "enable", "enabled", "true", "1", "yes", "show", "allow"}:
                value = True
            elif raw in {
                "off",
                "disable",
                "disabled",
                "false",
                "0",
                "no",
                "hide",
                "deny",
            }:
                value = False
            else:
                raise RuntimeError(
                    "content settings mode must be on/off or sensitive_enabled boolean"
                )
        elif isinstance(value, str):
            raw = value.strip().lower()
            if raw in {"on", "enable", "enabled", "true", "1", "yes", "show", "allow"}:
                value = True
            elif raw in {
                "off",
                "disable",
                "disabled",
                "false",
                "0",
                "no",
                "hide",
                "deny",
            }:
                value = False
            else:
                raise RuntimeError("sensitive_enabled must be boolean or on/off")
        else:
            value = bool(value)
        await self._call_codex_tl_request(request_cls, sensitive_enabled=value)
        tech = f"• sensitive content: <code>{'enabled' if value else 'disabled'}</code>"
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format("account_content_settings_set")

    async def _tg_act_account_global_privacy_get(self, ctx) -> str:
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls(
            "GetGlobalPrivacySettingsRequest"
        )
        if request_cls is None:
            raise RuntimeError(
                "GetGlobalPrivacySettingsRequest unavailable on this client"
            )
        result = await self._call_codex_tl_request(request_cls)
        fields = (
            "archive_and_mute_new_noncontact_peers",
            "keep_archived_unmuted",
            "keep_archived_folders",
            "hide_read_marks",
            "new_noncontact_peers_require_premium",
            "display_gifts_button",
            "noncontact_peers_paid_stars",
            "disallowed_gifts",
        )
        details = self._format_codex_bridge_object_fields(
            result, fields, item_limit=8, char_limit=180
        ) or self._format_codex_bridge_generic_value(
            result, item_limit=8, char_limit=240
        )
        tech = f"<b>Global privacy:</b>\n• {details or '<code>empty</code>'}"
        return self._merge_codex_bridge_result(user_summary, tech)

    async def _tg_act_account_global_privacy_set(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        set_cls = self._get_codex_account_request_cls(
            "SetGlobalPrivacySettingsRequest"
        )
        if set_cls is None:
            raise RuntimeError(
                "SetGlobalPrivacySettingsRequest unavailable on this client"
            )
        aliases = {
            "archive_and_mute_new_noncontact_peers": (
                "archive_and_mute_new_noncontact_peers",
                "archive_new_noncontacts",
                "archive_noncontacts",
            ),
            "keep_archived_unmuted": ("keep_archived_unmuted",),
            "keep_archived_folders": ("keep_archived_folders",),
            "hide_read_marks": ("hide_read_marks", "hide_reads", "hide_read"),
            "new_noncontact_peers_require_premium": (
                "new_noncontact_peers_require_premium",
                "require_premium",
                "noncontacts_require_premium",
            ),
            "display_gifts_button": ("display_gifts_button", "gifts_button"),
        }
        updates = {}
        for field_name, keys in aliases.items():
            value = self._get_codex_bridge_bool_arg(action, *keys)
            if value is not None:
                updates[field_name] = value
        for key in ("noncontact_peers_paid_stars", "paid_stars", "stars"):
            if key in action:
                try:
                    updates["noncontact_peers_paid_stars"] = max(
                        0, int(action.get(key) or 0)
                    )
                    break
                except (TypeError, ValueError):
                    raise RuntimeError(f"{key} must be an integer") from None
        if not updates:
            raise RuntimeError("global_privacy.set requires at least one setting")
        current = None
        get_cls = self._get_codex_account_request_cls(
            "GetGlobalPrivacySettingsRequest"
        )
        if get_cls is not None:
            with contextlib.suppress(Exception):
                current = await self._call_codex_tl_request(get_cls)
        settings_cls = self._get_codex_type_cls("GlobalPrivacySettings")
        if settings_cls is None:
            if current is None:
                raise RuntimeError("GlobalPrivacySettings unavailable on this client")
            settings = current
            for key, value in updates.items():
                with contextlib.suppress(Exception):
                    setattr(settings, key, value)
        else:
            kwargs = {}
            with contextlib.suppress(Exception):
                signature = inspect.signature(settings_cls)
                for key in signature.parameters:
                    if key != "self" and hasattr(current, key):
                        kwargs[key] = getattr(current, key)
            kwargs.update(updates)
            settings = self._build_codex_tl_object(settings_cls, **kwargs)
        await self._call_codex_tl_request(set_cls, settings=settings)
        changed = ", ".join(
            f"{utils.escape_html(k)}=<code>{utils.escape_html(str(v))}</code>"
            for k, v in updates.items()
        )
        tech = f"• global privacy: {changed}"
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format("account_global_privacy_set")

    async def _tg_act_account_web_browser_settings_get(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls(
            "GetWebBrowserSettingsRequest"
        )
        if request_cls is None:
            raise RuntimeError("GetWebBrowserSettingsRequest unavailable on this client")
        try:
            hash_value = int(action.get("hash") or 0)
        except (TypeError, ValueError):
            hash_value = 0
        result = await self._call_codex_tl_request(request_cls, hash=hash_value)
        details = self._format_codex_bridge_object_fields(
            result,
            ("open_external_browser", "display_close_button"),
            item_limit=6,
            char_limit=160,
        ) or self._format_codex_bridge_generic_value(
            result, item_limit=6, char_limit=220
        )
        tech = f"<b>Web browser settings:</b>\n• {details or '<code>empty</code>'}"
        return self._merge_codex_bridge_result(user_summary, tech)

    async def _tg_act_account_web_browser_settings_set(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls(
            "UpdateWebBrowserSettingsRequest"
        )
        if request_cls is None:
            raise RuntimeError(
                "UpdateWebBrowserSettingsRequest unavailable on this client"
            )
        kwargs = {}
        open_external = self._get_codex_bridge_bool_arg(
            action, "open_external_browser", "external_browser", "open_external"
        )
        close_button = self._get_codex_bridge_bool_arg(
            action, "display_close_button", "close_button"
        )
        if open_external is not None:
            kwargs["open_external_browser"] = open_external
        if close_button is not None:
            kwargs["display_close_button"] = close_button
        if not kwargs:
            raise RuntimeError(
                "web_browser.set requires open_external_browser or display_close_button"
            )
        await self._call_codex_tl_request(request_cls, **kwargs)
        changed = ", ".join(
            f"{utils.escape_html(k)}=<code>{utils.escape_html(str(v))}</code>"
            for k, v in kwargs.items()
        )
        tech = f"• web browser: {changed}"
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format("account_web_browser_settings_set")

    async def _tg_act_account_general_settings_set(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("UpdateSettingsRequest")
        if request_cls is None:
            raise RuntimeError("UpdateSettingsRequest unavailable on this client")
        aliases = {
            "message_unread": ("message_unread", "unread"),
            "contact_sign_up_notification": (
                "contact_sign_up_notification",
                "contact_signup_notification",
                "contact_signup",
            ),
            "silent_unknown_contacts": (
                "silent_unknown_contacts",
                "silent_unknown",
                "unknown_contacts_silent",
            ),
        }
        allowed = set()
        with contextlib.suppress(Exception):
            signature = inspect.signature(request_cls)
            allowed = {
                name
                for name, parameter in signature.parameters.items()
                if name != "self" and parameter.kind != inspect.Parameter.VAR_KEYWORD
            }
        kwargs = {}
        for field_name, keys in aliases.items():
            if allowed and field_name not in allowed:
                continue
            value = self._get_codex_bridge_bool_arg(action, *keys)
            if value is not None:
                kwargs[field_name] = value
        if not kwargs:
            supported = ", ".join(sorted(allowed)) if allowed else ", ".join(aliases)
            raise RuntimeError(f"account.settings.set requires one of: {supported}")
        await self._call_codex_tl_request(request_cls, **kwargs)
        changed = ", ".join(
            f"{utils.escape_html(k)}=<code>{utils.escape_html(str(v))}</code>"
            for k, v in kwargs.items()
        )
        tech = f"• account settings: {changed}"
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format("account_settings_set")

    async def _tg_act_account_emoji_statuses_get(
        self, ctx, request_name: str, title: str
    ) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls(request_name)
        if request_cls is None:
            raise RuntimeError(f"{request_name} unavailable on this client")
        try:
            hash_value = int(action.get("hash") or 0)
        except (TypeError, ValueError):
            hash_value = 0
        try:
            limit = max(1, min(int(action.get("limit") or 20), 100))
        except (TypeError, ValueError):
            limit = 20
        result = await self._call_codex_tl_request(request_cls, hash=hash_value)
        statuses = list(
            getattr(result, "statuses", None)
            or getattr(result, "emoji_statuses", None)
            or []
        )
        lines = [f"<b>{utils.escape_html(title)}:</b> <code>{len(statuses)}</code>"]
        if not statuses:
            details = self._format_codex_bridge_generic_value(
                result, item_limit=6, char_limit=220
            )
            if details:
                lines.append(f"• {details}")
        for item in statuses[:limit]:
            details = self._format_codex_bridge_object_fields(
                item, ("document_id", "until"), item_limit=4, char_limit=120
            ) or self._format_codex_bridge_generic_value(
                item, item_limit=4, char_limit=160
            )
            if details:
                lines.append(f"• {details}")
        if len(statuses) > limit:
            lines.append(f"• +statuses: <code>{len(statuses) - limit}</code>")
        return self._merge_codex_bridge_result(user_summary, "\n".join(lines))

    async def _tg_act_account_default_emoji_statuses_get(self, ctx) -> str:
        return await self._tg_act_account_emoji_statuses_get(
            ctx, "GetDefaultEmojiStatusesRequest", "Default emoji statuses"
        )

    async def _tg_act_account_recent_emoji_statuses_get(self, ctx) -> str:
        return await self._tg_act_account_emoji_statuses_get(
            ctx, "GetRecentEmojiStatusesRequest", "Recent emoji statuses"
        )

    async def _tg_act_account_recent_emoji_statuses_clear(self, ctx) -> str:
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls(
            "ClearRecentEmojiStatusesRequest"
        )
        if request_cls is None:
            raise RuntimeError("ClearRecentEmojiStatusesRequest unavailable on this client")
        await self._call_codex_tl_request(request_cls)
        tech = "• recent emoji statuses: <code>cleared</code>"
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format("account_recent_emoji_statuses_clear")

    async def _tg_act_account_connected_bots_list(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("GetConnectedBotsRequest")
        if request_cls is None:
            raise RuntimeError("GetConnectedBotsRequest unavailable on this client")
        try:
            limit = max(1, min(int(action.get("limit") or 20), 100))
        except (TypeError, ValueError):
            limit = 20
        result = await self._call_codex_tl_request(request_cls)
        bots = list(
            getattr(result, "connected_bots", None)
            or getattr(result, "bots", None)
            or []
        )
        users = list(getattr(result, "users", None) or [])
        lines = [
            f"<b>Connected bots:</b> <code>{len(bots)}</code>",
            f"• users: <code>{len(users)}</code>",
        ]
        for item in bots[:limit]:
            details = self._format_codex_bridge_object_fields(
                item,
                ("bot_id", "device", "date", "location", "recipients", "rights"),
                item_limit=6,
                char_limit=160,
            ) or self._format_codex_bridge_generic_value(
                item, item_limit=6, char_limit=220
            )
            if details:
                lines.append(f"• {details}")
        if len(bots) > limit:
            lines.append(f"• +bots: <code>{len(bots) - limit}</code>")
        return self._merge_codex_bridge_result(user_summary, "\n".join(lines))

    async def _tg_act_account_web_authorizations_list(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("GetWebAuthorizationsRequest")
        if request_cls is None:
            raise RuntimeError("GetWebAuthorizationsRequest unavailable on this client")
        try:
            limit = max(1, min(int(action.get("limit") or 20), 100))
        except (TypeError, ValueError):
            limit = 20
        result = await self._call_codex_tl_request(request_cls)
        items = list(getattr(result, "authorizations", None) or [])
        lines = [f"<b>Web sessions:</b> <code>{len(items)}</code>"]
        for item in items[:limit]:
            details = self._format_codex_bridge_object_fields(
                item,
                ("hash", "bot_id", "domain", "browser", "platform", "date_created", "date_active", "ip"),
                item_limit=8,
                char_limit=180,
            ) or self._format_codex_bridge_generic_value(
                item, item_limit=8, char_limit=240
            )
            if details:
                lines.append(f"• {details}")
        if len(items) > limit:
            lines.append(f"• +web sessions: <code>{len(items) - limit}</code>")
        return self._merge_codex_bridge_result(user_summary, "\n".join(lines))

    async def _tg_act_account_web_authorization_revoke(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("ResetWebAuthorizationRequest")
        if request_cls is None:
            raise RuntimeError("ResetWebAuthorizationRequest unavailable on this client")
        try:
            hash_value = int(action.get("hash") or 0)
        except (TypeError, ValueError):
            raise RuntimeError("web_authorization.revoke requires numeric hash")
        if not hash_value:
            raise RuntimeError("web_authorization.revoke requires hash")
        await self._call_codex_tl_request(request_cls, hash=hash_value)
        tech = f"• web session revoked: <code>{utils.escape_html(str(hash_value))}</code>"
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format("account_web_authorization_revoke")

    async def _tg_act_account_web_authorizations_reset(self, ctx) -> str:
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls("ResetWebAuthorizationsRequest")
        if request_cls is None:
            raise RuntimeError("ResetWebAuthorizationsRequest unavailable on this client")
        await self._call_codex_tl_request(request_cls)
        tech = "• web sessions: <code>reset</code>"
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format("account_web_authorizations_reset")

    async def _tg_act_account_contact_signup_get(self, ctx) -> str:
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls(
            "GetContactSignUpNotificationRequest"
        )
        if request_cls is None:
            raise RuntimeError(
                "GetContactSignUpNotificationRequest unavailable on this client"
            )
        result = await self._call_codex_tl_request(request_cls)
        tech = f"• contact sign-up notification: {self._format_codex_bridge_generic_value(result)}"
        return self._merge_codex_bridge_result(user_summary, tech)

    async def _tg_act_account_contact_signup_set(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls(
            "SetContactSignUpNotificationRequest"
        )
        if request_cls is None:
            raise RuntimeError(
                "SetContactSignUpNotificationRequest unavailable on this client"
            )
        silent = self._get_codex_bridge_bool_arg(action, "silent")
        if silent is None:
            enabled = self._get_codex_bridge_bool_arg(action, "enabled", "notify")
            if enabled is None:
                raise RuntimeError("contact_signup.set requires silent or enabled")
            silent = not enabled
        await self._call_codex_tl_request(request_cls, silent=silent)
        tech = f"• contact sign-up notifications: <code>{'silent' if silent else 'enabled'}</code>"
        return self._merge_codex_bridge_result(user_summary, tech) or self.strings[
            "codex_tg_action_done"
        ].format("account_contact_signup_set")

    async def _tg_act_account_reactions_notify_get(self, ctx) -> str:
        user_summary = ctx.user_summary
        request_cls = self._get_codex_account_request_cls(
            "GetReactionsNotifySettingsRequest"
        )
        if request_cls is None:
            raise RuntimeError(
                "GetReactionsNotifySettingsRequest unavailable on this client"
            )
        result = await self._call_codex_tl_request(request_cls)
        details = self._format_codex_bridge_object_fields(
            result,
            (
                "show_previews",
                "sound",
                "messages_notify_from",
                "stories_notify_from",
                "poll_votes_notify_from",
            ),
            item_limit=8,
            char_limit=180,
        ) or self._format_codex_bridge_generic_value(
            result, item_limit=8, char_limit=240
        )
        tech = f"<b>Reaction notifications:</b>\n• {details or '<code>empty</code>'}"
        return self._merge_codex_bridge_result(user_summary, tech)

    async def _tg_act_account_emoji_status_set(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        emoji_id = self._bridge_resolve_emoji_id(
            action.get("emoji_id") or action.get("custom_emoji_id")
        )
        if emoji_id is None:
            raise RuntimeError("emoji_status_set requires emoji_id")
        try:
            until_date = int(action["until"]) if action.get("until") else None
        except (TypeError, ValueError):
            until_date = None
        EmojiStatus = getattr(tg_types, "EmojiStatus", None)
        EmojiStatusUntil = getattr(tg_types, "EmojiStatusUntil", None)
        UpdateEmojiStatusRequest = self._get_codex_account_request_cls(
            "UpdateEmojiStatusRequest"
        )
        if not EmojiStatus or not UpdateEmojiStatusRequest:
            raise RuntimeError(
                "Not available in this Telegram client: emoji status support"
            )
        if until_date and EmojiStatusUntil:
            status = EmojiStatusUntil(document_id=emoji_id, until=until_date)
        else:
            status = EmojiStatus(document_id=emoji_id)
        await self.client(UpdateEmojiStatusRequest(emoji_status=status))
        return f"✓ emoji status set ({emoji_id})"

    async def _tg_act_account_emoji_status_clear(self, ctx) -> str:
        EmojiStatusEmpty = getattr(tg_types, "EmojiStatusEmpty", None)
        UpdateEmojiStatusRequest = self._get_codex_account_request_cls(
            "UpdateEmojiStatusRequest"
        )
        if not EmojiStatusEmpty or not UpdateEmojiStatusRequest:
            raise RuntimeError(
                "Not available in this Telegram client: emoji status support"
            )
        await self.client(UpdateEmojiStatusRequest(emoji_status=EmojiStatusEmpty()))
        return "✓ emoji status cleared"

    async def _tg_act_account_color_set(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        try:
            color = int(action.get("color"))
        except (TypeError, ValueError):
            raise RuntimeError("color must be an integer 0..6") from None
        bg_emoji = self._bridge_resolve_emoji_id(action.get("background_emoji_id"))
        for_profile = bool(action.get("for_profile"))
        UpdateColorRequest = self._get_codex_account_request_cls("UpdateColorRequest")
        if not UpdateColorRequest:
            raise RuntimeError("Not available in this Telegram client: color support")
        kwargs = {"color": color, "for_profile": for_profile}
        if bg_emoji is not None:
            kwargs["background_emoji_id"] = bg_emoji
        await self.client(UpdateColorRequest(**kwargs))
        return f"✓ color set to {color}" + (" (profile)" if for_profile else " (name)")

    async def _tg_act_account_birthday_set(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        try:
            day = int(action["day"])
            month = int(action["month"])
        except (TypeError, ValueError, KeyError):
            raise RuntimeError("birthday_set requires day and month") from None
        year_raw = action.get("year")
        year = int(year_raw) if year_raw not in (None, "") else None
        Birthday = getattr(tg_types, "Birthday", None)
        UpdateBirthdayRequest = self._get_codex_account_request_cls(
            "UpdateBirthdayRequest"
        )
        if not Birthday or not UpdateBirthdayRequest:
            raise RuntimeError("Not available in this Telegram client: birthday support")
        kwargs = {"day": day, "month": month}
        if year is not None:
            kwargs["year"] = year
        await self.client(UpdateBirthdayRequest(birthday=Birthday(**kwargs)))
        return f"✓ birthday set to {day:02d}.{month:02d}" + (f".{year}" if year else "")

    async def _tg_act_account_birthday_clear(self, ctx) -> str:
        UpdateBirthdayRequest = self._get_codex_account_request_cls(
            "UpdateBirthdayRequest"
        )
        if not UpdateBirthdayRequest:
            raise RuntimeError("Not available in this Telegram client: birthday support")
        await self.client(UpdateBirthdayRequest(birthday=None))
        return "✓ birthday cleared"

    async def _tg_act_account_personal_channel_set(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        if not (action.get("channel") or action.get("target") or action.get("peer")):
            raise RuntimeError("personal_channel_set requires channel")
        UpdatePersonalChannelRequest = self._get_codex_account_request_cls(
            "UpdatePersonalChannelRequest"
        )
        if not UpdatePersonalChannelRequest:
            raise RuntimeError(
                "Not available in this Telegram client: personal channel support"
            )
        peer = await self._bridge_resolve_peer_arg(
            ctx, keys=("channel", "target", "peer"), allow_current_chat=False
        )
        from_peer_id = None
        with contextlib.suppress(Exception):
            from_peer_id = int(get_peer_id(peer))
        await self.client(UpdatePersonalChannelRequest(channel=peer))
        ref_label = action.get("channel") or action.get("target") or action.get("peer")
        return f"✓ personal channel set: {ref_label}" + (
            f" (id={from_peer_id})" if from_peer_id else ""
        )

    async def _tg_act_default_reaction_set(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        emoji_id = self._bridge_resolve_emoji_id(
            action.get("emoji_id") or action.get("custom_emoji_id")
        )
        emoji = (action.get("emoji") or "").strip()
        SetDefaultReactionRequest = getattr(
            tl_functions.messages, "SetDefaultReactionRequest", None
        )
        ReactionEmoji = getattr(tg_types, "ReactionEmoji", None)
        ReactionCustomEmoji = getattr(tg_types, "ReactionCustomEmoji", None)
        if not SetDefaultReactionRequest or not (ReactionEmoji or ReactionCustomEmoji):
            raise RuntimeError(
                "Not available in this Telegram client: default reaction support"
            )
        if emoji_id is not None and ReactionCustomEmoji:
            reaction = ReactionCustomEmoji(document_id=emoji_id)
            label = f"custom:{emoji_id}"
        elif emoji and ReactionEmoji:
            reaction = ReactionEmoji(emoticon=emoji)
            label = emoji
        else:
            raise RuntimeError("default_reaction_set requires emoji or emoji_id")
        await self.client(SetDefaultReactionRequest(reaction=reaction))
        return f"✓ default reaction set: {label}"

    async def _tg_act_profile_photo_set(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        path = self._get_agent_action_path(action)
        url = str(action.get("url") or "").strip()
        fallback = bool(action.get("fallback"))
        if not path and not url:
            raise RuntimeError("profile_photo_set requires path or url")
        file_obj = None
        tmp_path = None
        try:
            if path and action.get("data"):
                file_obj = bytes(action["data"])
            elif path:
                if not os.path.isfile(path):
                    raise RuntimeError(f"file not found: {path}")
                file_obj = path
            else:
                if aiohttp is None:
                    raise RuntimeError("aiohttp is required to fetch photo by url")
                fd, tmp_path = tempfile.mkstemp(suffix=".jpg", prefix="pfp_")
                os.close(fd)
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        url, timeout=aiohttp.ClientTimeout(total=30)
                    ) as resp:
                        resp.raise_for_status()
                        data = await resp.read()
                await self._write_file_bytes_async(tmp_path, data)
                file_obj = tmp_path
            kwargs = {"file": file_obj}
            if fallback:
                kwargs["fallback"] = True
            res = await self.client(
                tl_functions.photos.UploadProfilePhotoRequest(
                    **{k: v for k, v in kwargs.items() if k != "file"},
                    file=await self.client.upload_file(file_obj),
                )
            )
            photo_id = None
            with contextlib.suppress(Exception):
                photo_id = res.photo.id
            label = f"id={photo_id}" if photo_id else "uploaded"
            return f"✓ profile photo set ({label})" + (
                " (fallback)" if fallback else ""
            )
        finally:
            if tmp_path and os.path.isfile(tmp_path):
                with contextlib.suppress(Exception):
                    os.unlink(tmp_path)

    async def _tg_act_profile_photo_remove(self, ctx) -> str:
        photos = await self.client.get_profile_photos("me", limit=1)
        if not photos:
            return "✓ no profile photo to remove"
        await self.client(
            tl_functions.photos.DeletePhotosRequest(
                id=[
                    tg_types.InputPhoto(
                        id=photos[0].id,
                        access_hash=photos[0].access_hash,
                        file_reference=photos[0].file_reference,
                    )
                ]
            )
        )
        return "✓ profile photo removed"

    async def _tg_act_story_list(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        peer = await self._bridge_resolve_peer_arg(
            ctx, keys=("target", "user", "peer"), allow_current_chat=True
        )
        GetPeerStoriesRequest = getattr(
            tl_functions.stories, "GetPeerStoriesRequest", None
        )
        if not GetPeerStoriesRequest:
            raise RuntimeError("Not available in this Telegram client: stories support")
        result = await self.client(GetPeerStoriesRequest(peer=peer))
        stories = list(getattr(getattr(result, "stories", None), "stories", []) or [])
        try:
            limit = max(1, min(int(action.get("limit") or 25), 100))
        except (TypeError, ValueError):
            limit = 25
        lines = [f"active stories: {len(stories)}"]
        for st in stories[:limit]:
            sid = getattr(st, "id", "?")
            date = getattr(st, "date", None)
            caption = (getattr(st, "caption", "") or "").replace("\n", " ")
            lines.append(f"  · {sid} @ {date}: {caption[:140]}")
        return "\n".join(lines)

    async def _tg_act_story_view(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        ids = action.get("story_ids") or action.get("ids") or []
        if not isinstance(ids, (list, tuple)) or not ids:
            raise RuntimeError("story_view requires story_ids list")
        try:
            ids = [int(x) for x in ids]
        except (TypeError, ValueError):
            raise RuntimeError("story_ids must be a list of ints") from None
        peer = await self._bridge_resolve_peer_arg(
            ctx, keys=("target", "user", "peer"), allow_current_chat=True
        )
        ReadStoriesRequest = getattr(tl_functions.stories, "ReadStoriesRequest", None)
        if not ReadStoriesRequest:
            raise RuntimeError("Not available in this Telegram client: story read support")
        await self.client(ReadStoriesRequest(peer=peer, max_id=max(ids)))
        return f"✓ marked {len(ids)} story/ies as seen"

    async def _tg_act_story_send(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        path = str(action.get("path") or action.get("file") or "").strip()
        url = str(action.get("url") or "").strip()
        if not path and not url:
            raise RuntimeError("story_send requires path or url")
        SendStoryRequest = getattr(tl_functions.stories, "SendStoryRequest", None)
        if not SendStoryRequest:
            raise RuntimeError("Not available in this Telegram client: story send support")
        caption = str(action.get("caption") or action.get("text") or "") or None
        try:
            hours = int(action.get("period") or action.get("hours") or 24)
        except (TypeError, ValueError):
            hours = 24
        if hours not in (6, 12, 24, 48):
            hours = 24
        privacy = str(action.get("privacy") or "everyone").strip().lower()
        if privacy in ("contacts", "contact"):
            privacy_rules = [tg_types.InputPrivacyValueAllowContacts()]
        elif privacy in ("close_friends", "close", "friends"):
            privacy_rules = [tg_types.InputPrivacyValueAllowCloseFriends()]
        else:
            privacy_rules = [tg_types.InputPrivacyValueAllowAll()]
        tmp_path = None
        try:
            if path and action.get("data"):
                file_obj = bytes(action["data"])
            elif path:
                if not os.path.isfile(path):
                    raise RuntimeError(f"file not found: {path}")
                file_obj = path
            else:
                if aiohttp is None:
                    raise RuntimeError("aiohttp is required to fetch image by url")
                fd, tmp_path = tempfile.mkstemp(suffix=".jpg", prefix="story_")
                os.close(fd)
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        url, timeout=aiohttp.ClientTimeout(total=30)
                    ) as resp:
                        resp.raise_for_status()
                        data = await resp.read()
                await self._write_file_bytes_async(tmp_path, data)
                file_obj = tmp_path
            media = tg_types.InputMediaUploadedPhoto(
                file=await self.client.upload_file(file_obj)
            )
            res = await self.client(
                SendStoryRequest(
                    peer=tg_types.InputPeerSelf(),
                    media=media,
                    privacy_rules=privacy_rules,
                    caption=caption,
                    pinned=bool(action.get("pinned")) or None,
                    period=hours * 3600,
                    random_id=int.from_bytes(os.urandom(8), "little", signed=True),
                )
            )
            story_id = None
            with contextlib.suppress(Exception):
                upd = next(
                    u
                    for u in getattr(res, "updates", [])
                    if getattr(u, "story", None) is not None
                )
                story_id = upd.story.id
            label = f"id={story_id}" if story_id else "posted"
            return f"✓ story {label} · {privacy} · {hours}h"
        finally:
            if tmp_path:
                with contextlib.suppress(Exception):
                    os.remove(tmp_path)

    async def _tg_act_story_delete(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        ids = action.get("story_ids") or action.get("ids") or []
        if not isinstance(ids, (list, tuple)) or not ids:
            raise RuntimeError("story_delete requires story_ids list")
        try:
            ids = [int(x) for x in ids]
        except (TypeError, ValueError):
            raise RuntimeError("story_ids must be a list of ints") from None
        DeleteStoriesRequest = getattr(
            tl_functions.stories, "DeleteStoriesRequest", None
        )
        if not DeleteStoriesRequest:
            raise RuntimeError(
                "Not available in this Telegram client: story delete support"
            )
        res = await self.client(
            DeleteStoriesRequest(peer=tg_types.InputPeerSelf(), id=ids)
        )
        deleted = len(res) if isinstance(res, (list, tuple)) else len(ids)
        return f"✓ deleted {deleted} story/ies"

    async def _tg_act_gifts_available(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        try:
            limit = max(1, min(int(action.get("limit") or 30), 100))
        except (TypeError, ValueError):
            limit = 30
        GetStarGiftsRequest = getattr(
            tl_functions.payments, "GetStarGiftsRequest", None
        )
        if not GetStarGiftsRequest:
            raise RuntimeError("Not available in this Telegram client: star gifts support")
        res = await self.client(GetStarGiftsRequest(hash=0))
        gifts = list(getattr(res, "gifts", []) or [])
        lines = [f"available star gifts: {len(gifts)}"]
        for g in gifts[:limit]:
            gid = getattr(g, "id", "?")
            stars = getattr(g, "stars", "?")
            limited = " (limited)" if getattr(g, "limited", False) else ""
            left = getattr(g, "availability_remains", None)
            left_s = f" · {left} left" if left is not None else ""
            lines.append(f"  · id={gid} · ⭐{stars}{limited}{left_s}")
        return "\n".join(lines)

    async def _tg_act_saved_gifts(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        try:
            limit = max(1, min(int(action.get("limit") or 30), 100))
        except (TypeError, ValueError):
            limit = 30
        GetSavedStarGiftsRequest = getattr(
            tl_functions.payments, "GetSavedStarGiftsRequest", None
        )
        if not GetSavedStarGiftsRequest:
            raise RuntimeError(
                "Not available in this Telegram client: saved gifts support"
            )
        if str(action.get("target") or "").strip():
            peer = await self._bridge_resolve_peer_arg(
                ctx, keys=("target", "user", "peer"), allow_current_chat=False
            )
        else:
            peer = tg_types.InputPeerSelf()
        res = await self.client(
            GetSavedStarGiftsRequest(peer=peer, offset="", limit=limit)
        )
        gifts = list(getattr(res, "gifts", []) or [])
        total = getattr(res, "count", len(gifts))
        lines = [f"saved gifts: {total}"]
        for sg in gifts[:limit]:
            g = getattr(sg, "gift", None)
            gid = getattr(g, "id", "?")
            stars = getattr(g, "stars", "?")
            frm = getattr(sg, "from_id", None)
            frm_s = f" · from {frm}" if frm is not None else ""
            unsaved = " (hidden)" if getattr(sg, "unsaved", False) else ""
            lines.append(f"  · gift={gid} · ⭐{stars}{frm_s}{unsaved}")
        return "\n".join(lines)

    async def _tg_act_business_intro_set(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        title = str(action.get("title") or "").strip()
        description = str(action.get("description") or action.get("text") or "").strip()
        UpdateBusinessIntroRequest = self._get_codex_account_request_cls(
            "UpdateBusinessIntroRequest"
        )
        if not UpdateBusinessIntroRequest:
            raise RuntimeError(
                "Not available in this Telegram client: business intro support"
            )
        if not title and not description:
            await self.client(UpdateBusinessIntroRequest(intro=None))
            return "✓ business intro cleared"
        intro_cls = getattr(tg_types, "InputBusinessIntro", None)
        if intro_cls is None:
            raise RuntimeError("InputBusinessIntro unavailable on this client")
        intro = self._build_codex_tl_object(
            intro_cls, title=title, description=description
        )
        await self.client(UpdateBusinessIntroRequest(intro=intro))
        return f"✓ business intro set: {title[:40]}"

    async def _tg_act_business_location_set(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        address = str(action.get("address") or "").strip()
        UpdateBusinessLocationRequest = self._get_codex_account_request_cls(
            "UpdateBusinessLocationRequest"
        )
        if not UpdateBusinessLocationRequest:
            raise RuntimeError(
                "Not available in this Telegram client: business location support"
            )
        if not address:
            await self.client(
                UpdateBusinessLocationRequest(geo_point=None, address=None)
            )
            return "✓ business location cleared"
        geo_point = None
        lat = action.get("lat")
        lon = (
            action.get("long") if action.get("long") is not None else action.get("lon")
        )
        if lat is not None and lon is not None:
            try:
                geo_cls = getattr(tg_types, "InputGeoPoint", None)
                if geo_cls is None:
                    raise RuntimeError("InputGeoPoint unavailable on this client")
                geo_point = self._build_codex_tl_object(
                    geo_cls, lat=float(lat), long=float(lon)
                )
            except (TypeError, ValueError):
                geo_point = None
        await self.client(
            UpdateBusinessLocationRequest(geo_point=geo_point, address=address)
        )
        return f"✓ business location set: {address[:50]}"

    async def _tg_act_business_away_message_set(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        request_cls = self._get_codex_account_request_cls(
            "UpdateBusinessAwayMessageRequest"
        )
        message_cls = getattr(tg_types, "InputBusinessAwayMessage", None)
        if request_cls is None or message_cls is None:
            raise RuntimeError(
                "Not available in this Telegram client: business away message support"
            )
        try:
            shortcut_id = int(action.get("shortcut_id") or action.get("shortcut") or 0)
        except (TypeError, ValueError):
            raise RuntimeError("business away message shortcut_id must be integer")
        if not shortcut_id:
            raise RuntimeError("business away message requires shortcut_id")
        recipients = await self._build_codex_business_recipients(ctx, action)
        schedule = self._build_codex_business_away_schedule(action)
        offline_only = self._get_codex_bridge_bool_arg(action, "offline_only")
        message = self._build_codex_tl_object(
            message_cls,
            shortcut_id=shortcut_id,
            schedule=schedule,
            recipients=recipients,
            offline_only=offline_only,
        )
        await self.client(request_cls(message=message))
        return f"✓ business away message set: shortcut {shortcut_id}"

    async def _tg_act_business_away_message_clear(self, ctx) -> str:
        request_cls = self._get_codex_account_request_cls(
            "UpdateBusinessAwayMessageRequest"
        )
        if request_cls is None:
            raise RuntimeError(
                "Not available in this Telegram client: business away message support"
            )
        await self.client(request_cls(message=None))
        return "✓ business away message cleared"

    async def _tg_act_business_greeting_message_set(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        request_cls = self._get_codex_account_request_cls(
            "UpdateBusinessGreetingMessageRequest"
        )
        message_cls = getattr(tg_types, "InputBusinessGreetingMessage", None)
        if request_cls is None or message_cls is None:
            raise RuntimeError(
                "Not available in this Telegram client: business greeting message support"
            )
        try:
            shortcut_id = int(action.get("shortcut_id") or action.get("shortcut") or 0)
            no_activity_days = int(action.get("no_activity_days") or 7)
        except (TypeError, ValueError):
            raise RuntimeError(
                "business greeting shortcut_id/no_activity_days must be integer"
            )
        if not shortcut_id:
            raise RuntimeError("business greeting message requires shortcut_id")
        no_activity_days = max(1, min(no_activity_days, 365))
        recipients = await self._build_codex_business_recipients(ctx, action)
        message = self._build_codex_tl_object(
            message_cls,
            shortcut_id=shortcut_id,
            recipients=recipients,
            no_activity_days=no_activity_days,
        )
        await self.client(request_cls(message=message))
        return (
            f"✓ business greeting message set: shortcut {shortcut_id}, "
            f"{no_activity_days}d"
        )

    async def _tg_act_business_greeting_message_clear(self, ctx) -> str:
        request_cls = self._get_codex_account_request_cls(
            "UpdateBusinessGreetingMessageRequest"
        )
        if request_cls is None:
            raise RuntimeError(
                "Not available in this Telegram client: business greeting message support"
            )
        await self.client(request_cls(message=None))
        return "✓ business greeting message cleared"

    async def _tg_act_business_work_hours_set(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        request_cls = self._get_codex_account_request_cls(
            "UpdateBusinessWorkHoursRequest"
        )
        hours_cls = getattr(tg_types, "BusinessWorkHours", None)
        open_cls = getattr(tg_types, "BusinessWeeklyOpen", None)
        if request_cls is None or hours_cls is None or open_cls is None:
            raise RuntimeError(
                "Not available in this Telegram client: business work hours support"
            )
        raw_items = action.get("weekly_open") or action.get("hours") or []
        if not isinstance(raw_items, (list, tuple)) or not raw_items:
            raise RuntimeError("business work hours requires weekly_open list")
        weekly_open = []
        for item in raw_items[:64]:
            if not isinstance(item, dict):
                raise RuntimeError("weekly_open items must be objects")
            try:
                start_minute = int(item.get("start_minute", item.get("start")))
                end_minute = int(item.get("end_minute", item.get("end")))
            except (TypeError, ValueError):
                raise RuntimeError(
                    "weekly_open items require start_minute/end_minute integers"
                ) from None
            if not (0 <= start_minute < end_minute <= 7 * 24 * 60):
                raise RuntimeError(
                    "weekly_open minutes must satisfy 0 <= start < end <= 10080"
                )
            weekly_open.append(
                self._build_codex_tl_object(
                    open_cls, start_minute=start_minute, end_minute=end_minute
                )
            )
        timezone_id = str(action.get("timezone_id") or action.get("timezone") or "UTC")
        open_now = self._get_codex_bridge_bool_arg(action, "open_now")
        business_work_hours = self._build_codex_tl_object(
            hours_cls,
            timezone_id=timezone_id,
            weekly_open=weekly_open,
            open_now=open_now,
        )
        await self.client(request_cls(business_work_hours=business_work_hours))
        return f"✓ business work hours set: {timezone_id}, {len(weekly_open)} slot(s)"

    async def _tg_act_business_work_hours_clear(self, ctx) -> str:
        request_cls = self._get_codex_account_request_cls(
            "UpdateBusinessWorkHoursRequest"
        )
        if request_cls is None:
            raise RuntimeError(
                "Not available in this Telegram client: business work hours support"
            )
        await self.client(request_cls(business_work_hours=None))
        return "✓ business work hours cleared"

    async def _bridge_input_saved_star_gift(self, gift_id: str):
        chat_match = re.match(r"^(-\d+)_(\d+)$", gift_id)
        if chat_match:
            return tg_types.InputSavedStarGiftChat(
                peer=await self.client.get_input_entity(int(chat_match.group(1))),
                saved_id=int(chat_match.group(2)),
            )
        slug_match = re.match(r"^(?:https?://)?(?:www\.)?(?:t(?:elegram)?\.(?:org|me|dog)/(?:nft/|\+))([\w-]+)$", gift_id)
        if slug_match:
            return tg_types.InputSavedStarGiftSlug(slug=slug_match.group(1))
        try:
            return tg_types.InputSavedStarGiftUser(msg_id=int(gift_id))
        except ValueError:
            raise BridgeActionError(
                "INVALID_ARGUMENT", "gift_id must be the gift's message id, <chat_id>_<saved_id> or a t.me/nft link"
            )

    async def _tg_act_gift_upgrade(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        request_cls = getattr(getattr(tl_functions, "payments", None), "UpgradeStarGiftRequest", None)
        if request_cls is None or not hasattr(tg_types, "InputSavedStarGiftUser"):
            raise RuntimeError("Not available in this Telegram client: star gift upgrade")
        gift_id = str(
            action.get("gift_id") or action.get("owned_gift_id") or ""
        ).strip()
        if not gift_id:
            raise RuntimeError("gift_upgrade requires 'gift_id' (owned_gift_id)")
        keep_details = action.get("keep_details")
        if keep_details is None:
            keep_details = action.get("keep_original_details")
        stargift = await self._bridge_input_saved_star_gift(gift_id)
        try:
            await self.client(request_cls(
                stargift=stargift,
                keep_original_details=bool(keep_details) if keep_details is not None else None,
            ))
        except Exception as exc:
            if type(exc).__name__ == "PaymentRequiredError" or "PAYMENT_REQUIRED" in str(exc).upper():
                raise BridgeActionError(
                    "PAYMENT_REQUIRED",
                    "This upgrade is not prepaid and costs Telegram Stars; the bridge never spends Stars. "
                    "The owner can upgrade the gift in Telegram. Nothing was done.",
                )
            raise
        return f"✓ gift {gift_id} upgraded to unique"
