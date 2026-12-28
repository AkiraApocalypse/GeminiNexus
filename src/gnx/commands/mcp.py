""".gmcp: свои инструменты и настройка MCP."""

import re
import os
import io
import sys
import time
import asyncio
import json
import contextlib
import nexus_mcp_tools
from datetime import datetime
from heroku import utils
from heroku.inline.types import InlineCall
from herokutl.tl.types import Message
from typing import Optional
from gnx import paths as gnx_paths
from gnx import tool_help
from gnx import tool_review
from gnx.bridge.catalog import (
    BRIDGE_ACTION_METADATA,
    BRIDGE_DISABLED_ACTIONS,
)
from ..base import _default_mcp_ipc_socket_path, _reported, logger


def _one_line(text, room: int = 500) -> str:
    flat = " ".join(str(text or "").split())
    flat = flat if len(flat) <= room else f"{flat[:room]}..."
    return nexus_mcp_tools.mark_invisible(flat)


class CommandsMcpMixin:
    def _sync_mcp_tools_json_files(self, catalog: dict = None) -> dict:
        catalog = catalog or self._export_mcp_tools_json()
        target_path = str(gnx_paths.mcp_tools_json_file())
        with _reported("writing the list of MCP tools"):
            with open(target_path, "w", encoding="utf-8") as f:
                json.dump(catalog, f, ensure_ascii=False, indent=2)
            self._mcp_tools_json_names = tuple(t.get("name") for t in catalog.get("tools", []))
        return catalog

    def _find_custom_tool_by_sha_or_name(self, key: str) -> Optional[dict]:
        mgr = getattr(self, "custom_mcp", None)
        if not mgr:
            return None
        k = str(key or "").strip().lower()
        for t in mgr.list_tools():
            if t.get("name", "").lower() == k or str(t.get("code_sha256") or "").lower().startswith(k):
                return t
        return mgr.get_tool(key)

    async def _gmcp_send_for_review(self, tool: dict) -> None:
        filename, content = tool_review.full_content(tool)
        buf = io.BytesIO(content.encode("utf-8"))
        buf.name = filename
        await self.client.send_file(
            "me",
            buf,
            caption=self._apply_ui_theme_text(
                f"📄 <b>Весь код тула</b> <code>{utils.escape_html(tool['name'])}</code> <b>перед одобрением.</b>\n"
                f"SHA-256: <code>{tool['code_sha256'][:12]}</code>",
                promote_leading=True,
            ),
        )
        self.custom_mcp.mark_reviewed(tool["name"], tool["code_sha256"])

    async def _gmcp_confirm_card(self, message, tool: dict, notice: str) -> None:
        command = utils.escape_html(f"{self._safe_cmd_prefix()}ggen mcp approve {tool['name']}")
        text, btns = self._gmcp_custom_detail_view(
            tool, page=1, notice=f"{notice} Прочитайте код и нажмите «Одобрить и включить» (или <code>{command}</code>).")
        form = await self._panel_form(text=text, message=message, reply_markup=btns)
        if form:
            self._store_inline_form_ref(form, refs_attr="_gmcp_form_refs")
        else:
            await self._ui_answer(message, text)

    def _agy_bridge_profiles(self) -> tuple:
        pool = getattr(self, "agy_pool", None)
        if not pool:
            return 0, 0
        try:
            accounts = pool.list_accounts(sync_first=False)
        except Exception:
            return 0, 0
        linked = 0
        for acc in accounts:
            cfg = os.path.join(getattr(acc, "profile_home", "") or "", ".gemini", "config", "mcp_config.json")
            with contextlib.suppress(Exception):
                with open(cfg, "r", encoding="utf-8") as fh:
                    if "telegram-bridge" in ((json.load(fh) or {}).get("mcpServers") or {}):
                        linked += 1
        return linked, len(accounts)

    def _gmcp_home_view(self, notice: str = "") -> tuple:
        sock_path = getattr(self, "_MCP_IPC_SOCKET_PATH", None) or _default_mcp_ipc_socket_path()
        server_path = str(gnx_paths.mcp_server_file())
        mcp_cfg_path = str(gnx_paths.mcp_config_file()) if gnx_paths else os.path.expanduser("~/.gemini/config/mcp_config.json")
        is_sock = os.path.exists(sock_path)
        is_script = os.path.exists(server_path)
        is_cfg = os.path.exists(mcp_cfg_path)
        mode = self._get_codex_tg_bridge_mode()
        mgr = getattr(self, "custom_mcp", None)
        custom_tools = mgr.list_tools() if mgr else []
        pending_cnt = sum(1 for t in custom_tools if not t.get("verified"))
        active_custom_cnt = sum(1 for t in custom_tools if t.get("verified") and t.get("enabled"))
        builtin_allowed = len(self._get_codex_tg_allowed_actions(mode))
        disabled_builtins = len(mgr.get_disabled_builtins()) if mgr else 0
        skills = self._get_ai_skills()
        active_skills = sum(1 for s in skills if s.get("enabled", True))

        sec_mcp = [
            f"• <b>IPC Сокет:</b> {'✓ активен' if is_sock else '✕ выкл'} · <b>Скрипт:</b> {'✓ OK' if is_script else '✕ нет'} · <b>Конфиг:</b> {'✓ OK' if is_cfg else '✕ нет'}",
            f"• <b>Режим моста:</b> <code>{mode}</code> · <b>Встроенных тулов:</b> <code>{builtin_allowed}</code>"
            + (f" <i>(скрыто {disabled_builtins})</i>" if disabled_builtins else ""),
            f"• <b>Модульных тулов:</b> <code>{active_custom_cnt}/{len(custom_tools)}</code>"
            + (f" · {self._ui_icon('warn', '⚠️')} <b>ждут проверки: {pending_cnt}</b>" if pending_cnt else ""),
            f"• <b>Навыки ИИ:</b> <code>{active_skills}/{len(skills)}</code> <i>(инструкции для модели, не тулы)</i>",
        ]
        agy_linked, agy_total = self._agy_bridge_profiles()
        if agy_total:
            sec_mcp.append(
                f"• <b>Профили agy с мостом:</b> <code>{agy_linked}/{agy_total}</code>"
                + ("" if agy_linked == agy_total else " <i>(остальные подключатся при первом запуске)</i>")
            )
        if self._is_ascii_layout():
            lines = [self._ui_ascii_panel("M C P  •  B R I D G E", [sec_mcp])]
        else:
            lines = [f"{self._ui_icon('plug', '🔌')} <b>Telegram MCP Bridge &amp; Модульные тулы</b>\n"] + sec_mcp
        if notice:
            lines.append(f"\n{self._ui_icon('info', 'ℹ️')} {notice}")
        lines.append(
            "\n<i>Команды:</i> <code>.gcfg mcp add</code> · <code>.gcfg mcp edit</code> · <code>.gcfg mcp approve</code> · "
            "<code>.gcfg mcp export [имя]</code> · <code>.gcfg mcp import</code>"
        )
        custom_label = f"🧩 Модульные ({len(custom_tools)})" + (f" ⚠️{pending_cnt}" if pending_cnt else "")
        btns = [
            [
                {"text": custom_label, "data": "gemini:gmcp_clist:1"},
                {"text": f"🧰 Встроенные ({builtin_allowed})", "data": "gemini:gmcp_blist:1"},
            ],
            [
                {"text": f"🔨 Навыки ИИ ({len(skills)})", "data": "gemini:gmcp_skills"},
                {"text": "❓ Как сделать тул", "data": "gemini:gmcp_help:1"},
            ],
            [
                {"text": "📦 Экспорт модульных", "data": "gemini:gmcp_expcustom"},
                {"text": "⚡ Настроить MCP", "data": "gemini:gmcp_setup"},
            ],
            [
                {"text": "⬅️ Назад", "data": "gemini:ggen_open:tools"},
                {"text": "🔄 Обновить", "data": "gemini:gmcp_refresh"},
                {"text": "✖️ Закрыть", "callback": self._gmcp_close_cb},
            ],
        ]
        text = self._apply_ui_theme_text("\n".join(lines), promote_leading=True)
        if self._rich_enabled():
            builtin_val = f"<code>{builtin_allowed}</code>" + (
                f" <i>(скрыто {disabled_builtins})</i>" if disabled_builtins else ""
            )
            custom_val = f"<code>{active_custom_cnt}/{len(custom_tools)}</code>" + (
                f" · ⚠️ <b>ждут: {pending_cnt}</b>" if pending_cnt else ""
            )
            tbl_rows = [
                '<tr><th>Компонент</th><th>Статус</th></tr>',
                f"<tr><td>IPC Сокет</td><td>{'✓ активен' if is_sock else '✕ выкл'}</td></tr>",
                f"<tr><td>Скрипт / Конфиг</td><td>{'✓ OK' if is_script else '✕ нет'} · {'✓ OK' if is_cfg else '✕ нет'}</td></tr>",
                f"<tr><td>Режим моста</td><td><code>{mode}</code></td></tr>",
                f"<tr><td>Встроенные тулы</td><td>{builtin_val}</td></tr>",
                f"<tr><td>Модульные тулы</td><td>{custom_val}</td></tr>",
                f"<tr><td>Навыки ИИ</td><td><code>{active_skills}/{len(skills)}</code></td></tr>",
            ]
            if agy_total:
                tbl_rows.append(f"<tr><td>Профили agy</td><td><code>{agy_linked}/{agy_total}</code></td></tr>")
            rich_blocks = [
                f"<h3>{self._ui_icon('plug', '🔌')} Telegram MCP Bridge</h3>",
                f'<table bordered striped compact>{"".join(tbl_rows)}</table>',
            ]
            if notice:
                rich_blocks.append(f"<blockquote>{notice}</blockquote>")
            rich_sections = [
                self._apply_ui_theme_text(blk, promote_leading=False) for blk in rich_blocks
            ]
            rich_sections.append(btns)
            rich_sections.append(self._apply_ui_theme_text(
                "<details><summary>Команды MCP</summary>\n\n"
                "<p><code>.gcfg mcp add</code> · <code>.gcfg mcp edit</code> · "
                "<code>.gcfg mcp approve</code> · <code>.gcfg mcp export [имя]</code> · "
                "<code>.gcfg mcp import</code></p>\n\n</details>",
                promote_leading=False,
            ))
            text = self._rich_panel_text(text, rich_sections)
        return text, self._theme_buttons(btns)

    def _gmcp_help_view(self, page: int = 1) -> tuple:
        pages = tool_help.pages(self._safe_cmd_prefix())
        page = max(1, min(int(page or 1), len(pages)))
        nav = [{"text": f"{page}/{len(pages)}", "data": "gemini:noop"}]
        if page > 1:
            nav.insert(0, {"text": "◀️", "data": f"gemini:gmcp_help:{page - 1}"})
        if page < len(pages):
            nav.append({"text": "▶️", "data": f"gemini:gmcp_help:{page + 1}"})
        btns = [nav, [
            {"text": "◀️ Назад", "data": "gemini:gmcp_home"},
            {"text": "✖️ Закрыть", "callback": self._gmcp_close_cb},
        ]]
        return self._apply_ui_theme_text(pages[page - 1], promote_leading=True), self._theme_buttons(btns)

    def _gmcp_custom_list_view(self, page: int = 1, notice: str = "") -> tuple:
        mgr = getattr(self, "custom_mcp", None)
        tools = mgr.list_tools() if mgr else []
        per_page = 8
        total = len(tools)
        total_pages = max(1, (total + per_page - 1) // per_page)
        page = max(1, min(int(page or 1), total_pages))

        if not tools:
            lines = [
                f"{self._ui_icon('tools', '🧩')} <b>Модульные MCP-тулы</b>\n",
                "<i>Пока нет пользовательских тулов.</i> Кнопка «❓ Как сделать тул» - готовые примеры.",
                "• Создать: <code>.gcfg mcp add имя | http|python|telethon|shell|macro | описание | код/URL</code>",
                "• Импортировать: <code>.gcfg mcp import</code> <i>(реплаем на .json; чужие тулы требуют ручного одобрения)</i>",
            ]
            if notice:
                lines.append(f"\n{self._ui_icon('info', 'ℹ️')} {notice}")
            return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons([[
                {"text": "❓ Как сделать тул", "data": "gemini:gmcp_help:1"},
            ], [
                {"text": "◀️ Назад", "data": "gemini:gmcp_home"},
                {"text": "✖️ Закрыть", "callback": self._gmcp_close_cb},
            ]])

        start = (page - 1) * per_page
        chunk = tools[start : start + per_page]
        lines = [f"🧩 <b>Модульные MCP-тулы</b> <i>(стр. {page}/{total_pages})</i>\n"]
        btns = []
        row = []
        for offset, t in enumerate(chunk):
            idx = start + offset + 1
            if not t.get("verified"):
                st = "⚠️"
                st_txt = "ждёт проверки"
            elif t.get("enabled"):
                st = "✓"
                st_txt = "вкл"
            else:
                st = "✕"
                st_txt = "выкл"
            badge = nexus_mcp_tools.risk_badge(t.get("kind", ""))
            lines.append(
                f"{st} <b>#{idx}</b> <code>{utils.escape_html(t['name'])}</code> [{badge}] · <i>{st_txt}</i>\n"
                f"   └ {utils.escape_html(_one_line(t.get('description'), 80))}"
            )
            sha12 = str(t.get("code_sha256") or "")[:12]
            row.append({"text": f"{st} {t['name'][:16]}", "data": f"gemini:gmcp_cview:{sha12}:{page}"})
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        if notice:
            lines.append(f"\nℹ️ {notice}")

        nav = []
        if page > 1:
            nav.append({"text": "◀️", "data": f"gemini:gmcp_clist:{page - 1}"})
        if total_pages > 1:
            nav.append({"text": f"{page}/{total_pages}", "data": "gemini:noop"})
        if page < total_pages:
            nav.append({"text": "▶️", "data": f"gemini:gmcp_clist:{page + 1}"})
        if nav:
            btns.append(nav)
        btns.append([
            {"text": "📦 Экспорт всех", "data": "gemini:gmcp_expcustom"},
            {"text": "◀️ Назад", "data": "gemini:gmcp_home"},
            {"text": "✖️ Закрыть", "callback": self._gmcp_close_cb},
        ])
        text = self._apply_ui_theme_text("\n".join(lines), promote_leading=True)
        if self._rich_enabled():
            tbl_rows = ['<tr><th align="center">#</th><th>Тул</th><th align="center">Тип</th><th>Статус</th></tr>']
            for offset, t in enumerate(chunk):
                idx = start + offset + 1
                if not t.get("verified"):
                    st_txt = f"{self._ui_icon('warn', '⚠️')} ждёт проверки"
                elif t.get("enabled"):
                    st_txt = "✓ вкл"
                else:
                    st_txt = "✕ выкл"
                badge = utils.escape_html(nexus_mcp_tools.risk_badge(t.get("kind", "")))
                desc = utils.escape_html(_one_line(t.get("description"), 60))
                tbl_rows.append(
                    f'<tr><td align="center"><code>{idx}</code></td>'
                    f'<td><code>{utils.escape_html(t["name"])}</code>'
                    + (f"<br><i>{desc}</i>" if desc else "")
                    + f'</td><td align="center">{badge}</td>'
                    f'<td>{st_txt}</td></tr>'
                )
            rich_sections = [
                self._apply_ui_theme_text(
                    f"<h3>{self._ui_icon('tools', '🧩')} Модульные MCP-тулы ({page}/{total_pages})</h3>",
                    promote_leading=False,
                ),
                f'<table bordered striped compact>{"".join(tbl_rows)}</table>',
            ]
            if notice:
                rich_sections.append(self._apply_ui_theme_text(f"<blockquote>{notice}</blockquote>", promote_leading=False))
            rich_sections.append(btns)
            text = self._rich_panel_text(text, rich_sections)
        return text, self._theme_buttons(btns)

    def _gmcp_custom_detail_view(self, tool: dict, page: int = 1, notice: str = "") -> tuple:
        mgr = getattr(self, "custom_mcp", None)
        if not tool or not mgr:
            return self._gmcp_custom_list_view(page=page, notice="Тул не найден.")
        sha12 = str(tool.get("code_sha256") or "")[:12]
        verified = bool(tool.get("verified"))
        enabled = bool(tool.get("enabled"))
        if not verified:
            status_str = "⚠️ <b>ОЖИДАЕТ РУЧНОГО ОДОБРЕНИЯ ВЛАДЕЛЬЦА</b>"
        elif enabled:
            status_str = "✓ <b>Одобрен и активен</b>"
        else:
            status_str = "✕ <b>Одобрен, но выключен</b>"

        preview = utils.escape_html(mgr.render_code_preview(tool, max_len=nexus_mcp_tools.PREVIEW_LIMIT))
        complete = mgr.preview_is_complete(tool)
        seen = complete or mgr.is_reviewed(tool)
        props = list((tool.get("inputSchema") or {}).get("properties", {}).keys())
        lines = [
            f"🧩 <b>Модульный тул:</b> <code>{utils.escape_html(tool['name'])}</code>",
            f"• <b>Статус:</b> {status_str}",
            f"• <b>Тип:</b> {nexus_mcp_tools.risk_badge(tool.get('kind'))} · <b>SHA256:</b> <code>{sha12}</code>",
            f"• <b>Описание:</b> {utils.escape_html(_one_line(tool.get('description')))}",
            f"• <b>Аргументы:</b> <code>{utils.escape_html(_one_line(', '.join(props), 200)) or 'нет'}</code>",
            f"\n<b>Содержимое / Код:</b>\n<pre>{preview}</pre>",
        ]
        if not complete:
            total = len(mgr.render_code_preview(tool, max_len=10**9))
            after = ""
            if not verified:
                after = " Файл с полным кодом уже в Избранном." if seen else " Одобрить можно после того, как получите весь код файлом."
            lines.append(f"⚠️ <b>Это только начало: всего {total} символов.</b>{after}")
        report = utils.escape_html("\n".join(tool_review.inspect_tool(tool)))
        lines.append(f"\n<b>Что он трогает:</b>\n<blockquote expandable>{report}</blockquote>")
        if notice:
            lines.append(f"\nℹ️ {notice}")
        if not verified:
            lines.append("\n⚠️ <b>Если этот тул сделали не вы, или вам его дали и сказали загрузить - проверьте, "
                         "точно ли он безопасен.</b>")

        btns = []
        if not verified:
            btns.append([{"text": "📄 Весь код файлом", "data": f"gemini:gmcp_cfile:{sha12}:{page}"}])
            row = [{"text": "✓ Одобрить и включить", "data": f"gemini:gmcp_approve:{sha12}:{page}"}] if seen else []
            btns.append(row + [{"text": "🗑 Отклонить / удалить", "data": f"gemini:gmcp_del:{sha12}:{page}"}])
        else:
            btns.append([
                {"text": "✕ Выключить" if enabled else "✓ Включить", "data": f"gemini:gmcp_toggle:{sha12}:{page}"},
                {"text": "📤 Экспорт JSON", "data": f"gemini:gmcp_expone:{sha12}:{page}"},
                {"text": "🗑 Удалить", "data": f"gemini:gmcp_del:{sha12}:{page}"},
            ])
        btns.append([
            {"text": "◀️ К списку", "data": f"gemini:gmcp_clist:{page}"},
            {"text": "✖️ Закрыть", "callback": self._gmcp_close_cb},
        ])
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    def _gmcp_builtin_list_view(self, page: int = 1, notice: str = "") -> tuple:
        mgr = getattr(self, "custom_mcp", None)
        disabled = mgr.get_disabled_builtins() if mgr else set()
        dispatch = type(self)._CODEX_TG_ACTION_DISPATCH
        all_names = sorted(k for k in BRIDGE_ACTION_METADATA.keys() if k in dispatch and k not in BRIDGE_DISABLED_ACTIONS)
        per_page = 10
        total = len(all_names)
        total_pages = max(1, (total + per_page - 1) // per_page)
        page = max(1, min(int(page or 1), total_pages))
        start = (page - 1) * per_page
        chunk = all_names[start : start + per_page]

        lines = [
            f"🧰 <b>Встроенные MCP-тулы</b> <i>(стр. {page}/{total_pages}, скрыто {len(disabled)})</i>\n",
            "<i>Нажмите на кнопку с номером, чтобы скрыть или снова разрешить тул для агента:</i>",
        ]
        btns = []
        row = []
        for offset, canonical in enumerate(chunk):
            idx = start + offset + 1
            on = canonical not in disabled
            mark = "✓" if on else "✕"
            desc = utils.escape_html(str((BRIDGE_ACTION_METADATA.get(canonical) or {}).get("description", ""))[:55])
            lines.append(f"{mark} <b>#{idx}</b> <code>{canonical}</code> - <i>{desc}</i>")
            row.append({"text": f"{mark} #{idx}", "data": f"gemini:gmcp_btog:{idx}:{page}"})
            if len(row) == 5:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        if notice:
            lines.append(f"\nℹ️ {notice}")
        nav = []
        if page > 1:
            nav.append({"text": "◀️", "data": f"gemini:gmcp_blist:{page - 1}"})
        nav.append({"text": f"{page}/{total_pages}", "data": "gemini:noop"})
        if page < total_pages:
            nav.append({"text": "▶️", "data": f"gemini:gmcp_blist:{page + 1}"})
        btns.append(nav)
        btns.append([
            {"text": "◀️ Назад", "data": "gemini:gmcp_home"},
            {"text": "✖️ Закрыть", "callback": self._gmcp_close_cb},
        ])
        text = self._apply_ui_theme_text("\n".join(lines), promote_leading=True)
        if self._rich_enabled():
            tbl_rows = ['<tr><th align="center">#</th><th align="center">Ст.</th><th>Тул</th><th>Описание</th></tr>']
            for offset, canonical in enumerate(chunk):
                idx = start + offset + 1
                mark = "✓" if canonical not in disabled else "✕"
                desc = utils.escape_html(str((BRIDGE_ACTION_METADATA.get(canonical) or {}).get("description", ""))[:55])
                tbl_rows.append(
                    f'<tr><td align="center"><code>{idx}</code></td>'
                    f'<td align="center">{mark}</td>'
                    f'<td><code>{utils.escape_html(canonical)}</code></td>'
                    f'<td><i>{desc or "-"}</i></td></tr>'
                )
            rich_blocks = [
                f"<h3>{self._ui_icon('toolbox', '🧰')} Встроенные MCP-тулы ({page}/{total_pages})</h3>",
                f"<p><i>Скрыто: {len(disabled)}. Нажмите номер ниже, чтобы переключить тул:</i></p>",
                f'<table bordered striped compact>{"".join(tbl_rows)}</table>',
            ]
            if notice:
                rich_blocks.append(f"<blockquote>{notice}</blockquote>")
            rich_sections = [
                self._apply_ui_theme_text(blk, promote_leading=False) for blk in rich_blocks
            ]
            rich_sections.append(btns)
            text = self._rich_panel_text(text, rich_sections)
        return text, self._theme_buttons(btns)

    async def _gmcp_close_cb(self, call: InlineCall):
        await self._delete_inline_call_message(call, self._apply_ui_theme_text("🔌 <b>Панель MCP закрыта.</b>", promote_leading=True), refs_attr="_gmcp_form_refs")

    async def _gmcp_callback_dispatch(self, call: InlineCall, action: str, parts: list):
        if action == "gmcp_close":
            return await self._gmcp_close_cb(call)
        from_user_id = self._bridge_call_sender_id(call)
        if from_user_id is not None and not self._bridge_is_owner(from_user_id):
            return await call.answer("🔒 Только владелец может управлять MCP-тулами", show_alert=True)

        mgr = getattr(self, "custom_mcp", None)
        if action == "gmcp_skills":
            with contextlib.suppress(Exception):
                await call.answer()
            text, btns = self._gskills_list_view()
            await self._panel_edit(call, text, btns)
            return
        if action == "gmcp_home":
            with contextlib.suppress(Exception):
                await call.answer()
            text, btns = self._gmcp_home_view()
            with contextlib.suppress(Exception):
                await self._panel_edit(call, text, btns)
            return
        if action == "gmcp_help":
            with contextlib.suppress(Exception):
                await call.answer()
            number = parts[2] if len(parts) > 2 else ""
            text, btns = self._gmcp_help_view(int(number) if number.isdigit() else 1)
            with contextlib.suppress(Exception):
                await self._panel_edit(call, text, btns)
            return
        if action == "gmcp_refresh":
            with contextlib.suppress(Exception):
                await call.answer("🔄 Обновлено")
            with contextlib.suppress(Exception):
                self._sync_mcp_tools_json_files()
            stamp = datetime.now().strftime("%H:%M:%S")
            text, btns = self._gmcp_home_view(notice=f"🔄 Обновлено в {stamp}")
            with contextlib.suppress(Exception):
                await self._panel_edit(call, text, btns)
            return
        if action == "gmcp_setup":
            notice = self._gmcp_perform_setup_sync_note()
            text, btns = self._gmcp_home_view(notice=notice)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("✅ MCP обновлён")
            return
        if action == "gmcp_clist":
            page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
            text, btns = self._gmcp_custom_list_view(page=page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return
        if action == "gmcp_cview":
            key = parts[2] if len(parts) > 2 else ""
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
            tool = self._find_custom_tool_by_sha_or_name(key)
            text, btns = self._gmcp_custom_detail_view(tool, page=page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return
        if action == "gmcp_approve":
            key = parts[2] if len(parts) > 2 else ""
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
            tool = self._find_custom_tool_by_sha_or_name(key)
            if not tool or not str(tool.get("code_sha256") or "").startswith(key):
                return await call.answer("⚠️ Код тула изменился или тул удалён!", show_alert=True)
            try:
                approved = mgr.approve_tool(tool["name"], enable=True)
            except PermissionError:
                return await call.answer("⚠️ Сначала получите весь код файлом и прочитайте его", show_alert=True)
            self._sync_mcp_tools_json_files()
            text, btns = self._gmcp_custom_detail_view(approved, page=page, notice="Тул одобрен владельцем, SHA-256 зафиксирован и добавлен в MCP.")
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("✅ Одобрено и включено")
            return
        if action == "gmcp_cfile":
            key = parts[2] if len(parts) > 2 else ""
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
            tool = self._find_custom_tool_by_sha_or_name(key)
            if not tool or not str(tool.get("code_sha256") or "").startswith(key):
                return await call.answer("⚠️ Код тула изменился или тул удалён!", show_alert=True)
            try:
                await self._gmcp_send_for_review(tool)
            except Exception as exc:
                logger.warning("The code of tool %s could not be sent for review: %s", tool["name"], exc)
                return await call.answer("🚫 Файл не отправился, подробности в логах", show_alert=True)
            text, btns = self._gmcp_custom_detail_view(
                mgr.get_tool(tool["name"]), page=page,
                notice="Файл с полным кодом отправлен в Избранное. Прочитайте его перед одобрением.")
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("📄 Отправлено в Избранное")
            return
        if action == "gmcp_toggle":
            key = parts[2] if len(parts) > 2 else ""
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
            tool = self._find_custom_tool_by_sha_or_name(key)
            if not tool:
                return await call.answer("Тул не найден", show_alert=True)
            updated, st = mgr.toggle_tool(tool["name"])
            if st == "needs_approval":
                return await call.answer("⚠️ Сначала проверьте код и нажмите «Одобрить»", show_alert=True)
            self._sync_mcp_tools_json_files()
            notice = f"Тул {'включён' if st == 'enabled' else 'выключен'}."
            text, btns = self._gmcp_custom_detail_view(updated, page=page, notice=notice)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("⚙️ Статус изменён")
            return
        if action == "gmcp_del":
            key = parts[2] if len(parts) > 2 else ""
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
            tool = self._find_custom_tool_by_sha_or_name(key)
            removed = mgr.delete_tool(tool["name"]) if tool else None
            self._sync_mcp_tools_json_files()
            notice = f"Тул <code>{utils.escape_html(removed['name'])}</code> удалён." if removed else "Тул не найден."
            text, btns = self._gmcp_custom_list_view(page=page, notice=notice)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("🗑 Удалено" if removed else "Не найден")
            return
        if action == "gmcp_expone":
            key = parts[2] if len(parts) > 2 else ""
            tool = self._find_custom_tool_by_sha_or_name(key)
            if not tool or not mgr:
                return await call.answer("Тул не найден", show_alert=True)
            exp = mgr.export_single_tool(tool["name"])
            buf = io.BytesIO(json.dumps(exp, ensure_ascii=False, indent=2).encode("utf-8"))
            buf.name = f"mcp_tool_{tool['name']}.json"
            chat_id = self._resolve_inline_call_chat_id(call, refs_attr="_gmcp_form_refs") or "me"
            await self.client.send_file(
                chat_id,
                buf,
                caption=self._apply_ui_theme_text(
                    f"📤 <b>Экспорт модульного MCP-тула:</b> <code>{utils.escape_html(tool['name'])}</code>\n"
                    f"• Тип: {nexus_mcp_tools.risk_badge(tool.get('kind'))}\n"
                    f"<i>У получателя тул импортируется через</i> <code>.ggen mcp import</code> <i>в выключенном виде до ручного подтверждения.</i>",
                    promote_leading=True,
                ),
            )
            with contextlib.suppress(Exception):
                await call.answer("📤 Файл отправлен")
            return
        if action == "gmcp_expcustom":
            if not mgr or not mgr.list_tools():
                return await call.answer("Нет модульных тулов для экспорта", show_alert=True)
            bundle = mgr.export_custom_bundle()
            buf = io.BytesIO(json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8"))
            buf.name = f"mcp_custom_tools_{int(time.time())}.json"
            chat_id = self._resolve_inline_call_chat_id(call, refs_attr="_gmcp_form_refs") or "me"
            await self.client.send_file(
                chat_id,
                buf,
                caption=self._apply_ui_theme_text(
                    f"📦 <b>Экспорт модульных MCP-тулов ({len(bundle['custom_tools'])})</b>\n<i>Импорт:</i> <code>.ggen mcp import</code>",
                    promote_leading=True,
                ),
            )
            with contextlib.suppress(Exception):
                await call.answer("📦 Отправлено")
            return
        if action == "gmcp_blist":
            page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
            text, btns = self._gmcp_builtin_list_view(page=page)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer()
            return
        if action == "gmcp_btog":
            idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
            dispatch = type(self)._CODEX_TG_ACTION_DISPATCH
            all_names = sorted(k for k in BRIDGE_ACTION_METADATA.keys() if k in dispatch and k not in BRIDGE_DISABLED_ACTIONS)
            if 1 <= idx <= len(all_names) and mgr:
                target_name = all_names[idx - 1]
                now_on = mgr.toggle_builtin(target_name)
                self._sync_mcp_tools_json_files()
                notice = f"<code>{target_name}</code>: {'включён' if now_on else 'скрыт'}"
            else:
                notice = "Тул не найден."
            text, btns = self._gmcp_builtin_list_view(page=page, notice=notice)
            await self._panel_edit(call, text, btns)
            with contextlib.suppress(Exception):
                await call.answer("⚙️ Обновлено")
            return

    def _gmcp_perform_setup_sync_note(self) -> str:
        server_path = str(gnx_paths.mcp_server_file())
        mcp_cfg_path = str(gnx_paths.mcp_config_file()) if gnx_paths else os.path.expanduser("~/.gemini/config/mcp_config.json")
        code = self._get_tg_mcp_server_script_code()
        with open(server_path, "w", encoding="utf-8") as f:
            f.write(code)
        os.chmod(server_path, 0o755)
        cfg = {"mcpServers": {}}
        if os.path.exists(mcp_cfg_path):
            with contextlib.suppress(Exception):
                with open(mcp_cfg_path, "r", encoding="utf-8") as f:
                    content = f.read().strip()
                    if content:
                        cfg = json.loads(content)
        if not isinstance(cfg, dict):
            cfg = {}
        cfg.setdefault("mcpServers", {})["telegram-bridge"] = {
            "command": gnx_paths.python_bin() if gnx_paths else (sys.executable or "python3"),
            "args": [server_path],
        }
        os.makedirs(os.path.dirname(mcp_cfg_path), exist_ok=True)
        with open(mcp_cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        cat = self._sync_mcp_tools_json_files()
        return f"Сервер и каталог ({cat.get('total_tools', 0)} тулов) обновлены."

    async def gmcp(self, message: Message, raw_args: str = None):
        args_raw = ((raw_args if raw_args is not None else utils.get_args_raw(message)) or "").strip()
        if not args_raw or args_raw.lower() in {"status", "panel"}:
            text, btns = self._gmcp_home_view()
            form = await self._panel_form(text=text, message=message, reply_markup=btns)
            if form:
                self._store_inline_form_ref(form, refs_attr="_gmcp_form_refs")
            else:
                await self._ui_answer(message, text)
            return

        parts = args_raw.split(maxsplit=1)
        sub = parts[0].lower()
        rest = parts[1].strip() if len(parts) > 1 else ""

        sock_path = getattr(self, "_MCP_IPC_SOCKET_PATH", None) or _default_mcp_ipc_socket_path()
        server_path = str(gnx_paths.mcp_server_file())
        mcp_cfg_path = str(gnx_paths.mcp_config_file()) if gnx_paths else os.path.expanduser("~/.gemini/config/mcp_config.json")
        tools_json_path = str(gnx_paths.mcp_tools_json_file())
        mgr = getattr(self, "custom_mcp", None)

        if sub in ("help", "howto"):
            text, btns = self._gmcp_help_view()
            form = await self._panel_form(text=text, message=message, reply_markup=btns)
            if form:
                self._store_inline_form_ref(form, refs_attr="_gmcp_form_refs")
            else:
                await self._ui_answer(message, text)
        elif sub in ("setup", "install", "deploy"):
            try:
                self._gmcp_perform_setup_sync_note()
            except Exception as e:
                return await self._ui_answer(message, f"🚫 Ошибка setup: {utils.escape_html(str(e))}")
            if not os.path.exists(sock_path):
                await self._start_mcp_ipc_server()
            return await self._ui_answer(
                message,
                "✅ <b>Локальный MCP-мост Telegram успешно развёрнут!</b>\n\n"
                f"• Скрипт: <code>{utils.escape_html(server_path)}</code>\n"
                f"• Каталог: <code>{utils.escape_html(tools_json_path)}</code>\n"
                f"• Конфиг агента: <code>{utils.escape_html(mcp_cfg_path)}</code>\n"
                f"• Сокет: <code>{utils.escape_html(sock_path)}</code>"
            )

        elif sub == "export":
            target = rest.strip()
            chat_id = utils.get_chat_id(message)
            if target.lower() in {"", "all", "full", "custom"}:
                if not mgr or not mgr.list_tools():
                    return await self._ui_answer(message, "ℹ️ Пока нет модульных тулов для экспорта.")
                bundle = mgr.export_custom_bundle()
                file_buf = io.BytesIO(json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8"))
                file_buf.name = f"mcp_custom_tools_{int(time.time())}.json"
                return await self.client.send_file(
                    chat_id,
                    file_buf,
                    caption=self._apply_ui_theme_text(
                        f"📦 <b>Экспорт модульных MCP-тулов ({len(bundle['custom_tools'])})</b>\n<i>Импорт:</i> <code>.ggen mcp import</code>",
                        promote_leading=True,
                    ),
                    reply_to=message.id,
                )
            single = mgr.export_single_tool(target) if mgr else None
            if not single:
                return await self._ui_answer(message, f"🚫 Модульный тул <code>{utils.escape_html(target)}</code> не найден.")
            file_buf = io.BytesIO(json.dumps(single, ensure_ascii=False, indent=2).encode("utf-8"))
            file_buf.name = f"mcp_tool_{single['name']}.json"
            return await self.client.send_file(
                chat_id,
                file_buf,
                caption=self._apply_ui_theme_text(
                    f"📤 <b>Экспорт модульного тула:</b> <code>{utils.escape_html(single['name'])}</code>\n"
                    f"• Тип: {nexus_mcp_tools.risk_badge(single['kind'])}\n"
                    f"<i>Импорт у другого пользователя потребует ручного одобрения.</i>",
                    promote_leading=True,
                ),
                reply_to=message.id,
            )

        elif sub in ("add", "new", "create"):
            if not mgr:
                return await self._ui_answer(message, "❌ Движок модульных тулов <code>nexus_mcp_tools</code> не загружен.")
            if not rest:
                return await self._ui_answer(
                    message,
                    "ℹ️ <b>Создать модульный MCP-тул:</b>\n"
                    "<code>.gcfg mcp add &lt;имя&gt; | &lt;http|python|telethon|shell|macro&gt; | &lt;описание&gt; | &lt;URL/код/команда&gt;</code>\n\n"
                    "Пример (HTTP): <code>.gcfg mcp add weather_api | http | Погода по городу | https://wttr.in/{query}?format=3</code>\n"
                    "Пример (Python): <code>.gcfg mcp add words | python | Сколько слов в тексте | print(len(query.split()))</code>\n\n"
                    "Тул сохранится выключенным и включится после кнопки «Одобрить и включить»."
                )
            segs = [s.strip() for s in rest.split("|", 3)]
            if len(segs) < 4:
                return await self._ui_answer(message, "⚠️ Ожидалось 4 поля через <code>|</code>: <code>имя | тип | описание | код/URL</code>.")
            t_name, t_kind, t_desc, t_body = segs
            t_kind = t_kind.lower()
            if t_kind == "http":
                handler = {"method": "GET", "url": t_body, "headers": {}}
            elif t_kind in ("python", "telethon"):
                handler = {"code": t_body}
            elif t_kind == "shell":
                handler = {"command": t_body}
            elif t_kind == "macro":
                try:
                    steps = json.loads(t_body)
                except Exception as exc:
                    return await self._ui_answer(message, f"🚫 Для типа <code>macro</code> нужен JSON-список шагов: {utils.escape_html(str(exc))}")
                handler = {"steps": steps}
            else:
                return await self._ui_answer(message, "⚠️ Тип должен быть одним из: <code>http</code>, <code>python</code>, <code>telethon</code>, <code>shell</code>, <code>macro</code>.")
            try:
                replaced = mgr.get_tool(nexus_mcp_tools.sanitize_tool_name(t_name))
                saved = mgr.create_or_update_local_tool(t_name, t_kind, t_desc, handler, auto_approve=False)
                self._sync_mcp_tools_json_files()
            except Exception as exc:
                return await self._ui_answer(message, f"🚫 Ошибка создания: {utils.escape_html(str(exc))}")
            notice = "Тул сохранён выключенным."
            if replaced:
                notice += " Прежний тул с этим именем заменён."
            return await self._gmcp_confirm_card(message, saved, notice)

        elif sub in ("edit", "set"):
            if not mgr or not rest:
                return await self._ui_answer(
                    message,
                    "ℹ️ Формат: <code>.ggen mcp edit &lt;имя|№&gt; &lt;desc|code|url|method|command|effect|schema&gt; &lt;значение&gt;</code>"
                )
            eparts = rest.split(maxsplit=2)
            if len(eparts) < 3:
                return await self._ui_answer(message, "⚠️ Укажите имя тула, поле и новое значение.")
            ident, field, val = eparts[0], eparts[1].lower(), eparts[2].strip()
            tool = mgr.get_tool(ident)
            if not tool:
                return await self._ui_answer(message, f"🚫 Модульный тул <code>{utils.escape_html(ident)}</code> не найден.")
            desc = tool.get("description", "")
            effect = tool.get("effect", "read")
            schema = tool.get("inputSchema")
            handler = dict(tool.get("handler") or {})
            if field in ("desc", "description"):
                desc = val
            elif field == "effect":
                effect = val
            elif field in ("code", "body"):
                handler["code"] = val
            elif field == "url":
                handler["url"] = val
            elif field == "method":
                handler["method"] = val.upper()
            elif field in ("command", "cmd"):
                handler["command"] = val
            elif field == "schema":
                try:
                    schema = json.loads(val)
                except Exception as exc:
                    return await self._ui_answer(message, f"🚫 Неверный JSON для schema: {utils.escape_html(str(exc))}")
            else:
                return await self._ui_answer(message, "⚠️ Доступные поля: <code>desc</code>, <code>code</code>, <code>url</code>, <code>method</code>, <code>command</code>, <code>effect</code>, <code>schema</code>.")
            changed = nexus_mcp_tools.compute_handler_sha256(tool["kind"], handler) != tool["code_sha256"]
            saved = mgr.create_or_update_local_tool(
                tool["name"], tool["kind"], desc, handler, input_schema=schema, effect=effect,
                auto_approve=bool(tool.get("approved")) and not changed, enabled=bool(tool.get("enabled")),
            )
            self._sync_mcp_tools_json_files()
            if changed:
                return await self._gmcp_confirm_card(message, saved, "Код изменён, тул выключен до вашего подтверждения.")
            return await self._ui_answer(
                message,
                f"✅ <b>Модульный тул обновлён:</b> <code>{utils.escape_html(saved['name'])}</code> (SHA: <code>{saved['code_sha256'][:12]}</code>)"
            )

        elif sub in ("approve", "confirm", "verify"):
            if not mgr or not rest:
                return await self._ui_answer(message, "ℹ️ Укажите имя или номер тула: <code>.ggen mcp approve &lt;имя|№&gt;</code>")
            tool = mgr.get_tool(rest)
            if not tool:
                return await self._ui_answer(message, f"🚫 Тул <code>{utils.escape_html(rest)}</code> не найден.")
            if not (tool["verified"] or mgr.is_reviewed(tool)):
                try:
                    await self._gmcp_send_for_review(tool)
                except Exception as exc:
                    return await self._ui_answer(message, f"🚫 Код не отправился: {utils.escape_html(str(exc))}")
                name = utils.escape_html(tool["name"])
                report = utils.escape_html("\n".join(tool_review.inspect_tool(tool)))
                return await self._ui_answer(
                    message,
                    f"📄 <b>Сначала посмотрите код:</b> файл с <code>{name}</code> отправлен в Избранное.\n"
                    f"<blockquote expandable>{report}</blockquote>\n"
                    f"Если всё в порядке, повторите <code>.ggen mcp approve {name}</code>.",
                )
            approved = mgr.approve_tool(tool["name"], enable=True)
            self._sync_mcp_tools_json_files()
            return await self._ui_answer(
                message,
                f"✅ <b>Тул проверен, одобрен и включён:</b> <code>{utils.escape_html(approved['name'])}</code>\n"
                f"• SHA-256: <code>{approved['code_sha256'][:12]}</code>"
            )

        elif sub in ("toggle", "on", "off"):
            if not mgr or not rest:
                return await self._ui_answer(message, "ℹ️ Укажите имя или номер: <code>.ggen mcp toggle &lt;имя|№&gt;</code>")
            updated, st = mgr.toggle_tool(rest)
            if not updated:
                return await self._ui_answer(message, f"🚫 Тул <code>{utils.escape_html(rest)}</code> не найден.")
            if st == "needs_approval":
                text, btns = self._gmcp_custom_detail_view(updated, page=1, notice="Тул не одобрен. Проверьте код перед включением!")
                form = await self._panel_form(text=text, message=message, reply_markup=btns)
                if form:
                    self._store_inline_form_ref(form, refs_attr="_gmcp_form_refs")
                else:
                    await self._ui_answer(message, text)
                return
            self._sync_mcp_tools_json_files()
            return await self._ui_answer(
                message,
                f"⚙️ Тул <code>{utils.escape_html(updated['name'])}</code>: {'🟢 ВКЛ' if st == 'enabled' else '⏸ ВЫКЛ'}"
            )

        elif sub in ("del", "delete", "rm"):
            if not mgr or not rest:
                return await self._ui_answer(message, "ℹ️ Укажите имя или номер: <code>.ggen mcp del &lt;имя|№&gt;</code>")
            removed = mgr.delete_tool(rest)
            if not removed:
                return await self._ui_answer(message, f"🚫 Тул <code>{utils.escape_html(rest)}</code> не найден.")
            self._sync_mcp_tools_json_files()
            return await self._ui_answer(message, f"🗑 Модульный тул <code>{utils.escape_html(removed['name'])}</code> удалён.")

        elif sub in ("import", "load", "apply"):
            reply = await self._rich_file_reply(await message.get_reply_message())
            raw_json = ""
            if reply and reply.media:
                try:
                    content_bytes = await reply.download_media(bytes)
                    raw_json = content_bytes.decode("utf-8-sig") if content_bytes else ""
                except Exception as exc:
                    return await self._ui_answer(message, f"🚫 Ошибка скачивания файла: {utils.escape_html(str(exc))}")
            elif reply and reply.raw_text:
                raw_json = reply.raw_text
            elif rest:
                raw_json = rest

            raw_json = (raw_json or "").strip()
            if raw_json.startswith("```"):
                raw_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_json, flags=re.IGNORECASE | re.DOTALL).strip()

            if not raw_json:
                return await self._ui_answer(
                    message,
                    "ℹ️ <b>Ответьте на .json файл модульного тула командой:</b> <code>.ggen mcp import</code>"
                )
            try:
                cat = json.loads(raw_json)
            except Exception as exc:
                return await self._ui_answer(message, f"🚫 Ошибка JSON: {utils.escape_html(str(exc))}")

            is_modular = False
            if isinstance(cat, list):
                is_modular = True
            elif isinstance(cat, dict):
                if cat.get("format") in ("gemini_mcp_tool_module", "gemini_mcp_tools_bundle") or "custom_tools" in cat or cat.get("handler") is not None:
                    is_modular = True
                elif isinstance(cat.get("tools"), list) and any(isinstance(x, dict) and x.get("handler") is not None for x in cat["tools"]):
                    is_modular = True

            if is_modular:
                if not mgr:
                    return await self._ui_answer(message, "❌ Движок <code>nexus_mcp_tools</code> не загружен.")
                try:
                    imported = mgr.import_payload(cat)
                except Exception as exc:
                    return await self._ui_answer(message, f"🚫 Ошибка разбора модульного тула: {utils.escape_html(str(exc))}")
                if not imported:
                    return await self._ui_answer(message, "⚠️ В файле не найдено корректных модульных тулов.")
                if len(imported) == 1:
                    text, btns = self._gmcp_custom_detail_view(
                        imported[0],
                        page=1,
                        notice="Тул импортирован в ИЗОЛИРОВАННОМ режиме (выключен). Проверьте код/URL ниже и нажмите «Одобрить и включить».",
                    )
                    form = await self._panel_form(text=text, message=message, reply_markup=btns)
                    if form:
                        self._store_inline_form_ref(form, refs_attr="_gmcp_form_refs")
                    else:
                        await self._ui_answer(message, text)
                    return
                text, btns = self._gmcp_custom_list_view(
                    page=1,
                    notice=f"Импортировано тулов: <b>{len(imported)}</b>. Все отмечены ⚠️ и выключены - откройте каждый для проверки кода и подтверждения.",
                )
                form = await self._panel_form(text=text, message=message, reply_markup=btns)
                if form:
                    self._store_inline_form_ref(form, refs_attr="_gmcp_form_refs")
                else:
                    await self._ui_answer(message, text)
                return

            if isinstance(cat, dict) and ({"action_metadata", "parameter_schemas", "tools"} & set(cat)):
                return await self._ui_answer(
                    message,
                    "ℹ️ Это каталог встроенных действий. Мост встроен в модуль, поэтому каталог не импортируется: "
                    "принимаются только ваши тулы.",
                )
            return await self._ui_answer(message, "🚫 В этом JSON нет тула. Примеры: <code>.ggen mcp help</code>")

        elif sub in ("file", "get", "send"):
            if not await asyncio.to_thread(os.path.exists, server_path):
                code = self._get_tg_mcp_server_script_code()
                await asyncio.to_thread(self._write_text_file_sync, server_path, code, 0o755)
            file_buf = io.BytesIO(await self._read_file_bytes_async(server_path))
            file_buf.name = "tg_mcp_server.py"
            caption = (
                "🔌 <b>Скрипт локального MCP-сервера Telegram моста</b>\n\n"
                f"Подключается через Unix-сокет <code>{utils.escape_html(sock_path)}</code>."
            )
            return await self.client.send_file(utils.get_chat_id(message), file_buf, caption=caption, reply_to=message.id)

        elif sub in ("cfg", "json", "config"):
            cfg_snippet = {"mcpServers": {"telegram-bridge": {"command": "python3", "args": [server_path]}}}
            return await self._ui_answer(
                message,
                f"⚙️ <b>Конфигурация для Claude / Cursor / Antigravity:</b>\n"
                f"<pre>{utils.escape_html(json.dumps(cfg_snippet, indent=2))}</pre>"
            )

        else:
            text, btns = self._gmcp_home_view()
            form = await self._panel_form(text=text, message=message, reply_markup=btns)
            if form:
                self._store_inline_form_ref(form, refs_attr="_gmcp_form_refs")
            else:
                await self._ui_answer(message, text)
            return

    def _sync_mcp_server_file(self) -> bool:
        try:
            from gnx.bridge._mcp_server_source import MCP_SERVER_SOURCE
        except ImportError:
            return False
        if not isinstance(MCP_SERVER_SOURCE, str) or not MCP_SERVER_SOURCE.strip():
            return False
        server_path = str(gnx_paths.mcp_server_file()) if gnx_paths else ""
        if not server_path or not os.path.isfile(server_path):
            return False
        with open(server_path, "r", encoding="utf-8") as f:
            if f.read() == MCP_SERVER_SOURCE:
                return False
        tmp = f"{server_path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(MCP_SERVER_SOURCE)
        os.chmod(tmp, 0o755)
        os.replace(tmp, server_path)
        logger.info("Gemini: tg_mcp_server.py обновлён до версии модуля")
        return True

    def _get_tg_mcp_server_script_code(self) -> str:
        server_path = str(gnx_paths.mcp_server_file())
        if os.path.exists(server_path):
            with contextlib.suppress(Exception):
                with open(server_path, "r", encoding="utf-8") as f:
                    src = f.read()
                    if src.strip():
                        return src
        try:
            from gnx.bridge._mcp_server_source import MCP_SERVER_SOURCE
            if isinstance(MCP_SERVER_SOURCE, str) and MCP_SERVER_SOURCE.strip():
                return MCP_SERVER_SOURCE
        except ImportError:
            pass
        return (
            "#!/usr/bin/env python3\n"
            "import asyncio, json, os, sys\n\n"
            "def resolve_socket_path() -> str:\n"
            "    env_sock = str(os.environ.get('GEMINI_MCP_SOCKET') or '').strip()\n"
            "    if env_sock:\n"
            "        return env_sock\n"
            "    if hasattr(os, 'getuid'):\n"
            "        uid = os.getuid()\n"
            "        uid_sock = f'/tmp/gemini_mcp_ipc_{uid}.sock'\n"
            "        if os.path.exists(uid_sock):\n"
            "            return uid_sock\n"
            "        legacy = '/tmp/gemini_mcp_ipc.sock'\n"
            "        if os.path.lexists(legacy):\n"
            "            try:\n"
            "                if os.lstat(legacy).st_uid == uid:\n"
            "                    return legacy\n"
            "            except OSError:\n"
            "                pass\n"
            "        return uid_sock\n"
            "    return '/tmp/gemini_mcp_ipc.sock'\n\n"
            "SOCKET_PATH = resolve_socket_path()\n\n"
            "async def send_ipc_request(req: dict) -> dict:\n"
            "    sock_path = resolve_socket_path()\n"
            "    if not os.path.exists(sock_path):\n"
            "        return {'ok': False, 'error': f'Socket not found ({sock_path})'}\n"
            "    ctx_id = os.environ.get('GEMINI_MCP_CTX_ID', '').strip()\n"
            "    if ctx_id and 'ctx_id' not in req:\n"
            "        req = {**req, 'ctx_id': ctx_id}\n"
            "    r, w = await asyncio.open_unix_connection(sock_path, limit=10 * 1024 * 1024)\n"
            "    try:\n"
            "        w.write((json.dumps(req, ensure_ascii=False) + '\\n').encode('utf-8'))\n"
            "        await w.drain()\n"
            "        line = await r.readline()\n"
            "        return json.loads(line.decode('utf-8')) if line else {'ok': False, 'error': 'Empty IPC response'}\n"
            "    finally:\n"
            "        w.close()\n"
            "        await w.wait_closed()\n\n"
            "async def handle_request(req: dict):\n"
            "    req_id = req.get('id')\n"
            "    method = req.get('method')\n"
            "    params = req.get('params') or {}\n"
            "    if req_id is None and str(method or '').startswith('notifications/'):\n"
            "        return None\n"
            "    if method == 'initialize':\n"
            "        return {'jsonrpc': '2.0', 'id': req_id, 'result': {'protocolVersion': '2024-11-05', 'capabilities': {'tools': {'listChanged': False}}, 'serverInfo': {'name': 'telegram-bridge', 'version': '1.0.0'}}}\n"
            "    if method == 'ping':\n"
            "        return {'jsonrpc': '2.0', 'id': req_id, 'result': {}}\n"
            "    if method == 'tools/list':\n"
            "        res = await send_ipc_request({'action': 'tools_list'})\n"
            "        return {'jsonrpc': '2.0', 'id': req_id, 'result': {'tools': res.get('tools', []) if res.get('ok') else []}}\n"
            "    if method == 'tools/call':\n"
            "        res = await send_ipc_request({'action': 'tools_call', 'name': params.get('name'), 'arguments': params.get('arguments', {})})\n"
            "        txt = res.get('text') or res.get('error') or 'Done'\n"
            "        return {'jsonrpc': '2.0', 'id': req_id, 'result': {'content': [{'type': 'text', 'text': str(txt)}], 'isError': not bool(res.get('ok'))}}\n"
            "    return {'jsonrpc': '2.0', 'id': req_id, 'error': {'code': -32601, 'message': f'Method {method!r} not found'}}\n\n"
            "async def main():\n"
            "    loop = asyncio.get_running_loop()\n"
            "    reader = asyncio.StreamReader()\n"
            "    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)\n"
            "    while True:\n"
            "        line = await reader.readline()\n"
            "        if not line:\n"
            "            break\n"
            "        s = line.decode('utf-8').strip()\n"
            "        if not s:\n"
            "            continue\n"
            "        resp = await handle_request(json.loads(s))\n"
            "        if resp is not None:\n"
            "            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + '\\n')\n"
            "            sys.stdout.flush()\n\n"
            "if __name__ == '__main__':\n"
            "    asyncio.run(main())\n"
        )
