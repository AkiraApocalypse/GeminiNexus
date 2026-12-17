"""Мост, действия: контакты, участники, админы и сведения о людях."""

import contextlib
import inspect
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.utils import get_display_name, get_peer_id
from gnx.bridge.catalog import CODEX_TG_ADMIN_RIGHT_KEYS


class BridgeTgPeopleMixin:
    async def _tg_act_contact_add(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        target_peer = ctx.target_peer
        user_entity = await self._resolve_codex_bridge_user(
            action.get("user") or action.get("target"),
            target=target_peer,
            reply_user_ref=reply_user_ref,
        )
        first_name = str(
            action.get("first_name")
            or getattr(user_entity, "first_name", None)
            or get_display_name(user_entity)
            or "Contact"
        ).strip()
        last_name = str(
            action.get("last_name") or getattr(user_entity, "last_name", None) or ""
        ).strip()
        phone = (
            str(action.get("phone") or "").strip() if action.get("share_phone") else ""
        )
        await self.client(
            tl_functions.contacts.AddContactRequest(
                id=user_entity,
                first_name=first_name,
                last_name=last_name,
                phone=phone,
                add_phone_privacy_exception=bool(action.get("share_phone") and phone),
            )
        )
        self._remember_codex_bridge_user(current_chat_id, user_entity)
        return user_summary or self.strings["codex_tg_action_done"].format(
            "contact_add"
        )

    async def _tg_act_contact_delete(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        target_peer = ctx.target_peer
        user_entity = await self._resolve_codex_bridge_user(
            action.get("user") or action.get("target"),
            target=target_peer,
            reply_user_ref=reply_user_ref,
        )
        await self.client(
            tl_functions.contacts.DeleteContactsRequest(
                id=[user_entity],
            )
        )
        self._remember_codex_bridge_user(current_chat_id, user_entity)
        return user_summary or self.strings["codex_tg_action_done"].format(
            "contact_delete"
        )

    async def _tg_act_user_block(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        target_peer = ctx.target_peer
        user_entities, source_info = await self._resolve_codex_action_user_entities(
            current_chat_id,
            action,
            target_peer=target_peer,
            reply_user_ref=reply_user_ref,
            reply_to_source=reply_to_source,
            default_pick_count=1,
        )
        successes = []
        failures = []
        for user_entity in user_entities:
            try:
                await self.client(
                    tl_functions.contacts.BlockRequest(
                        id=user_entity,
                    )
                )
                successes.append(user_entity)
            except Exception as exc:
                failures.append(
                    (user_entity, self._format_codex_bridge_send_error_reason(exc))
                )
        if not successes:
            reason = failures[0][1] if failures else "block failed"
            raise RuntimeError(f"telegram_user_block failed: {reason}")
        self._remember_codex_bridge_user(current_chat_id, successes[0])
        self._remember_codex_bridge_user_batch(
            current_chat_id, successes, state_prefix="last_blocked_users"
        )
        if bool(action.get("users_from_reactions")):
            self._remember_codex_bridge_last_reactor_action(current_chat_id, action)
        details = (
            self._build_codex_bridge_multi_user_result(
                "• users blocked",
                successes,
                source_peer=source_info.get("source_peer"),
            )
            if len(successes) > 1
            else f"• user blocked: {self._format_codex_bridge_brief_entity(successes[0])}"
        )
        reactor_summary = self._build_codex_reactor_source_summary(source_info)
        if reactor_summary:
            details = f"{details}\n{reactor_summary}"
        failure_summary = self._build_codex_bridge_send_failures_summary(failures)
        if failure_summary:
            details = f"{details}\n{failure_summary}"
        return self._bridge_batch_result(self._merge_codex_bridge_result(user_summary, details),
                                         done=successes, failures=failures)

    async def _tg_act_user_unblock(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        target_peer = ctx.target_peer
        user_entities, source_info = await self._resolve_codex_action_user_entities(
            current_chat_id,
            action,
            target_peer=target_peer,
            reply_user_ref=reply_user_ref,
            reply_to_source=reply_to_source,
            default_pick_count=1,
        )
        successes = []
        failures = []
        for user_entity in user_entities:
            try:
                await self.client(
                    tl_functions.contacts.UnblockRequest(
                        id=user_entity,
                    )
                )
                successes.append(user_entity)
            except Exception as exc:
                failures.append(
                    (user_entity, self._format_codex_bridge_send_error_reason(exc))
                )
        if not successes:
            reason = failures[0][1] if failures else "unblock failed"
            raise RuntimeError(f"telegram_user_unblock failed: {reason}")
        self._remember_codex_bridge_user(current_chat_id, successes[0])
        if bool(action.get("users_from_reactions")):
            self._remember_codex_bridge_last_reactor_action(current_chat_id, action)
        last_blocked_refs = self._get_codex_bridge_user_batch_refs(
            current_chat_id, state_prefix="last_blocked_users"
        )
        success_refs = []
        for entity in successes:
            username = str(getattr(entity, "username", None) or "").strip().lstrip("@")
            success_refs.append(
                f"@{username}" if username else str(int(get_peer_id(entity)))
            )
        if last_blocked_refs and all(ref in last_blocked_refs for ref in success_refs):
            remaining = [ref for ref in last_blocked_refs if ref not in success_refs]
            self._save_codex_state_for_chat(
                current_chat_id,
                last_blocked_users_refs=remaining,
                last_blocked_users_ids=remaining,
                last_blocked_users_names=[],
            )
        details = (
            self._build_codex_bridge_multi_user_result(
                "• users unblocked",
                successes,
                source_peer=source_info.get("source_peer"),
            )
            if len(successes) > 1
            else f"• user unblocked: {self._format_codex_bridge_brief_entity(successes[0])}"
        )
        reactor_summary = self._build_codex_reactor_source_summary(source_info)
        if reactor_summary:
            details = f"{details}\n{reactor_summary}"
        failure_summary = self._build_codex_bridge_send_failures_summary(failures)
        if failure_summary:
            details = f"{details}\n{failure_summary}"
        return self._bridge_batch_result(self._merge_codex_bridge_result(user_summary, details),
                                         done=successes, failures=failures)

    async def _tg_act_member_request_list(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        request_summary = await self._build_codex_bridge_join_requests_summary(
            target_peer,
            limit=action.get("limit") or 20,
            link=str(action.get("link") or "").strip(),
        )
        return self._merge_codex_bridge_result(user_summary, request_summary)

    async def _tg_act_member_request_approve(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        action_name = ctx.action_name
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        target_peer = ctx.target_peer
        requested_values = list(action.get("users") or [])
        if action.get("user"):
            requested_values.insert(0, action.get("user"))
        requested_users = await self._resolve_codex_bridge_users(
            requested_values,
            target=target_peer,
            limit=50,
            reply_user_ref=reply_user_ref,
        )
        approved = action_name == "telegram_member_request_approve"
        processed = []
        failures = []
        for user_entity in requested_users:
            try:
                await self._handle_codex_bridge_join_request(
                    target_peer,
                    user_entity,
                    approved=approved,
                    link=str(action.get("link") or "").strip(),
                )
                processed.append(user_entity)
                self._remember_codex_bridge_user(current_chat_id, user_entity)
            except Exception as exc:
                failures.append(
                    (user_entity, self._format_codex_bridge_send_error_reason(exc))
                )
        if not processed:
            reason = failures[0][1] if failures else "join request moderation failed"
            raise RuntimeError(f"{action_name} failed: {reason}")
        lines = [
            ("• join requests approved" if approved else "• join requests rejected"),
            f"• Users processed: <code>{len(processed)}</code>",
        ]
        for user_entity in processed[:10]:
            lines.append(
                f"• <b>{utils.escape_html(get_display_name(user_entity) or 'Unknown')}</b> · "
                f"{utils.escape_html(self._format_codex_bridge_username(user_entity))} · "
                f"<code>{int(get_peer_id(user_entity))}</code>"
            )
        if len(processed) > 10:
            lines.append(f"• +processed: <code>{len(processed) - 10}</code>")
        if failures:
            for user_entity, reason in failures[:5]:
                lines.append(
                    f"• Error: <b>{utils.escape_html(get_display_name(user_entity) or 'Unknown')}</b> · "
                    f"<code>{utils.escape_html(reason)}</code>"
                )
        return self._bridge_batch_result(self._merge_codex_bridge_result(user_summary, "\n".join(lines)),
                                         done=processed, failures=failures)

    async def _tg_act_member_request_approve_all(self, ctx) -> str:
        action = ctx.action
        action_name = ctx.action_name
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        approved = action_name == "telegram_member_request_approve_all"
        await self._handle_all_codex_bridge_join_requests(
            target_peer,
            approved=approved,
            link=str(action.get("link") or "").strip(),
        )
        return self._merge_codex_bridge_result(
            user_summary,
            (
                "• all join requests approved"
                if approved
                else "• all join requests rejected"
            ),
        )

    async def _tg_act_lookup(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        lookup_target = None
        if str(action.get("target") or "").strip().lower() not in {
            "",
            "current_chat",
            "this_chat",
            "here",
        }:
            lookup_target = target_peer
        summary = await self._build_codex_lookup_summary(
            action.get("query") or "",
            current_chat_id,
            target=lookup_target,
            limit=action.get("limit") or 10,
        )
        return self._merge_codex_bridge_result(user_summary, summary)

    async def _tg_act_user_analysis(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        reply_user_ref = ctx.reply_user_ref
        target_peer = ctx.target_peer

        user_ref = str(action.get("user") or "").strip()
        if user_ref:
            target_peer, _label, _is_current = (
                await self._resolve_codex_telegram_target(
                    current_chat_id,
                    user_ref,
                    reply_user_ref=reply_user_ref,
                )
            )
        else:
            target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
            if (
                not isinstance(target_peer, tg_types.User)
                and reply_user_ref
                and str(action.get("target") or "").strip().lower()
                in {"", "current_chat", "this_chat", "here"}
            ):
                target_peer, _label, _is_current = (
                    await self._resolve_codex_telegram_target(
                        current_chat_id,
                        "reply_user",
                        reply_user_ref=reply_user_ref,
                    )
                )

        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        if not isinstance(target_peer, tg_types.User):
            raise RuntimeError(
                "telegram_user_analysis requires a target user; reply to a user message or pass target/user"
            )

        source_target = (
            str(action.get("source_target") or "current_chat").strip() or "current_chat"
        )
        if source_target.lower() in {
            "reply_user",
            "reply_sender",
            "replied_user",
            "reply_author",
        }:
            source_target = "current_chat"
        if source_target.lower() in {
            "all",
            "all_chats",
            "all_dialogs",
            "dialogs",
            "everywhere",
        }:
            source_target = "current_chat"
        source_peer, _source_label, _source_is_current = (
            await self._resolve_codex_telegram_target(
                current_chat_id,
                source_target,
                reply_user_ref=reply_user_ref,
            )
        )

        self._remember_codex_bridge_user(current_chat_id, target_peer)
        summary = await self._build_codex_user_analysis_observation(
            current_chat_id,
            target_peer,
            source_peer,
            action,
        )
        return summary

    async def _tg_act_chat_analysis(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        reply_user_ref = ctx.reply_user_ref
        target_peer = ctx.target_peer

        source_target = str(
            action.get("source_target") or action.get("chat") or ""
        ).strip()
        if source_target:
            if source_target.lower() in {
                "reply_user",
                "reply_sender",
                "replied_user",
                "reply_author",
            }:
                source_target = "current_chat"
            target_peer, _label, _is_current = (
                await self._resolve_codex_telegram_target(
                    current_chat_id,
                    source_target,
                    reply_user_ref=reply_user_ref,
                )
            )
        else:
            target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)

        if target_peer is None:
            target_peer, _label, _is_current = (
                await self._resolve_codex_telegram_target(
                    current_chat_id,
                    "current_chat",
                    reply_user_ref=reply_user_ref,
                )
            )

        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        if not isinstance(
            target_peer, (tg_types.Channel, tg_types.Chat, tg_types.User)
        ):
            raise RuntimeError("telegram_chat_analysis requires a target chat/dialog")

        summary = await self._build_codex_chat_analysis_observation(
            current_chat_id,
            target_peer,
            action,
        )
        return summary

    async def _tg_act_peer_info(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        target_peer = ctx.target_peer
        is_current_chat = ctx.is_current_chat
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        self._remember_codex_bridge_user(current_chat_id, target_peer)
        summary = await self._build_codex_peer_info_summary(
            target_peer,
            is_current_chat=bool(is_current_chat),
            reveal_sensitive=action.get("reveal_sensitive"),
            only_fields=action.get("only_fields") or [],
        )
        return self._merge_codex_bridge_result("", summary)

    async def _tg_act_participants_list(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        summary = await self._build_codex_participants_summary(
            target_peer,
            limit=action.get("limit") or 50,
            admins_only=bool(action.get("admins_only")),
        )
        return self._merge_codex_bridge_result(user_summary, summary)

    async def _tg_act_profile_photos_send(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        target_peer = ctx.target_peer
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        deliver_target_raw = action.get("deliver_target") or "current_chat"
        deliver_peer, _, deliver_is_current = await self._resolve_codex_telegram_target(
            current_chat_id,
            deliver_target_raw,
            reply_user_ref=reply_user_ref,
        )
        deliver_reply_to = (
            reply_to_source if (deliver_is_current and reply_to_source) else None
        )
        summary = await self._send_codex_profile_photos(
            target_peer,
            deliver_peer,
            limit=action.get("limit") or 3,
            reply_to=deliver_reply_to,
        )
        self._remember_codex_bridge_user(current_chat_id, target_peer)
        return summary

    async def _tg_act_profile_music_send(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        target_peer = ctx.target_peer
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        deliver_target_raw = action.get("deliver_target") or "current_chat"
        deliver_peer, _, deliver_is_current = await self._resolve_codex_telegram_target(
            current_chat_id,
            deliver_target_raw,
            reply_user_ref=reply_user_ref,
        )
        deliver_reply_to = (
            reply_to_source if (deliver_is_current and reply_to_source) else None
        )
        raw_limit = action.get("limit")
        try:
            limit = 1 if raw_limit in (None, "") else 0 if raw_limit == "all" else int(raw_limit)
        except (TypeError, ValueError):
            limit = 1
        summary = await self._send_codex_profile_music(
            target_peer,
            deliver_peer,
            limit=max(0, limit),
            reply_to=deliver_reply_to,
        )
        self._remember_codex_bridge_user(current_chat_id, target_peer)
        return summary

    async def _tg_act_admin_set(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        target_peer = ctx.target_peer
        user_entity = await self._resolve_codex_bridge_user(
            action.get("user"),
            target=target_peer,
            reply_user_ref=reply_user_ref,
        )
        rights_kwargs, skipped = self._bridge_admin_rights(action.get("rights"))
        await self.client.edit_admin(
            target_peer,
            user_entity,
            is_admin=True,
            title=str(action.get("rank") or "").strip() or None,
            **rights_kwargs,
        )
        self._remember_codex_bridge_user(current_chat_id, user_entity)
        given = ", ".join(sorted(key for key, on in rights_kwargs.items() if on)) or "none"
        text = f"Admin rights given: {given}."
        if skipped:
            text += f" Not supported by this client, not given: {', '.join(skipped)}."
        return self._merge_codex_bridge_result(user_summary, text)

    def _bridge_admin_rights(self, rights) -> tuple[dict, list]:
        if rights in (None, "", {}):
            rights = {}
        if not isinstance(rights, dict):
            raise RuntimeError("telegram_admin_set: rights must be an object of true/false values")
        bad = sorted(str(key) for key, value in rights.items()
                     if key not in CODEX_TG_ADMIN_RIGHT_KEYS or not isinstance(value, bool))
        if bad:
            raise RuntimeError(
                f"telegram_admin_set: unknown right or not true/false: {', '.join(bad)}. "
                f"Rights: {', '.join(CODEX_TG_ADMIN_RIGHT_KEYS)}. Nothing was changed.")
        asked = self._build_codex_admin_rights_kwargs(rights)
        try:
            params = inspect.signature(self.client.edit_admin).parameters
        except (TypeError, ValueError):
            params = {}
        known = [key for key in CODEX_TG_ADMIN_RIGHT_KEYS if not params or key in params]
        if asked:
            chosen = {key: bool(asked.get(key, False)) for key in known}
        else:
            chosen = {key: key not in ("add_admins", "anonymous") for key in known}
        skipped = sorted(key for key, on in asked.items() if on and key not in known)
        return chosen, skipped

    async def _tg_act_admin_remove(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        target_peer = ctx.target_peer
        user_entity = await self._resolve_codex_bridge_user(
            action.get("user"),
            target=target_peer,
            reply_user_ref=reply_user_ref,
        )
        await self.client.edit_admin(
            target_peer,
            user_entity,
            is_admin=False,
            title="",
        )
        self._remember_codex_bridge_user(current_chat_id, user_entity)
        return user_summary or self.strings["codex_tg_action_done"].format(
            "admin_remove"
        )

    async def _tg_act_member_invite(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        target_peer = ctx.target_peer
        invite_values = list(action.get("users") or [])
        if action.get("user"):
            invite_values.insert(0, action.get("user"))
        invite_entities = await self._resolve_codex_bridge_users(
            invite_values,
            target=target_peer,
            limit=50,
            reply_user_ref=reply_user_ref,
        )
        invited_count = await self._invite_codex_bridge_users(
            target_peer, invite_entities
        )
        if invite_entities:
            self._remember_codex_bridge_user(current_chat_id, invite_entities[0])
        return user_summary or self.strings["codex_tg_action_done"].format(
            f"member_invite:{invited_count}"
        )

    async def _tg_act_member_ban(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        target_peer = ctx.target_peer
        user_entities, source_info = await self._resolve_codex_action_user_entities(
            current_chat_id,
            action,
            target_peer=target_peer,
            reply_user_ref=reply_user_ref,
            reply_to_source=reply_to_source,
            default_pick_count=1,
        )
        permissions = self._build_codex_permission_kwargs(
            action.get("permissions") or {}
        )
        if not permissions:
            permissions = {
                "view_messages": False,
                "send_messages": False,
                "send_media": False,
                "send_stickers": False,
                "send_gifs": False,
                "send_games": False,
                "send_inline": False,
                "embed_links": False,
                "send_polls": False,
                "change_info": False,
                "invite_users": False,
                "pin_messages": False,
            }
        until_date = self._resolve_codex_bridge_expire_date(
            action.get("until_date") or action.get("expire_date"),
            expire_in_seconds=action.get("expire_in_seconds"),
        )
        if until_date is not None:
            permissions["until_date"] = until_date
        successes, failures = await self._run_codex_bridge_user_operation_batch(
            user_entities,
            lambda user_entity: self._edit_codex_bridge_permissions(
                target_peer, user_entity, **permissions
            ),
            parallel_limit=action.get("parallel_limit"),
        )
        if not successes:
            reason = failures[0][1] if failures else "ban failed"
            raise RuntimeError(f"telegram_member_ban failed: {reason}")
        self._remember_codex_bridge_user(current_chat_id, successes[0])
        if bool(action.get("users_from_reactions")):
            self._remember_codex_bridge_last_reactor_action(current_chat_id, action)
        details = (
            self._build_codex_bridge_multi_user_result(
                "• users banned",
                successes,
                source_peer=source_info.get("source_peer"),
            )
            if len(successes) > 1
            else f"• user banned: {self._format_codex_bridge_brief_entity(successes[0])}"
        )
        reactor_summary = self._build_codex_reactor_source_summary(source_info)
        if reactor_summary:
            details = f"{details}\n{reactor_summary}"
        failure_summary = self._build_codex_bridge_send_failures_summary(failures)
        if failure_summary:
            details = f"{details}\n{failure_summary}"
        return self._merge_codex_bridge_result(user_summary, details) or self.strings[
            "codex_tg_action_done"
        ].format("member_ban")

    async def _tg_act_member_mute(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        target_peer = ctx.target_peer
        user_entities, source_info = await self._resolve_codex_action_user_entities(
            current_chat_id,
            action,
            target_peer=target_peer,
            reply_user_ref=reply_user_ref,
            reply_to_source=reply_to_source,
            default_pick_count=1,
        )
        permissions = self._build_codex_permission_kwargs(
            action.get("permissions") or {}
        )
        if not permissions:
            permissions = {
                "view_messages": True,
                "send_messages": False,
                "send_media": False,
                "send_stickers": False,
                "send_gifs": False,
                "send_games": False,
                "send_inline": False,
                "embed_links": False,
                "send_polls": False,
                "change_info": False,
                "invite_users": False,
                "pin_messages": False,
            }
        until_date = self._resolve_codex_bridge_expire_date(
            action.get("until_date") or action.get("expire_date"),
            expire_in_seconds=action.get("expire_in_seconds"),
        )
        if until_date is not None:
            permissions["until_date"] = until_date
        successes, failures = await self._run_codex_bridge_user_operation_batch(
            user_entities,
            lambda user_entity: self._edit_codex_bridge_permissions(
                target_peer, user_entity, **permissions
            ),
            parallel_limit=action.get("parallel_limit"),
        )
        if not successes:
            reason = failures[0][1] if failures else "mute failed"
            raise RuntimeError(f"telegram_member_mute failed: {reason}")
        self._remember_codex_bridge_user(current_chat_id, successes[0])
        if bool(action.get("users_from_reactions")):
            self._remember_codex_bridge_last_reactor_action(current_chat_id, action)
        auto_unmute_delay = self._schedule_codex_bridge_auto_unmute(
            target_peer, successes, until_date
        )
        details = (
            self._build_codex_bridge_multi_user_result(
                "• users muted",
                successes,
                source_peer=source_info.get("source_peer"),
            )
            if len(successes) > 1
            else f"• user muted: {self._format_codex_bridge_brief_entity(successes[0])}"
        )
        if auto_unmute_delay:
            details = f"{details}\n• auto-unmute: <code>{auto_unmute_delay}s</code>"
        reactor_summary = self._build_codex_reactor_source_summary(source_info)
        if reactor_summary:
            details = f"{details}\n{reactor_summary}"
        failure_summary = self._build_codex_bridge_send_failures_summary(failures)
        if failure_summary:
            details = f"{details}\n{failure_summary}"
        return self._merge_codex_bridge_result(user_summary, details) or self.strings[
            "codex_tg_action_done"
        ].format("member_mute")

    async def _tg_act_member_unban(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        target_peer = ctx.target_peer
        user_entities, source_info = await self._resolve_codex_action_user_entities(
            current_chat_id,
            action,
            target_peer=target_peer,
            reply_user_ref=reply_user_ref,
            reply_to_source=reply_to_source,
            default_pick_count=1,
        )
        successes, failures = await self._run_codex_bridge_user_operation_batch(
            user_entities,
            lambda user_entity: self._edit_codex_bridge_permissions(
                target_peer, user_entity
            ),
            parallel_limit=action.get("parallel_limit"),
        )
        if not successes:
            reason = failures[0][1] if failures else "unban failed"
            raise RuntimeError(f"telegram_member_unban failed: {reason}")
        self._remember_codex_bridge_user(current_chat_id, successes[0])
        if bool(action.get("users_from_reactions")):
            self._remember_codex_bridge_last_reactor_action(current_chat_id, action)
        details = (
            self._build_codex_bridge_multi_user_result(
                "• users unbanned",
                successes,
                source_peer=source_info.get("source_peer"),
            )
            if len(successes) > 1
            else f"• user unbanned: {self._format_codex_bridge_brief_entity(successes[0])}"
        )
        reactor_summary = self._build_codex_reactor_source_summary(source_info)
        if reactor_summary:
            details = f"{details}\n{reactor_summary}"
        failure_summary = self._build_codex_bridge_send_failures_summary(failures)
        if failure_summary:
            details = f"{details}\n{failure_summary}"
        return self._merge_codex_bridge_result(user_summary, details) or self.strings[
            "codex_tg_action_done"
        ].format("member_unban")

    async def _tg_act_member_kick(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        target_peer = ctx.target_peer
        user_entities, source_info = await self._resolve_codex_action_user_entities(
            current_chat_id,
            action,
            target_peer=target_peer,
            reply_user_ref=reply_user_ref,
            reply_to_source=reply_to_source,
            default_pick_count=1,
        )
        successes, failures = await self._run_codex_bridge_user_operation_batch(
            user_entities,
            lambda user_entity: self.client.kick_participant(target_peer, user_entity),
            parallel_limit=action.get("parallel_limit"),
        )
        if not successes:
            reason = failures[0][1] if failures else "kick failed"
            raise RuntimeError(f"telegram_member_kick failed: {reason}")
        self._remember_codex_bridge_user(current_chat_id, successes[0])
        if bool(action.get("users_from_reactions")):
            self._remember_codex_bridge_last_reactor_action(current_chat_id, action)
        details = (
            self._build_codex_bridge_multi_user_result(
                "• users kicked",
                successes,
                source_peer=source_info.get("source_peer"),
            )
            if len(successes) > 1
            else f"• user kicked: {self._format_codex_bridge_brief_entity(successes[0])}"
        )
        reactor_summary = self._build_codex_reactor_source_summary(source_info)
        if reactor_summary:
            details = f"{details}\n{reactor_summary}"
        failure_summary = self._build_codex_bridge_send_failures_summary(failures)
        if failure_summary:
            details = f"{details}\n{failure_summary}"
        return self._merge_codex_bridge_result(user_summary, details) or self.strings[
            "codex_tg_action_done"
        ].format("member_kick")

    async def _tg_act_user_common_chats(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_user_common_chats requires a target user")
        if not isinstance(target_peer, tg_types.User):
            raise RuntimeError("telegram_user_common_chats requires a User target")
        try:
            limit = int(action.get("limit") or 100)
        except (TypeError, ValueError):
            limit = 100
        limit = max(1, min(limit, 100))
        request_cls = getattr(tl_functions.messages, "GetCommonChatsRequest", None)
        if request_cls is None:
            raise RuntimeError("GetCommonChatsRequest unavailable on this client")
        resp = await self._call_codex_tl_request(
            request_cls, user_id=target_peer, max_id=0, limit=limit
        )
        chats = list(getattr(resp, "chats", None) or [])
        if not chats:
            return user_summary or self.strings["codex_tg_action_done"].format(
                "common_chats:empty"
            )
        lines = [
            f"<b>Common chats with {utils.escape_html(get_display_name(target_peer) or 'user')}:</b>",
            f"• total: <code>{len(chats)}</code>",
        ]
        for chat in chats[:25]:
            title = utils.escape_html(get_display_name(chat) or "?")
            cid = int(get_peer_id(chat)) if chat else 0
            username = getattr(chat, "username", None)
            username_part = f" · @{utils.escape_html(username)}" if username else ""
            lines.append(f"• <b>{title}</b> · <code>{cid}</code>{username_part}")
        if len(chats) > 25:
            lines.append(f"• and more: <code>{len(chats) - 25}</code>")
        return self._merge_codex_bridge_result(user_summary, "\n".join(lines))

    async def _tg_act_user_photos_get(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        try:
            limit = max(1, min(int(action.get("limit") or 5), 100))
        except (TypeError, ValueError):
            limit = 5
        peer = await self._bridge_resolve_peer_arg(
            ctx, keys=("user", "target", "peer"), allow_current_chat=True
        )
        photos = await self.client.get_profile_photos(peer, limit=limit)
        peer_label = ""
        with contextlib.suppress(Exception):
            peer_label = get_display_name(peer) or ""
        if not peer_label:
            with contextlib.suppress(Exception):
                peer_label = str(int(get_peer_id(peer)))
        header = f"profile photos for {peer_label or 'peer'}: {len(photos)}"
        if not photos:
            return header + " (none visible)"
        lines = [header]
        for ph in photos[:limit]:
            ph_id = getattr(ph, "id", None)
            ph_date = getattr(ph, "date", None)
            lines.append(f"  · id={ph_id} date={ph_date}")
        return "\n".join(lines)

    async def _tg_act_blocked_list(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        try:
            limit = max(1, min(int(action.get("limit") or 50), 200))
        except (TypeError, ValueError):
            limit = 50
        GetBlockedRequest = getattr(tl_functions.contacts, "GetBlockedRequest", None)
        if not GetBlockedRequest:
            raise RuntimeError("Not available in this Telegram client: GetBlocked")
        result = await self.client(GetBlockedRequest(offset=0, limit=limit))
        users = list(getattr(result, "users", []) or [])
        blocked = list(getattr(result, "blocked", []) or [])
        lines = [f"blocked: {len(blocked)} entries · resolved users: {len(users)}"]
        user_by_id = {u.id: u for u in users}
        for entry in blocked[:limit]:
            peer = getattr(entry, "peer_id", None)
            uid = getattr(peer, "user_id", None)
            u = user_by_id.get(uid)
            name = get_display_name(u) if u else f"id={uid}"
            uname = getattr(u, "username", "") if u else ""
            lines.append(f"  · {uid} · @{uname or '-'} · {name}")
        return "\n".join(lines)

    async def _tg_act_top_peers_list(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        category = str(action.get("category") or "correspondents").strip().lower()
        try:
            limit = max(1, min(int(action.get("limit") or 20), 50))
        except (TypeError, ValueError):
            limit = 20
        GetTopPeersRequest = getattr(tl_functions.contacts, "GetTopPeersRequest", None)
        if not GetTopPeersRequest:
            raise RuntimeError("Not available in this Telegram client: GetTopPeers")
        kwargs = {
            "offset": 0,
            "limit": limit,
            "hash": 0,
            "correspondents": category in {"correspondents", "users", "default"},
            "bots_pm": category == "bots_pm",
            "bots_inline": category == "bots_inline",
            "groups": category == "groups",
            "channels": category == "channels",
        }
        result = await self.client(GetTopPeersRequest(**kwargs))
        categories = list(getattr(result, "categories", []) or [])
        users = {u.id: u for u in (getattr(result, "users", []) or [])}
        chats = {c.id: c for c in (getattr(result, "chats", []) or [])}
        lines = [f"top peers · category={category}"]
        for cat in categories:
            for tp in (getattr(cat, "peers", []) or [])[:limit]:
                peer = getattr(tp, "peer", None)
                rating = getattr(tp, "rating", 0)
                entity = None
                if hasattr(peer, "user_id"):
                    entity = users.get(peer.user_id)
                elif hasattr(peer, "chat_id"):
                    entity = chats.get(peer.chat_id)
                elif hasattr(peer, "channel_id"):
                    entity = chats.get(peer.channel_id)
                name = get_display_name(entity) if entity else "?"
                lines.append(f"  · rating={rating:.2f} · {name}")
        return "\n".join(lines)

    async def _tg_act_resolve_phone(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        phone = (
            str(action.get("phone") or action.get("number") or "").strip().lstrip("+")
        )
        if not phone:
            raise RuntimeError("resolve_phone requires phone")
        ResolvePhoneRequest = getattr(
            tl_functions.contacts, "ResolvePhoneRequest", None
        )
        if not ResolvePhoneRequest:
            raise RuntimeError("Not available in this Telegram client: ResolvePhone")
        try:
            result = await self.client(ResolvePhoneRequest(phone=phone))
        except Exception as exc:
            return f"phone +{phone} not resolved: {exc}"
        users = getattr(result, "users", []) or []
        if not users:
            return f"phone +{phone}: no user found"
        u = users[0]
        return (
            f"phone +{phone} → user id={u.id} · @{getattr(u, 'username', '') or '-'} "
            f"· {get_display_name(u) or ''}"
        )
