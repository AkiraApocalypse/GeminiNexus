"""Мост: сведения о чатах и людях."""

import contextlib
from datetime import datetime, timezone
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.utils import get_display_name, get_peer_id


class BridgePeerInfoMixin:
    @staticmethod
    def _extract_codex_bridge_full_user_chat(full_user, chat_id):
        raw_id = (
            getattr(chat_id, "channel_id", None)
            or getattr(chat_id, "chat_id", None)
            or chat_id
        )
        with contextlib.suppress(Exception):
            target_id = abs(int(raw_id))
            for candidate in getattr(full_user, "chats", None) or []:
                if not isinstance(candidate, (tg_types.Channel, tg_types.Chat)):
                    continue
                candidate_id = getattr(candidate, "id", None)
                if candidate_id is not None and abs(int(candidate_id)) == target_id:
                    return candidate
        return None

    async def _resolve_codex_personal_channel_entity(self, channel_id, full_user=None):
        embedded = self._extract_codex_bridge_full_user_chat(full_user, channel_id)
        if embedded is not None:
            return embedded
        return await self._resolve_codex_bridge_optional_entity(
            channel_id, peer_kind="channel"
        )

    @staticmethod
    def _extract_codex_bridge_full_user_entity(full_user, fallback_entity):
        candidates = getattr(full_user, "users", None) or []
        fallback_id = getattr(fallback_entity, "id", None)
        for candidate in candidates:
            if not isinstance(candidate, tg_types.User):
                continue
            if (
                fallback_id is not None
                and getattr(candidate, "id", None) == fallback_id
            ):
                return candidate
        if len(candidates) == 1 and isinstance(candidates[0], tg_types.User):
            return candidates[0]
        return fallback_entity

    async def _search_codex_bridge_entities(
        self,
        query: str,
        current_chat_id: int = None,
        target=None,
        limit: int = 10,
        account_wide: bool = False,
    ) -> list:
        raw_query = str(query or "").strip()
        if not raw_query:
            return []
        query_variants = self._build_codex_bridge_query_variants(raw_query)
        max_limit = max(1, min(limit or 10, 25))
        results = {}
        hidden = await self._bridge_hidden_from_lookup()

        def add_entity(entity):
            if not entity:
                return
            with contextlib.suppress(Exception):
                peer_id = int(get_peer_id(entity))
                if peer_id == int(getattr(self.me, "id", 0) or 0) or self._bridge_chat_key(entity) in hidden:
                    return
                results[peer_id] = entity

        exact_candidates = []
        for variant in query_variants:
            if variant not in exact_candidates:
                exact_candidates.append(variant)
            if not variant.startswith("@") and variant.isascii() and " " not in variant:
                exact_candidates.append(f"@{variant}")
        for candidate in exact_candidates:
            with contextlib.suppress(Exception):
                entity = await self.client.get_entity(
                    int(candidate) if candidate.lstrip("-").isdigit() else candidate
                )
                add_entity(entity)
                if len(results) >= max_limit:
                    return list(results.values())[:max_limit]

        search_targets = []
        if target:
            search_targets.append(target)
        elif current_chat_id:
            with contextlib.suppress(Exception):
                current_entity = await self.client.get_entity(current_chat_id)
                if isinstance(current_entity, (tg_types.Channel, tg_types.Chat)):
                    search_targets.append(current_entity)

        for peer in search_targets:
            with contextlib.suppress(Exception):
                async for participant in self.client.iter_participants(
                    peer, search=raw_query, limit=max_limit * 5
                ):
                    participant_id = str(getattr(participant, "id", ""))
                    if self._codex_bridge_match_fields(
                        [
                            get_display_name(participant) or "",
                            getattr(participant, "username", "") or "",
                        ],
                        query_variants,
                        exact_id=participant_id,
                    ):
                        add_entity(participant)
                        if len(results) >= max_limit:
                            return list(results.values())[:max_limit]
        if len(results) < max_limit:
            for peer in search_targets:
                with contextlib.suppress(Exception):
                    async for participant in self.client.iter_participants(
                        peer,
                        limit=min(max(max_limit * 30, 120), 400),
                    ):
                        participant_id = str(getattr(participant, "id", ""))
                        if self._codex_bridge_match_fields(
                            [
                                get_display_name(participant) or "",
                                getattr(participant, "username", "") or "",
                            ],
                            query_variants,
                            exact_id=participant_id,
                        ):
                            add_entity(participant)
                            if len(results) >= max_limit:
                                return list(results.values())[:max_limit]

        with contextlib.suppress(Exception):
            async for dialog in self.client.iter_dialogs(limit=300):
                entity = getattr(dialog, "entity", None)
                if not entity:
                    continue
                entity_id = str(int(get_peer_id(entity)))
                if self._codex_bridge_match_fields(
                    [
                        getattr(dialog, "title", "") or "",
                        get_display_name(entity) or "",
                        getattr(entity, "username", "") or "",
                    ],
                    query_variants,
                    exact_id=entity_id,
                ):
                    add_entity(entity)
                    if len(results) >= max_limit:
                        break

        if len(results) < max_limit:
            message_search_terms = []
            for item in [raw_query, *query_variants]:
                candidate = str(item or "").strip()
                if len(candidate) < 3 or candidate in message_search_terms:
                    continue
                message_search_terms.append(candidate)
                if len(message_search_terms) >= 3:
                    break
            dialogs_to_scan = []
            if target:
                dialogs_to_scan.append(target)
            elif current_chat_id:
                with contextlib.suppress(Exception):
                    current_entity = await self.client.get_entity(current_chat_id)
                    if current_entity:
                        dialogs_to_scan.append(current_entity)
            with contextlib.suppress(Exception):
                secret_chats = self._bridge_secret_chat_keys()
                async for dialog in self.client.iter_dialogs(
                    limit=200 if account_wide else 80
                ):
                    entity = getattr(dialog, "entity", None)
                    if not entity or self._bridge_chat_key(entity) in secret_chats:
                        continue
                    peer_id = int(get_peer_id(entity))
                    if any(
                        int(get_peer_id(existing)) == peer_id
                        for existing in dialogs_to_scan
                    ):
                        continue
                    dialogs_to_scan.append(entity)
                    if len(dialogs_to_scan) >= (120 if account_wide else 40):
                        break
            for peer in dialogs_to_scan:
                for term in message_search_terms:
                    with contextlib.suppress(Exception):
                        async for message in self.client.iter_messages(
                            peer, search=term, limit=12 if account_wide else 8
                        ):
                            sender = getattr(message, "sender", None)
                            if sender is None:
                                with contextlib.suppress(Exception):
                                    sender = await message.get_sender()
                            if sender:
                                sender_id = str(getattr(sender, "id", ""))
                                sender_fields = [
                                    get_display_name(sender) or "",
                                    getattr(sender, "title", "") or "",
                                    getattr(sender, "username", "") or "",
                                    getattr(message, "raw_text", None)
                                    or getattr(message, "message", None)
                                    or "",
                                ]
                                if self._codex_bridge_match_fields(
                                    sender_fields, query_variants, exact_id=sender_id
                                ):
                                    add_entity(sender)
                                    if len(results) >= max_limit:
                                        return list(results.values())[:max_limit]
                            text_value = (
                                getattr(message, "raw_text", None)
                                or getattr(message, "message", None)
                                or ""
                            )
                            if (
                                sender
                                and text_value
                                and self._codex_bridge_match_fields(
                                    [text_value], query_variants
                                )
                            ):
                                add_entity(sender)
                                if len(results) >= max_limit:
                                    return list(results.values())[:max_limit]

        return list(results.values())[:max_limit]

    @staticmethod
    def _format_codex_audio_duration(duration) -> str:
        try:
            total_seconds = int(duration or 0)
        except Exception:
            return ""
        if total_seconds <= 0:
            return ""
        minutes, seconds = divmod(total_seconds, 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes}:{seconds:02d}"

    @staticmethod
    def _collect_codex_bridge_usernames(entity) -> tuple[list[str], list[str]]:
        active = []
        inactive = []

        def add_name(bucket: list[str], value):
            name = str(value or "").strip().lstrip("@")
            if not name:
                return
            if name not in bucket:
                bucket.append(name)

        add_name(active, getattr(entity, "username", None))
        for item in getattr(entity, "usernames", None) or []:
            name = getattr(item, "username", None)
            if getattr(item, "active", False):
                add_name(active, name)
            else:
                add_name(inactive, name)
        inactive = [name for name in inactive if name not in active]
        return active, inactive

    @staticmethod
    def _format_codex_bridge_birthday(birthday) -> str:
        if not birthday:
            return ""
        day = getattr(birthday, "day", None)
        month = getattr(birthday, "month", None)
        year = getattr(birthday, "year", None)
        if not day or not month:
            return ""
        if year:
            return f"{int(day):02d}.{int(month):02d}.{int(year)}"
        return f"{int(day):02d}.{int(month):02d}"

    @staticmethod
    def _format_codex_bridge_profile_tab(tab) -> str:
        if not tab:
            return ""
        cls_name = str(tab.__class__.__name__ or "").strip()
        normalized = cls_name[:1].lower() + cls_name[1:] if cls_name else ""
        mapping = {
            "profileTabPosts": "posts",
            "profileTabGifts": "gifts",
            "profileTabMedia": "media",
            "profileTabFiles": "files",
            "profileTabMusic": "music",
            "profileTabVoice": "voice",
            "profileTabLinks": "links",
            "profileTabGifs": "gifs",
        }
        return mapping.get(normalized, normalized or cls_name)

    @staticmethod
    def _format_codex_bridge_emoji_status(status) -> str:
        if not status:
            return ""
        cls_name = str(status.__class__.__name__ or "").strip()
        if cls_name.lower().endswith("empty"):
            return ""
        title = str(getattr(status, "title", None) or "").strip()
        document_id = getattr(status, "document_id", None)
        collectible_id = getattr(status, "collectible_id", None)
        until = getattr(status, "until", None)
        parts = []
        if title:
            parts.append(utils.escape_html(title))
        elif collectible_id is not None:
            parts.append(
                f"collectible <code>{utils.escape_html(str(collectible_id))}</code>"
            )
        elif document_id is not None:
            parts.append(f"<code>{utils.escape_html(str(document_id))}</code>")
        else:
            parts.append(f"<code>{utils.escape_html(cls_name or 'EmojiStatus')}</code>")
        if until:
            with contextlib.suppress(Exception):
                until_text = datetime.fromtimestamp(
                    int(until), tz=timezone.utc
                ).strftime("%Y-%m-%d %H:%M UTC")
                parts.append(f"until <code>{utils.escape_html(until_text)}</code>")
        return " · ".join(parts)

    @staticmethod
    def _codex_bridge_value_present(value) -> bool:
        if value is None:
            return False
        if isinstance(value, str):
            return bool(value.strip())
        if isinstance(value, (list, tuple, set, dict)):
            return bool(value)
        return True

    @staticmethod
    def _parse_codex_bridge_bool(value, *, default=None):
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        raw = str(value).strip().lower()
        if raw in {"1", "true", "yes", "y", "on", "enable", "enabled", "да", "вкл"}:
            return True
        if raw in {
            "0",
            "false",
            "no",
            "n",
            "off",
            "disable",
            "disabled",
            "нет",
            "выкл",
        }:
            return False
        return default

    def _get_codex_bridge_bool_arg(self, action: dict, *keys: str):
        for key in keys:
            if key in action:
                value = self._parse_codex_bridge_bool(action.get(key))
                if value is None:
                    raise RuntimeError(f"{key} must be boolean")
                return value
        return None

    def _format_codex_bridge_generic_value(
        self,
        value,
        *,
        item_limit: int = 6,
        char_limit: int = 180,
    ) -> str:
        if not self._codex_bridge_value_present(value):
            return ""
        if isinstance(value, bool):
            return f"<code>{'true' if value else 'false'}</code>"
        if isinstance(value, (int, float)):
            return f"<code>{utils.escape_html(str(value))}</code>"
        if isinstance(value, (tg_types.User, tg_types.Channel, tg_types.Chat)):
            peer_id = utils.escape_html(str(int(get_peer_id(value))))
            return f"{self._format_codex_bridge_brief_entity(value)} · <code>{peer_id}</code>"
        if isinstance(value, dict):
            parts = []
            items = list(value.items())
            for key, item in items[:item_limit]:
                rendered = self._format_codex_bridge_generic_value(
                    item,
                    item_limit=max(2, item_limit // 2),
                    char_limit=max(48, char_limit // 2),
                )
                if rendered:
                    parts.append(f"{utils.escape_html(str(key))}={rendered}")
            if not parts:
                return ""
            if len(items) > item_limit:
                parts.append(f"<code>+{len(items) - item_limit}</code>")
            return ", ".join(parts)
        if isinstance(value, (list, tuple, set)):
            items = list(value)
            parts = []
            for item in items[:item_limit]:
                rendered = self._format_codex_bridge_generic_value(
                    item,
                    item_limit=max(2, item_limit // 2),
                    char_limit=max(48, char_limit // 2),
                )
                if rendered:
                    parts.append(rendered)
            if not parts:
                return ""
            if len(items) > item_limit:
                parts.append(f"<code>+{len(items) - item_limit}</code>")
            return ", ".join(parts)
        text = " ".join(str(value).split())
        if len(text) > char_limit:
            text = text[: char_limit - 1].rstrip() + "…"
        return f"<code>{utils.escape_html(text)}</code>"

    def _format_codex_bridge_object_fields(
        self,
        value,
        field_names: tuple[str, ...] | list[str],
        *,
        item_limit: int = 6,
        char_limit: int = 180,
    ) -> str:
        if not self._codex_bridge_value_present(value):
            return ""
        parts = []
        for field_name in field_names:
            field_value = getattr(value, field_name, None)
            if not self._codex_bridge_value_present(field_value):
                continue
            rendered = self._format_codex_bridge_generic_value(
                field_value,
                item_limit=item_limit,
                char_limit=char_limit,
            )
            if rendered:
                parts.append(f"{utils.escape_html(str(field_name))}={rendered}")
        return ", ".join(parts)

    async def _resolve_codex_bridge_optional_entity(
        self, raw_peer, *, peer_kind: str | None = None
    ):
        if isinstance(raw_peer, (tg_types.User, tg_types.Channel, tg_types.Chat)):
            return raw_peer
        if raw_peer is None:
            return None
        candidates = [raw_peer]
        if isinstance(raw_peer, int):
            peer_id = int(raw_peer)
            if peer_kind == "channel":
                candidates = [tg_types.PeerChannel(peer_id), raw_peer]
            elif peer_kind == "user":
                candidates = [tg_types.PeerUser(peer_id), raw_peer]
            elif peer_kind == "chat":
                candidates = [tg_types.PeerChat(peer_id), raw_peer]
            else:
                candidates = [
                    raw_peer,
                    tg_types.PeerChannel(peer_id),
                    tg_types.PeerChat(peer_id),
                    tg_types.PeerUser(peer_id),
                ]
        for candidate in candidates:
            with contextlib.suppress(Exception):
                return await self.client.get_entity(candidate)
        return None

    async def _format_codex_bridge_resolved_peer(
        self, raw_peer, *, peer_kind: str | None = None
    ) -> str:
        entity = await self._resolve_codex_bridge_optional_entity(
            raw_peer, peer_kind=peer_kind
        )
        if entity:
            return self._format_codex_bridge_generic_value(entity)
        return self._format_codex_bridge_generic_value(raw_peer)

    def _format_codex_bridge_available_reactions(self, value) -> str:
        if not self._codex_bridge_value_present(value):
            return ""
        reaction_items = getattr(value, "reactions", None)
        if reaction_items is None and isinstance(value, (list, tuple)):
            reaction_items = value
        formatted = []
        if isinstance(reaction_items, (list, tuple)):
            for item in list(reaction_items)[:16]:
                reaction = getattr(item, "reaction", None) or item
                text = self._format_codex_reaction_item(reaction)
                if text and text not in formatted:
                    formatted.append(text)
        parts = []
        if formatted:
            preview = ", ".join(formatted[:12])
            if len(formatted) > 12:
                preview += f" +{len(formatted) - 12}"
            parts.append(f"<code>{utils.escape_html(preview)}</code>")
        details = self._format_codex_bridge_object_fields(
            value,
            ("allow_all", "allow_custom", "hash"),
            item_limit=4,
            char_limit=64,
        )
        if details:
            parts.append(details)
        if not parts:
            return self._format_codex_bridge_generic_value(
                value, item_limit=8, char_limit=220
            )
        return " · ".join(parts)

    @staticmethod
    def _append_codex_bridge_section(
        lines: list[str], title: str, items: list[str]
    ) -> None:
        section_items = [str(item) for item in (items or []) if str(item or "").strip()]
        if not section_items:
            return
        if lines and lines[-1] != "":
            lines.append("")
        lines.append(f"<b>{utils.escape_html(title)}:</b>")
        lines.extend(section_items)

    async def _build_codex_personal_channel_lines(
        self, channel_id, message_id=None, *, full_user=None
    ) -> list[str]:
        if channel_id is None:
            return []
        resolved = await self._resolve_codex_personal_channel_entity(
            channel_id, full_user=full_user
        )
        message_suffix = ""
        if message_id is not None:
            message_suffix = f" · msg <code>{utils.escape_html(str(message_id))}</code>"
        if resolved is None:
            return [
                f"• Personal channel: <code>{utils.escape_html(str(channel_id))}</code>{message_suffix}"
            ]
        lines = [
            f"• Channel: {self._format_codex_bridge_generic_value(resolved)}{message_suffix}",
        ]
        member_count = await self._get_codex_bridge_peer_member_count(resolved)
        if member_count is not None:
            count_label = self._codex_bridge_member_count_label(resolved).capitalize()
            lines.append(f"• {count_label}: <code>{member_count}</code>")
        lines.append("<b>Personal channel full:</b>")
        nested_summary = await self._build_codex_peer_info_summary(resolved)
        skipped_header = False
        for raw_line in nested_summary.splitlines():
            clean = str(raw_line or "").strip()
            if not clean:
                continue
            if (
                not skipped_header
                and clean.startswith("<b>")
                and clean.endswith(":</b>")
            ):
                skipped_header = True
                continue
            if clean.startswith("<b>") and clean.endswith(":</b>"):
                lines.append(clean)
                continue
            if clean.startswith("• "):
                clean = clean[2:]
            lines.append(f"◦ {clean}")
        return lines

    async def _build_codex_profile_music_lines(self, entity, full_user) -> list[str]:
        if not isinstance(entity, tg_types.User):
            return []
        full_info = getattr(full_user, "full_user", None)
        primary_document = getattr(full_info, "saved_music", None)
        documents = []
        total = None
        request_cls = getattr(
            getattr(tl_functions, "users", None), "GetSavedMusicRequest", None
        )
        if request_cls is not None:
            with contextlib.suppress(Exception):
                saved_music = await self._call_codex_tl_request(
                    request_cls,
                    id=entity,
                    offset=0,
                    limit=3,
                    hash=0,
                )
                documents = [
                    doc
                    for doc in (getattr(saved_music, "documents", None) or [])
                    if doc
                ]
                count_value = getattr(saved_music, "count", None)
                if isinstance(count_value, int):
                    total = count_value
        if primary_document and not any(
            getattr(doc, "id", None) == getattr(primary_document, "id", None)
            for doc in documents
        ):
            documents.insert(0, primary_document)
        preview_docs = documents[:3]
        if total is None:
            total = len(documents)
        if total <= 0 and not preview_docs:
            return []
        if total == 1 and preview_docs:
            formatted = self._format_codex_saved_music_document(preview_docs[0])
            if formatted:
                return [f"• Profile music: {formatted}"]
            return ["• Profile music: <code>1 track</code>"]
        lines = [f"• Profile music: <code>{int(total)}</code>"]
        shown = 0
        for index, document in enumerate(preview_docs, start=1):
            formatted = self._format_codex_saved_music_document(document)
            if not formatted:
                continue
            lines.append(f"• Track {index}: {formatted}")
            shown += 1
        remaining = int(total) - shown
        if remaining > 0:
            lines.append(f"• +tracks: <code>{remaining}</code>")
        return lines

    async def _build_codex_peer_info_summary(
        self,
        entity,
        *,
        is_current_chat: bool = False,
        reveal_sensitive: bool | None = None,
        only_fields: list[str] | None = None,
    ) -> str:
        kind = self._describe_codex_bridge_entity(entity)
        title = utils.escape_html(get_display_name(entity) or "Unknown")
        username = utils.escape_html(self._format_codex_bridge_username(entity))
        peer_id = utils.escape_html(str(int(get_peer_id(entity))))
        is_self_profile = int(get_peer_id(entity)) == int(
            getattr(getattr(self, "me", None), "id", 0) or 0
        )
        if reveal_sensitive is None:
            reveal_sensitive = is_self_profile
        allow_sensitive_self = bool(reveal_sensitive and is_self_profile)
        only_field_set = {
            str(item).strip().lower()
            for item in (only_fields or [])
            if str(item).strip()
        }
        if is_self_profile:
            header = "<b>Your profile:</b>"
        elif is_current_chat and isinstance(entity, tg_types.User):
            header = "<b>Current dialog:</b>"
        elif is_current_chat:
            header = "<b>Current chat:</b>"
        elif isinstance(entity, tg_types.User):
            header = "<b>User:</b>"
        elif isinstance(entity, (tg_types.Channel, tg_types.Chat)):
            header = "<b>Chat:</b>"
        else:
            header = "<b>Peer info:</b>"

        title_label = "Display name" if isinstance(entity, tg_types.User) else "Title"
        summary_lines = [header]
        base_lines = [
            f"• {title_label}: <b>{title}</b>",
            f"• Type: <code>{utils.escape_html(kind)}</code>",
            f"• Username: <code>{username}</code>",
            f"• ID: <code>{peer_id}</code>",
        ]
        if is_current_chat:
            base_lines.append("• Context: <code>current_chat</code>")

        if isinstance(entity, tg_types.User):
            return await self._codex_user_info_summary(
                allow_sensitive_self=allow_sensitive_self,
                base_lines=base_lines,
                entity=entity,
                is_current_chat=is_current_chat,
                is_self_profile=is_self_profile,
                kind=kind,
                only_field_set=only_field_set,
                peer_id=peer_id,
                reveal_sensitive=reveal_sensitive,
                summary_lines=summary_lines,
                title_label=title_label,
            )

        member_count = await self._get_codex_bridge_peer_member_count(entity)
        active_usernames, inactive_usernames = self._collect_codex_bridge_usernames(
            entity
        )
        if member_count is not None:
            count_label = self._codex_bridge_member_count_label(entity)
            base_lines.append(f"• {count_label}: <code>{member_count}</code>")
        if len(active_usernames) > 1:
            base_lines.append(
                "• Usernames: <code>{}</code>".format(
                    utils.escape_html(
                        ", ".join(f"@{item}" for item in active_usernames)
                    )
                )
            )
        if inactive_usernames:
            base_lines.append(
                "• Inactive usernames: <code>{}</code>".format(
                    utils.escape_html(
                        ", ".join(f"@{item}" for item in inactive_usernames)
                    )
                )
            )

        status_lines = []
        emoji_status = self._format_codex_bridge_emoji_status(
            getattr(entity, "emoji_status", None)
        )
        if emoji_status:
            status_lines.append(f"• Emoji status: {emoji_status}")
        flags = []
        for key in (
            "broadcast",
            "megagroup",
            "gigagroup",
            "forum",
            "verified",
            "scam",
            "fake",
            "join_to_send",
            "join_request",
            "noforwards",
            "signatures",
            "signature_profiles",
            "autotranslation",
        ):
            if getattr(entity, key, False):
                flags.append(key)
        if flags:
            status_lines.append(
                f"• Flags: <code>{utils.escape_html(', '.join(flags))}</code>"
            )

        about_lines = []
        full_chat = None
        with contextlib.suppress(Exception):
            if isinstance(entity, tg_types.Channel):
                full = await self.client(
                    tl_functions.channels.GetFullChannelRequest(channel=entity)
                )
                full_chat = getattr(full, "full_chat", None)
            elif isinstance(entity, tg_types.Chat):
                full = await self.client(
                    tl_functions.messages.GetFullChatRequest(chat_id=entity.id)
                )
                full_chat = getattr(full, "full_chat", None)
        about = getattr(full_chat, "about", None)
        if about:
            about_lines.append(f"• About: <i>{utils.escape_html(str(about)[:700])}</i>")

        channel_lines = []
        linked_chat_id = getattr(full_chat, "linked_chat_id", None)
        if linked_chat_id is not None:
            linked_chat = await self._format_codex_bridge_resolved_peer(
                linked_chat_id, peer_kind="channel"
            )
            channel_lines.append(f"• Linked chat: {linked_chat}")
        slowmode_seconds = getattr(full_chat, "slowmode_seconds", None)
        if isinstance(slowmode_seconds, int) and slowmode_seconds > 0:
            channel_lines.append(
                f"• Slowmode: <code>{utils.escape_html(self._format_elapsed_compact(int(slowmode_seconds)))}</code>"
            )
        ttl_period = getattr(full_chat, "ttl_period", None)
        if isinstance(ttl_period, int) and ttl_period > 0:
            channel_lines.append(
                f"• Message TTL: <code>{utils.escape_html(self._format_elapsed_compact(int(ttl_period)))}</code>"
            )
        requests_pending = getattr(full_chat, "requests_pending", None)
        if isinstance(requests_pending, int):
            channel_lines.append(
                f"• Pending join requests: <code>{requests_pending}</code>"
            )
        available_reactions = self._format_codex_bridge_available_reactions(
            getattr(full_chat, "available_reactions", None)
        )
        if available_reactions:
            channel_lines.append(f"• Available reactions: {available_reactions}")
        pending_suggestions = self._format_codex_bridge_generic_value(
            getattr(full_chat, "pending_suggestions", None),
            item_limit=8,
            char_limit=220,
        )
        if pending_suggestions:
            channel_lines.append(f"• Pending suggestions: {pending_suggestions}")
        default_send_as = getattr(full_chat, "default_send_as", None)
        if default_send_as is not None:
            channel_lines.append(
                f"• Default send as: {await self._format_codex_bridge_resolved_peer(default_send_as)}"
            )
        groupcall_default_join_as = getattr(
            full_chat, "groupcall_default_join_as", None
        )
        if groupcall_default_join_as is not None:
            channel_lines.append(
                "• Groupcall join as: {}".format(
                    await self._format_codex_bridge_resolved_peer(
                        groupcall_default_join_as
                    )
                )
            )
        stats_dc = getattr(full_chat, "stats_dc", None)
        if stats_dc is not None:
            channel_lines.append(
                f"• stats_dc: <code>{utils.escape_html(str(stats_dc))}</code>"
            )
        main_tab = self._format_codex_bridge_profile_tab(
            getattr(full_chat, "main_tab", None)
        )
        if main_tab:
            channel_lines.append(
                f"• Main tab: <code>{utils.escape_html(main_tab)}</code>"
            )

        appearance_lines = []
        theme_emoticon = str(getattr(full_chat, "theme_emoticon", None) or "").strip()
        if theme_emoticon:
            appearance_lines.append(
                f"• Theme: <code>{utils.escape_html(theme_emoticon)}</code>"
            )
        location = getattr(full_chat, "location", None)
        address = str(getattr(location, "address", None) or "").strip()
        if address:
            appearance_lines.append(
                f"• Address: <code>{utils.escape_html(address)}</code>"
            )
        wallpaper = getattr(full_chat, "wallpaper", None)
        wallpaper_rendered = self._format_codex_bridge_object_fields(
            wallpaper,
            ("id", "slug", "emoticon", "dark", "settings"),
            item_limit=5,
            char_limit=220,
        )
        if not wallpaper_rendered:
            wallpaper_rendered = self._format_codex_bridge_generic_value(
                wallpaper, item_limit=6, char_limit=220
            )
        if wallpaper_rendered:
            appearance_lines.append(f"• Wallpaper: {wallpaper_rendered}")
        stories = getattr(full_chat, "stories", None) or getattr(
            entity, "stories", None
        )
        stories_rendered = self._format_codex_bridge_object_fields(
            stories,
            (
                "count",
                "stories_count",
                "max_read_id",
                "pinned_to_top_count",
                "archive_id",
                "stealth_mode",
            ),
            item_limit=6,
            char_limit=220,
        )
        if not stories_rendered:
            stories_rendered = self._format_codex_bridge_generic_value(
                stories, item_limit=6, char_limit=220
            )
        if stories_rendered:
            appearance_lines.append(f"• Stories: {stories_rendered}")
        emojiset = getattr(full_chat, "emojiset", None) or getattr(
            entity, "emojiset", None
        )
        emojiset_rendered = self._format_codex_bridge_object_fields(
            emojiset,
            ("id", "title", "short_name", "emoticon"),
            item_limit=5,
            char_limit=220,
        )
        if not emojiset_rendered:
            emojiset_rendered = self._format_codex_bridge_generic_value(
                emojiset, item_limit=6, char_limit=220
            )
        if emojiset_rendered:
            appearance_lines.append(f"• Emojiset: {emojiset_rendered}")

        counts_lines = []
        boosts_applied = getattr(full_chat, "boosts_applied", None)
        if isinstance(boosts_applied, int):
            counts_lines.append(f"• Your boosts: <code>{boosts_applied}</code>")
        boosts_unrestrict = getattr(full_chat, "boosts_unrestrict", None)
        if isinstance(boosts_unrestrict, int):
            counts_lines.append(
                f"• Boosts to unrestrict: <code>{boosts_unrestrict}</code>"
            )
        stargifts_count = getattr(full_chat, "stargifts_count", None)
        if isinstance(stargifts_count, int):
            counts_lines.append(f"• Star Gifts: <code>{stargifts_count}</code>")
        send_paid_messages_stars = getattr(full_chat, "send_paid_messages_stars", None)
        if send_paid_messages_stars is not None:
            counts_lines.append(
                f"• Paid msg price: <code>{utils.escape_html(str(send_paid_messages_stars))}</code>"
            )

        self._append_codex_bridge_section(summary_lines, "Base", base_lines)
        self._append_codex_bridge_section(summary_lines, "Status", status_lines)
        self._append_codex_bridge_section(summary_lines, "Description", about_lines)
        self._append_codex_bridge_section(summary_lines, "Channel", channel_lines)
        self._append_codex_bridge_section(summary_lines, "Appearance", appearance_lines)
        self._append_codex_bridge_section(summary_lines, "Counts", counts_lines)
        return "\n".join(summary_lines)

    async def _codex_user_info_summary(
        self,
        *,
        allow_sensitive_self,
        base_lines,
        entity,
        is_current_chat,
        is_self_profile,
        kind,
        only_field_set,
        peer_id,
        reveal_sensitive,
        summary_lines,
        title_label,
    ):
        full_user = await self._get_codex_bridge_full_user(entity)
        full_info = getattr(full_user, "full_user", None)
        full_entity = self._extract_codex_bridge_full_user_entity(full_user, entity)

        resolved_title = utils.escape_html(
            get_display_name(full_entity) or get_display_name(entity) or "Unknown"
        )
        resolved_username = utils.escape_html(
            self._format_codex_bridge_username(full_entity)
        )
        base_lines = [
            f"• {title_label}: <b>{resolved_title}</b>",
            f"• Type: <code>{utils.escape_html(kind)}</code>",
            f"• Username: <code>{resolved_username}</code>",
            f"• ID: <code>{peer_id}</code>",
        ]
        if is_current_chat:
            base_lines.append("• Context: <code>current_chat</code>")

        first_name = str(
            getattr(full_entity, "first_name", None)
            or getattr(entity, "first_name", None)
            or ""
        ).strip()
        last_name = str(
            getattr(full_entity, "last_name", None)
            or getattr(entity, "last_name", None)
            or ""
        ).strip()
        phone = str(
            getattr(full_entity, "phone", None)
            or getattr(entity, "phone", None)
            or ""
        ).strip()
        active_usernames, inactive_usernames = self._collect_codex_bridge_usernames(
            full_entity
        )

        if only_field_set in ({"phone"}, {"number"}, {"phone_number"}):
            if allow_sensitive_self and phone and phone.lower() != "phone?":
                return "<code>phone=+{}</code>".format(utils.escape_html(phone))
            if is_self_profile:
                if reveal_sensitive:
                    return "<code>phone=not_found</code>"
                return "<code>phone=hidden</code>"
            return "<code>phone=unavailable</code>"
        if only_field_set in (
            {"birthday"},
            {"date_of_birth"},
            {"birthdate"},
            {"dob"},
        ):
            birthday_text = self._format_codex_bridge_birthday(
                getattr(full_info, "birthday", None)
            )
            if allow_sensitive_self and birthday_text:
                return "<code>birthday={}</code>".format(
                    utils.escape_html(birthday_text)
                )
            if is_self_profile:
                if reveal_sensitive:
                    return "<code>birthday=not_found</code>"
                return "<code>birthday=hidden</code>"
            return "<code>birthday=unavailable</code>"

        personal_channel_field_aliases = {
            "personal_channel",
            "personal_channel_id",
            "personal_channel_subscribers",
            "profile_channel",
            "profile_channel_subscribers",
            "subscribers",
            "members",
        }
        if only_field_set and only_field_set.issubset(
            personal_channel_field_aliases
        ):
            personal_channel_id = getattr(full_info, "personal_channel_id", None)
            if personal_channel_id is None:
                if "personal_channel_subscribers" in only_field_set:
                    return (
                        "<code>personal_channel=not_found</code>\n"
                        "<code>personal_channel_subscribers=not_found</code>"
                    )
                return "<code>personal_channel=not_found</code>"
            personal_channel_entity = (
                await self._resolve_codex_personal_channel_entity(
                    personal_channel_id, full_user=full_user
                )
            )
            channel_label = utils.escape_html(str(personal_channel_id))
            if personal_channel_entity is not None:
                channel_title = get_display_name(personal_channel_entity) or ""
                channel_username = self._format_codex_bridge_username(
                    personal_channel_entity
                )
                channel_bits = [
                    item
                    for item in (channel_title, channel_username)
                    if item and item != "-"
                ]
                if channel_bits:
                    channel_label = utils.escape_html(" · ".join(channel_bits))
            member_count = (
                await self._get_codex_bridge_peer_member_count(
                    personal_channel_entity
                )
                if personal_channel_entity is not None
                else None
            )
            wants_subscriber_count = (
                "personal_channel_subscribers" in only_field_set
                or only_field_set == {"subscribers"}
            )
            if wants_subscriber_count:
                if member_count is None:
                    return (
                        f"<code>personal_channel={channel_label}</code>\n"
                        "<code>personal_channel_subscribers=unknown</code>"
                    )
                return (
                    f"<code>personal_channel={channel_label}</code>\n"
                    f"<code>personal_channel_subscribers={member_count}</code>"
                )
            if member_count is None:
                return f"<code>personal_channel={channel_label}</code>"
            count_label = self._codex_bridge_member_count_label(
                personal_channel_entity
            )
            return (
                f"<code>personal_channel={channel_label}</code>\n"
                f"<code>{utils.escape_html(count_label)}={member_count}</code>"
            )

        profile_lines = []
        if first_name:
            profile_lines.append(
                f"• Name: <code>{utils.escape_html(first_name)}</code>"
            )
        if last_name:
            profile_lines.append(
                f"• Surname: <code>{utils.escape_html(last_name)}</code>"
            )
        if allow_sensitive_self and phone and phone.lower() != "phone?":
            profile_lines.append(
                f"• Phone: <code>+{utils.escape_html(phone)}</code>"
            )
        if len(active_usernames) > 1:
            profile_lines.append(
                "• Usernames: <code>{}</code>".format(
                    utils.escape_html(
                        ", ".join(f"@{item}" for item in active_usernames)
                    )
                )
            )
        if inactive_usernames:
            profile_lines.append(
                "• Inactive usernames: <code>{}</code>".format(
                    utils.escape_html(
                        ", ".join(f"@{item}" for item in inactive_usernames)
                    )
                )
            )

        status_lines = []
        emoji_status = self._format_codex_bridge_emoji_status(
            getattr(full_entity, "emoji_status", None)
            or getattr(entity, "emoji_status", None)
        )
        if emoji_status:
            status_lines.append(f"• Emoji status: {emoji_status}")
        flags = []
        for key in (
            "contact",
            "mutual_contact",
            "bot",
            "verified",
            "premium",
            "scam",
            "fake",
        ):
            if getattr(full_entity, key, False) or getattr(entity, key, False):
                flags.append(key)
        if flags:
            status_lines.append(
                f"• Flags: <code>{utils.escape_html(', '.join(flags))}</code>"
            )
        capabilities = []
        for source_key, label in (
            ("phone_calls_available", "calls"),
            ("video_calls_available", "video_calls"),
            ("can_pin_message", "pin"),
            ("has_scheduled", "scheduled"),
            ("bot_can_manage_emoji_status", "bot_manage_emoji_status"),
            ("stories_pinned_available", "pinned_stories"),
        ):
            if getattr(full_info, source_key, False):
                capabilities.append(label)
        if capabilities:
            status_lines.append(
                f"• Capabilities: <code>{utils.escape_html(', '.join(capabilities))}</code>"
            )
        privacy_flags = []
        for source_key, label in (
            ("blocked", "blocked"),
            ("phone_calls_private", "calls_private"),
            ("voice_messages_forbidden", "voice_forbidden"),
            ("translations_disabled", "translations_disabled"),
            ("blocked_my_stories_from", "blocked_my_stories"),
            ("wallpaper_overridden", "wallpaper_overridden"),
            ("contact_require_premium", "require_premium"),
            ("read_dates_private", "read_dates_private"),
        ):
            if getattr(full_info, source_key, False):
                privacy_flags.append(label)
        if privacy_flags:
            status_lines.append(
                f"• Privacy: <code>{utils.escape_html(', '.join(privacy_flags))}</code>"
            )
        birthday_text = self._format_codex_bridge_birthday(
            getattr(full_info, "birthday", None)
        )
        if allow_sensitive_self and birthday_text:
            status_lines.append(
                f"• Birthday: <code>{utils.escape_html(birthday_text)}</code>"
            )
        main_tab = self._format_codex_bridge_profile_tab(
            getattr(full_info, "main_tab", None)
        )
        if main_tab:
            status_lines.append(
                f"• Main tab: <code>{utils.escape_html(main_tab)}</code>"
            )

        business_lines = []
        personal_channel_id = getattr(full_info, "personal_channel_id", None)
        personal_channel_message = getattr(
            full_info, "personal_channel_message", None
        )
        personal_channel_lines = []
        if allow_sensitive_self:
            personal_channel_lines = await self._build_codex_personal_channel_lines(
                personal_channel_id,
                personal_channel_message,
                full_user=full_user,
            )
            for label, attr_name, field_names in (
                ("Business intro", "business_intro", ("title", "description")),
                (
                    "Business location",
                    "business_location",
                    ("address", "geo_point"),
                ),
                (
                    "Business work hours",
                    "business_work_hours",
                    ("timezone_id", "weekly_open"),
                ),
                (
                    "Business greeting",
                    "business_greeting_message",
                    ("shortcut_id", "recipients", "no_activity_days"),
                ),
                (
                    "Business away",
                    "business_away_message",
                    ("shortcut_id", "recipients", "schedule", "offline_only"),
                ),
                (
                    "Bot verification",
                    "bot_verification",
                    (
                        "icon",
                        "description",
                        "custom_description",
                        "can_modify_custom_description",
                    ),
                ),
                (
                    "Stars rating",
                    "stars_rating",
                    ("level", "rating", "stars", "count"),
                ),
                (
                    "Disallowed gifts",
                    "disallowed_gifts",
                    (
                        "disallow_unlimited_stargifts",
                        "disallow_limited_stargifts",
                        "disallow_unique_stargifts",
                        "disallow_premium_gifts",
                    ),
                ),
            ):
                source_value = getattr(full_info, attr_name, None)
                if source_value is None:
                    source_value = getattr(full_entity, attr_name, None)
                if source_value is None:
                    source_value = getattr(entity, attr_name, None)
                rendered = self._format_codex_bridge_object_fields(
                    source_value, field_names
                )
                if not rendered:
                    rendered = self._format_codex_bridge_generic_value(
                        source_value, item_limit=8, char_limit=240
                    )
                if rendered:
                    business_lines.append(f"• {label}: {rendered}")

        about_lines = []
        about = getattr(full_info, "about", None)
        if about:
            about_lines.append(
                f"• Bio: <i>{utils.escape_html(str(about)[:700])}</i>"
            )

        music_lines = await self._build_codex_profile_music_lines(
            full_entity, full_user
        )

        counts_lines = []
        stargifts_count = getattr(full_info, "stargifts_count", None)
        if isinstance(stargifts_count, int):
            counts_lines.append(f"• Star Gifts: <code>{stargifts_count}</code>")
        send_paid_messages_stars = getattr(
            full_info, "send_paid_messages_stars", None
        )
        if send_paid_messages_stars is not None:
            counts_lines.append(
                f"• Paid msg price: <code>{utils.escape_html(str(send_paid_messages_stars))}</code>"
            )
        common_chats = getattr(full_info, "common_chats_count", None)
        if isinstance(common_chats, int):
            counts_lines.append(f"• Common chats: <code>{common_chats}</code>")

        if not allow_sensitive_self:
            status_lines.append(
                "• Sensitive fields hidden. Request full/private info for your full profile."
            )
        self._append_codex_bridge_section(
            summary_lines, "Base", base_lines + profile_lines
        )
        self._append_codex_bridge_section(summary_lines, "Status", status_lines)
        self._append_codex_bridge_section(summary_lines, "Business", business_lines)
        self._append_codex_bridge_section(summary_lines, "Bio", about_lines)
        self._append_codex_bridge_section(summary_lines, "Music", music_lines)
        self._append_codex_bridge_section(
            summary_lines, "Personal channel", personal_channel_lines
        )
        self._append_codex_bridge_section(summary_lines, "Counts", counts_lines)
        return "\n".join(summary_lines)
