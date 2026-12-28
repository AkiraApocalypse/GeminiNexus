"""Темы долгой памяти: подбор, создание и панели."""

import asyncio
import contextlib
from datetime import datetime
from heroku import utils
from heroku.inline.types import InlineCall
from typing import Optional
from ..base import _spawn, logger


class MemoryThemePanelsMixin:
    def _get_active_embedding_keys(self) -> tuple:
        emb_key = str(self.config.get("embedding_api_key") or "").strip()
        if emb_key:
            return emb_key, emb_key
        google_k = self.api_keys[self.current_api_key_index] if getattr(self, "api_keys", None) else self._provider_api_key("google")
        openai_k = self._provider_api_key("openai") or self._provider_api_key("openrouter")
        return google_k or None, openai_k or None

    async def _retrieve_theme_context(self, history_key: str, query: str, memory: bool = True) -> Optional[str]:
        if not memory or not getattr(self, "themes_engine", None) or not self.config.get("vector_memory", True):
            return None
        q = str(query or "").strip()
        if len(q) < 5 or q.startswith("[регенерация]") or q.startswith("[ответ на медиа]") or q.startswith("[контекст:"):
            return None
        google_k, openai_k = self._get_active_embedding_keys()
        engine = self.config.get("embedding_engine", "api")
        try:
            match = await asyncio.wait_for(
                self.themes_engine.find_matching_theme(
                    chat_id=history_key,
                    query=q,
                    threshold=0.48,
                    engine=engine,
                    google_api_key=google_k,
                    openai_api_key=openai_k,
                ),
                timeout=2.5,
            )
            if match:
                theme, score = match
                return (
                    f"[Архивная якорная память - тема #{theme.id} «{theme.title}» (разговор от {self._theme_when(theme)}, совпадение {int(score*100)}%)]:\n"
                    f"Суть: {theme.synopsis}\n"
                    f"Ключевые слова: {theme.keywords}\n"
                    f"(Учитывай эти архивные факты и контекст при формировании ответа)."
                )
        except Exception as e:
            logger.debug(f"Theme retrieval error: {e}")
        return None

    async def _bg_auto_theme_chunk(self, chat_id: str, start_pair: int, end_pair: int, messages: list, removals: int = 0):
        try:
            google_k, openai_k = self._get_active_embedding_keys()
            engine = self.config.get("embedding_engine", "api")
            theme = await self.themes_engine.auto_theme_chunk(
                chat_id=chat_id,
                pairs_slice=messages,
                start_pair=start_pair,
                end_pair=end_pair,
                ask_ai_fn=self._bridge_model_text,
                google_api_key=google_k,
                openai_api_key=openai_k,
                engine=engine,
                still_wanted=lambda: self._memory_removals.get(chat_id, 0) == removals,
            )
            if theme:
                logger.info(f"Auto-theme created: #{theme.id} '{theme.title}' for pairs {start_pair}-{end_pair}")
        except Exception as e:
            logger.warning(f"Failed to auto-theme pairs {start_pair}-{end_pair}: {e}")
        finally:
            self._theming_chats.discard(chat_id)

    def _theme_when(self, theme, fmt: str = "%d.%m.%Y") -> str:
        if not theme.start_date:
            return "дата неизвестна"
        try:
            return datetime.fromtimestamp(theme.start_date, self._get_user_tz()).strftime(fmt)
        except (OSError, OverflowError, ValueError):
            return "дата неизвестна"

    def _theme_for_chat(self, chat_key: str, theme_id: int):
        theme = self.themes_engine.db.get_theme(theme_id)
        if theme and chat_key in ("global_context", theme.chat_id):
            return theme
        return None

    def _theme_history(self, theme) -> tuple[list, tuple[int, int]]:
        found = self.themes_engine.theme_pairs(self._get_structured_history(theme.chat_id, gauto=False), theme)
        if not found:
            return [], (0, 0)
        return [m for _, pair in found for m in pair], (found[0][0], found[-1][0])

    def _forget_themes(self, *chat_ids) -> None:
        if not getattr(self, "themes_engine", None):
            return
        for chat_id in filter(None, map(str, chat_ids)):
            self._memory_removals[chat_id] = self._memory_removals.get(chat_id, 0) + 1
            try:
                removed = self.themes_engine.db.clear_themes(chat_id)
                if removed:
                    logger.info("Gemini: memory cleared for %s - %s theme(s) removed", chat_id, removed)
            except Exception as e:
                logger.warning("Gemini: themes of %s were not removed: %s", chat_id, e)

    def _gthemes_list_view(self, chat_key: str, page: int = 1) -> tuple:
        if not getattr(self, "themes_engine", None):
            return self._apply_ui_theme_text("❌ <b>Движок тем не инициализирован.</b>", promote_leading=True), []
        page = max(1, int(page))
        scope = None if chat_key == "global_context" else chat_key
        themes, total, total_pages = self.themes_engine.db.get_themes_page(chat_id=scope, page=page, per_page=50)
        full_hist = self._get_structured_history(chat_key, gauto=False)
        total_pairs = len(full_hist) // 2
        ic_map = self._ui_icon("map", "⛩️")
        ic_stats = self._ui_icon("stats", "📊")

        if not themes:
            text = (
                f"{ic_map} <b>Якорная эпизодическая память (Hierarchical Topic Indexing)</b>\n\n"
                "<i>Темы диалога ещё не созданы. Темы озаглавливаются автоматически каждые 25 пар реплик "
                "или создаются при индексации существующей памяти через «⚡ Индексировать».</i>\n\n"
                f"{ic_stats} <i>Всего пар в памяти:</i> <code>{total_pairs}</code> (глав по 25 пар: <code>{(total_pairs + 24) // 25 if total_pairs else 0}</code>)"
            )
            btns = [
                [
                    {"text": "⚡ Индексировать", "data": f"gemini:gthemes_reindex:{chat_key}:{page}"},
                    {"text": "⚙️ Настройки", "data": f"gemini:gthemes_cfg:{chat_key}:{page}"},
                ],
                [
                    {"text": "⬅️ Назад", "data": "gemini:ggen_open:mem"},
                    {"text": "✖️ Закрыть", "data": "gemini:gthemes_close", "callback": self._gthemes_close_cb},
                ],
            ]
            return self._apply_ui_theme_text(text, promote_leading=True), self._theme_buttons(btns)

        lines = [
            f"{ic_map} <b>Темы эпизодической памяти</b> [Лист {page}/{total_pages} · Всего {total} тем]",
            "<i>Каждая глава объединяет 25 пар контекста диалога:</i>\n",
        ]
        for t in themes:
            title_escaped = utils.escape_html(t.title)
            sign = "⚠️ " if t.stale else ""
            lines.append(f"• {sign}<b>#{t.id}</b> <i>[{self._theme_when(t, '%d.%m.%y')}]</i>: <b>{title_escaped}</b>")

        if any(t.stale for t in themes):
            lines.append(
                "\n⚠️ - в помеченных темах вами была удалена пара. Чтобы восстановить цепочку, нажмите «⚡ Индексировать»."
            )
        lines.append("\n<i>Нажмите «📖 Обзор» для выбора темы или укажите:</i> <code>.gmem themes <номер></code>")

        btns = []
        if total_pages > 1:
            nav_row = []
            if page > 1:
                nav_row.append({"text": "◀️ Назад", "data": f"gemini:gthemes_page:{chat_key}:{page - 1}"})
            nav_row.append({"text": f"📄 {page}/{total_pages}", "data": "gemini:noop"})
            if page < total_pages:
                nav_row.append({"text": "▶️ Вперёд", "data": f"gemini:gthemes_page:{chat_key}:{page + 1}"})
            btns.append(nav_row)

        btns.append([
            {"text": "📖 Обзор", "data": f"gemini:gthemes_pick:{chat_key}:{page}"},
        ])

        btns.append([
            {"text": "⚡ Индексировать", "data": f"gemini:gthemes_reindex:{chat_key}:{page}"},
            {"text": "⚙️ Настройки", "data": f"gemini:gthemes_cfg:{chat_key}:{page}"},
        ])
        btns.append([
            {"text": "⬅️ Назад", "data": "gemini:ggen_open:mem"},
            {"text": "✖️ Закрыть", "data": "gemini:gthemes_close", "callback": self._gthemes_close_cb},
        ])
        text = self._apply_ui_theme_text("\n".join(lines), promote_leading=True)
        if self._rich_enabled():
            tbl_rows = ['<tr><th align="center">#</th><th align="center">Дата</th><th>Глава</th></tr>']
            warn_icon = self._ui_icon("warn", "⚠️")
            for t in themes:
                sign = f"{warn_icon} " if t.stale else ""
                when = utils.escape_html(str(self._theme_when(t, "%d.%m.%y")))
                raw_title = str(t.title or "")
                shown_title = raw_title if len(raw_title) <= 100 else raw_title[:99] + "…"
                title_escaped = utils.escape_html(shown_title)
                tbl_rows.append(
                    f'<tr><td align="center"><code>{t.id}</code></td>'
                    f'<td align="center"><i>{when}</i></td>'
                    f'<td>{sign}<b>{title_escaped}</b></td></tr>'
                )
            table_html = f'<table bordered striped compact>{"".join(tbl_rows)}</table>'
            rich_sections = [
                self._apply_ui_theme_text(f"<h3>{ic_map} Главы памяти ({total})</h3>", promote_leading=False),
                self._apply_ui_theme_text(
                    f"<p>Лист <code>{page}/{total_pages}</code> · каждая глава объединяет 25 пар контекста</p>",
                    promote_leading=False,
                ),
                table_html,
            ]
            if any(t.stale for t in themes):
                rich_sections.append(
                    self._apply_ui_theme_text(
                        "<blockquote>⚠️ В помеченных темах удалена пара - нажмите «Индексировать».</blockquote>",
                        promote_leading=False,
                    )
                )
            rich_sections.append(btns)
            if sum(len(s.encode("utf-8")) for s in rich_sections if isinstance(s, str)) <= 28000:
                text = self._rich_panel_text(text, rich_sections)
        return text, self._theme_buttons(btns)

    def _gthemes_pick_view(self, chat_key: str, page: int = 1) -> tuple:
        scope = None if chat_key == "global_context" else chat_key
        themes, total, total_pages = self.themes_engine.db.get_themes_page(chat_id=scope, page=page, per_page=50)
        ic_map = self._ui_icon("map", "⛩️")
        lines = [
            f"{ic_map} <b>Выберите тему для чтения (Лист {page}/{total_pages}):</b>\n",
            "<i>Нажмите на номер темы, чтобы прочитать краткое содержание или извлечь реплики:</i>",
        ]
        btns = []
        row = []
        for t in themes:
            label = f"⚠️ #{t.id}" if t.stale else f"#{t.id}"
            row.append({"text": label, "data": f"gemini:gthemes_show:{chat_key}:{t.id}:{page}"})
            if len(row) == 5:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        btns.append([
            {"text": "🔙 Назад", "data": f"gemini:gthemes_page:{chat_key}:{page}"},
            {"text": "✖️ Закрыть", "data": "gemini:gthemes_close", "callback": self._gthemes_close_cb},
        ])
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    def _gthemes_theme_view(self, chat_key: str, theme_id: int, page: int = 1) -> tuple:
        theme = self._theme_for_chat(chat_key, theme_id)
        if not theme:
            return self._apply_ui_theme_text("❌ <b>Тема не найдена.</b>", promote_leading=True), self._theme_buttons([[{"text": "🔙 Назад", "data": f"gemini:gthemes_page:{chat_key}:{page}"}]])

        sliced, (first, last) = self._theme_history(theme)
        if sliced:
            where = f"📍 <b>Пары в памяти:</b> <code>{first} - {last}</code>"
        else:
            where = "📍 <b>Сообщения:</b> <i>уже не в истории - осталось только краткое содержание</i>"

        lines = [
            f"{self._ui_icon('map', '⛩️')} <b>Тема #{theme.id}: {utils.escape_html(theme.title)}</b>\n",
            where,
            f"⏱️ <b>Время:</b> <code>{self._theme_when(theme, '%d.%m.%Y %H:%M')}</code>",
            f"⚙️ <b>Движок:</b> <code>{theme.engine.upper()}</code>",
            f"🏷️ <b>Ключевые слова:</b> <i>{utils.escape_html(theme.keywords)}</i>\n",
            "📖 <b>Краткое содержание:</b>",
            f"<i>{utils.escape_html(theme.synopsis)}</i>",
        ]
        if theme.stale:
            lines.append(
                "\n⚠️ Из этой темы вы удалили пары, а описание ещё старое. Нажмите «⚡ Индексировать» в списке тем."
            )
        if sliced and theme.chat_id == chat_key:
            lines.append(f"\n💡 <i>Запрос в рамках темы:</i> <code>.g -nm {first}-{last} вопрос</code>")
        btns = [
            [
                {"text": "📥 Извлечь", "data": f"gemini:gthemes_extract:{chat_key}:{theme.id}:{page}"},
                {"text": "🗑️ Удалить", "data": f"gemini:gthemes_del:{chat_key}:{theme.id}:{page}"},
            ],
            [
                {"text": "🔙 Назад", "data": f"gemini:gthemes_page:{chat_key}:{page}"},
                {"text": "✖️ Закрыть", "data": "gemini:gthemes_close", "callback": self._gthemes_close_cb},
            ],
        ]
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    def _gthemes_extract_view(self, chat_key: str, theme_id: int, page: int = 1) -> tuple:
        theme = self._theme_for_chat(chat_key, theme_id)
        if not theme:
            return self._apply_ui_theme_text("❌ <b>Тема не найдена.</b>", promote_leading=True), self._theme_buttons([[{"text": "🔙 Назад", "data": f"gemini:gthemes_page:{chat_key}:{page}"}]])

        sliced_msgs, (s, e) = self._theme_history(theme)

        lines = [
            f"{self._ui_icon('map', '⛩️')} <b>Срез диалога: Тема #{theme.id} (от {self._theme_when(theme)})</b>\n",
        ]
        if not sliced_msgs:
            lines.append("<i>Сообщения этой темы уже не в истории (убраны обрезкой, сжатием или удалением).</i>")
        else:
            sample_lines = []
            for item in sliced_msgs[:6]:
                role = self._ui_icon("user", "👤") if item.get("role") == "user" else self._ui_icon("spark", "✨")
                c = str(item.get("content") or "").strip()
                if len(c) > 100:
                    c = c[:100] + "..."
                sample_lines.append(f"{role} {utils.escape_html(c)}")
            if len(sliced_msgs) > 6:
                sample_lines.append(f"<i>...ещё {len(sliced_msgs) - 6} реплик...</i>")
            lines.extend(sample_lines)

        if sliced_msgs and theme.chat_id == chat_key:
            lines.append(f"\n💡 <i>Для контекста в запросе:</i> <code>.g -nm {s}-{e} ваш_вопрос</code>")
        btns = [
            [
                {"text": "🔙 Назад", "data": f"gemini:gthemes_show:{chat_key}:{theme_id}:{page}"},
                {"text": "✖️ Закрыть", "data": "gemini:gthemes_close", "callback": self._gthemes_close_cb},
            ],
        ]
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    def _gthemes_cfg_view(self, chat_key: str, page: int = 1) -> tuple:
        vec_on = bool(self.config.get("vector_memory", True))
        auto_on = bool(self.config.get("auto_themes", True))
        engine = str(self.config.get("embedding_engine", "api")).lower()
        model_info = self.themes_engine.embeddings.get_local_model_info() if self.themes_engine else {}
        stats = self.themes_engine.db.get_stats() if self.themes_engine else {}
        api_key = str(self.config.get("embedding_api_key", "") or "").strip()
        api_masked = ("..." + api_key[-4:]) if api_key else "По умолчанию (Gemini/OpenAI)"

        is_avail = model_info.get("available", False)
        model_name = model_info.get("name", "rubert-tiny2-int8")
        disk_mb = model_info.get("disk_size_mb", 27.8)
        ram_mb = model_info.get("ram_usage_mb", 100.0)

        lines = [
            f"{self._ui_icon('gear', '⚙️')} <b>Настройки якорной памяти тем (Hierarchical Topic Indexing)</b>\n",
            f"• <b>Векторная память:</b> <code>{'ВКЛ' if vec_on else 'ВЫКЛ'}</code>",
            f"• <b>Авто-озаглавливание:</b> <code>{'ВКЛ' if auto_on else 'ВЫКЛ'}</code> (каждые 25 пар)",
            f"• <b>Текущий движок:</b> <code>{engine.upper()}</code>",
            "  └ <i>API: Cloud Google/OpenAI (0 МБ RAM, 0 МБ диск)</i>",
            f"  └ <i>Local ONNX: {model_name} (~{disk_mb} МБ диск, ~{ram_mb} МБ RAM)</i>",
            "  └ <i>FTS: SQLite FTS5 (офлайн поиск ключевых слов, 0 МБ RAM)</i>\n",
            f"• <b>Локальная микро-модель:</b> <code>{'УСТАНОВЛЕНА' if is_avail else 'НЕ УСТАНОВЛЕНА'}</code>",
            f"  └ <i>Модель: {model_name}</i>",
            f"  └ <i>Диск: {disk_mb} МБ | Память RAM: ~{ram_mb} МБ</i>",
            f"• <b>API ключ:</b> <code>{api_masked}</code>",
            f"• <b>Всего тем в базе:</b> <code>{stats.get('total_themes', 0)}</code> (размер базы: {stats.get('db_size_kb', 0)} КБ)",
        ]

        btns = [
            [
                {"text": f"🧠 Векторная память: {'ON' if vec_on else 'OFF'}", "data": f"gemini:gthemes_toggle_vec:{chat_key}:{page}"},
                {"text": f"🏷️ Авто-темы: {'ON' if auto_on else 'OFF'}", "data": f"gemini:gthemes_toggle_auto:{chat_key}:{page}"},
            ],
            [
                {"text": f"🔄 Движок: {engine.upper()}", "data": f"gemini:gthemes_cycle_engine:{chat_key}:{page}"},
            ],
        ]

        if not is_avail:
            btns.append([{"text": f"📥 Скачать модель (~{disk_mb}MB)", "data": f"gemini:gthemes_download_model:{chat_key}:{page}"}])
        else:
            btns.append([{"text": "🗑️ Удалить модель", "data": f"gemini:gthemes_delete_model:{chat_key}:{page}"}])

        btns.extend([
            [
                {"text": "🔑 API ключ", "data": f"gemini:gthemes_api_info:{chat_key}:{page}"},
                {"text": "🗑️ Очистить все чаты", "data": f"gemini:gthemes_clear:{chat_key}:{page}"},
            ],
            [
                {"text": "🔙 Назад", "data": f"gemini:gthemes_page:{chat_key}:{page}"},
                {"text": "✖️ Закрыть", "data": "gemini:gthemes_close", "callback": self._gthemes_close_cb},
            ],
        ])
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    async def _gthemes_close_cb(self, call: InlineCall):
        with contextlib.suppress(Exception):
            await call.answer("Панель тем закрыта")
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
                await self._ui_edit(call, "⛩️ <b>Панель тем закрыта.</b>", reply_markup=None)

    async def _gthemes_callback_dispatch(self, call: InlineCall, action: str, parts: list):
        if action == "gthemes_close":
            await self._gthemes_close_cb(call)
            return

        chat_key = parts[2] if len(parts) > 2 else "global_context"
        page = int(parts[-1]) if (len(parts) > 3 and parts[-1].isdigit()) else 1

        if action == "gthemes_page":
            target_page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else page
            text, btns = self._gthemes_list_view(chat_key, page=target_page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return

        if action == "gthemes_pick":
            target_page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else page
            text, btns = self._gthemes_pick_view(chat_key, page=target_page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return

        if action == "gthemes_show":
            theme_id = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
            text, btns = self._gthemes_theme_view(chat_key, theme_id=theme_id, page=page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return

        if action == "gthemes_extract":
            theme_id = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
            text, btns = self._gthemes_extract_view(chat_key, theme_id=theme_id, page=page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return

        if action == "gthemes_del":
            theme_id = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
            if self.themes_engine:
                self.themes_engine.db.delete_theme(theme_id)
            text, btns = self._gthemes_list_view(chat_key, page=page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer(f"Тема #{theme_id} удалена")
            return

        if action == "gthemes_clear":
            if self.themes_engine:
                self.themes_engine.db.clear_themes()
            text, btns = self._gthemes_list_view(chat_key, page=1)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("Все темы очищены")
            return

        if action == "gthemes_cfg":
            text, btns = self._gthemes_cfg_view(chat_key, page=page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return

        if action == "gthemes_toggle_vec":
            self.config["vector_memory"] = not self.config.get("vector_memory", True)
            text, btns = self._gthemes_cfg_view(chat_key, page=page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer(f"Векторная память: {'ВКЛ' if self.config['vector_memory'] else 'ВЫКЛ'}")
            return

        if action == "gthemes_toggle_auto":
            self.config["auto_themes"] = not self.config.get("auto_themes", True)
            text, btns = self._gthemes_cfg_view(chat_key, page=page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer(f"Авто-темы: {'ВКЛ' if self.config['auto_themes'] else 'ВЫКЛ'}")
            return

        if action == "gthemes_cycle_engine":
            order = ["api", "local", "fts"]
            cur = str(self.config.get("embedding_engine", "api")).lower()
            nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "api"
            self.config["embedding_engine"] = nxt
            text, btns = self._gthemes_cfg_view(chat_key, page=page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer(f"Движок: {nxt.upper()}")
            return

        if action == "gthemes_download_model":
            model_info = self.themes_engine.embeddings.get_local_model_info() if self.themes_engine else {}
            model_name = model_info.get("name", "rubert-tiny2-int8")
            disk_mb = model_info.get("disk_size_mb", 27.8)
            with contextlib.suppress(Exception):
                await call.answer(f"📥 Начинаю скачивание ONNX модели ({model_name}, ~{disk_mb} МБ)...", show_alert=False)
            await self._ui_edit(call, f"⏳ <b>Скачивание микро-модели ONNX ({model_name}) и установка пакетов...</b>", reply_markup=None)
            try:
                await self.themes_engine.embeddings.download_local_model()
                self.config["embedding_engine"] = "local"
                await self.themes_engine.update_all_embeddings(engine="local")
                text, btns = self._gthemes_cfg_view(chat_key, page=page)
                await self._panel_edit(call, text, btns)
                with contextlib.suppress(Exception):
                    await call.answer(f"✅ Модель {model_name} успешно установлена и активирована!")
            except Exception as e:
                logger.exception("Download model failed")
                await self._ui_edit(call, f"❌ <b>Ошибка загрузки модели:</b> <code>{utils.escape_html(str(e))}</code>\n\n<i>Движок остаётся на API.</i>", reply_markup=[[{"text": "🔙 Назад", "data": f"gemini:gthemes_cfg:{chat_key}:{page}"}]])
            return

        if action == "gthemes_delete_model":
            if self.themes_engine:
                self.themes_engine.embeddings.delete_local_model()
            if self.config.get("embedding_engine") == "local":
                self.config["embedding_engine"] = "api"
            text, btns = self._gthemes_cfg_view(chat_key, page=page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("🗑️ Локальная модель удалена. Движок переключен на API.")
            return

        if action == "gthemes_api_info":
            text = (
                "🔑 <b>Настройка API-ключа для векторных эмбеддингов</b>\n\n"
                "По умолчанию используются ключи из основного конфига GeminiNexus (Google API / OpenAI / OpenRouter).\n"
                "Если вы хотите задать отдельный ключ специально для эмбеддингов, выполните команду:\n\n"
                "<code>.gmem themes cfg apikey ВАШ_КЛЮЧ</code>\n\n"
                "<i>Чтобы сбросить ключ обратно на дефолтный:</i> <code>.gmem themes cfg apikey</code>"
            )
            btns = [
                [
                    {"text": "🔙 Назад", "data": f"gemini:gthemes_cfg:{chat_key}:{page}"},
                    {"text": "✖️ Закрыть", "data": "gemini:gthemes_close", "callback": self._gthemes_close_cb},
                ],
            ]
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return

        if action == "gthemes_reindex":
            with contextlib.suppress(Exception):
                await call.answer("⚡ Индексация запущена в фоне...")
            full_hist = self._get_structured_history(chat_key, gauto=False)
            total_pairs = len(full_hist) // 2
            if total_pairs == 0 and not self.themes_engine.stale_themes(chat_key):
                await self._ui_edit(call, "⚠️ <b>История пуста, нечего индексировать.</b>", reply_markup=[[{"text": "🔙 Назад", "data": f"gemini:gthemes_page:{chat_key}:{page}"}]])
                return
            await self._ui_edit(call, f"⚡ <b>Индексация памяти...</b>\nВсего пар: <code>{total_pairs}</code> (глав: <code>{(total_pairs + 24) // 25}</code>)", reply_markup=None)
            _spawn(self._run_reindex_with_status(call, chat_key, full_hist))
            return
