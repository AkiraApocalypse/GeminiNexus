""".gthemes и .gtheme."""

import contextlib
from heroku import utils
from heroku.inline.types import InlineCall
from herokutl.tl.types import Message
from ..base import _spawn, logger


class CommandsThemesMixin:
    async def gthemes(self, message: Message, raw_args: str = None):
        if not getattr(self, "themes_engine", None):
            return await self._ui_answer(message, "❌ Движок тем <code>nexus_themes_engine</code> не загружен.")

        chat_id = utils.get_chat_id(message)
        is_global = bool(self.config.get("global_memory"))
        history_key = "global_context" if is_global else str(chat_id)

        args = (raw_args if raw_args is not None else utils.get_args_raw(message) or "").strip()
        parts = args.split(maxsplit=2)
        sub = parts[0].lower() if parts else ""

        if not sub or sub in {"list", "show", "view", "лист"}:
            page = 1
            if len(parts) > 1 and parts[1].isdigit():
                page = max(1, int(parts[1]))
            text, btns = self._gthemes_list_view(history_key, page=page)
            await self._open_fast_panel(message, text, btns)
            return

        if sub in {"download", "скачать"} or (sub in {"cfg", "settings", "настройки", "конфиг"} and len(parts) > 1 and parts[1].lower() in {"download", "скачать", "model", "модель"}):
            model_info = self.themes_engine.embeddings.get_local_model_info() if self.themes_engine else {}
            model_name = model_info.get("name", "rubert-tiny2-int8")
            disk_mb = model_info.get("disk_size_mb", 27.8)
            status_msg = await self._ui_answer(message, f"⏳ <b>Скачивание микро-модели ONNX ({model_name}, ~{disk_mb} МБ) и установка библиотек...</b>")
            try:
                await self.themes_engine.embeddings.download_local_model()
                self.config["embedding_engine"] = "local"
                await self.themes_engine.update_all_embeddings(engine="local")
                return await self._ui_answer(status_msg, f"✅ <b>Локальная ONNX-модель {model_name} успешно установлена и активирована!</b>\nДвижок переключен на: <code>LOCAL</code>")
            except Exception as e:
                logger.exception("CLI download model failed")
                return await self._ui_answer(status_msg, f"❌ <b>Ошибка загрузки модели:</b> <code>{utils.escape_html(str(e))}</code>")

        if sub in {"delete", "удалить"} or (sub in {"cfg", "settings", "настройки", "конфиг"} and len(parts) > 1 and parts[1].lower() in {"delete", "удалить", "del"}):
            if self.themes_engine:
                self.themes_engine.embeddings.delete_local_model()
            if self.config.get("embedding_engine") == "local":
                self.config["embedding_engine"] = "api"
            return await self._ui_answer(message, "🗑️ <b>Локальная модель удалена.</b> Движок переключен на: <code>API</code>")

        if sub in {"cfg", "settings", "настройки", "конфиг"}:
            if len(parts) > 1 and parts[1].lower() in {"apikey", "key", "ключ"}:
                new_key = parts[2].strip() if len(parts) > 2 else ""
                self.config["embedding_api_key"] = new_key
                return await self._ui_answer(message, f"🔑 <b>API-ключ эмбеддингов {'сохранен' if new_key else 'сброшен'}.</b>")
            if len(parts) > 1 and parts[1].lower() in {"engine", "движок"}:
                eng = parts[2].strip().lower() if len(parts) > 2 else "api"
                if eng in {"api", "local", "fts"}:
                    self.config["embedding_engine"] = eng
                    return await self._ui_answer(message, f"⚙️ <b>Движок эмбеддингов переключен на: <code>{eng.upper()}</code></b>")
            text, btns = self._gthemes_cfg_view(history_key, page=1)
            await self._open_fast_panel(message, text, btns)
            return

        if sub in {"reindex", "index", "индексация", "индекс"}:
            full_hist = self._get_structured_history(history_key, gauto=False)
            total_pairs = len(full_hist) // 2
            if total_pairs == 0 and not self.themes_engine.stale_themes(history_key):
                return await self._ui_answer(message, "⚠️ История диалога пуста, нечего индексировать.")
            status_msg = await self._ui_answer(message, f"⚡ <b>Запуск индексации тем...</b>\nВсего пар в памяти: <code>{total_pairs}</code> (глав по 25 пар: <code>{(total_pairs + 24) // 25}</code>)")
            _spawn(self._run_reindex_with_status(status_msg, history_key, full_hist))
            return

        if sub.isdigit():
            theme_id = int(sub)
            text, btns = self._gthemes_theme_view(history_key, theme_id=theme_id, page=1)
            await self._open_fast_panel(message, text, btns)
            return

        await self._ui_answer(message, "⚠️ Использование: <code>.gmem themes</code>, <code>.gmem themes <номер_темы></code>, <code>.gmem themes cfg</code> или <code>.gmem themes reindex</code>")

    def _gtheme_view(self, notice: str = "") -> tuple:
        curr = self._ui_theme_mode()
        is_min = self._is_minimal_layout()
        labels = {
            "minimal": "Minimal (чистый + адаптивные эмодзи)",
            "premium": "Premium (TG Premium)",
            "emoji": "Emoji (стандартные)",
            "ascii": "ASCII (рамки)",
            "hybrid": "Hybrid (ASCII + TG Premium)",
        }
        cur_p = self._normalize_provider_name()
        cur_m = self._provider_default_model(cur_prov := cur_p)
        cur_m = str(self.config.get("model_name") or cur_m)
        preview = self._response_title_html(cur_prov, cur_m, 1.4, input_tokens=420, output_tokens=180, memory_hint="12/800 · w5" if is_min else "🧠 [12/800]")
        lines = [
            f"{self._ui_icon('paint', '🎨')} <b>ThemeMod</b> · <code>{utils.escape_html(labels.get(curr, curr))}</code>",
            "",
            f"<b>Превью шапки {self._hint('g')}:</b>",
            preview,
        ]
        if notice:
            lines.append(f"\n· {notice}")
        lines.append("\n<i>Быстрая смена:</i> <code>.gcfg theme minimal | premium | emoji | ascii | hybrid</code>")

        def _btn(mode_id, text_lbl):
            mark = "✓ " if mode_id == curr else ""
            return {"text": f"{mark}{text_lbl}", "data": f"gemini:gtheme_set:{mode_id}"}

        btns = [
            [_btn("minimal", "Minimal"), _btn("premium", "Premium")],
            [_btn("emoji", "Emoji"), _btn("ascii", "ASCII"), _btn("hybrid", "Hybrid")],
            [
                {"text": "⬅️ Назад", "data": "gemini:ggen_open:diag"},
                {"text": ("× Закрыть" if is_min else "✖️ Закрыть"), "data": "gemini:gtheme_close"},
            ],
        ]
        text = self._apply_ui_theme_text("\n".join(lines), promote_leading=True)
        if self._rich_enabled():
            prem_state = "вкл" if bool(self.config.get("premium_emojis", True)) else "выкл"
            meta_rows = [
                '<tr><th>Параметр</th><th>Значение</th></tr>',
                f"<tr><td>Режим</td><td><code>{utils.escape_html(labels.get(curr, curr))}</code></td></tr>",
                f"<tr><td>Премиум-эмодзи</td><td>{prem_state}</td></tr>",
            ]
            rich_sections = [
                self._apply_ui_theme_text(f"<h3>{self._ui_icon('paint', '🎨')} ThemeMod</h3>", promote_leading=False),
                f'<table bordered compact>{"".join(meta_rows)}</table>',
                self._apply_ui_theme_text(
                    f"<h4>Превью шапки <code>{utils.escape_html(self._hint('g', html=False))}</code></h4>",
                    promote_leading=False,
                ),
                f"<blockquote>{preview}</blockquote>",
            ]
            if notice:
                rich_sections.append(self._apply_ui_theme_text(f"<blockquote>{notice}</blockquote>", promote_leading=False))
            rich_sections.append(btns)
            rich_sections.append(self._apply_ui_theme_text(
                "<details><summary>Быстрая смена</summary>\n\n"
                "<p><code>.gcfg theme minimal | premium | emoji | ascii | hybrid</code></p>\n\n</details>",
                promote_leading=False,
            ))
            text = self._rich_panel_text(text, rich_sections)
        return text, self._theme_buttons(btns)

    async def _gtheme_callback_dispatch(self, call: InlineCall, action: str, parts: list):
        if action == "gtheme_close":
            await self._close_fast_panel_call(call, "<b>Выбор темы закрыт.</b>")
            return
        if action == "gtheme_set":
            target = (parts[2] if len(parts) > 2 else "minimal").lower()
            if target not in {"minimal", "premium", "emoji", "ascii", "hybrid"}:
                return await call.answer("Неизвестная тема", show_alert=True)
            self.config["ui_theme"] = target
            self.config["premium_emojis"] = target in {"premium", "hybrid", "minimal"}
            self._cached_is_premium = None
            text, btns = self._gtheme_view(notice=f"Активирована тема <code>{target}</code>")
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer(f"Тема: {target}")

    async def gtheme(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message) or "").strip()
        sub = args.split()[0].lower() if args else ""
        if sub and (sub.isdigit() or sub in {"reindex", "index", "download", "delete", "list"}):
            return await self.gthemes(message, raw_args)
        if sub:
            aliases = {
                "min": "minimal", "minimal": "minimal", "compact": "minimal", "clean": "minimal",
                "prem": "premium", "premium": "premium", "tg": "premium", "tgp": "premium",
                "std": "emoji", "standard": "emoji", "emoji": "emoji",
                "ascii": "ascii", "plain": "ascii",
                "hybrid": "hybrid", "mix": "hybrid",
            }
            target = aliases.get(sub)
            if not target:
                return await self._ui_answer(message, "⚠️ Доступные темы: <code>minimal</code>, <code>premium</code>, <code>emoji</code>, <code>ascii</code>, <code>hybrid</code>")
            self.config["ui_theme"] = target
            self.config["premium_emojis"] = target in {"premium", "hybrid", "minimal"}
            self._cached_is_premium = None
            text, _ = self._gtheme_view(notice=f"Тема переключена на <code>{target}</code>")
            return await self._ui_answer(message, text)
        text, btns = self._gtheme_view()
        await self._open_fast_panel(message, text, btns)
