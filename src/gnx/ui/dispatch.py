"""Показ готового ответа."""

import re
import io
import asyncio
import uuid
import contextlib
from gnx.providers import routing as gnx_provider_routing
from gnx.ui import rich_media_upload as gnx_rich_media_upload
from ..base import logger


class UiDispatchMixin:
    def _is_bot_pm_chat(self, chat_id, *, bot_pm_draft: bool = False) -> bool:
        if bot_pm_draft:
            return True
        bot_id = getattr(getattr(self, "inline", None), "bot_id", None)
        if not (isinstance(bot_id, int) and bot_id > 0):
            return False
        cand = chat_id
        if hasattr(cand, "user_id") and getattr(cand, "user_id", None) is not None:
            cand = cand.user_id
        elif not isinstance(cand, (int, str)) and hasattr(cand, "id") and getattr(cand, "id", None) is not None:
            cand = cand.id
        try:
            return int(cand) == bot_id
        except (TypeError, ValueError):
            return False

    async def _send_bot_pm_html_fallback(self, text: str, reply_markup=None) -> bool:
        owner_id = getattr(self, "tg_id", None)
        bot = getattr(getattr(self, "inline", None), "bot", None)
        if bot is None or not (isinstance(owner_id, int) and owner_id > 0) or not hasattr(bot, "send_message"):
            logger.warning("bot PM HTML fallback: bot client or owner id unavailable, skipping userbot self-send")
            return False
        pm_markup = None
        if reply_markup:
            try:
                pm_markup = (
                    self.inline.generate_markup(reply_markup)
                    if hasattr(getattr(self, "inline", None), "generate_markup")
                    else reply_markup
                )
            except Exception as exc:
                logger.debug("bot PM HTML fallback: markup build failed: %s", exc)
                pm_markup = None
        fb_quote = text.replace('<blockquote expandable="true">', '<blockquote>').replace("<blockquote expandable='true'>", '<blockquote>')
        fb_no_emoji = re.sub(r'<(?:tg-)?emoji[^>]*>(.*?)</(?:tg-)?emoji>', r'\1', fb_quote)
        fb_no_emoji = re.sub(r'</?(?:tg-)?emoji[^>]*>', '', fb_no_emoji)
        plain_text = re.sub(r'<[^>]+>', '', fb_quote)[:4000]
        seen = set()
        for cand, mk in [
            (text, pm_markup),
            (fb_no_emoji, pm_markup),
            (fb_no_emoji, None),
            (plain_text, None),
        ]:
            key = (cand, id(mk) if mk is not None else None)
            if key in seen:
                continue
            seen.add(key)
            try:
                if mk is not None:
                    await bot.send_message(owner_id, cand, reply_markup=mk)
                else:
                    await bot.send_message(owner_id, cand)
                return True
            except (asyncio.TimeoutError, ConnectionError, OSError) as exc:
                logger.warning("bot PM HTML fallback: send outcome unknown, stopping retries: %s", exc)
                return False
            except Exception as exc:
                logger.debug("bot PM HTML fallback candidate failed: %s", exc)
        return False

    async def _deliver_rich_attachments_fallback(
        self,
        chat_id: int,
        base_message_id: int,
        attachments: list,
        *,
        bot_pm_draft: bool = False,
    ) -> None:
        items = [a for a in (attachments or []) if isinstance(a, dict) and a.get("data")]
        if not items or not chat_id:
            return
        send_client = getattr(self, "client", None)
        target_peer = chat_id
        send_reply_to = base_message_id
        is_bot_pm = self._is_bot_pm_chat(chat_id, bot_pm_draft=bot_pm_draft)
        if is_bot_pm:
            bot_client = getattr(getattr(getattr(self, "inline", None), "bot", None), "client", None)
            owner_id = getattr(self, "tg_id", None)
            if bot_client is not None and isinstance(owner_id, int) and owner_id > 0 and hasattr(bot_client, "send_file"):
                send_client = bot_client
                target_peer = owner_id
                send_reply_to = None
            else:
                logger.warning("rich fallback: skipping bot PM delivery without bot client to avoid self-trigger loop")
                return
        if send_client is None:
            return
        i = 0
        while i < len(items):
            cur = items[i]
            kind = str(cur.get("kind") or "document").lower()
            if kind in {"photo", "video"}:
                batch = [cur]
                j = i + 1
                while j < len(items) and len(batch) < 10 and str(items[j].get("kind") or "document").lower() in {"photo", "video"}:
                    batch.append(items[j])
                    j += 1
                if len(batch) >= 2:
                    files = []
                    for it in batch:
                        buf = io.BytesIO(bytes(it["data"]))
                        if str(it.get("kind") or "document").lower() == "photo":
                            buf.name = gnx_rich_media_upload.ensure_rich_photo_filename(str(it.get("filename") or "photo"))
                        else:
                            buf.name = str(it.get("filename") or "media")
                        files.append(buf)
                    caption = next((str(it.get("caption") or "").strip() for it in batch if it.get("caption")), "") or None
                    try:
                        await send_client.send_file(target_peer, files, caption=caption, reply_to=send_reply_to)
                        i = j
                        continue
                    except (asyncio.TimeoutError, ConnectionError, OSError) as exc:
                        logger.warning("rich fallback: album send outcome unknown, stopping to avoid duplicates: %s", exc)
                        return
                    except Exception as exc:
                        logger.debug("rich fallback: album send failed, trying one by one: %s", exc)
            buf = io.BytesIO(bytes(cur["data"]))
            if kind == "photo":
                buf.name = gnx_rich_media_upload.ensure_rich_photo_filename(str(cur.get("filename") or "photo"))
            else:
                buf.name = str(cur.get("filename") or "file")
            caption = str(cur.get("caption") or "").strip() or None
            try:
                await send_client.send_file(
                    target_peer,
                    buf,
                    caption=caption,
                    reply_to=send_reply_to,
                    force_document=(kind == "document"),
                )
            except (asyncio.TimeoutError, ConnectionError, OSError) as exc:
                logger.warning("rich fallback: file send outcome unknown (%s), stopping to avoid duplicates: %s", buf.name, exc)
                return
            except Exception as exc:
                logger.warning("rich fallback: failed to deliver attachment %s: %s", buf.name, exc)
            i += 1

    async def _dispatch_final_response(
        self,
        *,
        chat_id: int,
        base_message_id: int,
        status_msg,
        call,
        provider: str,
        target_model: str,
        request_text_for_display: str,
        result_text: str,
        mem_indicator: str,
        _elapsed: float,
        _tokens_in: int,
        _tokens_out: int,
        attempt: int,
        tool_trace: list,
        search_icon: str = "",
        orch_trace_uid: str = None,
        orch_contrib_count: int = 0,
        pin_tool_log: bool = False,
        private: bool = False,
        window_used: int = None,
        window_fixed: bool = False,
        rich_attachments: list = None,
        bot_pm_draft: bool = False,
        usage_meta: dict | None = None,
        thinking_steps=None,
    ):
        await self._refresh_dynamic_placeholders()
        text_to_send = self._compose_response_html(
            provider=provider,
            model=target_model,
            request_text=request_text_for_display,
            result_text=result_text,
            mem_indicator=mem_indicator,
            elapsed=_elapsed,
            input_tokens=_tokens_in,
            output_tokens=_tokens_out,
            attempt=attempt,
            search_icon=search_icon,
            tool_trace=tool_trace,
            usage_meta=usage_meta,
            thinking_steps=thinking_steps,
        )
        think_uid = ""
        if (
            thinking_steps
            and self.config.get("thinking_preview", True)
            and self.config.get("interactive_buttons", True)
            and hasattr(self, "_thinking_was_truncated")
            and self._thinking_was_truncated(thinking_steps)
            and hasattr(self, "_thinking_store")
        ):
            think_uid = self._thinking_store(thinking_steps, chat_id=chat_id)
        buttons = (
            self._get_inline_buttons(
                chat_id,
                base_message_id,
                orch_trace_uid=orch_trace_uid,
                orch_contrib_count=orch_contrib_count,
                think_uid=think_uid or None,
            )
            if self.config.get("interactive_buttons", True)
            else None
        )
        low_line, low_rows = self._low_quota_notice(self._normalize_provider_name(provider))
        if low_line:
            text_to_send += f"\n\n{low_line}"
            if buttons is not None and low_rows:
                buttons = self._theme_buttons(low_rows) + buttons
        if orch_trace_uid and hasattr(self, "_orch_trace_cache") and orch_trace_uid in self._orch_trace_cache:
            self._orch_trace_cache[orch_trace_uid]["final_html"] = text_to_send
            self._orch_trace_cache[orch_trace_uid]["markup"] = buttons
        if think_uid and think_uid in (getattr(self, "_thinking_cache", None) or {}):
            self._thinking_cache[think_uid]["final_html"] = text_to_send
            self._thinking_cache[think_uid]["markup"] = buttons
        target = status_msg or call
        staged_attachments = []
        seen_att_ids = set()
        for item in (rich_attachments or []):
            if not isinstance(item, dict):
                continue
            aid = str(item.get("id") or "")
            if not gnx_rich_media_upload.RICH_MEDIA_ID_RE.fullmatch(aid) or aid in seen_att_ids:
                continue
            seen_att_ids.add(aid)
            staged_attachments.append(item)
            if len(staged_attachments) >= gnx_rich_media_upload.RICH_MAX_ATTACHMENTS:
                break
        inline_rows = []
        if buttons is not None and not private:
            inline_rows = self._compact_button_rows(chat_id) + (
                [] if window_fixed else self._window_button_rows(chat_id, base_message_id, window_used))
        if self.config.get("rich_messages"):
            rich_buttons = buttons

            def compose_rich(inline, keyboard, place="blocks"):
                return self._compose_rich_markdown(
                    provider=provider,
                    model=target_model,
                    request_text=request_text_for_display,
                    result_text=result_text,
                    mem_indicator=mem_indicator,
                    elapsed=_elapsed,
                    input_tokens=_tokens_in,
                    output_tokens=_tokens_out,
                    attempt=attempt,
                    search_icon=search_icon,
                    tool_trace=tool_trace,
                    extra_html=low_line,
                    buttons=keyboard,
                    inline_buttons=inline,
                    inline_place=place,
                    attachments=staged_attachments or None,
                    usage_meta=usage_meta,
                    thinking_steps=thinking_steps,
                )

            refused = self.__dict__.setdefault("_rich_refused_places", set())
            places = [p for p in ("title", "blocks") if p not in refused] + ["end"] if inline_rows else ["end"]
            rich_noautolink = True if self._rich_needs_noautolink(result_text) else None
            sent, failed = False, []
            rich_md = ""
            for place in places:
                if place == "end":
                    shown_rows, shown_inline = list(rich_buttons or []) + inline_rows, []
                    if not inline_rows:
                        shown_rows = rich_buttons
                else:
                    shown_rows, shown_inline = rich_buttons, inline_rows
                rich_md = compose_rich(shown_inline, shown_rows, place)
                if not rich_md:
                    continue
                send_kw = {}
                if staged_attachments:
                    send_kw["attachments"] = staged_attachments
                if rich_noautolink is not None:
                    send_kw["noautolink"] = rich_noautolink
                if bot_pm_draft and target is None:
                    send_ok = await self._send_rich_bot_pm_final(rich_md, **send_kw)
                else:
                    send_ok = await self._send_rich_final(target, rich_md, **send_kw)
                if send_ok:
                    sent = True
                    rich_buttons, inline_rows = shown_rows, shown_inline
                    break
                failed.append(place)
            if sent and failed:
                refused.update(p for p in failed if p != "end")
            if sent:
                final_registered_btns = list(rich_buttons or []) + inline_rows if inline_rows else rich_buttons
                if target is not None:
                    self._rich_register_unit_buttons(target, final_registered_btns)
                if orch_trace_uid and orch_trace_uid in (getattr(self, "_orch_trace_cache", None) or {}):
                    self._orch_trace_cache[orch_trace_uid]["final_rich"] = rich_md
                if think_uid and think_uid in (getattr(self, "_thinking_cache", None) or {}):
                    self._thinking_cache[think_uid]["final_rich"] = rich_md
                    self._thinking_cache[think_uid]["markup"] = final_registered_btns
                    self._thinking_cache[think_uid]["attachments"] = list(staged_attachments) if staged_attachments else None
                    self._thinking_cache[think_uid]["noautolink"] = rich_noautolink
                return
        if staged_attachments:
            ids_pat = "|".join(re.escape(str(a["id"])) for a in staged_attachments)
            cleaned_result = re.sub(
                rf'!\[[^\]]*\]\(tg://(?:photo|video|audio|document)\?id=(?:{ids_pat})(?:\s+(?:"[^"]*"|\'[^\']*\'))?\)',
                "",
                result_text,
                flags=re.I,
            )
            cleaned_result = re.sub(
                rf'<(?:figure>)?<(?:img|video|audio|tg-document)\b[^>]*src=["\']tg://(?:photo|video|audio|document)\?id=(?:{ids_pat})["\'][^>]*>(?:</(?:video|audio|tg-document)>)?(?:<figcaption>.*?</figcaption></figure>)?',
                "",
                cleaned_result,
                flags=re.I | re.S,
            )
            cleaned_result = re.sub(r"\n{3,}", "\n\n", cleaned_result).strip()
            if cleaned_result != result_text:
                result_text = cleaned_result
                text_to_send = self._compose_response_html(
                    provider=provider,
                    model=target_model,
                    request_text=request_text_for_display,
                    result_text=result_text,
                    mem_indicator=mem_indicator,
                    elapsed=_elapsed,
                    input_tokens=_tokens_in,
                    output_tokens=_tokens_out,
                    attempt=attempt,
                    search_icon=search_icon,
                    tool_trace=tool_trace,
                    usage_meta=usage_meta,
                    thinking_steps=thinking_steps,
                )
                if low_line:
                    text_to_send += f"\n\n{low_line}"
        tool_html = self._format_tool_trace_html(tool_trace, live=False, provider=provider)
        rendered_total = self._rendered_len(text_to_send)

        async def _safe_send_with_fallbacks(txt, markup=None):
            real_chat = chat_id
            real_msg_id = None
            if status_msg and hasattr(status_msg, "unit_id") and hasattr(self, "inline") and hasattr(self.inline, "_units"):
                unit = self.inline._units.get(status_msg.unit_id) or {}
                real_chat = unit.get("chat") or real_chat
                real_msg_id = unit.get("message_id")

            is_inline_target = bool(
                (call and not status_msg)
                or (target and hasattr(target, "inline_message_id"))
            )
            markups_to_try = [markup, None] if (markup is not None and is_inline_target) else [None]
            for m in markups_to_try:
                try:
                    if call and not status_msg:
                        res = await call.edit(txt, reply_markup=m) if m is not None else await call.edit(txt)
                    elif target and hasattr(target, "edit"):
                        res = await target.edit(txt, reply_markup=m) if m is not None else await target.edit(txt)
                    elif target:
                        res = await self._ui_answer(target, txt, reply_markup=m) if m is not None else await self._ui_answer(target, txt)
                    else:
                        res = False
                    if res is not False and res is not None:
                        return True
                except Exception as e:
                    fw_sec = getattr(e, "seconds", None)
                    if fw_sec or "FloodWait" in type(e).__name__:
                        wait_time = min(float(fw_sec or 3), 15.0) + 0.5
                        logger.warning("FloodWait in final dispatch: sleeping %ss...", wait_time)
                        await asyncio.sleep(wait_time)
                        try:
                            if target and hasattr(target, "edit"):
                                res = await target.edit(txt, reply_markup=m) if m is not None else await target.edit(txt)
                                if res is not False and res is not None:
                                    return True
                        except Exception:
                            pass
                    elif "MessageNotModified" in type(e).__name__:
                        return True
                    logger.debug("Dispatch edit attempt error: %s", e)

            if real_chat and real_msg_id:
                try:
                    await self.client.edit_message(real_chat, real_msg_id, txt, parse_mode="html")
                    return True
                except Exception as e:
                    if "MessageNotModified" in type(e).__name__:
                        return True
                    logger.debug("Direct client.edit_message failed: %s", e)

            fb_quote = txt.replace('<blockquote expandable="true">', '<blockquote>').replace("<blockquote expandable='true'>", '<blockquote>')
            fb_no_emoji = re.sub(r'<(?:tg-)?emoji[^>]*>(.*?)</(?:tg-)?emoji>', r'\1', fb_quote)
            fb_no_emoji = re.sub(r'</?(?:tg-)?emoji[^>]*>', '', fb_no_emoji)
            plain_text = re.sub(r'<[^>]+>', '', txt)[:4000]

            for candidate, mode in [(fb_quote, "html"), (fb_no_emoji, "html"), (plain_text, None)]:
                try:
                    if target and hasattr(target, "edit"):
                        res = await target.edit(candidate)
                        if res is not False and res is not None:
                            return True
                    if real_chat and real_msg_id:
                        await self.client.edit_message(real_chat, real_msg_id, candidate, parse_mode=mode)
                        return True
                except Exception as e:
                    if "MessageNotModified" in type(e).__name__:
                        return True
                    logger.debug("Fallback candidate failed: %s", e)

            target_peer = chat_id or (getattr(target, "chat_id", None) if target else None)
            if target_peer:
                logger.warning("All edit attempts failed in dispatch, sending fresh message to chat...")
                sent = False
                if self._is_bot_pm_chat(target_peer, bot_pm_draft=bot_pm_draft):
                    sent = await self._send_bot_pm_html_fallback(txt, reply_markup=markup)
                else:
                    for candidate, mode in [(txt, "html"), (fb_no_emoji, "html"), (plain_text, None)]:
                        try:
                            await self.client.send_message(target_peer, candidate, reply_to=base_message_id, parse_mode=mode)
                            sent = True
                            break
                        except Exception as send_err:
                            logger.debug("Terminal send candidate failed: %s", send_err)
                if sent:
                    if target and hasattr(target, "delete"):
                        with contextlib.suppress(Exception):
                            await target.delete()
                    elif real_chat and real_msg_id:
                        with contextlib.suppress(Exception):
                            await self.client.delete_messages(real_chat, real_msg_id)
                    return True
            return False

        html_buttons = [list(r) for r in buttons] if buttons is not None else None
        if html_buttons is not None and inline_rows:
            themed_extra = self._theme_buttons(inline_rows) or inline_rows
            html_buttons.extend(list(r) for r in themed_extra if r)
        if think_uid and think_uid in (getattr(self, "_thinking_cache", None) or {}) and rendered_total <= 4000:
            self._thinking_cache[think_uid]["markup"] = html_buttons
        if rendered_total <= 4000:
            if self._is_bot_pm_chat(chat_id, bot_pm_draft=bot_pm_draft) and target is None:
                await self._send_bot_pm_html_fallback(text_to_send, reply_markup=html_buttons)
                if staged_attachments:
                    await self._deliver_rich_attachments_fallback(chat_id, base_message_id, staged_attachments, bot_pm_draft=True)
                return
            ok = await _safe_send_with_fallbacks(text_to_send, markup=html_buttons)
            if ok:
                if staged_attachments:
                    await self._deliver_rich_attachments_fallback(chat_id, base_message_id, staged_attachments, bot_pm_draft=bot_pm_draft)
                return

        if (
            not think_uid
            and thinking_steps
            and self.config.get("thinking_preview", True)
            and self.config.get("interactive_buttons", True)
            and hasattr(self, "_thinking_store")
        ):
            think_uid = self._thinking_store(thinking_steps, chat_id=chat_id)
            if think_uid:
                rebuilt = self._get_inline_buttons(
                    chat_id,
                    base_message_id,
                    orch_trace_uid=orch_trace_uid,
                    orch_contrib_count=orch_contrib_count,
                    think_uid=think_uid,
                )
                if low_line and rebuilt is not None and low_rows:
                    rebuilt = self._theme_buttons(low_rows) + rebuilt
                html_buttons = [list(r) for r in rebuilt] if rebuilt is not None else None
                if html_buttons is not None and inline_rows:
                    themed_extra = self._theme_buttons(inline_rows) or inline_rows
                    html_buttons.extend(list(r) for r in themed_extra if r)

        is_min = self._is_minimal_layout()
        mem_clean_hint = re.sub(r'<[^>]+>', '', str(mem_indicator or '')).strip()
        prompt_text = str(request_text_for_display or "")
        max_prompt_len = 600 if len(prompt_text) > 600 else len(prompt_text)
        prompt_disp = (prompt_text[:max_prompt_len] + "...") if len(prompt_text) > max_prompt_len else prompt_text
        question_html = f"<blockquote expandable='true'>{self._prompt_quote_html(prompt_disp)}</blockquote>"

        if is_min and not str(self.config.get("response_header_template") or "").strip():
            min_title = self._response_title_html(
                provider, target_model, _elapsed,
                input_tokens=_tokens_in, output_tokens=_tokens_out,
                attempt=attempt, tool_count=self._tool_trace_count(tool_trace), memory_hint=mem_clean_hint,
            )
            header_p0 = self._normalize_tg_emoji(
                f"{min_title}\n\n"
                f"{self._request_label_html(provider)}\n"
                f"{question_html}\n\n"
                f"{self._response_label_html(provider, search_icon=search_icon)}"
            )
            compact_title = self._response_title_html(provider, target_model, _elapsed, tool_count=0, memory_hint=mem_clean_hint)
            compact_header = self._normalize_tg_emoji(
                f"{compact_title}\n\n"
                f"{self._response_label_html(provider, search_icon=search_icon)}"
            )
        else:
            header_p0 = self._normalize_tg_emoji(
                f"{self._response_title_html(provider, target_model, _elapsed, input_tokens=_tokens_in, output_tokens=_tokens_out, attempt=attempt, tool_count=self._tool_trace_count(tool_trace), memory_hint=mem_clean_hint)}\n"
                f"{mem_indicator}\n\n"
                f"{self._request_label_html(provider)}\n"
                f"{question_html}\n\n"
                f"{self._response_label_html(provider, search_icon=search_icon)}"
            )
            compact_title = self._response_title_html(provider, target_model, _elapsed, tool_count=0, memory_hint=mem_clean_hint)
            compact_header = self._normalize_tg_emoji(
                f"{mem_indicator}\n"
                f"{compact_title}\n\n"
                f"{self._response_label_html(provider, search_icon=search_icon)}"
            )

        header_p0_len = self._rendered_len(header_p0)
        first_page_limit = max(800, min(3000, 3900 - header_p0_len))
        subsequent_page_limit = 3300
        if pin_tool_log and tool_html:
            reserve = self._rendered_len(tool_html) + 4
            first_page_limit = max(600, first_page_limit - reserve)
            subsequent_page_limit = max(1200, subsequent_page_limit - reserve)

        edit_only = bool(call) and not (getattr(call, "chat_id", None) and getattr(call, "message_id", None))
        use_pagination = edit_only or bool(self.config.get("inline_pagination", True))
        chunks = self._paginate_text(result_text, limit=subsequent_page_limit, first_limit=first_page_limit)

        if use_pagination and len(chunks) > 1:
            uid = uuid.uuid4().hex[:6]
            self._save_pager_entry(
                uid,
                {
                    "chunks": chunks,
                    "total": len(chunks),
                    "header": header_p0,
                    "compact_header": compact_header,
                    "chat_id": chat_id,
                    "msg_id": base_message_id,
                    "tool_html": tool_html,
                    "pin_tool": bool(pin_tool_log),
                    "orch_uid": orch_trace_uid or "",
                    "orch_count": int(orch_contrib_count or 0),
                    "think_uid": think_uid or "",
                    "private": bool(private),
                    "window_used": window_used,
                    "window_fixed": bool(window_fixed),
                },
            )
            if orch_trace_uid and orch_trace_uid in (getattr(self, "_orch_trace_cache", None) or {}):
                self._orch_trace_cache[orch_trace_uid]["pager_uid"] = uid
            if think_uid and think_uid in (getattr(self, "_thinking_cache", None) or {}):
                self._thinking_cache[think_uid]["pager_uid"] = uid
            await self._render_page(uid, 0, target)
            if staged_attachments:
                await self._deliver_rich_attachments_fallback(chat_id, base_message_id, staged_attachments, bot_pm_draft=bot_pm_draft)
            return

        if len(result_text) <= 15000:
            part0_body = self._format_response_with_smart_separation(self._markdown_to_html(chunks[0]), use_quotes=True)
            part0_text = self._normalize_tg_emoji(f"{header_p0}\n{part0_body}")
            if len(chunks) == 1 and tool_html and self._rendered_len(part0_text) + self._rendered_len(tool_html) + 2 <= 4000:
                part0_text += f"\n\n{tool_html}"
            part0_text = self._clamp_rendered_html(part0_text, 4000)
            if len(chunks) == 1 and think_uid and think_uid in (getattr(self, "_thinking_cache", None) or {}):
                self._thinking_cache[think_uid]["final_html"] = part0_text
                self._thinking_cache[think_uid]["markup"] = html_buttons

            await _safe_send_with_fallbacks(part0_text, markup=html_buttons if len(chunks) == 1 else None)

            for idx, chunk in enumerate(chunks[1:], start=1):
                chunk_body = self._format_response_with_smart_separation(self._markdown_to_html(chunk), use_quotes=True)
                chunk_header = f"{compact_header} <i>(лист {idx + 1}/{len(chunks)})</i>"
                chunk_text = self._normalize_tg_emoji(f"{chunk_header}\n{chunk_body}")
                is_last = (idx == len(chunks) - 1)
                if is_last and tool_html and self._rendered_len(chunk_text) + self._rendered_len(tool_html) + 2 <= 4000:
                    chunk_text += f"\n\n{tool_html}"
                chunk_text = self._clamp_rendered_html(chunk_text, 4000)
                btn = html_buttons if is_last else None
                if is_last and think_uid and think_uid in (getattr(self, "_thinking_cache", None) or {}):
                    self._thinking_cache[think_uid]["final_html"] = chunk_text
                    self._thinking_cache[think_uid]["markup"] = html_buttons
                try:
                    target_peer = chat_id or (getattr(status_msg, "chat_id", None) if status_msg else None)
                    if target_peer:
                        if self._is_bot_pm_chat(target_peer, bot_pm_draft=bot_pm_draft):
                            await self._send_bot_pm_html_fallback(chunk_text, reply_markup=btn)
                        else:
                            await self.client.send_message(target_peer, chunk_text, reply_to=base_message_id, reply_markup=btn, parse_mode="html")
                except Exception as send_err:
                    logger.warning("Failed to send chunk %d: %s", idx, send_err)
            if staged_attachments:
                await self._deliver_rich_attachments_fallback(chat_id, base_message_id, staged_attachments, bot_pm_draft=bot_pm_draft)
            return

        fallback_name = f"{self._provider_response_style(provider)['file']}_response.txt"
        title_html = self._response_title_html(provider, target_model, _elapsed, input_tokens=_tokens_in, output_tokens=_tokens_out, attempt=attempt, tool_count=self._tool_trace_count(tool_trace))
        if call:
            await self._send_answer_file(
                call.chat_id,
                provider,
                target_model,
                request_text_for_display,
                result_text,
                reply_to=call.message_id,
                title_html=title_html,
                tool_trace=tool_trace,
                fallback_name=fallback_name,
            )
        elif status_msg or self._is_bot_pm_chat(chat_id, bot_pm_draft=bot_pm_draft):
            if status_msg:
                with contextlib.suppress(Exception):
                    await status_msg.delete()
            await self._send_answer_file(
                chat_id,
                provider,
                target_model,
                request_text_for_display,
                result_text,
                reply_to=base_message_id,
                title_html=title_html,
                tool_trace=tool_trace,
                fallback_name=fallback_name,
            )
        if staged_attachments:
            await self._deliver_rich_attachments_fallback(chat_id, base_message_id, staged_attachments, bot_pm_draft=bot_pm_draft)

    @staticmethod
    async def _stop_live_callbacks(live_trace_cb, stream_cb=None) -> None:
        if live_trace_cb:
            if hasattr(live_trace_cb, "stop"):
                with contextlib.suppress(Exception):
                    await live_trace_cb.stop()
            elif hasattr(live_trace_cb, "state"):
                task = live_trace_cb.state.get("task")
                if task and not task.done():
                    task.cancel()
        if stream_cb:
            if hasattr(stream_cb, "stop"):
                with contextlib.suppress(Exception):
                    await stream_cb.stop()
            elif hasattr(stream_cb, "flush"):
                with contextlib.suppress(Exception):
                    await stream_cb.flush()
            elif hasattr(stream_cb, "state"):
                task = stream_cb.state.get("task")
                if task and not task.done():
                    task.cancel()

    def _record_session_stats_turn(self, elapsed: float, tokens_in: int, tokens_out: int) -> None:
        self.session_stats["requests"] += 1
        self.session_stats["tokens_in"] += tokens_in
        self.session_stats["tokens_out"] += tokens_out
        self.session_stats["times"].append(elapsed)
        if len(self.session_stats["times"]) > 200:
            self.session_stats["times"] = self.session_stats["times"][-200:]
        self._save_session_stats()

    async def _reply_with_generation_error(
        self,
        error: Exception,
        *,
        chat_id,
        base_message_id,
        attempt: int,
        regeneration: bool,
        impersonation_mode: bool,
        call,
        status_msg,
        log_prefix: str = "Gemini error",
        bot_pm_draft: bool = False,
    ) -> None:
        error_text = self._handle_error(error)
        error_buttons = gnx_provider_routing.build_retry_error_markup(
            chat_id,
            base_message_id,
            attempt,
            regeneration=regeneration,
            impersonation_mode=impersonation_mode,
        )
        if error_buttons and not impersonation_mode:
            switch_rows = []
            with contextlib.suppress(Exception):
                switch_rows = self._sub_switch_rows(str(error), chat_id, base_message_id, attempt, regeneration)
            if switch_rows:
                error_text += "\n\n<b>Лимит подписки.</b> Выберите другую - запрос повторится на ней:"
                error_buttons = switch_rows + error_buttons
        if impersonation_mode:
            logger.error(f"{log_prefix}: {error_text}")
        elif call:
            await call.edit(error_text, reply_markup=self._theme_buttons(error_buttons))
        elif status_msg:
            await self._ui_answer(status_msg, error_text, reply_markup=error_buttons)
        elif bot_pm_draft:
            bot = getattr(getattr(self, "inline", None), "bot", None)
            owner_id = getattr(self, "tg_id", None)
            if bot is not None and owner_id and hasattr(bot, "send_message"):
                with contextlib.suppress(Exception):
                    await bot.send_message(owner_id, error_text, reply_markup=self._theme_buttons(error_buttons))
