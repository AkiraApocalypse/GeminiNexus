"""Мост: поиск сообщений и пакетные цели."""

import re
import random
import contextlib
from heroku import utils
from herokutl.utils import get_display_name, get_peer_id
from gnx.bridge.catalog import CODEX_TG_BATCH_ACTION_MAX_MATCHES, CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES, TEXT_MIME_TYPES


class BridgeSearchMixin:
    async def _build_codex_lookup_summary(
        self, query: str, current_chat_id: int, target=None, limit: int = 10
    ) -> str:
        matches = await self._search_codex_bridge_entities(
            query, current_chat_id, target=target, limit=limit
        )
        if not matches:
            return (
                "<b>Telegram lookup:</b>\n"
                f"• No matches for <code>{utils.escape_html(query)}</code>"
            )
        lines = [
            "<b>Telegram lookup:</b>",
            f"• Query: <code>{utils.escape_html(query)}</code>",
            f"• Matches: <code>{len(matches)}</code>",
        ]
        for entity in matches:
            lines.append(self._format_codex_bridge_user_line(entity))
        if len(matches) == 1:
            lines.append("")
            lines.append(await self._build_codex_peer_info_summary(matches[0]))
        return "\n".join(lines)

    async def _resolve_codex_message_search_targets(
        self,
        current_chat_id: int,
        raw_target: str,
        reply_user_ref: str = None,
        *,
        skip_current_chat: bool = False,
        module_search: bool = False,
    ) -> list:
        target = str(raw_target or "current_chat").strip()
        normalized = target.lower()
        if normalized in {"all", "all_chats", "all_dialogs", "dialogs", "everywhere"}:
            module_peers = []
            other_peers = []
            hidden = await self._bridge_hidden_from_lookup()
            async for dialog in self.client.iter_dialogs(
                limit=90 if module_search else 80
            ):
                entity = getattr(dialog, "entity", None)
                if not entity:
                    continue
                peer_id = int(get_peer_id(entity))
                if peer_id == int(getattr(self.me, "id", 0) or 0):
                    continue
                if skip_current_chat and peer_id == int(current_chat_id or 0):
                    continue
                with contextlib.suppress(Exception):
                    if self._bridge_chat_key(entity) in hidden:
                        continue
                if module_search and self._looks_like_codex_module_catalog_peer(entity):
                    module_peers.append(entity)
                else:
                    other_peers.append(entity)
            if module_search:
                if module_peers:
                    return [*module_peers, *other_peers[:30]]
                return other_peers[:60]
            return other_peers[:80]
        peer, _label, _is_current = await self._resolve_codex_telegram_target(
            current_chat_id,
            target,
            reply_user_ref=reply_user_ref,
        )
        return [peer]

    @staticmethod
    def _format_codex_bridge_message_snippet(text: str, limit: int = 140) -> str:
        value = " ".join(str(text or "").split())
        if len(value) > limit:
            value = value[: limit - 1].rstrip() + "…"
        return utils.escape_html(value)

    @staticmethod
    def _looks_like_codex_module_catalog_peer(peer) -> bool:
        title = str(
            get_display_name(peer) or getattr(peer, "title", None) or ""
        ).lower()
        username = str(getattr(peer, "username", None) or "").lower()
        joined = f"{title} {username}"
        markers = (
            "fheta",
            "fhёta",
            "module",
            "mods",
            "modul",
            "plugin",
            "addon",
            "hikka",
            "heroku",
            "heroku",
            "repo",
            "catalog",
            "каталог",
            "модул",
            "плагин",
            "аддон",
            "юзербот",
        )
        return any(marker in joined for marker in markers)

    def _looks_like_codex_bridge_noise_message(self, text: str) -> bool:
        raw = str(text or "").strip()
        if not raw:
            return True
        compact = re.sub(r"\s+", " ", raw).strip()
        lower = compact.lower()
        if self._text_is_pure_bridge_json(compact):
            return True
        if '"action"' in lower and ("session." in lower or "telegram_" in lower):
            return True
        markers = (
            "agent active",
            "turn.completed",
            "failed to record rollout items",
            "💭 {",
            "💬 request:",
            "💬 запрос:",
            "💬 anfrage:",
            "✨ llm:",
            "✨ codex:",
            "✨ api:",
            "✨ deepseek",
            "raw log:",
            "agent log:",
            "telegram bridge action",
        )
        if any(marker in lower for marker in markers):
            return True
        return False

    def _extract_codex_bridge_message_search_text(
        self, message, *, module_search: bool = False
    ) -> tuple[str, str, str]:
        raw_text = (
            getattr(message, "raw_text", None)
            or getattr(message, "message", None)
            or ""
        )
        filename = ""
        mime_type = ""
        message = self._rich_file_view(message)
        document = getattr(message, "document", None)
        if document is None and getattr(message, "media", None) is not None:
            document = getattr(message.media, "document", None)
        if document is not None:
            filename, mime_type = self._get_document_media_meta(message)
        parts = [raw_text]
        if filename and filename != "file":
            parts.append(filename)
        if module_search and mime_type:
            parts.append(mime_type)
        combined = "\n".join(part for part in parts if str(part or "").strip())
        if module_search and not combined and filename:
            combined = f"[file] {filename}"
        return combined, filename, mime_type

    async def _extract_codex_bridge_py_document_preview(
        self, message, *, char_limit: int = 5000
    ) -> str:
        message = self._rich_file_view((await self._rich_full_messages([message]))[0])
        filename, mime_type = self._get_document_media_meta(message)
        ext = self._get_file_extension(filename)
        if ext != "py" and mime_type not in TEXT_MIME_TYPES:
            return ""
        if self._bridge_secret_document_name(message):
            return ""
        document = getattr(message, "document", None)
        if document is None and getattr(message, "media", None) is not None:
            document = getattr(message.media, "document", None)
        size = int(getattr(document, "size", 0) or 0)
        if size and size > 768 * 1024:
            return ""
        with contextlib.suppress(Exception):
            raw_data = await self.client.download_media(message, bytes)
            if isinstance(raw_data, (bytes, bytearray)) and raw_data:
                decoded = self._decode_system_prompt_file_bytes(bytes(raw_data))
                decoded = self._normalize_document_text(decoded)
                if decoded:
                    return decoded[:char_limit]
        return ""

    def _build_codex_bridge_module_search_queries(self, query: str) -> list[str]:
        raw = str(query or "").strip()
        variants = []
        seen = set()

        def add(candidate: str):
            normalized = re.sub(r"\s+", " ", str(candidate or "").strip())
            key = normalized.lower()
            if len(key) >= 2 and key not in seen:
                seen.add(key)
                variants.append(normalized)

        add(raw)
        filler_terms = {
            "найди",
            "найти",
            "находи",
            "найдика",
            "найди-ка",
            "поищи",
            "ищи",
            "отыщи",
            "отыскивай",
            "разыщи",
            "подбери",
            "search",
            "find",
            "look",
            "for",
            "мне",
            "пж",
            "плиз",
            "please",
            "telegram",
            "telegraph",
            "tg",
            "тг",
            "телеграм",
            "телеграмм",
            "телега",
            "телеги",
            "телеге",
            "телегу",
        }
        tokens = [
            token
            for token in re.findall(r"[A-Za-zА-Яа-яЁё0-9_./:-]{2,}", raw)
            if not any(
                marker in token.lower()
                for marker in (
                    "модул",
                    "module",
                    "плагин",
                    "plugin",
                    "аддон",
                    "addon",
                    "скрипт",
                    "script",
                )
            )
            and token.lower() not in filler_terms
        ]
        add(" ".join(tokens))
        for token in tokens[:6]:
            add(token)
        for index in range(max(0, min(len(tokens) - 1, 5))):
            add(f"{tokens[index]} {tokens[index + 1]}")
        lowered = raw.lower()
        if any(
            marker in lowered
            for marker in (
                "модера",
                "moder",
                "admin",
                "админ",
                "бан",
                "ban",
                "mute",
                "warn",
                "кик",
                "kick",
            )
        ):
            for candidate in (
                "модерация",
                "админ",
                "chat admin",
                "admin toolkit",
                "moderation",
                "ban mute warn",
                "warn mute ban",
                "purge ban mute warn",
            ):
                add(candidate)
        if any(marker in lowered for marker in ("чат", "chat", "групп", "group")):
            for candidate in ("chat", "group", "чат"):
                add(candidate)
        return variants[:8]

    async def _search_codex_bridge_messages(
        self,
        current_chat_id: int,
        query: str,
        *,
        raw_target: str = "current_chat",
        reply_user_ref: str = None,
        limit: int = 10,
        module_search: bool = False,
        skip_current_chat: bool = False,
        prefer_files: bool = False,
        extra_queries: list[str] | None = None,
    ) -> list:
        targets = await self._resolve_codex_message_search_targets(
            current_chat_id,
            raw_target,
            reply_user_ref=reply_user_ref,
            skip_current_chat=skip_current_chat,
            module_search=module_search,
        )
        seed_terms = [str(query or "").strip()]
        if isinstance(extra_queries, list):
            seed_terms.extend(str(item or "").strip() for item in extra_queries)
        if module_search:
            seed_terms.extend(self._build_codex_bridge_module_search_queries(query))
        query_variants = []
        search_terms = []
        for candidate in seed_terms:
            normalized = str(candidate or "").strip()
            if len(normalized) < 2:
                continue
            if normalized.lower() not in {item.lower() for item in search_terms}:
                search_terms.append(normalized)
            for variant in self._build_codex_bridge_query_variants(normalized):
                if variant not in query_variants:
                    query_variants.append(variant)
            if normalized.lower() not in query_variants:
                query_variants.append(normalized.lower())
        if not search_terms:
            search_terms = [str(query or "").strip()]
        search_terms = search_terms[: 8 if module_search else 3]
        query_variants = query_variants[: 60 if module_search else 24]
        results = []
        seen = set()
        max_limit = max(1, min(limit or 10, CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES))

        async def add_match(
            peer, message, sender=None, *, file_preview: str = "", score: int = 0
        ) -> bool:
            peer_id = int(get_peer_id(peer))
            message_id = int(getattr(message, "id", 0) or 0)
            if not message_id or (peer_id, message_id) in seen:
                return False
            search_text, filename, mime_type = (
                self._extract_codex_bridge_message_search_text(
                    message,
                    module_search=module_search,
                )
            )
            if not search_text and not file_preview:
                return False
            if module_search and self._looks_like_codex_bridge_noise_message(
                search_text
            ):
                return False
            if query_variants and not self._codex_bridge_match_fields(
                [search_text, file_preview, filename, mime_type],
                query_variants,
            ):
                return False
            if sender is None:
                sender = getattr(message, "sender", None)
            if sender is None:
                with contextlib.suppress(Exception):
                    sender = await message.get_sender()
            seen.add((peer_id, message_id))
            file_ext = self._get_file_extension(filename)
            file_score = 8 if file_ext == "py" else (2 if filename else 0)
            if (module_search or prefer_files) and filename:
                file_score += 5
            peer_score = 3 if self._looks_like_codex_module_catalog_peer(peer) else 0
            short_penalty = -3 if len(search_text.strip()) < 20 and not filename else 0
            results.append(
                {
                    "peer": peer,
                    "message": message,
                    "sender": sender,
                    "text": search_text,
                    "filename": filename,
                    "mime_type": mime_type,
                    "file_preview": file_preview,
                    "score": int(score) + file_score + peer_score + short_penalty,
                }
            )
            results.sort(key=lambda item: int(item.get("score") or 0), reverse=True)
            return len(results) >= max_limit

        for peer in targets:
            is_module_peer = self._looks_like_codex_module_catalog_peer(peer)
            for term in search_terms:
                with contextlib.suppress(Exception):
                    async for message in self.client.iter_messages(
                        peer, search=term, limit=max_limit * (3 if module_search else 2)
                    ):
                        search_text, filename, _mime_type = (
                            self._extract_codex_bridge_message_search_text(
                                message,
                                module_search=module_search,
                            )
                        )
                        if not search_text:
                            continue
                        file_preview = ""
                        if module_search and (
                            prefer_files or self._get_file_extension(filename) == "py"
                        ):
                            file_preview = (
                                await self._extract_codex_bridge_py_document_preview(
                                    message
                                )
                            )
                        if await add_match(
                            peer, message, file_preview=file_preview, score=2
                        ):
                            return results[:max_limit]
            if module_search and len(results) >= min(max_limit, 10):
                return results[:max_limit]
            if (
                module_search
                and len(results) < max_limit
                and (is_module_peer or not results)
            ):
                with contextlib.suppress(Exception):
                    scan_limit = min(max_limit * 6, 120 if is_module_peer else 40)
                    async for message in self.client.iter_messages(
                        peer, limit=scan_limit
                    ):
                        search_text, filename, _mime_type = (
                            self._extract_codex_bridge_message_search_text(
                                message,
                                module_search=True,
                            )
                        )
                        if self._get_file_extension(filename) != "py":
                            continue
                        file_preview = (
                            await self._extract_codex_bridge_py_document_preview(
                                message
                            )
                        )
                        if not file_preview and not search_text:
                            continue
                        if await add_match(
                            peer, message, file_preview=file_preview, score=1
                        ):
                            return results[:max_limit]
            if module_search and len(results) >= min(max_limit, 10):
                return results[:max_limit]
        return results[:max_limit]

    @staticmethod
    def _resolve_codex_message_search_scan_limit(action: dict) -> int:
        candidates = [int(action.get("limit") or 10)]
        if action.get("reply_all"):
            candidates.append(25)
        for key in ("reply_count", "reply_min", "reply_max"):
            value = action.get(key)
            if isinstance(value, int) and value > 0:
                candidates.append(value)
        return max(1, min(max(candidates), CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES))

    @staticmethod
    def _resolve_codex_message_search_reply_total(
        action: dict, matches_count: int
    ) -> int:
        if matches_count <= 0:
            return 0
        if action.get("reply_all"):
            return matches_count
        count = action.get("reply_count")
        if isinstance(count, int) and count > 0:
            return min(matches_count, count)
        reply_min = action.get("reply_min")
        reply_max = action.get("reply_max")
        if isinstance(reply_min, int) or isinstance(reply_max, int):
            low = int(reply_min or reply_max or 1)
            high = int(reply_max or reply_min or low)
            if low > high:
                low, high = high, low
            return min(matches_count, random.randint(low, high))
        return 1

    async def _build_codex_message_search_summary(
        self,
        current_chat_id: int,
        query: str,
        *,
        action: dict | None = None,
        raw_target: str = "current_chat",
        reply_user_ref: str = None,
        reply_to_source: int = None,
        limit: int = 10,
    ) -> tuple[str, list]:
        normalized_query = str(query or "").strip()
        action_data = dict(action or {})
        module_search = bool(action_data.get("module_search")) or str(
            action_data.get("search_mode") or ""
        ).strip().lower() in {
            "module",
            "modules",
            "module_catalog",
            "catalog",
            "plugin",
            "plugins",
        }
        skip_current_chat = bool(action_data.get("skip_current_chat"))
        prefer_files = bool(action_data.get("prefer_files")) or module_search
        extra_queries = (
            action_data.get("queries")
            if isinstance(action_data.get("queries"), list)
            else None
        )
        if not normalized_query:
            search_action = dict(action or {})
            search_action.setdefault("action", "telegram_message_search")
            search_action.setdefault("target", raw_target)
            if (
                not isinstance(search_action.get("limit"), int)
                or int(search_action.get("limit") or 0) <= 0
            ):
                search_action["limit"] = max(1, int(limit or 10))
            matches, _explicit_ids = await self._collect_codex_batch_message_targets(
                current_chat_id,
                search_action,
                reply_to_source=(
                    reply_to_source if search_action.get("reply_to_source") else None
                ),
                reply_user_ref=reply_user_ref,
                default_limit=max(1, int(limit or 10)),
            )
            if not matches:
                return (
                    "<b>Message search:</b>\n"
                    "• Mode: <code>recent messages</code>\n"
                    "• Nothing found.",
                    [],
                )
            lines = [
                "<b>Message search:</b>",
                "• Mode: <code>recent messages</code>",
                f"• Messages: <code>{len(matches)}</code>",
            ]
            for item in matches[: max(1, min(limit or 10, 10))]:
                peer = item["peer"]
                message = item["message"]
                sender = item.get("sender")
                peer_title = utils.escape_html(
                    get_display_name(peer) or str(int(get_peer_id(peer)))
                )
                sender_title = (
                    utils.escape_html(get_display_name(sender) or "unknown")
                    if sender
                    else "unknown"
                )
                message_id = int(getattr(message, "id", 0) or 0)
                snippet = self._format_codex_bridge_message_snippet(
                    item.get("text") or ""
                )
                lines.append(
                    f"• <b>{peer_title}</b> · <b>{sender_title}</b> · <code>{message_id}</code>\n"
                    f"  <blockquote>{snippet}</blockquote>"
                )
            return "\n".join(lines), matches

        matches = await self._search_codex_bridge_messages(
            current_chat_id,
            normalized_query,
            raw_target=raw_target,
            reply_user_ref=reply_user_ref,
            limit=limit,
            module_search=module_search,
            skip_current_chat=skip_current_chat,
            prefer_files=prefer_files,
            extra_queries=extra_queries,
        )
        if not matches:
            if module_search:
                return (
                    "<b>Telegram module search:</b>\n"
                    f"• Request: <code>{utils.escape_html(normalized_query)}</code>\n"
                    "• Nothing useful found outside the current agent/status chat.",
                    [],
                )
            return (
                "<b>Message search:</b>\n"
                f"• Query: <code>{utils.escape_html(normalized_query)}</code>\n"
                "• Nothing found.",
                [],
            )
        if module_search:
            lines = [
                "<b>Telegram module search:</b>",
                f"• Request: <code>{utils.escape_html(normalized_query)}</code>",
                f"• Candidates: <code>{len(matches)}</code>",
            ]
            for item in matches[: max(1, min(limit or 10, 10))]:
                peer = item["peer"]
                message = item["message"]
                sender = item.get("sender")
                peer_title = utils.escape_html(
                    get_display_name(peer) or str(int(get_peer_id(peer)))
                )
                sender_title = (
                    utils.escape_html(get_display_name(sender) or "unknown")
                    if sender
                    else "unknown"
                )
                message_id = int(getattr(message, "id", 0) or 0)
                filename = str(item.get("filename") or "").strip()
                preview_source = item.get("file_preview") or item.get("text") or ""
                snippet = self._format_codex_bridge_message_snippet(
                    preview_source, limit=360
                )
                header = f"• <b>{peer_title}</b> · <b>{sender_title}</b> · <code>{message_id}</code>"
                if filename and filename != "file":
                    header += f" · <code>{utils.escape_html(filename)}</code>"
                lines.append(f"{header}\n  <blockquote>{snippet}</blockquote>")
            return "\n".join(lines), matches
        lines = [
            "<b>Message search:</b>",
            f"• Query: <code>{utils.escape_html(normalized_query)}</code>",
            f"• Matches: <code>{len(matches)}</code>",
        ]
        for item in matches[: max(1, min(limit or 10, 10))]:
            peer = item["peer"]
            message = item["message"]
            sender = item.get("sender")
            peer_title = utils.escape_html(
                get_display_name(peer) or str(int(get_peer_id(peer)))
            )
            sender_title = (
                utils.escape_html(get_display_name(sender) or "unknown")
                if sender
                else "unknown"
            )
            message_id = int(getattr(message, "id", 0) or 0)
            snippet = self._format_codex_bridge_message_snippet(item.get("text") or "")
            lines.append(
                f"• <b>{peer_title}</b> · <b>{sender_title}</b> · <code>{message_id}</code>\n"
                f"  <blockquote>{snippet}</blockquote>"
            )
        return "\n".join(lines), matches

    @staticmethod
    def _resolve_codex_batch_action_scan_limit(
        action: dict, default_limit: int = 10
    ) -> int:
        candidates = [int(action.get("limit") or default_limit)]
        if action.get("batch_all"):
            candidates.append(25)
        for key in ("batch_count", "batch_min", "batch_max"):
            value = action.get(key)
            if isinstance(value, int) and value > 0:
                candidates.append(value)
        return max(1, min(max(candidates), CODEX_TG_BATCH_ACTION_MAX_MATCHES))

    @staticmethod
    def _resolve_codex_batch_action_total(
        action: dict,
        matches_count: int,
        *,
        default_all_if_multiple: bool = False,
    ) -> int:
        if matches_count <= 0:
            return 0
        if action.get("batch_all"):
            return matches_count
        count = action.get("batch_count")
        if isinstance(count, int) and count > 0:
            return min(matches_count, count)
        batch_min = action.get("batch_min")
        batch_max = action.get("batch_max")
        if isinstance(batch_min, int) or isinstance(batch_max, int):
            low = int(batch_min or batch_max or 1)
            high = int(batch_max or batch_min or low)
            if low > high:
                low, high = high, low
            return min(matches_count, random.randint(low, high))
        if default_all_if_multiple and matches_count > 1:
            return matches_count
        return 1

    async def _collect_codex_batch_message_targets(self, current_chat_id: int, action: dict, **kwargs) -> tuple[list, bool]:
        matches, explicit = await self._collect_codex_batch_message_targets_raw(current_chat_id, action, **kwargs)
        return self._bridge_drop_secret_chats(matches), explicit

    async def _collect_codex_batch_message_targets_raw(
        self,
        current_chat_id: int,
        action: dict,
        *,
        reply_to_source: int = None,
        reply_user_ref: str = None,
        default_limit: int = 10,
    ) -> tuple[list, bool]:
        source_message_id = int(action.get("_source_message_id") or 0)
        explicit_ids = list(action.get("message_ids") or [])
        if not explicit_ids:
            for k in ("reply_to", "reply_to_message_id", "message_id"):
                v = action.get(k)
                if isinstance(v, int) and v > 0:
                    explicit_ids = [v]
                    break
                elif isinstance(v, str) and v.isdigit() and int(v) > 0:
                    explicit_ids = [int(v)]
                    break
        if explicit_ids:
            raw_target = str(action.get("target") or "current_chat").strip()
            if raw_target.lower() in {"", "current_chat", "this_chat", "here"}:
                peer = current_chat_id
                with contextlib.suppress(Exception):
                    peer = await self.client.get_entity(current_chat_id)
            else:
                peer, _label, _ = await self._resolve_codex_telegram_target(
                    current_chat_id,
                    raw_target,
                    reply_user_ref=reply_user_ref,
                )
            fetched = await self.client.get_messages(peer, ids=explicit_ids)
            if fetched is None:
                return [], True
            messages = fetched if isinstance(fetched, list) else [fetched]
            results = []
            seen = set()
            for message in messages:
                message_id = int(getattr(message, "id", 0) or 0)
                if not message_id or message_id in seen:
                    continue
                seen.add(message_id)
                sender = getattr(message, "sender", None)
                if sender is None:
                    with contextlib.suppress(Exception):
                        sender = await message.get_sender()
                results.append(
                    {
                        "peer": peer,
                        "message": message,
                        "sender": sender,
                        "text": getattr(message, "raw_text", None)
                        or getattr(message, "message", None)
                        or "",
                    }
                )
            return results, True

        raw_query = str(action.get("query") or "").strip()
        normalized_query = self._normalize_codex_bridge_match_key(raw_query)
        generic_message_queries = {
            "message",
            "messages",
            "msg",
            "msgs",
            "сообщение",
            "сообщения",
            "сообщений",
            "месседж",
            "месседжи",
            "любое сообщение",
            "любые сообщения",
            "последнее сообщение",
            "последние сообщения",
        }
        query = "" if normalized_query in generic_message_queries else raw_query
        if query:
            limit = self._resolve_codex_batch_action_scan_limit(
                action, default_limit=default_limit
            )
            matches = await self._search_codex_bridge_messages(
                current_chat_id,
                query,
                raw_target=str(action.get("target") or "current_chat"),
                reply_user_ref=reply_user_ref,
                limit=limit,
            )
            return matches, False

        resolved_targets = None
        if reply_to_source:
            raw_target = str(action.get("target") or "").strip()
            current_aliases = {
                "", "current_chat", "this_chat", "here", "chat",
                "чат", "в чат", "сюда", "этотчат", "текущий", "текущийчат", "здесь", "тут",
            }
            target_is_current = raw_target.lower() in current_aliases
            if not target_is_current:
                resolved_targets = await self._resolve_codex_message_search_targets(
                    current_chat_id,
                    raw_target,
                    reply_user_ref=reply_user_ref,
                )
                try:
                    cur_key = self._bridge_chat_key(current_chat_id)
                    target_is_current = bool(resolved_targets) and all(
                        self._bridge_chat_key(peer) == cur_key for peer in resolved_targets
                    )
                except Exception:
                    target_is_current = bool(resolved_targets) and all(
                        peer == current_chat_id for peer in resolved_targets
                    )
            if target_is_current:
                message = await self.client.get_messages(
                    current_chat_id, ids=reply_to_source
                )
                if not message:
                    return [], True
                sender = getattr(message, "sender", None)
                if sender is None:
                    with contextlib.suppress(Exception):
                        sender = await message.get_sender()
                peer = current_chat_id
                with contextlib.suppress(Exception):
                    peer = await self.client.get_entity(current_chat_id)
                return (
                    [
                        {
                            "peer": peer,
                            "message": message,
                            "sender": sender,
                            "text": getattr(message, "raw_text", None)
                            or getattr(message, "message", None)
                            or "",
                        }
                    ],
                    True,
                )

        recent_limit = self._resolve_codex_batch_action_scan_limit(
            action, default_limit=default_limit
        )
        targets = (
            resolved_targets
            if resolved_targets is not None
            else await self._resolve_codex_message_search_targets(
                current_chat_id,
                str(action.get("target") or "current_chat"),
                reply_user_ref=reply_user_ref,
            )
        )
        recent_results = []
        seen = set()
        for peer in targets:
            with contextlib.suppress(Exception):
                async for message in self.client.iter_messages(
                    peer, limit=recent_limit * 2
                ):
                    message_id = int(getattr(message, "id", 0) or 0)
                    if not message_id:
                        continue
                    if source_message_id and message_id == source_message_id:
                        continue
                    peer_id = int(get_peer_id(peer))
                    if (peer_id, message_id) in seen:
                        continue
                    if getattr(message, "action", None) is not None:
                        continue
                    sender = getattr(message, "sender", None)
                    if sender is None:
                        with contextlib.suppress(Exception):
                            sender = await message.get_sender()
                    seen.add((peer_id, message_id))
                    raw_text = (
                        getattr(message, "raw_text", None)
                        or getattr(message, "message", None)
                        or ""
                    )
                    if not raw_text and getattr(message, "media", None) is not None:
                        raw_text = "[media]"
                    recent_results.append(
                        {
                            "peer": peer,
                            "message": message,
                            "sender": sender,
                            "text": raw_text,
                        }
                    )
                    if len(recent_results) >= recent_limit:
                        return recent_results, False

        return recent_results, False
