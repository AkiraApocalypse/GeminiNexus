"""Мост: eval-поддержка, чтение сообщений и настройки аккаунта."""

import ast
import re
import os
import time
import json
import contextlib
import html
from heroku import utils
from heroku.inline.types import InlineCall
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.tl.types import DocumentAttributeFilename
from herokutl.utils import get_display_name, get_peer_id
from gnx.bridge.catalog import BRIDGE_MEMORY_ITEMS, BRIDGE_MEMORY_MAX_CHARS, _BRIDGE_REQUEST
from ..base import logger


class BridgeHelpersMixin:
    async def _build_codex_eval_fallback_message(
        self,
        current_chat_id: int,
        action: dict,
        *,
        reply_to_source: int | None = None,
        topic_id: int | None = None,
    ):
        sender_id = int(
            (action or {}).get("_sender_id") or (action or {}).get("sender_id") or 0
        )
        if not sender_id:
            with contextlib.suppress(Exception):
                me = await self.client.get_me()
                sender_id = int(get_peer_id(me) or getattr(me, "id", 0) or 0)
        text = str(
            (action or {}).get("_request_text")
            or (action or {}).get("summary")
            or ""
        )
        return self._CodexEvalFallbackMessage(
            self,
            current_chat_id,
            sender_id=sender_id,
            message_id=int((action or {}).get("_source_message_id") or 0),
            text=text,
            reply_to=reply_to_source,
            topic_id=topic_id,
        )

    @classmethod
    def _codex_eval_blocked_payment_call(cls, code: str) -> str:
        for word in re.findall(r"[A-Za-z_][A-Za-z_0-9]*", str(code or "")):
            name = word.lower()
            if name.endswith("request"):
                name = name[: -len("request")]
            if name in cls._TG_EVAL_BLOCKED_PAYMENT_CALLS:
                return word
        return ""

    @staticmethod
    def _codex_eval_is_expression(code: str) -> bool:
        try:
            ast.parse(str(code or "").strip(), mode="eval")
            return True
        except SyntaxError:
            return False

    @staticmethod
    def _codex_indent_python_block(code: str) -> str:
        lines = str(code or "").splitlines() or [""]
        return "\n".join(("    " + line if line.strip() else "") for line in lines)

    @staticmethod
    def _codex_eval_return_last_expr(body: str) -> str:
        try:
            tree = ast.parse(body)
        except SyntaxError:
            return body
        if not tree.body or any(isinstance(node, ast.Return) for node in tree.body):
            return body
        last = tree.body[-1]
        if not isinstance(last, ast.Expr):
            return body
        tree.body[-1] = ast.copy_location(ast.Return(value=last.value), last)
        ast.fix_missing_locations(tree)
        try:
            return ast.unparse(tree)
        except Exception:
            return body

    def _format_codex_eval_value(self, value, limit: int = 1800) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            text = value
        else:
            text = ""
            with contextlib.suppress(Exception):
                text = repr(value)
            if not text:
                text = str(value)
        return self._compact_codex_block_text(str(text), limit=limit)

    def _format_codex_bridge_message_link(self, peer, message) -> str:
        message_id = int(getattr(message, "id", 0) or 0)
        if not message_id:
            return ""
        link = str(getattr(message, "link", None) or "").strip()
        if link:
            return link
        username = str(getattr(peer, "username", None) or "").strip().lstrip("@")
        if username:
            return f"https://t.me/{username}/{message_id}"
        if isinstance(peer, tg_types.Channel):
            channel_id = int(getattr(peer, "id", 0) or 0)
            if channel_id:
                return f"https://t.me/c/{abs(channel_id)}/{message_id}"
        return ""

    async def _collect_codex_bridge_read_messages(
        self,
        ctx,
        *,
        default_limit: int = 5,
        max_limit: int = 30,
    ) -> list[dict]:
        action = ctx.action
        matches, explicit_ids = await self._collect_codex_batch_message_targets(
            ctx.current_chat_id,
            action,
            reply_to_source=(
                ctx.reply_to_source if action.get("reply_to_source") else None
            ),
            reply_user_ref=ctx.reply_user_ref,
            default_limit=max(1, min(int(default_limit or 5), int(max_limit or 30))),
        )
        if not matches:
            return []
        if action.get("batch_all"):
            total = len(matches)
        elif isinstance(action.get("batch_count"), int) and action.get("batch_count"):
            total = int(action.get("batch_count") or default_limit)
        elif explicit_ids:
            total = len(matches)
        elif action.get("limit"):
            total = int(action.get("limit") or default_limit)
        else:
            total = default_limit
        total = max(1, min(total, max_limit, len(matches)))
        return matches[:total]

    async def _format_codex_bridge_message_read_line(
        self, item: dict, index: int = 1
    ) -> str:
        peer = item.get("peer")
        message = item.get("message")
        sender = item.get("sender")
        if sender is None and message is not None:
            with contextlib.suppress(Exception):
                sender = await message.get_sender()
        peer_title = utils.escape_html(
            get_display_name(peer) or str(int(get_peer_id(peer)))
            if peer is not None
            else "?"
        )
        message_id = int(getattr(message, "id", 0) or 0)
        sender_name = (
            utils.escape_html(get_display_name(sender) or "?")
            if sender is not None
            else "?"
        )
        sender_id = ""
        if sender is not None:
            with contextlib.suppress(Exception):
                sender_id = str(int(get_peer_id(sender)))
        date_value = getattr(message, "date", None)
        date_text = (
            self._format_datetime_user_tz(date_value)
            if hasattr(date_value, "strftime")
            else "?"
        )
        text = item.get("text")
        if text is None:
            text = (
                getattr(message, "raw_text", None)
                or getattr(message, "message", None)
                or ""
            )
        if not text and getattr(message, "media", None) is not None:
            text = "[media]"
        snippet = self._format_codex_bridge_message_snippet(text, limit=180)
        metrics = []
        for label, attr in (("views", "views"), ("forwards", "forwards")):
            value = getattr(message, attr, None)
            if isinstance(value, int):
                metrics.append(f"{label} <code>{value}</code>")
        replies_obj = getattr(message, "replies", None)
        replies_count = (
            getattr(replies_obj, "replies", None) if replies_obj is not None else None
        )
        if isinstance(replies_count, int):
            metrics.append(f"replies <code>{replies_count}</code>")
        reactions_obj = getattr(message, "reactions", None)
        if reactions_obj is not None:
            reaction_count = 0
            for reaction_result in getattr(reactions_obj, "results", None) or []:
                with contextlib.suppress(Exception):
                    reaction_count += int(getattr(reaction_result, "count", 0) or 0)
            if reaction_count:
                metrics.append(f"reactions <code>{reaction_count}</code>")
        if getattr(message, "reply_markup", None) is not None and hasattr(self, "_extract_message_buttons"):
            btn_list = self._extract_message_buttons(message)
            if btn_list:
                labels = ", ".join(b["text"] for b in btn_list[:6] if b.get("text"))
                if len(btn_list) > 6:
                    labels += f", +{len(btn_list) - 6}"
                metrics.append(f"buttons <code>{len(btn_list)}</code> [{utils.escape_html(labels)}]")
        metric_text = " · " + " · ".join(metrics) if metrics else ""
        sender_link = self._get_codex_user_link(sender or sender_id)
        if sender_link and sender_name:
            sender_text = f' · <a href="{sender_link}">{sender_name}</a>'
        else:
            sender_text = f" · <b>{sender_name}</b>"
        if sender_id:
            sender_text += f" · <code>{sender_id}</code>"
        return (
            f"• {index}. <b>{peer_title}</b> · msg <code>{message_id}</code>"
            f" · <code>{utils.escape_html(date_text)}</code>{sender_text}{metric_text}\n"
            f"  <code>{snippet}</code>"
        )

    @staticmethod
    def _get_codex_account_request_cls(name: str):
        account_ns = getattr(tl_functions, "account", None)
        return getattr(account_ns, name, None) if account_ns is not None else None

    @staticmethod
    def _get_codex_type_cls(name: str):
        return getattr(tg_types, name, None)

    def _build_codex_account_privacy_key(self, raw_key: str):
        normalized = re.sub(
            r"[^a-z0-9]+", "_", str(raw_key or "").strip().lower()
        ).strip("_")
        aliases = {
            "last_seen": "InputPrivacyKeyStatusTimestamp",
            "status": "InputPrivacyKeyStatusTimestamp",
            "online": "InputPrivacyKeyStatusTimestamp",
            "profile_photo": "InputPrivacyKeyProfilePhoto",
            "photo": "InputPrivacyKeyProfilePhoto",
            "avatar": "InputPrivacyKeyProfilePhoto",
            "forwards": "InputPrivacyKeyForwards",
            "forward": "InputPrivacyKeyForwards",
            "phone_number": "InputPrivacyKeyPhoneNumber",
            "phone": "InputPrivacyKeyPhoneNumber",
            "calls": "InputPrivacyKeyPhoneCall",
            "phone_call": "InputPrivacyKeyPhoneCall",
            "phone_p2p": "InputPrivacyKeyPhoneP2P",
            "p2p": "InputPrivacyKeyPhoneP2P",
            "chat_invite": "InputPrivacyKeyChatInvite",
            "invites": "InputPrivacyKeyChatInvite",
            "groups": "InputPrivacyKeyChatInvite",
            "added_by_phone": "InputPrivacyKeyAddedByPhone",
            "voice_messages": "InputPrivacyKeyVoiceMessages",
            "voice": "InputPrivacyKeyVoiceMessages",
            "about": "InputPrivacyKeyAbout",
            "bio": "InputPrivacyKeyAbout",
            "birthday": "InputPrivacyKeyBirthday",
        }
        cls_name = aliases.get(normalized)
        cls = self._get_codex_type_cls(cls_name) if cls_name else None
        if cls is None:
            raise RuntimeError(f"unsupported privacy key: {raw_key}")
        return cls()

    def _build_codex_account_privacy_rules(self, raw_mode: str) -> list:
        normalized = re.sub(
            r"[^a-zа-я0-9]+", "_", str(raw_mode or "").strip().lower()
        ).strip("_")
        aliases = {
            "all": "InputPrivacyValueAllowAll",
            "everyone": "InputPrivacyValueAllowAll",
            "everybody": "InputPrivacyValueAllowAll",
            "public": "InputPrivacyValueAllowAll",
            "все": "InputPrivacyValueAllowAll",
            "contacts": "InputPrivacyValueAllowContacts",
            "my_contacts": "InputPrivacyValueAllowContacts",
            "контакты": "InputPrivacyValueAllowContacts",
            "nobody": "InputPrivacyValueDisallowAll",
            "none": "InputPrivacyValueDisallowAll",
            "private": "InputPrivacyValueDisallowAll",
            "no_one": "InputPrivacyValueDisallowAll",
            "никто": "InputPrivacyValueDisallowAll",
            "nobody_except_contacts": "InputPrivacyValueAllowContacts",
        }
        cls_name = aliases.get(normalized)
        cls = self._get_codex_type_cls(cls_name) if cls_name else None
        if cls is None:
            raise RuntimeError(
                "privacy mode must be one of: all/everyone, contacts, nobody/private"
            )
        return [cls()]

    def _format_codex_account_privacy_rules(self, result) -> str:
        rules = list(getattr(result, "rules", None) or result or [])
        if not isinstance(rules, list):
            rules = [rules]
        if not rules:
            return "• rules: <code>empty</code>"
        lines = []
        for index, rule in enumerate(rules[:12], 1):
            name = str(rule.__class__.__name__ or "Rule")
            details = self._format_codex_bridge_object_fields(
                rule,
                ("users", "chats"),
                item_limit=8,
                char_limit=160,
            )
            line = f"• {index}. <code>{utils.escape_html(name)}</code>"
            if details:
                line += f" · {details}"
            lines.append(line)
        if len(rules) > 12:
            lines.append(f"• +rules: <code>{len(rules) - 12}</code>")
        return "\n".join(lines)

    async def _build_codex_account_notify_peer(self, action: dict, target_peer):
        scope = str(action.get("scope") or "").strip().lower()
        if scope in {"users", "private", "privates", "pm", "dms"}:
            cls = self._get_codex_type_cls("InputNotifyUsers")
            if cls is None:
                raise RuntimeError("InputNotifyUsers unavailable on this client")
            return cls(), "users"
        if scope in {"chats", "groups", "megagroups"}:
            cls = self._get_codex_type_cls("InputNotifyChats")
            if cls is None:
                raise RuntimeError("InputNotifyChats unavailable on this client")
            return cls(), "chats"
        if scope in {"broadcasts", "channels"}:
            cls = self._get_codex_type_cls("InputNotifyBroadcasts")
            if cls is None:
                raise RuntimeError("InputNotifyBroadcasts unavailable on this client")
            return cls(), "broadcasts"
        input_notify_peer_cls = self._get_codex_type_cls("InputNotifyPeer")
        if input_notify_peer_cls is None:
            raise RuntimeError("InputNotifyPeer unavailable on this client")
        input_entity_getter = getattr(self.client, "get_input_entity", None)
        input_peer = target_peer
        if callable(input_entity_getter):
            input_peer = await input_entity_getter(target_peer)
        return input_notify_peer_cls(peer=input_peer), get_display_name(
            target_peer
        ) or str(int(get_peer_id(target_peer)))

    async def _find_codex_bridge_sticker_document(
        self, *, document_id: int = None, emoji: str = ""
    ):
        docs_by_id = {}
        packs = []

        async def collect(request_name: str, **kwargs):
            request_cls = getattr(tl_functions.messages, request_name, None)
            if request_cls is None:
                return
            with contextlib.suppress(Exception):
                resp = await self.client(request_cls(hash=0, **kwargs))
                for doc in list(
                    getattr(resp, "stickers", None)
                    or getattr(resp, "documents", None)
                    or []
                ):
                    doc_id = getattr(doc, "id", None)
                    if doc_id is not None:
                        docs_by_id[int(doc_id)] = doc
                packs.extend(list(getattr(resp, "packs", None) or []))

        await collect("GetFavedStickersRequest")
        await collect("GetRecentStickersRequest", attached=False)
        await collect("GetRecentStickersRequest", attached=True)

        if document_id is not None and int(document_id) in docs_by_id:
            return docs_by_id[int(document_id)]

        emoji = str(emoji or "").strip()
        if emoji:
            for pack in packs:
                if getattr(pack, "emoticon", "") != emoji:
                    continue
                for doc_id in list(getattr(pack, "documents", None) or []):
                    doc = docs_by_id.get(int(doc_id))
                    if doc is not None:
                        return doc
        return None

    def _resolve_global_search_filter(self, ctx, action: dict, query: str):
        key = str(action.get("filter") or action.get("media") or "").strip().lower()
        if not key:
            probe = f"{query} {getattr(ctx, 'request_text', '') or ''}".lower()
            if any(marker in probe for marker in self._GLOBAL_SEARCH_MUSIC_MARKERS):
                key = "music"
        cls_name = self._GLOBAL_SEARCH_FILTERS.get(key, "")
        filter_cls = getattr(tg_types, cls_name, None) if cls_name else None
        if filter_cls is None:
            key = ""
            filter_cls = getattr(tg_types, "InputMessagesFilterEmpty", None)
        return (filter_cls() if filter_cls else None), key

    def _get_codex_artifact_send_kwargs(self, filename: str) -> dict:
        ext = self._get_file_extension(filename)
        if ext in {"png", "jpg", "jpeg", "gif", "webp"}:
            return {"force_document": False}
        if ext in {"mp4", "mov", "m4v", "webm", "mkv"}:
            return {"force_document": False, "supports_streaming": True}
        return {"force_document": True}

    @staticmethod
    def _get_file_extension(filename: str) -> str:
        if not filename or "." not in filename:
            return ""
        return filename.rsplit(".", 1)[-1].lower()

    @staticmethod
    def _normalize_document_text(text: str) -> str:
        if not isinstance(text, str):
            return ""
        lines = []
        blank_pending = False
        for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").splitlines():
            line = raw_line.strip()
            if not line:
                if lines:
                    blank_pending = True
                continue
            if blank_pending:
                lines.append("")
                blank_pending = False
            lines.append(line)
        return "\n".join(lines).strip()

    @staticmethod
    def _decode_system_prompt_file_bytes(data: bytes) -> str:
        payload = bytes(data or b"")
        for encoding in ("utf-8-sig", "utf-8", "cp1251"):
            with contextlib.suppress(Exception):
                return payload.decode(encoding)
        return payload.decode("utf-8", errors="replace")

    @staticmethod
    def _get_document_media_meta(message_obj) -> tuple[str, str]:
        document = getattr(message_obj, "document", None)
        if document is None and getattr(message_obj, "media", None) is not None:
            document = getattr(message_obj.media, "document", None)

        mime_type = (
            getattr(document, "mime_type", "application/octet-stream")
            or "application/octet-stream"
        )
        filename = "file"
        if document is None:
            return filename, mime_type

        doc_attr = next(
            (
                attr
                for attr in getattr(document, "attributes", [])
                if isinstance(attr, DocumentAttributeFilename)
            ),
            None,
        )
        if doc_attr and getattr(doc_attr, "file_name", None):
            filename = doc_attr.file_name
        return filename, mime_type

    @staticmethod
    def _sanitize_attachment_filename(
        filename: str, fallback: str = "attachment"
    ) -> str:
        base = os.path.basename(str(filename or "")).strip() or fallback
        base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
        return base or fallback

    def _is_animation_document(
        self, document, filename: str = "", mime_type: str = ""
    ) -> bool:
        value_mime = str(mime_type or "").strip().lower()
        ext = self._get_file_extension(filename)
        if value_mime == "image/gif" or ext == "gif":
            return True
        for attr in getattr(document, "attributes", None) or []:
            if attr.__class__.__name__ == "DocumentAttributeAnimated":
                return True
        return False

    def _is_static_image_document(self, filename: str = "", mime_type: str = "") -> bool:
        value_mime = str(mime_type or "").split(";", 1)[0].strip().lower()
        ext = self._get_file_extension(filename)
        if value_mime in {"image/jpeg", "image/jpg", "image/png", "image/webp"}:
            return True
        return ext in {"jpg", "jpeg", "png", "webp"}

    @staticmethod
    def _strip_html_markup(text: str) -> str:
        value = str(text or "")
        value = re.sub(r"</?tg-emoji\b[^>]*>", "", value)
        value = re.sub(r"<[^>]+>", "", value)
        return html.unescape(value).strip()

    @staticmethod
    def _is_missing_message_error(error: Exception) -> bool:
        text = str(error or "").lower()
        cls = error.__class__.__name__.lower()
        markers = (
            "msg not found",
            "message not found",
            "message_id_invalid",
            "message id invalid",
            "message was deleted",
            "message deleted",
            "message to edit not found",
            "editmessage",
            "messagedeleteforbidden",
        )
        return any(marker in text for marker in markers) or "messageidinvalid" in cls

    async def _safe_answer_call(self, call: InlineCall, *args, **kwargs):
        try:
            return await call.answer(*args, **kwargs)
        except Exception as e:
            error_text = str(e or "").lower()
            if (
                "query is too old" in error_text
                or "response timeout expired" in error_text
                or "query id is invalid" in error_text
            ):
                return None
            if self._is_missing_message_error(e):
                return None
            raise

    def _remember_agent_tool_output(self, chat_id, tool_name: str, text: str):
        clean = utils.remove_html(str(text or "")).strip()
        if not clean:
            return
        key = self._memory_storage_key(chat_id)
        items = self._agent_tool_memory.get(key)
        items = list(items) if isinstance(items, list) else []
        items.append({"tool": str(tool_name or "tool").strip()[:80], "text": clean[:BRIDGE_MEMORY_MAX_CHARS], "ts": int(time.time())})
        self._agent_tool_memory = {**self._agent_tool_memory, key: items[-BRIDGE_MEMORY_ITEMS:]}
        self._save_agent_tool_memory_sync()

    def _bridge_memory_digest(self, observation: dict) -> str:
        if not isinstance(observation, dict) or observation.get("ok") is False:
            return ""
        data = observation.get("data")
        data = data if isinstance(data, dict) else {}
        message_ids: dict = {}
        for key in ("messages", "forwarded", "files"):
            for row in data.get(key) or []:
                if not isinstance(row, dict):
                    continue
                if row.get("chat_id") is not None and row.get("message_id") is not None:
                    message_ids.setdefault(row["chat_id"], []).append(row["message_id"])
        if not message_ids and data.get("chat_id") is not None:
            message_ids[data["chat_id"]] = []
        cap = self._BRIDGE_MEMORY_IDS_PER_CHAT
        parts = []
        for chat, ids in message_ids.items():
            shown = ", ".join(str(mid) for mid in ids[:cap])
            more = f" (+{len(ids) - cap})" if len(ids) > cap else ""
            parts.append(f"chat {chat}: msg {shown}{more}" if ids else f"chat {chat}")
        peers = [
            f"{row.get('chat_id')} {row.get('title') or row.get('username') or ''}".strip()
            for key in ("dialogs", "peers")
            for row in data.get(key) or []
            if isinstance(row, dict) and row.get("chat_id") is not None
        ]
        if peers:
            parts.append("chats: " + "; ".join(peers[: self._BRIDGE_MEMORY_LIST_ITEMS]))
        paths = [
            str(row.get("absolute_path") or row["path"])
            for row in data.get("files") or []
            if isinstance(row, dict) and row.get("path")
        ]
        if paths:
            parts.append("files: " + ", ".join(paths[: self._BRIDGE_MEMORY_LIST_ITEMS]))
        for key in ("next_offset_id", "next_offset", "next_cursor"):
            if data.get(key) not in (None, "", {}):
                parts.append(f"{key}={json.dumps(data[key], ensure_ascii=False)}")
        if not parts:
            fallback = data.get("stdout") or observation.get("result_text") or ""
            return re.sub(r"\s+", " ", str(fallback)).strip()[:300]
        query = str(observation.get("query") or "").strip()
        prefix = f"query «{query[:80]}» · " if query else ""
        return prefix + "; ".join(parts)

    def _remember_bridge_observation(self, chat_id, observation: dict):
        if not isinstance(observation, dict):
            return
        action = self._normalize_codex_tg_action_name(observation.get("action") or "")
        if not action or action in self._BRIDGE_MEMORY_SKIP_ACTIONS:
            return
        request = _BRIDGE_REQUEST.get()
        for key in (chat_id, getattr(request, "origin_chat_id", 0) or None):
            if key is not None and not self._is_memory_enabled(str(key)):
                return
        digest = self._bridge_memory_digest(observation)
        if not digest:
            return
        name = self._bridge_action_specs().get(action, {}).get("name") or action
        try:
            self._remember_agent_tool_output(chat_id, name, digest)
        except Exception:
            logger.warning("Failed to store bridge result in tool memory", exc_info=True)

    def _text_contains_telegram_html(self, text: str) -> bool:
        return bool(self._TG_INLINE_HTML_TAGS_RE.search(str(text or "")))
