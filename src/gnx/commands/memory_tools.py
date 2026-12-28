"""Скользящее окно, сжатие, заметки и индексация."""

import re
import time
import asyncio
import contextlib
from heroku import utils
from herokutl.tl.types import Message
from gnx.memory import session_tools as gnx_session_tools
from gnx.providers import routing as gnx_provider_routing
from ..base import _reported, _scrub_secrets, logger


class CommandsMemoryToolsMixin:
    def _gwindow_triggers_view(self, notice: str = "") -> tuple:
        triggers = self._get_auto_window_triggers()
        is_min = self._is_minimal_layout()
        ic = self._ui_icon("shield", "🛡️")
        lines = [
            f"{ic} <b>Авто-окно: кастомные слова-триггеры</b> ({len(triggers)})",
            "<i>Если ответ модели или ошибка содержит триггер - сработает авто-лесенка 15→10→5→3, а фраза не попадёт в память.</i>",
            "",
        ]
        btns = []
        if not triggers:
            lines.append("<i>Список пуст. Добавьте через запятую в</i> <code>.cfg GeminiNexus</code> → <code>auto_window_triggers</code> <i>или командой:</i> <code>.gmem window trigger add слово1, слово2</code>")
        else:
            del_row = []
            for idx, tr in enumerate(triggers, 1):
                lines.append(f"<b>{idx}.</b> <code>{utils.escape_html(tr)}</code>")
                del_row.append({"text": f"🗑 #{idx}", "data": f"gemini:gwin_tr_del:{idx}"})
                if len(del_row) == 4:
                    btns.append(del_row)
                    del_row = []
            if del_row:
                btns.append(del_row)
        if notice:
            lines.append(f"\n· {notice}")
        lines.append("\n<i>Также в</i> <code>.cfg GeminiNexus</code> → <code>auto_window_triggers</code> <i>(через запятую). Команды:</i> <code>.gmem window trigger add &lt;текст|re:...&gt;</code> · <code>del &lt;№&gt;</code> · <code>clear</code> · <code>test &lt;текст&gt;</code>")
        act_row = []
        if triggers:
            act_row.append({"text": ("× Очистить" if is_min else "🧹 Очистить"), "data": "gemini:gwin_tr_clear"})
        act_row.append({"text": "⬅️ Назад", "data": "gemini:ggen_open:mem"})
        act_row.append({"text": ("× Закрыть" if is_min else "✖️ Закрыть"), "data": "gemini:gwin_tr_close"})
        btns.append(act_row)
        text = self._apply_ui_theme_text("\n".join(lines), promote_leading=True)
        if self._rich_enabled():
            rich_sections = [
                self._apply_ui_theme_text(f"<h3>{ic} Триггеры авто-окна ({len(triggers)})</h3>", promote_leading=False),
                self._apply_ui_theme_text(
                    "<p><i>При совпадении в ответе/ошибке сработает авто-лесенка 15→10→5→3, фраза не попадёт в память.</i></p>",
                    promote_leading=False,
                ),
            ]
            if triggers:
                tbl_rows = ['<tr><th align="center">#</th><th>Триггер</th></tr>']
                for idx, tr in enumerate(triggers, 1):
                    tbl_rows.append(
                        f'<tr><td align="center"><code>{idx}</code></td>'
                        f'<td><code>{utils.escape_html(tr)}</code></td></tr>'
                    )
                rich_sections.append(f'<table bordered striped compact>{"".join(tbl_rows)}</table>')
            else:
                rich_sections.append("<p><i>Список пуст.</i></p>")
            if notice:
                rich_sections.append(self._apply_ui_theme_text(f"<blockquote>{notice}</blockquote>", promote_leading=False))
            rich_sections.append(btns)
            rich_sections.append(self._apply_ui_theme_text(
                "<details><summary>Команды</summary>\n\n"
                "<p><code>.gmem window trigger add &lt;текст|re:...&gt;</code> · "
                "<code>del &lt;№&gt;</code> · <code>clear</code> · <code>test &lt;текст&gt;</code></p>\n\n</details>",
                promote_leading=False,
            ))
            text = self._rich_panel_text(text, rich_sections)
        return text, self._theme_buttons(btns)

    async def gwindow(self, message: Message, raw_args: str = None):
        raw_full = (raw_args if raw_args is not None else utils.get_args_raw(message) or "").strip()
        args = raw_full.lower()
        tr_cnt = len(self._get_auto_window_triggers())
        if not args or args == "status":
            state = "on" if self.config.get("sliding_window") else "off"
            size = self.config.get("sliding_window_size", 5)
            auto_state = "on" if self.config.get("auto_sliding_window", True) else "off"
            return await self._ui_answer(
                message,
                f"🔒 <b>gwindow (скользящее окно):</b> <code>{state}</code> (размер: <code>{size}</code> пар, авто-окно: <code>{auto_state}</code>, триггеров: <code>{tr_cnt}</code>)\n"
                f"Использование: <code>.gmem window on|off|число</code>, <code>.gmem window auto on|off</code>, <code>.gmem window triggers</code>"
            )
        parts_orig = raw_full.split()
        parts = args.split()
        if parts[0] in {"triggers", "trigger", "tr", "words", "триггер", "триггеры"}:
            if len(parts) == 1 or parts[1] in {"list", "show", "view"}:
                text, btns = self._gwindow_triggers_view()
                await self._open_fast_panel(message, text, btns)
                return
            t_sub = parts[1]
            t_rest = " ".join(parts_orig[2:]).strip()
            if t_sub in {"add", "добавить", "+"}:
                if not t_rest and message.is_reply:
                    rep = await message.get_reply_message()
                    t_rest = (getattr(rep, "raw_text", None) or getattr(rep, "text", None) or "").strip()
                if not t_rest:
                    return await self._ui_answer(message, "⚠️ Укажите фразы через запятую (или <code>|</code>), либо <code>re:шаблон</code> после <code>.gmem window trigger add</code>.")
                candidates = (
                    gnx_session_tools.split_trigger_inputs(t_rest)
                    if gnx_session_tools
                    else ([c.strip() for c in t_rest.split(",") if c.strip()])
                )
                cur_list = self._get_auto_window_triggers()
                existing_low = {x.lower() for x in cur_list}
                added = []
                try:
                    for cand in candidates:
                        norm = gnx_session_tools.validate_and_normalize_trigger(cand) if gnx_session_tools else cand
                        if norm.lower() not in existing_low:
                            cur_list.append(norm)
                            existing_low.add(norm.lower())
                            added.append(norm)
                except ValueError as ve:
                    return await self._ui_answer(message, f"❌ <b>Ошибка триггера:</b> <code>{utils.escape_html(str(ve))}</code>")
                self._save_auto_window_triggers(cur_list)
                chat_id = utils.get_chat_id(message)
                hkey = "global_context" if self.config.get("global_memory") else str(chat_id)
                self._get_structured_history(hkey, gauto=False)
                self._get_structured_history(str(chat_id), gauto=True)
                if not added:
                    return await self._ui_answer(message, "ℹ️ Такой триггер уже есть в списке.")
                added_s = ", ".join(f"<code>{utils.escape_html(x)}</code>" for x in added)
                return await self._ui_answer(message, f"✅ <b>Добавлены триггеры авто-окна ({len(added)}):</b> {added_s}\nВсего: <code>{len(cur_list)}</code>")
            if t_sub in {"del", "delete", "rm", "remove", "удалить"}:
                if not t_rest:
                    return await self._ui_answer(message, "⚠️ Укажите номер или текст триггера: <code>.gmem window trigger del 1</code>")
                cur_list = self._get_auto_window_triggers()
                removed = None
                if t_rest.lstrip("#").isdigit():
                    idx = int(t_rest.lstrip("#"))
                    if 1 <= idx <= len(cur_list):
                        removed = cur_list.pop(idx - 1)
                else:
                    q_low = t_rest.lower()
                    for i, item in enumerate(cur_list):
                        if item.lower() == q_low:
                            removed = cur_list.pop(i)
                            break
                if removed is None:
                    return await self._ui_answer(message, "❌ Триггер не найден.")
                self._save_auto_window_triggers(cur_list)
                return await self._ui_answer(message, f"🗑️ <b>Триггер удалён:</b> <code>{utils.escape_html(removed)}</code> (осталось: <code>{len(cur_list)}</code>)")
            if t_sub in {"clear", "wipe", "очистить"}:
                cur_list = self._get_auto_window_triggers()
                cnt = len(cur_list)
                self._save_auto_window_triggers([])
                return await self._ui_answer(message, f"🧹 <b>Список триггеров очищен ({cnt} шт.).</b>")
            if t_sub in {"test", "check", "тест"}:
                sample = t_rest
                if not sample and message.is_reply:
                    rep = await message.get_reply_message()
                    sample = (getattr(rep, "raw_text", None) or getattr(rep, "text", None) or "").strip()
                if not sample:
                    return await self._ui_answer(message, "⚠️ Передайте текст или ответьте на сообщение: <code>.gmem window trigger test текст</code>")
                cur_list = self._get_auto_window_triggers()
                match = gnx_session_tools.matches_custom_trigger(sample, cur_list) if gnx_session_tools else None
                is_builtin = self._is_safety_refusal(sample)
                if match:
                    return await self._ui_answer(message, f"✅ <b>Сработал кастомный триггер #{match[0]}:</b> <code>{utils.escape_html(match[1])}</code>")
                if is_builtin:
                    return await self._ui_answer(message, "✅ <b>Сработал встроенный фильтр отказа безопасности.</b>")
                return await self._ui_answer(message, "ℹ️ Ни один триггер авто-окна на этот текст не сработал.")
            return await self._ui_answer(
                message,
                "⚠️ Использование: <code>.gmem window triggers</code>, <code>.gmem window trigger add &lt;фраза|re:...&gt;</code>, "
                "<code>del &lt;№&gt;</code>, <code>clear</code>, <code>test &lt;текст&gt;</code>"
            )
        if parts[0] in {"auto", "авто"}:
            if len(parts) > 1 and parts[1] in {"off", "0", "false", "выкл", "диз", "disable"}:
                self.config["auto_sliding_window"] = False
                return await self._ui_answer(message, "🔒 <b>gwindow auto:</b> авто-сжатие скользящего окна <b>выключено</b>.")
            else:
                self.config["auto_sliding_window"] = True
                return await self._ui_answer(message, "🔒 <b>gwindow auto:</b> авто-сжатие скользящего окна <b>включено</b> (лесенка: 15 -> 10 -> 5 -> 3 при блокировках/503).")
        if parts[0] in {"on", "1", "true", "вкл"}:
            self.config["sliding_window"] = True
            if len(parts) > 1 and parts[1].isdigit():
                self.config["sliding_window_size"] = max(1, min(int(parts[1]), 100))
            size = self.config.get("sliding_window_size", 5)
            return await self._ui_answer(message, f"🔒 <b>gwindow:</b> скользящее окно <b>включено</b> (размер: <code>{size}</code> пар).")
        if parts[0] in {"off", "0", "false", "выкл"}:
            self.config["sliding_window"] = False
            return await self._ui_answer(message, "🔒 <b>gwindow:</b> скользящее окно <b>выключено</b>.")
        if parts[0].isdigit():
            size = max(1, min(int(parts[0]), 100))
            self.config["sliding_window"] = True
            self.config["sliding_window_size"] = size
            return await self._ui_answer(message, f"🔒 <b>gwindow:</b> скользящее окно <b>включено</b> (размер: <code>{size}</code> пар).")
        await self._ui_answer(message, "⚠️ Использование: <code>.gmem window on|off|число</code>, <code>.gmem window auto on|off</code>, <code>.gmem window triggers</code> или <code>.gcfg window on|off|число</code>")

    async def gcompact(self, message: Message, raw_args: str = None):
        if bool(self.config.get("sliding_window")):
            return await self._ui_answer(
                message,
                "⚠️ <b>Команда <code>.gmem compact</code> отключена при активном скользящем окне.</b>\n"
                "Она работает только в режиме полной рабочей сессии при <code>.gmem window off</code>."
            )
        if not gnx_session_tools:
            return await self._ui_answer(message, "❌ Модуль <code>gnx.memory.session_tools</code> не загружен.")

        chat_id = utils.get_chat_id(message)
        args = (raw_args if raw_args is not None else utils.get_args_raw(message) or "").strip()
        keep_pairs, focus_hint = gnx_session_tools.parse_compact_args(args, default_keep=self._COMPACT_KEEP_PAIRS)
        shown = []

        async def say(text, final=False):
            if final:
                shown.append(await utils.answer(shown[-1] if shown else message, self._apply_ui_theme_text(text)))
            else:
                shown.append(await self._ui_answer(shown[-1] if shown else message, text))
            return shown[-1]

        await self._compact_session(chat_id, say, keep_pairs=keep_pairs, focus_hint=focus_hint)

    _COMPACT_KEEP_PAIRS = 4

    def _compact_button_rows(self, chat_id) -> list:
        if self.config.get("sliding_window"):
            return []
        if not self._is_memory_enabled(str(chat_id)):
            return []
        history_key = "global_context" if self.config.get("global_memory") else str(chat_id)
        if len(self._get_structured_history(history_key, gauto=False)) // 2 < self._COMPACT_KEEP_PAIRS + 2:
            return []
        label = "Сжать память" if self._is_minimal_layout() else "🗜 Сжать память"
        scope = ":g" if self.config.get("global_memory") else ""
        return [[{"text": label, "data": f"gemini:compact:{chat_id}{scope}"}]]

    def _window_button_rows(self, chat_id, base_message_id, window_used: int = None) -> list:
        if not self.config.get("sliding_window"):
            return []
        if not self._is_memory_enabled(str(chat_id)):
            return []
        history_key = "global_context" if self.config.get("global_memory") else str(chat_id)
        used = int(window_used or self.config.get("sliding_window_size") or 5)
        hist = self._get_structured_history(history_key, gauto=False)
        at = self._question_index(hist, base_message_id, chat_id) if base_message_id is not None else None
        before = at // 2 if at is not None else len(hist) // 2 - 1
        step = self._next_smaller_window(used, before)
        if step is None:
            return []
        label = f"Окно {step}" if self._is_minimal_layout() else f"🖱️ Окно {step}"
        button = {"text": label, "data": f"gemini:win:{chat_id}:{base_message_id}:{step}"}
        if step <= min(self._WINDOW_STEPS):
            button["style"] = "danger"
        return [[button]]

    async def _compact_from_button(self, call, chat_id: int, scope_global: bool = False):
        if bool(self.config.get("sliding_window")):
            await call.answer(
                "Скользящее окно включено: модель и так видит только последние пары. "
                f"Сжатие работает при {self._hint('gmem window off', html=False)}.",
                show_alert=True,
            )
            return
        if bool(self.config.get("global_memory")) != bool(scope_global):
            await call.answer("Кнопка устарела: режим общей памяти изменился.", show_alert=True)
            return
        if not self._is_memory_enabled(str(chat_id)):
            await call.answer(
                "Память этого чата выключена: сжимать нечего. "
                f"Вернуть: {self._hint('gmem on', html=False)}.",
                show_alert=True,
            )
            return
        if not gnx_session_tools:
            await call.answer("Сжатие недоступно: не загружен модуль сессий.", show_alert=True)
            return
        history_key = "global_context" if self.config.get("global_memory") else str(chat_id)
        running = self.__dict__.setdefault("_compacting", set())
        if history_key in running:
            await call.answer("Сжатие уже идёт.")
            return
        running.add(history_key)
        shown = []

        async def say(text, final=False):
            if shown:
                entity = shown[-1]
                text = self._apply_ui_theme_text(text) if final else text
                shown.append(await utils.answer(entity, text))
            else:
                shown.append(await self.client.send_message(chat_id, self._apply_ui_theme_text(text), parse_mode="html"))
            return shown[-1]

        try:
            await call.answer("⏳ Сжимаю рабочую сессию...")
            with _reported("compressing the session from the button"):
                await self._compact_session(chat_id, say, keep_pairs=self._COMPACT_KEEP_PAIRS, reserved=True)
        finally:
            running.discard(history_key)

    _COMPACT_REFUSAL = re.compile(
        r"(?i)\b(cannot|can't|can not|unable|sorry|apologi[sz]e|i'm not able|не могу|не удалось|не получится|извин|"
        r"к сожалению|отказ|нельзя)\b")

    def _compaction_summary_is_real(self, text: str) -> bool:
        text = (text or "").strip()
        if len(text) < 80 or self._is_safety_refusal(text):
            return False
        return not (len(text) < 400 and self._COMPACT_REFUSAL.search(text))

    async def _compact_session(self, chat_id, say, *, keep_pairs: int = 4, focus_hint: str = "",
                               reserved: bool = False) -> bool:
        is_global = bool(self.config.get("global_memory"))
        history_key = "global_context" if is_global else str(chat_id)
        if not self._is_memory_enabled(str(chat_id)):
            await say("ℹ️ Память этого чата выключена: сжимать нечего. "
                      f"Вернуть: <code>{self._hint('gmem on')}</code>.")
            return False
        running = self.__dict__.setdefault("_compacting", set())
        if not reserved:
            if history_key in running:
                await say("⏳ Сжатие этой сессии уже идёт.")
                return False
            running.add(history_key)
        try:
            return await self._compact_session_locked(chat_id, history_key, is_global, say, keep_pairs, focus_hint)
        finally:
            if not reserved:
                running.discard(history_key)

    async def _compact_session_locked(self, chat_id, history_key, is_global, say, keep_pairs, focus_hint) -> bool:
        hist = self._get_structured_history(history_key, gauto=False)

        total_pairs = len(hist) // 2
        if total_pairs < keep_pairs + 2:
            await say(
                f"ℹ️ Слишком мало сообщений для сжатия (<code>{total_pairs}</code> пар). "
                f"При <code>keep={keep_pairs}</code> нужно минимум <code>{keep_pairs + 2}</code> пар."
            )
            return False

        older_slice = hist[:-(keep_pairs * 2)]
        recent_tail = hist[-(keep_pairs * 2):]
        compressed_pairs = len(older_slice) // 2
        before_chars = gnx_session_tools.history_char_len(hist)

        await say(
            f"⏳ <b>Сжимаю рабочую сессию:</b> <code>{compressed_pairs}</code> стар. пар → сводка + <code>{keep_pairs}</code> свежих пар..."
        )

        if getattr(self, "themes_engine", None) and self.config.get("vector_memory", True):
            with _reported("making a theme of the messages being compressed"):
                google_k, openai_k = self._get_active_embedding_keys()
                engine = self.config.get("embedding_engine", "api")
                await asyncio.wait_for(
                    self.themes_engine.auto_theme_chunk(
                        chat_id=history_key,
                        pairs_slice=older_slice,
                        start_pair=1,
                        end_pair=compressed_pairs,
                        ask_ai_fn=self._bridge_model_text,
                        google_api_key=google_k,
                        openai_api_key=openai_k,
                        engine=engine,
                    ),
                    timeout=8.0,
                )

        cur_prov = self._normalize_provider_name()
        if cur_prov == "orchestrator":
            ocfg = self._get_orchestrator_config()
            m_slot = ocfg.get("master", {})
            cur_prov = self._normalize_provider_name(m_slot.get("provider", "google"))
            raw_model = m_slot.get("model", "auto")
        else:
            raw_model = self._saved_provider_model(cur_prov) or self.config.get("model_name") or ""
        eff_model = self._orchestrator_resolve_slot_model(cur_prov, raw_model)

        prompt = gnx_session_tools.build_compaction_prompt(older_slice, focus_hint=focus_hint)
        try:
            summary_text = await self._orchestrator_invoke_provider(
                cur_prov,
                eff_model,
                prompt,
                system_prompt="Ты точный технический суммаризатор рабочих ИИ-сессий. Возвращай только структурированную сводку фактов, решений и следующих шагов.",
            )
            summary_text = gnx_provider_routing.clean_model_response_text(summary_text or "") if gnx_provider_routing else (summary_text or "").strip()
        except Exception as e:
            await say(f"❌ <b>Не удалось сжать сессию:</b> <code>{utils.escape_html(_scrub_secrets(str(e))[:220])}</code>")
            return False

        if not self._compaction_summary_is_real(summary_text):
            await say("⚠️ Модель вернула пустую сводку или отказ - история осталась без изменений.")
            return False
        if bool(self.config.get("sliding_window")):
            await say("⚠️ Скользящее окно было включено во время сжатия - отмена без изменений.")
            return False
        if not self._is_memory_enabled(str(chat_id)):
            await say("⚠️ Память чата выключили во время сжатия - отмена без изменений.")
            return False
        current = self._get_structured_history(history_key, gauto=False)
        if len(current) < len(older_slice) or current[:len(older_slice)] != older_slice:
            await say("⚠️ История изменилась во время сжатия (её очистили или сократили) - отмена без изменений.")
            return False
        recent_tail = current[len(older_slice):]

        new_hist = gnx_session_tools.build_compacted_history(summary_text, recent_tail, compressed_pairs, int(time.time()))
        self.conversations[history_key] = new_hist
        self._save_history_sync(gauto=False, chat_key=history_key, force_flush=True)
        sess_id = self._reset_agy_session(history_key)
        self._write_agy_history_file(sess_id, new_hist)

        after_chars = gnx_session_tools.history_char_len(new_hist)
        saved_pct = max(0, int(round((1.0 - after_chars / max(1, before_chars)) * 100)))
        own_chat = chat_id == getattr(self, "tg_id", None)
        preview = utils.escape_html(summary_text[:1500]) if own_chat or not is_global else "Текст сводки здесь не показан: память общая."
        report = (
            f"✅ <b>Рабочая сессия сжата</b> ({'GLOBAL' if is_global else 'чат'})\n"
            f"• Пар: <code>{total_pairs}</code> → <code>{len(new_hist) // 2}</code> (сводка {compressed_pairs} + хвост {len(recent_tail) // 2})\n"
            f"• Размер: <code>{before_chars}</code> → <code>{after_chars}</code> симв. (<code>−{saved_pct}%</code>)\n\n"
            f"<blockquote expandable=\"true\">{preview}</blockquote>"
        )
        await say(report, final=True)
        return True


    async def gnotes(self, message: Message, raw_args: str = None):
        chat_id = utils.get_chat_id(message)
        is_global = bool(self.config.get("global_memory"))
        history_key = "global_context" if is_global else str(chat_id)

        args = (raw_args if raw_args is not None else utils.get_args_raw(message) or "").strip()
        if not args or args.lower() in {"list", "show", "view"}:
            text, btns = self._gnotes_view(history_key)
            await self._open_fast_panel(message, text, btns)
            return

        parts = args.split(maxsplit=1)
        sub = parts[0].lower()
        rest = parts[1].strip() if len(parts) > 1 else ""

        if sub in {"del", "delete", "rm", "remove", "удалить"}:
            if not rest:
                return await self._ui_answer(message, "⚠️ Укажите номер заметки: <code>.gmem notes del 1</code>")
            if self._delete_ai_note(history_key, rest):
                return await self._ui_answer(message, f"✅ <b>Заметка #{utils.escape_html(rest)} удалена.</b>")
            return await self._ui_answer(message, f"❌ Заметка #{utils.escape_html(rest)} не найдена.")

        if sub in {"clear", "wipe", "reset", "очистить"}:
            cnt = self._clear_ai_notes(history_key)
            return await self._ui_answer(message, f"🗑 <b>Все личные заметки ИИ очищены ({cnt} шт.).</b>")

        if sub in {"add", "добавить", "+"}:
            if not rest:
                return await self._ui_answer(message, "⚠️ Введите текст заметки: <code>.gmem notes add текст</code>")
            note = self._add_ai_note(history_key, rest)
            if note:
                note_icon = '<tg-emoji emoji-id="5352957447701047124">📝</tg-emoji>' if self._user_is_premium() else "📝"
                return await self._ui_answer(message, self._normalize_tg_emoji(f"{note_icon} <b>Заметка #{note['id']} сохранена:</b>\n<code>{utils.escape_html(note['text'])}</code>"))
            return await self._ui_answer(message, "❌ Не удалось сохранить заметку.")

        if parts[0].isdigit():
            if self._delete_ai_note(history_key, parts[0]):
                return await self._ui_answer(message, f"✅ <b>Заметка #{parts[0]} удалена.</b>")
            return await self._ui_answer(message, f"❌ Заметка #{parts[0]} не найдена.")

        return await self._ui_answer(message, "⚠️ Использование: <code>.gmem notes</code>, <code>.gmem notes del <номер></code>, <code>.gmem notes clear</code> или <code>.gmem notes add <текст></code>")

    async def _run_reindex_with_status(self, entity, chat_key: str, full_hist: list):
        google_k, openai_k = self._get_active_embedding_keys()
        engine = self.config.get("embedding_engine", "api")

        async def _progress(cur, total):
            with contextlib.suppress(Exception):
                txt = f"⚡ <b>Индексация глав памяти:</b> <code>{cur}/{total}</code>..."
                if hasattr(entity, "edit"):
                    await entity.edit(txt)
                else:
                    await self._ui_answer(entity, txt)

        try:
            rewritten, removed, failed = await self.themes_engine.rebuild_stale(
                chat_id=chat_key,
                history_of=lambda key: self._get_structured_history(key, gauto=False),
                ask_ai_fn=self._bridge_model_text,
                google_api_key=google_k,
                openai_api_key=openai_k,
                engine=engine,
            )
            marked = "".join(
                f"• {label}: <code>{count}</code>\n"
                for label, count in (
                    ("Обновлено помеченных тем", rewritten),
                    ("Удалено тем, от которых не осталось сообщений", removed),
                    ("Не удалось обновить, пометка осталась", failed),
                )
                if count
            )
            created = await self.themes_engine.reindex_all_history(
                chat_id=chat_key,
                full_history=full_hist,
                ask_ai_fn=self._bridge_model_text,
                google_api_key=google_k,
                openai_api_key=openai_k,
                engine=engine,
                progress_cb=_progress,
            )
            stats = self.themes_engine.db.get_stats()
            waiting = self.themes_engine.waiting_pairs(chat_key, full_hist)
            if waiting:
                marked += f"• Последних пар ещё без темы: <code>{waiting}</code> (тема соберётся, когда их станет 25)\n"
            final_txt = (
                f"✅ <b>Индексация завершена!</b>\n"
                f"{marked}"
                f"• Новых глав создано: <code>{created}</code>\n"
                f"• Всего тем в базе: <code>{stats.get('total_themes', 0)}</code>\n\n"
                f"<i>Открыть список тем:</i> <code>.gmem themes</code>"
            )
            if hasattr(entity, "edit"):
                await self._ui_edit(entity, self._own_prefix(final_txt), reply_markup=[[{"text": "📖 Обзор", "data": f"gemini:gthemes_page:{chat_key}:1"}, {"text": "✖️ Закрыть", "data": "gemini:gthemes_close"}]])
            else:
                await self._ui_answer(entity, final_txt)
        except Exception as e:
            logger.exception("Reindex error")
            err_txt = f"❌ <b>Ошибка индексации:</b> <code>{utils.escape_html(str(e))}</code>"
            if hasattr(entity, "edit"):
                await self._ui_edit(entity, self._own_prefix(err_txt), reply_markup=[[{"text": "🔙 Назад", "data": f"gemini:gthemes_page:{chat_key}:1"}]])
            else:
                await self._ui_answer(entity, err_txt)
