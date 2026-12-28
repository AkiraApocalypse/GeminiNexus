"""Панели .gorch: конструктор оркестратора моделей."""

from __future__ import annotations

import contextlib
from heroku import utils
from heroku.inline.types import InlineCall
from gnx.providers import orchestrator as gnx_orchestrator, routing as gnx_provider_routing


class GorchPanelsMixin:
    def _gorch_provider_candidates(self) -> list:
        ordered = []
        seen = set()
        cli_list = ["agy", "claude_code", "codex", "opencode", "qwen_cli", "gh_copilot"]
        for p in list(self.CORE_PROVIDER_ORDER) + list(self.EXTRA_PROVIDER_ORDER) + cli_list + list(self.PROVIDER_SPECS.keys()):
            if p == "orchestrator" or p in seen:
                continue
            seen.add(p)
            ordered.append(p)
        return ordered

    def _gorch_provider_ready_icon(self, provider: str, *, html: bool = False) -> str:
        prov = self._normalize_provider_name(provider)
        if prov in gnx_provider_routing.CLI_PROVIDERS:
            ready = bool(self._get_cli_binary(prov))
            pool = getattr(self, "cli_subs_pool", None)
            if ready and pool and prov in {"claude_code", "codex"}:
                with contextlib.suppress(Exception):
                    tab = "claude" if prov == "claude_code" else "codex"
                    ready = bool(pool.filter_by_auth(pool.list_accounts(tab, sync_first=False), self._cli_pool_auth_kind(prov)))
            if ready and prov == "agy" and self._agy_uses_api_keys():
                ready = bool(self.api_keys)
            elif ready and prov == "agy" and getattr(self, "agy_pool", None):
                with contextlib.suppress(Exception):
                    ready = bool(self.agy_pool.list_accounts(sync_first=False))
        else:
            ready = bool(self._get_provider_keys(prov))
        if not ready:
            return ""
        return "✓ "

    def _gorch_home_view(self):
        cfg = self._get_orchestrator_config()
        is_primary = self._normalize_provider_name() == "orchestrator"
        modes = gnx_orchestrator.ORCHESTRATOR_MODES if gnx_orchestrator else {}
        mode_id = cfg.get("mode", "council")
        mode_meta = modes.get(mode_id, {"emoji": "🏛", "label": mode_id, "detail": ""})
        master = cfg.get("master", {})
        m_prov = str(master.get("provider", "agy"))
        m_mod = str(master.get("model", "auto"))
        m_badge = self._gorch_provider_ready_icon(m_prov, html=True)
        workers = cfg.get("workers", [])
        enabled_cnt = sum(1 for w in workers if w.get("enabled", True))

        ic_brain = self._ui_icon("orch", "🎭")
        ic_master = self._ui_icon("crown", "👑")
        ic_team = self._ui_icon("tools", "🧩")

        status_line = f"✓ <b>Активен в {self._hint('g')}</b>" if is_primary else "Не выбран (разовый запуск: <code>.gorch текст</code>)"
        lines = [
            f"{ic_brain} <b>Конструктор Оркестратора моделей</b>",
            f"Провайдер в <code>.g</code>: {status_line}",
            f"Режим: {mode_meta.get('emoji', '🎭')} <b>{utils.escape_html(mode_meta.get('label', mode_id))}</b>",
            f"<i>{utils.escape_html(mode_meta.get('detail', ''))}</i>",
            "",
            f"{ic_master} <b>Главная модель (Арбитр):</b> {m_badge}<code>{utils.escape_html(m_prov)}</code> / <code>{utils.escape_html(m_mod)}</code>",
            "",
            f"{ic_team} <b>Слоты команды ({enabled_cnt}/{len(workers)} вкл.):</b>",
        ]
        if not workers:
            lines.append("<i>Слотов пока нет - добавьте хотя бы один или используйте пресет.</i>")
        else:
            for idx, slot in enumerate(workers, start=1):
                rmeta = gnx_orchestrator.get_role_meta(slot.get("role", "analyst"), slot.get("role_custom", ""))
                st = "✓" if slot.get("enabled", True) else "✕"
                r_badge = self._gorch_provider_ready_icon(slot.get("provider", ""), html=True)
                lines.append(
                    f"{idx}. {st} {rmeta['emoji']} <b>{utils.escape_html(rmeta['label'])}</b> - "
                    f"{r_badge}<code>{utils.escape_html(slot['provider'])}/{utils.escape_html(slot['model'])}</code>"
                )

        btns = [
            [{
                "text": f"✓ Вкл. в {self._hint('g', html=False)} (выключить)" if is_primary else f"Сделать активным для {self._hint('g', html=False)}",
                "callback": self._gorch_toggle_active_cb,
            }],
        ]
        mode_row = []
        for mid in gnx_orchestrator.ORCHESTRATOR_MODE_ORDER:
            mm = modes[mid]
            mark = "✓ " if mid == mode_id else ""
            mode_row.append({
                "text": f"{mark}{mm['emoji']} {mm['label']}",
                "callback": self._gorch_set_mode_cb,
                "args": (mid,),
            })
        btns.append(mode_row)
        btns.append([
            {"text": f"👑 Главная: {m_prov}/{m_mod[:14]}", "callback": self._gorch_master_cb},
            {"text": "➕ Добавить слот", "callback": self._gorch_open_provider_picker_cb, "args": ("add",)},
        ])
        slot_row = []
        for idx, slot in enumerate(workers, start=1):
            rmeta = gnx_orchestrator.get_role_meta(slot.get("role", "analyst"), slot.get("role_custom", ""))
            st = "" if slot.get("enabled", True) else "✕ "
            slot_row.append({
                "text": f"{rmeta['emoji']} {idx}. {st}{slot['provider']}",
                "callback": self._gorch_slot_cb,
                "args": (slot["id"],),
            })
            if len(slot_row) == 2:
                btns.append(slot_row)
                slot_row = []
        if slot_row:
            btns.append(slot_row)
        btns.append([
            {"text": "📦 Пресеты", "callback": self._gorch_presets_cb},
            {"text": "⚙️ Раунды/Таймаут", "callback": self._gorch_settings_cb},
        ])
        btns.append([
            {"text": f"⬅️ Назад в {self._hint('gcfg', html=False)}", "callback": self._gcfg_home_cb},
            {"text": "❌ Закрыть", "callback": self._gorch_close_cb},
        ])
        text = self._apply_ui_theme_text("\n".join(lines), promote_leading=True)
        if self._rich_enabled():
            esc = utils.escape_html
            rich_status = f"✓ <b>Активен</b>" if is_primary else "Разовый (<code>.gorch</code>)"
            meta_rows = [
                f"<tr><td>Статус в <code>{esc(self._hint('g', html=False))}</code></td><td>{rich_status}</td></tr>",
                f"<tr><td>Режим</td><td>{mode_meta.get('emoji', '🎭')} <b>{esc(mode_meta.get('label', mode_id))}</b></td></tr>",
                f"<tr><td>Арбитр</td><td>{m_badge}<code>{esc(m_prov)}</code> / <code>{esc(m_mod)}</code></td></tr>",
            ]
            rich_blocks = [
                f"<h3>{ic_brain} Оркестратор моделей</h3>",
                f'<table bordered compact>{"".join(meta_rows)}</table>',
            ]
            detail = str(mode_meta.get("detail") or "").strip()
            if detail:
                rich_blocks.append(f"<p><i>{esc(detail)}</i></p>")
            rich_blocks.append(f"<h4>{ic_team} Слоты команды ({enabled_cnt}/{len(workers)})</h4>")
            if workers:
                slot_tbl = ['<tr><th align="center">#</th><th align="center">Ст.</th><th>Роль</th><th>Модель</th></tr>']
                for idx, slot in enumerate(workers, start=1):
                    rmeta = gnx_orchestrator.get_role_meta(slot.get("role", "analyst"), slot.get("role_custom", ""))
                    st = "✓" if slot.get("enabled", True) else "✕"
                    r_badge = self._gorch_provider_ready_icon(slot.get("provider", ""), html=True)
                    slot_tbl.append(
                        f'<tr><td align="center"><code>{idx}</code></td>'
                        f'<td align="center">{st}</td>'
                        f'<td>{rmeta["emoji"]} <b>{esc(rmeta["label"])}</b></td>'
                        f'<td>{r_badge}<code>{esc(slot["provider"])}/{esc(slot["model"])}</code></td></tr>'
                    )
                rich_blocks.append(f'<table bordered striped compact>{"".join(slot_tbl)}</table>')
            else:
                rich_blocks.append("<p><i>Слотов пока нет - добавьте хотя бы один или используйте пресет.</i></p>")
            rich_sections = [
                self._apply_ui_theme_text(blk, promote_leading=False) for blk in rich_blocks
            ]
            rich_sections.append(btns)
            text = self._rich_panel_text(text, rich_sections)
        return text, self._theme_buttons(btns)

    def _gorch_master_view(self):
        cfg = self._get_orchestrator_config()
        master = cfg.get("master", {})
        prov = str(master.get("provider", "agy"))
        mod = str(master.get("model", "auto"))
        eff = self._orchestrator_resolve_slot_model(prov, mod)
        badge = self._gorch_provider_ready_icon(prov, html=True)
        ic_master = self._ui_icon("crown", "👑")
        lines = [
            f"{ic_master} <b>Главная модель (Арбитр / Оркестратор)</b>",
            f"Провайдер: {badge}<b>{utils.escape_html(self._provider_label(prov))}</b> (<code>{utils.escape_html(prov)}</code>)",
            f"Модель в слоте: <code>{utils.escape_html(mod)}</code>",
            f"Фактическая модель: <code>{utils.escape_html(eff)}</code>",
            "",
            "<i>Главная модель объединяет ответы в Совете/Конвейере и управляет вызовами в режиме Делегирования.</i>",
        ]
        btns = [
            [
                {"text": "📡 Выбрать провайдера", "callback": self._gorch_open_provider_picker_cb, "args": ("master",)},
                {"text": "🤖 Выбрать модель", "callback": self._gorch_open_model_picker_cb, "args": ("master",)},
            ],
            [
                {
                    "text": "✍️ Ввести модель вручную",
                    "input": f"Введите model ID для {prov} (или auto)",
                    "handler": self._gorch_model_input_handler,
                    "kwargs": {"target": "master"},
                }
            ],
            [{"text": "⬅️ Назад в панель", "callback": self._gorch_home_cb}],
        ]
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    def _gorch_pick_provider_view(self, target: str):
        cfg = self._get_orchestrator_config()
        current_prov = ""
        title = "Выбор провайдера"
        ic_hdr = self._ui_icon("plug", "📡")
        if target == "master":
            current_prov = cfg["master"]["provider"]
            title = "Провайдер Главной модели"
            ic_hdr = self._ui_icon("diamond", "👑")
        elif target == "add":
            title = "Новый слот: выберите провайдера"
            ic_hdr = self._ui_icon("spark", "➕")
        elif target.startswith("slot:"):
            sid = target.split(":", 1)[1]
            _, slot = gnx_orchestrator.find_worker_slot(cfg, sid)
            current_prov = slot["provider"] if slot else ""
            title = "Смена провайдера слота"

        lines = [
            f"{ic_hdr} <b>{utils.escape_html(title)}</b>",
            "✓ - настроен ключ/CLI, без значка - ключ или CLI не найдены.",
        ]
        btns = []
        row = []
        for prov in self._gorch_provider_candidates():
            badge = self._gorch_provider_ready_icon(prov)
            mark = "✓ " if prov == current_prov else ""
            label = self._provider_label(prov)
            row.append({
                "text": f"{mark}{badge}{label}",
                **self._provider_button_icon(prov),
                "callback": self._gorch_apply_provider_cb,
                "args": (target, prov),
            })
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        back_btn = {"text": "⬅️ Назад", "callback": self._gorch_master_cb if target == "master" else (self._gorch_slot_cb if target.startswith("slot:") else self._gorch_home_cb)}
        if target.startswith("slot:"):
            back_btn["args"] = (target.split(":", 1)[1],)
        btns.append([back_btn])
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    _GORCH_MODELS_PAGE = 12

    def _gorch_target_provider(self, target: str) -> str:
        cfg = self._get_orchestrator_config()
        if target == "master":
            return cfg["master"]["provider"]
        _, slot = gnx_orchestrator.find_worker_slot(cfg, target.split(":", 1)[1])
        return slot["provider"] if slot else "google"

    async def _gorch_models_for(self, prov: str) -> list:
        try:
            models = list(await self._get_provider_model_catalog(prov) or [])
        except Exception:
            models = []
        return models or list(self._provider_curated_models(prov) or [])

    def _gorch_pick_model_view(self, target: str, models: list = None, page: int = 0):
        cfg = self._get_orchestrator_config()
        if target == "master":
            prov = cfg["master"]["provider"]
            cur_model = cfg["master"]["model"]
            title = f"Модель арбитра ({self._provider_label(prov)})"
            ic_hdr = self._ui_icon("diamond", "👑")
            back_cb, back_args = self._gorch_master_cb, ()
        else:
            sid = target.split(":", 1)[1]
            _, slot = gnx_orchestrator.find_worker_slot(cfg, sid)
            prov = slot["provider"] if slot else "google"
            cur_model = slot["model"] if slot else "auto"
            title = f"Модель слота ({self._provider_label(prov)})"
            ic_hdr = self._ui_icon("spark", "🤖")
            back_cb, back_args = self._gorch_slot_cb, (sid,)

        all_models = list(models if models is not None else (self._provider_curated_models(prov) or []))
        per = self._GORCH_MODELS_PAGE
        pages = max(1, (len(all_models) + per - 1) // per)
        page = max(0, min(int(page or 0), pages - 1))
        curated = all_models[page * per:(page + 1) * per]
        eff = self._orchestrator_resolve_slot_model(prov, "auto") or "CLI default"
        lines = [
            f"{ic_hdr} <b>{utils.escape_html(title)}</b>",
            f"Текущая: <code>{utils.escape_html(cur_model)}</code>",
            f"auto → <code>{utils.escape_html(eff)}</code>",
        ]
        btns = [
            [{"text": f"{'✓ ' if cur_model == 'auto' else ''}🔄 auto ({eff[:22]})", "callback": self._gorch_apply_model_cb, "args": (target, "auto")}],
        ]
        row = []
        for mname in curated:
            mark = "✓ " if mname == cur_model else ""
            row.append({
                "text": f"{mark}{mname}",
                "callback": self._gorch_apply_model_cb,
                "args": (target, mname),
            })
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        if pages > 1:
            nav = []
            if page > 0:
                nav.append({"text": "◀️", "callback": self._gorch_model_page_cb, "args": (target, page - 1)})
            nav.append({"text": f"{page + 1}/{pages}", "callback": self._gorch_model_page_cb, "args": (target, page)})
            if page < pages - 1:
                nav.append({"text": "▶️", "callback": self._gorch_model_page_cb, "args": (target, page + 1)})
            btns.append(nav)
        btns.append([
            {
                "text": "✍️ Ввести model ID вручную",
                "input": f"Введите model ID для {prov}",
                "handler": self._gorch_model_input_handler,
                "kwargs": {"target": target},
            }
        ])
        btns.append([{"text": "⬅️ Назад", "callback": back_cb, "args": back_args}])
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    def _gorch_slot_view(self, slot_id: str):
        cfg = self._get_orchestrator_config()
        idx, slot = gnx_orchestrator.find_worker_slot(cfg, slot_id)
        if not slot:
            return self._gorch_home_view()
        rmeta = gnx_orchestrator.get_role_meta(slot.get("role", "analyst"), slot.get("role_custom", ""))
        badge = self._gorch_provider_ready_icon(slot["provider"], html=True)
        eff = self._orchestrator_resolve_slot_model(slot["provider"], slot["model"])
        ic_slot = self._ui_icon("tools", "🧩")
        ic_status = "✓" if slot.get("enabled", True) else "✕"
        lines = [
            f"{ic_slot} <b>Слот #{idx + 1}: {rmeta['emoji']} {utils.escape_html(rmeta['label'])}</b>",
            f"Статус: {ic_status} {'Включён' if slot.get('enabled', True) else 'Выключен'}",
            f"Провайдер: {badge}<b>{utils.escape_html(self._provider_label(slot['provider']))}</b> (<code>{utils.escape_html(slot['provider'])}</code>)",
            f"Модель: <code>{utils.escape_html(slot['model'])}</code> (фактически: <code>{utils.escape_html(eff)}</code>)",
            f"Инструкция роли: <i>{utils.escape_html(rmeta['prompt'])}</i>",
            (
                f"Своя инструкция слота: <i>задана ({len(slot.get('system_prompt') or '')} симв.)</i>"
                if slot.get("system_prompt") else
                "Своя инструкция слота: <i>нет</i> - основной промпт из конфига получает только главная модель"
            ),
        ]
        target = f"slot:{slot_id}"
        btns = [
            [
                {"text": "✕ Выключить" if slot.get("enabled", True) else "✓ Включить", "callback": self._gorch_slot_toggle_cb, "args": (slot_id,)},
                {"text": "🗑 Удалить слот", "callback": self._gorch_slot_delete_cb, "args": (slot_id,)},
            ],
            [
                {"text": f"📡 Провайдер: {slot['provider']}", "callback": self._gorch_open_provider_picker_cb, "args": (target,)},
                {"text": f"🤖 Модель: {slot['model'][:14]}", "callback": self._gorch_open_model_picker_cb, "args": (target,)},
            ],
            [
                {"text": f"{rmeta['emoji']} Сменить роль ({rmeta['label']})", "callback": self._gorch_open_role_picker_cb, "args": (slot_id,)},
            ],
            [
                {
                    "text": "✍️ Своя инструкция слота",
                    "input": "System prompt только для этого слота («-» - убрать)",
                    "handler": self._gorch_slot_prompt_input_handler,
                    "kwargs": {"slot_id": slot_id},
                },
            ],
            [
                {"text": "⬆️ Выше", "callback": self._gorch_slot_move_cb, "args": (slot_id, -1)},
                {"text": "⬇️ Ниже", "callback": self._gorch_slot_move_cb, "args": (slot_id, 1)},
            ],
            [{"text": "⬅️ К панели оркестратора", "callback": self._gorch_home_cb}],
        ]
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    def _gorch_pick_role_view(self, slot_id: str):
        cfg = self._get_orchestrator_config()
        _, slot = gnx_orchestrator.find_worker_slot(cfg, slot_id)
        cur_role = slot.get("role", "analyst") if slot else "analyst"
        ic_brain = self._ui_icon("orch", "🎭")
        lines = [
            f"{ic_brain} <b>Выберите роль для слота</b>",
            "Роль задаёт специализацию модели в Совете, Конвейере и Делегировании.",
        ]
        btns = []
        row = []
        for role_id in gnx_orchestrator.ORCHESTRATOR_ROLE_ORDER:
            rm = gnx_orchestrator.ORCHESTRATOR_ROLES[role_id]
            mark = "✓ " if role_id == cur_role else ""
            row.append({
                "text": f"{mark}{rm['emoji']} {rm['label']}",
                "callback": self._gorch_apply_role_cb,
                "args": (slot_id, role_id),
            })
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        btns.append([
            {
                "text": "✍️ Своя роль (текст)",
                "input": "Введите название роли (например: Юрист или Переводчик)",
                "handler": self._gorch_custom_role_input_handler,
                "kwargs": {"slot_id": slot_id},
            }
        ])
        btns.append([{"text": "⬅️ К слоту", "callback": self._gorch_slot_cb, "args": (slot_id,)}])
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    def _gorch_presets_view(self):
        cfg = self._get_orchestrator_config()
        presets = gnx_orchestrator.list_all_presets(cfg)
        active = cfg.get("active_preset", "")
        ic_pkg = self._ui_icon("box", "📦")
        ic_pin = self._ui_icon("pin", "📌")
        ic_star = self._ui_icon("spark", "⭐")
        lines = [
            f"{ic_pkg} <b>Пресеты оркестратора</b>",
            "Нажмите на пресет, чтобы загрузить его раскладку, или сохраните текущую сборку.",
            "",
        ]
        btns = []
        for p in presets:
            mark = "✓ " if p["id"] == active else ""
            tag_btn = "📌" if p.get("builtin") else "⭐"
            tag_html = ic_pin if p.get("builtin") else ic_star
            lines.append(f"{tag_html} <b>{utils.escape_html(p['name'])}</b> - <i>{utils.escape_html(p['description'])}</i>")
            row = [{"text": f"{mark}{tag_btn} {p['name']}", "callback": self._gorch_apply_preset_cb, "args": (p["id"],)}]
            if not p.get("builtin"):
                row.append({"text": "🗑", "callback": self._gorch_delete_preset_cb, "args": (p["id"],)})
            btns.append(row)
        btns.append([
            {
                "text": "💾 Сохранить текущую сборку",
                "input": "Введите название нового пресета",
                "handler": self._gorch_save_preset_input_handler,
            }
        ])
        btns.append([{"text": "⬅️ Назад в панель", "callback": self._gorch_home_cb}])
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    def _gorch_settings_view(self):
        cfg = self._get_orchestrator_config()
        ic_gear = self._ui_icon("gear", "⚙️")
        lines = [
            f"{ic_gear} <b>Параметры выполнения Оркестратора</b>",
            f"• Макс. раундов (для Делегирования): <code>{cfg['max_rounds']}</code>",
            f"• Таймаут на модель: <code>{cfg['worker_timeout_s']} сек.</code>",
            "",
            "<i>CLI-провайдеры с одинаковым именем автоматически выстраиваются в безопасную очередь (1 процесс за раз), разные провайдеры работают параллельно.</i>",
        ]
        btns = [
            [
                {"text": f"🔁 Раунды: {cfg['max_rounds']}", "callback": self._gorch_cycle_rounds_cb},
                {"text": f"⏱ Таймаут: {cfg['worker_timeout_s']}s", "callback": self._gorch_cycle_timeout_cb},
            ],
            [{"text": "⬅️ Назад в панель", "callback": self._gorch_home_cb}],
        ]
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    async def _gorch_home_cb(self, call: InlineCall):
        text, btns = self._gorch_home_view()
        await self._panel_edit(call, text, btns)

    async def _gorch_close_cb(self, call: InlineCall):
        await call.delete()

    _GORCH_PREV_PROVIDER_KEY = "orch_prev_provider"

    def _gorch_enable_for_g(self) -> None:
        self._switch_provider("orchestrator")

    def _gorch_restore_previous_provider(self) -> str:
        prev = ""
        with contextlib.suppress(Exception):
            prev = str(self.db.get(self.strings["name"], self._GORCH_PREV_PROVIDER_KEY, "") or "")
        candidates = [prev, str((self._get_orchestrator_config().get("master") or {}).get("provider") or ""), "google"]
        for prov in candidates:
            prov = self._normalize_provider_name(prov) if prov else ""
            if prov and prov != "orchestrator":
                try:
                    self._switch_provider(prov)
                    return prov
                except ValueError:
                    continue
        return self._normalize_provider_name()

    async def _gorch_toggle_active_cb(self, call: InlineCall):
        current = self._normalize_provider_name()
        if current == "orchestrator":
            prov = self._gorch_restore_previous_provider()
            note = f"Переключено обратно на {self._provider_label(prov)} (Оркестратор доступен через {self._hint('gorch', html=False)})"
        else:
            self._gorch_enable_for_g()
            note = f"Оркестратор включён для {self._hint('g', html=False)}!"
        text, btns = self._gorch_home_view()
        await self._panel_edit(call, text, btns)
        with contextlib.suppress(Exception):
            await call.answer(note)

    async def _gorch_set_mode_cb(self, call: InlineCall, mode_id: str):
        cfg = self._get_orchestrator_config()
        if gnx_orchestrator and mode_id in gnx_orchestrator.ORCHESTRATOR_MODES:
            cfg["mode"] = mode_id
            cfg["active_preset"] = ""
            self._save_orchestrator_config(cfg)
        text, btns = self._gorch_home_view()
        await self._panel_edit(call, text, btns)

    async def _gorch_master_cb(self, call: InlineCall):
        text, btns = self._gorch_master_view()
        await self._panel_edit(call, text, btns)

    async def _gorch_open_provider_picker_cb(self, call: InlineCall, target: str):
        text, btns = self._gorch_pick_provider_view(target)
        await self._panel_edit(call, text, btns)

    async def _gorch_apply_provider_cb(self, call: InlineCall, target: str, provider: str):
        cfg = self._get_orchestrator_config()
        prov = self._normalize_provider_name(provider)
        if target == "master":
            cfg["master"] = {"provider": prov, "model": "auto"}
            cfg["active_preset"] = ""
            self._save_orchestrator_config(cfg)
            text, btns = self._gorch_pick_model_view("master", await self._gorch_models_for(prov))
            return await self._panel_edit(call, text, btns)
        if target == "add":
            slot = gnx_orchestrator.make_worker_slot(provider=prov, model="auto", role="analyst")
            cfg, added = gnx_orchestrator.add_worker_slot(cfg, slot)
            if not added:
                with contextlib.suppress(Exception):
                    await call.answer("Достигнут лимит слотов (12).", show_alert=True)
                text, btns = self._gorch_home_view()
                return await self._panel_edit(call, text, btns)
            self._save_orchestrator_config(cfg)
            text, btns = self._gorch_slot_view(added["id"])
            return await self._panel_edit(call, text, btns)
        if target.startswith("slot:"):
            sid = target.split(":", 1)[1]
            _, slot = gnx_orchestrator.find_worker_slot(cfg, sid)
            if slot:
                slot["provider"] = prov
                slot["model"] = "auto"
                cfg["active_preset"] = ""
                self._save_orchestrator_config(cfg)
            text, btns = self._gorch_slot_view(sid)
            return await self._panel_edit(call, text, btns)
        text, btns = self._gorch_home_view()
        await self._panel_edit(call, text, btns)

    async def _gorch_open_model_picker_cb(self, call: InlineCall, target: str):
        with contextlib.suppress(Exception):
            await call.answer("Загружаю модели…")
        models = await self._gorch_models_for(self._gorch_target_provider(target))
        text, btns = self._gorch_pick_model_view(target, models)
        await self._panel_edit(call, text, btns)

    async def _gorch_model_page_cb(self, call: InlineCall, target: str, page: int):
        models = await self._gorch_models_for(self._gorch_target_provider(target))
        text, btns = self._gorch_pick_model_view(target, models, page)
        await self._panel_edit(call, text, btns)

    async def _gorch_apply_model_cb(self, call: InlineCall, target: str, model_name: str):
        cfg = self._get_orchestrator_config()
        clean_m = str(model_name or "auto").strip() or "auto"
        if target == "master":
            cfg["master"]["model"] = clean_m
            cfg["active_preset"] = ""
            self._save_orchestrator_config(cfg)
            text, btns = self._gorch_master_view()
            return await self._panel_edit(call, text, btns)
        if target.startswith("slot:"):
            sid = target.split(":", 1)[1]
            _, slot = gnx_orchestrator.find_worker_slot(cfg, sid)
            if slot:
                slot["model"] = clean_m
                cfg["active_preset"] = ""
                self._save_orchestrator_config(cfg)
            text, btns = self._gorch_slot_view(sid)
            return await self._panel_edit(call, text, btns)
        text, btns = self._gorch_home_view()
        await self._panel_edit(call, text, btns)

    async def _gorch_model_input_handler(self, call: InlineCall, query: str = None, *args, target: str = "master", **kwargs):
        raw_val = query or kwargs.get("query") or kwargs.get("text") or kwargs.get("value") or ""
        clean_m = str(raw_val).strip()
        if not clean_m:
            return await call.answer("Модель не указана.", show_alert=True)
        await self._gorch_apply_model_cb(call, target or kwargs.get("target", "master"), clean_m)

    async def _gorch_slot_cb(self, call: InlineCall, slot_id: str):
        text, btns = self._gorch_slot_view(slot_id)
        await self._panel_edit(call, text, btns)

    async def _gorch_slot_toggle_cb(self, call: InlineCall, slot_id: str):
        cfg = self._get_orchestrator_config()
        cfg, ok = gnx_orchestrator.toggle_worker_slot(cfg, slot_id)
        if ok:
            self._save_orchestrator_config(cfg)
        text, btns = self._gorch_slot_view(slot_id)
        await self._panel_edit(call, text, btns)

    async def _gorch_slot_move_cb(self, call: InlineCall, slot_id: str, direction: int):
        cfg = self._get_orchestrator_config()
        cfg, ok = gnx_orchestrator.move_worker_slot(cfg, slot_id, direction)
        if ok:
            self._save_orchestrator_config(cfg)
        text, btns = self._gorch_slot_view(slot_id)
        await self._panel_edit(call, text, btns)

    async def _gorch_slot_delete_cb(self, call: InlineCall, slot_id: str):
        cfg = self._get_orchestrator_config()
        cfg, ok = gnx_orchestrator.remove_worker_slot(cfg, slot_id)
        if ok:
            self._save_orchestrator_config(cfg)
        text, btns = self._gorch_home_view()
        await self._panel_edit(call, text, btns)

    async def _gorch_open_role_picker_cb(self, call: InlineCall, slot_id: str):
        text, btns = self._gorch_pick_role_view(slot_id)
        await self._panel_edit(call, text, btns)

    async def _gorch_apply_role_cb(self, call: InlineCall, slot_id: str, role_id: str):
        cfg = self._get_orchestrator_config()
        _, slot = gnx_orchestrator.find_worker_slot(cfg, slot_id)
        if slot:
            slot["role"] = role_id
            slot["role_custom"] = ""
            cfg["active_preset"] = ""
            self._save_orchestrator_config(cfg)
        text, btns = self._gorch_slot_view(slot_id)
        await self._panel_edit(call, text, btns)

    async def _gorch_slot_prompt_input_handler(self, call: InlineCall, query: str = None, *args, slot_id: str = "", **kwargs):
        raw_val = str(query or kwargs.get("query") or kwargs.get("text") or kwargs.get("value") or "").strip()
        if raw_val in {"-", "—", "none", "reset"}:
            raw_val = ""
        sid = slot_id or kwargs.get("slot_id", "")
        cfg = self._get_orchestrator_config()
        _, slot = gnx_orchestrator.find_worker_slot(cfg, sid)
        if slot:
            slot["system_prompt"] = raw_val[:4000]
            cfg["active_preset"] = ""
            self._save_orchestrator_config(cfg)
        text, btns = self._gorch_slot_view(sid)
        await self._panel_edit(call, text, btns)

    async def _gorch_custom_role_input_handler(self, call: InlineCall, query: str = None, *args, slot_id: str = "", **kwargs):
        raw_val = query or kwargs.get("query") or kwargs.get("text") or kwargs.get("value") or ""
        custom_label = str(raw_val).strip()[:32]
        if not custom_label:
            return await call.answer("Название роли пустое.", show_alert=True)
        sid = slot_id or kwargs.get("slot_id", "")
        cfg = self._get_orchestrator_config()
        _, slot = gnx_orchestrator.find_worker_slot(cfg, sid)
        if slot:
            slot["role"] = "custom"
            slot["role_custom"] = custom_label
            cfg["active_preset"] = ""
            self._save_orchestrator_config(cfg)
        text, btns = self._gorch_slot_view(sid)
        await self._panel_edit(call, text, btns)

    async def _gorch_presets_cb(self, call: InlineCall):
        text, btns = self._gorch_presets_view()
        await self._panel_edit(call, text, btns)

    async def _gorch_apply_preset_cb(self, call: InlineCall, preset_id: str):
        cfg = self._get_orchestrator_config()
        cfg, ok = gnx_orchestrator.apply_preset(cfg, preset_id)
        if ok:
            self._save_orchestrator_config(cfg)
            with contextlib.suppress(Exception):
                await call.answer("Пресет применён")
        text, btns = self._gorch_home_view()
        await self._panel_edit(call, text, btns)

    async def _gorch_delete_preset_cb(self, call: InlineCall, preset_id: str):
        cfg = self._get_orchestrator_config()
        cfg, ok = gnx_orchestrator.delete_user_preset(cfg, preset_id)
        if ok:
            self._save_orchestrator_config(cfg)
        text, btns = self._gorch_presets_view()
        await self._panel_edit(call, text, btns)

    async def _gorch_save_preset_input_handler(self, call: InlineCall, query: str = None, *args, **kwargs):
        raw_val = query or kwargs.get("query") or kwargs.get("text") or kwargs.get("value") or ""
        cfg = self._get_orchestrator_config()
        cfg, _ = gnx_orchestrator.save_user_preset(cfg, str(raw_val).strip())
        self._save_orchestrator_config(cfg)
        text, btns = self._gorch_presets_view()
        await self._panel_edit(call, text, btns)

    async def _gorch_settings_cb(self, call: InlineCall):
        text, btns = self._gorch_settings_view()
        await self._panel_edit(call, text, btns)

    async def _gorch_cycle_rounds_cb(self, call: InlineCall):
        cfg = self._get_orchestrator_config()
        cur = int(cfg.get("max_rounds", 3))
        cfg["max_rounds"] = 1 if cur >= 6 else cur + 1
        self._save_orchestrator_config(cfg)
        text, btns = self._gorch_settings_view()
        await self._panel_edit(call, text, btns)

    async def _gorch_cycle_timeout_cb(self, call: InlineCall):
        cfg = self._get_orchestrator_config()
        options = [60, 120, 180, 300, 480]
        cur = int(cfg.get("worker_timeout_s", 180))
        next_val = next((v for v in options if v > cur), options[0])
        cfg["worker_timeout_s"] = next_val
        self._save_orchestrator_config(cfg)
        text, btns = self._gorch_settings_view()
        await self._panel_edit(call, text, btns)
