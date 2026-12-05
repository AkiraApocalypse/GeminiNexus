"""Мост: файлы, модули и статистика."""

import re
import os
import io
import aiohttp
import contextlib
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.utils import get_display_name, get_peer_id
from gnx.bridge.catalog import CODEX_TG_MESSAGE_STATS_MAX_SCAN


class BridgeFilesMixin:
    async def _download_codex_bridge_url_bytes(self, url: str) -> tuple[bytes, str]:
        target_url = str(url or "").strip()
        if not target_url:
            raise RuntimeError("empty avatar_url")
        if not aiohttp:
            raise RuntimeError("aiohttp is required to download avatar_url")
        proxy = self._get_proxy("web")
        max_bytes = int(self.config["bridge_max_file_mb"]) * 1024 * 1024
        connector, proxy_kwargs = self._aiohttp_proxy_parts(proxy)
        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.get(target_url, timeout=90, **proxy_kwargs) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"avatar_url returned HTTP {resp.status}")
                content = await resp.read()
        if not content:
            raise RuntimeError("avatar_url returned empty data")
        if len(content) > max_bytes:
            raise RuntimeError("avatar_url file is too big")
        filename = (
            os.path.basename(target_url.split("?", 1)[0].rstrip("/"))
            or "chat_avatar.jpg"
        )
        return content, filename

    @staticmethod
    def _looks_like_codex_bridge_module_file_url(url: str) -> bool:
        raw = str(url or "").strip()
        if not raw.lower().startswith(("http://", "https://")):
            return False
        from urllib.parse import urlsplit

        parsed = urlsplit(raw)
        host = str(parsed.netloc or "").lower()
        clean = raw.split("?", 1)[0].split("#", 1)[0].rstrip("/").lower()
        if clean.endswith(".py"):
            return True
        if host.endswith("api.fixyres.com") and "/module/" in clean:
            return True
        return "/module/" in clean and ".py" in clean

    def _extract_codex_bridge_module_file_urls(self, message) -> list[str]:
        values = []
        text = (
            getattr(message, "raw_text", None)
            or getattr(message, "message", None)
            or ""
        )
        text = str(text or "").replace("&amp;", "&")
        for match in re.finditer(r"https?://[^\s<>'\"`]+", text):
            url = match.group(0).strip(".,;:!?)]}»”")
            if self._looks_like_codex_bridge_module_file_url(url):
                values.append(url)
        for row in getattr(message, "buttons", None) or []:
            for button in row:
                url = str(getattr(button, "url", None) or "").strip()
                if self._looks_like_codex_bridge_module_file_url(url):
                    values.append(url)
        result = []
        seen = set()
        for url in values:
            if url not in seen:
                seen.add(url)
                result.append(url)
        return result

    async def _download_codex_bridge_file_url_bytes(
        self, url: str
    ) -> tuple[bytes, str]:
        from urllib.parse import unquote, urlsplit

        target_url = str(url or "").strip()
        if not target_url:
            raise RuntimeError("empty file url")
        if not aiohttp:
            raise RuntimeError("aiohttp is required to download file url")
        proxy = self._get_proxy("web")
        max_bytes = int(self.config["bridge_max_file_mb"]) * 1024 * 1024
        connector, proxy_kwargs = self._aiohttp_proxy_parts(proxy)
        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.get(target_url, timeout=90, **proxy_kwargs) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"file url returned HTTP {resp.status}")
                content = await resp.read()
                disposition = str(resp.headers.get("Content-Disposition") or "")
        if not content:
            raise RuntimeError("file url returned empty data")
        if len(content) > max_bytes:
            raise RuntimeError("file url is too big")
        filename = ""
        disposition_match = re.search(
            r'filename\*?=(?:UTF-8\'\')?["\']?([^"\';]+)',
            disposition,
            flags=re.IGNORECASE,
        )
        if disposition_match:
            filename = unquote(disposition_match.group(1).strip())
        if not filename:
            filename = unquote(
                os.path.basename(urlsplit(target_url).path.rstrip("/")) or ""
            )
        if not filename:
            filename = "module.py"
        if self._looks_like_codex_bridge_module_file_url(
            target_url
        ) and not filename.lower().endswith(".py"):
            filename = f"{filename}.py"
        return content, self._sanitize_attachment_filename(
            filename, fallback="module.py"
        )

    @staticmethod
    def _extract_codex_bridge_module_name_candidates(
        text: str, *, limit: int = 6
    ) -> list[str]:
        raw = re.sub(r"<[^>]+>", " ", str(text or ""))
        raw = re.sub(r"\s+", " ", raw).strip()
        if not raw:
            return []
        candidates = []
        seen = set()
        blocked = {
            "api",
            "chat",
            "codex",
            "deepseek",
            "fheta",
            "gpt",
            "llm",
            "model",
            "request",
            "telegram",
        }

        def add(candidate: str):
            item = str(candidate or "").strip().strip(".,:;!?()[]{}<>`\"'«»")
            if item.lower().endswith(".py"):
                item = item[:-3]
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{2,64}", item):
                return
            lowered = item.lower()
            if lowered in blocked or lowered in seen:
                return
            seen.add(lowered)
            candidates.append(item)

        patterns = (
            r"(?:вариант|модуль|плагин|аддон|скрипт|название|module|plugin|addon|script|name)\s*[:\-–—]\s*([A-Za-z][A-Za-z0-9_.-]{2,64})",
            r"(?:наш[её]л(?:а|и)?|found)(?:\s+[^\s:—–-]+){0,5}\s*[:\-–—]\s*([A-Za-z][A-Za-z0-9_.-]{2,64})",
            r"\b([A-Z][A-Za-z0-9_.-]{2,64})\s+(?:от|by)\s+@[A-Za-z0-9_]{3,}",
            r"\b([A-Z][A-Za-z0-9_.-]{2,64})\s*[—–-]\s+",
            r"\b([A-Za-z][A-Za-z0-9_.-]{2,64})\.py\b",
        )
        for pattern in patterns:
            for match in re.finditer(pattern, raw, flags=re.IGNORECASE):
                add(match.group(1))
                if len(candidates) >= limit:
                    return candidates
        return candidates[:limit]

    def _build_codex_bridge_module_recovery_queries(
        self, text: str, *, limit: int = 18
    ) -> list[str]:
        raw = re.sub(r"<[^>]+>", " ", str(text or ""))
        raw = re.sub(r"\s+", " ", raw).strip()
        names = self._extract_codex_bridge_module_name_candidates(raw, limit=8)
        usernames = []
        seen_users = set()
        for match in re.finditer(r"@([A-Za-z0-9_]{3,})", raw):
            username = f"@{match.group(1)}"
            lowered = username.lower()
            if lowered not in seen_users:
                seen_users.add(lowered)
                usernames.append(username)

        result = []
        seen = set()

        def add(candidate: str):
            item = re.sub(r"\s+", " ", str(candidate or "").strip())
            key = item.lower()
            if len(key) < 2 or key in seen:
                return
            seen.add(key)
            result.append(item)

        for name in names:
            add(name)
            add(f"{name}.py")
            add(f"{name} install")
            add(f"{name} download")
            add(f"{name} dlm")
            for username in usernames[:3]:
                add(f"{name} {username}")
                add(f"{username} {name}")
        if not names:
            for username in usernames[:4]:
                add(username)
        return result[:limit]

    def _codex_bridge_module_message_matches_recovery_queries(
        self, message, queries: list[str]
    ) -> bool:
        query_values = [
            str(item or "").strip()
            for item in (queries or [])
            if str(item or "").strip()
        ]
        if not query_values:
            return True
        query_variants = []
        for query in query_values[:10]:
            for variant in self._build_codex_bridge_query_variants(query):
                if variant not in query_variants:
                    query_variants.append(variant)
        if not query_variants:
            return True
        text = (
            getattr(message, "raw_text", None)
            or getattr(message, "message", None)
            or ""
        )
        filename, mime_type = self._get_document_media_meta(message)
        url_text = " ".join(self._extract_codex_bridge_module_file_urls(message))
        return self._codex_bridge_match_fields(
            [text, filename, mime_type, url_text],
            query_variants[:80],
        )

    async def _extract_codex_bridge_module_file_from_message(
        self,
        peer,
        message,
        errors: list[str],
    ) -> tuple[bytes, str, str] | None:
        text = (
            getattr(message, "raw_text", None)
            or getattr(message, "message", None)
            or ""
        )
        is_noise = self._looks_like_codex_bridge_noise_message(text)
        document_message = self._rich_file_view((await self._rich_full_messages([message]))[0])
        if not is_noise and not self._bridge_secret_document_name(document_message):
            filename, mime_type = self._get_document_media_meta(document_message)
            if self._get_file_extension(filename) == "py" or mime_type in {
                "application/x-python",
                "text/x-python",
            }:
                try:
                    data = await self.client.download_media(document_message, bytes)
                except Exception as exc:
                    errors.append(str(exc))
                    data = None
                if data:
                    safe_name = self._sanitize_attachment_filename(
                        filename or "module.py", fallback="module.py"
                    )
                    if not safe_name.lower().endswith(".py"):
                        safe_name = f"{safe_name}.py"
                    source = f"{get_display_name(peer) or int(get_peer_id(peer))} · {int(getattr(message, 'id', 0) or 0)}"
                    return bytes(data), safe_name, source
        for url in self._extract_codex_bridge_module_file_urls(message):
            try:
                data, filename = await self._download_codex_bridge_file_url_bytes(url)
            except Exception as exc:
                errors.append(str(exc))
                continue
            source = f"{get_display_name(peer) or int(get_peer_id(peer))} · {int(getattr(message, 'id', 0) or 0)}"
            return data, filename, source
        return None

    async def _find_codex_bridge_related_module_file(
        self,
        peer,
        message,
        recovery_queries: list[str],
        errors: list[str],
    ) -> tuple[bytes, str, str] | None:
        center_id = int(getattr(message, "id", 0) or 0)
        if not center_id:
            return None

        candidate_ids = []
        for delta in range(0, 13):
            if delta == 0:
                candidate_ids.append(center_id)
                continue
            if center_id - delta > 0:
                candidate_ids.append(center_id - delta)
            candidate_ids.append(center_id + delta)

        reply_to = getattr(message, "reply_to", None)
        parent_id = int(
            getattr(message, "reply_to_msg_id", None)
            or getattr(reply_to, "reply_to_msg_id", None)
            or 0
        )
        if parent_id:
            for delta in range(0, 5):
                if parent_id - delta > 0:
                    candidate_ids.append(parent_id - delta)
                candidate_ids.append(parent_id + delta)

        seen_ids = set()
        ordered_ids = []
        for message_id in candidate_ids:
            if message_id > 0 and message_id not in seen_ids:
                seen_ids.add(message_id)
                ordered_ids.append(message_id)

        with contextlib.suppress(Exception):
            nearby = await self.client.get_messages(peer, ids=ordered_ids[:36])
            if not isinstance(nearby, list):
                nearby = [nearby]
            for candidate in nearby:
                if not candidate:
                    continue
                filename, _mime_type = self._get_document_media_meta(candidate)
                has_module_payload = self._get_file_extension(filename) == "py" or bool(
                    self._extract_codex_bridge_module_file_urls(candidate)
                )
                if not has_module_payload:
                    continue
                if not self._codex_bridge_module_message_matches_recovery_queries(
                    candidate, recovery_queries
                ):
                    continue
                result = await self._extract_codex_bridge_module_file_from_message(
                    peer, candidate, errors
                )
                if result:
                    return result

        with contextlib.suppress(Exception):
            async for candidate in self.client.iter_messages(
                peer, reply_to=center_id, limit=30
            ):
                filename, _mime_type = self._get_document_media_meta(candidate)
                has_module_payload = self._get_file_extension(filename) == "py" or bool(
                    self._extract_codex_bridge_module_file_urls(candidate)
                )
                if not has_module_payload:
                    continue
                if not self._codex_bridge_module_message_matches_recovery_queries(
                    candidate, recovery_queries
                ):
                    continue
                result = await self._extract_codex_bridge_module_file_from_message(
                    peer, candidate, errors
                )
                if result:
                    return result
        return None

    async def _resolve_codex_bridge_last_module_file(
        self, current_chat_id: int
    ) -> tuple[bytes, str, str]:
        refs = self._get_codex_bridge_message_batch_refs(
            current_chat_id, state_prefix="last_bridge_search"
        )
        errors = []
        recovery_queries = []
        seen_recovery_queries = set()

        def add_recovery_queries(text: str):
            for candidate in self._build_codex_bridge_module_recovery_queries(text):
                key = candidate.lower()
                if key not in seen_recovery_queries:
                    seen_recovery_queries.add(key)
                    recovery_queries.append(candidate)

        for peer_id, message_id in refs[:12]:
            if not message_id:
                continue
            try:
                peer = (
                    await self.client.get_entity(peer_id)
                    if peer_id
                    else current_chat_id
                )
                message = await self.client.get_messages(peer, ids=message_id)
            except Exception as exc:
                errors.append(str(exc))
                continue
            if not message:
                continue
            text = (
                getattr(message, "raw_text", None)
                or getattr(message, "message", None)
                or ""
            )
            add_recovery_queries(text)
            result = await self._extract_codex_bridge_module_file_from_message(
                peer, message, errors
            )
            if result:
                return result
            result = await self._find_codex_bridge_related_module_file(
                peer, message, recovery_queries, errors
            )
            if result:
                return result

        for query in recovery_queries[:4]:
            try:
                matches = await self._search_codex_bridge_messages(
                    current_chat_id,
                    query,
                    raw_target="all_chats",
                    limit=12,
                    module_search=True,
                    skip_current_chat=True,
                    prefer_files=True,
                    extra_queries=[
                        query,
                        f"{query}.py",
                        f"{query} install",
                        f"{query} download",
                        f"{query} dlm",
                    ],
                )
            except Exception as exc:
                errors.append(str(exc))
                continue
            for item in matches:
                peer = item.get("peer")
                message = item.get("message")
                if not peer or not message:
                    continue
                result = await self._extract_codex_bridge_module_file_from_message(
                    peer, message, errors
                )
                if result:
                    return result
                result = await self._find_codex_bridge_related_module_file(
                    peer, message, recovery_queries, errors
                )
                if result:
                    return result
        reason = (
            errors[-1]
            if errors
            else "no .py document or direct module URL in last search results"
        )
        raise RuntimeError(f"module file not found: {reason}")

    async def _send_codex_bridge_last_module_file(
        self, current_chat_id: int, target_peer, *, reply_to: int | None = None
    ) -> str:
        data, filename, source = await self._resolve_codex_bridge_last_module_file(
            current_chat_id
        )
        payload = io.BytesIO(data)
        payload.name = filename
        payload.seek(0)
        await self.client.send_file(
            target_peer,
            payload,
            caption=None,
            reply_to=reply_to,
            **self._get_codex_artifact_send_kwargs(filename),
        )
        return (
            f"• sent module file: <code>{utils.escape_html(filename)}</code>\n"
            f"• source: <code>{utils.escape_html(source)}</code>"
        )

    async def _download_codex_bridge_reply_media_bytes(
        self, current_chat_id: int, reply_to_source: int
    ) -> tuple[bytes, str]:
        if not reply_to_source:
            raise RuntimeError("reply media is not available")
        message = await self.client.get_messages(current_chat_id, ids=reply_to_source)
        found = await self._message_attachments(message) if message else []
        if not found:
            raise RuntimeError("reply message does not contain media")
        message = next((item for item in found if getattr(item, "photo", None)), found[0])
        data = await self.client.download_media(message, bytes)
        if not data:
            raise RuntimeError("reply media could not be downloaded")
        filename = "reply_avatar.jpg"
        with contextlib.suppress(Exception):
            filename, _mime = self._get_document_media_meta(message)
        return data, filename or "reply_avatar.jpg"

    async def _set_codex_bridge_peer_avatar(
        self,
        current_chat_id: int,
        target_peer,
        action: dict,
        reply_to_source: int = None,
    ):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        data = action.get("data") or b""
        filename = (
            str(
                action.get("filename") or action.get("name") or action.get("path") or ""
            ).strip()
            or "chat_avatar.jpg"
        )
        if not data and action.get("avatar_url"):
            data, filename = await self._download_codex_bridge_url_bytes(
                action.get("avatar_url")
            )
        if not data and action.get("use_reply_media"):
            data, filename = await self._download_codex_bridge_reply_media_bytes(
                current_chat_id, reply_to_source
            )
        if not data:
            raise RuntimeError("avatar source is empty")
        payload = io.BytesIO(data)
        payload.name = self._sanitize_attachment_filename(
            filename, fallback="chat_avatar.jpg"
        )
        payload.seek(0)
        uploaded = await self.client.upload_file(payload)
        photo = tg_types.InputChatUploadedPhoto(file=uploaded)
        if isinstance(target_peer, tg_types.Channel):
            request_cls = getattr(tl_functions.channels, "EditPhotoRequest", None)
            if request_cls is None:
                raise RuntimeError(
                    "channel photo edit is not supported by this Telegram client"
                )
            await self._call_codex_tl_request(
                request_cls,
                channel=target_peer,
                photo=photo,
            )
            return
        if isinstance(target_peer, tg_types.Chat):
            request_cls = getattr(tl_functions.messages, "EditChatPhotoRequest", None)
            if request_cls is None:
                raise RuntimeError(
                    "chat photo edit is not supported by this Telegram client"
                )
            await self._call_codex_tl_request(
                request_cls,
                chat_id=target_peer.id,
                photo=photo,
            )
            return
        raise RuntimeError("unsupported peer type for avatar update")

    async def _build_codex_recent_actions_summary(
        self, target_peer, limit: int = 15
    ) -> str:
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        if not isinstance(target_peer, tg_types.Channel):
            return (
                "<b>Recent actions:</b>\n• Admin log not available for this chat type."
            )
        max_limit = max(1, min(limit or 15, 50))
        request_cls = getattr(tl_functions.channels, "GetAdminLogRequest", None)
        if request_cls is None:
            raise RuntimeError("admin log is not supported by this Telegram client")
        result = await self._call_codex_tl_request(
            request_cls,
            channel=target_peer,
            q="",
            events_filter=None,
            admins=[],
            max_id=0,
            min_id=0,
            limit=max_limit,
        )
        users_map = {
            int(getattr(user, "id", 0) or 0): user
            for user in (getattr(result, "users", None) or [])
            if getattr(user, "id", None) is not None
        }
        events = list(getattr(result, "events", None) or [])
        lines = [
            f"<b>Recent actions in {utils.escape_html(get_display_name(target_peer) or 'chat')}:</b>"
        ]
        if not events:
            lines.append("• Nothing found.")
            return "\n".join(lines)
        for event in events[:max_limit]:
            user_entity = users_map.get(int(getattr(event, "user_id", 0) or 0))
            actor_name = "unknown"
            if user_entity:
                actor_name = (
                    get_display_name(user_entity)
                    or self._format_codex_bridge_username(user_entity)
                    or "unknown"
                )
            actor = utils.escape_html(actor_name)
            action_name = re.sub(
                r"^ChannelAdminLogEventAction",
                "",
                getattr(event, "action", object()).__class__.__name__,
            )
            date_value = getattr(event, "date", None)
            date_text = (
                self._format_datetime_user_tz(date_value)
                if hasattr(date_value, "strftime")
                else "unknown time"
            )
            lines.append(
                f"• <code>{utils.escape_html(date_text)}</code> · <b>{actor}</b> · <code>{utils.escape_html(action_name)}</code>"
            )
        return "\n".join(lines)

    async def _build_codex_bridge_stats_summary(self, target_peer) -> str:
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        lines = [
            f"<b>{utils.escape_html(get_display_name(target_peer) or 'peer')} stats:</b>",
            f"• type: <code>{utils.escape_html(self._describe_codex_bridge_entity(target_peer))}</code>",
            f"• ID: <code>{int(get_peer_id(target_peer))}</code>",
        ]
        if isinstance(target_peer, tg_types.Channel):
            request_cls = getattr(tl_functions.channels, "GetFullChannelRequest", None)
            if request_cls is None:
                raise RuntimeError(
                    "channel stats are not supported by this Telegram client"
                )
            full = await self.client(request_cls(channel=target_peer))
            full_chat = getattr(full, "full_chat", None)
            for label, attr in (
                ("participants", "participants_count"),
                ("admins", "admins_count"),
                ("banned", "banned_count"),
                ("kicked", "kicked_count"),
                ("online", "online_count"),
            ):
                value = getattr(full_chat, attr, None)
                if isinstance(value, int):
                    lines.append(f"• {label}: <code>{value}</code>")
            stats_dc = getattr(full_chat, "stats_dc", None)
            if stats_dc is not None:
                lines.append(f"• stats_dc: <code>{stats_dc}</code>")
        elif isinstance(target_peer, tg_types.Chat):
            request_cls = getattr(tl_functions.messages, "GetFullChatRequest", None)
            if request_cls is None:
                raise RuntimeError(
                    "chat stats are not supported by this Telegram client"
                )
            full = await self.client(request_cls(chat_id=target_peer.id))
            full_chat = getattr(full, "full_chat", None)
            participants = getattr(full_chat, "participants", None)
            users = (
                getattr(participants, "participants", None)
                if participants is not None
                else None
            )
            if isinstance(users, list):
                lines.append(f"• members: <code>{len(users)}</code>")
        return "\n".join(lines)

    @staticmethod
    def _get_codex_bridge_message_sender_id(message) -> int | None:
        sender_id = getattr(message, "sender_id", None)
        if sender_id is not None:
            with contextlib.suppress(Exception):
                return int(sender_id)
        from_id = getattr(message, "from_id", None)
        if from_id is not None:
            with contextlib.suppress(Exception):
                return int(get_peer_id(from_id))
        return None

    async def _build_codex_message_stats_summary(
        self,
        current_chat_id: int,
        *,
        raw_target: str = "current_chat",
        reply_user_ref: str = None,
        limit: int = 2000,
        top: int = 20,
    ) -> str:
        targets = await self._resolve_codex_message_search_targets(
            current_chat_id,
            raw_target,
            reply_user_ref=reply_user_ref,
        )
        if not targets:
            return "<b>Message stats:</b>\n• No suitable chats found for scanning."
        max_scan = max(1, min(limit or 2000, CODEX_TG_MESSAGE_STATS_MAX_SCAN))
        top_limit = max(1, min(top or 20, 30))
        total_scanned = 0
        total_counted = 0
        counts_by_sender = {}
        entity_cache = {}
        newest_date = None
        oldest_date = None

        for peer in targets:
            remaining = max_scan - total_scanned
            if remaining <= 0:
                break
            with contextlib.suppress(Exception):
                async for message in self.client.iter_messages(peer, limit=remaining):
                    total_scanned += 1
                    date_value = getattr(message, "date", None)
                    if date_value is not None:
                        if newest_date is None or date_value > newest_date:
                            newest_date = date_value
                        if oldest_date is None or date_value < oldest_date:
                            oldest_date = date_value
                    if getattr(message, "action", None) is not None:
                        if total_scanned >= max_scan:
                            break
                        continue
                    sender_id = self._get_codex_bridge_message_sender_id(message)
                    if sender_id is None:
                        if total_scanned >= max_scan:
                            break
                        continue
                    counts_by_sender[sender_id] = (
                        int(counts_by_sender.get(sender_id) or 0) + 1
                    )
                    total_counted += 1
                    sender = getattr(message, "sender", None)
                    if sender is not None and sender_id not in entity_cache:
                        entity_cache[sender_id] = sender
                    if total_scanned >= max_scan:
                        break

        target_label = (
            utils.escape_html(
                get_display_name(targets[0]) or str(int(get_peer_id(targets[0])))
            )
            if len(targets) == 1
            else f"{len(targets)} chats"
        )
        lines = [f"<b>message stats - {target_label}:</b>"]
        lines.append(f"• scanned: <code>{total_scanned}</code>")
        lines.append(f"• counted (with author): <code>{total_counted}</code>")
        lines.append(f"• unique senders: <code>{len(counts_by_sender)}</code>")
        if total_scanned >= max_scan:
            lines.append(f"• scan limit: <code>{max_scan}</code>")
        if newest_date and oldest_date and newest_date != oldest_date:
            newest_text = (
                self._format_datetime_user_tz(newest_date)
                if hasattr(newest_date, "strftime")
                else "?"
            )
            oldest_text = (
                self._format_datetime_user_tz(oldest_date)
                if hasattr(oldest_date, "strftime")
                else "?"
            )
            lines.append(
                f"• range: <code>{utils.escape_html(oldest_text)}</code> → <code>{utils.escape_html(newest_text)}</code>"
            )
        if not counts_by_sender:
            lines.append("• no sender stats collected")
            return "\n".join(lines)

        ranked = sorted(counts_by_sender.items(), key=lambda item: (-item[1], item[0]))
        shown = 0
        for index, (sender_id, count) in enumerate(ranked[:top_limit], 1):
            entity = entity_cache.get(sender_id)
            if entity is None:
                with contextlib.suppress(Exception):
                    entity = await self.client.get_entity(sender_id)
                    entity_cache[sender_id] = entity
            if entity is not None:
                name = utils.escape_html(get_display_name(entity) or "Unknown")
                username = utils.escape_html(self._format_codex_bridge_username(entity))
            else:
                name = "Unknown"
                username = "-"
            share = (count / total_counted * 100.0) if total_counted else 0.0
            lines.append(
                f"• {index}. <b>{name}</b> · {username} · <code>{sender_id}</code> · "
                f"<code>{count}</code> msg · <code>{share:.1f}%</code>"
            )
            shown += 1
        lines.append(f"• Top shown: <code>{shown}</code>")
        return "\n".join(lines)
