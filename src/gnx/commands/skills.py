""".gskills и его панели."""

import re
import io
import time
import json
import contextlib
from heroku import utils
from heroku.inline.types import InlineCall
from herokutl.tl.types import Message
from typing import Any
from ..base import AI_SKILLS_FILE


class CommandsSkillsMixin:
    def _store_inline_form_ref(self, form, refs_attr: str = "_inline_form_refs"):
        with contextlib.suppress(Exception):
            refs = getattr(self, refs_attr, None)
            if refs is None:
                refs = {}
                setattr(self, refs_attr, refs)
            unit = (getattr(self.inline, "_units", {}) or {}).get(getattr(form, "unit_id", None))
            inline_mid = getattr(form, "inline_message_id", None)
            if inline_mid is not None and isinstance(unit, dict) and unit.get("chat") and unit.get("message_id"):
                refs[inline_mid] = (unit["chat"], unit["message_id"])
                if len(refs) > 40:
                    refs.pop(next(iter(refs)), None)

    def _resolve_inline_call_chat_id(self, call: InlineCall, refs_attr: str = "_inline_form_refs") -> Any:
        unit = (getattr(self.inline, "_units", {}) or {}).get(getattr(call, "unit_id", None))
        if isinstance(unit, dict) and unit.get("chat"):
            return unit["chat"]
        inline_mid = getattr(call, "inline_message_id", None)
        if inline_mid is not None:
            for u in list((getattr(self.inline, "_units", {}) or {}).values()):
                if isinstance(u, dict) and u.get("inline_message_id") == inline_mid and u.get("chat"):
                    return u["chat"]
            ref = (getattr(self, refs_attr, None) or {}).get(inline_mid)
            if ref:
                return ref[0]
        return getattr(call, "chat_id", None) or self.me.id

    async def _delete_inline_call_message(self, call: InlineCall, fallback_text: str, refs_attr: str = "_inline_form_refs"):
        with contextlib.suppress(Exception):
            await call.answer("Закрыто")
        deleted = False
        if getattr(call, "unit_id", None):
            with contextlib.suppress(Exception):
                deleted = bool(await call.delete())
        if not deleted:
            inline_mid = getattr(call, "inline_message_id", None)
            if inline_mid is not None:
                units = getattr(self.inline, "_units", {}) or {}
                for u in list(units.values()):
                    if isinstance(u, dict) and u.get("inline_message_id") == inline_mid and u.get("chat") and u.get("message_id"):
                        with contextlib.suppress(Exception):
                            await self.client.delete_messages(u["chat"], u["message_id"])
                            deleted = True
                        break
                if not deleted:
                    ref = (getattr(self, refs_attr, None) or {}).pop(inline_mid, None)
                    if ref:
                        with contextlib.suppress(Exception):
                            await self.client.delete_messages(ref[0], ref[1])
                            deleted = True
        if not deleted and getattr(call, "chat_id", None) and getattr(call, "message_id", None):
            with contextlib.suppress(Exception):
                await self.client.delete_messages(call.chat_id, call.message_id)
                deleted = True
        if not deleted:
            with contextlib.suppress(Exception):
                await call.edit(self._own_prefix(fallback_text), reply_markup=None)

    def _build_skill_export_file(self, skill: dict) -> io.BytesIO:
        payload = {
            "format": "gemini_skill_single",
            "version": 2,
            "exported_at": int(time.time()),
            "name": skill.get("name", ""),
            "description": skill.get("description", ""),
            "content": skill.get("content", ""),
            "enabled": bool(skill.get("enabled", True)),
        }
        buf = io.BytesIO(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
        safe_fn = re.sub(r"[^a-zA-Z0-9_\-]", "_", str(skill.get("name") or "skill"))[:40]
        buf.name = f"gemini_skill_{safe_fn}.json"
        return buf

    def _gskills_list_view(self, page: int = 1, notice: str = "") -> tuple:
        skills = self._get_ai_skills()
        per_page = 8
        total = len(skills)
        total_pages = max(1, (total + per_page - 1) // per_page)
        page = max(1, min(int(page or 1), total_pages))
        if not skills:
            text = (
                f"{self._ui_icon('skills', '🧩')} <b>Библиотека кастомных навыков ИИ</b>\n\n"
                "<i>Пока пуста. Добавьте навык вручную или импортируйте из файла:</i>\n"
                "• <code>.gcfg skills add &lt;имя&gt; &lt;описание&gt; | &lt;инструкция&gt;</code>\n"
                "• <code>.gcfg skills import</code> <i>(ответом на .json / .md)</i>"
            )
            if notice:
                text += f"\n\n{self._ui_icon('info', 'ℹ️')} {notice}"
            btns = [
                [
                    {"text": "🔄 Обновить", "data": "gemini:gskills_page:1"},
                    {"text": "✖️ Закрыть", "callback": self._gskills_close_cb},
                ],
                [
                    {"text": "⬅️ Назад", "data": "gemini:ggen_open:tools"},
                    {"text": "🔌 Панель MCP", "data": "gemini:gmcp_home"},
                ],
            ]
            return self._apply_ui_theme_text(text, promote_leading=True), self._theme_buttons(btns)

        active_cnt = sum(1 for s in skills if s.get("enabled", True))
        start = (page - 1) * per_page
        chunk = skills[start : start + per_page]
        sec_items = []
        btns = []
        row = []
        for offset, s in enumerate(chunk):
            idx = start + offset + 1
            en = s.get("enabled", True)
            btn_icon = "✅" if en else "⏸"
            line_icon = self._ui_icon("ok", "✅") if en else "⏸"
            name = utils.escape_html(s.get("name", f"skill_{idx}"))
            desc = utils.escape_html(s.get("description", ""))
            line = f"{line_icon} <b>#{idx}</b> <code>{name}</code>"
            if desc:
                line += f" - <i>{desc[:80]}</i>"
            sec_items.append(line)
            short_lbl = f"{btn_icon} #{idx} {str(s.get('name', ''))[:14]}"
            row.append({"text": short_lbl, "data": f"gemini:gskills_show:{idx}:{page}"})
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)

        if self._is_ascii_layout():
            meta_line = f"{self._ui_icon('skills', '◈')} <b>Активно:</b> <code>{active_cnt}/{total}</code> · стр. <code>{page}/{total_pages}</code>"
            lines = [self._ui_ascii_panel("A I  •  S K I L L S", [[meta_line], sec_items])]
        else:
            lines = [
                f"{self._ui_icon('skills', '🧩')} <b>Кастомные навыки ИИ</b> <i>(активно {active_cnt}/{total} · стр. {page}/{total_pages})</i>\n"
            ] + sec_items

        if notice:
            lines.append(f"\nℹ️ {notice}")
        lines.append("\n<i>Команды:</i> <code>.gcfg skills add</code> · <code>.gcfg skills edit</code> · <code>.gcfg skills export [№|имя]</code> · <code>.gcfg skills import</code>")

        nav = []
        if page > 1:
            nav.append({"text": "◀️", "data": f"gemini:gskills_page:{page - 1}"})
        if total_pages > 1:
            nav.append({"text": f"{page}/{total_pages}", "data": "gemini:noop"})
        if page < total_pages:
            nav.append({"text": "▶️", "data": f"gemini:gskills_page:{page + 1}"})
        if nav:
            btns.append(nav)

        btns.append([
            {"text": "📦 Экспорт всех", "data": "gemini:gskills_expall"},
            {"text": "🔄 Обновить", "data": f"gemini:gskills_page:{page}"},
            {"text": "✖️ Закрыть", "callback": self._gskills_close_cb},
        ])
        btns.append([
            {"text": "⬅️ Назад", "data": "gemini:ggen_open:tools"},
            {"text": "🔌 Панель MCP", "data": "gemini:gmcp_home"},
        ])
        text = self._apply_ui_theme_text("\n".join(lines), promote_leading=True)
        if self._rich_enabled():
            tbl_rows = ['<tr><th align="center">#</th><th align="center">Ст.</th><th>Навык</th><th>Описание</th></tr>']
            for offset, s in enumerate(chunk):
                idx = start + offset + 1
                st = "✓" if s.get("enabled", True) else "⏸"
                name = utils.escape_html(s.get("name", f"skill_{idx}"))
                desc = utils.escape_html(str(s.get("description", "") or "")[:60])
                tbl_rows.append(
                    f'<tr><td align="center"><code>{idx}</code></td>'
                    f'<td align="center">{st}</td>'
                    f'<td><code>{name}</code></td>'
                    f'<td><i>{desc or "-"}</i></td></tr>'
                )
            rich_sections = [
                self._apply_ui_theme_text(f"<h3>{self._ui_icon('skills', '🧩')} Навыки ИИ</h3>", promote_leading=False),
                f"<p>Активно <b>{active_cnt}/{total}</b> · стр. <code>{page}/{total_pages}</code></p>",
                f'<table bordered striped compact>{"".join(tbl_rows)}</table>',
            ]
            if notice:
                rich_sections.append(self._apply_ui_theme_text(f"<blockquote>{notice}</blockquote>", promote_leading=False))
            rich_sections.append(btns)
            rich_sections.append(self._apply_ui_theme_text(
                "<details><summary>Команды</summary>\n\n"
                "<p><code>.gcfg skills add</code> · <code>.gcfg skills edit</code> · "
                "<code>.gcfg skills export [№|имя]</code> · <code>.gcfg skills import</code></p>\n\n</details>",
                promote_leading=False,
            ))
            text = self._rich_panel_text(text, rich_sections)
        return text, self._theme_buttons(btns)

    def _gskills_detail_view(self, idx: int, page: int = 1, notice: str = "") -> tuple:
        skills = self._get_ai_skills()
        if not (1 <= idx <= len(skills)):
            return self._gskills_list_view(page=page, notice="Навык не найден.")
        skill = skills[idx - 1]
        en = bool(skill.get("enabled", True))
        name = utils.escape_html(skill.get("name", ""))
        desc = utils.escape_html(skill.get("description", ""))
        content = utils.escape_html(skill.get("content", ""))
        if len(content) > 2200:
            content = content[:2180] + "\n... [обрезано]"
        created = time.strftime("%Y-%m-%d %H:%M", time.localtime(skill.get("created_at", time.time())))
        st_dot = f"{self._ui_icon('green_dot', '🟢')} ВКЛ" if en else "⏸ ВЫКЛ"
        lines = [
            f"{self._ui_icon('skills', '🧩')} <b>Навык #{idx}:</b> <code>{name}</code> ({st_dot})",
        ]
        if desc:
            lines.append(f"<b>Описание:</b> {desc}")
        lines.append(f"<b>Создан:</b> {created}\n")
        lines.append(f"<b>Инструкция:</b>\n<pre>{content}</pre>")
        if notice:
            lines.append(f"\n{self._ui_icon('info', 'ℹ️')} {notice}")
        btns = [
            [
                {"text": "⏸ Выключить" if en else "✅ Включить", "data": f"gemini:gskills_toggle:{idx}:{page}"},
                {"text": "📤 Экспорт", "data": f"gemini:gskills_exp:{idx}:{page}"},
                {"text": "🗑 Удалить", "data": f"gemini:gskills_del:{idx}:{page}"},
            ],
            [
                {"text": "◀️ К списку", "data": f"gemini:gskills_page:{page}"},
                {"text": "✖️ Закрыть", "callback": self._gskills_close_cb},
            ],
        ]
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    async def _gskills_close_cb(self, call: InlineCall):
        await self._delete_inline_call_message(call, self._apply_ui_theme_text("🛠 <b>Панель навыков закрыта.</b>", promote_leading=True), refs_attr="_gskills_form_refs")

    async def _gskills_callback_dispatch(self, call: InlineCall, action: str, parts: list):
        if action == "gskills_close":
            return await self._gskills_close_cb(call)
        if action == "gskills_page":
            page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
            text, btns = self._gskills_list_view(page=page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return
        if action == "gskills_show":
            idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
            text, btns = self._gskills_detail_view(idx, page=page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return
        if action == "gskills_toggle":
            idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
            toggled = self._toggle_ai_skill(idx)
            notice = f"Навык {'включён' if toggled.get('enabled') else 'выключен'}." if toggled else "Навык не найден."
            text, btns = self._gskills_detail_view(idx, page=page, notice=notice)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("✅ Обновлено" if toggled else "Не найден")
            return
        if action == "gskills_del":
            idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
            removed = self._delete_ai_skill(idx)
            notice = f"Удалён навык <code>{utils.escape_html(removed.get('name', ''))}</code>." if removed else "Навык не найден."
            text, btns = self._gskills_list_view(page=page, notice=notice)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("🗑 Удалено" if removed else "Не найден")
            return
        if action == "gskills_exp":
            idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
            skills = self._get_ai_skills()
            if not (1 <= idx <= len(skills)):
                return await call.answer("Навык не найден", show_alert=True)
            skill = skills[idx - 1]
            chat_id = self._resolve_inline_call_chat_id(call, refs_attr="_gskills_form_refs")
            buf = self._build_skill_export_file(skill)
            await self.client.send_file(
                chat_id,
                buf,
                caption=(
                    f"📤 <b>Экспорт навыка:</b> <code>{utils.escape_html(skill.get('name', ''))}</code>\n"
                    f"<i>Импорт у другого пользователя:</i> <code>.ggen skills import</code> <i>реплаем на файл.</i>"
                ),
            )
            with contextlib.suppress(Exception):
                await call.answer("📤 Файл отправлен")
            return
        if action == "gskills_expall":
            skills = self._get_ai_skills()
            if not skills:
                return await call.answer("Библиотека навыков пуста", show_alert=True)
            bundle = {
                "format": "gemini_skills_bundle",
                "version": 2,
                "exported_at": int(time.time()),
                "source": "GeminiNexus",
                "skills": skills,
            }
            buf = io.BytesIO(json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8"))
            buf.name = f"gemini_skills_bundle_{int(time.time())}.json"
            chat_id = self._resolve_inline_call_chat_id(call, refs_attr="_gskills_form_refs")
            await self.client.send_file(
                chat_id,
                buf,
                caption=(
                    f"📦 <b>Экспорт всех кастомных навыков ({len(skills)})</b>\n"
                    f"<i>Без перезаписи настроек моста. Импорт:</i> <code>.ggen skills import</code> <i>реплаем.</i>"
                ),
            )
            with contextlib.suppress(Exception):
                await call.answer("📦 Файл отправлен")
            return

    async def gskills(self, message: Message, raw_args: str = None):
        await self._gskills_handler(message, raw_args=raw_args)

    async def _gskills_handler(self, message: Message, forced_action: str = None, raw_args: str = None):
        args_raw = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip()
        if forced_action:
            action = forced_action
            rest = args_raw
        elif not args_raw:
            text, btns = self._gskills_list_view(page=1)
            form = await self._panel_form(text=text, message=message, reply_markup=btns)
            if form:
                self._store_inline_form_ref(form, refs_attr="_gskills_form_refs")
            else:
                await self._ui_answer(message, text)
            return
        else:
            parts = args_raw.split(maxsplit=1)
            first = parts[0].lower()
            known_actions = (
                "list", "ls", "panel", "show", "view", "get", "del", "delete", "rm", "remove",
                "add", "new", "create", "edit", "set", "toggle", "on", "off",
                "clear", "wipe", "export", "dump", "backup", "import", "load", "restore",
            )
            if first in known_actions:
                action = first
                rest = parts[1].strip() if len(parts) > 1 else ""
            else:
                action = "show"
                rest = args_raw

        if action in ("list", "ls", "panel"):
            text, btns = self._gskills_list_view(page=1)
            form = await self._panel_form(text=text, message=message, reply_markup=btns)
            if form:
                self._store_inline_form_ref(form, refs_attr="_gskills_form_refs")
            else:
                await self._ui_answer(message, text)
            return

        elif action in ("show", "view", "get"):
            if not rest:
                return await self._ui_answer(message, "ℹ️ Укажите номер или имя навыка: <code>.ggen skills show &lt;номер/имя&gt;</code>")
            skill = self._get_ai_skill(rest)
            if not skill:
                return await self._ui_answer(message, f"🚫 Навык <code>{utils.escape_html(rest)}</code> не найден.")
            skills = self._get_ai_skills()
            idx = next((i + 1 for i, s in enumerate(skills) if s.get("name") == skill.get("name")), 1)
            text, btns = self._gskills_detail_view(idx, page=1)
            form = await self._panel_form(text=text, message=message, reply_markup=btns)
            if form:
                self._store_inline_form_ref(form, refs_attr="_gskills_form_refs")
            else:
                await self._ui_answer(message, text)
            return

        elif action in ("toggle", "on", "off"):
            if not rest:
                return await self._ui_answer(message, "ℹ️ Укажите номер или имя: <code>.ggen skills toggle 1</code>")
            toggled = self._toggle_ai_skill(rest)
            if not toggled:
                return await self._ui_answer(message, f"🚫 Навык <code>{utils.escape_html(rest)}</code> не найден.")
            st = "🟢 ВКЛ" if toggled.get("enabled", True) else "⏸ ВЫКЛ"
            return await self._ui_answer(
                message,
                f"⚙️ Навык <code>{utils.escape_html(toggled['name'])}</code>: {st}"
            )

        elif action in ("edit", "set"):
            if not rest:
                return await self._ui_answer(
                    message,
                    "ℹ️ Формат редактирования навыка:\n"
                    "• <code>.ggen skills edit &lt;№|имя&gt; desc &lt;новое описание&gt;</code>\n"
                    "• <code>.ggen skills edit &lt;№|имя&gt; content &lt;новая инструкция&gt;</code>\n"
                    "• <code>.ggen skills edit &lt;№|имя&gt; name &lt;новое_имя&gt;</code>\n"
                    "• <code>.ggen skills edit &lt;№|имя&gt; &lt;описание&gt; | &lt;инструкция&gt;</code>",
                )
            p = rest.split(maxsplit=1)
            ident = p[0]
            tail = p[1].strip() if len(p) > 1 else ""
            if not tail:
                return await self._ui_answer(message, "⚠️ Укажите поле (<code>desc</code>/<code>content</code>/<code>name</code>) и новое значение.")
            try:
                if "|" in tail and not tail.split(maxsplit=1)[0].lower() in {"desc", "description", "описание", "content", "text", "body", "instructions", "инструкция", "текст", "name", "имя"}:
                    new_desc, new_content = tail.split("|", 1)
                    if new_desc.strip():
                        self._edit_ai_skill(ident, "desc", new_desc.strip())
                    edited = self._edit_ai_skill(ident, "content", new_content.strip())
                else:
                    sub_p = tail.split(maxsplit=1)
                    if len(sub_p) < 2:
                        return await self._ui_answer(message, "⚠️ Укажите новое значение.")
                    edited = self._edit_ai_skill(ident, sub_p[0], sub_p[1])
                if not edited:
                    return await self._ui_answer(message, f"🚫 Навык <code>{utils.escape_html(ident)}</code> не найден.")
                return await self._ui_answer(
                    message,
                    f"✅ <b>Навык обновлён:</b> <code>{utils.escape_html(edited['name'])}</code>\n"
                    f"<i>Файл {utils.escape_html(AI_SKILLS_FILE)} синхронизирован.</i>",
                )
            except Exception as e:
                return await self._ui_answer(message, f"🚫 Ошибка редактирования: {utils.escape_html(str(e))}")

        elif action in ("del", "delete", "rm", "remove"):
            if not rest:
                return await self._ui_answer(message, "ℹ️ Укажите номер или имя навыка для удаления: <code>.ggen skills del &lt;номер/имя&gt;</code>")
            removed = self._delete_ai_skill(rest)
            if removed:
                return await self._ui_answer(
                    message,
                    f"🗑 <b>Навык удалён:</b> <code>{utils.escape_html(removed.get('name', ''))}</code>\n"
                    f"<i>Файл {utils.escape_html(AI_SKILLS_FILE)} синхронизирован.</i>"
                )
            return await self._ui_answer(message, f"🚫 Навык <code>{utils.escape_html(rest)}</code> не найден.")

        elif action in ("add", "new", "create"):
            if not rest:
                return await self._ui_answer(
                    message,
                    "ℹ️ Формат добавления навыка:\n"
                    "<code>.ggen skills add &lt;имя&gt; &lt;описание&gt; | &lt;инструкция&gt;</code>"
                )
            if "|" in rest:
                header_part, content_part = rest.split("|", 1)
                header_tokens = header_part.strip().split(maxsplit=1)
                name = header_tokens[0] if header_tokens else ""
                desc = header_tokens[1] if len(header_tokens) > 1 else ""
                content = content_part.strip()
            else:
                tokens = rest.split(maxsplit=2)
                if len(tokens) < 2:
                    return await self._ui_answer(message, "ℹ️ Укажите имя и текст инструкции (желательно через <code>|</code>).")
                name = tokens[0]
                desc = ""
                content = rest[len(name):].strip()

            try:
                skill = self._add_or_update_ai_skill(name, desc, content)
                return await self._ui_answer(
                    message,
                    f"✅ <b>Навык сохранён:</b> <code>{utils.escape_html(skill['name'])}</code>\n"
                    f"<b>Описание:</b> {utils.escape_html(skill.get('description') or 'нет')}\n"
                    f"<i>Синхронизировано с {utils.escape_html(AI_SKILLS_FILE)}</i>"
                )
            except Exception as e:
                return await self._ui_answer(message, f"🚫 Ошибка при сохранении: {utils.escape_html(str(e))}")

        elif action in ("clear", "wipe"):
            cnt = self._clear_ai_skills()
            return await self._ui_answer(message, f"🗑 <b>Все навыки ИИ удалены ({cnt}).</b>\n<i>AI_SKILLS.md очищен.</i>")

        elif action in ("export", "dump", "backup"):
            tokens = rest.split()
            with_bridge = "--bridge" in tokens
            target_tokens = [t for t in tokens if t != "--bridge"]
            target = " ".join(target_tokens).strip()
            chat_id = utils.get_chat_id(message)

            if target and target.lower() != "all":
                skill = self._get_ai_skill(target)
                if not skill:
                    return await self._ui_answer(message, f"🚫 Навык <code>{utils.escape_html(target)}</code> не найден.")
                file_buf = self._build_skill_export_file(skill)
                caption = (
                    f"📤 <b>Экспорт кастомного навыка:</b> <code>{utils.escape_html(skill.get('name', ''))}</code>\n"
                    f"• <b>Описание:</b> {utils.escape_html(skill.get('description') or 'нет')}\n\n"
                    f"<i>Для импорта отправьте</i> <code>.ggen skills import</code> <i>в ответ на этот файл.</i>"
                )
                return await self.client.send_file(chat_id, file_buf, caption=caption, reply_to=message.id)

            skills = self._get_ai_skills()
            bundle = {
                "format": "gemini_skills_bundle",
                "version": 2,
                "exported_at": int(time.time()),
                "source": "GeminiNexus",
                "skills": skills,
            }
            if with_bridge:
                bundle["bridge"] = {
                    "mode": self._get_codex_tg_bridge_mode(),
                    "premium_emojis": bool(self.config.get("premium_emojis", True)),
                }
            data_bytes = json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8")
            file_buf = io.BytesIO(data_bytes)
            file_buf.name = f"gemini_skills_bundle_{int(time.time())}.json"
            caption = (
                f"📦 <b>Экспорт кастомных навыков ({len(skills)})</b>\n"
                + (f"• Включены настройки моста (<code>--bridge</code>)\n" if with_bridge else "• Чистый пакет навыков (без чужих настроек моста)\n")
                + "\n<i>Для импорта отправьте</i> <code>.ggen skills import</code> <i>реплаем на этот файл.</i>"
            )
            return await self.client.send_file(chat_id, file_buf, caption=caption, reply_to=message.id)

        elif action in ("import", "load", "restore"):
            apply_bridge = "--bridge" in rest.split()
            clean_rest = " ".join(t for t in rest.split() if t != "--bridge").strip()
            reply = await self._rich_file_reply(await message.get_reply_message())
            raw_text = None
            fname = ""
            if reply and reply.file:
                fname = str(getattr(reply.file, "name", "") or "").lower()
                try:
                    file_bytes = await reply.download_media(bytes)
                    if file_bytes:
                        raw_text = file_bytes.decode("utf-8")
                except Exception as e:
                    return await self._ui_answer(message, f"🚫 Ошибка скачивания файла: {utils.escape_html(str(e))}")
            elif reply and reply.raw_text:
                raw_text = reply.raw_text
            elif clean_rest:
                raw_text = clean_rest

            if not raw_text:
                return await self._ui_answer(
                    message,
                    "ℹ️ <b>Как импортировать навыки:</b>\n"
                    "1. Отправьте <code>.ggen skills import</code> в ответ на <code>.json</code> (1 навык или пакет) или <code>.md</code> файл.\n"
                    "2. Или передайте JSON текстом: <code>.ggen skills import {...}</code>.\n"
                    "<i>Флаг</i> <code>--bridge</code> <i>добавляется только если нужно применить настройки моста из файла.</i>"
                )

            skills_to_import = []
            bridge_cfg = {}
            payload = None
            with contextlib.suppress(Exception):
                payload = json.loads(raw_text)

            if payload is None:
                md_skill = self._parse_md_skill(raw_text, fallback_name=(fname.rsplit(".", 1)[0] or "imported_skill"))
                if not md_skill:
                    return await self._ui_answer(message, "🚫 Не удалось разобрать файл (ожидался JSON или Markdown-карточка навыка).")
                skills_to_import = [md_skill]
            elif isinstance(payload, dict):
                skills_to_import = payload.get("skills", [])
                bridge_cfg = payload.get("bridge", {}) if apply_bridge else {}
                if not skills_to_import and "name" in payload and ("content" in payload or "instructions" in payload):
                    skills_to_import = [payload]
            elif isinstance(payload, list):
                skills_to_import = payload
            else:
                return await self._ui_answer(message, "🚫 Неверный формат данных (ожидался JSON объект, список или Markdown).")

            imported_names = []
            for item in skills_to_import:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                content = item.get("content") or item.get("instructions")
                desc = item.get("description", "")
                if name and content:
                    try:
                        saved = self._add_or_update_ai_skill(name, desc, content)
                        imported_names.append(saved["name"])
                    except Exception:
                        pass

            bridge_applied = []
            if apply_bridge and bridge_cfg and isinstance(bridge_cfg, dict):
                mode = bridge_cfg.get("mode")
                if mode and mode in ("lookup", "send", "manage", "full"):
                    self.config["bridge_mode"] = mode
                    bridge_applied.append(f"режим <code>{mode}</code>")
                if "premium_emojis" in bridge_cfg:
                    self.config["premium_emojis"] = bool(bridge_cfg["premium_emojis"])
                    bridge_applied.append(f"эмодзи <code>{bool(bridge_cfg['premium_emojis'])}</code>")

            self._sync_ai_skills_file()
            names_preview = ", ".join(f"<code>{utils.escape_html(n)}</code>" for n in imported_names[:10])
            out = [
                "✅ <b>Импорт навыков завершён!</b>",
                f"• Импортировано/обновлено: <code>{len(imported_names)}</code>" + (f" ({names_preview})" if names_preview else ""),
            ]
            if bridge_applied:
                out.append(f"• Настройки моста (<code>--bridge</code>): {', '.join(bridge_applied)}")
            out.append(f"<i>Файл {utils.escape_html(AI_SKILLS_FILE)} синхронизирован.</i>")
            return await self._ui_answer(message, "\n".join(out))

        else:
            return await self._ui_answer(
                message,
                "ℹ️ <b>Управление навыками ИИ:</b>\n"
                "• <code>.ggen skills</code> - инлайн-панель навыков\n"
                "• <code>.ggen skills show &lt;номер/имя&gt;</code> - просмотр и кнопки\n"
                "• <code>.ggen skills add &lt;имя&gt; &lt;описание&gt; | &lt;инструкция&gt;</code>\n"
                "• <code>.ggen skills edit &lt;№|имя&gt; &lt;desc|content|name&gt; &lt;значение&gt;</code>\n"
                "• <code>.ggen skills toggle &lt;№|имя&gt;</code> - вкл/выкл\n"
                "• <code>.ggen skills export [№|имя|all]</code> - выгрузить 1 навык или все\n"
                "• <code>.ggen skills import [--bridge]</code> - импорт (ответом на .json / .md)\n"
                "• <code>.ggen skills del &lt;№|имя&gt;</code> / <code>.ggen skills clear</code>"
            )
