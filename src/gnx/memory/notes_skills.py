"""Заметки ИИ, навыки и сборка системной инструкции."""

import re
import time
import datetime
import contextlib
from heroku import utils
from heroku.inline.types import InlineCall
from ..base import (AI_SKILLS_FILE, DB_AI_NOTES_KEY, DB_AI_SKILLS_KEY, DEFAULT_AI_SKILLS,
                    SECRETS_DIRECTIVE_RU, logger)


class MemoryNotesSkillsMixin:

    def _get_ai_notes(self, chat_key: str) -> list:
        if not hasattr(self, "ai_notes") or not isinstance(self.ai_notes, dict):
            self.ai_notes = {}
        notes = self.ai_notes.get(str(chat_key), [])
        if not isinstance(notes, list):
            return []
        reindexed = False
        for idx, n in enumerate(notes, 1):
            if isinstance(n, dict):
                if n.get("id") != idx:
                    n["id"] = idx
                    reindexed = True
        if reindexed:
            self.ai_notes[str(chat_key)] = notes
            self._save_ai_notes()
        return list(notes)

    def _save_ai_notes(self):
        if hasattr(self, "db") and self.db:
            self.db.set(self.strings["name"], DB_AI_NOTES_KEY, self.ai_notes)

    def _add_ai_note(self, chat_key: str, text: str) -> dict:
        clean = utils.remove_html(str(text or "")).strip()
        if not clean:
            return None
        clean = clean[:250]
        chat_key = str(chat_key)
        notes = self._get_ai_notes(chat_key)
        for n in notes:
            if n.get("text", "").strip().lower() == clean.lower():
                return n
        max_notes = max(1, min(int(self.config.get("ai_notes_max", 5) or 5), 20))
        new_note = {
            "id": len(notes) + 1,
            "text": clean,
            "ts": int(time.time()),
        }
        notes.append(new_note)
        if len(notes) > max_notes:
            notes = notes[-max_notes:]
        for idx, n in enumerate(notes, 1):
            n["id"] = idx
            if n.get("text") == clean:
                new_note = n
        self.ai_notes[chat_key] = notes
        self._save_ai_notes()
        return new_note

    def _delete_ai_note(self, chat_key: str, note_identifier) -> bool:
        chat_key = str(chat_key)
        notes = self._get_ai_notes(chat_key)
        if not notes:
            return False
        target_idx = None
        try:
            num = int(str(note_identifier).strip())
            for i, n in enumerate(notes):
                if n.get("id") == num or (i + 1) == num:
                    target_idx = i
                    break
        except (ValueError, TypeError):
            q = str(note_identifier).strip().lower()
            for i, n in enumerate(notes):
                if q in n.get("text", "").lower():
                    target_idx = i
                    break
        if target_idx is not None:
            notes.pop(target_idx)
            for idx, n in enumerate(notes, 1):
                n["id"] = idx
            self.ai_notes[chat_key] = notes
            self._save_ai_notes()
            return True
        return False

    def _clear_ai_notes(self, chat_key: str) -> int:
        chat_key = str(chat_key)
        notes = self._get_ai_notes(chat_key)
        cnt = len(notes)
        if chat_key in self.ai_notes:
            self.ai_notes.pop(chat_key, None)
            self._save_ai_notes()
        return cnt

    def _extract_and_apply_ai_notes(self, chat_key: str, text: str, apply: bool = True) -> tuple:
        if not text or not self.config.get("ai_notes", True):
            return text, []
        events = []
        add_patterns = [
            r'\[(?:NOTE|ЗАМЕТКА):\s{0,50}([^\]\n]{1,1000})\]',
            r'【(?:NOTE|ЗАМЕТКА):\s{0,50}([^】\n]{1,1000})】',
        ]
        del_patterns = [
            r'\[(?:DEL_NOTE|DELETE_NOTE|DELNOTE|УДАЛИТЬ_ЗАМЕТКУ):\s{0,50}(\d{1,9})\]',
            r'【(?:DEL_NOTE|DELETE_NOTE|DELNOTE|УДАЛИТЬ_ЗАМЕТКУ):\s{0,50}(\d{1,9})】',
        ]
        if apply:
            for pat in add_patterns:
                for m in re.finditer(pat, text, re.IGNORECASE):
                    note_text = m.group(1).strip()
                    if note_text:
                        saved = self._add_ai_note(chat_key, note_text)
                        if saved:
                            events.append(("add", saved["text"]))
            for pat in del_patterns:
                for m in re.finditer(pat, text, re.IGNORECASE):
                    note_num = m.group(1).strip()
                    if note_num:
                        if self._delete_ai_note(chat_key, note_num):
                            events.append(("del", note_num))
        cleaned = text
        for pat in add_patterns + del_patterns:
            cleaned = re.sub(pat, '', cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r'\n{3,}', '\n\n', cleaned).strip()
        return (cleaned or text), events


    def _get_ai_skills(self) -> list:
        if not hasattr(self, "ai_skills") or not isinstance(self.ai_skills, list):
            if hasattr(self, "db") and self.db:
                stored = self.db.get(self.strings["name"], DB_AI_SKILLS_KEY, None)
                if stored is None:
                    self.ai_skills = list(DEFAULT_AI_SKILLS)
                    self.db.set(self.strings["name"], DB_AI_SKILLS_KEY, self.ai_skills)
                    self._sync_ai_skills_file()
                else:
                    self.ai_skills = list(stored or [])
            else:
                self.ai_skills = list(DEFAULT_AI_SKILLS)
        return list(self.ai_skills)

    def _save_ai_skills(self) -> None:
        if hasattr(self, "db") and self.db:
            self.db.set(self.strings["name"], DB_AI_SKILLS_KEY, self.ai_skills or [])
        self._sync_ai_skills_file()

    def _sync_ai_skills_file(self) -> None:
        skills = self._get_ai_skills()
        lines = [
            "# 🛠 AI Custom Skills: Библиотека кастомных навыков и процедур ИИ\n",
            "Этот документ содержит рабочие рецепты, пошаговые инструкции и алгоритмы, сохранённые ИИ или пользователем.",
            "В отличие от системных действий моста (нативно доступных в MCP telegram-bridge), здесь собраны персональные приёмы работы.\n",
            "## 1. Как ИИ использует эту библиотеку",
            "1. **Автоматическое применение**: краткий перечень активных навыков передаётся тебе в системный контекст. Когда ты видишь задачу, подходящую под один из навыков, изучи его алгоритм и следуй ему.",
            "2. **Чтение полного навыка**: используй действие `{\"action\": \"session.skill.get\", \"name\": \"имя_или_номер\"}`.",
            "3. **Создание нового навыка**: если ты выработал эффективный рабочий алгоритм или процедуру, сохрани его:",
            "   ```json",
            "   {\"action\": \"session.skill.create\", \"name\": \"название\", \"description\": \"краткое описание\", \"content\": \"пошаговая инструкция\"}",
            "   ```",
            "4. **Удаление навыка**: `{\"action\": \"session.skill.delete\", \"name\": \"имя_или_номер\"}`.\n",
            "## 2. Управление через Telegram",
            "- `.ggen skills` - список всех сохранённых навыков с их номерами.",
            "- `.ggen skills show <номер/имя>` - детальный просмотр инструкции навыка.",
            "- `.ggen skills del <номер/имя>` - **удаление навыка по номеру** (например, `.ggen skills del 1`) или по имени.",
            "- `.ggen skills add <имя> <описание> | <инструкция>` - ручное добавление навыка.",
            "- `.ggen skills clear` - полная очистка библиотеки.",
            "- `.ggen skills export` - экспорт всех навыков и настроек моста в файл `.json`.",
            "- `.ggen skills import` - импорт из файла (ответом на сообщение).\n",
            "---\n",
            "## 3. Реестр активных навыков\n",
        ]
        if not skills:
            lines.append("*(Библиотека навыков пока пуста. ИИ или пользователь могут добавить первый навык!)*\n")
        else:
            for idx, s in enumerate(skills, 1):
                name = utils.escape_html(s.get("name", f"skill_{idx}"))
                desc = utils.escape_html(s.get("description", ""))
                content = s.get("content", "").strip()
                created = time.strftime("%Y-%m-%d %H:%M", time.localtime(s.get("created_at", time.time())))
                lines.append(f"## {idx}. `{name}`\n")
                if desc:
                    lines.append(f"**Описание:** {desc}\n")
                lines.append(f"**Создан:** {created}\n\n**Инструкция:**\n```\n{content}\n```\n\n---\n")

        skills_path = AI_SKILLS_FILE
        try:
            with open(skills_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
        except Exception as exc:
            logger.debug("Error writing AI_SKILLS.md: %s", exc)

    def _add_or_update_ai_skill(self, name: str, description: str, content: str) -> dict:
        name_clean = re.sub(r'[^a-zA-Z0-9_\-а-яА-ЯёЁ]', '_', str(name or '').strip())[:64]
        if not name_clean:
            raise ValueError("Имя навыка не может быть пустым.")
        desc_clean = utils.remove_html(str(description or '')).strip()[:300]
        content_clean = str(content or '').strip()
        if not content_clean:
            raise ValueError("Содержимое (инструкция) навыка не может быть пустым.")

        skills = self._get_ai_skills()
        existing = None
        for s in skills:
            if s.get("name", "").lower() == name_clean.lower():
                existing = s
                break

        now = int(time.time())
        if existing:
            existing["description"] = desc_clean
            existing["content"] = content_clean
            existing["updated_at"] = now
            res = existing
        else:
            existing_ids = [s.get("id", 0) for s in skills]
            next_id = (max(existing_ids) + 1) if existing_ids else 1
            new_skill = {
                "id": next_id,
                "name": name_clean,
                "description": desc_clean,
                "content": content_clean,
                "enabled": True,
                "created_at": now,
                "updated_at": now,
            }
            skills.append(new_skill)
            res = new_skill

        self.ai_skills = skills
        self._save_ai_skills()
        return res

    def _toggle_ai_skill(self, identifier) -> dict | None:
        skills = self._get_ai_skills()
        skill = self._get_ai_skill(identifier)
        if not skill:
            return None
        idx = next((i for i, s in enumerate(skills) if s.get("name", "").lower() == skill.get("name", "").lower()), None)
        if idx is None:
            return None
        skills[idx]["enabled"] = not bool(skills[idx].get("enabled", True))
        skills[idx]["updated_at"] = int(time.time())
        self.ai_skills = skills
        self._save_ai_skills()
        return skills[idx]

    def _edit_ai_skill(self, identifier, field: str, value: str) -> dict | None:
        skills = self._get_ai_skills()
        skill = self._get_ai_skill(identifier)
        if not skill:
            return None
        idx = next((i for i, s in enumerate(skills) if s.get("name", "").lower() == skill.get("name", "").lower()), None)
        if idx is None:
            return None
        f_low = str(field or "").strip().lower()
        val = str(value or "").strip()
        if not val:
            raise ValueError("Новое значение не может быть пустым.")
        if f_low in {"name", "имя"}:
            name_clean = re.sub(r'[^a-zA-Z0-9_\-а-яА-ЯёЁ]', '_', val)[:64]
            if not name_clean:
                raise ValueError("Некорректное имя навыка.")
            skills[idx]["name"] = name_clean
        elif f_low in {"desc", "description", "описание"}:
            skills[idx]["description"] = utils.remove_html(val).strip()[:300]
        elif f_low in {"content", "text", "body", "instructions", "инструкция", "текст"}:
            skills[idx]["content"] = val
        else:
            raise ValueError("Доступные поля для редактирования: name, desc, content")
        skills[idx]["updated_at"] = int(time.time())
        self.ai_skills = skills
        self._save_ai_skills()
        return skills[idx]

    def _parse_md_skill(self, raw_md: str, fallback_name: str = "imported_skill") -> dict | None:
        text = str(raw_md or "").strip()
        if not text:
            return None
        title_m = re.search(r'^#{1,3}\s+(?:\d+\.\s*)?`?([^\n`]+)`?', text, re.MULTILINE)
        name = title_m.group(1).strip() if title_m else fallback_name
        desc_m = re.search(r'\*\*(?:Описание|Description):\*\*\s*(.+)', text, re.IGNORECASE)
        desc = desc_m.group(1).strip() if desc_m else ""
        code_m = re.search(r'```[^\n]*\n(.*?)```', text, re.DOTALL)
        if code_m:
            content = code_m.group(1).strip()
        else:
            body_lines = [
                ln for ln in text.splitlines()
                if not re.match(r'^#{1,3}\s+', ln) and not re.match(r'^\*\*(?:Описание|Description|Создан|Created):\*\*', ln, re.IGNORECASE)
            ]
            content = "\n".join(body_lines).strip()
        if not name or not content:
            return None
        return {"name": name, "description": desc, "content": content}

    def _delete_ai_skill(self, identifier) -> dict | None:
        skills = self._get_ai_skills()
        if not skills:
            return None
        target_idx = None
        raw_str = str(identifier or "").strip()
        if not raw_str:
            return None

        if raw_str.isdigit():
            num = int(raw_str)
            if 1 <= num <= len(skills):
                target_idx = num - 1
            else:
                for i, s in enumerate(skills):
                    if s.get("id") == num:
                        target_idx = i
                        break

        if target_idx is None:
            raw_low = raw_str.lower()
            for i, s in enumerate(skills):
                if s.get("name", "").lower() == raw_low:
                    target_idx = i
                    break

        if target_idx is not None:
            removed = skills.pop(target_idx)
            self.ai_skills = skills
            self._save_ai_skills()
            return removed
        return None

    def _get_ai_skill(self, identifier) -> dict | None:
        skills = self._get_ai_skills()
        if not skills:
            return None
        raw_str = str(identifier or "").strip()
        if not raw_str:
            return None
        if raw_str.isdigit():
            num = int(raw_str)
            if 1 <= num <= len(skills):
                return skills[num - 1]
            for s in skills:
                if s.get("id") == num:
                    return s
        raw_low = raw_str.lower()
        for s in skills:
            if s.get("name", "").lower() == raw_low:
                return s
        return None

    def _clear_ai_skills(self) -> int:
        skills = self._get_ai_skills()
        cnt = len(skills)
        self.ai_skills = []
        self._save_ai_skills()
        return cnt

    @staticmethod
    def _with_secrets_directive(text) -> str:
        text = (text.strip() if isinstance(text, str) else "") or ""
        text = text.replace(SECRETS_DIRECTIVE_RU, "").strip()
        return f"{text}\n\n{SECRETS_DIRECTIVE_RU}" if text else SECRETS_DIRECTIVE_RU

    def _current_time_directive(self) -> str:
        tz = None
        if hasattr(self, "_get_user_tz"):
            with contextlib.suppress(Exception):
                tz = self._get_user_tz()
        if tz is None:
            tz = datetime.timezone.utc
        now = datetime.datetime.now(tz)
        raw_offset = now.strftime("%z")
        if len(raw_offset) == 5 and raw_offset[0] in ("+", "-"):
            offset_str = f"UTC{raw_offset[:3]}:{raw_offset[3:]}"
        else:
            offset_str = "UTC"
        weekdays = (
            "понедельник",
            "вторник",
            "среда",
            "четверг",
            "пятница",
            "суббота",
            "воскресенье",
        )
        weekday = weekdays[now.weekday()]
        return (
            f"[CURRENT_TIME]: {now.strftime('%Y-%m-%d %H:%M')} ({weekday}, {offset_str}). "
            "Используй это локальное время пользователя, а не системное/UTC время среды."
        )

    def _enrich_system_instruction(self, base_instruct: str, history_key: str, memory: bool = True) -> str:
        sys_instruct = (base_instruct.strip() if isinstance(base_instruct, str) else "") or ""

        if self.knowledge_base:
            kb_facts = "\n".join(f"- {fact}" for fact in self.knowledge_base)
            kb_addition = f"\n\n[KB_FACTS]:\n{kb_facts}"
            sys_instruct = (sys_instruct + kb_addition) if sys_instruct else kb_addition.strip()

        if memory and self.config.get("inject_notes", True):
            notes = self._get_ai_notes(history_key)
            if notes:
                notes_lines = "\n".join(f"{i+1}. {n['text']}" for i, n in enumerate(notes))
                notes_block = f"\n\n[PINNED_NOTES] (учитывай молча, не зачитывай без просьбы):\n{notes_lines}"
                sys_instruct = (sys_instruct + notes_block) if sys_instruct else notes_block.strip()

        if memory and self.config.get("ai_notes", True):
            notes_guide = "\n\n[NOTES_DIRECTIVE]: Важные факты вне окна сохраняй тегом [NOTE: текст], устаревшие удаляй [DEL_NOTE: №] в конце ответа (теги скрыты от пользователя)."
            sys_instruct = (sys_instruct + notes_guide) if sys_instruct else notes_guide.strip()

        if memory and getattr(self, "themes_engine", None) and self.config.get("vector_memory", True):
            vec_guide = (
                "\n\n[ARCHIVE_MEMORY]: Для поиска старых диалогов вне окна (.gmem themes) вызывай "
                "{\"action\": \"session.memory.search\", \"query\": \"...\", \"limit\": 5} "
                "или чтение главы {\"action\": \"session.memory.search\", \"theme_id\": N}."
            )
            sys_instruct = (sys_instruct + vec_guide) if sys_instruct else vec_guide.strip()

        if self._user_is_premium():
            tgp_injection = self._get_tgp_prompt_injection()
            if tgp_injection and "[TGP_EMOJIS]" not in sys_instruct and "ДОСТУПНЫЕ PREMIUM ЭМОДЗИ (TGP):" not in sys_instruct:
                sys_instruct = (sys_instruct + f"\n\n{tgp_injection}") if sys_instruct else tgp_injection

        skills = [s for s in self._get_ai_skills() if s.get("enabled", True)]
        if skills:
            skills_lines = "\n".join(f"{i+1}. {s['name']} - {s.get('description', '')}" for i, s in enumerate(skills))
            skills_block = f"\n\n[SKILLS ({AI_SKILLS_FILE}) - применяй по контексту; полный текст через session.skill.get]:\n{skills_lines}"
            sys_instruct = (sys_instruct + skills_block) if sys_instruct else skills_block.strip()

        if hasattr(self, "_rich_enabled") and self._rich_enabled() and "[RICH_FORMAT]" not in sys_instruct:
            rich_guide = (
                "\n\n[RICH_FORMAT]: Ответ рендерится в Telegram Rich (Markdown + LaTeX $...$/$$...$$, таблицы, "
                "чеклисты - [x], сноски [^1], <tg-time unix=\"...\" format=\"r\">). "
                "Для вложения файлов/фото/видео/аудио/коллажей прямо в ответ вызывай telegram_rich_attach; "
                "для отдельного Rich-поста с картой <tg-map> - telegram_rich_send."
            )
            sys_instruct = (sys_instruct + rich_guide) if sys_instruct else rich_guide.strip()

        if "[CURRENT_TIME]:" not in sys_instruct:
            time_block = self._current_time_directive()
            sys_instruct = (sys_instruct + f"\n\n{time_block}") if sys_instruct else time_block

        return self._with_secrets_directive(sys_instruct)

    def _gnotes_view(self, chat_key: str) -> tuple:
        notes = self._get_ai_notes(chat_key)
        max_notes = max(1, min(int(self.config.get("ai_notes_max", 5) or 5), 20))
        note_icon = self._ui_icon("note", "📝")

        if not notes:
            if self._is_ascii_layout():
                body = self._ui_ascii_panel(
                    "A I  •  N O T E S",
                    [[
                        f"{note_icon} <b>Личные заметки ИИ:</b> [0/{max_notes}]",
                        "<i>Заметок пока нет. Добавьте вручную:</i> <code>.gmem notes add текст</code>",
                    ]],
                )
            else:
                body = (
                    f"{note_icon} <b>Личные заметки ИИ (память вне окна):</b> [0/{max_notes}]\n\n"
                    f"<i>Заметок пока нет. ИИ может сохранять важные факты через тег <code>[NOTE: текст]</code>, "
                    f"или вы можете добавить заметку вручную:</i>\n"
                    f"<code>.gmem notes add текст заметки</code>"
                )
            btns = [
                [
                    {"text": "⬅️ Назад", "data": "gemini:ggen_open:mem"},
                    {"text": "🔄 Обновить", "data": f"gemini:gnotes_refresh:{chat_key}"},
                    {"text": "❌ Закрыть", "data": "gemini:gnotes_close", "callback": self._gnotes_close_cb},
                ]
            ]
            return self._apply_ui_theme_text(body, promote_leading=True), self._theme_buttons(btns)

        note_items = []
        del_btns_row = []
        import datetime
        for idx, n in enumerate(notes, 1):
            txt = utils.escape_html(n.get("text", ""))
            ts_str = ""
            if n.get("ts"):
                with contextlib.suppress(Exception):
                    dt = datetime.datetime.fromtimestamp(n["ts"], self._get_user_tz())
                    ts_str = f" <i>({dt.strftime('%d.%m %H:%M')})</i>"
            note_items.append(f"<b>{idx}.</b> {txt}{ts_str}")
            del_btns_row.append({"text": f"❌ #{idx}", "data": f"gemini:gnotes_del:{chat_key}:{idx}"})

        if self._is_ascii_layout():
            body = (
                self._ui_ascii_panel(
                    "A I  •  N O T E S",
                    [[f"{note_icon} <b>Заметки ИИ:</b> [{len(notes)}/{max_notes}]"], note_items],
                )
                + "\n\n<i>Удалить:</i> <code>.gmem notes del &lt;номер&gt;</code> · <code>.gmem notes clear</code>"
            )
        else:
            lines = [
                f"{note_icon} <b>Личные заметки ИИ (память вне окна):</b> [{len(notes)}/{max_notes}]",
                "<i>Эти заметки сохраняются независимо от размера контекстного окна и передаются в каждый запрос.</i>\n",
                *note_items,
                "\n<i>Удалить заметку:</i> <code>.gmem notes del <номер></code> <i>или кнопкой ниже.</i>",
                "<i>Очистить все заметки:</i> <code>.gmem notes clear</code>",
            ]
            body = "\n".join(lines)

        chunked_del_btns = [del_btns_row[i:i+4] for i in range(0, len(del_btns_row), 4)]
        action_row = [
            {"text": "🗑 Очистить всё", "data": f"gemini:gnotes_clear:{chat_key}"},
            {"text": "🔄 Обновить", "data": f"gemini:gnotes_refresh:{chat_key}"},
        ]
        nav_row = [
            {"text": "⬅️ Назад", "data": "gemini:ggen_open:mem"},
            {"text": "❌ Закрыть", "data": "gemini:gnotes_close", "callback": self._gnotes_close_cb},
        ]
        btns = chunked_del_btns + [action_row, nav_row]
        text = self._apply_ui_theme_text(body, promote_leading=True)
        if self._rich_enabled():
            tbl_rows = ['<tr><th align="center">#</th><th>Заметка</th><th align="center">Дата</th></tr>']
            for idx, n in enumerate(notes, 1):
                raw_txt = str(n.get("text", "") or "")
                shown_txt = raw_txt if len(raw_txt) <= 220 else raw_txt[:219] + "…"
                txt = utils.escape_html(shown_txt)
                date_str = "-"
                if n.get("ts"):
                    with contextlib.suppress(Exception):
                        dt = datetime.datetime.fromtimestamp(n["ts"], self._get_user_tz())
                        date_str = dt.strftime("%d.%m %H:%M")
                tbl_rows.append(
                    f'<tr><td align="center"><code>{idx}</code></td>'
                    f'<td>{txt}</td>'
                    f'<td align="center"><i>{date_str}</i></td></tr>'
                )
            table_html = f'<table bordered striped compact>{"".join(tbl_rows)}</table>'
            rich_sections = [
                self._apply_ui_theme_text(f"<h3>{note_icon} Заметки ИИ ({len(notes)}/{max_notes})</h3>", promote_leading=False),
                table_html,
                btns,
                self._apply_ui_theme_text(
                    "<details><summary>Команды</summary>\n\n"
                    "<p><code>.gmem notes add &lt;текст&gt;</code> · "
                    "<code>.gmem notes del &lt;номер&gt;</code> · "
                    "<code>.gmem notes clear</code></p>\n\n</details>",
                    promote_leading=False,
                ),
            ]
            text = self._rich_panel_text(text, rich_sections)
        return text, self._theme_buttons(btns)

    async def _gnotes_close_cb(self, call: InlineCall):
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
