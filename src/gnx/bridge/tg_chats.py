"""Мост, действия: диалоги, папки, настройки чатов, темы форумов и пригласительные ссылки."""

import contextlib
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.utils import get_display_name, get_peer_id
from gnx.bridge.catalog import BridgeActionError


class BridgeTgChatsMixin:
    async def _tg_act_dialogs_list(self, ctx) -> str:
        return await self._bridge_dialog_page(ctx.action)

    async def _tg_act_recent_actions(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        return await self._build_codex_recent_actions_summary(
            target_peer,
            limit=action.get("limit") or 15,
        )

    async def _tg_act_stats(self, ctx) -> str:
        target_peer = ctx.target_peer
        return await self._build_codex_bridge_stats_summary(target_peer)

    async def _tg_act_channel_create(self, ctx) -> str:
        action = ctx.action
        action_name = ctx.action_name
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        title_value = str(action.get("title") or "").strip()
        if not title_value:
            raise RuntimeError(f"{action_name} requires non-empty title")
        invite_values = list(action.get("users") or [])
        if action.get("user"):
            invite_values.insert(0, action.get("user"))
        invite_entities = await self._resolve_codex_bridge_users(
            invite_values,
            limit=50,
            reply_user_ref=reply_user_ref,
        )
        created_peer = None
        if action_name == "telegram_chat_create":
            if not invite_entities:
                raise RuntimeError("telegram_chat_create requires at least one user")
            updates = await self.client(
                tl_functions.messages.CreateChatRequest(
                    users=invite_entities,
                    title=title_value,
                )
            )
            created_peer = self._extract_codex_created_peer(updates)
            invited_count = len(invite_entities)
        else:
            updates = await self.client(
                tl_functions.channels.CreateChannelRequest(
                    title=title_value,
                    about=str(action.get("about") or "").strip(),
                    megagroup=action_name == "telegram_group_create",
                    broadcast=action_name == "telegram_channel_create",
                )
            )
            created_peer = self._extract_codex_created_peer(updates)
            invited_count = 0
            if created_peer and invite_entities:
                invited_count = await self._invite_codex_bridge_users(
                    created_peer, invite_entities
                )
        if created_peer is None:
            return user_summary or self.strings["codex_tg_action_done"].format(
                action_name.replace("telegram_", "")
            )
        created_title = get_display_name(created_peer) or title_value or "peer"
        created_id = int(get_peer_id(created_peer))
        details = f"• peer created: <b>{utils.escape_html(created_title)}</b> · <code>{created_id}</code>"
        if invited_count:
            details += f" и приглашено: <code>{invited_count}</code>"
        return self._merge_codex_bridge_result(user_summary, details)

    async def _tg_act_peer_delete(self, ctx) -> str:
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        delete_result = await self._delete_codex_bridge_peer(target_peer)
        label = utils.escape_html(
            get_display_name(target_peer) or str(int(get_peer_id(target_peer)))
        )
        if user_summary:
            return user_summary
        if delete_result == "left":
            return f"• peer left: <b>{label}</b>"
        return f"• peer deleted: <b>{label}</b>"

    async def _tg_act_chat_join(self, ctx) -> str:
        action = ctx.action
        action_name = ctx.action_name
        user_summary = ctx.user_summary
        join_ref = str(action.get("link") or action.get("target") or "").strip()
        if not join_ref or join_ref.lower() in {
            "",
            "current_chat",
            "this_chat",
            "here",
        }:
            raise RuntimeError(f"{action_name} requires target or invite link")
        joined_peer = await self._join_codex_bridge_target(join_ref)
        joined_label = join_ref
        joined_id = ""
        if isinstance(joined_peer, (tg_types.Channel, tg_types.Chat)):
            joined_label = get_display_name(joined_peer) or join_ref
            joined_id = f" · <code>{int(get_peer_id(joined_peer))}</code>"
        return self._merge_codex_bridge_result(
            user_summary,
            f"• joined: <b>{utils.escape_html(joined_label)}</b>{joined_id}",
        )

    async def _tg_act_chat_leave(self, ctx) -> str:
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        left_peer = await self._leave_codex_bridge_target(target_peer)
        left_label = utils.escape_html(
            get_display_name(left_peer) or str(int(get_peer_id(left_peer)))
        )
        return self._merge_codex_bridge_result(
            user_summary, f"• dialog left: <b>{left_label}</b>"
        )

    async def _tg_act_dialog_read(self, ctx) -> str:
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        with contextlib.suppress(Exception):
            await self.client.send_read_acknowledge(
                target_peer, clear_mentions=True, clear_reactions=True
            )
            return self._merge_codex_bridge_result(
                user_summary,
                f"• dialog read: <b>{utils.escape_html(get_display_name(target_peer) or str(int(get_peer_id(target_peer))))}</b>",
            )
        await self.client.send_read_acknowledge(target_peer)
        return self._merge_codex_bridge_result(
            user_summary,
            f"• dialog read: <b>{utils.escape_html(get_display_name(target_peer) or str(int(get_peer_id(target_peer))))}</b>",
        )

    async def _tg_act_dialog_archive(self, ctx) -> str:
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        await self._set_codex_bridge_dialog_folder(target_peer, 1)
        return self._merge_codex_bridge_result(
            user_summary,
            f"• dialog archived: <b>{utils.escape_html(get_display_name(target_peer) or str(int(get_peer_id(target_peer))))}</b>",
        )

    async def _tg_act_dialog_unarchive(self, ctx) -> str:
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        await self._set_codex_bridge_dialog_folder(target_peer, 0)
        return self._merge_codex_bridge_result(
            user_summary,
            f"• dialog unarchived: <b>{utils.escape_html(get_display_name(target_peer) or str(int(get_peer_id(target_peer))))}</b>",
        )

    async def _tg_act_dialog_mute(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        await self._set_codex_bridge_dialog_mute(
            target_peer, True, until_date=action.get("until_date")
        )
        return self._merge_codex_bridge_result(
            user_summary,
            f"• dialog muted: <b>{utils.escape_html(get_display_name(target_peer) or str(int(get_peer_id(target_peer))))}</b>",
        )

    async def _tg_act_dialog_unmute(self, ctx) -> str:
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        await self._set_codex_bridge_dialog_mute(target_peer, False)
        return self._merge_codex_bridge_result(
            user_summary,
            f"• dialog unmuted: <b>{utils.escape_html(get_display_name(target_peer) or str(int(get_peer_id(target_peer))))}</b>",
        )

    async def _tg_act_dialog_pin(self, ctx) -> str:
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        await self._toggle_codex_bridge_dialog_pin(target_peer, True)
        return self._merge_codex_bridge_result(
            user_summary,
            f"• dialog pinned: <b>{utils.escape_html(get_display_name(target_peer) or str(int(get_peer_id(target_peer))))}</b>",
        )

    async def _tg_act_dialog_unpin(self, ctx) -> str:
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        await self._toggle_codex_bridge_dialog_pin(target_peer, False)
        return self._merge_codex_bridge_result(
            user_summary,
            f"• dialog unpinned: <b>{utils.escape_html(get_display_name(target_peer) or str(int(get_peer_id(target_peer))))}</b>",
        )

    async def _tg_act_dialog_delete(self, ctx) -> str:
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        with contextlib.suppress(Exception):
            await self.client.delete_dialog(target_peer)
            return self._merge_codex_bridge_result(
                user_summary,
                f"• dialog deleted: <b>{utils.escape_html(get_display_name(target_peer) or str(int(get_peer_id(target_peer))))}</b>",
            )
        raise RuntimeError("dialog delete is not supported by this Telegram client")

    async def _tg_act_dialog_mark_unread(self, ctx) -> str:
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        await self._mark_codex_bridge_dialog_unread(target_peer, True)
        return self._merge_codex_bridge_result(
            user_summary,
            f"• dialog marked unread: <b>{utils.escape_html(get_display_name(target_peer) or str(int(get_peer_id(target_peer))))}</b>",
        )

    async def _tg_act_dialog_folder_set(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        try:
            folder_id = int(action.get("folder_id") or 0)
        except (TypeError, ValueError):
            raise RuntimeError(
                "telegram_dialog_folder_move requires a valid numeric folder_id"
            )
        await self._set_codex_bridge_dialog_folder(target_peer, folder_id)
        return self._merge_codex_bridge_result(
            user_summary,
            "• dialog moved to folder\n"
            f"• Dialog: <b>{utils.escape_html(get_display_name(target_peer) or str(int(get_peer_id(target_peer))))}</b>\n"
            f"• Folder ID: <code>{folder_id}</code>",
        )

    async def _tg_act_dialog_folder_list(self, ctx) -> str:
        user_summary = ctx.user_summary
        folder_summary = await self._list_codex_bridge_dialog_folders()
        return self._merge_codex_bridge_result(user_summary, folder_summary)

    async def _tg_act_chat_edit(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        changed = []
        if action.get("title"):
            await self._edit_codex_bridge_peer_title(
                target_peer, str(action["title"]).strip()
            )
            changed.append("title")
        if "about" in action:
            await self._edit_codex_bridge_peer_about(
                target_peer, str(action.get("about") or "")
            )
            changed.append("about")
        return user_summary or self.strings["codex_tg_action_done"].format(
            "chat_edit:" + ",".join(changed or ["noop"])
        )

    async def _tg_act_chat_username_set(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        if not str(action.get("username") or "").strip().lstrip("@"):
            raise BridgeActionError(
                "USERNAME_REQUIRED", "Give the new username; to remove it use telegram_chat_username_clear."
            )
        await self._set_codex_bridge_peer_username(
            target_peer, str(action.get("username") or "").strip()
        )
        return self._merge_codex_bridge_result(
            user_summary,
            f"• username set: <code>{utils.escape_html(str(action.get('username') or '').strip())}</code>",
        )

    async def _tg_act_chat_username_clear(self, ctx) -> str:
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        await self._set_codex_bridge_peer_username(target_peer, "")
        return user_summary or self.strings["codex_tg_action_done"].format(
            "chat_username_clear"
        )

    async def _tg_act_chat_forum_toggle(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        enabled = bool(action.get("forum_enabled"))
        await self._toggle_codex_bridge_peer_forum(target_peer, enabled)
        return user_summary or self.strings["codex_tg_action_done"].format(
            f"forum_toggle:{'on' if enabled else 'off'}"
        )

    async def _tg_act_chat_reactions_set(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        await self._set_codex_bridge_peer_reactions(target_peer, action)
        return user_summary or self.strings["codex_tg_action_done"].format(
            "chat_reactions_set"
        )

    async def _tg_act_chat_avatar_set(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_to_source = ctx.reply_to_source
        target_peer = ctx.target_peer
        await self._set_codex_bridge_peer_avatar(
            current_chat_id,
            target_peer,
            action,
            reply_to_source=reply_to_source,
        )
        return user_summary or self.strings["codex_tg_action_done"].format(
            "chat_avatar_set"
        )

    async def _tg_act_chat_photo_remove(self, ctx) -> str:
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        await self._remove_codex_bridge_peer_avatar(target_peer)
        return user_summary or self.strings["codex_tg_action_done"].format(
            "chat_photo_remove"
        )

    async def _tg_act_topic_list(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        topic_summary = await self._build_codex_forum_topics_summary(
            target_peer, limit=action.get("limit") or 30
        )
        return self._merge_codex_bridge_result(user_summary, topic_summary)

    async def _tg_act_topic_manage(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        topic_result = await self._execute_codex_topic_manage(target_peer, action)
        return self._merge_codex_bridge_result(user_summary, topic_result)

    async def _tg_act_invite_link_create(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        invite = await self._call_codex_tl_request(
            tl_functions.messages.ExportChatInviteRequest,
            peer=target_peer,
            **self._build_codex_invite_link_request_kwargs(action),
        )
        invite_link = self._extract_codex_exported_invite_link(invite)
        details = (
            "• invite link created\n"
            f"{self._format_codex_invite_link_html(invite_link)}"
        )
        return self._merge_codex_bridge_result(user_summary, details)

    async def _tg_act_invite_link_edit(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        invite = await self._call_codex_tl_request(
            tl_functions.messages.EditExportedChatInviteRequest,
            peer=target_peer,
            **self._build_codex_invite_link_request_kwargs(action, include_link=True),
        )
        invite_link = self._extract_codex_exported_invite_link(
            invite, action.get("link")
        )
        details = (
            "• invite link updated\n"
            f"{self._format_codex_invite_link_html(invite_link)}"
        )
        return self._merge_codex_bridge_result(user_summary, details)

    async def _tg_act_invite_link_delete(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        if str(action.get("link") or "").strip():
            invite = await self._call_codex_tl_request(
                tl_functions.messages.EditExportedChatInviteRequest,
                peer=target_peer,
                **self._build_codex_invite_link_request_kwargs(
                    action, include_link=True, revoke=True
                ),
            )
            invite_link = self._extract_codex_exported_invite_link(
                invite, action.get("link")
            )
            details = (
                "• invite link revoked\n"
                f"{self._format_codex_invite_link_html(invite_link)}"
            )
        else:
            invite = await self._call_codex_tl_request(
                tl_functions.messages.ExportChatInviteRequest,
                peer=target_peer,
                legacy_revoke_permanent=True,
            )
            invite_link = self._extract_codex_exported_invite_link(invite)
            details = (
                "• permanent invite link reset (no explicit link provided)\n"
                f"{self._format_codex_invite_link_html(invite_link)}"
            )
        return self._merge_codex_bridge_result(user_summary, details)

    async def _tg_act_invite_link_reset(self, ctx) -> str:
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        invite = await self._call_codex_tl_request(
            tl_functions.messages.ExportChatInviteRequest,
            peer=target_peer,
            legacy_revoke_permanent=True,
        )
        invite_link = self._extract_codex_exported_invite_link(invite)
        details = (
            "• permanent invite link reset\n"
            f"{self._format_codex_invite_link_html(invite_link)}"
        )
        return self._merge_codex_bridge_result(user_summary, details)

    async def _tg_act_default_permissions(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        permissions = self._build_codex_permission_kwargs(
            action.get("permissions") or {}
        )
        await self._edit_codex_bridge_permissions(target_peer, **permissions)
        return user_summary or self.strings["codex_tg_action_done"].format(
            "default_permissions"
        )

    async def _tg_act_chat_slowmode_set(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_chat_slowmode_set requires a target peer")
        raw_seconds = action.get("seconds", action.get("slowmode_seconds", 0))
        try:
            requested = int(raw_seconds or 0)
        except (TypeError, ValueError):
            raise RuntimeError("telegram_chat_slowmode_set seconds must be an integer")
        allowed_steps = (0, 10, 30, 60, 300, 900, 3600)
        if requested not in allowed_steps:
            requested = min(allowed_steps, key=lambda v: abs(v - max(0, requested)))
        request_cls = getattr(tl_functions.channels, "ToggleSlowModeRequest", None)
        if request_cls is None:
            raise RuntimeError("ToggleSlowModeRequest unavailable on this client")
        await self.client(request_cls(channel=target_peer, seconds=requested))
        tech = f"• slowmode: <code>{requested}s</code>"
        fallback = self.strings["codex_tg_action_done"].format(
            f"chat_slowmode_set:{requested}"
        )
        return self._merge_codex_bridge_result(user_summary, tech) or fallback

    async def _tg_act_chat_owner(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_chat_owner requires a target peer")
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        try:
            limit = int(action.get("limit") or 50)
        except (TypeError, ValueError):
            limit = 50
        limit = max(1, min(limit, 200))

        owner_entity = None
        owner_rank = ""
        admins = []
        admins_filter = getattr(tg_types, "ChannelParticipantsAdmins", None)

        def _classify(participant_obj):
            p = participant_obj
            is_creator = isinstance(p, tg_types.ChannelParticipantCreator) or getattr(
                p, "creator", False
            )
            is_admin = isinstance(p, tg_types.ChannelParticipantAdmin) or is_creator
            rank = str(getattr(p, "rank", None) or "").strip()
            flags = []
            admin_rights = getattr(p, "admin_rights", None)
            if admin_rights is not None:
                for flag_name in (
                    "change_info",
                    "post_messages",
                    "edit_messages",
                    "delete_messages",
                    "ban_users",
                    "invite_users",
                    "pin_messages",
                    "add_admins",
                    "anonymous",
                    "manage_call",
                ):
                    if getattr(admin_rights, flag_name, False):
                        flags.append(flag_name)
            return is_creator, is_admin, rank, flags

        if isinstance(target_peer, tg_types.Channel) and admins_filter is not None:
            with contextlib.suppress(Exception):
                async for participant in self.client.iter_participants(
                    target_peer, filter=admins_filter(), limit=limit
                ):
                    p_obj = getattr(participant, "participant", None) or participant
                    is_creator, is_admin, rank, flags = _classify(p_obj)
                    if is_creator and owner_entity is None:
                        owner_entity = participant
                        owner_rank = rank
                    if is_admin:
                        admins.append((participant, rank, flags, is_creator))
        else:
            with contextlib.suppress(Exception):
                async for participant in self.client.iter_participants(
                    target_peer, limit=max(limit, 200)
                ):
                    p_obj = getattr(participant, "participant", None) or participant
                    is_creator, is_admin, rank, flags = _classify(p_obj)
                    if is_creator and owner_entity is None:
                        owner_entity = participant
                        owner_rank = rank
                    if is_admin:
                        admins.append((participant, rank, flags, is_creator))

        if owner_entity is None and not admins:
            return user_summary or self.strings["codex_tg_action_done"].format(
                "chat_owner:no_admins_found"
            )

        lines = []
        peer_title = utils.escape_html(
            get_display_name(target_peer) or str(int(get_peer_id(target_peer)))
        )
        lines.append(f"<b>Chat:</b> {peer_title}")
        if owner_entity is not None:
            owner_name = utils.escape_html(get_display_name(owner_entity) or "Unknown")
            owner_username = self._format_codex_bridge_username(owner_entity)
            owner_id = int(get_peer_id(owner_entity))
            rank_suffix = (
                f" · <code>{utils.escape_html(owner_rank)}</code>" if owner_rank else ""
            )
            lines.append(
                f"<tg-emoji emoji-id=5805553606635559688>👑</tg-emoji> <b>Owner:</b> {owner_name}"
                f" · {utils.escape_html(owner_username)} · <code>{owner_id}</code>{rank_suffix}"
            )
            with contextlib.suppress(Exception):
                self._remember_codex_bridge_user(ctx.current_chat_id, owner_entity)
        else:
            lines.append(
                "<tg-emoji emoji-id=5805553606635559688>👑</tg-emoji> <b>Owner:</b> "
                "<i>not detected (maybe broadcast channel or hidden creator)</i>"
            )

        non_owner_admins = [item for item in admins if not item[3]]
        lines.append(f"• admins total: <code>{len(admins)}</code>")
        for entity, rank, flags, _is_creator in non_owner_admins[:15]:
            name = utils.escape_html(get_display_name(entity) or "Unknown")
            username = utils.escape_html(self._format_codex_bridge_username(entity))
            pid = int(get_peer_id(entity))
            rank_part = f" · <code>{utils.escape_html(rank)}</code>" if rank else ""
            flags_part = f" · <code>{','.join(flags[:4])}</code>" if flags else ""
            lines.append(
                f"• <b>{name}</b> · {username} · <code>{pid}</code>{rank_part}{flags_part}"
            )
        if len(non_owner_admins) > 15:
            lines.append(
                f"• and more admins: <code>{len(non_owner_admins) - 15}</code>"
            )
        return self._merge_codex_bridge_result(user_summary, "\n".join(lines))

    async def _tg_act_chat_boost_apply(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_chat_boost_apply requires a target peer")
        if not isinstance(target_peer, tg_types.Channel):
            raise RuntimeError(
                "telegram_chat_boost_apply requires a Channel or supergroup"
            )
        try:
            slots_raw = action.get("slots") or action.get("slot_ids")
            slot_ids = (
                [int(s) for s in slots_raw]
                if isinstance(slots_raw, (list, tuple))
                else None
            )
        except (TypeError, ValueError):
            raise RuntimeError("telegram_chat_boost_apply slots must be a list of int")
        premium_ns = getattr(tl_functions, "premium", None)
        stories_ns = getattr(tl_functions, "stories", None)
        request_cls = (
            getattr(premium_ns, "ApplyBoostRequest", None) if premium_ns else None
        ) or (getattr(stories_ns, "ApplyBoostRequest", None) if stories_ns else None)
        if request_cls is None:
            raise RuntimeError("ApplyBoostRequest unavailable on this client")
        kwargs = {"peer": target_peer}
        if slot_ids:
            kwargs["slots"] = slot_ids
        await self._call_codex_tl_request(request_cls, **kwargs)
        tech = f"• boost applied to <b>{utils.escape_html(get_display_name(target_peer) or '')}</b>"
        if slot_ids:
            tech += f"\n• slots: <code>{','.join(str(s) for s in slot_ids)}</code>"
        fallback = self.strings["codex_tg_action_done"].format("chat_boost_apply")
        return self._merge_codex_bridge_result(user_summary, tech) or fallback

    async def _tg_act_dialogs_search(self, ctx) -> str:
        if str(ctx.action.get("scope") or "dialogs").lower() == "public":
            return await self._tg_act_public_search(ctx)
        if not str(ctx.action.get("query") or "").strip():
            raise BridgeActionError("INVALID_ARGUMENT", "query is required for dialog search")
        return await self._bridge_dialog_page(ctx.action)

    async def _tg_act_folder_create(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        title = str(action.get("title") or "").strip()
        if not title:
            raise RuntimeError("folder_create requires title")
        include_refs = action.get("include_peers") or action.get("peers") or []
        if not isinstance(include_refs, (list, tuple)):
            raise RuntimeError("include_peers must be a list")
        UpdateDialogFilterRequest = getattr(
            tl_functions.messages, "UpdateDialogFilterRequest", None
        )
        DialogFilter = getattr(tg_types, "DialogFilter", None)
        TextWithEntities = getattr(tg_types, "TextWithEntities", None)
        if not UpdateDialogFilterRequest or not DialogFilter:
            raise RuntimeError(
                "Not available in this Telegram client: DialogFilter support"
            )
        GetDialogFiltersRequest = getattr(
            tl_functions.messages, "GetDialogFiltersRequest", None
        )
        existing_ids = set()
        if GetDialogFiltersRequest:
            existing = await self.client(GetDialogFiltersRequest())
            for f in getattr(existing, "filters", []) or []:
                existing_ids.add(int(getattr(f, "id", 0) or 0))
        new_id = next((i for i in range(2, 256) if i not in existing_ids), 0)
        if new_id == 0:
            raise RuntimeError("no free folder id slot available")
        include_peers = []
        for ref in include_refs:
            with contextlib.suppress(Exception):
                entity = await self.client.get_input_entity(ref)
                include_peers.append(entity)
        title_value = (
            TextWithEntities(text=title, entities=[]) if TextWithEntities else title
        )
        filter_obj = DialogFilter(
            id=new_id,
            title=title_value,
            pinned_peers=[],
            include_peers=include_peers,
            exclude_peers=[],
            contacts=False,
            non_contacts=False,
            groups=False,
            broadcasts=False,
            bots=False,
            exclude_muted=False,
            exclude_read=False,
            exclude_archived=False,
        )
        await self.client(UpdateDialogFilterRequest(id=new_id, filter=filter_obj))
        return f"✓ folder '{title}' created (id={new_id}, peers={len(include_peers)})"

    async def _tg_act_folder_delete(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        target_id = action.get("folder_id")
        target_title = str(action.get("title") or "").strip().lower()
        if target_id is None and not target_title:
            raise RuntimeError("folder_delete requires folder_id or title")
        UpdateDialogFilterRequest = getattr(
            tl_functions.messages, "UpdateDialogFilterRequest", None
        )
        GetDialogFiltersRequest = getattr(
            tl_functions.messages, "GetDialogFiltersRequest", None
        )
        if not UpdateDialogFilterRequest:
            raise RuntimeError("Not available in this Telegram client: UpdateDialogFilter")
        resolved_id = None
        if target_id is not None:
            with contextlib.suppress(Exception):
                resolved_id = int(target_id)
        if resolved_id is None and target_title and GetDialogFiltersRequest:
            existing = await self.client(GetDialogFiltersRequest())
            for f in getattr(existing, "filters", []) or []:
                title_obj = getattr(f, "title", "")
                t = (
                    (title_obj.text if hasattr(title_obj, "text") else str(title_obj))
                    .strip()
                    .lower()
                )
                if t == target_title:
                    resolved_id = int(getattr(f, "id", 0) or 0)
                    break
        if not resolved_id:
            raise RuntimeError("folder not found")
        await self.client(UpdateDialogFilterRequest(id=resolved_id))
        return f"✓ folder id={resolved_id} deleted"

    async def _tg_act_permissions_get(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        if not hasattr(self.client, "get_permissions"):
            raise RuntimeError("Not available in this Telegram client: get_permissions support")
        chat_peer = await self._bridge_resolve_peer_arg(
            ctx, keys=("chat", "target", "channel", "peer"), allow_current_chat=True
        )
        user_ref = ""
        for key in ("user", "member", "participant", "who"):
            val = str(action.get(key) or "").strip()
            if val:
                user_ref = val
                break
        if not user_ref:
            raise RuntimeError("permissions_get requires 'user' (the member)")
        user_peer = await self._bridge_resolve_peer_arg(
            ctx,
            keys=("user", "member", "participant", "who"),
            fallback_to_target=False,
            allow_current_chat=False,
        )
        try:
            perms = await self.client.get_permissions(chat_peer, user_peer)
        except Exception as exc:
            raise RuntimeError(f"cannot read permissions: {exc}")
        if perms is None:
            return "permissions: member not found in this chat"
        flags = []
        if getattr(perms, "is_creator", False):
            flags.append("creator")
        elif getattr(perms, "is_admin", False):
            flags.append("admin")
        if getattr(perms, "is_banned", False):
            flags.append("banned")
        if getattr(perms, "has_left", False):
            flags.append("left")
        if getattr(perms, "anonymous", False):
            flags.append("anonymous")
        head = "permissions: " + (", ".join(flags) if flags else "regular member")
        rights = (
            "post_messages",
            "edit_messages",
            "delete_messages",
            "ban_users",
            "invite_users",
            "pin_messages",
            "add_admins",
            "manage_call",
            "change_info",
        )
        granted = [r for r in rights if getattr(perms, r, False)]
        lines = [head]
        if granted:
            lines.append("  rights: " + ", ".join(granted))
        elif "admin" in flags or "creator" in flags:
            lines.append("  rights: (none of the standard admin rights)")
        return "\n".join(lines)
