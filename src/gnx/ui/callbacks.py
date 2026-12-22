"""Обработка нажатий кнопок под ответами."""

import re
import contextlib
from heroku import loader, utils
from heroku.inline.types import InlineCall


class UiCallbacksMixin:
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
        if action == "gskey_delete_invalid":
            removed = self._remove_gskey_invalid_keys()
            await self._ui_edit(call, 
                self._gskey_stats_text() + f"\n\n🗑 <b>Удалено из конфига:</b> <code>{removed}</code>",
                reply_markup=self._gskey_control_buttons(),
            )
            with contextlib.suppress(Exception):
                await call.answer(f"Удалено: {removed}")
            return
        if action == "gskey_scan":
            await self._ui_edit(call, '<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji> <b>Сканирую ключи...</b>', reply_markup=None)
            report, invalid_keys = await self._scan_keys(force=True)
            if invalid_keys:
                report += f"\n\n⚠️ <b>Невалидных в кеше:</b> <code>{len(invalid_keys)}</code>"
            await self._ui_edit(call, report, reply_markup=self._gskey_control_buttons())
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
