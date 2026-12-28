"""Мост: анализ переписки и людей."""

import re
import contextlib
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.tl.types import DocumentAttributeAudio, DocumentAttributeSticker
from herokutl.utils import get_display_name, get_peer_id


class BridgeAnalysisMixin:
    def _format_codex_user_analysis_date(self, date_value) -> str:
        if hasattr(date_value, "strftime"):
            with contextlib.suppress(Exception):
                return self._format_datetime_user_tz(date_value)
        return "unknown date"

    @staticmethod
    def _extract_codex_user_analysis_words(text: str) -> list[str]:
        stop_words = {
            "это",
            "как",
            "что",
            "или",
            "для",
            "тут",
            "там",
            "вот",
            "его",
            "она",
            "они",
            "меня",
            "мне",
            "тебя",
            "тебе",
            "если",
            "уже",
            "еще",
            "ещё",
            "надо",
            "нужно",
            "the",
            "and",
            "you",
            "that",
            "this",
            "with",
            "for",
            "are",
            "not",
            "but",
        }
        words = []
        for word in re.findall(r"[A-Za-zА-Яа-яЁё0-9_]{2,}", str(text or "").lower()):
            if word in stop_words or word.isdigit():
                continue
            words.append(word[:40])
        return words

    @staticmethod
    def _extract_codex_user_analysis_emojis(text: str) -> list[str]:
        return re.findall(
            r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF]", str(text or "")
        )

    @staticmethod
    def _increment_codex_user_analysis_counter(
        bucket: dict, key: str, amount: int = 1
    ) -> None:
        normalized = str(key or "").strip()
        if not normalized:
            return
        bucket[normalized] = int(bucket.get(normalized) or 0) + int(amount or 1)

    @staticmethod
    def _format_codex_user_analysis_top_items(bucket: dict, *, limit: int = 12) -> str:
        items = [
            (str(key), int(value))
            for key, value in (bucket or {}).items()
            if str(key).strip() and int(value or 0) > 0
        ]
        if not items:
            return "none"
        items.sort(key=lambda item: (-item[1], item[0].lower()))
        return ", ".join(
            f"{key}:{value}" for key, value in items[: max(1, int(limit or 12))]
        )

    async def _collect_codex_user_analysis_chat_role(
        self, source_peer, user_entity
    ) -> list[str]:
        lines = []
        with contextlib.suppress(Exception):
            permissions = await self.client.get_permissions(source_peer, user_entity)
            role = "member"
            if getattr(permissions, "is_creator", False):
                role = "creator"
            elif getattr(permissions, "is_admin", False):
                role = "admin"
            lines.append(
                f"• Role in source chat: <code>{utils.escape_html(role)}</code>"
            )
            rank = str(getattr(permissions, "rank", None) or "").strip()
            if rank:
                lines.append(
                    f"• Admin rank/title: <code>{utils.escape_html(rank)}</code>"
                )
            useful_flags = []
            for attr_name, label in (
                ("post_messages", "post_messages"),
                ("edit_messages", "edit_messages"),
                ("delete_messages", "delete_messages"),
                ("ban_users", "ban_users"),
                ("invite_users", "invite_users"),
                ("pin_messages", "pin_messages"),
                ("add_admins", "add_admins"),
                ("anonymous", "anonymous"),
            ):
                if getattr(permissions, attr_name, False):
                    useful_flags.append(label)
            if useful_flags:
                lines.append(
                    f"• Role capabilities: <code>{utils.escape_html(', '.join(useful_flags))}</code>"
                )
        return lines

    async def _collect_codex_user_analysis_channel_posts(
        self, channel_entity, *, limit: int = 8
    ) -> list[str]:
        lines = []
        if not isinstance(channel_entity, (tg_types.Channel, tg_types.Chat)):
            return lines
        shown = 0
        with contextlib.suppress(Exception):
            async for message in self.client.iter_messages(
                channel_entity, limit=max(1, min(int(limit or 8), 12))
            ):
                if getattr(message, "action", None) is not None:
                    continue
                raw_text = str(
                    getattr(message, "raw_text", None)
                    or getattr(message, "message", None)
                    or ""
                ).strip()
                media_kind, media_detail = self._describe_codex_user_analysis_media(
                    message
                )
                message_id = int(getattr(message, "id", 0) or 0)
                date_text = self._format_codex_user_analysis_date(
                    getattr(message, "date", None)
                )
                prefix = (
                    f"• {utils.escape_html(date_text)} · post <code>{message_id}</code> · "
                    f"<code>{utils.escape_html(media_kind)}</code>"
                )
                if media_detail and media_detail != media_kind:
                    prefix += f" · <code>{utils.escape_html(media_detail[:120])}</code>"
                if raw_text:
                    snippet = self._format_codex_bridge_message_snippet(
                        raw_text, limit=260
                    )
                    lines.append(f"{prefix}\n  <blockquote>{snippet}</blockquote>")
                else:
                    lines.append(prefix)
                shown += 1
                if shown >= limit:
                    break
        return lines

    def _describe_codex_user_analysis_media(self, message) -> tuple[str, str]:
        message = (self._rich_media_views(message) or [message])[0]
        if getattr(message, "sticker", None):
            attrs = getattr(message.sticker, "attributes", None) or []
            sticker_attr = next(
                (attr for attr in attrs if isinstance(attr, DocumentAttributeSticker)),
                None,
            )
            alt = str(getattr(sticker_attr, "alt", None) or "").strip()
            detail = f"emoji={alt}" if alt else "sticker"
            return "sticker", detail
        if getattr(message, "photo", None) or getattr(
            getattr(message, "media", None), "photo", None
        ):
            return "photo", "telegram photo"

        document = getattr(message, "document", None)
        if document is None and getattr(message, "media", None) is not None:
            document = getattr(message.media, "document", None)
        if document is not None:
            filename, mime_type = self._get_document_media_meta(message)
            attrs = getattr(document, "attributes", None) or []
            sticker_attr = next(
                (attr for attr in attrs if isinstance(attr, DocumentAttributeSticker)),
                None,
            )
            if sticker_attr is not None:
                alt = str(getattr(sticker_attr, "alt", None) or "").strip()
                detail = f"emoji={alt}" if alt else filename or mime_type or "sticker"
                return "sticker", detail
            if self._is_animation_document(document, filename, mime_type):
                return "gif", filename or mime_type or "animation"
            audio_attr = next(
                (attr for attr in attrs if isinstance(attr, DocumentAttributeAudio)),
                None,
            )
            if audio_attr is not None:
                duration = self._format_codex_audio_duration(
                    getattr(audio_attr, "duration", None)
                )
                if getattr(audio_attr, "voice", False):
                    return "voice", " · ".join(
                        item for item in ("voice note", duration) if item
                    )
                title = str(getattr(audio_attr, "title", None) or "").strip()
                performer = str(getattr(audio_attr, "performer", None) or "").strip()
                label = (
                    " - ".join(item for item in (performer, title) if item)
                    or filename
                    or "audio"
                )
                return "audio", " · ".join(item for item in (label, duration) if item)
            video_attr = next(
                (
                    attr
                    for attr in attrs
                    if attr.__class__.__name__ == "DocumentAttributeVideo"
                ),
                None,
            )
            if video_attr is not None:
                duration = self._format_codex_audio_duration(
                    getattr(video_attr, "duration", None)
                )
                if getattr(video_attr, "round_message", False):
                    return "video_note", " · ".join(
                        item for item in ("round video", duration) if item
                    )
                return "video", " · ".join(
                    item
                    for item in (filename or mime_type or "video", duration)
                    if item
                )
            if self._is_static_image_document(filename, mime_type):
                return "image_file", filename or mime_type or "image"
            return "document", filename or mime_type or "document"

        if getattr(message, "web_preview", None) or getattr(
            getattr(message, "media", None), "webpage", None
        ):
            return "webpage", "link preview"
        return "text", ""

    async def _collect_codex_user_analysis_common_chats(
        self, user_entity, *, limit: int = 40
    ) -> dict:
        result = {"count": 0, "lines": []}
        request_cls = getattr(tl_functions.messages, "GetCommonChatsRequest", None)
        if request_cls is None:
            result["lines"].append(
                "• common_chats_error: GetCommonChatsRequest unavailable"
            )
            return result
        try:
            response = await self._call_codex_tl_request(
                request_cls,
                user_id=user_entity,
                max_id=0,
                limit=max(1, min(int(limit or 40), 100)),
            )
        except Exception as exc:
            result["lines"].append(
                f"• common_chats_error: {utils.escape_html(self._format_codex_bridge_send_error_reason(exc))}"
            )
            return result
        chats = list(getattr(response, "chats", None) or [])
        result["count"] = len(chats)
        for chat in chats[:20]:
            title = utils.escape_html(
                get_display_name(chat) or getattr(chat, "title", None) or "?"
            )
            username = str(getattr(chat, "username", None) or "").strip()
            peer_id = int(get_peer_id(chat)) if chat else 0
            suffix = f" · @{utils.escape_html(username)}" if username else ""
            result["lines"].append(f"• {title} · <code>{peer_id}</code>{suffix}")
        if len(chats) > 20:
            result["lines"].append(f"• +common_chats: <code>{len(chats) - 20}</code>")
        return result

    async def _collect_codex_user_analysis_recent_messages(
        self,
        source_peer,
        user_entity,
        *,
        limit: int = 60,
        scan_limit: int = 1200,
    ) -> dict:
        target_user_id = int(getattr(user_entity, "id", 0) or 0)
        max_matches = max(1, min(int(limit or 60), 120))
        max_scan = max(
            max_matches, min(max(int(scan_limit or 1200), max_matches), 5000)
        )
        stats = {
            "scanned": 0,
            "matched": 0,
            "text_messages": 0,
            "chars": 0,
            "words": 0,
            "links": 0,
            "replies": 0,
            "forwards": 0,
            "questions": 0,
            "exclamations": 0,
            "short_messages": 0,
            "caps_words": 0,
            "cyrillic_chars": 0,
            "latin_chars": 0,
            "newest_date": None,
            "oldest_date": None,
            "media": {},
            "media_details": {},
            "word_counts": {},
            "emoji_counts": {},
            "hour_counts": {},
            "weekday_counts": {},
            "samples": [],
        }
        if not target_user_id:
            return stats

        async for message in self.client.iter_messages(source_peer, limit=max_scan):
            stats["scanned"] += 1
            if getattr(message, "action", None) is not None:
                continue
            sender_id = self._get_codex_bridge_message_sender_id(message)
            if sender_id is None or abs(int(sender_id)) != abs(target_user_id):
                continue

            stats["matched"] += 1
            raw_text = (
                getattr(message, "raw_text", None)
                or getattr(message, "message", None)
                or ""
            )
            raw_text = str(raw_text or "").strip()
            media_kind, media_detail = self._describe_codex_user_analysis_media(message)
            stats["media"][media_kind] = int(stats["media"].get(media_kind) or 0) + 1
            if media_detail and media_detail != media_kind:
                self._increment_codex_user_analysis_counter(
                    stats["media_details"], f"{media_kind}:{media_detail[:80]}"
                )
            date_value = getattr(message, "date", None)
            if hasattr(date_value, "strftime"):
                if stats["newest_date"] is None or date_value > stats["newest_date"]:
                    stats["newest_date"] = date_value
                if stats["oldest_date"] is None or date_value < stats["oldest_date"]:
                    stats["oldest_date"] = date_value
                with contextlib.suppress(Exception):
                    self._increment_codex_user_analysis_counter(
                        stats["hour_counts"], self._format_datetime_user_tz(date_value, "%H")
                    )
                    self._increment_codex_user_analysis_counter(
                        stats["weekday_counts"], self._format_datetime_user_tz(date_value, "%a")
                    )
            if raw_text:
                stats["text_messages"] += 1
                stats["chars"] += len(raw_text)
                words = self._extract_codex_user_analysis_words(raw_text)
                stats["words"] += len(words)
                for word in words:
                    self._increment_codex_user_analysis_counter(
                        stats["word_counts"], word
                    )
                for emoji in self._extract_codex_user_analysis_emojis(raw_text):
                    self._increment_codex_user_analysis_counter(
                        stats["emoji_counts"], emoji
                    )
                stats["links"] += len(
                    re.findall(
                        r"(?:https?://|t\.me/|telegram\.me/)",
                        raw_text,
                        flags=re.IGNORECASE,
                    )
                )
                stats["questions"] += raw_text.count("?") + raw_text.count("؟")
                stats["exclamations"] += raw_text.count("!") + raw_text.count("！")
                if len(raw_text) <= 18:
                    stats["short_messages"] += 1
                stats["caps_words"] += len(re.findall(r"\b[A-ZА-ЯЁ]{3,}\b", raw_text))
                stats["cyrillic_chars"] += len(re.findall(r"[А-Яа-яЁё]", raw_text))
                stats["latin_chars"] += len(re.findall(r"[A-Za-z]", raw_text))
            if getattr(message, "reply_to_msg_id", None):
                stats["replies"] += 1
            if getattr(message, "fwd_from", None):
                stats["forwards"] += 1

            if len(stats["samples"]) < 30:
                message_id = int(getattr(message, "id", 0) or 0)
                date_text = self._format_codex_user_analysis_date(
                    getattr(message, "date", None)
                )
                flags = []
                if getattr(message, "reply_to_msg_id", None):
                    flags.append("reply")
                if getattr(message, "fwd_from", None):
                    flags.append("forward")
                reaction_total = 0
                with contextlib.suppress(Exception):
                    reaction_total = sum(
                        int(getattr(item, "count", 0) or 0)
                        for item in (
                            getattr(
                                getattr(message, "reactions", None), "results", None
                            )
                            or []
                        )
                    )
                if reaction_total:
                    flags.append(f"reactions={reaction_total}")
                detail = (
                    media_detail if media_detail and media_detail != media_kind else ""
                )
                prefix = (
                    f"• {utils.escape_html(date_text)} · msg <code>{message_id}</code> · "
                    f"<code>{utils.escape_html(media_kind)}</code>"
                )
                if detail:
                    prefix += f" · <code>{utils.escape_html(detail[:120])}</code>"
                if flags:
                    prefix += f" · <code>{utils.escape_html(', '.join(flags))}</code>"
                if raw_text:
                    snippet = self._format_codex_bridge_message_snippet(
                        raw_text, limit=260
                    )
                    stats["samples"].append(
                        f"{prefix}\n  <blockquote>{snippet}</blockquote>"
                    )
                else:
                    stats["samples"].append(prefix)
            if stats["matched"] >= max_matches:
                break
        return stats

    async def _build_codex_user_analysis_observation(
        self,
        current_chat_id: int,
        user_entity,
        source_peer,
        action: dict,
    ) -> str:
        user_entity = await self._coerce_codex_bridge_peer_entity(user_entity)
        source_peer = await self._coerce_codex_bridge_peer_entity(source_peer)
        profile_summary = await self._build_codex_peer_info_summary(
            user_entity,
            reveal_sensitive=action.get("reveal_sensitive"),
        )

        lines = [
            "<b>User analysis observation:</b>",
            "• Purpose: raw facts for AI-generated profile/message/style analysis. Do not show this schema as the final answer.",
            f"• Target user: {self._format_codex_bridge_generic_value(user_entity)}",
            f"• Source chat scanned: {self._format_codex_bridge_generic_value(source_peer)}",
            "",
            profile_summary,
        ]

        role_lines = await self._collect_codex_user_analysis_chat_role(
            source_peer, user_entity
        )
        if role_lines:
            self._append_codex_bridge_section(lines, "Role in scanned chat", role_lines)

        full_user = await self._get_codex_bridge_full_user(user_entity)
        full_info = getattr(full_user, "full_user", None)
        personal_channel_id = getattr(full_info, "personal_channel_id", None)
        personal_channel_message = getattr(full_info, "personal_channel_message", None)
        personal_channel_lines = []
        personal_channel_entity = None
        if personal_channel_id is not None:
            personal_channel_entity = await self._resolve_codex_personal_channel_entity(
                personal_channel_id, full_user=full_user
            )
            personal_channel_lines = await self._build_codex_personal_channel_lines(
                personal_channel_id,
                personal_channel_message,
                full_user=full_user,
            )
        if personal_channel_lines:
            self._append_codex_bridge_section(
                lines, "Visible personal channel", personal_channel_lines
            )
        if personal_channel_entity is not None:
            channel_post_lines = await self._collect_codex_user_analysis_channel_posts(
                personal_channel_entity,
                limit=8,
            )
            if channel_post_lines:
                self._append_codex_bridge_section(
                    lines, "Visible personal-channel recent posts", channel_post_lines
                )

        photo_lines = []
        with contextlib.suppress(Exception):
            profile_photos = await self.client.get_profile_photos(user_entity, limit=8)
            photo_total = getattr(profile_photos, "total", None)
            if isinstance(photo_total, int) and photo_total > 0:
                photo_lines.append(
                    f"• Profile photos total: <code>{photo_total}</code>"
                )
            else:
                photo_lines.append(
                    f"• Profile photos sampled: <code>{len(profile_photos)}</code>"
                )
        if photo_lines:
            self._append_codex_bridge_section(lines, "Profile media", photo_lines)

        common_chats = await self._collect_codex_user_analysis_common_chats(
            user_entity, limit=40
        )
        common_lines = [
            f"• Common chats returned: <code>{int(common_chats.get('count') or 0)}</code>"
        ]
        common_lines.extend(common_chats.get("lines") or [])
        self._append_codex_bridge_section(lines, "Common chats", common_lines)

        message_limit = action.get("limit") or action.get("message_scan_limit") or 60
        scan_limit = action.get("message_scan_limit") or 1200
        recent = await self._collect_codex_user_analysis_recent_messages(
            source_peer,
            user_entity,
            limit=message_limit,
            scan_limit=scan_limit,
        )
        avg_len = 0.0
        if int(recent.get("text_messages") or 0):
            avg_len = float(recent.get("chars") or 0) / float(
                recent.get("text_messages") or 1
            )
        avg_words = 0.0
        if int(recent.get("text_messages") or 0):
            avg_words = float(recent.get("words") or 0) / float(
                recent.get("text_messages") or 1
            )
        media_counts = recent.get("media") or {}
        media_text = (
            ", ".join(
                f"{key}={value}"
                for key, value in sorted(
                    media_counts.items(), key=lambda item: (-int(item[1]), item[0])
                )
            )
            or "none"
        )
        oldest_date = self._format_codex_user_analysis_date(recent.get("oldest_date"))
        newest_date = self._format_codex_user_analysis_date(recent.get("newest_date"))
        language_mix = []
        cyrillic_chars = int(recent.get("cyrillic_chars") or 0)
        latin_chars = int(recent.get("latin_chars") or 0)
        if cyrillic_chars:
            language_mix.append(f"cyrillic={cyrillic_chars}")
        if latin_chars:
            language_mix.append(f"latin={latin_chars}")
        stats_lines = [
            f"• Scanned messages in source chat: <code>{int(recent.get('scanned') or 0)}</code>",
            f"• Messages by target user: <code>{int(recent.get('matched') or 0)}</code>",
            f"• Text messages: <code>{int(recent.get('text_messages') or 0)}</code>",
            f"• Date range in sample: <code>{utils.escape_html(oldest_date)}</code> → <code>{utils.escape_html(newest_date)}</code>",
            f"• Average text length: <code>{avg_len:.1f}</code>",
            f"• Average word count: <code>{avg_words:.1f}</code>",
            f"• Links in sampled text: <code>{int(recent.get('links') or 0)}</code>",
            f"• Replies: <code>{int(recent.get('replies') or 0)}</code>",
            f"• Forwards: <code>{int(recent.get('forwards') or 0)}</code>",
            f"• Media mix: <code>{utils.escape_html(media_text)}</code>",
        ]
        self._append_codex_bridge_section(lines, "Message/media stats", stats_lines)
        style_lines = [
            f"• Short messages (≤18 chars): <code>{int(recent.get('short_messages') or 0)}</code>",
            f"• Question marks: <code>{int(recent.get('questions') or 0)}</code>",
            f"• Exclamation marks: <code>{int(recent.get('exclamations') or 0)}</code>",
            f"• CAPS words: <code>{int(recent.get('caps_words') or 0)}</code>",
            f"• Script mix: <code>{utils.escape_html(', '.join(language_mix) if language_mix else 'none')}</code>",
            f"• Top words: <code>{utils.escape_html(self._format_codex_user_analysis_top_items(recent.get('word_counts') or {}, limit=14))}</code>",
            f"• Top emojis: <code>{utils.escape_html(self._format_codex_user_analysis_top_items(recent.get('emoji_counts') or {}, limit=12))}</code>",
            f"• Top media details: <code>{utils.escape_html(self._format_codex_user_analysis_top_items(recent.get('media_details') or {}, limit=10))}</code>",
            f"• Active hours: <code>{utils.escape_html(self._format_codex_user_analysis_top_items(recent.get('hour_counts') or {}, limit=8))}</code>",
            f"• Active weekdays: <code>{utils.escape_html(self._format_codex_user_analysis_top_items(recent.get('weekday_counts') or {}, limit=7))}</code>",
        ]
        self._append_codex_bridge_section(lines, "Style signals", style_lines)
        samples = recent.get("samples") or []
        if samples:
            self._append_codex_bridge_section(
                lines, "Recent message samples by target user", samples
            )
        else:
            self._append_codex_bridge_section(
                lines,
                "Recent message samples by target user",
                ["• No target-user messages found in the scanned source chat."],
            )

        lines.extend(
            [
                "",
                "<b>Final-answer instructions for AI:</b>",
                "• Write a natural analytical portrait in the user's language.",
                "• Use only observed facts above; clearly separate facts from cautious inferences.",
                "• Analyze profile/bio/status, visible channel info, common-chat context, message style, vocabulary, activity pattern, media/sticker/GIF/photo/voice usage if present.",
                "• Do not output a hardcoded field dump and do not mention bridge action names or JSON.",
                "• Do not claim access to hidden/private data. If some media content is only visible as metadata, say that briefly instead of inventing visual/audio details.",
            ]
        )
        return "\n".join(lines)

    async def _collect_codex_chat_analysis_recent_messages(
        self,
        source_peer,
        *,
        limit: int = 80,
        scan_limit: int = 1600,
    ) -> dict:
        max_samples = max(1, min(int(limit or 80), 120))
        max_scan = max(
            max_samples, min(max(int(scan_limit or 1600), max_samples), 6000)
        )
        stats = {
            "scanned": 0,
            "counted": 0,
            "unique_senders": 0,
            "text_messages": 0,
            "chars": 0,
            "words": 0,
            "links": 0,
            "replies": 0,
            "forwards": 0,
            "questions": 0,
            "exclamations": 0,
            "short_messages": 0,
            "caps_words": 0,
            "cyrillic_chars": 0,
            "latin_chars": 0,
            "newest_date": None,
            "oldest_date": None,
            "media": {},
            "media_details": {},
            "word_counts": {},
            "emoji_counts": {},
            "hour_counts": {},
            "weekday_counts": {},
            "sender_counts": {},
            "sender_entities": {},
            "samples": [],
        }

        async for message in self.client.iter_messages(source_peer, limit=max_scan):
            stats["scanned"] += 1
            if getattr(message, "action", None) is not None:
                continue
            sender_id = self._get_codex_bridge_message_sender_id(message)
            sender_key = str(sender_id or 0)
            stats["counted"] += 1
            self._increment_codex_user_analysis_counter(
                stats["sender_counts"], sender_key
            )
            sender = getattr(message, "sender", None)
            if sender is None:
                with contextlib.suppress(Exception):
                    sender = await message.get_sender()
            if sender is not None and sender_key not in stats["sender_entities"]:
                stats["sender_entities"][sender_key] = sender

            raw_text = str(
                getattr(message, "raw_text", None)
                or getattr(message, "message", None)
                or ""
            ).strip()
            media_kind, media_detail = self._describe_codex_user_analysis_media(message)
            stats["media"][media_kind] = int(stats["media"].get(media_kind) or 0) + 1
            if media_detail and media_detail != media_kind:
                self._increment_codex_user_analysis_counter(
                    stats["media_details"], f"{media_kind}:{media_detail[:80]}"
                )
            date_value = getattr(message, "date", None)
            if hasattr(date_value, "strftime"):
                if stats["newest_date"] is None or date_value > stats["newest_date"]:
                    stats["newest_date"] = date_value
                if stats["oldest_date"] is None or date_value < stats["oldest_date"]:
                    stats["oldest_date"] = date_value
                with contextlib.suppress(Exception):
                    self._increment_codex_user_analysis_counter(
                        stats["hour_counts"], self._format_datetime_user_tz(date_value, "%H")
                    )
                    self._increment_codex_user_analysis_counter(
                        stats["weekday_counts"], self._format_datetime_user_tz(date_value, "%a")
                    )
            if raw_text:
                stats["text_messages"] += 1
                stats["chars"] += len(raw_text)
                words = self._extract_codex_user_analysis_words(raw_text)
                stats["words"] += len(words)
                for word in words:
                    self._increment_codex_user_analysis_counter(
                        stats["word_counts"], word
                    )
                for emoji in self._extract_codex_user_analysis_emojis(raw_text):
                    self._increment_codex_user_analysis_counter(
                        stats["emoji_counts"], emoji
                    )
                stats["links"] += len(
                    re.findall(
                        r"(?:https?://|t\.me/|telegram\.me/)",
                        raw_text,
                        flags=re.IGNORECASE,
                    )
                )
                stats["questions"] += raw_text.count("?") + raw_text.count("؟")
                stats["exclamations"] += raw_text.count("!") + raw_text.count("！")
                if len(raw_text) <= 18:
                    stats["short_messages"] += 1
                stats["caps_words"] += len(re.findall(r"\b[A-ZА-ЯЁ]{3,}\b", raw_text))
                stats["cyrillic_chars"] += len(re.findall(r"[А-Яа-яЁё]", raw_text))
                stats["latin_chars"] += len(re.findall(r"[A-Za-z]", raw_text))
            if getattr(message, "reply_to_msg_id", None):
                stats["replies"] += 1
            if getattr(message, "fwd_from", None):
                stats["forwards"] += 1

            if len(stats["samples"]) < 30:
                sender_title = (
                    utils.escape_html(get_display_name(sender) or "unknown")
                    if sender
                    else "unknown"
                )
                message_id = int(getattr(message, "id", 0) or 0)
                date_text = self._format_codex_user_analysis_date(
                    getattr(message, "date", None)
                )
                flags = []
                if getattr(message, "reply_to_msg_id", None):
                    flags.append("reply")
                if getattr(message, "fwd_from", None):
                    flags.append("forward")
                reaction_total = 0
                with contextlib.suppress(Exception):
                    reaction_total = sum(
                        int(getattr(item, "count", 0) or 0)
                        for item in (
                            getattr(
                                getattr(message, "reactions", None), "results", None
                            )
                            or []
                        )
                    )
                if reaction_total:
                    flags.append(f"reactions={reaction_total}")
                prefix = (
                    f"• {utils.escape_html(date_text)} · <b>{sender_title}</b> · msg <code>{message_id}</code> · "
                    f"<code>{utils.escape_html(media_kind)}</code>"
                )
                if media_detail and media_detail != media_kind:
                    prefix += f" · <code>{utils.escape_html(media_detail[:120])}</code>"
                if flags:
                    prefix += f" · <code>{utils.escape_html(', '.join(flags))}</code>"
                if raw_text:
                    snippet = self._format_codex_bridge_message_snippet(
                        raw_text, limit=260
                    )
                    stats["samples"].append(
                        f"{prefix}\n  <blockquote>{snippet}</blockquote>"
                    )
                else:
                    stats["samples"].append(prefix)
            if stats["counted"] >= max_samples:
                break

        stats["unique_senders"] = len(
            [key for key in stats["sender_counts"] if key and key != "0"]
        )
        return stats

    def _format_codex_chat_analysis_top_senders(
        self, stats: dict, *, limit: int = 12
    ) -> list[str]:
        sender_counts = stats.get("sender_counts") or {}
        sender_entities = stats.get("sender_entities") or {}
        ranked = [
            (str(sender_id), int(count))
            for sender_id, count in sender_counts.items()
            if int(count or 0) > 0
        ]
        ranked.sort(key=lambda item: (-item[1], item[0]))
        lines = []
        total = max(1, int(stats.get("counted") or 0))
        for sender_id, count in ranked[: max(1, int(limit or 12))]:
            entity = sender_entities.get(sender_id)
            title = (
                utils.escape_html(get_display_name(entity) or "unknown")
                if entity
                else "unknown"
            )
            username = (
                utils.escape_html(self._format_codex_bridge_username(entity))
                if entity
                else "-"
            )
            share = (count / total) * 100.0
            lines.append(
                f"• <b>{title}</b> · {username} · <code>{utils.escape_html(sender_id)}</code> · "
                f"<code>{count}</code> msg · <code>{share:.1f}%</code>"
            )
        return lines

    async def _build_codex_chat_owner_summary(self, target_peer) -> str:
        admins = []
        seen = set()

        async def _collect(filter_value=None, limit: int = 80):
            async for participant in self.client.iter_participants(
                target_peer, filter=filter_value, limit=limit
            ):
                peer_id = int(get_peer_id(participant))
                if peer_id in seen:
                    continue
                seen.add(peer_id)
                participant_meta = getattr(participant, "participant", None)
                is_creator = isinstance(
                    participant_meta, tg_types.ChannelParticipantCreator
                ) or bool(getattr(participant_meta, "creator", False))
                is_admin = (
                    is_creator
                    or isinstance(participant_meta, tg_types.ChannelParticipantAdmin)
                    or bool(getattr(participant_meta, "admin_rights", None))
                )
                rank = str(getattr(participant_meta, "rank", None) or "").strip()
                if is_creator or is_admin:
                    admins.append((participant, rank, is_creator))

        with contextlib.suppress(Exception):
            await _collect(
                getattr(tg_types, "ChannelParticipantsAdmins", None)(), limit=80
            )
        if not admins:
            with contextlib.suppress(Exception):
                await _collect(None, limit=160)
        if not admins:
            return ""

        owner = next((item for item in admins if item[2]), None)
        lines = []
        if owner:
            entity, rank, _is_creator = owner
            rank_suffix = f" · <code>{utils.escape_html(rank)}</code>" if rank else ""
            lines.append(
                f"• Owner: <b>{utils.escape_html(get_display_name(entity) or 'Unknown')}</b> · "
                f"{utils.escape_html(self._format_codex_bridge_username(entity))} · <code>{int(get_peer_id(entity))}</code>{rank_suffix}"
            )
        non_owner_admins = [item for item in admins if not item[2]]
        if non_owner_admins:
            lines.append(f"• Admins detected: <code>{len(non_owner_admins)}</code>")
            for entity, rank, _is_creator in non_owner_admins[:12]:
                rank_suffix = (
                    f" · <code>{utils.escape_html(rank)}</code>" if rank else ""
                )
                lines.append(
                    f"• Admin: <b>{utils.escape_html(get_display_name(entity) or 'Unknown')}</b> · "
                    f"{utils.escape_html(self._format_codex_bridge_username(entity))} · <code>{int(get_peer_id(entity))}</code>{rank_suffix}"
                )
        return "\n".join(lines)

    async def _build_codex_chat_analysis_observation(
        self,
        current_chat_id: int,
        source_peer,
        action: dict,
    ) -> str:
        source_peer = await self._coerce_codex_bridge_peer_entity(source_peer)
        is_current_chat = (
            int(get_peer_id(source_peer)) == int(current_chat_id)
            if source_peer is not None
            else False
        )
        profile_summary = await self._build_codex_peer_info_summary(
            source_peer,
            is_current_chat=bool(is_current_chat),
            reveal_sensitive=action.get("reveal_sensitive"),
        )
        lines = [
            "<b>Chat analysis observation:</b>",
            "• Purpose: raw facts for AI-generated chat analysis. Do not show this schema as the final answer.",
            f"• Source chat scanned: {self._format_codex_bridge_generic_value(source_peer)}",
            "",
            profile_summary,
        ]

        with contextlib.suppress(Exception):
            owner_summary = await self._build_codex_chat_owner_summary(source_peer)
            if owner_summary:
                self._append_codex_bridge_section(
                    lines, "Owner/admin hints", [owner_summary]
                )

        with contextlib.suppress(Exception):
            admins_summary = await self._build_codex_participants_summary(
                source_peer, limit=20, admins_only=True
            )
            if admins_summary:
                self._append_codex_bridge_section(
                    lines, "Admin sample", [admins_summary]
                )

        message_limit = action.get("limit") or action.get("message_scan_limit") or 80
        scan_limit = action.get("message_scan_limit") or 1600
        recent = await self._collect_codex_chat_analysis_recent_messages(
            source_peer,
            limit=message_limit,
            scan_limit=scan_limit,
        )
        avg_len = 0.0
        if int(recent.get("text_messages") or 0):
            avg_len = float(recent.get("chars") or 0) / float(
                recent.get("text_messages") or 1
            )
        avg_words = 0.0
        if int(recent.get("text_messages") or 0):
            avg_words = float(recent.get("words") or 0) / float(
                recent.get("text_messages") or 1
            )
        media_counts = recent.get("media") or {}
        media_text = (
            ", ".join(
                f"{key}={value}"
                for key, value in sorted(
                    media_counts.items(), key=lambda item: (-int(item[1]), item[0])
                )
            )
            or "none"
        )
        oldest_date = self._format_codex_user_analysis_date(recent.get("oldest_date"))
        newest_date = self._format_codex_user_analysis_date(recent.get("newest_date"))
        language_mix = []
        cyrillic_chars = int(recent.get("cyrillic_chars") or 0)
        latin_chars = int(recent.get("latin_chars") or 0)
        if cyrillic_chars:
            language_mix.append(f"cyrillic={cyrillic_chars}")
        if latin_chars:
            language_mix.append(f"latin={latin_chars}")
        stats_lines = [
            f"• Scanned messages: <code>{int(recent.get('scanned') or 0)}</code>",
            f"• Counted messages: <code>{int(recent.get('counted') or 0)}</code>",
            f"• Unique senders in sample: <code>{int(recent.get('unique_senders') or 0)}</code>",
            f"• Text messages: <code>{int(recent.get('text_messages') or 0)}</code>",
            f"• Date range in sample: <code>{utils.escape_html(oldest_date)}</code> → <code>{utils.escape_html(newest_date)}</code>",
            f"• Average text length: <code>{avg_len:.1f}</code>",
            f"• Average word count: <code>{avg_words:.1f}</code>",
            f"• Links: <code>{int(recent.get('links') or 0)}</code>",
            f"• Replies: <code>{int(recent.get('replies') or 0)}</code>",
            f"• Forwards: <code>{int(recent.get('forwards') or 0)}</code>",
            f"• Media mix: <code>{utils.escape_html(media_text)}</code>",
        ]
        self._append_codex_bridge_section(lines, "Chat message stats", stats_lines)
        top_senders = self._format_codex_chat_analysis_top_senders(recent, limit=12)
        if top_senders:
            self._append_codex_bridge_section(lines, "Top senders", top_senders)
        style_lines = [
            f"• Short messages (≤18 chars): <code>{int(recent.get('short_messages') or 0)}</code>",
            f"• Question marks: <code>{int(recent.get('questions') or 0)}</code>",
            f"• Exclamation marks: <code>{int(recent.get('exclamations') or 0)}</code>",
            f"• CAPS words: <code>{int(recent.get('caps_words') or 0)}</code>",
            f"• Script mix: <code>{utils.escape_html(', '.join(language_mix) if language_mix else 'none')}</code>",
            f"• Top words: <code>{utils.escape_html(self._format_codex_user_analysis_top_items(recent.get('word_counts') or {}, limit=18))}</code>",
            f"• Top emojis: <code>{utils.escape_html(self._format_codex_user_analysis_top_items(recent.get('emoji_counts') or {}, limit=14))}</code>",
            f"• Top media details: <code>{utils.escape_html(self._format_codex_user_analysis_top_items(recent.get('media_details') or {}, limit=12))}</code>",
            f"• Active hours: <code>{utils.escape_html(self._format_codex_user_analysis_top_items(recent.get('hour_counts') or {}, limit=10))}</code>",
            f"• Active weekdays: <code>{utils.escape_html(self._format_codex_user_analysis_top_items(recent.get('weekday_counts') or {}, limit=7))}</code>",
        ]
        self._append_codex_bridge_section(
            lines, "Chat style/activity signals", style_lines
        )
        samples = recent.get("samples") or []
        if samples:
            self._append_codex_bridge_section(
                lines, "Recent chat message samples", samples
            )
        else:
            self._append_codex_bridge_section(
                lines,
                "Recent chat message samples",
                ["• No messages found in the scanned range."],
            )

        lines.extend(
            [
                "",
                "<b>Final-answer instructions for AI:</b>",
                "• Write the chat analysis in the user's language and requested size.",
                "• If the user asked for a short/simple output, give only the requested compact conclusion.",
                "• If the user asked for a specific detail, focus on that detail instead of a full report.",
                "• Use only observed facts above; separate facts from cautious inferences.",
                "• Analyze chat purpose, activity, key participants, admin/owner hints, message style, media mix, active times, and notable patterns only when relevant to the request.",
                "• Do not output a hardcoded field dump and do not mention bridge action names or JSON.",
            ]
        )
        return "\n".join(lines)
