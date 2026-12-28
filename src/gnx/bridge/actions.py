"""Мост: описания и проверка действий."""

import re
import asyncio
import json
import contextlib
import inspect
import math
from datetime import datetime, timezone
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.utils import get_display_name, get_peer_id
from gnx.bridge.catalog import (
    BRIDGE_ACTION_METADATA,
    BRIDGE_ACTION_SCHEMAS,
    BRIDGE_PARAMETER_SCHEMAS,
    BridgeActionError,
    BridgeResult,
    CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES,
    _BRIDGE_EXPECTED_TL_ERRORS,
)
from ..base import _async_timeout
from gnx.bridge.results import MESSAGE_TEXT_CAP, clip_text


class BridgeActionsMixin:
    def _register_extra_bridge_actions(self) -> None:
        try:
            registry = type(self)._CODEX_TG_ACTION_DISPATCH
        except AttributeError:
            return
        extra = {
            "telegram_web_search": self.__class__._tg_act_web_search,
            "web.search": self.__class__._tg_act_web_search,
            "utility.web_search": self.__class__._tg_act_web_search,
            "telegram_web_fetch": self.__class__._tg_act_web_fetch,
            "telegram_ask_user": self.__class__._tg_act_ask_user,
            "session.ask_user": self.__class__._tg_act_ask_user,
            "web.fetch": self.__class__._tg_act_web_fetch,
            "utility.web_fetch": self.__class__._tg_act_web_fetch,
            "telegram_media_download": self.__class__._tg_act_media_download,
            "telegram_public_search": self.__class__._tg_act_public_search,
            "telegram_account_emoji_status_set": self.__class__._tg_act_account_emoji_status_set,
            "session.account.emoji_status.set": self.__class__._tg_act_account_emoji_status_set,
            "telegram_account_emoji_status_clear": self.__class__._tg_act_account_emoji_status_clear,
            "session.account.emoji_status.clear": self.__class__._tg_act_account_emoji_status_clear,
            "telegram_account_color_set": self.__class__._tg_act_account_color_set,
            "session.account.color.set": self.__class__._tg_act_account_color_set,
            "telegram_account_birthday_set": self.__class__._tg_act_account_birthday_set,
            "session.account.birthday.set": self.__class__._tg_act_account_birthday_set,
            "telegram_account_birthday_clear": self.__class__._tg_act_account_birthday_clear,
            "session.account.birthday.clear": self.__class__._tg_act_account_birthday_clear,
            "telegram_account_personal_channel_set": self.__class__._tg_act_account_personal_channel_set,
            "session.account.personal_channel.set": self.__class__._tg_act_account_personal_channel_set,
            "telegram_stickerset_install": self.__class__._tg_act_stickerset_install,
            "session.stickerset.install": self.__class__._tg_act_stickerset_install,
            "telegram_stickerset_uninstall": self.__class__._tg_act_stickerset_uninstall,
            "session.stickerset.uninstall": self.__class__._tg_act_stickerset_uninstall,
            "telegram_default_reaction_set": self.__class__._tg_act_default_reaction_set,
            "session.default_reaction.set": self.__class__._tg_act_default_reaction_set,
            "telegram_user_photos_get": self.__class__._tg_act_user_photos_get,
            "session.user.photos": self.__class__._tg_act_user_photos_get,
            "telegram_message_history_get": self.__class__._tg_act_message_history_get,
            "session.message.history": self.__class__._tg_act_message_history_get,
            "telegram_profile_photo_set": self.__class__._tg_act_profile_photo_set,
            "session.self.profile_photo.set": self.__class__._tg_act_profile_photo_set,
            "session.account.profile_photo.set": self.__class__._tg_act_profile_photo_set,
            "telegram_profile_photo_remove": self.__class__._tg_act_profile_photo_remove,
            "session.self.profile_photo.remove": self.__class__._tg_act_profile_photo_remove,
            "session.account.profile_photo.remove": self.__class__._tg_act_profile_photo_remove,
            "telegram_scheduled_list": self.__class__._tg_act_scheduled_list,
            "session.scheduled.list": self.__class__._tg_act_scheduled_list,
            "telegram_scheduled_delete": self.__class__._tg_act_scheduled_delete,
            "session.scheduled.delete": self.__class__._tg_act_scheduled_delete,
            "telegram_scheduled_send_now": self.__class__._tg_act_scheduled_send_now,
            "session.scheduled.send_now": self.__class__._tg_act_scheduled_send_now,
            "telegram_story_list": self.__class__._tg_act_story_list,
            "session.story.list": self.__class__._tg_act_story_list,
            "telegram_story_view": self.__class__._tg_act_story_view,
            "session.story.view": self.__class__._tg_act_story_view,
            "session.story.read": self.__class__._tg_act_story_view,
            "telegram_story_send": self.__class__._tg_act_story_send,
            "session.story.send": self.__class__._tg_act_story_send,
            "session.story.post": self.__class__._tg_act_story_send,
            "session.stories.post": self.__class__._tg_act_story_send,
            "telegram_story_delete": self.__class__._tg_act_story_delete,
            "session.story.delete": self.__class__._tg_act_story_delete,
            "session.stories.delete": self.__class__._tg_act_story_delete,
            "telegram_gifts_available": self.__class__._tg_act_gifts_available,
            "session.gifts.available": self.__class__._tg_act_gifts_available,
            "session.stargifts.catalog": self.__class__._tg_act_gifts_available,
            "telegram_saved_gifts": self.__class__._tg_act_saved_gifts,
            "session.gifts.saved": self.__class__._tg_act_saved_gifts,
            "session.gifts.list": self.__class__._tg_act_saved_gifts,
            "telegram_business_intro_set": self.__class__._tg_act_business_intro_set,
            "session.business.intro.set": self.__class__._tg_act_business_intro_set,
            "telegram_business_location_set": self.__class__._tg_act_business_location_set,
            "session.business.location.set": self.__class__._tg_act_business_location_set,
            "telegram_business_away_message_set": self.__class__._tg_act_business_away_message_set,
            "session.business.away_message.set": self.__class__._tg_act_business_away_message_set,
            "telegram_business_away_message_clear": self.__class__._tg_act_business_away_message_clear,
            "session.business.away_message.clear": self.__class__._tg_act_business_away_message_clear,
            "telegram_business_greeting_message_set": self.__class__._tg_act_business_greeting_message_set,
            "session.business.greeting_message.set": self.__class__._tg_act_business_greeting_message_set,
            "telegram_business_greeting_message_clear": self.__class__._tg_act_business_greeting_message_clear,
            "session.business.greeting_message.clear": self.__class__._tg_act_business_greeting_message_clear,
            "telegram_business_work_hours_set": self.__class__._tg_act_business_work_hours_set,
            "session.business.work_hours.set": self.__class__._tg_act_business_work_hours_set,
            "telegram_business_work_hours_clear": self.__class__._tg_act_business_work_hours_clear,
            "session.business.work_hours.clear": self.__class__._tg_act_business_work_hours_clear,
            "telegram_dialogs_search": self.__class__._tg_act_dialogs_search,
            "session.dialogs.search": self.__class__._tg_act_dialogs_search,
            "session.contacts.search": self.__class__._tg_act_dialogs_search,
            "telegram_blocked_list": self.__class__._tg_act_blocked_list,
            "session.blocked.list": self.__class__._tg_act_blocked_list,
            "session.account.blocked.list": self.__class__._tg_act_blocked_list,
            "telegram_top_peers_list": self.__class__._tg_act_top_peers_list,
            "session.top_peers.list": self.__class__._tg_act_top_peers_list,
            "session.peers.top": self.__class__._tg_act_top_peers_list,
            "telegram_resolve_phone": self.__class__._tg_act_resolve_phone,
            "session.user.resolve_phone": self.__class__._tg_act_resolve_phone,
            "session.contacts.resolve_phone": self.__class__._tg_act_resolve_phone,
            "telegram_gif_list": self.__class__._tg_act_gif_list,
            "session.gif.list": self.__class__._tg_act_gif_list,
            "session.gifs.saved": self.__class__._tg_act_gif_list,
            "telegram_gif_save": self.__class__._tg_act_gif_save,
            "session.gif.save": self.__class__._tg_act_gif_save,
            "telegram_gif_unsave": self.__class__._tg_act_gif_unsave,
            "session.gif.unsave": self.__class__._tg_act_gif_unsave,
            "session.gif.remove": self.__class__._tg_act_gif_unsave,
            "telegram_sticker_recent_list": self.__class__._tg_act_sticker_recent_list,
            "session.sticker.recent.list": self.__class__._tg_act_sticker_recent_list,
            "session.stickers.recent": self.__class__._tg_act_sticker_recent_list,
            "telegram_sticker_packs_list": (self.__class__._tg_act_sticker_packs_list),
            "session.stickers.my_packs": (self.__class__._tg_act_sticker_packs_list),
            "session.stickers.list": self.__class__._tg_act_sticker_packs_list,
            "session.sticker.packs": self.__class__._tg_act_sticker_packs_list,
            "telegram_emoji_packs_list": self.__class__._tg_act_emoji_packs_list,
            "session.emoji.packs.list": self.__class__._tg_act_emoji_packs_list,
            "session.emoji.list": self.__class__._tg_act_emoji_packs_list,
            "session.premium.emojis": self.__class__._tg_act_emoji_packs_list,
            "session.tgp.list": self.__class__._tg_act_emoji_packs_list,
            "telegram_emoji_packs_send": self.__class__._tg_act_emoji_packs_send,
            "session.emoji.packs.send": self.__class__._tg_act_emoji_packs_send,
            "session.emoji.send": self.__class__._tg_act_emoji_packs_send,
            "session.tgp.send": self.__class__._tg_act_emoji_packs_send,
            "session.tgp": self.__class__._tg_act_emoji_packs_send,
            "telegram_emoji_packs_add": self.__class__._tg_act_emoji_packs_add,
            "session.emoji.packs.add": self.__class__._tg_act_emoji_packs_add,
            "session.emoji.add": self.__class__._tg_act_emoji_packs_add,
            "session.tgp.add": self.__class__._tg_act_emoji_packs_add,
            "telegram_emoji_packs_remove": self.__class__._tg_act_emoji_packs_remove,
            "session.emoji.packs.remove": self.__class__._tg_act_emoji_packs_remove,
            "session.emoji.remove": self.__class__._tg_act_emoji_packs_remove,
            "session.emoji.packs.delete": self.__class__._tg_act_emoji_packs_remove,
            "session.tgp.del": self.__class__._tg_act_emoji_packs_remove,
            "telegram_emoji_packs_clear": self.__class__._tg_act_emoji_packs_clear,
            "session.emoji.packs.clear": self.__class__._tg_act_emoji_packs_clear,
            "session.tgp.clear": self.__class__._tg_act_emoji_packs_clear,
            "telegram_sticker_recent_clear": self.__class__._tg_act_sticker_recent_clear,
            "session.sticker.recent.clear": self.__class__._tg_act_sticker_recent_clear,
            "telegram_folder_create": self.__class__._tg_act_folder_create,
            "session.folder.create": self.__class__._tg_act_folder_create,
            "session.dialog.folder.create": self.__class__._tg_act_folder_create,
            "telegram_folder_delete": self.__class__._tg_act_folder_delete,
            "session.folder.delete": self.__class__._tg_act_folder_delete,
            "session.dialog.folder.delete": self.__class__._tg_act_folder_delete,
            "telegram_inline_query": self.__class__._tg_act_inline_query,
            "session.inline.query": self.__class__._tg_act_inline_query,
            "session.bot.inline_query": self.__class__._tg_act_inline_query,
            "telegram_permissions_get": self.__class__._tg_act_permissions_get,
            "session.member.permissions": self.__class__._tg_act_permissions_get,
            "session.chat.permissions.get": self.__class__._tg_act_permissions_get,
            "telegram_drafts_list": self.__class__._tg_act_drafts_list,
            "session.drafts.list": self.__class__._tg_act_drafts_list,
            "session.draft.list": self.__class__._tg_act_drafts_list,
            "telegram_gift_upgrade": self.__class__._tg_act_gift_upgrade,
            "session.gift.upgrade": self.__class__._tg_act_gift_upgrade,
            "session.stargift.upgrade": self.__class__._tg_act_gift_upgrade,
            "telegram_poll_results": self.__class__._tg_act_poll_results,
            "session.poll.results": self.__class__._tg_act_poll_results,
            "session.poll.result": self.__class__._tg_act_poll_results,
            "telegram_sticker_send_by_pack": (
                self.__class__._tg_act_sticker_send_by_pack
            ),
            "session.sticker.send_by_pack": (
                self.__class__._tg_act_sticker_send_by_pack
            ),
            "session.stickers.send_by_pack": (
                self.__class__._tg_act_sticker_send_by_pack
            ),
            "telegram_agent_tool_help": self.__class__._tg_act_agent_tool_help,
            "utility.tool_help": self.__class__._tg_act_agent_tool_help,
            "telegram_agent_tools_list": self.__class__._tg_act_agent_tools_list,
            "utility.list_tools": self.__class__._tg_act_agent_tools_list,
            "telegram_agent_thinking_note": self.__class__._tg_act_agent_thinking_note,
            "thinking.note": self.__class__._tg_act_agent_thinking_note,
            "telegram_skill_list": self.__class__._tg_act_skill_list,
            "session.skill.list": self.__class__._tg_act_skill_list,
            "session.skills.list": self.__class__._tg_act_skill_list,
            "telegram_skill_create": self.__class__._tg_act_skill_create,
            "session.skill.create": self.__class__._tg_act_skill_create,
            "session.skill.add": self.__class__._tg_act_skill_create,
            "session.skill.save": self.__class__._tg_act_skill_create,
            "telegram_skill_get": self.__class__._tg_act_skill_get,
            "session.skill.get": self.__class__._tg_act_skill_get,
            "session.skill.show": self.__class__._tg_act_skill_get,
            "telegram_skill_delete": self.__class__._tg_act_skill_delete,
            "session.skill.delete": self.__class__._tg_act_skill_delete,
            "session.skill.remove": self.__class__._tg_act_skill_delete,
            "session.skill.del": self.__class__._tg_act_skill_delete,
            "telegram_skill_clear": self.__class__._tg_act_skill_clear,
            "session.skill.clear": self.__class__._tg_act_skill_clear,
            "telegram_memory_search": self.__class__._tg_act_memory_search,
            "session.memory.search": self.__class__._tg_act_memory_search,
            "session.themes.search": self.__class__._tg_act_memory_search,
        }
        for key, handler in extra.items():
            registry.setdefault(key, handler)

        self._bridge_specs_cache = None

    def _bridge_resolve_emoji_id(self, value) -> int | None:
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            text = str(value).strip()
            m = re.search(r"\d+", text)
            if m:
                try:
                    return int(m.group(0))
                except ValueError:
                    return None
            return None

    async def _bridge_resolve_peer_arg(
        self,
        ctx,
        *,
        keys=("user", "target", "channel", "peer"),
        fallback_to_target=True,
        allow_current_chat=True,
    ):
        action = getattr(ctx, "action", {}) or {}
        current_chat_id = getattr(ctx, "current_chat_id", None)
        raw_value = ""
        for key in keys:
            value = str(action.get(key) or "").strip()
            if value:
                raw_value = value
                break
        if not raw_value:
            if fallback_to_target:
                peer = getattr(ctx, "target_peer", None)
                if peer is not None:
                    return peer
            raise RuntimeError(
                "this action requires a peer reference (user/target/channel)"
            )
        normalized = re.sub(r"\s+", "_", raw_value.strip().lower())
        if normalized in getattr(self, "_BRIDGE_PLACEHOLDER_USERNAMES", ()):
            ref = (
                getattr(ctx, "reply_user_ref", "")
                or self._get_codex_reply_user_ref(None, chat_id=current_chat_id)
                or ""
            ).strip()
            if ref:
                return await self.client.get_input_entity(ref)
            raise RuntimeError(
                f"'{raw_value}' является шаблонным плейсхолдером. "
                "Укажите реальный @username, числовой user_id или 'reply_user'."
            )
        if normalized in self._BRIDGE_REPLY_ALIASES:
            ref = (
                getattr(ctx, "reply_user_ref", "")
                or self._get_codex_reply_user_ref(None, chat_id=current_chat_id)
                or ""
            )
            ref = str(ref).strip()
            if not ref:
                raise RuntimeError(
                    "reply_user is unavailable (no reply context for this turn)"
                )
            return await self.client.get_input_entity(ref)
        if normalized in self._BRIDGE_ME_ALIASES:
            return await self.client.get_input_entity("me")
        if allow_current_chat and normalized in self._BRIDGE_CURRENT_CHAT_ALIASES:
            if current_chat_id is None:
                raise RuntimeError("current_chat is not available outside a chat")
            return await self.client.get_input_entity(current_chat_id)
        user_id_from_link = self._extract_codex_user_id_from_link(raw_value)
        if user_id_from_link:
            try:
                return await self.client.get_input_entity(user_id_from_link)
            except Exception:
                if current_chat_id:
                    with contextlib.suppress(Exception):
                        async for participant in self.client.iter_participants(current_chat_id, limit=300):
                            if getattr(participant, "id", None) == user_id_from_link:
                                return await self.client.get_input_entity(participant)
        if re.fullmatch(r"-?\d+", raw_value):
            target_id = int(raw_value)
            try:
                return await self.client.get_input_entity(target_id)
            except Exception:
                if current_chat_id and target_id > 0:
                    with contextlib.suppress(Exception):
                        async for participant in self.client.iter_participants(current_chat_id, limit=300):
                            if getattr(participant, "id", None) == target_id:
                                return await self.client.get_input_entity(participant)
        try:
            entity, _label, _is_current = await self._resolve_codex_telegram_target(
                current_chat_id or 0,
                raw_value,
                reply_user_ref=getattr(ctx, "reply_user_ref", "") or "",
            )
        except Exception as exc:
            raise RuntimeError(f"cannot resolve peer reference '{raw_value}': {exc}")
        return entity

    async def _build_codex_business_recipients(self, ctx, action: dict):
        recipients_cls = getattr(tg_types, "InputBusinessRecipients", None)
        if recipients_cls is None:
            raise RuntimeError("InputBusinessRecipients unavailable on this client")
        bool_fields = (
            "existing_chats",
            "new_chats",
            "contacts",
            "non_contacts",
            "exclude_selected",
        )
        kwargs = {}
        explicit = False
        for field_name in bool_fields:
            value = self._get_codex_bridge_bool_arg(action, field_name)
            if value is not None:
                kwargs[field_name] = value
                explicit = True
        users_raw = action.get("users") or action.get("recipients")
        if users_raw:
            users = await self._resolve_codex_bridge_users(
                users_raw,
                target=getattr(ctx, "target_peer", None),
                limit=50,
                reply_user_ref=getattr(ctx, "reply_user_ref", None),
            )
            input_users = []
            for user in users:
                with contextlib.suppress(Exception):
                    input_users.append(await self.client.get_input_entity(user))
            if input_users:
                kwargs["users"] = input_users
                explicit = True
        if not explicit:
            kwargs.update(
                existing_chats=True,
                new_chats=True,
                contacts=True,
                non_contacts=True,
            )
        return self._build_codex_tl_object(recipients_cls, **kwargs)

    def _build_codex_business_away_schedule(self, action: dict):
        mode = str(action.get("schedule") or action.get("mode") or "always").lower()
        if mode in {"outside_work_hours", "outside", "work_hours"}:
            cls = getattr(tg_types, "BusinessAwayMessageScheduleOutsideWorkHours", None)
            if cls is None:
                raise RuntimeError(
                    "BusinessAwayMessageScheduleOutsideWorkHours unavailable"
                )
            return cls()
        if mode in {"custom", "range", "period"}:
            cls = getattr(tg_types, "BusinessAwayMessageScheduleCustom", None)
            if cls is None:
                raise RuntimeError("BusinessAwayMessageScheduleCustom unavailable")
            start_raw = action.get("start_date") or action.get("from")
            end_raw = action.get("end_date") or action.get("until")
            if not start_raw or not end_raw:
                raise RuntimeError("custom away schedule requires start_date and end_date")
            start_ts = self._resolve_codex_bridge_expire_date(start_raw)
            end_ts = self._resolve_codex_bridge_expire_date(end_raw)
            return self._build_codex_tl_object(
                cls,
                start_date=datetime.fromtimestamp(int(start_ts), tz=timezone.utc),
                end_date=datetime.fromtimestamp(int(end_ts), tz=timezone.utc),
            )
        cls = getattr(tg_types, "BusinessAwayMessageScheduleAlways", None)
        if cls is None:
            raise RuntimeError("BusinessAwayMessageScheduleAlways unavailable")
        return cls()

    async def _bridge_sticker_set_search(self, ctx, action, query) -> str:
        q = str(query or "").strip()
        if not q:
            m = re.search(
                r"(?:стикер\w*|sticker[s]?)\s+([\w\u0400-\u04ff]+)",
                str(getattr(ctx, "request_text", "") or ""),
                re.IGNORECASE,
            )
            q = m.group(1) if m else ""
        req_cls = getattr(tl_functions.messages, "SearchStickerSetsRequest", None)
        if req_cls is None:
            return "sticker search: this build has no SearchStickerSets support"
        try:
            res = await self._call_codex_tl_request(
                req_cls, q=q, exclude_featured=False, hash=0
            )
        except Exception as exc:
            return f"sticker search '{q[:40]}': {type(exc).__name__}: {exc}"
        covered = list(getattr(res, "sets", None) or [])
        if not covered:
            return f"sticker search '{q[:40]}': no matching packs"

        def _covers(c):
            docs = []
            cov = getattr(c, "cover", None)
            if cov is not None:
                docs.append(cov)
            docs.extend(getattr(c, "covers", None) or [])
            return docs

        dest_keys = ("deliver_target", "send_to", "deliver_to", "forward_to", "target")
        wants_send = self._inline_query_sends(action)
        dest_ref = ""
        for key in dest_keys if wants_send else ():
            val = str(action.get(key) or "").strip()
            if val:
                dest_ref = val
                break
        if wants_send:
            doc = None
            picked = covered[0]
            for c in covered:
                cs = _covers(c)
                if cs:
                    doc, picked = cs[0], c
                    break
            if doc is None:
                try:
                    gss = getattr(tl_functions.messages, "GetStickerSetRequest", None)
                    set_in = getattr(covered[0], "set", None)
                    if gss is not None and set_in is not None:
                        input_set = tg_types.InputStickerSetID(
                            id=set_in.id, access_hash=set_in.access_hash
                        )
                        full = await self._call_codex_tl_request(
                            gss, stickerset=input_set, hash=0
                        )
                        docs = list(getattr(full, "documents", None) or [])
                        doc = docs[0] if docs else None
                except _BRIDGE_EXPECTED_TL_ERRORS:
                    doc = None
            if doc is None:
                return f"sticker search '{q[:40]}': found packs but no sendable sticker"
            if dest_ref:
                dest_peer = await self._bridge_resolve_peer_arg(
                    ctx, keys=dest_keys, allow_current_chat=True
                )
            else:
                dest_peer = getattr(ctx, "current_chat_id", None)
            if dest_peer is None:
                return "sticker send needs a target chat (no current chat)"
            try:
                await self.client.send_file(
                    dest_peer, doc, silent=bool(action.get("silent"))
                )
            except Exception as exc:
                return f"sticker send failed: {type(exc).__name__}: {exc}"
            title = getattr(getattr(picked, "set", None), "title", None) or q
            return f"✓ sent a sticker from pack «{title}» (matched '{q[:40]}')"
        lines = [f"sticker packs for '{q[:40]}': {len(covered)} found"]
        for c in covered[:10]:
            s = getattr(c, "set", None)
            if s is None:
                continue
            title = getattr(s, "title", None) or "-"
            short = getattr(s, "short_name", None) or ""
            cnt = getattr(s, "count", None)
            suffix = f" · {cnt} stickers" if cnt else ""
            link = f" · t.me/addstickers/{short}" if short else ""
            lines.append(f"  • {title}{suffix}{link}")
        return "\n".join(lines)

    @staticmethod
    def _bridge_poll_text(value) -> str:
        if value is None:
            return ""
        inner = getattr(value, "text", None)
        return str(inner if inner is not None else value)

    @staticmethod
    def _bridge_poll_text_in(value):
        if not isinstance(value, str):
            return value
        try:
            hint = str(inspect.signature(tg_types.PollAnswer.__init__).parameters["text"].annotation)
        except (TypeError, ValueError, KeyError):
            hint = ""
        if "TextWithEntities" in hint and hasattr(tg_types, "TextWithEntities"):
            return tg_types.TextWithEntities(text=value, entities=[])
        return value

    @staticmethod
    def _bridge_new_poll(**fields):
        try:
            params = inspect.signature(tg_types.Poll.__init__).parameters
        except (TypeError, ValueError):
            return tg_types.Poll(**fields)
        if "hash" in params:
            fields.setdefault("hash", 0)
        return tg_types.Poll(**{key: value for key, value in fields.items() if key in params})

    def _bridge_action_specs(self) -> dict:
        cache = getattr(self, "_bridge_specs_cache", None)
        if cache is not None:
            return cache
        dispatch = type(self)._CODEX_TG_ACTION_DISPATCH
        specs = {}
        for canonical, metadata in BRIDGE_ACTION_METADATA.items():
            if canonical not in dispatch:
                continue
            spec = dict(metadata)
            properties = {
                key: dict(BRIDGE_PARAMETER_SCHEMAS.get(key, {}))
                for key in spec.pop("parameters")
            }
            spec["input_schema"] = {
                "type": "object",
                "properties": properties,
                "additionalProperties": True,
            }
            override = BRIDGE_ACTION_SCHEMAS.get(canonical, {})
            properties.update(override.get("properties", {}))
            spec["input_schema"]["required"] = override.get("required", [])
            spec["description"] = override.get("description", spec["description"])
            spec["examples"] = override.get("examples", [])
            spec["result"] = override.get(
                "result",
                "Observation: ok=true/false/null, status, data, error, result_text. "
                "ok=null means the legacy handler returned text without verified status.",
            )
            specs[canonical] = spec
        self._bridge_specs_cache = specs
        return specs

    def _bridge_validate_action(self, action_name: str, action: dict):
        spec = self._bridge_action_specs().get(action_name)
        if not spec:
            raise BridgeActionError("UNKNOWN_ACTION", "Unknown Telegram bridge action")
        schema = spec["input_schema"]
        for key in schema.get("required", []):
            if action.get(key) in (None, "", []):
                raise BridgeActionError("INVALID_ARGUMENT", f"{spec['name']} requires {key}")
        checks = {
            "string": lambda v: isinstance(v, str),
            "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
            "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
            "boolean": lambda v: isinstance(v, bool),
            "array": lambda v: isinstance(v, list),
            "object": lambda v: isinstance(v, dict),
        }
        for key, rule in BRIDGE_ACTION_SCHEMAS.get(action_name, {}).get("properties", {}).items():
            value = action.get(key)
            if value is None:
                continue
            kinds = rule.get("type", [])
            kinds = [kinds] if isinstance(kinds, str) else kinds
            if kinds and not any(checks[kind](value) for kind in kinds):
                raise BridgeActionError("INVALID_ARGUMENT", f"{key}: expected {' or '.join(kinds)}")
            if isinstance(value, list) and not rule.get("minItems", 0) <= len(value) <= rule.get("maxItems", math.inf):
                raise BridgeActionError("INVALID_ARGUMENT", f"{key}: unsupported number of items")
            if isinstance(value, list) and rule.get("items", {}).get("type"):
                item_kind = rule["items"]["type"]
                for index, item in enumerate(value):
                    if not checks[item_kind](item):
                        raise BridgeActionError("INVALID_ARGUMENT", f"{key}[{index}]: expected {item_kind}")
                    if item_kind in {"integer", "number"} and not rule["items"].get("minimum", -math.inf) <= item <= rule["items"].get("maximum", math.inf):
                        raise BridgeActionError("INVALID_ARGUMENT", f"{key}[{index}]: outside the supported range")
            if "enum" in rule and value not in rule["enum"]:
                raise BridgeActionError("INVALID_ARGUMENT", f"{key}: expected one of {rule['enum']}")
            if isinstance(value, str) and len(value) > rule.get("maxLength", math.inf):
                raise BridgeActionError("INPUT_TOO_LARGE", f"{key} exceeds {rule['maxLength']} characters")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if value < rule.get("minimum", -math.inf) or value > rule.get("maximum", math.inf):
                    raise BridgeActionError("INVALID_ARGUMENT", f"{key} is outside the supported range")

    @staticmethod
    def _bridge_call_sender_id(call):
        uid = getattr(getattr(call, "from_user", None), "id", None)
        if uid is not None:
            return uid
        uid = getattr(call, "sender_id", None)
        if uid is not None:
            return uid
        orig = getattr(call, "original_call", None)
        uid = getattr(orig, "sender_id", None)
        if uid is not None:
            return uid
        uid = getattr(getattr(orig, "query", None), "user_id", None)
        if uid is not None:
            return uid
        return getattr(getattr(call, "message", None), "sender_id", None)

    def _bridge_is_owner(self, user_id) -> bool:
        if user_id is None:
            return False
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return False

        owner_id = getattr(self, "tg_id", None) or getattr(getattr(self, "me", None), "id", None)
        try:
            if owner_id is not None and uid == int(owner_id):
                return True
        except (TypeError, ValueError):
            pass

        try:
            sec = getattr(getattr(getattr(self, "client", None), "dispatcher", None), "security", None)
            if sec and hasattr(sec, "owner") and uid in sec.owner:
                return True
        except Exception:
            pass

        try:
            db_owners = self._db.get("heroku.security", "owner", [])
            if db_owners and uid in db_owners:
                return True
        except Exception:
            pass

        return False

    def _bridge_error_observation(self, action_name: str, exc: Exception) -> dict:
        code = getattr(exc, "code", "")
        message = str(exc) or type(exc).__name__
        if not code:
            upper = f"{type(exc).__name__} {message}".upper()
            if "FLOOD" in upper or "RATE LIMIT" in upper:
                code = "RATE_LIMITED"
            elif "ADMIN" in upper:
                code = "ADMIN_REQUIRED"
            elif "SCAMDETECTION" in upper or "FORBIDDEN CONSTRUCTOR" in upper:
                code = "UNSUPPORTED_BY_RUNTIME"
            elif isinstance(exc, (asyncio.TimeoutError, ConnectionError, OSError)):
                code = "OUTCOME_UNKNOWN"
            else:
                code = "ACTION_FAILED"
        return {
            "ok": False,
            "status": "unknown" if code == "OUTCOME_UNKNOWN" else "error",
            "type": "telegram_bridge",
            "action": self._normalize_codex_tg_action_name(action_name),
            "data": {},
            "error": {"code": code, "message": message[:1200]},
            "retryable": False,
            "instruction": "Inspect the error. Do not repeat a write whose outcome is unknown. Ask for missing information or use utility.tool_help to correct arguments.",
        }

    def _bridge_result_with_messages(self, text: str, matches: list):
        records = self._bridge_message_records(matches, limit=len(matches))
        return BridgeResult(text, data={"messages": records, "returned_count": len(records)})

    def _bridge_message_records(self, matches: list, limit: int = CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES) -> list:
        records = []
        for item in matches[:limit]:
            message = item.get("message")
            peer = item.get("peer") or getattr(message, "peer_id", None)
            chat_id = None
            with contextlib.suppress(TypeError, ValueError, AttributeError):
                chat_id = int(get_peer_id(peer))
            date = getattr(message, "date", None)
            mid = getattr(message, "id", None)
            views = self._rich_media_views(message)
            shown = views[0] if views else message
            cut = self._rich_has_media(message) and bool(getattr(message.rich_message, "part", False))

            def describe(info):
                return None if info is None else {
                    "name": getattr(info, "name", None), "size": getattr(info, "size", None),
                    "mime_type": getattr(info, "mime_type", None), "extension": getattr(info, "ext", None),
                }

            file_data = describe(getattr(shown, "file", None))
            link = None
            if chat_id is not None and chat_id <= -1000000000000 and mid:
                link = f"https://t.me/c/{-chat_id - 1000000000000}/{mid}"
            sender = getattr(message, "sender", None) or item.get("sender")
            sender_id = getattr(message, "sender_id", None)
            sender_username = getattr(sender, "username", None) if sender else None
            sender_name = get_display_name(sender) if sender else None
            sender_link = self._get_codex_user_link(sender or sender_id, username=sender_username)
            records.append({
                "chat_id": chat_id, "message_id": mid,
                "sender_id": sender_id,
                "sender_name": sender_name,
                "sender_username": sender_username,
                "sender_link": sender_link,
                "date": date.isoformat() if isinstance(date, datetime) else None,
                "text": clip_text(str(item.get("text") or getattr(message, "raw_text", None)
                                      or getattr(message, "message", None) or ""), MESSAGE_TEXT_CAP),
                "file": file_data, "has_media": bool(getattr(message, "media", None)) or self._rich_has_media(message),
                "downloadable": cut or bool(getattr(shown, "document", None) or getattr(shown, "photo", None)),
                "grouped_id": getattr(message, "grouped_id", None),
                "reply_to_message_id": getattr(message, "reply_to_msg_id", None),
                "protected_content": bool(getattr(message, "noforwards", False) or getattr(peer, "noforwards", False)),
                "link": link,
            })
            if hasattr(self, "_extract_message_buttons"):
                btns = self._extract_message_buttons(message)
                if btns:
                    records[-1]["buttons"] = btns
            if views:
                records[-1]["rich_attachments"] = [describe(view.file) for view in views[:self._RICH_MEDIA_MAX]]
        return records

    def _bridge_tool_catalog(self, query: str = "", offset: int = 0, limit: int = 30) -> dict:
        allowed = self._get_codex_tg_allowed_actions()
        words = str(query or "").lower().split()
        items = []
        for canonical, spec in self._bridge_action_specs().items():
            if canonical not in allowed:
                continue
            haystack = f"{spec['name']} {canonical} {spec['description']} {' '.join(spec['input_schema']['properties'])}".lower()
            if words and not all(word in haystack for word in words):
                continue
            items.append({"name": spec["name"], "description": spec["description"], "effect": spec["effect"]})
        items.sort(key=lambda item: (self._BRIDGE_CATALOG_PIN.get(item["name"], 99), item["name"]))
        offset = max(0, int(offset))
        limit = max(1, min(int(limit), 50))
        return {"tools": items[offset:offset + limit], "total": len(items), "next_offset": offset + limit if offset + limit < len(items) else None}

    def _bridge_suggest_actions(self, raw_name: str, limit: int = 3) -> list:
        import difflib

        def words(name):
            return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.split(r"[._\-\s]+", str(name).lower()) if w}

        want = words(raw_name) - {"session", "telegram", "tg"}
        if not want:
            return []
        allowed = self._get_codex_tg_allowed_actions()
        scored = []
        for canonical, spec in self._bridge_action_specs().items():
            if canonical not in allowed:
                continue
            name = str(spec.get("name") or canonical)
            common = len(want & words(name))
            if not common:
                continue
            ratio = difflib.SequenceMatcher(None, str(raw_name).lower(), name.lower()).ratio()
            scored.append((common + ratio, name))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [name for _, name in scored[:limit]]

    @staticmethod
    def _bridge_strip_picture_bytes(observation) -> bool:
        data = observation.get("data") if isinstance(observation, dict) else None
        images = data.get("images") if isinstance(data, dict) else None
        if not (isinstance(images, list) and any(isinstance(image, dict) and "data" in image for image in images)):
            return False
        observation["data"] = {**data, "images": [{k: v for k, v in image.items() if k != "data"} if isinstance(image, dict)
                                                  else image for image in images]}
        return True

    async def _bridge_native_call(self, chat_id, payload, action, status_entity=None):
        try:
            prepared = self._extract_codex_telegram_action(json.dumps(action, ensure_ascii=False), prompt_text=str(payload.get("text") or ""))
            if not prepared:
                hint = self._bridge_suggest_actions(str(action.get("action") or action.get("name") or ""))
                raise BridgeActionError(
                    "UNKNOWN_ACTION",
                    ("Unknown Telegram action. Did you mean: " + ", ".join(hint) + "? Otherwise use utility.list_tools")
                    if hint else "Unknown Telegram action; use utility.list_tools",
                )
            prepared = self._attach_codex_telegram_action_runtime_context(
                chat_id, prepared, request_text=str(payload.get("text") or ""),
                reply_context=payload.get("reply_context") or {},
                source_message_id=int(payload.get("source_message_id") or 0),
                topic_id=int(payload.get("topic_id") or 0),
            )
            if prepared.get("path") or prepared.get("paths") or prepared.get("file"):
                workspace = self._get_chat_workspace(chat_id, "gemini")
                prepared = await utils.run_sync(self._prepare_codex_telegram_action_files, workspace, prepared)
            prepared["_disable_followup"] = True
            name = prepared["action"]
            result = await self._execute_codex_telegram_action(
                chat_id, prepared, reply_to_source=int((payload.get("reply_context") or {}).get("message_id") or payload.get("source_message_id") or 0) or None,
                status_entity=status_entity,
                user_request_text=self._bridge_user_request(payload),
            )
            observation = self._build_codex_tg_agent_observation(name, prepared, result)
        except Exception as exc:
            return self._bridge_error_observation(str(action.get("action") or ""), exc)
        if self._bridge_strip_picture_bytes(observation):
            observation["images_note"] = ("The attached pictures can't be shown to you through a tool result. If you "
                                          "need to see them, ask the owner to send them with their next command.")
        self._remember_bridge_observation(chat_id, observation)
        return observation

    @staticmethod
    def _bridge_message_filter(name: str):
        filters = {
            "": "InputMessagesFilterEmpty", "all": "InputMessagesFilterEmpty",
            "photo": "InputMessagesFilterPhotos", "video": "InputMessagesFilterVideo",
            "file": "InputMessagesFilterDocument", "document": "InputMessagesFilterDocument",
            "music": "InputMessagesFilterMusic", "voice": "InputMessagesFilterVoice",
            "gif": "InputMessagesFilterGif", "round_video": "InputMessagesFilterRoundVideo",
            "url": "InputMessagesFilterUrl", "pinned": "InputMessagesFilterPinned",
        }
        key = str(name or "").strip().lower()
        if key not in filters:
            raise BridgeActionError("INVALID_ARGUMENT", f"Unknown message filter: {key}")
        return getattr(tg_types, filters[key])()

    async def _bridge_dialog_page(self, action: dict) -> str:
        query = " ".join(str(action.get("query") or "").split()).casefold()
        limit = max(1, min(int(action.get("limit") or 40), 100))
        offset = max(0, int(action.get("offset") or 0))
        scan_limit = max(limit, min(int(action.get("scan_limit") or 500), 5000))
        kwargs = {"limit": offset + scan_limit + 1}
        if action.get("archived") is not None:
            kwargs["archived"] = bool(action["archived"])
        records, errors = [], []
        scanned = 0
        next_offset = None
        try:
            async with _async_timeout(60):
                async for dialog in self.client.iter_dialogs(**kwargs):
                    scanned += 1
                    if scanned <= offset:
                        continue
                    if scanned > offset + scan_limit:
                        next_offset = scanned - 1
                        break
                    entity = dialog.entity
                    title = str(getattr(dialog, "name", None) or get_display_name(entity) or "")
                    username = str(getattr(entity, "username", None) or "")
                    haystack = f"{title} {username} {get_peer_id(entity)}".casefold()
                    if query and not all(word in haystack for word in query.split()):
                        continue
                    records.append({
                        "chat_id": int(get_peer_id(entity)), "title": title,
                        "username": username or None,
                        "kind": "user" if dialog.is_user else "group" if dialog.is_group else "channel",
                        "unread_count": int(getattr(dialog, "unread_count", 0) or 0),
                        "archived": bool(getattr(dialog, "archived", False)),
                    })
                    if len(records) >= limit:
                        next_offset = scanned
                        break
        except Exception as exc:
            errors.append({"code": type(exc).__name__, "message": str(exc)[:300]})
            next_offset = scanned
        data = {
            "dialogs": records, "returned_count": len(records), "scope": "dialogs",
            "query": query, "scanned_count": max(0, scanned - offset),
            "next_offset": next_offset, "errors": errors,
        }
        text = "<b>Диалоги</b>\n" + "\n".join(
            f"• <code>{item['chat_id']}</code> · {utils.escape_html(item['title'])}" for item in records
        )
        return BridgeResult(text, data=data, ok=not errors,
                            status="partial" if errors and records else None, effect="read")
