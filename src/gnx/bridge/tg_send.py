"""Мост, действия: отправка и изменение сообщений, опросы, черновики, отложенные и инлайн-запросы."""

import re
import io
import os
import uuid
import asyncio
import contextlib
import inspect
import herokutl
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.utils import get_display_name, get_peer_id
from gnx.bridge.catalog import (
    BridgeActionError,
    BridgeResult,
    CODEX_TG_BATCH_ACTION_MAX_MATCHES,
    CODEX_TG_CAPTION_LIMIT,
    CODEX_TG_CAPTION_SAFE_LIMIT,
    _BRIDGE_EXPECTED_TL_ERRORS,
)
from gnx.ui import rich_media_upload as gnx_rich_media_upload
from ..base import logger
from gnx.bridge.results import clip_text


class BridgeTgSendMixin:
    async def _tg_act_scheduled_send(self, ctx) -> BridgeResult:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_to = ctx.reply_to
        target_peer = ctx.target_peer
        text_value = ctx.text_value
        text_chunks = ctx.text_chunks
        send_preview_text = ctx.send_preview_text
        payload_data = ctx.payload_data
        send_source_peer = ctx.send_source_peer
        selected_send_peer = ctx.selected_send_peer
        send_targets = ctx.send_targets
        desired_send_count = ctx.desired_send_count
        schedule_dt = self._resolve_codex_bridge_schedule_datetime(action)
        if schedule_dt is None:
            raise RuntimeError("telegram_scheduled_send requires a valid schedule time")
        schedule_text = self._format_codex_bridge_schedule_datetime(schedule_dt)
        caption = (
            self._truncate_codex_bridge_outbound_text(
                str(action.get("caption") or "").strip() or text_value,
                limit=CODEX_TG_CAPTION_LIMIT,
                safe_limit=CODEX_TG_CAPTION_SAFE_LIMIT,
            )
            or None
        )
        raw_items = list(action.get("data_items") or [])
        if not raw_items and payload_data:
            raw_items = [
                {
                    "data": payload_data,
                    "filename": action.get("filename")
                    or action.get("name")
                    or "scheduled_media",
                }
            ]
        successes = []
        partial_targets = []
        done_items = []
        failures = []
        uncertain = False
        target_goal = max(
            1,
            min(
                int(desired_send_count or len(send_targets) or 1),
                len(send_targets) or 1,
            ),
        )
        for send_target in send_targets or [target_peer]:
            if len(successes) >= target_goal:
                break
            try:
                if raw_items:
                    file_objects = []
                    for item in raw_items:
                        data = item.get("data") or b""
                        if not data:
                            continue
                        buffer = io.BytesIO(data)
                        buffer.name = self._sanitize_attachment_filename(
                            item.get("filename")
                            or item.get("name")
                            or "scheduled_media",
                            fallback="scheduled_media",
                        )
                        buffer.seek(0)
                        file_objects.append(buffer)
                    if not file_objects:
                        raise RuntimeError(
                            "telegram_scheduled_send has no prepared files"
                        )
                    send_payload = (
                        file_objects if len(file_objects) > 1 else file_objects[0]
                    )
                    kwargs = self._build_codex_telegram_file_kwargs(
                        file_objects[0].name if file_objects else "scheduled_media",
                        action,
                    )
                    await self.client.send_file(
                        send_target,
                        send_payload,
                        caption=caption,
                        reply_to=reply_to if send_target == target_peer else None,
                        schedule=schedule_dt,
                        **kwargs,
                    )
                    successes.append(send_target)
                    done_items.append(send_target)
                else:
                    chunk_list = [str(chunk) for chunk in (text_chunks or []) if str(chunk)]
                    if not chunk_list:
                        raise RuntimeError(self.strings["codex_tg_action_no_content"])
                    link_preview = (
                        bool(action.get("link_preview"))
                        if action.get("link_preview") is not None
                        else False
                    )
                    target_sent = 0
                    for idx, text_chunk in enumerate(chunk_list):
                        chunk_parse_mode = (
                            "html" if self._text_contains_telegram_html(text_chunk) else None
                        )
                        try:
                            await self.client.send_message(
                                send_target,
                                text_chunk,
                                reply_to=reply_to if (send_target == target_peer and idx == 0) else None,
                                parse_mode=chunk_parse_mode,
                                link_preview=link_preview,
                                schedule=schedule_dt,
                            )
                            target_sent += 1
                            done_items.append(
                                f"{send_target}#msg{idx + 1}" if len(chunk_list) > 1 else send_target
                            )
                        except Exception as exc:
                            is_uncertain = isinstance(exc, (asyncio.TimeoutError, ConnectionError, OSError))
                            if is_uncertain:
                                uncertain = True
                                reason = "outcome unknown (timeout/network) - check scheduled messages before retrying"
                            else:
                                reason = self._format_codex_bridge_send_error_reason(exc)
                            if len(chunk_list) > 1:
                                reason = f"msg {idx + 1}/{len(chunk_list)}: {reason}"
                            failures.append((send_target, reason))
                            break
                    if target_sent == len(chunk_list):
                        successes.append(send_target)
                    elif target_sent > 0:
                        partial_targets.append((send_target, target_sent, len(chunk_list)))
            except Exception as exc:
                if isinstance(exc, (asyncio.TimeoutError, ConnectionError, OSError)):
                    uncertain = True
                    reason = "outcome unknown (timeout/network) - check scheduled messages before retrying"
                else:
                    reason = self._format_codex_bridge_send_error_reason(exc)
                failures.append((send_target, reason))
        if not successes and not partial_targets:
            if uncertain:
                raise BridgeActionError(
                    "OUTCOME_UNKNOWN",
                    "telegram_scheduled_send interrupted - check scheduled messages before retrying",
                )
            reason = failures[0][1] if failures else "schedule failed"
            raise RuntimeError(f"telegram_scheduled_send failed: {reason}")
        shown_targets = successes + [peer for peer, _sent, _total in partial_targets]
        self._remember_codex_bridge_user(
            current_chat_id,
            shown_targets[0] if shown_targets else selected_send_peer or target_peer,
        )
        base_label = "• scheduled"
        if raw_items:
            details = self._build_codex_bridge_multi_send_result(
                base_label,
                shown_targets,
                source_peer=send_source_peer,
                sent_text=caption or "",
                filename=self._sanitize_attachment_filename(
                    action.get("filename")
                    or (raw_items[0].get("filename") if raw_items else "")
                    or "scheduled_media",
                    fallback="scheduled_media",
                ),
            )
        else:
            details = (
                self._build_codex_bridge_multi_send_result(
                    base_label,
                    shown_targets,
                    source_peer=send_source_peer,
                    sent_text=send_preview_text,
                )
                if len(shown_targets) > 1
                else self._build_codex_bridge_send_result(
                    base_label,
                    shown_targets[0],
                    source_peer=send_source_peer,
                    sent_text=send_preview_text,
                )
            )
            if len(text_chunks) > 1 and not partial_targets:
                details = (
                    f"{details}\n• msgs/recipient: <code>{len(text_chunks)}</code>"
                )
        if partial_targets:
            total_sent = sum(sent for _p, sent, _tot in partial_targets) + len(successes) * max(1, len(text_chunks))
            total_goal = sum(tot for _p, _s, tot in partial_targets) + len(successes) * max(1, len(text_chunks))
            details = f"{details}\n• Запланировано сообщений: <code>{total_sent}/{total_goal}</code>"
        details = f"{details}\n• Время отправки: <code>{utils.escape_html(schedule_text)}</code>"
        failure_summary = self._build_codex_bridge_send_failures_summary(failures)
        if failure_summary:
            details = f"{details}\n{failure_summary}"
        merged = self._merge_codex_bridge_result(user_summary, details)
        if uncertain:
            def _item_label(item):
                if isinstance(item, (int, str)):
                    return item
                with contextlib.suppress(Exception):
                    return get_peer_id(item)
                return str(getattr(item, "id", "") or item)[:80]

            return BridgeResult(
                merged,
                data={
                    "done": [_item_label(item) for item in done_items],
                    "failed": [{"item": _item_label(item), "reason": str(reason or "")[:300]} for item, reason in failures],
                },
                ok=False,
                status="unknown",
                effect="write",
                error={
                    "code": "OUTCOME_UNKNOWN",
                    "message": "Check scheduled messages before retrying - some requests may already be scheduled",
                },
            )
        return self._bridge_batch_result(merged, done=done_items, failures=failures)

    async def _tg_act_chat_interact(self, ctx) -> BridgeResult:
        action = ctx.action or {}
        peer = ctx.target_peer
        if peer is None:
            peer = await self._bridge_resolve_peer_arg(ctx, keys=("target", "peer", "chat"))
        if peer is None:
            peer = getattr(ctx, "current_chat_id", None)

        text = str(action.get("text") or action.get("message") or "").strip()
        reply_to = action.get("reply_to")
        wait_seconds = max(0, min(int(action.get("wait_seconds") or action.get("wait") or 0), 30))
        limit = max(1, min(int(action.get("limit") or 10), 30))

        sent_msg_obj = None
        sent_info = None

        if text:
            reply_to_id = getattr(ctx, "reply_to", None)
            if reply_to:
                if str(reply_to).lower() in ("reply", "true"):
                    reply_to_id = getattr(ctx, "reply_to", None)
                elif str(reply_to).lower() in ("current", "source"):
                    reply_to_id = getattr(ctx, "reply_to_source", None) or reply_to_id
                else:
                    with contextlib.suppress(Exception):
                        reply_to_id = int(reply_to)

            try:
                sent_msg_obj = await self.client.send_message(
                    peer,
                    text,
                    reply_to=reply_to_id,
                    parse_mode="html",
                )
                sent_info = {
                    "id": sent_msg_obj.id,
                    "text": getattr(sent_msg_obj, "text", "") or text,
                    "date": sent_msg_obj.date.isoformat() if getattr(sent_msg_obj, "date", None) else None,
                }
            except (asyncio.TimeoutError, ConnectionError, OSError):
                raise
            except Exception:
                try:
                    sent_msg_obj = await self.client.send_message(peer, text, reply_to=reply_to_id)
                    sent_info = {
                        "id": sent_msg_obj.id,
                        "text": getattr(sent_msg_obj, "text", "") or text,
                        "date": sent_msg_obj.date.isoformat() if getattr(sent_msg_obj, "date", None) else None,
                    }
                except Exception as exc:
                    raise BridgeActionError("SEND_FAILED", f"Не удалось отправить сообщение в чат: {exc}")

        topic_kw = (
            {"reply_to": int(ctx.topic_id)}
            if (getattr(ctx, "is_current_chat", False) and int(getattr(ctx, "topic_id", 0) or 0) > 1)
            else {}
        )

        if wait_seconds > 0:
            check_interval = 0.8
            slept = 0.0
            me_id = getattr(getattr(self, "me", None), "id", None)
            while slept < wait_seconds:
                chat_id_val = getattr(ctx, "current_chat_id", None)
                session = self._request_sessions.get(chat_id_val)
                if session and session.get("cancel_event") and session["cancel_event"].is_set():
                    break
                sleep_time = min(check_interval, wait_seconds - slept)
                await asyncio.sleep(sleep_time)
                slept += sleep_time
                if sent_msg_obj:
                    try:
                        latest_msgs = await asyncio.wait_for(self.client.get_messages(peer, limit=1, **topic_kw), timeout=1.5)
                        if latest_msgs and latest_msgs[0].id > sent_msg_obj.id:
                            latest = latest_msgs[0]
                            is_own = bool(latest.out) or (getattr(latest, "sender_id", None) == me_id)
                            if not is_own:
                                break
                    except Exception:
                        pass

        recent_messages = []
        new_messages = []
        try:
            msgs = await asyncio.wait_for(self.client.get_messages(peer, limit=limit, **topic_kw), timeout=20)
            me_id = getattr(getattr(self, "me", None), "id", None)
            for m in reversed(list(msgs or [])):
                sender = getattr(m, "sender", None)
                if sender is None and hasattr(m, "get_sender"):
                    with contextlib.suppress(Exception):
                        sender = await asyncio.wait_for(m.get_sender(), timeout=0.5)
                sender_name = get_display_name(sender) if sender else "Участник"
                s_id = getattr(sender, "id", None)
                m_text = getattr(m, "text", "") or getattr(m, "message", "") or ""
                if not m_text and (m.media or m.sticker):
                    m_text = "[Медиа/Стикер]"
                is_me = (s_id == me_id) or bool(m.out)
                item = {
                    "id": m.id,
                    "sender": sender_name,
                    "sender_id": s_id,
                    "is_self": is_me,
                    "text": clip_text(m_text, 2000),
                    "time": self._format_datetime_user_tz(m.date, "%H:%M:%S") if getattr(m, "date", None) else "",
                }
                recent_messages.append(item)
                if sent_msg_obj and m.id > sent_msg_obj.id and not is_me:
                    new_messages.append(item)
        except Exception as e:
            logger.warning(f"Error fetching messages in chat_interact: {e}")

        summary_lines = []
        if sent_info:
            summary_lines.append(f"✅ Отправлено в чат (msg_id={sent_info['id']}): \"{sent_info['text'][:120]}\"")
        if wait_seconds > 0:
            summary_lines.append(f"⏳ Ожидание ответов: {wait_seconds}с.")

        if new_messages:
            summary_lines.append(f"📩 Новые ответы от участников ({len(new_messages)}):")
            for nm in new_messages:
                t_str = f"[{nm['time']}] " if nm.get("time") else ""
                summary_lines.append(f"  • {t_str}[{nm['sender']}]: {nm['text']}")
        else:
            summary_lines.append(f"📋 Последние сообщения в чате ({len(recent_messages)}):")
            for rm in recent_messages[-5:]:
                who = "Я" if rm["is_self"] else rm["sender"]
                t_str = f"[{rm['time']}] " if rm.get("time") else ""
                summary_lines.append(f"  • {t_str}[{who}]: {rm['text']}")

        summary_lines.append(
            "\n💡 ИНСТРУКЦИЯ ДЛЯ ЧАТТИНГА:\n"
            "1. Чтобы продолжить живой диалог и ответить собеседникам, СНОВА верни действие session.chat.interact:\n"
            "   {\"action\": \"session.chat.interact\", \"target\": \"current_chat\", \"text\": \"твой ответ собеседникам\", \"reply_to\": id, \"wait_seconds\": 3}\n"
            "   Продолжай диалог столько шагов, сколько длится общение (до 6-8 шагов подряд)!\n"
            "2. ВАЖНО: Все фразы и прощания для участников чата отправляй ТОЛЬКО через session.chat.interact прямо в чат!\n"
            "3. Только когда в чат всё отправлено и беседа окончена, заверши работу обычным текстом (prose), написав в него краткий отчет владельцу («Пообщалась в чате, ответила на вопросы»)."
        )

        res_data = {
            "sent_message": sent_info,
            "new_messages": new_messages,
            "recent_messages": recent_messages,
        }
        return BridgeResult("\n".join(summary_lines), data=res_data, ok=True, effect="write" if text else "read")

    async def _tg_act_send(self, ctx) -> BridgeResult:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        request_text = ctx.request_text
        reply_to = ctx.reply_to
        target_peer = ctx.target_peer
        is_current_chat = ctx.is_current_chat
        text_value = ctx.text_value
        text_chunks = ctx.text_chunks
        send_preview_text = ctx.send_preview_text
        payload_data = ctx.payload_data
        send_source_peer = ctx.send_source_peer
        selected_send_peer = ctx.selected_send_peer
        send_targets = ctx.send_targets
        desired_send_count = ctx.desired_send_count
        repeat_count = self._resolve_codex_bridge_send_repeat_count(
            action, request_text
        )
        parallel_repeat = self._truthy(action.get("parallel_repeat"))
        if repeat_count > 1 and action.get("parallel_repeat") is None:
            parallel_repeat = True
        parallel_limit = self._resolve_codex_bridge_parallel_limit(action, repeat_count)
        if payload_data:
            filename = self._sanitize_attachment_filename(
                action.get("filename") or action.get("name") or "codex_media",
                fallback="codex_media",
            )
            max_bytes = int(self.config["bridge_max_file_mb"]) * 1024 * 1024
            if len(payload_data) > max_bytes:
                raise RuntimeError(
                    self.strings["codex_tg_action_file_too_big"].format(
                        utils.escape_html(filename),
                        round(len(payload_data) / (1024 * 1024), 2),
                        int(self.config["bridge_max_file_mb"]),
                    )
                )
            caption = (
                self._truncate_codex_bridge_outbound_text(
                    str(action.get("caption") or "").strip() or text_value,
                    limit=CODEX_TG_CAPTION_LIMIT,
                    safe_limit=CODEX_TG_CAPTION_SAFE_LIMIT,
                )
                or None
            )
            if len(send_targets) > 1:
                successes = []
                failures = []
                sent_total = 0
                target_goal = max(
                    1,
                    min(
                        int(desired_send_count or len(send_targets)), len(send_targets)
                    ),
                )
                selected_targets = list(send_targets[:target_goal])
                target_concurrency = max(1, min(parallel_limit, len(selected_targets)))
                per_target_parallel = (
                    max(1, parallel_limit // target_concurrency)
                    if parallel_repeat
                    else parallel_limit
                )
                semaphore = asyncio.Semaphore(target_concurrency)

                async def _send_file_target(send_target):
                    async with semaphore:
                        try:
                            sent_count, errors = (
                                await self._send_codex_bridge_file_payload_repeated(
                                    send_target,
                                    payload_data,
                                    filename,
                                    action,
                                    caption=caption,
                                    reply_to=reply_to if (is_current_chat and send_target == target_peer) else None,
                                    repeat_count=repeat_count,
                                    parallel_repeat=parallel_repeat,
                                    parallel_limit=per_target_parallel,
                                )
                            )
                            return send_target, sent_count, errors
                        except Exception as exc:
                            return (
                                send_target,
                                0,
                                [self._format_codex_bridge_send_error_reason(exc)],
                            )

                for send_target, sent_count, errors in await asyncio.gather(
                    *(
                        _send_file_target(send_target)
                        for send_target in selected_targets
                    )
                ):
                    if sent_count:
                        successes.append(send_target)
                        sent_total += sent_count
                    for error_text in errors:
                        failures.append((send_target, error_text))
                if not successes:
                    reason = failures[0][1] if failures else "send failed"
                    raise RuntimeError(
                        f"telegram_send failed for all selected targets: {reason}"
                    )
                self._remember_codex_bridge_user(
                    current_chat_id,
                    successes[0] if successes else selected_send_peer or target_peer,
                )
                details = self._build_codex_bridge_multi_send_result(
                    self.strings["codex_tg_action_sent_file"].format(
                        utils.escape_html(filename)
                    ),
                    successes,
                    source_peer=send_source_peer,
                    sent_text=caption or "",
                    filename=filename,
                )
                if repeat_count > 1:
                    details = f"{details}\n• repeat: <code>×{repeat_count}</code>\n• files sent: <code>{sent_total}</code>"
                    if parallel_repeat:
                        details = (
                            f"{details}\n• mode: <code>parallel:{parallel_limit}</code>"
                        )
                failure_summary = self._build_codex_bridge_send_failures_summary(
                    failures
                )
                if failure_summary:
                    details = f"{details}\n{failure_summary}"
                return BridgeResult(details, data={"sent_batches": sent_total, "recipients": [int(get_peer_id(peer)) for peer in successes], "errors": [str(error) for _, error in failures]}, ok=not failures, status="partial" if failures else "success", effect="write")
            sent_count, errors = await self._send_codex_bridge_file_payload_repeated(
                target_peer,
                payload_data,
                filename,
                action,
                caption=caption,
                reply_to=reply_to,
                repeat_count=repeat_count,
                parallel_repeat=parallel_repeat,
                parallel_limit=parallel_limit,
            )
            if sent_count < 1:
                reason = errors[0] if errors else "send failed"
                raise RuntimeError(f"telegram_send failed: {reason}")
            details = self._build_codex_bridge_send_result(
                self.strings["codex_tg_action_sent_file"].format(
                    utils.escape_html(filename)
                ),
                target_peer,
                source_peer=send_source_peer,
                sent_text=caption or "",
                filename=filename,
            )
            if repeat_count > 1:
                details = f"{details}\n• repeat: <code>×{repeat_count}</code>\n• files sent: <code>{sent_count}</code>"
                if parallel_repeat:
                    details = (
                        f"{details}\n• mode: <code>parallel:{parallel_limit}</code>"
                    )
            if errors:
                details = f"{details}\n• partial errors: <code>{utils.escape_html('; '.join(errors[:3])[:240])}</code>"
            return BridgeResult(details, data={"sent_batches": sent_count, "recipients": [int(get_peer_id(target_peer))], "errors": list(errors)}, ok=not errors, status="partial" if errors else "success", effect="write")
        if not text_chunks:
            raise BridgeActionError("INVALID_ARGUMENT", "telegram_send requires text/texts or a prepared file")
        if len(send_targets) > 1:
            successes = []
            failures = []
            sent_total = 0
            target_goal = max(
                1, min(int(desired_send_count or len(send_targets)), len(send_targets))
            )
            selected_targets = list(send_targets[:target_goal])
            target_concurrency = max(1, min(parallel_limit, len(selected_targets)))
            per_target_parallel = (
                max(1, parallel_limit // target_concurrency)
                if parallel_repeat
                else parallel_limit
            )
            semaphore = asyncio.Semaphore(target_concurrency)

            async def _send_text_target(send_target):
                async with semaphore:
                    try:
                        sent_count, errors = (
                            await self._send_codex_bridge_text_chunks_repeated(
                                send_target,
                                text_chunks,
                                reply_to=reply_to if (is_current_chat and send_target == target_peer) else None,
                                repeat_count=repeat_count,
                                parallel_repeat=parallel_repeat,
                                parallel_limit=per_target_parallel,
                                link_preview=False,
                            )
                        )
                        return send_target, sent_count, errors
                    except Exception as exc:
                        return (
                            send_target,
                            0,
                            [self._format_codex_bridge_send_error_reason(exc)],
                        )

            for send_target, sent_count, errors in await asyncio.gather(
                *(_send_text_target(send_target) for send_target in selected_targets)
            ):
                if sent_count:
                    successes.append(send_target)
                    sent_total += sent_count
                for error_text in errors:
                    failures.append((send_target, error_text))
            if not successes:
                reason = failures[0][1] if failures else "send failed"
                raise RuntimeError(
                    f"telegram_send failed for all selected targets: {reason}"
                )
            details = self._build_codex_bridge_multi_send_result(
                self.strings["codex_tg_action_sent_text"],
                successes,
                source_peer=send_source_peer,
                sent_text=send_preview_text,
            )
            if len(text_chunks) > 1:
                details = (
                    f"{details}\n• msgs/recipient: <code>{len(text_chunks)}</code>"
                )
            if repeat_count > 1:
                details = f"{details}\n• repeat: <code>×{repeat_count}</code>\n• msgs sent: <code>{sent_total * max(1, len(text_chunks))}</code>"
                if parallel_repeat:
                    details = (
                        f"{details}\n• mode: <code>parallel:{parallel_limit}</code>"
                    )
            failure_summary = self._build_codex_bridge_send_failures_summary(failures)
            if failure_summary:
                details = f"{details}\n{failure_summary}"
            self._remember_codex_bridge_user(
                current_chat_id,
                successes[0] if successes else selected_send_peer or target_peer,
            )
            return BridgeResult(details, data={"sent_batches": sent_total, "recipients": [int(get_peer_id(peer)) for peer in successes], "errors": [str(error) for _, error in failures]}, ok=not failures, status="partial" if failures else "success", effect="write")
        sent_count, errors = await self._send_codex_bridge_text_chunks_repeated(
            target_peer,
            text_chunks,
            reply_to=reply_to,
            repeat_count=repeat_count,
            parallel_repeat=parallel_repeat,
            parallel_limit=parallel_limit,
            link_preview=False,
        )
        if sent_count < 1:
            reason = errors[0] if errors else "send failed"
            raise RuntimeError(f"telegram_send failed: {reason}")
        details = self._build_codex_bridge_send_result(
            self.strings["codex_tg_action_sent_text"],
            target_peer,
            source_peer=send_source_peer,
            sent_text=send_preview_text,
        )
        if len(text_chunks) > 1:
            details = f"{details}\n• msgs: <code>{len(text_chunks)}</code>"
        if repeat_count > 1:
            details = f"{details}\n• repeat: <code>×{repeat_count}</code>\n• msgs sent: <code>{sent_count * max(1, len(text_chunks))}</code>"
            if parallel_repeat:
                details = f"{details}\n• mode: <code>parallel:{parallel_limit}</code>"
        if errors:
            details = f"{details}\n• partial errors: <code>{utils.escape_html('; '.join(errors[:3])[:240])}</code>"
        self._remember_codex_bridge_user(
            current_chat_id, selected_send_peer or target_peer
        )
        return BridgeResult(details, data={"sent_batches": sent_count, "recipients": [int(get_peer_id(target_peer))], "errors": list(errors)}, ok=not errors, status="partial" if errors else "success", effect="write")

    async def _tg_act_found_module_send(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        target_peer = ctx.target_peer
        reply_to = ctx.reply_to
        details = await self._send_codex_bridge_last_module_file(
            current_chat_id,
            target_peer,
            reply_to=reply_to,
        )
        return details

    async def _tg_act_message_forward(self, ctx) -> BridgeResult:
        action = ctx.action
        source = self._build_codex_message_source_action(action, prefer_existing_target=False)
        matches, explicit_ids = await self._collect_codex_batch_message_targets(
            ctx.current_chat_id, source,
            reply_to_source=ctx.reply_to_source if source.get("reply_to_source") else None,
            reply_user_ref=ctx.reply_user_ref, default_limit=10,
        )
        if not matches:
            return BridgeResult("<b>Пересылка:</b> сообщения не найдены", ok=False, effect="write",
                                data={"forwarded": [], "forwarded_count": 0},
                                error={"code": "NO_MATCHES", "message": "No source messages found"})
        total = self._resolve_codex_batch_action_total(action, len(matches), default_all_if_multiple=explicit_ids)
        selected = matches[:total]
        await self._bridge_check_resend_whole(selected)
        grouped = {}
        for item in selected:
            key = int(get_peer_id(item["peer"]))
            grouped.setdefault(key, {"peer": item["peer"], "ids": []})["ids"].append(int(item["message"].id))
        forwarded, errors = [], []
        if explicit_ids and action.get("message_ids"):
            found_ids = {int(item["message"].id) for item in matches}
            missing_ids = sorted(set(action["message_ids"]) - found_ids)
            if missing_ids:
                errors.append({"source_target": source.get("target"), "message_ids": missing_ids,
                               "code": "MESSAGE_NOT_FOUND", "message": "Some requested source messages were not found"})
        destination = int(get_peer_id(ctx.target_peer))
        for source_id, group in grouped.items():
            ids = sorted(set(group["ids"]))
            try:
                sent = await asyncio.wait_for(self.client.forward_messages(
                    ctx.target_peer, ids, from_peer=group["peer"],
                    silent=bool(action.get("silent", False)),
                    drop_author=bool(action.get("drop_author", False)),
                    drop_media_captions=bool(action.get("drop_media_captions", False)),
                ), timeout=120)
                sent = list(sent) if isinstance(sent, (list, tuple)) else [sent]
                for index, msg in enumerate(sent):
                    if not getattr(msg, "id", None):
                        continue
                    forwarded.append({"source_chat_id": source_id,
                                      "source_message_id": ids[index] if len(sent) == len(ids) else None,
                                      "chat_id": destination, "message_id": int(msg.id)})
                if sum(bool(getattr(msg, "id", None)) for msg in sent) != len(ids):
                    errors.append({"source_chat_id": source_id, "message_ids": ids,
                                   "code": "INCOMPLETE_RECEIPTS", "message": "Telegram did not return a receipt for every requested message; inspect destination before retrying"})
            except Exception as exc:
                code = "OUTCOME_UNKNOWN" if isinstance(exc, (asyncio.TimeoutError, ConnectionError, OSError)) else type(exc).__name__
                errors.append({"source_chat_id": source_id, "message_ids": ids, "code": code, "message": str(exc)[:300]})
        data = {"forwarded": forwarded, "forwarded_count": len(forwarded), "errors": errors}
        unknown = any(item["code"] in {"OUTCOME_UNKNOWN", "INCOMPLETE_RECEIPTS"} for item in errors)
        status = "partial" if forwarded and errors else "unknown" if unknown else None
        return BridgeResult(f"<b>Переслано:</b> {len(forwarded)}", data=data, ok=not errors,
                            status=status, effect="write",
                            error={"code": "OUTCOME_UNKNOWN" if unknown else "FORWARD_FAILED", "message": "Inspect completed receipts and per-source errors; do not repeat the whole batch"} if errors else None)

    async def _tg_act_message_copy(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source
        reply_to = ctx.reply_to
        target_peer = ctx.target_peer
        search_action = self._build_codex_message_source_action(
            action,
            prefer_existing_target=False,
        )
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
            self._bridge_raise_no_matches("copy", action)
        copy_total = self._resolve_codex_batch_action_total(
            action,
            len(matches),
            default_all_if_multiple=explicit_ids,
        )
        selected_matches = list(reversed(matches[:copy_total]))
        await self._bridge_check_resend_whole(selected_matches)
        for index, item in enumerate(selected_matches):
            await self._copy_codex_bridge_message(
                target_peer,
                item["message"],
                reply_to=reply_to if index == 0 else None,
            )
        lines = [
            "• copied",
            f"• copied count: <code>{len(selected_matches)}</code>",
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
            lines.append(f"• +copied: <code>{len(selected_matches) - 10}</code>")
        return self._merge_codex_bridge_result(user_summary, "\n".join(lines))

    async def _tg_act_mentions_send(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        reply_user_ref = ctx.reply_user_ref
        reply_to = ctx.reply_to
        target_peer = ctx.target_peer
        text_value = ctx.text_value

        repeat_count = action.get("count", action.get("repeat", action.get("times")))
        if repeat_count is None:
            prompt_count = self._extract_codex_bridge_repeat_count(ctx.request_text)
            if prompt_count >= 2:
                repeat_count = prompt_count
        if repeat_count is not None:
            try:
                repeat_count = max(1, min(int(repeat_count), 200))
            except (TypeError, ValueError):
                repeat_count = 1
        else:
            repeat_count = 1
        use_separate = bool(action.get("separate_messages"))
        if repeat_count > 1 and not use_separate:
            use_separate = True

        mention_users = []
        mention_source_peer = None
        if list(action.get("users") or []):
            mention_users = await self._resolve_codex_bridge_users(
                action.get("users") or [],
                target=target_peer,
                limit=CODEX_TG_BATCH_ACTION_MAX_MATCHES,
                reply_user_ref=reply_user_ref,
            )
        elif str(action.get("user") or "").strip():
            user_entity = await self._resolve_codex_bridge_user(
                action.get("user"),
                target=target_peer,
                reply_user_ref=reply_user_ref,
            )
            mention_users = [user_entity]
        elif bool(action.get("reply_to_source")) and reply_user_ref:
            user_entity = await self._resolve_codex_bridge_user(
                "reply_user",
                target=target_peer,
                reply_user_ref=reply_user_ref,
            )
            mention_users = [user_entity]
        else:
            source_ref = (
                str(
                    action.get("pick_user_from")
                    or action.get("target")
                    or "current_chat"
                ).strip()
                or "current_chat"
            )
            mention_source_peer, _source_label, _ = (
                await self._resolve_codex_telegram_target(
                    current_chat_id,
                    source_ref,
                    reply_user_ref=reply_user_ref,
                )
            )
            if bool(action.get("admins_only")):
                admin_candidates, mention_source_peer = (
                    await self._collect_codex_bridge_admin_candidates(
                        mention_source_peer,
                        include_bots=bool(action.get("include_bots")),
                        include_self=bool(action.get("include_self")),
                        limit=action.get("limit") or 200,
                    )
                )
                mention_users, _desired_count = self._select_codex_bridge_candidates(
                    admin_candidates,
                    strategy=action.get("pick_strategy") or "random",
                    desired_count=action.get("batch_count"),
                    min_count=action.get("batch_min"),
                    max_count=action.get("batch_max"),
                    all_matches=bool(action.get("batch_all")),
                    hard_cap=max(1, min(int(action.get("limit") or 200), 200)),
                )
            else:
                mention_users, _candidate_count, mention_source_peer, _desired_count = (
                    await self._pick_codex_bridge_participants(
                        mention_source_peer,
                        strategy=action.get("pick_strategy") or "random",
                        include_bots=bool(action.get("include_bots")),
                        include_self=bool(action.get("include_self")),
                        limit=action.get("participant_limit")
                        or action.get("limit")
                        or 200,
                        desired_count=action.get("batch_count"),
                        min_count=action.get("batch_min"),
                        max_count=action.get("batch_max"),
                        all_matches=bool(action.get("batch_all")),
                        hard_cap=max(1, min(int(action.get("limit") or 200), 200)),
                    )
                )

        mention_users = [
            user for user in mention_users if isinstance(user, tg_types.User)
        ]
        if not mention_users:
            raise RuntimeError("No users selected for mentions")

        total_sent = 0
        if use_separate and repeat_count > 1:
            mention_html = self._build_codex_bridge_user_mention_html(mention_users[0])
            prefix = utils.escape_html(str(text_value or "").strip())
            single_msg = f"{mention_html}\n{prefix}" if prefix else mention_html
            for idx in range(repeat_count):
                await self.client.send_message(
                    target_peer,
                    single_msg,
                    reply_to=reply_to if idx == 0 else None,
                    parse_mode="html",
                    link_preview=False,
                )
                total_sent += 1
        elif repeat_count > 1:
            expanded_users = mention_users * repeat_count
            mention_messages = self._build_codex_bridge_mentions_messages(
                expanded_users,
                text=text_value,
                separate_messages=False,
            )
            for idx, mention_message in enumerate(mention_messages):
                await self.client.send_message(
                    target_peer,
                    mention_message,
                    reply_to=reply_to if idx == 0 else None,
                    parse_mode="html",
                    link_preview=False,
                )
            total_sent = len(mention_messages)
        else:
            mention_messages = self._build_codex_bridge_mentions_messages(
                mention_users,
                text=text_value,
                separate_messages=use_separate,
            )
            if not mention_messages:
                raise RuntimeError(self.strings["codex_tg_action_no_content"])
            for idx, mention_message in enumerate(mention_messages):
                await self.client.send_message(
                    target_peer,
                    mention_message,
                    reply_to=reply_to if idx == 0 else None,
                    parse_mode="html",
                    link_preview=False,
                )
            total_sent = len(mention_messages)

        self._remember_codex_bridge_user(current_chat_id, mention_users[0])
        self._remember_codex_bridge_user_batch(
            current_chat_id, mention_users, state_prefix="last_mentioned_users"
        )
        details = self._build_codex_bridge_multi_user_result(
            "• mentioned admins" if bool(action.get("admins_only")) else "• mentioned",
            mention_users,
            source_peer=mention_source_peer or target_peer,
        )
        mention_total = len(mention_users) * repeat_count
        details += f"\n• mentions: <code>{mention_total}</code>"
        if total_sent > 1:
            details += f"\n• msgs: <code>{total_sent}</code>"
        if use_separate:
            details += "\n• mode: <code>separate</code>"
        if repeat_count > 1:
            details += f"\n• repeat: <code>×{repeat_count}</code>"
        preview = self._format_codex_bridge_text_preview(text_value)
        if preview:
            details += f"\n• text: {preview}"
        return self._merge_codex_bridge_result(user_summary, details)

    async def _tg_act_media_group_send(self, ctx) -> str:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        user_summary = ctx.user_summary
        request_text = ctx.request_text
        reply_to = ctx.reply_to
        target_peer = ctx.target_peer
        repeat_count = self._resolve_codex_bridge_send_repeat_count(
            action, request_text
        )
        parallel_repeat = self._truthy(action.get("parallel_repeat"))
        if repeat_count > 1 and action.get("parallel_repeat") is None:
            parallel_repeat = True
        parallel_limit = self._resolve_codex_bridge_parallel_limit(action, repeat_count)

        async def _send_one(_index: int):
            return await self._send_codex_bridge_media_group(
                target_peer,
                action,
                reply_to=reply_to if _index == 0 else None,
            )

        sent_groups, errors = await self._run_codex_bridge_repeat_tasks(
            repeat_count,
            _send_one,
            parallel=parallel_repeat,
            parallel_limit=parallel_limit,
        )
        if sent_groups < 1:
            reason = errors[0] if errors else "send failed"
            raise RuntimeError(f"telegram_media_group_send failed: {reason}")
        sent_count = len(action.get("data_items") or action.get("paths") or []) or 1
        self._remember_codex_bridge_user(current_chat_id, target_peer)
        details = (
            "• media sent\n"
            f"• {self._format_codex_bridge_brief_entity(target_peer)}\n"
            f"• files: <code>{sent_count}</code>"
        )
        if repeat_count > 1:
            details = f"{details}\n• repeat: <code>×{repeat_count}</code>\n• groups sent: <code>{sent_groups}</code>"
            if parallel_repeat:
                details = f"{details}\n• mode: <code>parallel:{parallel_limit}</code>"
        if errors:
            details = f"{details}\n• partial errors: <code>{utils.escape_html('; '.join(errors[:3])[:240])}</code>"
        return self._merge_codex_bridge_result(user_summary, details)

    async def _tg_act_message_edit(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        target_peer = ctx.target_peer
        if target_peer is None:
            raise RuntimeError("telegram_message_edit requires a target peer")
        message_ids = list(action.get("message_ids") or [])
        if not message_ids and action.get("message_id"):
            message_ids = [action.get("message_id")]
        if not message_ids:
            raise RuntimeError("telegram_message_edit requires non-empty message_ids")
        message_id = int(message_ids[0])
        raw_edit_text = str(action.get("text") or action.get("caption") or "").strip()
        if not raw_edit_text:
            raise RuntimeError(
                "telegram_message_edit requires non-empty text or caption"
            )
        if str(action.get("text") or "").strip():
            new_text = self._truncate_codex_bridge_outbound_text(raw_edit_text)
        else:
            new_text = self._truncate_codex_bridge_outbound_text(
                raw_edit_text,
                limit=CODEX_TG_CAPTION_LIMIT,
                safe_limit=CODEX_TG_CAPTION_SAFE_LIMIT,
            )
        await self.client.edit_message(
            target_peer,
            message_id,
            new_text,
            parse_mode=None,
            link_preview=(
                bool(action.get("link_preview"))
                if action.get("link_preview") is not None
                else False
            ),
        )
        details = (
            "• edited\n"
            f"• {self._format_codex_bridge_brief_entity(target_peer)}\n"
            f"• Message ID: <code>{message_id}</code>"
        )
        preview = self._format_codex_bridge_text_preview(new_text, limit=160)
        if preview:
            details += f"\n• text: {preview}"
        return self._merge_codex_bridge_result(user_summary, details)

    async def _tg_act_poll(self, ctx) -> str:
        action = ctx.action
        user_summary = ctx.user_summary
        reply_to = ctx.reply_to
        target_peer = ctx.target_peer
        options = [
            str(option).strip()[:100]
            for option in (action.get("options") or [])
            if str(option).strip()
        ][:10]
        if len(options) < 2:
            raise BridgeActionError("POLL_OPTIONS", "A poll needs at least 2 options.")
        poll_answers = [
            tg_types.PollAnswer(text=self._bridge_poll_text_in(option), option=str(index + 1).encode("utf-8"))
            for index, option in enumerate(options)
        ]
        quiz = bool(action.get("quiz"))
        poll = self._bridge_new_poll(
            id=0,
            question=self._bridge_poll_text_in(str(action.get("question") or "")[:255]),
            answers=poll_answers,
            public_voters=not bool(action.get("anonymous", True)),
            multiple_choice=bool(action.get("multiple_choice")) and not quiz,
            quiz=quiz,
        )
        media_kwargs = {"poll": poll}
        if quiz:
            try:
                correct = int(action.get("correct_option"))
            except (TypeError, ValueError):
                correct = -1
            if not 0 <= correct < len(poll_answers):
                raise BridgeActionError(
                    "POLL_QUIZ_ANSWER", "A quiz needs correct_option: the index (from 0) of the right answer."
                )
            hint = ""
            with contextlib.suppress(TypeError, ValueError, KeyError):
                hint = str(inspect.signature(tg_types.InputMediaPoll.__init__).parameters["correct_answers"].annotation)
            media_kwargs["correct_answers"] = [correct] if "int" in hint else [poll_answers[correct].option]
        media = tg_types.InputMediaPoll(**media_kwargs)
        poll_explanation = self._truncate_codex_bridge_outbound_text(
            str(action.get("explanation") or "").strip()
        )
        await self.client.send_message(
            target_peer,
            message=poll_explanation or "",
            file=media,
            reply_to=reply_to,
        )
        return user_summary or self.strings["codex_tg_action_done"].format("poll")

    async def _tg_act_poll_stop(self, ctx) -> str:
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
            default_limit=5,
        )
        if not matches:
            self._bridge_raise_no_matches("poll_stop", action)
        stop_total = self._resolve_codex_batch_action_total(
            action,
            len(matches),
            default_all_if_multiple=explicit_ids,
        )
        selected_matches = matches[:stop_total]
        stopped = []
        failures = []
        request_cls = getattr(tl_functions.messages, "EditMessageRequest", None)
        if request_cls is None:
            raise RuntimeError("poll stop is not supported by this Telegram client")
        for item in selected_matches:
            message_id = int(getattr(item["message"], "id", 0) or 0)
            try:
                media = self._build_codex_closed_poll_media(item["message"])
                await self._call_codex_tl_request(
                    request_cls,
                    peer=item["peer"],
                    id=message_id,
                    media=media,
                )
                stopped.append(item)
            except Exception as exc:
                failures.append(
                    (item, self._format_codex_bridge_send_error_reason(exc))
                )
        if not stopped:
            reason = failures[0][1] if failures else "poll stop failed"
            raise RuntimeError(f"telegram_poll_stop failed: {reason}")
        lines = [
            "• poll stopped",
            f"• Polls stopped: <code>{len(stopped)}</code>",
        ]
        for item in stopped[:10]:
            peer_title = utils.escape_html(
                get_display_name(item["peer"]) or str(int(get_peer_id(item["peer"])))
            )
            message_id = int(getattr(item["message"], "id", 0) or 0)
            lines.append(f"• <b>{peer_title}</b> · <code>{message_id}</code>")
        if len(stopped) > 10:
            lines.append(f"• +polls stopped: <code>{len(stopped) - 10}</code>")
        if failures:
            for item, reason in failures[:5]:
                peer_title = utils.escape_html(
                    get_display_name(item["peer"])
                    or str(int(get_peer_id(item["peer"])))
                )
                message_id = int(getattr(item["message"], "id", 0) or 0)
                lines.append(
                    f"• Error: <b>{peer_title}</b> · <code>{message_id}</code> · <code>{utils.escape_html(reason)}</code>"
                )
        missing = self._bridge_missing_ids(action, matches)
        if missing:
            lines.append("• Not found: " + ", ".join(f"<code>{mid}</code>" for mid, _ in missing[:10]))
        return self._bridge_batch_result(
            self._merge_codex_bridge_result(user_summary, "\n".join(lines)),
            done=[int(getattr(item["message"], "id", 0) or 0) for item in stopped],
            failures=[(int(getattr(item["message"], "id", 0) or 0), reason) for item, reason in failures] + missing,
        )

    async def _tg_act_typing_send(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_typing_send requires a target peer")
        action_type = (
            str(action.get("typing_action") or action.get("action_type") or "typing")
            .strip()
            .lower()
        )
        valid_actions = {
            "typing",
            "cancel",
            "record-audio",
            "record-voice",
            "record-video",
            "record-round",
            "upload-audio",
            "upload-voice",
            "upload-document",
            "upload-photo",
            "upload-video",
            "upload-round",
            "game",
            "location",
            "contact",
        }
        if action_type not in valid_actions:
            action_type = "typing"
        try:
            duration = int(action.get("duration") or 5)
        except (TypeError, ValueError):
            duration = 5
        duration = max(1, min(duration, 30))
        action_ctx = self.client.action(target_peer, action_type)
        async with action_ctx:
            await asyncio.sleep(duration)
        tech = (
            f"• action: <code>{utils.escape_html(action_type)}</code>\n"
            f"• duration: <code>{duration}s</code>"
        )
        fallback = self.strings["codex_tg_action_done"].format(
            f"typing_send:{action_type}"
        )
        return self._merge_codex_bridge_result(user_summary, tech) or fallback

    async def _tg_act_poll_vote(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_poll_vote requires a target peer")
        message_id = action.get("message_id")
        if message_id is None:
            ids = list(action.get("message_ids") or [])
            if not ids:
                raise RuntimeError(
                    "telegram_poll_vote requires message_id or message_ids"
                )
            message_id = ids[0]
        try:
            message_id = int(message_id)
        except (TypeError, ValueError):
            raise RuntimeError("telegram_poll_vote message_id must be an integer")
        raw_options = action.get("options")
        if raw_options is None:
            raw_options = action.get("option")
        if raw_options is None:
            raise RuntimeError(
                "telegram_poll_vote requires options (list of indices or answer bytes)"
            )
        if not isinstance(raw_options, (list, tuple)):
            raw_options = [raw_options]
        if not raw_options:
            raise RuntimeError("telegram_poll_vote options must not be empty")
        answers = []
        with contextlib.suppress(Exception):
            poll_msg = await self.client.get_messages(target_peer, ids=message_id)
            answers = list(getattr(getattr(getattr(poll_msg, "media", None), "poll", None), "answers", None) or [])

        def _answer_text(answer) -> str:
            text = getattr(answer, "text", "")
            return str(getattr(text, "text", text) or "").strip()

        encoded = []
        for opt in raw_options:
            if isinstance(opt, bytes):
                encoded.append(opt)
            elif isinstance(opt, bool):
                raise RuntimeError("telegram_poll_vote option cannot be boolean")
            elif isinstance(opt, int):
                if answers:
                    if not 0 <= opt < len(answers):
                        raise RuntimeError(f"telegram_poll_vote: the poll has answers 0..{len(answers) - 1}, not {opt}")
                    encoded.append(answers[opt].option)
                else:
                    encoded.append(str(opt + 1).encode("utf-8"))
            else:
                wanted = str(opt).strip()
                match = [a.option for a in answers if _answer_text(a).casefold() == wanted.casefold()]
                encoded.append(match[0] if match else wanted.encode("utf-8"))
        request_cls = getattr(tl_functions.messages, "SendVoteRequest", None)
        if request_cls is None:
            raise RuntimeError("SendVoteRequest unavailable on this client")
        await self.client(
            request_cls(peer=target_peer, msg_id=message_id, options=encoded)
        )
        tech = (
            f"• message_id: <code>{message_id}</code>\n"
            f"• options: <code>{len(encoded)}</code>"
        )
        fallback = self.strings["codex_tg_action_done"].format(
            f"poll_vote:{message_id}"
        )
        return self._merge_codex_bridge_result(user_summary, tech) or fallback

    async def _tg_act_bot_start(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_bot_start requires a target peer")
        start_param = str(
            action.get("start_param") or action.get("param") or ""
        ).strip()
        if start_param:
            command_text = f"/start {start_param}"
        else:
            command_text = "/start"
        await self.client.send_message(
            target_peer,
            command_text,
            reply_to=ctx.reply_to,
            parse_mode=None,
            link_preview=False,
        )
        self._remember_codex_bridge_user(ctx.current_chat_id, target_peer)
        tech = f"• bot_start: <code>{utils.escape_html(command_text)}</code>"
        fallback = self.strings["codex_tg_action_done"].format("bot_start")
        return self._merge_codex_bridge_result(user_summary, tech) or fallback

    async def _tg_act_location_send(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_location_send requires a target peer")
        try:
            lat = float(action.get("latitude", action.get("lat")))
            lon = float(action.get("longitude", action.get("lon", action.get("lng"))))
        except (TypeError, ValueError):
            raise RuntimeError("telegram_location_send requires latitude and longitude")
        if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lon <= 180.0):
            raise RuntimeError("latitude/longitude out of range")
        point_cls = getattr(tg_types, "InputGeoPoint", None)
        media_cls = getattr(tg_types, "InputMediaGeoPoint", None)
        if point_cls is None or media_cls is None:
            raise RuntimeError("location media types unavailable on this client")
        accuracy = action.get("accuracy_radius") or action.get("accuracy")
        point_kwargs = {"lat": lat, "long": lon}
        if accuracy is not None:
            with contextlib.suppress(Exception):
                point_kwargs["accuracy_radius"] = int(accuracy)
        media = media_cls(geo_point=point_cls(**point_kwargs))
        await self.client.send_file(
            target_peer, media, caption=ctx.text_value or None, reply_to=ctx.reply_to
        )
        self._remember_codex_bridge_user(ctx.current_chat_id, target_peer)
        tech = (
            f"• location: <code>{lat:.6f}, {lon:.6f}</code>\n"
            f"• {self._format_codex_bridge_brief_entity(target_peer)}"
        )
        fallback = self.strings["codex_tg_action_done"].format("location_send")
        return self._merge_codex_bridge_result(user_summary, tech) or fallback

    async def _tg_act_venue_send(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_venue_send requires a target peer")
        try:
            lat = float(action.get("latitude", action.get("lat")))
            lon = float(action.get("longitude", action.get("lon", action.get("lng"))))
        except (TypeError, ValueError):
            raise RuntimeError("telegram_venue_send requires latitude and longitude")
        title = str(action.get("title") or "").strip()
        address = str(action.get("address") or "").strip()
        if not title or not address:
            raise RuntimeError("telegram_venue_send requires title and address")
        provider = str(action.get("provider") or "").strip()
        venue_id = str(action.get("venue_id") or "").strip()
        venue_type = str(action.get("venue_type") or "").strip()
        point_cls = getattr(tg_types, "InputGeoPoint", None)
        media_cls = getattr(tg_types, "InputMediaVenue", None)
        if point_cls is None or media_cls is None:
            raise RuntimeError("venue media types unavailable on this client")
        media = media_cls(
            geo_point=point_cls(lat=lat, long=lon),
            title=title[:64],
            address=address[:128],
            provider=provider,
            venue_id=venue_id,
            venue_type=venue_type,
        )
        await self.client.send_file(target_peer, media, reply_to=ctx.reply_to)
        self._remember_codex_bridge_user(ctx.current_chat_id, target_peer)
        tech = (
            f"• venue: <b>{utils.escape_html(title[:64])}</b>\n"
            f"• address: <code>{utils.escape_html(address[:128])}</code>\n"
            f"• location: <code>{lat:.6f}, {lon:.6f}</code>"
        )
        fallback = self.strings["codex_tg_action_done"].format("venue_send")
        return self._merge_codex_bridge_result(user_summary, tech) or fallback

    async def _tg_act_contact_send(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_contact_send requires a target peer")
        phone = str(action.get("phone") or "").strip()
        first_name = str(action.get("first_name") or action.get("name") or "").strip()
        last_name = str(action.get("last_name") or "").strip()
        vcard = str(action.get("vcard") or "").strip()
        if not phone or not first_name:
            raise RuntimeError("telegram_contact_send requires phone and first_name")
        media_cls = getattr(tg_types, "InputMediaContact", None)
        if media_cls is None:
            raise RuntimeError("contact media type unavailable on this client")
        media = media_cls(
            phone_number=phone,
            first_name=first_name[:64],
            last_name=last_name[:64],
            vcard=vcard[:2048],
        )
        await self.client.send_file(target_peer, media, reply_to=ctx.reply_to)
        self._remember_codex_bridge_user(ctx.current_chat_id, target_peer)
        display_name = f"{first_name} {last_name}".strip()
        tech = (
            f"• contact: <b>{utils.escape_html(display_name)}</b>\n"
            f"• phone: <code>{utils.escape_html(phone)}</code>"
        )
        fallback = self.strings["codex_tg_action_done"].format("contact_send")
        return self._merge_codex_bridge_result(user_summary, tech) or fallback

    async def _tg_act_dice_send(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_dice_send requires a target peer")
        emoji = str(action.get("emoji") or action.get("dice") or "🎲").strip()
        valid_dice = {"🎲", "🎯", "🏀", "⚽", "🎰", "🎳"}
        if emoji not in valid_dice:
            emoji = "🎲"
        media_cls = getattr(tg_types, "InputMediaDice", None)
        if media_cls is None:
            raise RuntimeError("dice media type unavailable on this client")
        media = media_cls(emoticon=emoji)
        sent_message = await self.client.send_file(
            target_peer, media, reply_to=ctx.reply_to
        )
        self._remember_codex_bridge_user(ctx.current_chat_id, target_peer)
        value = None
        with contextlib.suppress(Exception):
            dice_obj = getattr(getattr(sent_message, "media", None), "value", None)
            if dice_obj is None:
                dice_obj = getattr(getattr(sent_message, "dice", None), "value", None)
            if dice_obj is not None:
                value = int(dice_obj)
        tech_lines = [f"• dice: <code>{utils.escape_html(emoji)}</code>"]
        if value is not None:
            tech_lines.append(f"• rolled: <code>{value}</code>")
        fallback = self.strings["codex_tg_action_done"].format(f"dice_send:{emoji}")
        return (
            self._merge_codex_bridge_result(user_summary, "\n".join(tech_lines))
            or fallback
        )

    async def _tg_act_sticker_send(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_sticker_send requires a target peer")
        sticker_ref = str(
            action.get("sticker")
            or action.get("file_id")
            or action.get("document_id")
            or action.get("emoji_id")
            or ""
        ).strip()
        emoji_query = str(action.get("emoji") or "").strip()
        if not sticker_ref and not emoji_query:
            raise RuntimeError(
                "telegram_sticker_send requires sticker file_id/document_id or emoji"
            )
        file_arg = None
        if sticker_ref.lstrip("-").isdigit():
            sticker_id = int(sticker_ref)
            file_arg = await self._find_codex_bridge_sticker_document(
                document_id=sticker_id
            )
            if file_arg is None:
                raise RuntimeError(
                    "telegram_sticker_send could not resolve numeric document_id; "
                    "send a sticker file/path/URL or use an emoji from recent/faved stickers"
                )
        if file_arg is None and sticker_ref:
            if re.match(r"^https?://", sticker_ref, re.I):
                file_arg = sticker_ref
            else:
                file_arg = herokutl.utils.resolve_bot_file_id(sticker_ref)
                if file_arg is None:
                    raise BridgeActionError(
                        "INVALID_ARGUMENT",
                        "sticker must be a document id, a bot file_id or an http(s) URL; to send a file from the "
                        "server use telegram_send with path",
                    )
        if file_arg is None and emoji_query:
            file_arg = await self._find_codex_bridge_sticker_document(emoji=emoji_query)
            if file_arg is None:
                raise RuntimeError(
                    "telegram_sticker_send could not find a sticker for the given emoji"
                )
        await self.client.send_file(target_peer, file_arg, reply_to=ctx.reply_to)
        self._remember_codex_bridge_user(ctx.current_chat_id, target_peer)
        tech = f"• sticker: <code>{utils.escape_html(str(sticker_ref or emoji_query))}</code>"
        fallback = self.strings["codex_tg_action_done"].format("sticker_send")
        return self._merge_codex_bridge_result(user_summary, tech) or fallback

    async def _tg_act_draft_set(self, ctx) -> str:
        action = ctx.action
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_draft_set requires a target peer")
        draft_text = str(action.get("text") or "").strip()
        if not draft_text:
            raise RuntimeError("telegram_draft_set requires non-empty text")
        truncated = self._truncate_codex_bridge_outbound_text(draft_text)
        save_request = getattr(tl_functions.messages, "SaveDraftRequest", None)
        if save_request is None:
            raise RuntimeError("SaveDraftRequest unavailable on this client")
        reply_to_msg_id = action.get("reply_to_message_id")
        kwargs = {
            "peer": target_peer,
            "message": truncated,
            "no_webpage": not bool(action.get("link_preview")),
        }
        if reply_to_msg_id is not None:
            with contextlib.suppress(Exception):
                kwargs["reply_to_msg_id"] = int(reply_to_msg_id)
        await self._call_codex_tl_request(save_request, **kwargs)
        preview = self._format_codex_bridge_text_preview(truncated, limit=160)
        tech = f"• draft saved: <code>{len(truncated)}</code> chars"
        if preview:
            tech += f"\n• text: {preview}"
        fallback = self.strings["codex_tg_action_done"].format("draft_set")
        return self._merge_codex_bridge_result(user_summary, tech) or fallback

    async def _tg_act_draft_clear(self, ctx) -> str:
        target_peer = ctx.target_peer
        user_summary = ctx.user_summary
        if target_peer is None:
            raise RuntimeError("telegram_draft_clear requires a target peer")
        save_request = getattr(tl_functions.messages, "SaveDraftRequest", None)
        if save_request is None:
            raise RuntimeError("SaveDraftRequest unavailable on this client")
        await self._call_codex_tl_request(
            save_request,
            peer=target_peer,
            message="",
            no_webpage=True,
        )
        tech = "• draft cleared"
        fallback = self.strings["codex_tg_action_done"].format("draft_clear")
        return self._merge_codex_bridge_result(user_summary, tech) or fallback

    async def _tg_act_scheduled_list(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        try:
            limit = max(1, min(int(action.get("limit") or 50), 100))
        except (TypeError, ValueError):
            limit = 50
        peer = await self._bridge_resolve_peer_arg(
            ctx, keys=("target", "peer", "chat"), allow_current_chat=True
        )
        GetScheduledHistoryRequest = getattr(
            tl_functions.messages, "GetScheduledHistoryRequest", None
        )
        if not GetScheduledHistoryRequest:
            raise RuntimeError(
                "Not available in this Telegram client: scheduled messages support"
            )
        result = await self.client(GetScheduledHistoryRequest(peer=peer, hash=0))
        messages = list(getattr(result, "messages", []))[:limit]
        lines = [f"scheduled messages: {len(messages)}"]
        for msg in messages:
            mid = getattr(msg, "id", "?")
            schedule_at = getattr(msg, "date", None)
            text = (getattr(msg, "message", "") or "").replace("\n", " ")
            lines.append(f"  · {mid} @ {schedule_at}: {text[:120]}")
        return "\n".join(lines)

    async def _tg_act_scheduled_delete(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        ids = action.get("message_ids") or action.get("ids") or []
        if not isinstance(ids, (list, tuple)) or not ids:
            raise RuntimeError("scheduled_delete requires message_ids list")
        try:
            ids = [int(x) for x in ids]
        except (TypeError, ValueError):
            raise RuntimeError("message_ids must be a list of ints") from None
        peer = await self._bridge_resolve_peer_arg(
            ctx, keys=("target", "peer", "chat"), allow_current_chat=True
        )
        DeleteScheduledMessagesRequest = getattr(
            tl_functions.messages, "DeleteScheduledMessagesRequest", None
        )
        if not DeleteScheduledMessagesRequest:
            raise RuntimeError(
                "Not available in this Telegram client: DeleteScheduledMessages"
            )
        await self.client(DeleteScheduledMessagesRequest(peer=peer, id=ids))
        return f"✓ deleted {len(ids)} scheduled message(s)"

    async def _tg_act_scheduled_send_now(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        ids = action.get("message_ids") or action.get("ids") or []
        if not isinstance(ids, (list, tuple)) or not ids:
            raise RuntimeError("scheduled_send_now requires message_ids list")
        try:
            ids = [int(x) for x in ids]
        except (TypeError, ValueError):
            raise RuntimeError("message_ids must be a list of ints") from None
        peer = await self._bridge_resolve_peer_arg(
            ctx, keys=("target", "peer", "chat"), allow_current_chat=True
        )
        SendScheduledMessagesRequest = getattr(
            tl_functions.messages, "SendScheduledMessagesRequest", None
        )
        if not SendScheduledMessagesRequest:
            raise RuntimeError(
                "Not available in this Telegram client: SendScheduledMessages"
            )
        await self.client(SendScheduledMessagesRequest(peer=peer, id=ids))
        return f"✓ released {len(ids)} scheduled message(s) immediately"

    async def _tg_act_inline_query(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        bot_ref = str(
            action.get("bot")
            or action.get("via")
            or action.get("inline_bot")
            or action.get("bot_username")
            or ""
        ).strip()
        query = str(
            action.get("query") or action.get("q") or action.get("text") or ""
        ).strip()
        if not bot_ref:
            for src in (query, str(getattr(ctx, "request_text", "") or "")):
                m = re.search(r"@([A-Za-z][A-Za-z0-9_]{3,31})", src)
                if m:
                    bot_ref = "@" + m.group(1)
                    break
        if not bot_ref:
            return (
                "inline_query: no inline bot specified - set `bot` (e.g. \"@gif\", "
                "\"@pic\", \"@vid\" or any inline-bot username). For music/media "
                "lookups prefer `session.global.search` with `filter` "
                "(music/voice/video/photo/gif/doc) - it needs no bot."
            )
        if not hasattr(self.client, "inline_query"):
            return "inline_query: this herokutl build has no inline_query support"
        bare_bot = bot_ref.lstrip("@")
        if bare_bot:
            query = re.sub(
                rf"@?{re.escape(bare_bot)}\b", "", query, flags=re.IGNORECASE
            ).strip()
        query = query.strip(" \"'")
        try:
            limit = max(1, min(int(action.get("limit") or 10), 30))
        except (TypeError, ValueError):
            limit = 10
        try:
            index = max(0, int(action.get("index") or action.get("result_index") or 0))
        except (TypeError, ValueError):
            index = 0
        _bare = bot_ref.lstrip("@").lower()
        _req_txt = str(getattr(ctx, "request_text", "") or "").lower()
        sticker_intent = _bare in ("stickers", "stickerset", "stickersbot") or (
            "стикер" in _req_txt or "sticker" in _req_txt or "sticker" in query.lower()
        )
        query_peer = getattr(ctx, "current_chat_id", None)
        results = []
        try:
            try:
                results = await self.client.inline_query(
                    bot_ref, query, entity=query_peer
                )
            except TypeError:
                results = await self.client.inline_query(bot_ref, query)
            results = list(results or [])
        except Exception as exc:
            if not sticker_intent:
                return f"inline @{bot_ref} '{query[:40]}': {type(exc).__name__}: {exc}"
            results = []
        if not results and sticker_intent:
            return await self._bridge_sticker_set_search(ctx, action, query)
        if not results:
            return f"inline @{bot_ref} '{query[:40]}': no results"
        dest_keys = ("deliver_target", "send_to", "deliver_to", "forward_to", "target")
        wants_send = self._inline_query_sends(action)
        dest_ref = ""
        for key in dest_keys if wants_send else ():
            val = str(action.get(key) or "").strip()
            if val:
                dest_ref = val
                break
        if wants_send:
            media_types = {
                "gif",
                "animation",
                "photo",
                "video",
                "sticker",
                "document",
                "audio",
                "voice",
                "game",
            }
            explicit_index = (
                action.get("index") is not None
                or action.get("result_index") is not None
            )
            if explicit_index:
                if index >= len(results):
                    index = 0
                chosen = results[index]
            else:
                chosen = None
                for i, r in enumerate(results):
                    if str(getattr(r, "type", "") or "").lower() in media_types:
                        chosen, index = r, i
                        break
                if chosen is None:
                    return (
                        f"inline @{bot_ref} '{query[:40]}': no sendable media result "
                        f"(only non-media placeholders returned) - try a clearer query"
                    )
            if dest_ref:
                dest_peer = await self._bridge_resolve_peer_arg(
                    ctx, keys=dest_keys, allow_current_chat=True
                )
            else:
                dest_peer = getattr(ctx, "current_chat_id", None)
            if dest_peer is None:
                raise RuntimeError(
                    "inline_query send needs a target chat (no current chat)"
                )
            await chosen.click(dest_peer, silent=bool(action.get("silent")))
            title = (
                getattr(chosen, "title", None)
                or getattr(chosen, "type", None)
                or "result"
            )
            return f"✓ sent inline result #{index} ({title}) from @{bot_ref}"
        lines = [f"inline @{bot_ref} '{query[:40]}': {len(results)} results"]
        for i, r in enumerate(results[:limit]):
            title = getattr(r, "title", None) or "-"
            rtype = getattr(r, "type", None) or "?"
            desc = str(getattr(r, "description", None) or "")
            extra = f" · {desc[:40]}" if desc else ""
            lines.append(f"  #{i} · {rtype} · {title}{extra}")
        return "\n".join(lines)

    async def _tg_act_poll_results(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        user_summary = getattr(ctx, "user_summary", "") or ""
        try:
            default_limit = int(action.get("limit") or action.get("batch_count") or 3)
        except (TypeError, ValueError):
            default_limit = 3
        matches = await self._collect_codex_bridge_read_messages(
            ctx, default_limit=default_limit, max_limit=15
        )
        polls = []
        for item in matches:
            media = getattr(item.get("message"), "media", None)
            if media is not None and getattr(media, "poll", None) is not None:
                polls.append(item)
        if not polls:
            return user_summary or self.strings["codex_tg_action_done"].format(
                "poll_results:no_poll"
            )
        lines = []
        for item in polls[:5]:
            message = item.get("message")
            peer = item.get("peer")
            media = getattr(message, "media", None)
            poll = getattr(media, "poll", None)
            results = getattr(media, "results", None)
            total = int(getattr(results, "total_voters", 0) or 0)
            peer_title = utils.escape_html(
                get_display_name(peer) or str(int(get_peer_id(peer)))
                if peer is not None
                else "?"
            )
            message_id = int(getattr(message, "id", 0) or 0)
            closed = bool(getattr(poll, "closed", False))
            lines.append(
                f"<b>{peer_title}</b> · msg <code>{message_id}</code>"
                + (" · <i>closed</i>" if closed else "")
            )
            lines.append(
                "❓ "
                + utils.escape_html(
                    self._bridge_poll_text(getattr(poll, "question", ""))
                )
            )
            voters_by_opt = {}
            for res in getattr(results, "results", None) or []:
                voters_by_opt[bytes(getattr(res, "option", b"") or b"")] = res
            for ans in getattr(poll, "answers", None) or []:
                opt = bytes(getattr(ans, "option", b"") or b"")
                res = voters_by_opt.get(opt)
                voters = int(getattr(res, "voters", 0) or 0) if res else 0
                pct = (voters * 100 // total) if total else 0
                chosen = "✓" if (res and getattr(res, "chosen", False)) else ""
                correct = "★" if (res and getattr(res, "correct", False)) else ""
                ans_text = utils.escape_html(
                    self._bridge_poll_text(getattr(ans, "text", ""))
                )
                lines.append(
                    f"  • {ans_text} - <code>{voters}</code> ({pct}%) {chosen}{correct}".rstrip()
                )
            lines.append(f"  Σ voters: <code>{total}</code>")
        return self._merge_codex_bridge_result(user_summary, "\n".join(lines))

    async def _tg_act_sticker_send_by_pack(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        user_summary = getattr(ctx, "user_summary", "") or ""
        short = str(
            action.get("short_name") or action.get("pack") or action.get("set") or ""
        ).strip()
        url = str(action.get("url") or "").strip()
        if not short and url:
            m = re.search(r"add(?:stickers|emoji)/([\w_]+)", url)
            if m:
                short = m.group(1)
        if not short:
            query = str(action.get("query") or action.get("q") or "").strip()
            if query:
                req_cls = getattr(
                    tl_functions.messages, "SearchStickerSetsRequest", None
                )
                if req_cls is not None:
                    try:
                        res = await self._call_codex_tl_request(
                            req_cls, q=query, exclude_featured=False, hash=0
                        )
                        for c in getattr(res, "sets", None) or []:
                            sn = getattr(getattr(c, "set", None), "short_name", None)
                            if sn:
                                short = sn
                                break
                    except _BRIDGE_EXPECTED_TL_ERRORS:
                        short = ""
        if not short:
            return (
                "sticker_send_by_pack: need a pack - pass `short_name`/`url` or a "
                "`query` to search for one"
            )
        try:
            index = int(action.get("index") or action.get("n") or 0)
        except (TypeError, ValueError):
            index = 0
        gss = getattr(tl_functions.messages, "GetStickerSetRequest", None)
        if gss is None:
            return "sticker_send_by_pack: this build has no GetStickerSet support"
        input_set = tg_types.InputStickerSetShortName(short_name=short)
        try:
            full = await self._call_codex_tl_request(gss, stickerset=input_set, hash=0)
        except _BRIDGE_EXPECTED_TL_ERRORS as exc:
            return f"sticker_send_by_pack '{short}': {type(exc).__name__}: {exc}"
        docs = list(getattr(full, "documents", None) or [])
        if not docs:
            return f"sticker_send_by_pack '{short}': pack has no stickers"
        if index < 0 or index >= len(docs):
            index = 0
        doc = docs[index]
        dest_peer = await self._bridge_resolve_peer_arg(
            ctx,
            keys=("target", "deliver_target", "send_to", "chat", "peer"),
            allow_current_chat=True,
        )
        if dest_peer is None:
            return "sticker_send_by_pack needs a target chat (no current chat)"
        try:
            await self.client.send_file(
                dest_peer, doc, silent=bool(action.get("silent"))
            )
        except _BRIDGE_EXPECTED_TL_ERRORS as exc:
            return f"sticker_send_by_pack send failed: {type(exc).__name__}: {exc}"
        return user_summary or (
            f"✓ sent sticker #{index} from «{short}» ({len(docs)} in pack)"
        )

    async def _tg_act_drafts_list(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        if not hasattr(self.client, "get_drafts"):
            raise RuntimeError("Not available in this Telegram client: get_drafts support")
        try:
            limit = max(1, min(int(action.get("limit") or 30), 100))
        except (TypeError, ValueError):
            limit = 30
        drafts = list(await self.client.get_drafts() or [])
        filled = [d for d in drafts if not getattr(d, "is_empty", True)]
        lines = [f"drafts: {len(filled)} dialog(s) with a saved draft"]
        for d in filled[:limit]:
            name = "?"
            try:
                ent = await d.get_entity()
                name = get_display_name(ent) or str(getattr(ent, "id", "?"))
            except Exception:
                with contextlib.suppress(Exception):
                    name = str(getattr(d, "entity", None) or "?")
            text = str(getattr(d, "text", "") or getattr(d, "raw_text", "") or "")
            preview = text.replace("\n", " ")[:60]
            lines.append(f"  · {name}: {preview}")
        return "\n".join(lines)

    async def _collect_rich_action_attachments(self, action_name: str, ctx) -> list[dict]:
        action = getattr(ctx, "action", {}) or {}
        max_mb = int(self.config.get("bridge_max_file_mb", 25) or 25)
        max_bytes = max_mb * 1024 * 1024
        default_kind = str(action.get("kind") or "auto").strip().lower()
        default_caption = str(action.get("caption") or "").strip()
        default_credit = str(action.get("credit") or "").strip()
        default_spoiler = bool(action.get("spoiler"))
        default_group = str(action.get("group") or "single").strip().lower()
        if default_group not in {"single", "collage", "slideshow"}:
            default_group = "single"

        def _safe_name(raw_name: str, fallback: str = "attachment.bin") -> str:
            if hasattr(self, "_sanitize_attachment_filename"):
                return self._sanitize_attachment_filename(raw_name, fallback=fallback)
            return os.path.basename(str(raw_name or fallback)) or fallback

        raw_entries = []
        if action.get("data_items"):
            for it in list(action.get("data_items") or []):
                if isinstance(it, dict) and it.get("data"):
                    raw_entries.append({
                        "data": bytes(it["data"]),
                        "filename": str(it.get("filename") or it.get("name") or "file"),
                        "kind": str(it.get("kind") or default_kind),
                        "caption": str(it.get("caption") if it.get("caption") is not None else default_caption),
                        "credit": str(it.get("credit") if it.get("credit") is not None else default_credit),
                        "spoiler": bool(it.get("spoiler")) if "spoiler" in it else default_spoiler,
                        "group": str(it.get("group") or default_group),
                        "mime_type": str(it.get("mime_type") or ""),
                    })
        elif getattr(ctx, "payload_data", None):
            raw_entries.append({
                "data": bytes(ctx.payload_data),
                "filename": str(action.get("filename") or os.path.basename(str(action.get("path") or action.get("file") or "file")) or "file"),
                "kind": default_kind,
                "caption": default_caption,
                "credit": default_credit,
                "spoiler": default_spoiler,
                "group": default_group,
                "mime_type": str(action.get("mime_type") or ""),
            })

        for spec in list(action.get("attachments") or []):
            if isinstance(spec, str):
                spec = {"path": spec}
            if not isinstance(spec, dict):
                continue
            p_raw = str(spec.get("path") or spec.get("file") or spec.get("src") or spec.get("filepath") or spec.get("local_path") or "").strip()
            data_bytes = b""
            fname = str(spec.get("filename") or spec.get("name") or "").strip()
            if p_raw:
                reason = self._bridge_secret_file_reason(p_raw) if hasattr(self, "_bridge_secret_file_reason") else ""
                if reason:
                    raise BridgeActionError(
                        "SECRET_FILE",
                        f"Refused: '{reason}' is a secret on the server. Nothing was done.",
                    )
                resolved = os.path.expanduser(p_raw)
                if not os.path.isabs(resolved):
                    prov = self._normalize_provider_name() if hasattr(self, "_normalize_provider_name") else ""
                    workdir = self._resolve_cli_workdir(prov) if hasattr(self, "_resolve_cli_workdir") else os.getcwd()
                    cand = os.path.join(workdir, resolved)
                    if os.path.isfile(cand):
                        resolved = cand
                if not await asyncio.to_thread(os.path.isfile, resolved):
                    raise BridgeActionError("FILE_NOT_FOUND", f"Attachment file not found: {p_raw}")
                real_p = self._bridge_real_server_file(p_raw, resolved)
                data_bytes = await self._bridge_read_server_file(real_p)
                if not fname:
                    fname = os.path.basename(resolved)
            elif spec.get("content") is not None:
                data_bytes = str(spec.get("content")).encode("utf-8")
                if not fname:
                    fname = "generated.txt"
            else:
                continue
            raw_entries.append({
                "data": bytes(data_bytes),
                "filename": fname or "file",
                "kind": str(spec.get("kind") or default_kind),
                "caption": str(spec.get("caption") if spec.get("caption") is not None else default_caption),
                "credit": str(spec.get("credit") if spec.get("credit") is not None else default_credit),
                "spoiler": bool(spec.get("spoiler")) if "spoiler" in spec else default_spoiler,
                "group": str(spec.get("group") or default_group),
                "mime_type": str(spec.get("mime_type") or ""),
            })

        if not raw_entries and action.get("content") is not None:
            raw_content = str(action.get("content"))
            raw_entries.append({
                "data": raw_content.encode("utf-8"),
                "filename": str(action.get("filename") or "generated.txt"),
                "kind": default_kind,
                "caption": default_caption,
                "credit": default_credit,
                "spoiler": default_spoiler,
                "group": default_group,
                "mime_type": str(action.get("mime_type") or ""),
            })

        if not raw_entries:
            return []
        if len(raw_entries) > gnx_rich_media_upload.RICH_MAX_ATTACHMENTS:
            raise BridgeActionError(
                "TOO_MANY_ATTACHMENTS",
                f"Telegram Rich supports at most {gnx_rich_media_upload.RICH_MAX_ATTACHMENTS} attachments per message.",
            )

        out = []
        for entry in raw_entries:
            data = entry["data"]
            fname = _safe_name(entry["filename"], fallback="file.bin")
            if not data:
                raise BridgeActionError("EMPTY_FILE", f"Attachment '{fname}' is empty.")
            if len(data) > max_bytes:
                raise BridgeActionError(
                    "FILE_TOO_BIG",
                    f"Attachment '{fname}' is {round(len(data) / (1024 * 1024), 2)} MB, limit is {max_mb} MB.",
                )
            if hasattr(self, "_bridge_outgoing_secret_guard"):
                self._bridge_outgoing_secret_guard(action_name, {"text": fname, "content": data})
            grp = str(entry.get("group") or "single").strip().lower()
            if grp not in {"single", "collage", "slideshow"}:
                grp = "single"
            kind = gnx_rich_media_upload.detect_rich_media_kind(
                fname,
                mime_type=entry.get("mime_type") or "",
                raw_bytes=data,
                requested=entry.get("kind") or "auto",
            )
            media_id = f"gnx_{uuid.uuid4().hex[:8]}"
            out.append({
                "id": media_id,
                "data": data,
                "filename": fname,
                "kind": kind,
                "mime_type": gnx_rich_media_upload.guess_rich_mime(fname, kind, entry.get("mime_type") or ""),
                "caption": str(entry.get("caption") or "").strip(),
                "credit": str(entry.get("credit") or "").strip(),
                "spoiler": bool(entry.get("spoiler")),
                "group": grp,
            })
        return out

    async def _tg_act_rich_attach(self, ctx) -> BridgeResult:
        action = getattr(ctx, "action", {}) or {}
        staged = None
        ctx_id = str(action.get("_mcp_ctx_id") or "").strip()
        if ctx_id:
            mcp_ctx = (getattr(self, "_active_mcp_contexts", None) or {}).get(ctx_id)
            if isinstance(mcp_ctx, dict):
                staged = mcp_ctx.setdefault("rich_attachments", [])
        if staged is None and isinstance(action.get("_rich_attachments"), list):
            staged = action["_rich_attachments"]
        if staged is None:
            chat_id = getattr(ctx, "current_chat_id", None)
            sess_map = getattr(self, "_request_sessions", None) or {}
            sess_key = self._match_session_key(chat_id) if (chat_id and hasattr(self, "_match_session_key")) else chat_id
            sess = sess_map.get(sess_key) if sess_key else None
            if isinstance(sess, dict):
                staged = sess.setdefault("rich_attachments", [])
        if staged is None:
            raise BridgeActionError(
                "NO_ACTIVE_REPLY",
                "No active reply session to attach files to. Use telegram_rich_send for a standalone message.",
            )
        new_items = await self._collect_rich_action_attachments("telegram_rich_attach", ctx)
        if not new_items:
            raise BridgeActionError(
                "MISSING_ATTACHMENT",
                "Provide path, paths, attachments, or content + filename to attach to the rich reply.",
            )
        if len(staged) + len(new_items) > gnx_rich_media_upload.RICH_MAX_ATTACHMENTS:
            raise BridgeActionError(
                "TOO_MANY_ATTACHMENTS",
                f"Cannot stage {len(new_items)} more file(s): already {len(staged)}, Telegram Rich limit is {gnx_rich_media_upload.RICH_MAX_ATTACHMENTS}.",
            )
        staged.extend(new_items)
        hints = [gnx_rich_media_upload.format_embed_hint(it) for it in new_items]
        lines = [
            f"Staged {len(new_items)} attachment(s) for this Rich reply (total staged: {len(staged)}/{gnx_rich_media_upload.RICH_MAX_ATTACHMENTS}).",
            "Place these snippets anywhere in your final answer (unreferenced items are appended automatically):",
            *hints,
        ]
        return BridgeResult(
            "\n".join(lines),
            ok=True,
            effect="write",
            status="success",
            data={
                "attached": [
                    {
                        "id": it["id"],
                        "kind": it["kind"],
                        "filename": it["filename"],
                        "group": it["group"],
                        "embed": h,
                    }
                    for it, h in zip(new_items, hints)
                ],
                "total_staged": len(staged),
            },
        )

    @staticmethod
    def _build_rich_map_tag(map_spec) -> str:
        if not isinstance(map_spec, dict):
            return ""
        try:
            lat = float(map_spec.get("lat"))
            lon = float(map_spec.get("long") if map_spec.get("long") is not None else map_spec.get("lon"))
        except (TypeError, ValueError):
            raise BridgeActionError("INVALID_MAP", "map requires numeric lat and lon/long.")
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            raise BridgeActionError("INVALID_MAP", "map lat must be in [-90, 90] and lon in [-180, 180].")
        attrs = [f'lat="{lat}"', f'long="{lon}"']
        if map_spec.get("zoom") is not None:
            try:
                zoom = int(map_spec["zoom"])
            except (TypeError, ValueError):
                raise BridgeActionError("INVALID_MAP", "map zoom must be an integer 0..24.")
            if not (0 <= zoom <= 24):
                raise BridgeActionError("INVALID_MAP", "map zoom must be in 0..24.")
            attrs.append(f'zoom="{zoom}"')
        w = map_spec.get("width")
        h = map_spec.get("height")
        if w is not None and h is not None:
            try:
                wi, hi = int(w), int(h)
            except (TypeError, ValueError):
                raise BridgeActionError("INVALID_MAP", "map width/height must be positive integers.")
            if wi <= 0 or hi <= 0 or wi + hi > 10000 or max(wi / hi, hi / wi) > 20:
                raise BridgeActionError("INVALID_MAP", "map width/height violate Telegram limits (w+h<=10000, ratio<=20).")
            attrs.extend([f'width="{wi}"', f'height="{hi}"'])
        tag = f"<tg-map {' '.join(attrs)}/>"
        cap = str(map_spec.get("caption") or "").strip()
        if cap:
            return f"<figure>{tag}<figcaption>{utils.escape_html(cap)}</figcaption></figure>"
        return tag

    async def _tg_act_rich_send(self, ctx) -> BridgeResult:
        action = getattr(ctx, "action", {}) or {}
        target_peer = ctx.target_peer
        reply_to = ctx.reply_to
        silent = bool(action.get("silent")) if "silent" in action else None
        noautolink = bool(action.get("noautolink")) if "noautolink" in action else None
        rtl = bool(action.get("rtl")) if "rtl" in action else None

        raw_html = action.get("html")
        raw_md = action.get("markdown")
        if raw_html is not None and raw_md is not None:
            raise BridgeActionError("INVALID_ARGS", "Specify either markdown or html, not both.")
        is_html = raw_html is not None
        body = str(raw_html if is_html else (raw_md if raw_md is not None else (ctx.text_value or ""))).strip()
        attachments = await self._collect_rich_action_attachments("telegram_rich_send", ctx)
        map_tag = self._build_rich_map_tag(action.get("map")) if action.get("map") else ""

        if not body and not attachments and not map_tag:
            raise BridgeActionError("EMPTY_MESSAGE", "Provide markdown/html/text, attachments, or map for telegram_rich_send.")

        allowed_ids = {a["id"] for a in attachments}
        body = self._rich_tame_model_buttons(body)
        body = self._rich_sanitize_model_media(body, allowed_ids=allowed_ids, live=False)
        extra_blocks = []
        if map_tag:
            extra_blocks.append(map_tag)
        if attachments:
            att_blocks = gnx_rich_media_upload.render_rich_attachment_blocks(attachments, body)
            if att_blocks:
                extra_blocks.append(att_blocks)
        full_body = "\n\n".join(p for p in [body, *extra_blocks] if p)

        refs = gnx_rich_media_upload.find_referenced_rich_media_ids(full_body)
        to_upload = [a for a in attachments if a["id"] in refs][:gnx_rich_media_upload.RICH_MAX_ATTACHMENTS]
        sent_rich = False
        rich_err = ""
        if hasattr(self.client, "send_rich_message"):
            try:
                uploaded_files = []
                for item in to_upload:
                    uploaded_files.append(
                        await gnx_rich_media_upload.upload_rich_attachment(
                            self.client, target_peer, item, owner_key="userbot"
                        )
                    )
                if is_html:
                    rich_obj = tg_types.InputRichMessageHTML(
                        html=full_body,
                        rtl=rtl,
                        noautolink=noautolink,
                        files=uploaded_files or None,
                    )
                else:
                    rich_obj = tg_types.InputRichMessageMarkdown(
                        markdown=full_body,
                        rtl=rtl,
                        noautolink=noautolink,
                        files=uploaded_files or None,
                    )
                await self.client.send_rich_message(
                    target_peer,
                    rich_message=rich_obj,
                    reply_to=reply_to,
                    silent=silent,
                )
                sent_rich = True
            except (asyncio.TimeoutError, ConnectionError, OSError) as exc:
                raise BridgeActionError(
                    "OUTCOME_UNKNOWN",
                    f"Rich send timed out or lost connection; message may already be sent: {type(exc).__name__}",
                )
            except Exception as exc:
                rich_err = f"{type(exc).__name__}: {str(exc)[:180]}"
                logger.info("telegram_rich_send: rich failed, falling back to HTML/files: %s", rich_err)

        if sent_rich:
            return BridgeResult(
                f"✓ Sent Rich Message ({'HTML' if is_html else 'Markdown'}) with {len(to_upload)} attachment(s).",
                ok=True,
                effect="write",
                status="success",
                data={"format": "html" if is_html else "markdown", "attachments": len(to_upload), "fallback": ""},
            )

        plain_text = body
        if not is_html and hasattr(self, "_markdown_to_html"):
            with contextlib.suppress(Exception):
                plain_text = self._markdown_to_html(body)
        if map_tag:
            ms = action.get("map") or {}
            plain_text = (plain_text + f"\n\nMap: {ms.get('lat')}, {ms.get('long')}").strip()
        try:
            if plain_text:
                chunks = self._split_codex_bridge_outbound_text(plain_text) if hasattr(self, "_split_codex_bridge_outbound_text") else [plain_text]
                for idx, chunk in enumerate(chunks):
                    await self.client.send_message(
                        target_peer,
                        chunk,
                        reply_to=reply_to if idx == 0 else None,
                        parse_mode="html",
                        silent=silent,
                    )
            if attachments and hasattr(self, "_deliver_rich_attachments_fallback"):
                await self._deliver_rich_attachments_fallback(target_peer, reply_to, attachments)
        except (asyncio.TimeoutError, ConnectionError, OSError) as exc:
            raise BridgeActionError(
                "OUTCOME_UNKNOWN",
                f"Fallback send timed out or lost connection; outcome unknown: {type(exc).__name__}",
            )
        reason_note = f" (rich refused: {rich_err})" if rich_err else ""
        return BridgeResult(
            f"✓ Sent via HTML fallback with {len(attachments)} file(s){reason_note}.",
            ok=True,
            effect="write",
            status="success",
            data={"format": "html_fallback", "attachments": len(attachments), "fallback": "html", "rich_error": rich_err},
        )
