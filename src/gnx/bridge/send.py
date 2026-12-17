"""Мост: отправка сообщений, файлов, опросов, темы форумов."""

import io
import asyncio
import contextlib
import inspect
from datetime import datetime, timedelta, timezone
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.utils import get_display_name
from gnx.bridge.catalog import (
    CODEX_TG_CAPTION_LIMIT,
    CODEX_TG_CAPTION_SAFE_LIMIT,
    CODEX_TG_MEDIA_GROUP_BATCH_SIZE,
    CODEX_TG_SEND_PARALLEL_LIMIT,
    CODEX_TG_SEND_REPEAT_MAX,
)


class BridgeSendMixin:
    def _resolve_codex_bridge_send_repeat_count(
        self, action: dict, request_text: str = ""
    ) -> int:
        raw_repeat = (action or {}).get(
            "repeat",
            (action or {}).get("times", (action or {}).get("send_count")),
        )
        if (
            raw_repeat is None
            and self._normalize_codex_tg_action_name((action or {}).get("action") or "")
            == "telegram_send"
        ):
            raw_repeat = (action or {}).get("count")
        repeat_count = self._coerce_positive_int(
            raw_repeat,
            default=0,
            minimum=1,
            maximum=CODEX_TG_SEND_REPEAT_MAX,
        )
        if repeat_count < 1:
            prompt_count = self._extract_codex_bridge_repeat_count(request_text)
            repeat_count = prompt_count if prompt_count >= 2 else 1
        return max(1, min(int(repeat_count), CODEX_TG_SEND_REPEAT_MAX))

    def _resolve_codex_bridge_parallel_limit(
        self, action: dict, repeat_count: int = 1
    ) -> int:
        return self._coerce_positive_int(
            (action or {}).get("parallel_limit", (action or {}).get("concurrency")),
            default=min(CODEX_TG_SEND_PARALLEL_LIMIT, max(1, int(repeat_count or 1))),
            minimum=1,
            maximum=CODEX_TG_SEND_PARALLEL_LIMIT,
        )

    async def _run_codex_bridge_repeat_tasks(
        self,
        count: int,
        worker,
        *,
        parallel: bool = False,
        parallel_limit: int = CODEX_TG_SEND_PARALLEL_LIMIT,
    ) -> tuple[int, list[str]]:
        repeat_count = max(1, min(int(count or 1), CODEX_TG_SEND_REPEAT_MAX))
        if not parallel or repeat_count <= 1:
            errors = []
            sent = 0
            for index in range(repeat_count):
                try:
                    await worker(index)
                    sent += 1
                except Exception as exc:
                    errors.append(self._format_codex_bridge_send_error_reason(exc))
                    break
            return sent, errors

        concurrency = max(
            1,
            min(
                int(parallel_limit or CODEX_TG_SEND_PARALLEL_LIMIT),
                CODEX_TG_SEND_PARALLEL_LIMIT,
                repeat_count,
            ),
        )
        semaphore = asyncio.Semaphore(concurrency)

        async def _guarded(index: int):
            async with semaphore:
                try:
                    await worker(index)
                    return True, ""
                except Exception as exc:
                    return False, self._format_codex_bridge_send_error_reason(exc)

        results = await asyncio.gather(
            *(_guarded(index) for index in range(repeat_count))
        )
        sent = sum(1 for ok, _err in results if ok)
        errors = [err for ok, err in results if not ok and err]
        return sent, errors[:5]

    async def _send_codex_bridge_file_payload_repeated(
        self,
        target_peer,
        payload_data: bytes,
        filename: str,
        action: dict,
        *,
        caption: str | None = None,
        reply_to: int | None = None,
        repeat_count: int = 1,
        parallel_repeat: bool = False,
        parallel_limit: int = CODEX_TG_SEND_PARALLEL_LIMIT,
    ) -> tuple[int, list[str]]:
        async def _send_one(index: int):
            buffer = io.BytesIO(payload_data)
            buffer.name = filename
            buffer.seek(0)
            await self.client.send_file(
                target_peer,
                buffer,
                caption=caption,
                reply_to=reply_to if index == 0 else None,
                **self._build_codex_telegram_file_kwargs(filename, action),
            )

        return await self._run_codex_bridge_repeat_tasks(
            repeat_count,
            _send_one,
            parallel=bool(parallel_repeat),
            parallel_limit=parallel_limit,
        )

    async def _send_codex_bridge_text_chunks_repeated(
        self,
        target_peer,
        text_chunks: list[str],
        *,
        reply_to: int | None = None,
        repeat_count: int = 1,
        parallel_repeat: bool = False,
        parallel_limit: int = CODEX_TG_SEND_PARALLEL_LIMIT,
        link_preview: bool = False,
    ) -> tuple[int, list[str]]:
        async def _send_one(index: int):
            await self._send_codex_bridge_text_chunks(
                target_peer,
                text_chunks,
                reply_to=reply_to if index == 0 else None,
                link_preview=link_preview,
            )

        return await self._run_codex_bridge_repeat_tasks(
            repeat_count,
            _send_one,
            parallel=bool(parallel_repeat),
            parallel_limit=parallel_limit,
        )

    async def _send_codex_bridge_media_group(
        self, target_peer, action: dict, reply_to: int = None
    ) -> int:
        raw_items = list(action.get("data_items") or [])
        if not raw_items and action.get("data"):
            raw_items = [
                {
                    "data": action.get("data"),
                    "filename": action.get("filename") or "media",
                }
            ]
        if not raw_items:
            raise RuntimeError("telegram_media_group_send has no prepared files")

        max_bytes = int(self.config["bridge_max_file_mb"]) * 1024 * 1024
        prepared_items = []
        for item in raw_items:
            data = item.get("data") or b""
            filename = self._sanitize_attachment_filename(
                item.get("filename") or item.get("name") or "media",
                fallback="media",
            )
            if not data:
                continue
            if len(data) > max_bytes:
                raise RuntimeError(
                    self.strings["codex_tg_action_file_too_big"].format(
                        utils.escape_html(filename),
                        round(len(data) / (1024 * 1024), 2),
                        int(self.config["bridge_max_file_mb"]),
                    )
                )
            prepared_items.append({"data": data, "filename": filename})
        if not prepared_items:
            raise RuntimeError("telegram_media_group_send has no non-empty files")

        caption = (
            self._truncate_codex_bridge_outbound_text(
                str(action.get("caption") or "").strip(),
                limit=CODEX_TG_CAPTION_LIMIT,
                safe_limit=CODEX_TG_CAPTION_SAFE_LIMIT,
            )
            or None
        )
        total_sent = 0
        for batch_index in range(
            0, len(prepared_items), CODEX_TG_MEDIA_GROUP_BATCH_SIZE
        ):
            batch = prepared_items[
                batch_index : batch_index + CODEX_TG_MEDIA_GROUP_BATCH_SIZE
            ]
            file_objects = []
            for item in batch:
                buffer = io.BytesIO(item["data"])
                buffer.name = item["filename"]
                buffer.seek(0)
                file_objects.append(buffer)
            try:
                await self.client.send_file(
                    target_peer,
                    file_objects,
                    caption=caption if batch_index == 0 else None,
                    reply_to=reply_to if batch_index == 0 else None,
                )
                total_sent += len(file_objects)
                continue
            except (asyncio.TimeoutError, ConnectionError, OSError):
                raise
            except Exception:
                pass

            for index, item in enumerate(batch):
                buffer = io.BytesIO(item["data"])
                buffer.name = item["filename"]
                buffer.seek(0)
                await self.client.send_file(
                    target_peer,
                    buffer,
                    caption=caption if batch_index == 0 and index == 0 else None,
                    reply_to=reply_to if batch_index == 0 and index == 0 else None,
                    **self._get_codex_artifact_send_kwargs(item["filename"]),
                )
                total_sent += 1
        if total_sent:
            return total_sent
        sent = 0
        for index, item in enumerate(prepared_items):
            buffer = io.BytesIO(item["data"])
            buffer.name = item["filename"]
            buffer.seek(0)
            await self.client.send_file(
                target_peer,
                buffer,
                caption=caption if index == 0 else None,
                reply_to=reply_to if index == 0 else None,
                **self._get_codex_artifact_send_kwargs(item["filename"]),
            )
            sent += 1
        return sent

    async def _send_codex_bridge_text_chunks(
        self,
        target_peer,
        text_chunks: list[str],
        *,
        reply_to: int = None,
        schedule=None,
        link_preview: bool = False,
        parse_mode=...,
    ) -> int:
        chunk_list = [str(chunk) for chunk in (text_chunks or []) if str(chunk)]
        if not chunk_list:
            raise RuntimeError(self.strings["codex_tg_action_no_content"])
        for index, text_chunk in enumerate(chunk_list):
            chunk_parse_mode = parse_mode
            if chunk_parse_mode is ...:
                chunk_parse_mode = (
                    "html" if self._text_contains_telegram_html(text_chunk) else None
                )
            await self.client.send_message(
                target_peer,
                text_chunk,
                reply_to=reply_to if index == 0 else None,
                parse_mode=chunk_parse_mode,
                link_preview=link_preview,
                schedule=schedule,
            )
        return len(chunk_list)

    @staticmethod
    def _build_codex_message_source_action(
        action: dict,
        *,
        fallback_target: str = "current_chat",
        prefer_existing_target: bool = True,
    ) -> dict:
        search_action = dict(action or {})
        source_target = str(search_action.get("source_target") or "").strip()
        existing_target = (
            str(search_action.get("target") or "").strip()
            if prefer_existing_target
            else ""
        )
        search_action["target"] = source_target or existing_target or fallback_target
        return search_action

    def _resolve_codex_bridge_schedule_datetime(self, action: dict) -> datetime | None:
        seconds = int(action.get("schedule_in_seconds") or 0)
        minutes = int(action.get("schedule_in_minutes") or 0)
        hours = int(action.get("schedule_in_hours") or 0)
        total_seconds = max(0, seconds + minutes * 60 + hours * 3600)
        if total_seconds > 0:
            return datetime.now(timezone.utc) + timedelta(
                seconds=max(10, total_seconds)
            )
        schedule_date = action.get("schedule_date")
        if schedule_date is None or str(schedule_date).strip() == "":
            return None
        timestamp = self._resolve_codex_bridge_expire_date(schedule_date)
        if timestamp is None:
            return None
        resolved = datetime.fromtimestamp(int(timestamp), tz=timezone.utc)
        if resolved <= datetime.now(timezone.utc) + timedelta(seconds=5):
            raise RuntimeError("schedule time must be in the future")
        return resolved

    def _format_codex_bridge_schedule_datetime(self, value: datetime | None) -> str:
        if not isinstance(value, datetime):
            return ""
        return self._format_datetime_user_tz(value, "%Y-%m-%d %H:%M:%S")

    async def _copy_codex_bridge_message(
        self, target_peer, message, *, reply_to: int = None
    ):
        raw_text = (
            getattr(message, "raw_text", None)
            or getattr(message, "message", None)
            or ""
        )
        media = getattr(message, "media", None)
        if media is None and getattr(message, "rich_message", None) is not None:
            await self.client.forward_messages(
                target_peer, message, drop_author=True,
                reply_to=tg_types.InputReplyToMessage(reply_to_msg_id=reply_to) if reply_to else None,
            )
            return
        if media is not None:
            data = await self.client.download_media(message, bytes)
            if data:
                filename, _mime = self._get_document_media_meta(message)
                if not filename or filename == "file":
                    filename = (
                        "copied_media.jpg"
                        if getattr(message, "photo", None)
                        else "copied_media.bin"
                    )
                payload = io.BytesIO(data)
                payload.name = self._sanitize_attachment_filename(
                    filename, fallback="copied_media"
                )
                payload.seek(0)
                await self.client.send_file(
                    target_peer,
                    payload,
                    caption=raw_text or None,
                    reply_to=reply_to,
                    **self._get_codex_artifact_send_kwargs(payload.name),
                )
                return
        if raw_text:
            await self.client.send_message(
                target_peer,
                raw_text,
                reply_to=reply_to,
                parse_mode=(
                    "html" if self._text_contains_telegram_html(raw_text) else None
                ),
                link_preview=False,
            )
            return
        raise RuntimeError("message copy has no supported content")

    async def _remove_codex_bridge_peer_avatar(self, target_peer):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        photo_empty_cls = getattr(tg_types, "InputChatPhotoEmpty", None) or getattr(
            tg_types, "InputPhotoEmpty", None
        )
        if photo_empty_cls is None:
            raise RuntimeError(
                "chat photo removal is not supported by this Telegram client"
            )
        photo_empty = photo_empty_cls()
        if isinstance(target_peer, tg_types.Channel):
            request_cls = getattr(tl_functions.channels, "EditPhotoRequest", None)
            if request_cls is None:
                raise RuntimeError(
                    "channel photo edit is not supported by this Telegram client"
                )
            await self._call_codex_tl_request(
                request_cls,
                channel=target_peer,
                photo=photo_empty,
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
                photo=photo_empty,
            )
            return
        raise RuntimeError("unsupported peer type for avatar removal")

    def _build_codex_closed_poll_media(self, message):
        media = getattr(message, "media", None)
        poll = getattr(media, "poll", None)
        if poll is None:
            raise RuntimeError("message does not contain poll")
        poll_kwargs = {
            "id": int(getattr(poll, "id", 0) or 0),
            "question": getattr(poll, "question", "") or "",
            "answers": list(getattr(poll, "answers", None) or []),
            "hash": int(getattr(poll, "hash", 0) or 0),
            "closed": True,
            "public_voters": bool(getattr(poll, "public_voters", False)),
            "multiple_choice": bool(getattr(poll, "multiple_choice", False)),
            "quiz": bool(getattr(poll, "quiz", False)),
        }
        with contextlib.suppress(Exception):
            signature = inspect.signature(tg_types.Poll)
            allowed = {
                name
                for name, parameter in signature.parameters.items()
                if name != "self" and parameter.kind != inspect.Parameter.VAR_KEYWORD
            }
            if allowed:
                poll_kwargs = {
                    key: value for key, value in poll_kwargs.items() if key in allowed
                }
        poll_obj = tg_types.Poll(**poll_kwargs)
        media_kwargs = {"poll": poll_obj}
        with contextlib.suppress(Exception):
            signature = inspect.signature(tg_types.InputMediaPoll)
            allowed = {
                name
                for name, parameter in signature.parameters.items()
                if name != "self" and parameter.kind != inspect.Parameter.VAR_KEYWORD
            }
            if allowed:
                media_kwargs = {
                    key: value for key, value in media_kwargs.items() if key in allowed
                }
        return tg_types.InputMediaPoll(**media_kwargs)

    async def _get_codex_forum_topics(
        self, target_peer, *, limit: int = 100, query: str = ""
    ) -> list:
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        if not isinstance(target_peer, tg_types.Channel):
            raise RuntimeError("topics are only available for channels and supergroups")
        request_cls = getattr(tl_functions.messages, "GetForumTopicsRequest", None)
        if request_cls is None:
            raise RuntimeError("forum topics are not supported by this Telegram client")
        result = await self._call_codex_tl_request(
            request_cls,
            peer=target_peer,
            offset_date=None,
            offset_id=0,
            offset_topic=0,
            limit=max(1, min(limit or 100, 100)),
            q=str(query or "").strip() or None,
        )
        return list(getattr(result, "topics", None) or [])

    async def _resolve_codex_forum_topic(self, target_peer, topic_ref: str):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        ref = str(topic_ref or "").strip()
        if not ref:
            return None
        if ref.lstrip("-").isdigit():
            request_cls = getattr(
                tl_functions.messages, "GetForumTopicsByIDRequest", None
            )
            if request_cls is not None:
                result = await self._call_codex_tl_request(
                    request_cls,
                    peer=target_peer,
                    topics=[int(ref)],
                )
                topics = list(getattr(result, "topics", None) or [])
                if topics:
                    return topics[0]
        topics = await self._get_codex_forum_topics(target_peer, limit=100)
        normalized_ref = self._normalize_codex_bridge_match_key(ref)
        exact = []
        partial = []
        for topic in topics:
            title = str(getattr(topic, "title", None) or "").strip()
            normalized_title = self._normalize_codex_bridge_match_key(title)
            if not normalized_title:
                continue
            if normalized_title == normalized_ref:
                exact.append(topic)
            elif normalized_ref in normalized_title or normalized_title.startswith(
                normalized_ref
            ):
                partial.append(topic)
        if exact:
            return exact[0]
        if partial:
            return partial[0]
        return None

    async def _build_codex_forum_topics_summary(
        self, target_peer, *, limit: int = 30
    ) -> str:
        topics = await self._get_codex_forum_topics(target_peer, limit=limit)
        title = utils.escape_html(get_display_name(target_peer) or "chat")
        lines = [f"<b>Topics {title}:</b>"]
        if not topics:
            lines.append("• Nothing found.")
            return "\n".join(lines)
        for topic in topics[: max(1, min(limit or 30, 50))]:
            topic_id = int(getattr(topic, "id", 0) or 0)
            topic_title = utils.escape_html(
                str(getattr(topic, "title", None) or "Untitled")
            )
            flags = []
            if getattr(topic, "closed", False):
                flags.append("closed")
            if getattr(topic, "hidden", False):
                flags.append("hidden")
            suffix = f" · {utils.escape_html(', '.join(flags))}" if flags else ""
            lines.append(f"• <b>{topic_title}</b> · <code>{topic_id}</code>{suffix}")
        lines.append(
            f"• Topics shown: <code>{min(len(topics), max(1, min(limit or 30, 50)))}</code>"
        )
        return "\n".join(lines)

    async def _execute_codex_topic_manage(self, target_peer, action: dict) -> str:
        operation = str(action.get("operation") or "list").strip().lower() or "list"
        if operation == "list":
            return await self._build_codex_forum_topics_summary(
                target_peer, limit=action.get("limit") or 30
            )

        if operation == "create":
            request_cls = getattr(
                tl_functions.messages, "CreateForumTopicRequest", None
            )
            if request_cls is None:
                raise RuntimeError(
                    "topic creation is not supported by this Telegram client"
                )
            result = await self._call_codex_tl_request(
                request_cls,
                peer=target_peer,
                title=str(action.get("title") or "").strip(),
            )
            topic_id = (
                int(getattr(getattr(result, "updates", [None])[0], "id", 0) or 0)
                or None
            )
            if topic_id is None:
                with contextlib.suppress(Exception):
                    resolved = await self._resolve_codex_forum_topic(
                        target_peer, str(action.get("title") or "").strip()
                    )
                    topic_id = int(getattr(resolved, "id", 0) or 0) or None
            details = f"• topic created: <b>{utils.escape_html(str(action.get('title') or '').strip())}</b>"
            if topic_id is not None:
                details += f" · <code>{topic_id}</code>"
            return details

        topic = await self._resolve_codex_forum_topic(
            target_peer, str(action.get("topic_id") or "").strip()
        )
        if topic is None:
            raise RuntimeError("forum topic not found")
        topic_id = int(getattr(topic, "id", 0) or 0)
        topic_title = utils.escape_html(str(getattr(topic, "title", None) or topic_id))

        if operation == "delete":
            request_cls = getattr(
                getattr(tl_functions, "channels", None),
                "DeleteTopicHistoryRequest",
                None,
            )
            if request_cls is None:
                request_cls = getattr(
                    tl_functions.messages, "DeleteTopicHistoryRequest", None
                )
            if request_cls is None:
                raise RuntimeError(
                    "topic deletion is not supported by this Telegram client"
                )
            await self._call_codex_tl_request(
                request_cls,
                channel=target_peer,
                peer=target_peer,
                top_msg_id=topic_id,
            )
            return f"• topic deleted: <b>{topic_title}</b> · <code>{topic_id}</code>"

        request_cls = getattr(tl_functions.messages, "EditForumTopicRequest", None)
        if request_cls is None:
            raise RuntimeError("topic editing is not supported by this Telegram client")
        kwargs = {
            "peer": target_peer,
            "topic_id": topic_id,
        }
        if operation in {"edit", "rename"} and str(action.get("title") or "").strip():
            kwargs["title"] = str(action.get("title") or "").strip()
        if operation == "close":
            kwargs["closed"] = True
        elif operation == "open":
            kwargs["closed"] = False
        elif operation == "hide":
            kwargs["hidden"] = True
        elif operation == "unhide":
            kwargs["hidden"] = False
        await self._call_codex_tl_request(request_cls, **kwargs)
        if operation in {"edit", "rename"} and kwargs.get("title"):
            return f"• topic renamed: <b>{utils.escape_html(kwargs['title'])}</b> · <code>{topic_id}</code>"
        if operation in {"close", "open"}:
            return f"• topic {'closed' if operation == 'close' else 'opened'}: <b>{topic_title}</b> · <code>{topic_id}</code>"
        if operation in {"hide", "unhide"}:
            return f"• topic {'hidden' if operation == 'hide' else 'shown'}: <b>{topic_title}</b> · <code>{topic_id}</code>"
        return f"• topic updated: <b>{topic_title}</b> · <code>{topic_id}</code>"
