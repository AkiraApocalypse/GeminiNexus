"""Интерактивный Rich-пикер моделей и thinking-уровней для .gcfg model --s и 📋 Модели."""

from __future__ import annotations

import contextlib
from heroku import utils
from heroku.inline.types import InlineCall
from gnx.providers.catalog import MODEL_THINKING_LEVELS
from ..base import _scrub_secrets


class ModelPickerMixin:
    _GCFG_MODELS_PAGE = 10

    def _forget_model_catalog(self, provider: str) -> None:
        cache = getattr(self, "_model_catalog_cache", None)
        if isinstance(cache, dict):
            for k in [k for k in cache if str(k).split("@", 1)[0] == provider]:
                cache.pop(k, None)
        sources = getattr(self, "_model_catalog_sources", None)
        if isinstance(sources, dict):
            for k in [k for k in sources if str(k).split("@", 1)[0] == provider]:
                sources.pop(k, None)
        if provider == "codex":
            self._codex_model_efforts = {}

    @staticmethod
    def _gcfg_model_filter_key(provider: str, target=None) -> tuple[str, str]:
        return (str(provider or ""), str(getattr(target, "unit_id", "") or ""))

    def _gcfg_model_filter_get(self, provider: str, target=None) -> str:
        filters = getattr(self, "_gcfg_model_filters", None)
        if not isinstance(filters, dict):
            return ""
        unit_id = str(getattr(target, "unit_id", "") or "")
        if unit_id:
            return str(filters.get((provider, unit_id), "") or "")
        return str(filters.get((provider, ""), "") or filters.get(provider, "") or "")

    def _gcfg_model_filter_set(self, provider: str, query: str, target=None) -> str:
        filters = getattr(self, "_gcfg_model_filters", None)
        if not isinstance(filters, dict):
            filters = self._gcfg_model_filters = {}
        key = self._gcfg_model_filter_key(provider, target)
        clean_q = str(query or "").strip()[:60]
        if clean_q:
            filters.pop(key, None)
            filters[key] = clean_q
            while len(filters) > 64:
                filters.pop(next(iter(filters)), None)
        else:
            filters.pop(key, None)
        return clean_q

    @staticmethod
    def _gcfg_short_label(text: str, limit: int = 80) -> str:
        s = str(text or "")
        return s if len(s) <= limit else s[:limit - 1] + "…"

    async def _gcfg_models_cb(self, call: InlineCall, provider: str, page: int = 0, standalone: bool = False):
        provider = self._normalize_provider_name(provider)
        with contextlib.suppress(Exception):
            await call.answer("Загружаю список моделей…")
        try:
            models = list(await self._get_provider_model_catalog(provider) or [])
        except Exception as e:
            text, btns = self._gcfg_provider_view(provider)
            safe_err = _scrub_secrets(str(e))[:150]
            return await self._panel_edit(call, text + f"\n\n{self._ui_icon('warn', '⚠️')} Список моделей не загрузился: <code>{utils.escape_html(safe_err)}</code>", reply_markup=btns)
        filt = self._gcfg_model_filter_get(provider, call)
        text, btns = self._gcfg_models_view(provider, models, page, standalone=standalone, filt=filt)
        await self._panel_edit(call, text, reply_markup=btns)

    def _gcfg_models_rich_sections(
        self,
        provider: str,
        *,
        catalog_label: str,
        total_count: int,
        shown_count: int,
        filt: str,
        current_base: str,
        current_eff: str,
        think_meta: dict,
        notice: str,
        model_btns: list,
        thinking_row: list,
        footer_btns: list,
        docs_url: str,
    ) -> list:
        esc = utils.escape_html
        prov_label = self._cli_label(provider) if provider in self.CLI_PROVIDERS else self._provider_label(provider)
        short_cur = self._gcfg_short_label(current_base, 80)
        cur_model_cell = f"<code>{esc(short_cur)}</code>" if short_cur else "<i>не задана</i>"
        if think_meta["supported"]:
            cur_lvl = think_meta["current"] or "default"
            think_cell = f"<code>{esc(cur_lvl)}</code> · доступно: {esc('/'.join(think_meta['supported']))}"
        else:
            think_cell = "<i>не поддерживается моделью</i>"
        cat_cell = f"{esc(catalog_label)} · <code>{total_count}</code>"
        if filt:
            cat_cell += f" (по «{esc(self._gcfg_short_label(filt, 40))}»: <code>{shown_count}</code>)"
        table_html = (
            "<table>"
            f"<tr><td>Модель</td><td>{cur_model_cell}</td></tr>"
            f"<tr><td>Thinking</td><td>{think_cell}</td></tr>"
            f"<tr><td>Каталог</td><td>{cat_cell}</td></tr>"
            "</table>"
        )
        sections: list = [
            f"<h3>{self._ui_icon('list', '📋')} Модели · {esc(prov_label)}</h3>",
            table_html,
        ]
        if notice:
            sections.append(f"<p>{self._gcfg_short_label(notice, 260) if '<' not in notice else notice[:320]}</p>")
        if model_btns:
            sections.append(model_btns)
        else:
            sections.append("<p><i>Ничего не найдено - измените поиск или введите модель вручную.</i></p>")
        sections.append(f"<h4>{self._ui_icon('brain', '🧠')} Thinking</h4>")
        sections.append([thinking_row])
        if footer_btns:
            sections.append(footer_btns)
        if docs_url and str(docs_url).startswith(("https://", "http://")):
            sections.append(f'<p>{self._ui_icon("docs", "📚")} <a href="{esc(docs_url)}">Документация моделей</a></p>')
        return sections

    def _gcfg_models_view(
        self,
        provider: str,
        models: list,
        page: int = 0,
        *,
        standalone: bool = False,
        notice: str = "",
        filt: str | None = None,
    ):
        provider = self._normalize_provider_name(provider)
        filt = str(self._gcfg_model_filter_get(provider) if filt is None else filt or "")
        grouped = self._group_provider_models(provider, models)
        if filt:
            q_low = filt.lower()
            shown = [
                entry for entry in grouped
                if q_low in entry["base"].lower() or any(q_low in v.lower() for v in entry["variants"].values())
            ]
        else:
            shown = grouped

        per = self._GCFG_MODELS_PAGE
        pages = max(1, (len(shown) + per - 1) // per)
        page = max(0, min(int(page or 0), pages - 1))

        current_eff = self._provider_picker_current_model(provider)
        current_base, _ = self._split_model_effort_variant(provider, current_eff)
        variants_by_base = {entry["base"]: entry["variants"] for entry in grouped}
        current_variants = variants_by_base.get(current_base, {})
        think_meta = self._model_thinking_meta(
            provider,
            current_base,
            current_variants,
            effective_model=current_eff,
        )

        live = self._model_catalog_is_live(provider) if hasattr(self, "_model_catalog_is_live") else False
        catalog_label = "С сервера провайдера" if live else "Встроенный список"
        prov_label = self._cli_label(provider) if provider in self.CLI_PROVIDERS else self._provider_label(provider)
        esc = utils.escape_html
        short_cur = self._gcfg_short_label(current_base, 80)

        lines = [
            f"{self._ui_icon('list', '📋')} <b>Модели · {esc(prov_label)}</b>",
            f"Сейчас: <code>{esc(short_cur)}</code>" if short_cur else "Сейчас: <i>не задана</i>",
            (
                f"Thinking: <code>{esc(think_meta['current'] or 'default')}</code> ({esc('/'.join(think_meta['supported']))})"
                if think_meta["supported"]
                else "Thinking: <i>не поддерживается моделью</i>"
            ),
            f"{catalog_label} · всего <code>{len(grouped)}</code>"
            + (f" · по «{esc(self._gcfg_short_label(filt, 40))}»: <code>{len(shown)}</code>" if filt else ""),
        ]
        if notice:
            lines.append("")
            lines.append(notice)
        if not shown:
            lines.append("<i>Ничего не найдено - измените поиск или введите модель вручную (✏️ Модель).</i>")
        docs_url = str(self._provider_spec(provider).get("docs_url") or "")
        if docs_url and docs_url.startswith(("https://", "http://")):
            lines.append(f'<a href="{esc(docs_url)}">Документация моделей</a>')

        model_btns = []
        for entry in shown[page * per:(page + 1) * per]:
            base = entry["base"]
            is_active = base == current_base
            short_name = self._gcfg_short_label(base, 48)
            btn = {
                "text": ("✓ " if is_active else "") + short_name,
                "callback": self._gcfg_model_pick_cb,
                "args": (provider, base, page, standalone),
            }
            if is_active:
                btn["style"] = "primary"
            model_btns.append([btn])

        thinking_row = []
        supported = think_meta["supported"]
        cur_lvl = think_meta["current"]
        for lvl in MODEL_THINKING_LEVELS:
            if lvl in supported:
                is_cur = lvl == cur_lvl
                btn = {
                    "text": ("✓ " if is_cur else "") + lvl,
                    "callback": self._gcfg_model_effort_cb,
                    "args": (provider, lvl, page, standalone, current_base),
                }
                if is_cur:
                    btn["style"] = "primary"
                thinking_row.append(btn)
            else:
                thinking_row.append({
                    "text": lvl,
                    "disabled": True,
                    "action": "answer",
                    "message": f"Уровень {lvl} недоступен для этой модели",
                })

        footer_btns = []
        if pages > 1:
            nav = []
            if page > 0:
                nav.append({"text": "◀️", "callback": self._gcfg_models_page_cb, "args": (provider, page - 1, standalone)})
            nav.append({"text": f"{page + 1}/{pages}", "callback": self._gcfg_models_page_cb, "args": (provider, page, standalone)})
            if page < pages - 1:
                nav.append({"text": "▶️", "callback": self._gcfg_models_page_cb, "args": (provider, page + 1, standalone)})
            footer_btns.append(nav)
        tools = [{
            "text": "🔍 Поиск",
            "input": "Часть названия модели",
            "handler": self._gcfg_models_search_input,
            "kwargs": {"provider": provider, "standalone": standalone},
        }]
        if filt:
            tools.append({"text": "✖️ Сбросить поиск", "callback": self._gcfg_models_search_reset_cb, "args": (provider, standalone)})
        footer_btns.append(tools)
        if standalone:
            footer_btns.append([
                {"text": "⚙️ Настройки", "callback": self._gcfg_open_cb, "args": (provider,)},
                {"text": "❌ Закрыть", "callback": self._gcfg_close_cb},
            ])
        else:
            footer_btns.append([{"text": "⬅️ Назад", "callback": self._gcfg_open_cb, "args": (provider,)}])

        btns = [*model_btns, thinking_row, *footer_btns]
        text = "\n".join(lines)
        if self._rich_enabled():
            text = self._rich_panel_text(
                text,
                self._gcfg_models_rich_sections(
                    provider,
                    catalog_label=catalog_label,
                    total_count=len(grouped),
                    shown_count=len(shown),
                    filt=filt,
                    current_base=current_base,
                    current_eff=current_eff,
                    think_meta=think_meta,
                    notice=notice,
                    model_btns=model_btns,
                    thinking_row=thinking_row,
                    footer_btns=footer_btns,
                    docs_url=docs_url,
                ),
            )
        return text, self._theme_buttons(btns)

    async def _gcfg_models_page_cb(self, call: InlineCall, provider: str, page: int, standalone: bool = False):
        provider = self._normalize_provider_name(provider)
        models = list(await self._get_provider_model_catalog(provider) or [])
        filt = self._gcfg_model_filter_get(provider, call)
        text, btns = self._gcfg_models_view(provider, models, page, standalone=standalone, filt=filt)
        await self._panel_edit(call, text, reply_markup=btns)

    async def _gcfg_models_search_input(
        self,
        call: InlineCall,
        query: str = None,
        *args,
        provider: str = None,
        standalone: bool = False,
        **kwargs,
    ):
        provider = self._normalize_provider_name(provider or kwargs.get("provider") or "")
        clean_q = self._gcfg_model_filter_set(provider, query or kwargs.get("query") or "", call)
        models = list(await self._get_provider_model_catalog(provider) or [])
        text, btns = self._gcfg_models_view(provider, models, 0, standalone=standalone, filt=clean_q)
        await self._panel_edit(call, text, reply_markup=btns)

    async def _gcfg_models_search_reset_cb(self, call: InlineCall, provider: str, standalone: bool = False):
        provider = self._normalize_provider_name(provider)
        self._gcfg_model_filter_set(provider, "", call)
        models = list(await self._get_provider_model_catalog(provider) or [])
        text, btns = self._gcfg_models_view(provider, models, 0, standalone=standalone, filt="")
        await self._panel_edit(call, text, reply_markup=btns)

    async def _gcfg_model_pick_cb(
        self,
        call: InlineCall,
        provider: str,
        model: str,
        page: int = 0,
        standalone: bool = False,
    ):
        provider = self._normalize_provider_name(provider)
        try:
            models = list(await self._get_provider_model_catalog(provider) or [])
            if not models:
                raise ValueError(self.strings["model_catalog_empty"])
        except Exception as e:
            return await call.answer(_scrub_secrets(str(e))[:150], show_alert=True)
        grouped = self._group_provider_models(provider, models)
        entry = next((e for e in grouped if e["base"] == model), None)
        if entry is None and provider in {"agy", "antigravity"}:
            await call.answer("Модель больше недоступна в каталоге - список обновлён.", show_alert=True)
            filt = self._gcfg_model_filter_get(provider, call)
            text, btns = self._gcfg_models_view(provider, models, page, standalone=standalone, filt=filt)
            return await self._panel_edit(call, text, reply_markup=btns)
        variants = entry["variants"] if entry is not None else {}
        try:
            saved_model, active_eff = self._apply_provider_model_and_thinking(
                provider,
                model,
                variants=variants,
            )
        except Exception as e:
            return await call.answer(_scrub_secrets(str(e))[:150], show_alert=True)
        notice = f"{self._ui_icon('ok', '✅')} Модель: <code>{utils.escape_html(self._gcfg_short_label(saved_model, 80))}</code>"
        if active_eff and active_eff in MODEL_THINKING_LEVELS:
            notice += f" · Thinking: <code>{utils.escape_html(active_eff)}</code>"
        filt = self._gcfg_model_filter_get(provider, call)
        text, btns = self._gcfg_models_view(provider, models, page, standalone=standalone, notice=notice, filt=filt)
        await self._panel_edit(call, text, reply_markup=btns)

    async def _gcfg_model_effort_cb(
        self,
        call: InlineCall,
        provider: str,
        level: str,
        page: int = 0,
        standalone: bool = False,
        expected_model: str = "",
    ):
        provider = self._normalize_provider_name(provider)
        level = str(level or "").strip().lower()
        try:
            models = list(await self._get_provider_model_catalog(provider) or [])
            if not models:
                raise ValueError(self.strings["model_catalog_empty"])
        except Exception as e:
            return await call.answer(_scrub_secrets(str(e))[:150], show_alert=True)
        grouped = self._group_provider_models(provider, models)
        current_eff = self._provider_picker_current_model(provider)
        current_base, _ = self._split_model_effort_variant(provider, current_eff)
        filt = self._gcfg_model_filter_get(provider, call)
        if expected_model and current_base != expected_model:
            await call.answer("Модель уже изменена - панель обновлена.", show_alert=True)
            text, btns = self._gcfg_models_view(provider, models, page, standalone=standalone, filt=filt)
            return await self._panel_edit(call, text, reply_markup=btns)
        entry = next((e for e in grouped if e["base"] == current_base), None)
        variants = entry["variants"] if entry is not None else {}
        if entry is None and provider in {"agy", "antigravity"}:
            await call.answer("Текущая модель отсутствует в каталоге.", show_alert=True)
            text, btns = self._gcfg_models_view(provider, models, page, standalone=standalone, filt=filt)
            return await self._panel_edit(call, text, reply_markup=btns)
        try:
            saved_model, active_eff = self._apply_provider_model_and_thinking(
                provider,
                current_base,
                variants=variants,
                effort=level,
            )
        except Exception as e:
            return await call.answer(_scrub_secrets(str(e))[:150], show_alert=True)
        notice = f"{self._ui_icon('ok', '✅')} Thinking: <code>{utils.escape_html(active_eff)}</code>"
        if saved_model and saved_model != current_base:
            notice += f" · Модель: <code>{utils.escape_html(self._gcfg_short_label(saved_model, 80))}</code>"
        text, btns = self._gcfg_models_view(provider, models, page, standalone=standalone, notice=notice, filt=filt)
        await self._panel_edit(call, text, reply_markup=btns)
