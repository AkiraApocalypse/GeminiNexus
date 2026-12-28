"""Мост, действия: чтение, поиск, реакции, закрепы, удаление и скачивание сообщений."""

import re
import os
import time
import base64
import asyncio
import shutil
import tempfile
import contextlib
from datetime import datetime, timezone
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.utils import get_display_name, get_peer_id
from gnx import safe_fs as gnx_safe_fs
from gnx.base import VIDEO_LIGHT_OVER, _PictureB64, logger
from gnx.bridge.catalog import _BRIDGE_REQUEST, BridgeActionError, BridgeResult, CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES


class BridgeTgMessagesMixin:
    async def _tg_act_message_stats(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        reply_user_ref = ctx.reply_user_ref
        return await self._build_codex_message_stats_summary(
            current_chat_id,
            raw_target=str(action.get("target") or "current_chat"),
            reply_user_ref=reply_user_ref,
            limit=action.get("limit") or 2000,
            top=action.get("top") or 20,
        )

    async def _tg_act_history_delete(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        history_result = await self._delete_codex_bridge_history(
            target_peer,
            revoke=bool(action.get("revoked")),
            just_clear=(
                bool(action.get("just_clear"))
                if action.get("just_clear") is not None
                else True
            ),
        )
        label = utils.escape_html(
            get_display_name(history_result["peer"])
            or str(int(get_peer_id(history_result["peer"])))
        )
        details = [
            f"• history cleared: <b>{label}</b>",
            f"• Cleanup loops: <code>{int(history_result['loops'])}</code>",
        ]
        if int(history_result.get("deleted") or 0) > 0:
            details.append(
                f"• Approx deleted: <code>{int(history_result['deleted'])}</code>"
            )
        details.append(
            f"• mode: <code>{'clear only' if history_result['just_clear'] else 'full request'}</code>"
        )
        if history_result["revoke"]:
            details.append("• <code>revoke=true</code>")
        return self._merge_codex_bridge_result(user_summary, "\n".join(details))

    async def _tg_act_message_get(self, ctx) -> BridgeResult:
        action = ctx.action
        try:
            default_limit = int(action.get("limit") or action.get("batch_count") or 5)
        except (TypeError, ValueError):
            default_limit = 5
        matches = await self._collect_codex_bridge_read_messages(
            ctx, default_limit=default_limit, max_limit=30
        )
        if not matches:
            return BridgeResult("<b>Messages:</b> <code>0</code>", data={"messages": [], "returned_count": 0})
        self._remember_codex_bridge_message_batch(
            ctx.current_chat_id,
            matches[:CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES],
            state_prefix="last_bridge_search",
        )
        lines = [f"<b>Messages:</b> <code>{len(matches)}</code>"]
        for index, item in enumerate(matches, 1):
            lines.append(await self._format_codex_bridge_message_read_line(item, index))
        return BridgeResult("\n".join(lines), data={"messages": self._bridge_message_records(matches), "returned_count": len(matches)})

    async def _tg_act_message_links(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        try:
            default_limit = int(action.get("limit") or action.get("batch_count") or 5)
        except (TypeError, ValueError):
            default_limit = 5
        matches = await self._collect_codex_bridge_read_messages(
            ctx, default_limit=default_limit, max_limit=30
        )
        if not matches:
            self._bridge_raise_no_matches("message_links", action)
        self._remember_codex_bridge_message_batch(
            ctx.current_chat_id,
            matches[:CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES],
            state_prefix="last_bridge_search",
        )
        lines = [f"<b>Message links:</b> <code>{len(matches)}</code>"]
        for index, item in enumerate(matches, 1):
            peer = item.get("peer")
            message = item.get("message")
            message_id = int(getattr(message, "id", 0) or 0)
            peer_title = utils.escape_html(
                get_display_name(peer) or str(int(get_peer_id(peer)))
                if peer is not None
                else "?"
            )
            link = self._format_codex_bridge_message_link(peer, message)
            if link:
                lines.append(
                    f"• {index}. <b>{peer_title}</b> · <code>{message_id}</code> · {utils.escape_html(link)}"
                )
            else:
                lines.append(
                    f"• {index}. <b>{peer_title}</b> · <code>{message_id}</code> · <i>no public/internal link available</i>"
                )
        return self._merge_codex_bridge_result(user_summary, "\n".join(lines))

    async def _tg_act_message_reactions_list(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        try:
            default_limit = int(action.get("limit") or action.get("batch_count") or 5)
        except (TypeError, ValueError):
            default_limit = 5
        try:
            top_limit = int(action.get("top") or 10)
        except (TypeError, ValueError):
            top_limit = 10
        top_limit = max(1, min(top_limit, 50))
        matches = await self._collect_codex_bridge_read_messages(
            ctx, default_limit=default_limit, max_limit=20
        )
        if not matches:
            self._bridge_raise_no_matches("message_reactions", action)
        self._remember_codex_bridge_message_batch(
            ctx.current_chat_id,
            matches[:CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES],
            state_prefix="last_bridge_search",
        )
        lines = [f"<b>Message reactions:</b> <code>{len(matches)}</code>"]
        for index, item in enumerate(matches, 1):
            peer = item.get("peer")
            message = item.get("message")
            message_id = int(getattr(message, "id", 0) or 0)
            peer_title = utils.escape_html(
                get_display_name(peer) or str(int(get_peer_id(peer)))
                if peer is not None
                else "?"
            )
            reactions_obj = getattr(message, "reactions", None)
            reaction_lines = []
            for reaction_result in (getattr(reactions_obj, "results", None) or [])[
                :top_limit
            ]:
                reaction_name = self._format_codex_reaction_item(
                    getattr(reaction_result, "reaction", None)
                )
                count = int(getattr(reaction_result, "count", 0) or 0)
                reaction_lines.append(
                    f"{utils.escape_html(reaction_name)} <code>{count}</code>"
                )
            recent_lines = []
            for recent in (getattr(reactions_obj, "recent_reactions", None) or [])[
                :top_limit
            ]:
                reaction_name = self._format_codex_reaction_item(
                    getattr(recent, "reaction", None)
                )
                peer_id = getattr(recent, "peer_id", None)
                peer_text = ""
                if peer_id is not None:
                    with contextlib.suppress(Exception):
                        peer_text = str(int(get_peer_id(peer_id)))
                recent_lines.append(
                    utils.escape_html(reaction_name)
                    + (f" by <code>{peer_text}</code>" if peer_text else "")
                )
            if reaction_lines:
                lines.append(
                    f"• {index}. <b>{peer_title}</b> · msg <code>{message_id}</code> · "
                    + " · ".join(reaction_lines)
                )
            else:
                lines.append(
                    f"• {index}. <b>{peer_title}</b> · msg <code>{message_id}</code> · no reactions"
                )
            if recent_lines:
                lines.append("  recent: " + " · ".join(recent_lines))
        return self._merge_codex_bridge_result(user_summary, "\n".join(lines))

    async def _tg_act_message_replies_list(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        try:
            source_limit = int(action.get("batch_count") or 3)
        except (TypeError, ValueError):
            source_limit = 3
        try:
            reply_limit = int(action.get("limit") or 20)
        except (TypeError, ValueError):
            reply_limit = 20
        source_limit = max(1, min(source_limit, 10))
        reply_limit = max(1, min(reply_limit, 50))
        sources = await self._collect_codex_bridge_read_messages(
            ctx, default_limit=source_limit, max_limit=source_limit
        )
        if not sources:
            return user_summary or self.strings["codex_tg_action_done"].format(
                "message_replies:no_source"
            )
        lines = [f"<b>Message replies:</b> sources <code>{len(sources)}</code>"]
        remembered = []
        for source_index, source in enumerate(sources, 1):
            peer = source.get("peer")
            message = source.get("message")
            message_id = int(getattr(message, "id", 0) or 0)
            peer_title = utils.escape_html(
                get_display_name(peer) or str(int(get_peer_id(peer)))
                if peer is not None
                else "?"
            )
            replies = []
            try:
                async for reply in self.client.iter_messages(
                    peer, limit=reply_limit, reply_to=message_id
                ):
                    if int(getattr(reply, "id", 0) or 0) == message_id:
                        continue
                    sender = getattr(reply, "sender", None)
                    if sender is None:
                        with contextlib.suppress(Exception):
                            sender = await reply.get_sender()
                    replies.append(
                        {
                            "peer": peer,
                            "message": reply,
                            "sender": sender,
                            "text": getattr(reply, "raw_text", None)
                            or getattr(reply, "message", None)
                            or (
                                "[media]"
                                if getattr(reply, "media", None) is not None
                                else ""
                            ),
                        }
                    )
                    if len(replies) >= reply_limit:
                        break
            except TypeError:
                request_cls = getattr(tl_functions.messages, "GetRepliesRequest", None)
                if request_cls is None:
                    raise RuntimeError(
                        "message replies listing is not supported by this Telegram client"
                    )
                resp = await self._call_codex_tl_request(
                    request_cls,
                    peer=peer,
                    msg_id=message_id,
                    offset_id=0,
                    offset_date=None,
                    add_offset=0,
                    limit=reply_limit,
                    max_id=0,
                    min_id=0,
                    hash=0,
                )
                for reply in list(getattr(resp, "messages", None) or [])[:reply_limit]:
                    sender = getattr(reply, "sender", None)
                    if sender is None:
                        with contextlib.suppress(Exception):
                            sender = await reply.get_sender()
                    replies.append(
                        {
                            "peer": peer,
                            "message": reply,
                            "sender": sender,
                            "text": getattr(reply, "raw_text", None)
                            or getattr(reply, "message", None)
                            or (
                                "[media]"
                                if getattr(reply, "media", None) is not None
                                else ""
                            ),
                        }
                    )
            remembered.extend(replies)
            lines.append(
                f"• source {source_index}: <b>{peer_title}</b> · msg <code>{message_id}</code> · replies <code>{len(replies)}</code>"
            )
            for reply_index, item in enumerate(replies[:10], 1):
                lines.append(
                    await self._format_codex_bridge_message_read_line(item, reply_index)
                )
            if len(replies) > 10:
                lines.append(f"  +replies: <code>{len(replies) - 10}</code>")
        if remembered:
            self._remember_codex_bridge_message_batch(
                ctx.current_chat_id,
                remembered[:CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES],
                state_prefix="last_bridge_search",
            )
        return self._bridge_result_with_messages(self._merge_codex_bridge_result(user_summary, "\n".join(lines)),
                                                 remembered)

    async def _tg_act_pinned_messages_list(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = await self._coerce_codex_bridge_peer_entity(ctx.target_peer)
        try:
            limit = int(action.get("limit") or 20)
        except (TypeError, ValueError):
            limit = 20
        limit = max(1, min(limit, 100))
        pinned_filter = getattr(tg_types, "InputMessagesFilterPinned", None)
        matches = []
        if pinned_filter is not None:
            async for message in self.client.iter_messages(
                target_peer, filter=pinned_filter(), limit=limit
            ):
                sender = getattr(message, "sender", None)
                if sender is None:
                    with contextlib.suppress(Exception):
                        sender = await message.get_sender()
                matches.append(
                    {
                        "peer": target_peer,
                        "message": message,
                        "sender": sender,
                        "text": getattr(message, "raw_text", None)
                        or getattr(message, "message", None)
                        or (
                            "[media]"
                            if getattr(message, "media", None) is not None
                            else ""
                        ),
                    }
                )
        else:
            async for message in self.client.iter_messages(
                target_peer, limit=min(limit * 10, 500)
            ):
                if not bool(getattr(message, "pinned", False)):
                    continue
                sender = getattr(message, "sender", None)
                if sender is None:
                    with contextlib.suppress(Exception):
                        sender = await message.get_sender()
                matches.append(
                    {
                        "peer": target_peer,
                        "message": message,
                        "sender": sender,
                        "text": getattr(message, "raw_text", None)
                        or getattr(message, "message", None)
                        or (
                            "[media]"
                            if getattr(message, "media", None) is not None
                            else ""
                        ),
                    }
                )
                if len(matches) >= limit:
                    break
        if not matches:
            return user_summary or self.strings["codex_tg_action_done"].format(
                "pinned_messages:none"
            )
        self._remember_codex_bridge_message_batch(
            ctx.current_chat_id,
            matches[:CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES],
            state_prefix="last_bridge_search",
        )
        peer_title = utils.escape_html(
            get_display_name(target_peer) or str(int(get_peer_id(target_peer)))
        )
        lines = [f"<b>Pinned messages - {peer_title}:</b> <code>{len(matches)}</code>"]
        for index, item in enumerate(matches[:limit], 1):
            lines.append(await self._format_codex_bridge_message_read_line(item, index))
        return self._bridge_result_with_messages(self._merge_codex_bridge_result(user_summary, "\n".join(lines)),
                                                 matches[:limit])

    async def _tg_act_message_search(self, ctx) -> BridgeResult:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        search_limit = self._resolve_codex_message_search_scan_limit(action)
        summary, matches = await self._build_codex_message_search_summary(
            current_chat_id,
            str(action.get("query") or ""),
            action=action,
            raw_target=str(action.get("target") or "current_chat"),
            reply_user_ref=reply_user_ref,
            reply_to_source=reply_to_source,
            limit=search_limit,
        )
        if matches:
            self._remember_codex_bridge_message_batch(
                current_chat_id,
                matches[:CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES],
                state_prefix="last_bridge_search",
            )
        reply_text = self._truncate_codex_bridge_outbound_text(
            str(action.get("reply_text") or "").strip()
        )
        if reply_text and matches:
            reply_total = self._resolve_codex_message_search_reply_total(
                action, len(matches)
            )
            selected_matches = matches[:reply_total]
            for item in selected_matches:
                await self.client.send_message(
                    item["peer"],
                    reply_text,
                    reply_to=int(getattr(item["message"], "id", 0) or 0),
                    parse_mode=None,
                    link_preview=False,
                )
            if len(selected_matches) == 1:
                first_match = selected_matches[0]
                reply_details = (
                    "• replied\n"
                    f"• Peer: <b>{utils.escape_html(get_display_name(first_match['peer']) or str(int(get_peer_id(first_match['peer']))))}</b>\n"
                    f"• Message ID: <code>{int(getattr(first_match['message'], 'id', 0) or 0)}</code>\n"
                    f"• Reply text: <code>{utils.escape_html(reply_text)}</code>"
                )
            else:
                lines = [
                    "• replied",
                    f"• Reply text: <code>{utils.escape_html(reply_text)}</code>",
                    f"• replied: <code>{len(selected_matches)}</code>",
                ]
                if action.get("reply_all"):
                    lines.append("• mode: <code>reply all matches</code>")
                elif (
                    isinstance(action.get("reply_count"), int)
                    and action.get("reply_count") > 1
                ):
                    lines.append(
                        f"• requested: <code>{int(action.get('reply_count'))}</code>"
                    )
                elif isinstance(action.get("reply_min"), int) or isinstance(
                    action.get("reply_max"), int
                ):
                    reply_min = int(
                        action.get("reply_min") or action.get("reply_max") or 1
                    )
                    reply_max = int(
                        action.get("reply_max") or action.get("reply_min") or reply_min
                    )
                    lines.append(f"• range: <code>{reply_min}-{reply_max}</code>")
                for item in selected_matches[:10]:
                    peer_title = utils.escape_html(
                        get_display_name(item["peer"])
                        or str(int(get_peer_id(item["peer"])))
                    )
                    message_id = int(getattr(item["message"], "id", 0) or 0)
                    snippet = self._format_codex_bridge_message_snippet(
                        item.get("text") or "", limit=90
                    )
                    lines.append(
                        f"• <b>{peer_title}</b> · <code>{message_id}</code> · <code>{snippet}</code>"
                    )
                if len(selected_matches) > 10:
                    lines.append(
                        f"• +replied: <code>{len(selected_matches) - 10}</code>"
                    )
                reply_details = "\n".join(lines)
            return BridgeResult(reply_details, data={"messages": self._bridge_message_records(matches), "returned_count": len(matches), "replied_count": len(selected_matches)}, effect="write")
        return BridgeResult(summary, data={"messages": self._bridge_message_records(matches), "returned_count": len(matches)})

    @staticmethod
    def _bridge_raise_no_matches(kind: str, action: dict) -> None:
        action = action or {}
        ids = action.get("message_ids") or action.get("message_id") or action.get("ids")
        query = str(action.get("query") or "").strip()
        if ids:
            why = (f"message_ids {ids} were not found in this chat (deleted? the owner's command is deleted "
                   "right after it runs - reply to other messages)")
        elif query:
            why = f"no message matched query {query[:80]!r}"
        else:
            why = "no target messages were selected - pass message_ids (from session.message.history) or query"
        raise BridgeActionError("NO_MATCHES", f"{kind}: {why}. Nothing was done.")

    async def _tg_act_reply_batch(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        reply_to = ctx.reply_to
        matches, explicit_ids = await self._collect_codex_batch_message_targets(
            current_chat_id,
            action,
            reply_to_source=reply_to or (reply_to_source if action.get("reply_to_source") else None),
            reply_user_ref=reply_user_ref,
            default_limit=10,
        )
        if not matches:
            self._bridge_raise_no_matches("reply_batch", action)
        reply_total = self._resolve_codex_batch_action_total(
            action,
            len(matches),
            default_all_if_multiple=explicit_ids,
        )
        selected_matches = matches[:reply_total]
        reply_text_value = self._truncate_codex_bridge_outbound_text(
            str(action.get("reply_text") or "").strip()
        )
        for item in selected_matches:
            await self.client.send_message(
                item["peer"],
                reply_text_value,
                reply_to=int(getattr(item["message"], "id", 0) or 0),
                parse_mode=None,
                link_preview=False,
            )
        lines = [
            "• replied",
            f"• Reply text: <code>{utils.escape_html(reply_text_value)}</code>",
            f"• replied: <code>{len(selected_matches)}</code>",
        ]
        if action.get("batch_all"):
            lines.append("• mode: <code>reply all</code>")
        elif (
            isinstance(action.get("batch_count"), int) and action.get("batch_count") > 1
        ):
            lines.append(f"• requested: <code>{int(action.get('batch_count'))}</code>")
        elif isinstance(action.get("batch_min"), int) or isinstance(
            action.get("batch_max"), int
        ):
            batch_min = int(action.get("batch_min") or action.get("batch_max") or 1)
            batch_max = int(
                action.get("batch_max") or action.get("batch_min") or batch_min
            )
            lines.append(f"• range: <code>{batch_min}-{batch_max}</code>")
        for item in selected_matches[:10]:
            peer_title = utils.escape_html(
                get_display_name(item["peer"]) or str(int(get_peer_id(item["peer"])))
            )
            message_id = int(getattr(item["message"], "id", 0) or 0)
            snippet = self._format_codex_bridge_message_snippet(
                item.get("text") or "", limit=90
            )
            lines.append(
                f"• <b>{peer_title}</b> · <code>{message_id}</code> · <code>{snippet}</code>"
            )
        if len(selected_matches) > 10:
            lines.append(f"• +replied: <code>{len(selected_matches) - 10}</code>")
        return self._merge_codex_bridge_result(user_summary, "\n".join(lines))

    async def _tg_act_message_react(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        implicit_limit_batch = (
            isinstance(action.get("limit"), int)
            and int(action.get("limit")) > 1
            and (
                bool(action.get("reply_to_source"))
                or not str(action.get("query") or "").strip()
            )
        )
        wants_batch = (
            action.get("batch_all")
            or (
                isinstance(action.get("batch_count"), int)
                and int(action.get("batch_count")) > 1
            )
            or isinstance(action.get("batch_min"), int)
            or isinstance(action.get("batch_max"), int)
            or implicit_limit_batch
        )
        use_reply = (
            reply_to_source
            if (action.get("reply_to_source") and not wants_batch)
            else None
        )
        matches, explicit_ids = await self._collect_codex_batch_message_targets(
            current_chat_id,
            action,
            reply_to_source=use_reply,
            reply_user_ref=reply_user_ref,
            default_limit=max(15, int(action.get("batch_count") or 0) * 2 or 15),
        )
        if not matches:
            self._bridge_raise_no_matches("message_react", action)
        react_total = self._resolve_codex_batch_action_total(
            action,
            len(matches),
            default_all_if_multiple=explicit_ids,
        )
        if react_total <= 1 and implicit_limit_batch:
            react_total = min(len(matches), int(action.get("limit") or 1))
        selected_matches = matches[:react_total]
        applied = []
        for index, item in enumerate(selected_matches):
            reaction_items = self._pick_codex_message_reaction_items(
                action, index=index
            )
            await self._send_codex_message_reaction(
                item["peer"],
                int(getattr(item["message"], "id", 0) or 0),
                reaction_items,
            )
            applied.append((item, reaction_items))
        lines = [
            (
                "• reactions cleared"
                if self._is_codex_message_reaction_clear(action)
                else "• reactions set"
            ),
            f"• reacted: <code>{len(applied)}</code>",
        ]
        if self._is_codex_message_reaction_clear(action):
            lines.append("• mode: <code>remove</code>")
        elif (
            bool(action.get("random_reaction"))
            or str(action.get("reaction") or "").strip().lower() == "random"
        ):
            lines.append("• mode: <code>random</code>")
        elif str(action.get("reaction") or "").strip():
            lines.append(
                f"• reaction: <code>{utils.escape_html(str(action.get('reaction') or '').strip())}</code>"
            )
        elif action.get("reactions"):
            lines.append(
                "• pool: <code>{}</code>".format(
                    utils.escape_html(
                        ", ".join(
                            str(item) for item in (action.get("reactions") or [])[:8]
                        )
                    )
                )
            )
        if action.get("batch_all"):
            lines.append("• mode: <code>react all</code>")
        elif (
            isinstance(action.get("batch_count"), int) and action.get("batch_count") > 1
        ):
            lines.append(f"• requested: <code>{int(action.get('batch_count'))}</code>")
        elif isinstance(action.get("batch_min"), int) or isinstance(
            action.get("batch_max"), int
        ):
            batch_min = int(action.get("batch_min") or action.get("batch_max") or 1)
            batch_max = int(
                action.get("batch_max") or action.get("batch_min") or batch_min
            )
            lines.append(f"• range: <code>{batch_min}-{batch_max}</code>")
        for item, reaction_items in applied[:10]:
            peer_title = utils.escape_html(
                get_display_name(item["peer"]) or str(int(get_peer_id(item["peer"])))
            )
            message_id = int(getattr(item["message"], "id", 0) or 0)
            reaction_text = (
                "removed"
                if not reaction_items
                else ", ".join(
                    self._format_codex_reaction_item(entry) for entry in reaction_items
                )
            )
            lines.append(
                f"• <b>{peer_title}</b> · <code>{message_id}</code> · <code>{utils.escape_html(reaction_text)}</code>"
            )
        if len(applied) > 10:
            lines.append(f"• +reacted: <code>{len(applied) - 10}</code>")
        return self._merge_codex_bridge_result(user_summary, "\n".join(lines))

    async def _tg_act_messages_delete(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        message_ids = list(action.get("message_ids") or [])
        if not message_ids:
            raise RuntimeError(
                "telegram_messages_delete requires non-empty message_ids"
            )
        await self.client.delete_messages(target_peer, message_ids)
        return user_summary or self.strings["codex_tg_action_done"].format(
            f"messages_delete:{len(message_ids)}"
        )

    async def _tg_act_message_pin(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        reply_to_source = ctx.reply_to_source
        target_peer = ctx.target_peer
        is_current_chat = ctx.is_current_chat
        message_ids = list(action.get("message_ids") or [])
        if not message_ids and action.get("reply_to_source") and is_current_chat:
            source_id = int(reply_to_source or 0)
            if source_id:
                message_ids = [source_id]
        if not message_ids:
            raise RuntimeError("telegram_message_pin requires non-empty message_ids")
        notify = bool(action.get("notify"))
        pinned, failures = [], []
        for raw_id in message_ids:
            try:
                mid = int(raw_id)
                await self.client.pin_message(target_peer, mid, notify=notify)
                pinned.append(mid)
            except Exception as exc:
                failures.append((raw_id, self._format_codex_bridge_send_error_reason(exc)))
        if not pinned:
            reason = failures[0][1] if failures else "no ids"
            raise RuntimeError(f"telegram_message_pin failed for all provided ids: {reason}")
        text = user_summary or self.strings["codex_tg_action_done"].format(
            f"message_pin:{pinned[0]}" if len(pinned) == 1 else f"message_pin:{len(pinned)}"
        )
        if failures:
            text += "\n" + utils.escape_html(
                "Не закреплены: " + ", ".join(f"{item} ({reason})" for item, reason in failures[:10]))
        return self._bridge_batch_result(text, done=pinned, failures=failures)

    async def _tg_act_message_unpin(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        reply_to_source = ctx.reply_to_source
        target_peer = ctx.target_peer
        is_current_chat = ctx.is_current_chat
        message_ids = list(action.get("message_ids") or [])
        if not message_ids and action.get("reply_to_source") and is_current_chat:
            source_id = int(reply_to_source or 0)
            if source_id:
                message_ids = [source_id]
        if not message_ids:
            raise RuntimeError("telegram_message_unpin requires non-empty message_ids")
        unpinned = []
        for raw_id in message_ids:
            with contextlib.suppress(Exception):
                mid = int(raw_id)
                await self.client.unpin_message(target_peer, mid)
                unpinned.append(mid)
        if not unpinned:
            raise RuntimeError("telegram_message_unpin failed for all provided ids")
        if len(unpinned) == 1:
            return user_summary or self.strings["codex_tg_action_done"].format(
                f"message_unpin:{unpinned[0]}"
            )
        return user_summary or self.strings["codex_tg_action_done"].format(
            f"message_unpin:{len(unpinned)}"
        )

    async def _tg_act_message_pin_batch(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        search_action = self._build_codex_message_source_action(action)
        matches, explicit_ids = await self._collect_codex_batch_message_targets(
            current_chat_id,
            search_action,
            reply_to_source=(
                reply_to_source if search_action.get("reply_to_source") else None
            ),
            reply_user_ref=reply_user_ref,
            default_limit=10,
        )
        if not matches:
            self._bridge_raise_no_matches("message_pin_batch", action)
        pin_total = self._resolve_codex_batch_action_total(
            action,
            len(matches),
            default_all_if_multiple=explicit_ids,
        )
        selected_matches = matches[:pin_total]
        operation = str(action.get("operation") or "pin").strip().lower() or "pin"
        processed, failures = [], []
        for item in selected_matches:
            message_id = int(getattr(item["message"], "id", 0) or 0)
            try:
                if operation == "unpin":
                    await self.client.unpin_message(item["peer"], message_id)
                else:
                    await self.client.pin_message(
                        item["peer"],
                        message_id,
                        notify=bool(action.get("notify")),
                    )
                processed.append(item)
            except Exception as exc:
                failures.append((message_id, self._format_codex_bridge_send_error_reason(exc)))
        if not processed:
            reason = failures[0][1] if failures else "nothing to pin"
            raise RuntimeError(f"telegram_message_pin_batch failed: {reason}")
        selected_matches = processed
        lines = [
            ("• unpinned" if operation == "unpin" else "• pinned"),
            f"• Messages processed: <code>{len(selected_matches)}</code>",
        ]
        for item in selected_matches[:10]:
            peer_title = utils.escape_html(
                get_display_name(item["peer"]) or str(int(get_peer_id(item["peer"])))
            )
            message_id = int(getattr(item["message"], "id", 0) or 0)
            snippet = self._format_codex_bridge_message_snippet(
                item.get("text") or "", limit=90
            )
            lines.append(
                f"• <b>{peer_title}</b> · <code>{message_id}</code> · <code>{snippet}</code>"
            )
        if len(selected_matches) > 10:
            lines.append(f"• +processed: <code>{len(selected_matches) - 10}</code>")
        failures += self._bridge_missing_ids(action, matches)
        if failures:
            lines.append("• Not done: " + utils.escape_html(
                ", ".join(f"{mid} ({reason})" for mid, reason in failures[:10])))
        return self._bridge_batch_result(
            self._merge_codex_bridge_result(user_summary, "\n".join(lines)),
            done=[int(getattr(item["message"], "id", 0) or 0) for item in selected_matches], failures=failures)

    async def _tg_act_message_translate(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        search_action = self._build_codex_message_source_action(action)
        matches, explicit_ids = await self._collect_codex_batch_message_targets(
            current_chat_id,
            search_action,
            reply_to_source=(
                reply_to_source if search_action.get("reply_to_source") else None
            ),
            reply_user_ref=reply_user_ref,
            default_limit=3,
        )
        if not matches:
            self._bridge_raise_no_matches("message_translate", action)
        translate_total = self._resolve_codex_batch_action_total(
            action,
            len(matches),
            default_all_if_multiple=explicit_ids,
        )
        selected_matches = matches[: max(1, min(translate_total, 5))]
        translated_items = []
        for item in selected_matches:
            source_text = str(item.get("text") or "").strip()
            if not source_text or source_text == "[media]":
                continue
            translated_text = await self._translate_codex_bridge_text(
                source_text,
                str(action.get("language") or "").strip(),
            )
            translated_text = self._truncate_codex_bridge_outbound_text(translated_text)
            translated_items.append((item, translated_text))
        if not translated_items:
            return user_summary or self.strings["codex_tg_action_done"].format(
                "message_translate:failed"
            )
        if bool(action.get("reply_with_translation")):
            if any(self._bridge_text_is_secret(translated_text) for _item, translated_text in translated_items):
                raise BridgeActionError(
                    "SECRET_TEXT",
                    "Refused: the translation carries a secret of this userbot (API key, token, session). It never "
                    "leaves through the bridge. Nothing was sent.",
                )
            for item, translated_text in translated_items:
                await self.client.send_message(
                    item["peer"],
                    translated_text,
                    reply_to=int(getattr(item["message"], "id", 0) or 0),
                    parse_mode=None,
                    link_preview=False,
                )
            lines = [
                "• translated+replied",
                f"• Translated: <code>{len(translated_items)}</code>",
                f"• Language: <code>{utils.escape_html(str(action.get('language') or '').strip())}</code>",
            ]
            return self._merge_codex_bridge_result(user_summary, "\n".join(lines))
        lines = [
            f"<b>Message translation:</b>",
            f"• Language: <code>{utils.escape_html(str(action.get('language') or '').strip())}</code>",
            f"• msgs: <code>{len(translated_items)}</code>",
        ]
        for item, translated_text in translated_items[:5]:
            peer_title = utils.escape_html(
                get_display_name(item["peer"]) or str(int(get_peer_id(item["peer"])))
            )
            message_id = int(getattr(item["message"], "id", 0) or 0)
            lines.append(f"• <b>{peer_title}</b> · <code>{message_id}</code>")
            lines.append(
                f"  <blockquote>{utils.escape_html(translated_text[:900])}</blockquote>"
            )
        return self._merge_codex_bridge_result(user_summary, "\n".join(lines))

    async def _tg_act_reaction_paid_send(self, ctx) -> str:
        raise BridgeActionError(
            "PAYMENTS_CLOSED",
            "Paid reactions spend the owner's Telegram Stars; the bridge never spends Stars. "
            "Use an ordinary reaction (telegram_message_react) or ask the owner to do it. Nothing was done.",
        )

    async def _tg_act_message_unpin_all(self, ctx) -> str:
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_message_unpin_all requires a target peer")
        request_cls = getattr(tl_functions.messages, "UnpinAllMessagesRequest", None)
        if request_cls is None:
            if not callable(getattr(self.client, "unpin_message", None)):
                raise RuntimeError(
                    "UnpinAllMessagesRequest not available and unpin_message helper missing"
                )
            pinned = []
            with contextlib.suppress(Exception):
                async for msg in self.client.iter_messages(
                    target_peer, filter=tg_types.InputMessagesFilterPinned, limit=200
                ):
                    pinned.append(int(getattr(msg, "id", 0) or 0))
            for mid in pinned:
                with contextlib.suppress(Exception):
                    await self.client.unpin_message(target_peer, mid)
            tech = f"• unpinned (fallback): <code>{len(pinned)}</code>"
        else:
            await self._call_codex_tl_request(request_cls, peer=target_peer)
            tech = "• all pinned messages removed"
        fallback = self.strings["codex_tg_action_done"].format("message_unpin_all")
        return self._merge_codex_bridge_result(user_summary, tech) or fallback

    async def _tg_act_global_search(self, ctx) -> BridgeResult:
        action = ctx.action
        query = str(action.get("query") or "").strip()
        if not query and not action.get("filter"):
            raise BridgeActionError("INVALID_ARGUMENT", "query or a media filter is required for global search")
        limit = max(1, min(int(action.get("limit") or 25), 100))
        search_filter, filter_key = self._resolve_global_search_filter(ctx, action, query)
        offset_peer = tg_types.InputPeerEmpty()
        if action.get("offset_peer"):
            raw_peer = action["offset_peer"]
            if isinstance(raw_peer, str) and raw_peer.lstrip("-").isdigit():
                raw_peer = int(raw_peer)
            offset_peer = await asyncio.wait_for(self.client.get_input_entity(raw_peer), timeout=30)
        dates = {"min_date": None, "max_date": None}
        for key in dates:
            if action.get(key):
                try:
                    value = datetime.fromisoformat(str(action[key]).replace("Z", "+00:00"))
                    dates[key] = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
                except ValueError as exc:
                    raise BridgeActionError("INVALID_ARGUMENT", f"{key} must be an ISO date or datetime") from exc
        if all(dates.values()) and dates["min_date"] > dates["max_date"]:
            raise BridgeActionError("INVALID_ARGUMENT", "min_date must not be after max_date")
        response = await asyncio.wait_for(self.client(tl_functions.messages.SearchGlobalRequest(
            q=query, filter=search_filter, min_date=dates["min_date"], max_date=dates["max_date"],
            offset_rate=int(action.get("offset_rate") or 0), offset_peer=offset_peer,
            offset_id=int(action.get("offset_id") or 0), limit=limit,
        )), timeout=60)
        messages = list(getattr(response, "messages", []) or [])
        entities = {int(get_peer_id(entity)): entity for entity in
                    list(getattr(response, "users", []) or []) + list(getattr(response, "chats", []) or [])}
        matches = []
        for msg in messages:
            peer = getattr(msg, "peer_id", None)
            if peer is not None and getattr(msg, "id", None):
                matches.append({"peer": entities.get(int(get_peer_id(peer)), peer), "message": msg})
        matches = self._bridge_drop_secret_chats(matches)
        records = self._bridge_message_records(matches, limit=limit)
        next_cursor = None
        next_rate = getattr(response, "next_rate", None)
        if records and next_rate is not None:
            next_cursor = {"offset_rate": next_rate, "offset_peer": records[-1]["chat_id"], "offset_id": records[-1]["message_id"]}
        data = {"messages": records, "returned_count": len(records), "query": query,
                "filter": filter_key, "scope": "telegram_global_search", "next_cursor": next_cursor}
        text = "<b>Глобальный поиск</b>\n" + "\n".join(
            f"• <code>{row['chat_id']}:{row['message_id']}</code> · {utils.escape_html(row['text'][:180])}" for row in records
        )
        return BridgeResult(text, data=data, effect="read")

    async def _tg_act_message_history_get(self, ctx) -> BridgeResult:
        action = ctx.action
        peer = ctx.target_peer
        if peer is None:
            peer = await self._bridge_resolve_peer_arg(ctx, keys=("target", "peer", "chat"))
        limit = max(1, min(int(action.get("limit") or 20), 100))
        kwargs = {"limit": limit + 1, "offset_id": int(action.get("offset_id") or 0)}
        for key in ("min_id", "max_id", "reply_to"):
            if action.get(key):
                kwargs[key] = int(action[key])
        if "reply_to" not in kwargs and int(getattr(ctx, "topic_id", 0) or 0) > 1 and (
            getattr(ctx, "is_current_chat", False) or str(action.get("topic_id") or "").strip()
        ):
            kwargs["reply_to"] = int(ctx.topic_id)
        kwargs["reverse"] = bool(action.get("reverse", False))
        if action.get("query"):
            kwargs["search"] = str(action["query"])
        if action.get("filter"):
            kwargs["filter"] = self._bridge_message_filter(action["filter"])
        target_user_label = None
        from_user_notice = None
        raw_from = str(action.get("from_user") or "").strip()
        if raw_from:
            normalized_from = re.sub(r"\s+", "_", raw_from.lower())
            if normalized_from in getattr(self, "_BRIDGE_PLACEHOLDER_USERNAMES", ()):
                current_chat_id = getattr(ctx, "current_chat_id", None)
                reply_ref = (
                    getattr(ctx, "reply_user_ref", "")
                    or self._get_codex_reply_user_ref(None, chat_id=current_chat_id)
                    or ""
                ).strip()
                if reply_ref:
                    kwargs["from_user"] = await self.client.get_input_entity(reply_ref)
                    target_user_label = f"reply_user ({reply_ref})"
                    from_user_notice = f"Шаблон '{raw_from}' заменен на автора сообщения из реплая ({reply_ref})."
                else:
                    from_user_notice = (
                        f"Шаблон '{raw_from}' проигнорирован. Показана общая история чата."
                    )
            else:
                kwargs["from_user"] = await self._bridge_resolve_peer_arg(
                    ctx, keys=("from_user",), fallback_to_target=False
                )
                target_user_label = raw_from
        if action.get("offset_date"):
            try:
                value = datetime.fromisoformat(str(action["offset_date"]).replace("Z", "+00:00"))
                kwargs["offset_date"] = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
            except ValueError as exc:
                raise BridgeActionError("INVALID_ARGUMENT", "offset_date must be an ISO date or datetime") from exc
        messages = list(await asyncio.wait_for(self.client.get_messages(peer, **kwargs), timeout=60) or [])
        more = len(messages) > limit
        messages = messages[:limit]
        matches = [{"peer": peer, "message": msg} for msg in messages if getattr(msg, "id", None)]
        records = self._bridge_message_records(matches, limit=limit)
        data = {
            "messages": records, "returned_count": len(records),
            "chat_id": int(get_peer_id(peer)),
            "next_offset_id": messages[-1].id if more and messages else None,
        }
        if from_user_notice:
            data["notice"] = from_user_notice

        if not records:
            if target_user_label:
                text = (
                    f"<b>Сообщения не найдены</b>\n"
                    f"В чате не найдено сообщений от пользователя <code>{utils.escape_html(str(target_user_label))}</code>. "
                    "Проверьте правильность никнейма/ID, используйте 'reply_user' (при ответе на сообщение) "
                    "или опустите параметр from_user, чтобы получить общую историю чата."
                )
            elif action.get("query"):
                text = (
                    f"<b>Сообщения не найдены</b>\n"
                    f"По поисковому запросу <code>{utils.escape_html(str(action['query']))}</code> ничего не найдено."
                )
            else:
                text = "<b>Сообщения не найдены</b>\nВ этом чате нет сообщений по заданным критериям."
        else:
            header = "<b>Сообщения</b>"
            if target_user_label:
                header += f" (от <code>{utils.escape_html(str(target_user_label))}</code>)"
            if from_user_notice:
                header += f"\n<i>ℹ️ {utils.escape_html(from_user_notice)}</i>"
            lines = []
            for row in records:
                s_name = row.get("sender_name")
                s_link = row.get("sender_link")
                s_id = row.get("sender_id")
                if s_name and s_link:
                    author = f'<a href="{s_link}">{utils.escape_html(s_name)}</a>'
                elif s_name:
                    author = utils.escape_html(s_name)
                elif s_link:
                    author = f'<a href="{s_link}">id:{s_id}</a>'
                elif s_id:
                    author = f"id:{s_id}"
                else:
                    author = ""
                prefix = f"• <code>{row['message_id']}</code>"
                if author:
                    prefix += f" · {author}"
                lines.append(f"{prefix}: {utils.escape_html(row['text'][:180])}")
            text = header + "\n" + "\n".join(lines)
        return BridgeResult(text, data=data, effect="read")

    async def _tg_act_public_search(self, ctx) -> BridgeResult:
        action = ctx.action
        query = str(action.get("query") or "").strip()
        if not query:
            raise BridgeActionError("INVALID_ARGUMENT", "query is required for public search")
        limit = max(1, min(int(action.get("limit") or 20), 100))
        response = await asyncio.wait_for(
            self.client(tl_functions.contacts.SearchRequest(q=query, limit=limit)), timeout=30
        )
        entities = list(getattr(response, "users", []) or []) + list(getattr(response, "chats", []) or [])
        records = [{
            "chat_id": int(get_peer_id(entity)), "title": get_display_name(entity) or "",
            "username": getattr(entity, "username", None),
        } for entity in entities[:limit]]
        data = {"peers": records, "returned_count": len(records), "scope": "public", "query": query}
        text = "<b>Публичный поиск</b>\n" + "\n".join(
            f"• <code>{item['chat_id']}</code> · {utils.escape_html(item['title'])}" for item in records
        )
        return BridgeResult(text, data=data, effect="read")

    async def _tg_act_media_download(self, ctx) -> BridgeResult:
        action = ctx.action
        ids = action.get("message_ids") or []
        if not isinstance(ids, list) or not 1 <= len(ids) <= 20 or any(type(mid) is not int or mid <= 0 for mid in ids):
            raise BridgeActionError("INVALID_ARGUMENT", "message_ids must contain 1..20 positive IDs from one chat")
        ids = list(dict.fromkeys(ids))
        peer = ctx.target_peer
        if peer is None:
            peer = await self._bridge_resolve_peer_arg(ctx, keys=("target",))
        chat_id = int(get_peer_id(peer))
        max_bytes = max(1, int(self.config.get("bridge_max_file_mb") or 100)) * 1024 * 1024
        timeout = max(1, min(int(action.get("timeout") or 120), 600))
        deadline = time.monotonic() + timeout
        messages = await asyncio.wait_for(self.client.get_messages(peer, ids=ids), timeout=min(30, timeout))
        by_id = {msg.id: msg for msg in (messages or []) if getattr(msg, "id", None)}
        origin = getattr(_BRIDGE_REQUEST.get(), "origin_chat_id", 0) or ctx.current_chat_id
        workspace = await utils.run_sync(self._get_chat_workspace, origin, "gemini")
        directory = None
        files, errors = [], []

        def progress(received, total):
            if received > max_bytes or (total and total > max_bytes):
                raise BridgeActionError("FILE_TOO_LARGE", "File exceeds the bridge_max_file_mb option")

        def note_error(mid, exc):
            errors.append({"chat_id": chat_id, "message_id": mid,
                           "code": getattr(exc, "code", "DOWNLOAD_TIMEOUT" if isinstance(exc, asyncio.TimeoutError) else "DOWNLOAD_FAILED"),
                           "message": str(exc)[:300] or type(exc).__name__})

        targets = []
        for mid in ids:
            try:
                msg = by_id.get(mid)
                if msg is None:
                    raise BridgeActionError("MESSAGE_NOT_FOUND", f"Message {mid} was not found")
                found = [item for item in await self._message_attachments(msg)
                         if getattr(item, "file", None) is not None
                         and (getattr(item, "document", None) or getattr(item, "photo", None))]
                if not found:
                    raise BridgeActionError("NO_MEDIA", f"Message {mid} has no downloadable file or photo")
                self._bridge_check_resend(found)
                found = found[:self._RICH_MEDIA_MAX]
                targets.extend((mid, f"{mid}_{number}_" if len(found) > 1 else f"{mid}_", item)
                               for number, item in enumerate(found, 1))
            except Exception as exc:
                note_error(mid, exc)

        for mid, prefix, msg in targets:
            path = None
            complete = False
            try:
                info = msg.file
                progress(0, getattr(info, "size", None) or 0)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise BridgeActionError("DOWNLOAD_TIMEOUT", "Download time budget exhausted")
                if directory is None:
                    directory = await utils.run_sync(tempfile.mkdtemp, prefix="tg-download-", dir=workspace)
                filename = self._sanitize_attachment_filename(
                    action.get("filename") if len(targets) == 1 else "",
                    fallback=self._sanitize_attachment_filename(
                        getattr(info, "name", None), fallback=f"media{getattr(info, 'ext', None) or '.bin'}"
                    ),
                )[:160]
                path = os.path.join(directory, f"{prefix}{filename}")
                saved, size = await asyncio.wait_for(
                    self._download_into_workspace(msg, directory, f"{prefix}{filename}", workspace,
                                                  progress_callback=progress),
                    timeout=remaining,
                )
                if not saved:
                    raise BridgeActionError("DOWNLOAD_EMPTY", "Telegram returned no file")
                progress(size, size)
                if size == 0:
                    raise BridgeActionError("DOWNLOAD_EMPTY", "Telegram returned an empty file")
                files.append({
                    "chat_id": chat_id, "message_id": mid,
                    "path": os.path.relpath(path, workspace), "absolute_path": path,
                    "filename": os.path.basename(path), "size": size,
                    "mime_type": getattr(info, "mime_type", None),
                })
                complete = True
            except Exception as exc:
                note_error(mid, exc)
            finally:
                if path and not complete:
                    with contextlib.suppress(OSError):
                        if gnx_safe_fs:
                            gnx_safe_fs.remove(path, workspace)
                        else:
                            await utils.run_sync(os.unlink, path)
        watches_video = self._agent_watches_video()
        if watches_video:
            for item in files:
                light = await self._workspace_light_video(item["absolute_path"], workspace)
                if light:
                    item["light_path"] = light
        data = {"files": files, "downloaded_count": len(files), "errors": errors}
        text = f"<b>Скачано файлов:</b> {len(files)}"
        for item in files:
            text += f"\n• <code>{utils.escape_html(item['absolute_path'])}</code> · {item['size']} bytes"
        pictures, notes = await self._bridge_media_pictures(files, workspace, watches_video=watches_video)
        if pictures:
            data["images"] = pictures
        if notes:
            text += "\n" + "\n".join(utils.escape_html(line) for line in notes)
        return BridgeResult(text, data=data, ok=not errors,
                            status="partial" if files and errors else None, effect="local_write")

    _MEDIA_PICTURES_MAX = 6
    _MEDIA_PICTURE_BYTES = 3 * 1024 * 1024
    _MEDIA_PICTURES_TOTAL_BYTES = 5 * 1024 * 1024
    _MEDIA_VIDEO_BYTES = 64 * 1024 * 1024
    _MEDIA_VIDEO_FRAMES = 3
    _IMAGE_BRANDS = (b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1", b"avif", b"avis")

    @classmethod
    def _media_kind(cls, head: bytes) -> str:
        if head[:3] == b"\xff\xd8\xff":
            return "image/jpeg"
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return "image/png"
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return "image/webp"
        if head[4:8] == b"ftyp":
            size = int.from_bytes(head[:4], "big")
            if len(head) < 12 or not 16 <= size <= 1024:
                return ""
            return "" if head[8:12] in cls._IMAGE_BRANDS else "video"
        if head[:4] == b"\x1a\x45\xdf\xa3":
            return "video"
        return ""

    @staticmethod
    def _write_private_file(path: str, raw: bytes) -> None:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)

    @staticmethod
    def _video_container(head: bytes) -> str:
        return "mov" if head[4:8] == b"ftyp" else "matroska"

    async def _bridge_media_pictures(self, files, workspace, *, watches_video: bool = False) -> tuple:
        pictures, notes, skipped = [], [], 0
        if not gnx_safe_fs:
            return pictures, notes
        limit = self._MEDIA_PICTURES_MAX

        spent = 0

        def add(mime, raw, alt) -> bool:
            nonlocal spent
            if spent + len(raw) > self._MEDIA_PICTURES_TOTAL_BYTES:
                return False
            spent += len(raw)
            pictures.append({"mime_type": mime, "data": _PictureB64(base64.b64encode(raw).decode("ascii")),
                             "alt": alt, "emoji_id": ""})
            return True

        for item in files or ():
            name = str(item.get("filename") or "")
            path = str(item.get("absolute_path") or "")
            head = await utils.run_sync(gnx_safe_fs.head_bytes, path, workspace, 16)
            kind = self._media_kind(head) if head else ""
            if not kind:
                continue
            light = str(item.get("light_path") or "")
            if kind == "video" and watches_video and (light or int(item.get("size") or 0) <= VIDEO_LIGHT_OVER):
                notes.append(f"{name}: a video; open it with read_file to watch and hear it whole: {light or path}"
                             + (" (a lighter copy of the original)." if light else "."))
                continue
            if len(pictures) >= limit:
                skipped += 1
                continue
            raw = await utils.run_sync(
                gnx_safe_fs.read_bytes, path, workspace,
                max_bytes=self._MEDIA_PICTURE_BYTES if kind.startswith("image/") else self._MEDIA_VIDEO_BYTES)
            if raw is None:
                notes.append(f"{name}: too big to attach as a picture, open the file instead: {path}")
                continue
            if kind.startswith("image/"):
                if not add(kind, raw, name):
                    skipped += 1
            elif kind == "video":
                frames_dir = tempfile.mkdtemp(prefix="gnx-frames-")
                copy = os.path.join(frames_dir, "video.mp4")
                frames = []
                try:
                    await utils.run_sync(self._write_private_file, copy, raw)
                    raw = None
                    try:
                        frames = await self._extract_video_keyframes(
                            copy, count=self._MEDIA_VIDEO_FRAMES, out_dir=frames_dir,
                            container=self._video_container(head)) or []
                    except Exception:
                        logger.debug("bridge: key frames of %s failed", name, exc_info=True)
                    shown = 0
                    for frame in frames:
                        if len(pictures) >= limit:
                            break
                        with open(frame, "rb") as fh:
                            if not add("image/jpeg", fh.read(self._MEDIA_PICTURE_BYTES), f"{name} (frame {shown + 1})"):
                                skipped += 1
                                break
                        shown += 1
                    if shown:
                        notes.append(f"{name}: a video, {shown} key frame(s) attached; the whole file is at {path}.")
                except OSError:
                    logger.debug("bridge: the private copy of %s could not be written", name, exc_info=True)
                finally:
                    shutil.rmtree(frames_dir, ignore_errors=True)
        if pictures:
            notes.insert(0, "Attached as pictures to this result, in order: "
                         + ", ".join(p["alt"] for p in pictures)
                         + ". Look at them here, no need to open the files.")
        if skipped:
            notes.append(f"{skipped} more file(s) not shown as pictures (at most {limit} pictures and "
                         f"{self._MEDIA_PICTURES_TOTAL_BYTES // (1024 * 1024)} MB at once); they are saved, open them by path.")
        return pictures, notes

    _UNSAFE_BUTTON_TYPE_NAMES = frozenset({
        "InlineButtonTypeBuy",
        "InlineButtonTypeUrlAuth",
        "InputInlineButtonTypeUrlAuth",
        "InlineButtonTypeWebView",
        "InlineButtonTypeGame",
        "InlineButtonTypeSwitchInline",
        "ButtonTypeSimpleWebView",
        "ButtonTypeRequestPeer",
        "InputButtonTypeRequestPeer",
        "ButtonTypeRequestPhone",
        "ButtonTypeRequestGeoLocation",
        "KeyboardButtonBuy",
        "KeyboardButtonUrlAuth",
        "KeyboardButtonWebView",
        "KeyboardButtonSimpleWebView",
        "KeyboardButtonRequestPeer",
        "KeyboardButtonGame",
    })

    @classmethod
    def _normalize_message_buttons(cls, message, *, include_raw: bool = False) -> list[dict]:
        markup = getattr(message, "reply_markup", None)
        rows = getattr(markup, "rows", None) if markup is not None else None
        if not rows:
            return []
        result = []
        flat_idx = 0
        for r_idx, row in enumerate(rows):
            buttons = getattr(row, "buttons", None) or ()
            for c_idx, btn in enumerate(buttons):
                text = str(getattr(btn, "text", "") or "").strip()
                btype_obj = getattr(btn, "type", None)
                tname = type(btype_obj).__name__ if btype_obj is not None else type(btn).__name__
                entry = {
                    "row": r_idx,
                    "col": c_idx,
                    "index": flat_idx,
                    "text": text,
                    "type": tname,
                }
                if tname in ("InlineButtonTypeUrl", "KeyboardButtonUrl"):
                    url = getattr(btype_obj, "url", None) if btype_obj is not None else getattr(btn, "url", None)
                    if url:
                        entry["url"] = str(url)
                elif tname in ("InlineButtonTypeCallback", "KeyboardButtonCallback"):
                    data = getattr(btype_obj, "data", None) if btype_obj is not None else getattr(btn, "data", None)
                    if isinstance(data, (bytes, bytearray)):
                        raw_bytes = bytes(data)
                        if include_raw:
                            entry["_raw_data"] = raw_bytes
                        from ..base import _has_secret_shape
                        if _has_secret_shape(raw_bytes):
                            entry["data_redacted"] = True
                        else:
                            entry["data_b64"] = base64.b64encode(raw_bytes).decode("ascii")
                            try:
                                entry["data"] = raw_bytes.decode("utf-8")[:128]
                            except UnicodeDecodeError:
                                pass
                elif tname in ("InlineButtonTypeCopy",):
                    copy_txt = getattr(btype_obj, "copy_text", None)
                    if copy_txt:
                        entry["copy_text"] = str(copy_txt)[:128]
                if include_raw:
                    entry["_btn"] = btn
                result.append(entry)
                flat_idx += 1
        return result

    @classmethod
    def _extract_message_buttons(cls, message) -> list[dict]:
        return cls._normalize_message_buttons(message, include_raw=False)

    async def _tg_act_message_click(self, ctx) -> BridgeResult:
        action = ctx.action or {}
        peer = ctx.target_peer
        if peer is None:
            peer = await self._bridge_resolve_peer_arg(ctx, keys=("target", "peer", "chat"))
        if peer is None:
            peer = getattr(ctx, "current_chat_id", None)
        if peer is None:
            raise BridgeActionError("NO_TARGET", "Не указан чат для нажатия кнопки.")

        raw_msg_id = action.get("message_id")
        if raw_msg_id is None and action.get("message_ids"):
            mids = action.get("message_ids")
            if isinstance(mids, (list, tuple)) and mids:
                raw_msg_id = mids[0]
        msg_id = None
        if raw_msg_id is not None and str(raw_msg_id).strip() != "":
            try:
                msg_id = int(raw_msg_id)
            except (TypeError, ValueError) as exc:
                raise BridgeActionError("INVALID_ARGS", "message_id должен быть числом.") from exc
        elif getattr(ctx, "reply_to_source", None):
            with contextlib.suppress(TypeError, ValueError):
                msg_id = int(ctx.reply_to_source)

        msg = None
        if msg_id is not None:
            msg = await asyncio.wait_for(self.client.get_messages(peer, ids=msg_id), timeout=15)
            if isinstance(msg, list):
                msg = msg[0] if msg else None
            if msg is None:
                raise BridgeActionError("MESSAGE_NOT_FOUND", f"Сообщение {msg_id} не найдено.")
        else:
            recent = await asyncio.wait_for(self.client.get_messages(peer, limit=10), timeout=15)
            for cand in (recent or ()):
                if getattr(getattr(cand, "reply_markup", None), "rows", None):
                    msg = cand
                    break
            if msg is None:
                raise BridgeActionError("NO_BUTTONS", "В последних 10 сообщениях нет инлайн-кнопок.")

        guarded = await self._bridge_guarded_peers()
        from herokutl.utils import resolve_id as _resolve_id
        sensitive_label = ""
        for uid in (getattr(msg, "via_bot_id", None), getattr(msg, "sender_id", None)):
            if uid is None:
                continue
            try:
                uid_int = int(uid)
            except (TypeError, ValueError):
                continue
            if uid_int < 0:
                uid_int = _resolve_id(uid_int)[0]
            kind, _why = guarded.get(uid_int, ("", ""))
            if kind == "own":
                raise BridgeActionError(
                    "OWN_BOT",
                    "Refused: this message came from the userbot's own inline bot - its buttons are the owner's "
                    "confirmations, settings and terminal. Nothing was clicked.",
                )
            if kind == "secret":
                raise BridgeActionError(
                    "SECRET_CHAT",
                    "Refused: this is Heroku's own service channel. Nothing was clicked.",
                )
            if kind == "sensitive" and not sensitive_label:
                sensitive_label = next(
                    (lbl for s_uid, lbl in (getattr(self, "_bridge_sensitive_bot_cache", (0, {}))[1] or {}).items() if s_uid == uid_int),
                    "бот",
                )

        flat = self._normalize_message_buttons(msg, include_raw=True)
        if not flat:
            raise BridgeActionError("NO_BUTTONS", f"У сообщения {getattr(msg, 'id', '?')} нет инлайн-кнопок.")

        def _listing(items=None) -> str:
            return "\n".join(
                f"  • [{b['row']},{b['col']}] #{b['index']} «{b['text']}» ({b['type']})"
                for b in (items if items is not None else flat)[:30]
            )

        chosen = None
        if action.get("data_b64") is not None and str(action.get("data_b64")).strip() != "":
            try:
                wanted_data = base64.b64decode(str(action["data_b64"]).strip(), validate=True)
            except Exception as exc:
                raise BridgeActionError("INVALID_ARGS", "data_b64 должен быть корректной строкой Base64.") from exc
            chosen = next((b for b in flat if b.get("_raw_data") == wanted_data), None)
        elif action.get("data") is not None and str(action.get("data")) != "":
            raw_sel = str(action["data"])
            if raw_sel.startswith("b64:"):
                try:
                    wanted_data = base64.b64decode(raw_sel[4:], validate=True)
                except Exception as exc:
                    raise BridgeActionError("INVALID_ARGS", "Некорректный Base64 в параметре data.") from exc
            else:
                wanted_data = raw_sel.encode("utf-8")
            chosen = next((b for b in flat if b.get("_raw_data") == wanted_data), None)
        elif action.get("row") is not None and action.get("col") is not None:
            try:
                r_want, c_want = int(action["row"]), int(action["col"])
            except (TypeError, ValueError) as exc:
                raise BridgeActionError("INVALID_ARGS", "row и col должны быть числами.") from exc
            chosen = next((b for b in flat if b["row"] == r_want and b["col"] == c_want), None)
        elif action.get("index") is not None:
            try:
                idx_want = int(action["index"])
            except (TypeError, ValueError) as exc:
                raise BridgeActionError("INVALID_ARGS", "index должен быть числом.") from exc
            chosen = next((b for b in flat if b["index"] == idx_want), None)
        elif action.get("text") is not None and str(action.get("text")).strip() != "":
            q_text = str(action["text"]).strip().casefold()
            exact = [b for b in flat if b["text"].casefold() == q_text]
            if len(exact) == 1:
                chosen = exact[0]
            elif len(exact) > 1:
                return BridgeResult(
                    f"<b>Найдено несколько кнопок «{utils.escape_html(str(action['text']).strip())}»</b> в msg <code>{msg.id}</code>. Укажи row+col или index:\n<pre>{utils.escape_html(_listing(exact))}</pre>",
                    data={"message_id": msg.id, "buttons": self._extract_message_buttons(msg)},
                    ok=False,
                    effect="read",
                    error={"code": "AMBIGUOUS_BUTTON", "message": "Multiple buttons match; specify row+col or index."},
                )
            else:
                partial = [b for b in flat if q_text in b["text"].casefold()]
                if len(partial) == 1:
                    chosen = partial[0]
                elif len(partial) > 1:
                    return BridgeResult(
                        f"<b>Неоднозначный выбор кнопки</b> в msg <code>{msg.id}</code>. Укажи точный text, row+col или index:\n<pre>{utils.escape_html(_listing(partial))}</pre>",
                        data={"message_id": msg.id, "buttons": self._extract_message_buttons(msg)},
                        ok=False,
                        effect="read",
                        error={"code": "AMBIGUOUS_BUTTON", "message": "Multiple buttons match substring; specify exact text, row+col, or index."},
                    )

        if chosen is None:
            plain_list = _listing()
            return BridgeResult(
                f"<b>Кнопка не найдена</b> в msg <code>{msg.id}</code>.\nДоступные кнопки:\n<pre>{utils.escape_html(plain_list)}</pre>",
                data={"message_id": msg.id, "buttons": self._extract_message_buttons(msg)},
                ok=False,
                effect="read",
                error={"code": "BUTTON_NOT_FOUND", "message": "Specify text, row+col, index, data, or data_b64 from available buttons."},
            )

        if chosen["type"] in self._UNSAFE_BUTTON_TYPE_NAMES:
            raise BridgeActionError(
                "UNSAFE_BUTTON",
                f"Refused: button '{chosen['text']}' has type {chosen['type']} (payment/auth/webview/switch/request), "
                "which is not clicked automatically through the bridge.",
            )

        if chosen["type"] in ("InlineButtonTypeDisabled",):
            return BridgeResult(
                f"Кнопка «{utils.escape_html(chosen['text'])}» отключена (disabled).",
                data={"message_id": msg.id, "button": {k: v for k, v in chosen.items() if not k.startswith("_")}},
                ok=False,
                effect="read",
            )

        if chosen["type"] in ("InlineButtonTypeUrl", "KeyboardButtonUrl"):
            url = chosen.get("url") or ""
            return BridgeResult(
                f"Кнопка-ссылка «{utils.escape_html(chosen['text'])}»: <code>{utils.escape_html(url)}</code>",
                data={"message_id": msg.id, "type": "url", "url": url, "text": chosen["text"]},
                ok=True,
                effect="read",
            )

        if chosen["type"] not in ("InlineButtonTypeCallback", "KeyboardButtonCallback"):
            raise BridgeActionError(
                "UNSUPPORTED_BUTTON",
                f"Button type {chosen['type']} is not supported for automatic clicking.",
            )

        btype_obj = getattr(chosen["_btn"], "type", None)
        if getattr(btype_obj, "requires_password", False):
            raise BridgeActionError("UNSAFE_BUTTON", "Refused: button requires 2FA password.")

        if sensitive_label and not action.get("_critical_reason"):
            card = {k: v for k, v in action.items() if not str(k).startswith("_")}
            card["selected_button"] = f"[{chosen['row']},{chosen['col']}] {chosen['text']}"
            card["_critical_reason"] = f"{sensitive_label}: нажатие кнопки «{chosen['text']}» (#{chosen['index']})"
            card["_target_label"] = sensitive_label
            approved = await self._confirm_agent_tool_action(getattr(ctx, "status_entity", None), "telegram_message_click", card)
            if not approved:
                raise BridgeActionError("CONFIRMATION_DENIED", "Нажатие кнопки отклонено владельцем.")

        click_fn = getattr(msg, "click", None)
        if callable(click_fn):
            answer = await asyncio.wait_for(click_fn(i=chosen["row"], j=chosen["col"]), timeout=15)
        elif chosen.get("_raw_data") is not None:
            req_cls = getattr(tl_functions.messages, "GetBotCallbackAnswerRequest", None)
            if req_cls is None:
                raise BridgeActionError("UNSUPPORTED_BY_RUNTIME", "GetBotCallbackAnswerRequest unavailable.")
            answer = await asyncio.wait_for(
                self.client(req_cls(peer=peer, msg_id=int(msg.id), data=chosen["_raw_data"])),
                timeout=15,
            )
        else:
            raise BridgeActionError("UNSUPPORTED_BY_RUNTIME", "Cannot click button: no click() method and no callback data.")

        if answer is None:
            return BridgeResult(
                f"<b>Нажата кнопка:</b> «{utils.escape_html(chosen['text'])}» (msg <code>{msg.id}</code>, [{chosen['row']},{chosen['col']}])\n"
                "• Бот не ответил вовремя (outcome unknown) - проверь состояние сообщения перед повтором.",
                data={
                    "message_id": int(msg.id),
                    "clicked": {"row": chosen["row"], "col": chosen["col"], "index": chosen["index"], "text": chosen["text"]},
                    "outcome_unknown": True,
                },
                ok=False,
                status="unknown",
                effect="write",
                error={"code": "OUTCOME_UNKNOWN", "message": "Bot callback timed out or returned no answer; inspect state before retrying."},
            )

        cb_message = str(getattr(answer, "message", "") or "").strip()
        cb_alert = bool(getattr(answer, "alert", False))
        cb_url = str(getattr(answer, "url", "") or "").strip()

        await asyncio.sleep(0.4)
        refreshed = False
        refresh_error = ""
        updated_text = None
        updated_buttons = None
        try:
            fresh = await asyncio.wait_for(self.client.get_messages(peer, ids=int(msg.id)), timeout=10)
            if isinstance(fresh, list):
                fresh = fresh[0] if fresh else None
            if fresh is not None:
                updated_text = str(getattr(fresh, "raw_text", None) or getattr(fresh, "message", None) or "")
                updated_buttons = self._extract_message_buttons(fresh)
                refreshed = True
            else:
                refresh_error = "message not found after click (possibly deleted)"
        except Exception as exc:
            refresh_error = f"{type(exc).__name__}: {str(exc)[:160]}"

        lines = [f"<b>Нажата кнопка:</b> «{utils.escape_html(chosen['text'])}» (msg <code>{msg.id}</code>, [{chosen['row']},{chosen['col']}])"]
        if cb_message:
            tag = "alert" if cb_alert else "answer"
            lines.append(f"• {tag}: {utils.escape_html(cb_message[:400])}")
        if cb_url:
            lines.append(f"• url: <code>{utils.escape_html(cb_url[:300])}</code>")
        if refreshed:
            if updated_text:
                lines.append(f"• текст: {utils.escape_html(updated_text[:400])}")
            if updated_buttons:
                btn_summary = ", ".join(f"[{b['row']},{b['col']}] {b['text']}" for b in updated_buttons[:12])
                lines.append(f"• кнопки: {utils.escape_html(btn_summary)}")
        else:
            lines.append(f"• обновление сообщения недоступно: {utils.escape_html(refresh_error)}")

        return BridgeResult(
            "\n".join(lines),
            data={
                "message_id": int(msg.id),
                "clicked": {"row": chosen["row"], "col": chosen["col"], "index": chosen["index"], "text": chosen["text"]},
                "callback_answer": {"message": cb_message, "alert": cb_alert, "url": cb_url},
                "refreshed": refreshed,
                "refresh_error": refresh_error,
                "updated_text": updated_text[:2000] if updated_text is not None else None,
                "buttons": updated_buttons,
            },
            ok=True,
            effect="write",
        )
