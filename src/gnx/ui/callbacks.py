"""Обработка нажатий кнопок под ответами."""

import re
import uuid
import contextlib
from heroku import loader, utils
from heroku.inline.types import InlineCall


class UiCallbacksMixin:
    def _thinking_store(
        self,
        thinking_steps,
        *,
        chat_id=None,
        final_html: str = "",
        final_rich: str = "",
        markup=None,
        pager_uid: str = "",
        attachments=None,
        noautolink: bool | None = None,
    ) -> str:
        steps = (
            self._sanitize_full_thinking_steps(thinking_steps)
            if hasattr(self, "_sanitize_full_thinking_steps")
            else []
        )
        if not steps:
            return ""
        cache = self.__dict__.setdefault("_thinking_cache", {})
        uid = uuid.uuid4().hex[:10]
        cache[uid] = {
            "steps": steps,
            "chat_id": chat_id,
            "final_html": final_html,
            "final_rich": final_rich,
            "markup": markup,
            "pager_uid": pager_uid,
            "attachments": list(attachments) if attachments else None,
            "noautolink": noautolink,
        }
        while len(cache) > 40:
            oldest_key = next(iter(cache))
            cache.pop(oldest_key, None)
        return uid

    def _thinking_format_full_pages(self, steps: list[dict], *, max_page_chars: int = 3300) -> list[str]:
        blocks = []
        for item in steps or ():
            s_num = item.get("step", 1)
            s_title = utils.escape_html(str(item.get("title") or "анализ"))
            raw_text = str(item.get("text") or "")
            header_html = f"<b>{s_num}. {s_title}</b>"
            esc_full = utils.escape_html(raw_text)
            if len(header_html) + 1 + len(esc_full) <= max_page_chars:
                blocks.append(f"{header_html}\n{esc_full}")
                continue
            pos = 0
            first_part = True
            while pos < len(raw_text):
                prefix = f"{header_html}\n" if first_part else f"<b>{s_num}. {s_title} (продолжение)</b>\n"
                budget = max(400, max_page_chars - len(prefix))
                end = min(len(raw_text), pos + budget)
                if end < len(raw_text):
                    nl = raw_text.rfind("\n", pos + budget // 2, end)
                    sp = raw_text.rfind(" ", pos + budget // 2, end)
                    cut = max(nl, sp)
                    if cut > pos:
                        end = cut + (1 if raw_text[cut] in ("\n", " ") else 0)
                while end > pos and len(prefix) + len(utils.escape_html(raw_text[pos:end])) > max_page_chars:
                    end = pos + max(1, (end - pos) * 3 // 4)
                chunk_raw = raw_text[pos:end]
                if not chunk_raw:
                    break
                blocks.append(f"{prefix}{utils.escape_html(chunk_raw)}")
                pos = end
                first_part = False

        pages = []
        cur = []
        cur_len = 0
        for blk in blocks:
            add_len = len(blk) + (2 if cur else 0)
            if cur and cur_len + add_len > max_page_chars:
                pages.append("\n\n".join(cur))
                cur = [blk]
                cur_len = len(blk)
            else:
                cur.append(blk)
                cur_len += add_len
        if cur:
            pages.append("\n\n".join(cur))
        return pages or [""]

    async def _thinking_show_page(self, call: InlineCall, uid: str, page: int = 0, src_page: int = 0):
        cache = getattr(self, "_thinking_cache", None) or {}
        entry = cache.get(uid)
        steps = (entry or {}).get("steps") or []
        if not entry or not steps:
            return await call.answer("Размышление устарело.", show_alert=True)
        pages = self._thinking_format_full_pages(steps)
        idx = max(0, min(len(pages) - 1, int(page)))
        n = len(steps)
        word = self._steps_word_ru(n) if hasattr(self, "_steps_word_ru") else "шагов"
        page_note = f" · лист {idx + 1}/{len(pages)}" if len(pages) > 1 else ""
        icon = self._ui_icon("brain", "🧠") if hasattr(self, "_ui_icon") else "🧠"
        text = f"{icon} <b>Полное размышление · {n} {word}</b>{page_note}\n\n{pages[idx]}"
        sfx = f":{int(src_page)}" if src_page else ""
        nav_row = []
        if idx > 0:
            nav_row.append({"text": "◀️", "data": f"gemini:think:{uid}:{idx - 1}{sfx}"})
        if len(pages) > 1:
            nav_row.append({"text": f"{idx + 1}/{len(pages)}", "data": "gemini:noop"})
        if idx < len(pages) - 1:
            nav_row.append({"text": "▶️", "data": f"gemini:think:{uid}:{idx + 1}{sfx}"})
        btns = [nav_row] if nav_row else []
        btns.append([{"text": "⬅️ Назад к ответу", "data": f"gemini:think_back:{uid}{sfx}"}])
        await self._panel_edit(call, text, btns)

    async def _thinking_restore_final(self, call: InlineCall, uid: str, src_page: int = 0):
        cache = getattr(self, "_thinking_cache", None) or {}
        entry = cache.get(uid)
        pager_uid = (entry or {}).get("pager_uid")
        if pager_uid and pager_uid in (getattr(self, "pager_cache", None) or {}):
            return await self._render_page(pager_uid, max(0, int(src_page or 0)), call)
        if not entry or not (entry.get("final_html") or entry.get("final_rich")):
            return await call.answer("Исходный ответ уже не в кэше.", show_alert=True)
        if entry.get("final_rich") and self._rich_enabled():
            send_kw = {}
            if entry.get("attachments"):
                send_kw["attachments"] = entry["attachments"]
            if entry.get("noautolink") is not None:
                send_kw["noautolink"] = entry["noautolink"]
            if await self._send_rich_final(call, entry["final_rich"], **send_kw):
                self._rich_register_unit_buttons(call, entry.get("markup"))
                return
        if entry.get("final_html"):
            await call.edit(entry["final_html"], reply_markup=entry.get("markup"))
            return
        await call.answer("Исходный ответ уже не в кэше.", show_alert=True)
    async def _regenerate_from_button(self, call, chat_id: int, msg_id: int, attempt: int = 1, window_cap: int = None):
        pressed = self.__dict__.setdefault("_regen_pressed", set())
        mark = (chat_id, msg_id)
        if mark in pressed:
            await call.answer("Этот ответ уже перегенерируется.")
            return
        pressed.add(mark)
        try:
            await self._regenerate_from_button_run(call, chat_id, msg_id, attempt, window_cap)
        finally:
            pressed.discard(mark)

    async def _regenerate_from_button_run(self, call, chat_id: int, msg_id: int, attempt: int, window_cap):
        key = f"{chat_id}:{msg_id}"
        last_request_tuple = self.last_requests.get(key)
        last_parts = None
        display_prompt = None
        one_off = self._request_was_one_off(chat_id, msg_id)
        if last_request_tuple:
            last_parts, display_prompt = last_request_tuple
        else:
            try:
                msg_obj = await self.client.get_messages(chat_id, ids=msg_id)
                if msg_obj:
                    display_prompt = utils.get_args_raw(msg_obj) or ""
                    last_parts, _ = await self._prepare_parts(msg_obj)
                    one_off = bool(re.match(r"^\S{1,3}gask\b", str(getattr(msg_obj, "raw_text", None) or "")))
            except Exception:
                pass
        if not last_parts:
            await call.answer(self.strings["no_last_request"], show_alert=True)
            return
        use_url_context = bool(re.search(r'https?://\S+', display_prompt or ""))
        clock = '<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji>'
        if window_cap:
            waiting = f"{clock} <b>Регенерация с окном {window_cap} пар...</b>"
        elif attempt > 1:
            waiting = f"{clock} <b>Регенерация (Попытка {attempt})...</b>"
        else:
            waiting = f"{clock} <b>Регенерация...</b>"
        await call.edit(waiting, reply_markup=None)
        extra = {"window_cap": window_cap} if window_cap else {}
        await self._send_to_gemini(
            message=msg_id,
            parts=last_parts,
            regeneration=True,
            call=call,
            chat_id_override=chat_id,
            use_url_context=use_url_context,
            display_prompt=display_prompt,
            attempt=attempt,
            ephemeral=one_off,
            **extra,
        )

    @loader.callback_handler()
    async def gemini_callback_handler(self, call: InlineCall):
        "Обработчик нажатий, который работает после перезагрузки"
        if call.data.startswith("gimg:"):
            parts = call.data.split(":")
            action = parts[1]
            session_id = parts[2]
            if action == "retry":
                await self._gimg_inline_retry(call, session_id)
            elif action == "upload":
                await self._gimg_inline_upload(call, session_id)
            return
        if not call.data.startswith("gemini:"):
            return
        parts = call.data.split(":")
        action = parts[1]
        if action == "noop":
            await call.answer()
            return
        if action == "confirm":
            token = parts[2] if len(parts) > 2 else ""
            approved = (parts[3] == "1") if len(parts) > 3 else False
            await self._agent_tool_confirm_callback(call, token, approved)
            return
        if action == "orch":
            uid = parts[2] if len(parts) > 2 else ""
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
            await self._orch_show_trace_page(call, uid, page)
            return
        if action == "orch_back":
            uid = parts[2] if len(parts) > 2 else ""
            await self._orch_restore_final(call, uid)
            return
        if action == "orchw":
            uid = parts[2] if len(parts) > 2 else ""
            num = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
            page = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
            await self._orch_show_worker_full(call, uid, num, page)
            return
        if action == "think":
            uid = parts[2] if len(parts) > 2 else ""
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
            src_page = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
            await self._thinking_show_page(call, uid, page, src_page)
            return
        if action == "think_back":
            uid = parts[2] if len(parts) > 2 else ""
            src_page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
            await self._thinking_restore_final(call, uid, src_page)
            return
        if action == "subsw":
            retry_parts = await self._sub_switch_from_error(call, parts)
            if not retry_parts:
                return
            parts = retry_parts
            action = parts[1]
        if action.startswith("gthemes_"):
            await self._gthemes_callback_dispatch(call, action, parts)
            return
        if action.startswith("gtheme_"):
            await self._gtheme_callback_dispatch(call, action, parts)
            return
        if action.startswith("glimits_"):
            with contextlib.suppress(Exception):
                await call.answer(f"Команда {self._hint('glimits', html=False)} убрана - используйте {self._hint('gsubs agy', html=False)}", show_alert=True)
            return
        if action.startswith("gsubs_"):
            await self._gsubs_callback_dispatch(call, action, parts)
            return
        if action == "gwin_tr_del":
            idx_s = parts[2] if len(parts) > 2 else "0"
            cur_list = self._get_auto_window_triggers()
            removed = None
            if idx_s.isdigit():
                idx = int(idx_s)
                if 1 <= idx <= len(cur_list):
                    removed = cur_list.pop(idx - 1)
                    self._save_auto_window_triggers(cur_list)
            text, btns = self._gwindow_triggers_view(notice=f"Удалён <code>{utils.escape_html(removed)}</code>" if removed else "")
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("Удалено" if removed else "Не найдено")
            return
        if action == "gwin_tr_clear":
            cnt = len(self._get_auto_window_triggers())
            self._save_auto_window_triggers([])
            text, btns = self._gwindow_triggers_view(notice=f"Очищено ({cnt})")
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer(f"Очищено ({cnt})")
            return
        if action == "gwin_tr_close":
            await self._close_fast_panel_call(call, "<b>Панель триггеров закрыта.</b>")
            return
        if action.startswith("gskills_"):
            await self._gskills_callback_dispatch(call, action, parts)
            return
        if action.startswith("gmcp_"):
            await self._gmcp_callback_dispatch(call, action, parts)
            return
        if action == "gnotes_del":
            chat_k = parts[2]
            note_id = parts[3]
            self._delete_ai_note(chat_k, note_id)
            text, btns = self._gnotes_view(chat_k)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer(f"Заметка #{note_id} удалена")
            return
        if action == "gnotes_clear":
            chat_k = parts[2]
            cnt = self._clear_ai_notes(chat_k)
            text, btns = self._gnotes_view(chat_k)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer(f"Удалено {cnt} заметок")
            return
        if action == "gnotes_refresh":
            chat_k = parts[2]
            text, btns = self._gnotes_view(chat_k)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("Обновлено")
            return
        if action == "gnotes_close":
            with contextlib.suppress(Exception):
                await call.answer("Панель закрыта")
            deleted = False
            if getattr(call, "chat_id", None) and getattr(call, "message_id", None):
                with contextlib.suppress(Exception):
                    await self.client.delete_messages(call.chat_id, call.message_id)
                    deleted = True
            if not deleted and getattr(call, "unit_id", None):
                with contextlib.suppress(Exception):
                    deleted = await call.delete()
            if not deleted:
                with contextlib.suppress(Exception):
                    await self._ui_edit(call, "❌ <b>Панель заметок закрыта.</b>", reply_markup=None)
            return
        if action == "gskey_export_valid":
            await self._send_gskey_valid_export(call)
            return
        if action == "gskey_tab":
            tab = parts[2] if len(parts) > 2 else "overview"
            text, btns = self._gskey_view(tab)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return
        if action == "ggen_open":
            sec = parts[2] if len(parts) > 2 else "home"
            text, btns = self._ggen_view(sec)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return
        if action == "gskey_delete_invalid":
            removed = self._remove_gskey_invalid_keys()
            text, btns = self._gskey_view(
                "overview",
                notice=f"🗑 <b>Удалено из конфига:</b> <code>{removed}</code>",
            )
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer(f"Удалено: {removed}")
            return
        if action == "gskey_scan":
            if self._gskey_scan_in_progress():
                with contextlib.suppress(Exception):
                    await call.answer("Скан уже идёт, подождите...", show_alert=True)
                return
            lock = self._get_gskey_scan_lock()
            async with lock:
                progress = self._apply_ui_theme_text(
                    '<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji> <b>Сканирую ключи...</b>',
                    promote_leading=True,
                )
                await self._panel_edit(call, progress, reply_markup=None)
                try:
                    report, invalid_keys = await self._scan_keys(force=True)
                except Exception as exc:
                    text, btns = self._gskey_view(
                        "overview",
                        notice=f"⚠️ <b>Ошибка скана:</b> <code>{type(exc).__name__}</code>",
                    )
                    await self._panel_edit(call, text, btns)
                    return
                notice = f"⚠️ <b>Невалидных в кеше:</b> <code>{len(invalid_keys)}</code>" if invalid_keys else ""
                text, btns = self._gskey_view("overview", notice=notice, scan_summary=report)
                await self._panel_edit(call, text, btns)
            return
        if action == "gskey_close":
            await self._close_fast_panel_call(call, "\u2716\ufe0f <b>Панель gskey закрыта.</b>")
            return
        if action == "close":
            uid = parts[2]
            self._delete_pager_entries([uid])
            with contextlib.suppress(Exception):
                await call.answer()
            try:
                chat = call.chat_id
                msg_id = call.message_id
                if chat and msg_id:
                    await self.client.delete_messages(chat, msg_id)
                else:
                    await call.delete()
            except Exception:
                with contextlib.suppress(Exception):
                    await self._ui_edit(call, "🗑 <b>Сессия закрыта.</b>", reply_markup=None)
            return
        if action == "pg":
            uid = parts[2]
            page = int(parts[3])
            await self._render_page(uid, page, call)
            return
        if action == "compact":
            try:
                compact_chat = int(parts[2])
            except (IndexError, ValueError):
                await call.answer()
                return
            await self._compact_from_button(call, compact_chat, len(parts) > 3 and parts[3] == "g")
            return
        if action in ("regen", "regen_att"):
            chat_id = int(parts[2])
            msg_id = int(parts[3])
            attempt = 1
            if action == "regen_att" and len(parts) > 4:
                attempt = int(parts[4])
            await self._regenerate_from_button(call, chat_id, msg_id, attempt)
            return
        if action == "win":
            try:
                chat_id, msg_id, size = int(parts[2]), int(parts[3]), int(parts[4])
            except (IndexError, ValueError):
                await call.answer()
                return
            if size not in self._WINDOW_STEPS:
                await call.answer()
                return
            if (not self.config.get("sliding_window") or not self._is_memory_enabled(str(chat_id))
                    or size >= int(self.config.get("sliding_window_size") or 5)):
                await call.answer("Кнопка устарела: настройки памяти этого чата изменились.", show_alert=True)
                return
            await self._regenerate_from_button(call, chat_id, msg_id, 1, window_cap=size)
            return
        if action == "retry":
            chat_id = int(parts[2])
            msg_id = int(parts[3])
            attempt = int(parts[4]) if len(parts) > 4 else 1
            key = f"{chat_id}:{msg_id}"
            last_request_tuple = self.last_requests.get(key)
            if not last_request_tuple:
                await call.answer("Запрос не найден в памяти.", show_alert=True)
                return
            last_parts, display_prompt = last_request_tuple
            use_url_context = bool(re.search(r'https?://\S+', display_prompt or ""))
            await self._ui_edit(call, f'<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji> <b>Обработка (Попытка {attempt})...</b>', reply_markup=None)
            await self._send_to_gemini(
                message=msg_id,
                parts=last_parts,
                regeneration=False,
                call=call,
                chat_id_override=chat_id,
                use_url_context=use_url_context,
                display_prompt=display_prompt,
                attempt=attempt,
                is_retry=True,
                ephemeral=self._request_was_one_off(chat_id, msg_id),
            )
            return
        if action == "shreq":
            is_regen_flag = parts[2]
            chat_id = int(parts[3])
            msg_id = int(parts[4])
            attempt = int(parts[5]) if len(parts) > 5 else 1
            key = f"{chat_id}:{msg_id}"
            last_request_tuple = self.last_requests.get(key)
            if not last_request_tuple:
                await call.answer("Запрос не найден в памяти.", show_alert=True)
                return
            _, display_prompt = last_request_tuple
            new_text = f"📝 <b>Ваш запрос:</b>\n<code>{utils.escape_html(display_prompt)}</code>"
            btn_action = "regen_att" if is_regen_flag == "1" else "retry"
            btn = [[{"text": f"🔄 Повторить ({attempt})", "data": f"gemini:{btn_action}:{chat_id}:{msg_id}:{attempt}"}]]
            try:
                await self._panel_edit(call, new_text, btn)
            except Exception:
                await call.answer("Не удалось отобразить запрос.", show_alert=True)
            return
