"""Панели .gcfg: провайдер, общие настройки, картинки и CLI - кнопки и ввод."""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
import sys
from heroku import utils
from heroku.inline.types import InlineCall
from herokutl.tl.types import Message
from gnx import paths as gnx_paths
from gnx.providers import orchestrator as gnx_orchestrator
from gnx.ui import theme_engine as gnx_theme_engine
from ..base import (
    NO_ISOLATION_SYSTEMS,
    DB_AUTO_MODEL_OPTIN_KEY,
    GEMINI_THINKING_CHOICES,
    MODEL_PROFILE_CHOICES,
    PRIVACY_CLI_PROVIDERS,
    _parse_switch,
)


class GcfgPanelsMixin:
    def _gcfg_parse_bool(self, raw: str) -> bool:
        value = _parse_switch(raw)
        if value is None:
            raise ValueError("bool")
        return value

    def _gcfg_provider_fields(self, provider: str) -> dict:
        provider = self._normalize_provider_name(provider)
        fields = {
            "model": {"label": "Модель", "type": "model", "section": "model"},
        }
        if self._provider_key_candidates(provider):
            fields["key"] = {
                "label": "API-ключ(и)",
                "type": "secret",
                "config_key": self._provider_primary_key_name(provider),
                "section": "api",
            }
        if provider not in self.CLI_PROVIDERS and provider != "orchestrator":
            fields["yolo"] = {"label": "YOLO (все API-провайдеры)", "type": "bool", "config_key": "api_yolo", "section": "api"}
            if provider == "custom":
                fields["bridge"] = {"label": "Мост (Telegram-инструменты)", "type": "bool", "config_key": "Custom_bridge", "section": "api"}
            else:
                fields["bridge"] = {"label": "Мост (все API-провайдеры)", "type": "bool", "config_key": "api_bridge", "section": "api"}
            fields["bridge_eval"] = {"label": "eval в мосте (песочница, все)", "type": "bool", "config_key": "bridge_eval", "section": "api"}
            fields["bridge_script"] = {"label": "Скрипты в мосте (все)", "type": "bool", "config_key": "bridge_script", "section": "api"}
        spec = self._provider_spec(provider)
        base_cfg = spec.get("base_url_config")
        if base_cfg:
            fields["base_url"] = {"label": "Base URL", "type": "str", "config_key": base_cfg, "section": "api"}
        path_map = {
            "agy": "agy_path",
            "claude_code": "claude_code_path",
            "opencode": "opencode_path",
            "codex": "codex_path",
            "gh_copilot": "gh_copilot_path",
            "qwen_cli": "qwen_cli_path",
        }
        if provider in path_map:
            fields["path"] = {"label": "Путь к CLI", "type": "str", "config_key": path_map[provider], "section": "cli"}
            fields["workdir"] = {"label": "Рабочая папка CLI", "type": "str", "config_key": f"{provider}_workdir", "section": "cli"}
            fields["yolo"] = {"label": "YOLO (полный доступ)", "type": "bool", "config_key": f"{provider}_yolo", "section": "cli"}
            fields["isolation"] = {"label": "Изоляция файлов (все CLI)", "type": "bool", "config_key": "cli_isolation", "section": "cli"}
            fields["cage"] = {"label": "Клетка CLI (бета)", "type": "bool", "config_key": "cli_cage", "section": "cli"}
            fields["bridge_eval"] = {"label": "eval в мосте (песочница, все)", "type": "bool", "config_key": "bridge_eval", "section": "cli"}
            fields["bridge_script"] = {"label": "Скрипты в мосте (все)", "type": "bool", "config_key": "bridge_script", "section": "cli"}
            fields["agent_log"] = {"label": "Лог агента", "type": "bool", "config_key": "show_agent_log", "section": "cli"}
            fields["cmdlog"] = {"label": "Лог команд", "type": "bool", "config_key": "show_agent_commands", "section": "cli"}
            fields["sliding_window"] = {"label": "Скользящее окно", "type": "bool", "config_key": "sliding_window", "section": "cli"}
            if provider in self.CLI_EFFORT_CHOICES:
                fields["cli_reasoning"] = {"label": "Глубина рассуждений", "type": "choice", "config_key": f"{provider}_reasoning_effort", "choices": list(self.CLI_EFFORT_CHOICES[provider]), "section": "gen"}
            fields["cli_sys_prompt"] = {"label": "Системный промпт", "type": "str", "config_key": f"{provider}_system_prompt", "section": "gen"}
        if provider == "google":
            fields.update({
                "temperature": {"label": "Температура (только этот провайдер)", "type": "ptemp", "section": "gen"},
                "top_p": {"label": "Top P", "type": "float", "config_key": "top_p", "section": "gen"},
                "max_tokens": {"label": "Макс. токенов", "type": "int", "config_key": "max_output_tokens", "section": "gen"},
                "streaming": {"label": "Стриминг", "type": "bool", "config_key": "streaming", "section": "gen"},
                "sys_instruction": {"label": "Системная инструкция", "type": "str", "config_key": "system_instruction", "section": "gen"},
                "search": {"label": "Google Поиск", "type": "bool", "config_key": "google_search", "section": "google"},
                "url": {"label": "URL Context", "type": "bool", "config_key": "google_url_context", "section": "google"},
                "code": {"label": "Выполнение кода", "type": "bool", "config_key": "google_code_execution", "section": "google"},
                "maps": {"label": "Google Карты", "type": "bool", "config_key": "google_maps", "section": "google"},
                "thinking": {"label": "Рассуждения", "type": "choice", "config_key": "thinking_effort", "choices": list(GEMINI_THINKING_CHOICES), "section": "gen"},
                "thoughts": {"label": "Сводки рассуждений", "type": "bool", "config_key": "show_thought_summaries", "section": "google"},
                "sources": {"label": "Источники поиска", "type": "bool", "config_key": "show_grounding_sources", "section": "google"},
            })
        if provider in {"openai", "openrouter"}:
            fields.update({
                "temperature": {"label": "Температура (только этот провайдер)", "type": "ptemp", "section": "gen"},
                "top_p": {"label": "Top P", "type": "float", "config_key": "top_p", "section": "gen"},
                "max_tokens": {"label": "Макс. токенов", "type": "int", "config_key": "max_tokens", "section": "gen"},
                "streaming": {"label": "Стриминг", "type": "bool", "config_key": "streaming", "section": "gen"},
                "sys_instruction": {"label": "Системная инструкция", "type": "str", "config_key": "system_instruction", "section": "gen"},
                "reasoning": {"label": "Глубина рассуждений", "type": "choice", "config_key": "reasoning_effort", "choices": ["none", "minimal", "low", "medium", "high"], "section": "gen"},
            })
        if provider == "anthropic":
            fields.update({
                "temperature": {"label": "Температура (только этот провайдер)", "type": "ptemp", "section": "gen"},
                "top_p": {"label": "Top P", "type": "float", "config_key": "top_p", "section": "gen"},
                "max_tokens": {"label": "Макс. токенов", "type": "int", "config_key": "max_tokens_anthropic", "section": "gen"},
                "streaming": {"label": "Стриминг", "type": "bool", "config_key": "streaming", "section": "gen"},
                "sys_instruction": {"label": "Системная инструкция", "type": "str", "config_key": "system_instruction", "section": "gen"},
                "thinking_budget": {"label": "Бюджет рассуждений (токены)", "type": "int", "config_key": "thinking_budget", "section": "gen"},
            })
        if provider == "deepseek":
            fields.update({
                "temperature": {"label": "Температура (только этот провайдер)", "type": "ptemp", "section": "gen"},
                "top_p": {"label": "Top P", "type": "float", "config_key": "top_p", "section": "gen"},
                "max_tokens": {"label": "Макс. токенов", "type": "int", "config_key": "max_tokens", "section": "gen"},
                "streaming": {"label": "Стриминг", "type": "bool", "config_key": "streaming", "section": "gen"},
                "sys_instruction": {"label": "Системная инструкция", "type": "str", "config_key": "system_instruction", "section": "gen"},
            })
        if provider == "groq":
            fields.update({
                "temperature": {"label": "Температура (только этот провайдер)", "type": "ptemp", "section": "gen"},
                "max_tokens": {"label": "Макс. токенов", "type": "int", "config_key": "max_tokens", "section": "gen"},
                "streaming": {"label": "Стриминг", "type": "bool", "config_key": "streaming", "section": "gen"},
            })
        if provider == "xai":
            fields.update({
                "temperature": {"label": "Температура (только этот провайдер)", "type": "ptemp", "section": "gen"},
                "max_tokens": {"label": "Макс. токенов", "type": "int", "config_key": "max_tokens", "section": "gen"},
                "streaming": {"label": "Стриминг", "type": "bool", "config_key": "streaming", "section": "gen"},
            })
        if provider in {"perplexity", "qwen", "huggingface", "nvidia", "cohere", "custom"}:
            fields.update({
                "temperature": {"label": "Температура (только этот провайдер)", "type": "ptemp", "section": "gen"},
                "max_tokens": {"label": "Макс. токенов", "type": "int", "config_key": "max_tokens", "section": "gen"},
                "streaming": {"label": "Стриминг", "type": "bool", "config_key": "streaming", "section": "gen"},
            })
        return {
            alias: meta for alias, meta in fields.items()
            if not meta.get("config_key") or meta["config_key"] in self.config
        }

    def _gcfg_global_fields(self) -> dict:
        return {
            "provider": {"label": "Текущий провайдер", "type": "provider"},
            "temperature": {"label": "Температура", "type": "float", "config_key": "temperature"},
            "auto": {"label": "Авто-модель", "type": "bool", "config_key": "auto_model"},
            "profile": {"label": "Профиль модели", "type": "choice", "config_key": "model_profile", "choices": list(MODEL_PROFILE_CHOICES)},
            "system": {"label": "Системная инструкция", "type": "str", "config_key": "system_instruction"},
            "window": {"label": "Скользящее окно", "type": "bool", "config_key": "sliding_window"},
            "window_size": {"label": "Размер окна (пар)", "type": "int", "config_key": "sliding_window_size"},
            "autowindow": {"label": "Авто-окно", "type": "bool", "config_key": "auto_sliding_window"},
            "agent_log": {"label": "Лог агента", "type": "bool", "config_key": "show_agent_log"},
            "cmdlog": {"label": "Команды агента", "type": "bool", "config_key": "show_agent_commands"},
            "memory": {"label": "Общая память", "type": "bool", "config_key": "global_memory"},
            "vector": {"label": f"Векторная память ({self._hint('gthemes', html=False)})", "type": "bool", "config_key": "vector_memory"},
            "streaming": {"label": "Стриминг", "type": "bool", "config_key": "streaming"},
            "rich": {"label": "Rich-ответы", "type": "bool", "config_key": "rich_messages"},
            "botpm": {"label": f"Чат в ЛС бота (бета, без {self._hint('g', html=False)})", "type": "bool", "config_key": "bot_pm_chat"},
            "ai_notes": {"label": "Заметки ИИ", "type": "bool", "config_key": "ai_notes"},
            "inject_notes": {"label": "Подмешивать заметки", "type": "bool", "config_key": "inject_notes"},
            "ai_notes_max": {"label": "Лимит заметок ИИ", "type": "int", "config_key": "ai_notes_max"},
            "ui_theme": {"label": "Тема (UI)", "type": "choice", "config_key": "ui_theme", "choices": ["premium", "minimal", "emoji", "ascii", "hybrid"]},
            "premium_emojis": {"label": "Премиум-эмодзи", "type": "bool", "config_key": "premium_emojis"},
            "header_template": {"label": f"Шапка ({self._hint('g', html=False)})", "type": "str", "config_key": "response_header_template"},
            "divider": {"label": f"Разделитель ({self._hint('g', html=False)})", "type": "str", "config_key": "response_divider"},
            "image_model": {"label": "Модель картинок", "type": "str", "config_key": "image_model_name"},
            "proxy": {"label": "Прокси", "type": "str", "config_key": "proxy"},
            "keyproxy": {"label": "Прокси проверки ключей", "type": "str", "config_key": "keycheck_proxy"},
            "timezone": {"label": "Часовой пояс", "type": "str", "config_key": "timezone"},
            "ram": {"label": "Режим памяти", "type": "choice", "config_key": "memory_mode", "choices": ["auto", "light", "normal"]},
        }

    def _gcfg_field_alias(self, field_name: str) -> str:
        aliases = {
            "apikey": "key",
            "api_key": "key",
            "baseurl": "base_url",
            "url_context": "url",
            "context": "url",
            "code_execution": "code",
            "grounding": "search",
            "google_search": "search",
            "thought": "thoughts",
            "source": "sources",
            "provider_name": "provider",
            "model_profile": "profile",
            "image": "image_model",
            "image_model_name": "image_model",
            "key_check_proxy": "keyproxy",
            "work_dir": "workdir",
            "dir": "workdir",
            "cwd": "workdir",
            "sliding_window": "window",
            "sliding_window_size": "window_size",
            "slidingwindow": "window",
            "windowsize": "window_size",
            "window_pairs": "window_size",
            "pairs": "window_size",
            "auto_sliding_window": "autowindow",
            "autowindow": "autowindow",
            "auto_window": "autowindow",
            "log": "agent_log",
            "show_agent_log": "agent_log",
            "agentlog": "agent_log",
            "show_agent_commands": "cmdlog",
            "commands": "cmdlog",
            "global_memory": "memory",
            "globalmemory": "memory",
            "vector_memory": "vector",
            "vectormemory": "vector",
            "vecmem": "vector",
            "stream": "streaming",
            "notes": "ai_notes",
            "ai_notes": "ai_notes",
            "inject_notes": "inject_notes",
            "injectnotes": "inject_notes",
            "notes_inject": "inject_notes",
            "always_notes": "inject_notes",
            "notes_max": "ai_notes_max",
            "emojis": "premium_emojis",
            "tgp": "premium_emojis",
            "tg_emoji": "premium_emojis",
            "prememoji": "premium_emojis",
            "prem_emoji": "premium_emojis",
            "prem_emojis": "premium_emojis",
            "prememojis": "premium_emojis",
            "theme": "ui_theme",
            "thememod": "ui_theme",
            "theme_mod": "ui_theme",
            "modtheme": "ui_theme",
            "mod_theme": "ui_theme",
            "uitheme": "ui_theme",
            "icons": "ui_theme",
            "header": "header_template",
            "header_template": "header_template",
            "response_header": "header_template",
            "response_header_template": "header_template",
            "template": "header_template",
            "g_header": "header_template",
            "divider": "divider",
            "response_divider": "divider",
            "sep": "divider",
            "separator": "divider",
        }
        key = str(field_name or "").strip().lower().replace("-", "_")
        return aliases.get(key, key)

    def _gcfg_current_value(self, scope: str, provider: str, field_alias: str, meta: dict):
        field_type = meta.get("type")
        if field_type == "provider":
            return self._normalize_provider_name()
        if field_type == "ptemp":
            val = self._provider_temperature_overrides().get(self._normalize_provider_name(provider))
            return "" if val is None else val
        if field_type == "model":
            cli_key = self.CLI_MODEL_KEYS.get(provider)
            if cli_key and provider != "agy":
                return str(self.config.get(cli_key) or "").strip() or "default"
            if provider == self._normalize_provider_name():
                return str(self.config.get("model_name") or "").strip() or self._provider_default_model(provider)
            return self._saved_provider_model(provider) or self._provider_default_model(provider)
        return self.config.get(meta.get("config_key"), "")

    def _gcfg_format_value(self, meta: dict, value):
        field_type = meta.get("type")
        if field_type == "secret":
            keys = [k.strip() for k in str(value or "").split(",") if k.strip()]
            if not keys:
                return "<i>не задан</i>"
            tails = ", ".join(f"…{utils.escape_html(k[-4:])}" for k in keys[:3]) + (" …" if len(keys) > 3 else "")
            return f"<code>{len(keys)} шт.</code> ({tails})"
        cfg_key = str(meta.get("config_key") or "")
        if cfg_key in {"proxy", "keycheck_proxy", "ag_unlocker_proxy", "Custom_base_url", "base_urls"} and value:
            shown = re.sub(r"//[^/@\s]*@", "//***@", str(value))
            shown = re.sub(r"(?i)(?<![A-Za-z0-9])(user|username|pass|password|secret|id|key|token|sig|signature)=[^&;\s]*", r"\1=***", shown)
            return f"<code>{utils.escape_html(shown[:120])}</code>"
        if "system_instruction" in cfg_key or "system_prompt" in cfg_key:
            return f"<i>задан ({len(str(value))} симв.)</i>" if value else "<i>не задан</i>"
        if field_type == "bool":
            return "<code>вкл</code>" if value else "<code>выкл</code>"
        if value is None or value == "":
            if field_type == "ptemp":
                return f"<i>общая ({utils.escape_html(str(self.config.get('temperature')))})</i>"
            if field_type == "model":
                return "<i>не задана</i>"
            if cfg_key.endswith("_base_url"):
                return "<i>не задан</i>"
            return "<i>авто</i>"
        text = str(value)
        if len(text) > 80:
            short = " ".join(text[:60].split())
            return f"<code>{utils.escape_html(short)}…</code> <i>({len(text)} симв.)</i>"
        return f"<code>{utils.escape_html(text)}</code>"

    def _gcfg_apply_field(self, scope: str, provider: str, field_alias: str, meta: dict, raw_value: str):
        field_type = meta.get("type")
        raw_value = str(raw_value or "")
        if field_type == "provider":
            return self._switch_provider(raw_value)
        if field_type == "model":
            self._set_provider_model_direct(provider, raw_value)
            return raw_value.strip()
        if field_type == "ptemp":
            rv = raw_value.strip().lower()
            if rv in {"", "-", "auto", "global", "default", "reset"}:
                self._set_provider_temperature(provider, None)
                return ""
            value = float(rv.replace(",", "."))
            if not 0.0 <= value <= 2.0:
                raise ValueError("temperature")
            self._set_provider_temperature(provider, value)
            return value
        if field_type == "bool":
            value = self._gcfg_parse_bool(raw_value)
        elif field_type == "float":
            value = float(raw_value.strip())
        elif field_type == "int":
            value = int(raw_value.strip())
        elif field_type == "choice":
            value = raw_value.strip().lower()
            cfg_key_tmp = meta.get("config_key")
            if cfg_key_tmp == "ui_theme":
                theme_aliases = {
                    "prem": "premium", "tg": "premium", "tgp": "premium", "on": "premium",
                    "std": "emoji", "standard": "emoji", "default": "emoji", "normal": "emoji", "off": "emoji",
                    "min": "minimal", "minimal": "minimal", "compact": "minimal", "clean": "minimal",
                    "plain": "ascii", "text": "ascii",
                    "ascii_hybrid": "hybrid", "ascii_prem": "hybrid", "gibride": "hybrid", "mix": "hybrid",
                    "asciiprem": "hybrid", "ascii+prem": "hybrid", "hybrid_ascii": "hybrid",
                }
                value = theme_aliases.get(value, value)
            choices = meta.get("choices") or []
            if value not in choices:
                raise ValueError("choice")
            if cfg_key_tmp == "model_profile":
                self.config["model_profile"] = value
                self.config["auto_model"] = value != "manual"
                return value
            if cfg_key_tmp == "ui_theme":
                self.config["ui_theme"] = value
                self.config["premium_emojis"] = value in ("premium", "hybrid", "minimal")
                self._cached_is_premium = None
                return value
        else:
            value = raw_value
            if meta.get("config_key") == "response_header_template":
                if raw_value.strip().lower() in {"off", "none", "clear", "reset", "default", "-"}:
                    value = ""
            elif meta.get("config_key") == "response_divider":
                low_div = raw_value.strip().lower()
                if low_div in {"off", "none", "clear", "-"}:
                    value = ""
                elif low_div in {"reset", "default"}:
                    value = " ▬▬▬▬▬▬▬▬▬ ◤◢ ▬▬▬▬▬▬▬▬▬"
        cfg_key = meta.get("config_key")
        if not cfg_key:
            raise ValueError("field")
        self.config[cfg_key] = value
        if cfg_key == "premium_emojis":
            self.config["ui_theme"] = "premium" if value else "emoji"
            self._cached_is_premium = None
        if cfg_key == "api_key":
            self._sync_google_keys_cache()
        return value

    def _gcfg_help_text(self) -> str:
        return "\n\n".join(
            [
                "<b>\u2699\ufe0f gcfg</b> <i>\u0423\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0435 \u043a\u043e\u043d\u0444\u0438\u0433\u043e\u043c Gemini-\u043c\u043e\u0434\u0443\u043b\u044f.</i>",
                self._help_block(
                    "1. \u0411\u044b\u0441\u0442\u0440\u044b\u0439 \u0441\u0442\u0430\u0440\u0442",
                    "<code>.gcfg</code> - \u043e\u0442\u043a\u0440\u044b\u0442\u044c \u0433\u043b\u0430\u0432\u043d\u043e\u0435 \u043c\u0435\u043d\u044e.",
                    "<code>.gcfg help</code> - \u043a\u0440\u0430\u0442\u043a\u0430\u044f \u043a\u0430\u0440\u0442\u0430 \u043f\u043e \u043d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0430\u043c.",
                    "<code>.gcfg global</code> - \u043e\u0431\u0449\u0438\u0435 \u043d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0438.",
                    "<code>.gcfg google</code> - \u043d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0438 \u043a\u043e\u043d\u043a\u0440\u0435\u0442\u043d\u043e\u0433\u043e provайдера.",
                    "<code>.gcfg image</code> - image-layer \u0438 image providers.",
                ),
                self._help_block(
                    "2. \u041a\u0430\u043a \u043c\u0435\u043d\u044f\u0442\u044c \u043f\u043e\u043b\u044f",
                    "<code>.gcfg global temperature 0.8</code>",
                    "<code>.gcfg profile research</code>",
                    "<code>.gcfg think medium</code>",
                    "<code>.gcfg tools search on</code>",
                    "<code>.gcfg model gemini-3.1-pro</code>",
                    "<code>.gcfg google model gemini-3.1-pro</code>",
                    "<code>.gcfg image openai model gpt-image-1</code>",
                    "<i>\u0415\u0441\u043b\u0438 \u0443\u043a\u0430\u0437\u0430\u0442\u044c \u0442\u043e\u043b\u044c\u043a\u043e \u043f\u043e\u043b\u0435 \u0431\u0435\u0437 \u0437\u043d\u0430\u0447\u0435\u043d\u0438\u044f, \u043c\u043e\u0434\u0443\u043b\u044c \u043f\u043e\u043a\u0430\u0436\u0435\u0442 \u0442\u0435\u043a\u0443\u0449\u0435\u0435 \u0438 \u0434\u0430\u0441\u0442 \u043f\u0440\u0438\u043c\u0435\u0440.</i>",
                ),
                self._help_block(
                    "3. \u0412\u0441\u0442\u0440\u043e\u0435\u043d\u043d\u044b\u0435 \u0440\u0430\u0437\u0434\u0435\u043b\u044b",
                    "<code>.gcfg profile</code> / <code>think</code> / <code>tools</code>",
                    "<code>.gcfg model</code> / <code>perf</code>",
                    "<code>.gcfg preview</code> / <code>log</code> / <code>cmdlog</code>",
                    "<code>.config Gemini telegram_bridge</code> - TG-мост: только команды владельца, рискованное - по кнопке",
                ),
                self._help_block(
                    "4. \u041e\u0441\u0442\u043e\u0440\u043e\u0436\u043d\u043e",
                    "<code>key</code> \u0438 <code>base_url</code> \u043c\u0435\u043d\u044f\u0439\u0442\u0435 \u0442\u043e\u043b\u044c\u043a\u043e \u0435\u0441\u043b\u0438 \u0442\u043e\u0447\u043d\u043e \u043f\u043e\u043d\u0438\u043c\u0430\u0435\u0442\u0435, \u0437\u0430\u0447\u0435\u043c.",
                    "<i>\u0421\u0430\u043c\u0438 \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u043d\u044b\u0435 \u043a\u043b\u044e\u0447\u0438 \u0438 access-\u0437\u043d\u0430\u0447\u0435\u043d\u0438\u044f \u044d\u0442\u0430 \u0441\u043f\u0440\u0430\u0432\u043a\u0430 \u043d\u0435 \u0442\u0440\u043e\u0433\u0430\u0435\u0442.</i>",
                ),
            ]
        )

    def _gcfg_home_view(self):
        current_provider = self._normalize_provider_name()
        image_provider = self._current_image_provider()
        txt_label = self._cli_label(current_provider) + " (CLI)" if current_provider in self.CLI_PROVIDERS else self._provider_label(current_provider)
        img_label = self._image_provider_specs().get(image_provider, {}).get("label", image_provider)
        if self._is_ascii_layout():
            body = self._ui_ascii_panel(
                "C O N F I G  •  P A N E L",
                [[
                    f"{self._ui_icon('sliders', '⚙️')} <b>Текст:</b> <code>{utils.escape_html(txt_label)}</code>",
                    f"{self._ui_icon('paint', '🎨')} <b>Картинки:</b> <code>{utils.escape_html(img_label)}</code>",
                ]],
            )
        else:
            lines = [
                f"{self._ui_icon('sliders', '⚙️')} <b>Настройки</b>",
                f"• Текст: <code>{utils.escape_html(txt_label)}</code>",
                f"• Картинки: <code>{utils.escape_html(img_label)}</code>",
                "",
                "<b>Провайдеры</b>",
            ]
            body = "\n".join(lines)
        btns = []
        provider_btns = []
        for provider in list(self.CORE_PROVIDER_ORDER) + list(self.EXTRA_PROVIDER_ORDER):
            if provider == "orchestrator":
                continue
            prefix = "✓ " if provider == current_provider else ""
            provider_btns.append({
                "text": f"{prefix}{self._provider_label(provider)}",
                **self._provider_button_icon(provider),
                "callback": self._gcfg_open_cb,
                "args": (provider,),
            })
        btns.extend(provider_btns[i:i + 2] for i in range(0, len(provider_btns), 2))
        section_btns = [
            {"text": "⚙️ Общие", "callback": self._gcfg_global_home_cb},
            {"text": ("✓ " if current_provider == "orchestrator" else "") + "🎭 Оркестратор", "callback": self._gorch_home_cb},
            {"text": "🎨 Картинки", "callback": self._gcfg_image_home_cb},
            {"text": ("✓ 🖥 CLI" if current_provider in self.CLI_PROVIDERS else "🖥 CLI"), "callback": self._gcfg_cli_home_cb},
            {"text": "🌐 Сеть", "callback": self._gcfg_net_home_cb},
        ]
        close_btn = {"text": "❌ Закрыть", "callback": self._gcfg_close_cb}
        adv_btn = {"text": "🛠 Расширенные настройки", "callback": self._adv_home_cb}
        btns.append(section_btns)
        setup_row = self._setup_entry_row()
        btns.append(setup_row)
        btns.append([adv_btn])
        btns.append([close_btn])
        text = self._apply_ui_theme_text(body, promote_leading=True)
        if self._rich_enabled():
            text = self._rich_panel_text(text, self._gcfg_home_rich_sections(
                current_provider, txt_label, img_label, provider_btns, [*section_btns, adv_btn], close_btn, setup_row))
        return text, self._theme_buttons(btns)

    @staticmethod
    def _gcfg_switch_label(label: str, enabled: bool) -> str:
        if label[:1].isalnum():
            label = ("🔘 " if enabled else "⭕ ") + label
        return f"{label}: {'вкл' if enabled else 'выкл'}"

    @staticmethod
    def _provider_button_icon(provider: str) -> dict:
        if provider == "orchestrator":
            return {}
        key = "google" if provider == "gemini" else provider
        icon = (gnx_theme_engine.BUTTON_EMOJI_ID_MAP["👁"] if key == "nvidia"
                else gnx_theme_engine.PROVIDER_PREMIUM_EMOJI_IDS.get(key))
        return {"emoji_id": icon} if icon else {}

    @staticmethod
    def _rich_on_off(on: bool) -> str:
        return "<b>вкл</b>" if on else "выкл"

    @staticmethod
    def _rich_btn_fn(btn) -> str:
        fn = btn.get("callback") or btn.get("handler")
        return getattr(fn, "__name__", "") or ""

    def _rich_group_buttons(self, btns, classify, order, per_row: int = 2):
        groups = {}
        for row in btns or []:
            for btn in row:
                if isinstance(btn, dict):
                    key = classify(btn) or "other"
                    groups.setdefault(key if key in order else "other", []).append(btn)
        out = {}
        for key, items in groups.items():
            n = 3 if key == "nav" else per_row
            out[key] = [items[i:i + n] for i in range(0, len(items), n)]
        return out

    @staticmethod
    def _rich_strip_lead_icon(html_line: str) -> str:
        line = str(html_line or "").strip()
        line = re.sub(r"^<tg-emoji\b[^>]*>[^<]*</tg-emoji>\s*", "", line)
        return re.sub(r"^[^\w<«\"(]{1,3}\s+", "", line)

    def _gcfg_home_rich_sections(self, current_provider, txt_label, img_label, provider_btns, section_btns, close_btn,
                                  setup_row):
        esc = utils.escape_html
        is_cli = current_provider in self.CLI_PROVIDERS
        txt_name = self._cli_label(current_provider) if is_cli else self._provider_label(current_provider)
        txt_icon = self._ui_icon("cli", "🖥") if is_cli else self._ui_icon("spark", "✨")
        return [
            f"<h3>{self._ui_icon('gear', '⚙️')} Настройки</h3>",
            f"<p>{txt_icon} Текст - <b>{esc(txt_name)}</b>{' · CLI' if is_cli else ''}<br>"
            f"{self._ui_icon('paint', '🎨')} Картинки - <b>{esc(img_label)}</b></p>",
            f"<h4>{self._ui_icon('globe', '🌐')} Провайдеры</h4>",
            [provider_btns[i:i + 3] for i in range(0, len(provider_btns), 3)],
            f"<h4>{self._ui_icon('toolbox', '🧰')} Разделы</h4>",
            [section_btns[:3], section_btns[3:]],
            [setup_row, [close_btn]],
        ]

    def _gcfg_image_home_view(self):
        current = self._current_image_provider()
        lines = [
            f"{self._ui_icon('paint', '🎨')} <b>Генерация картинок</b>",
            f"Провайдер: <code>{utils.escape_html(self._image_provider_specs().get(current, {}).get('label', current))}</code>",
            "",
            "Выберите провайдера или: <code>.gcfg image provider значение</code>.",
        ]
        btns = []
        row = []
        for provider, spec in self._image_provider_specs().items():
            prefix = "✓ " if provider == current else ""
            row.append({
                "text": f"{prefix}{spec['label']}",
                **self._provider_button_icon(provider),
                "callback": self._gcfg_image_open_cb,
                "args": (provider,),
            })
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        btns.append([{"text": "⬅️ Назад", "callback": self._gcfg_home_cb}])
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    def _gcfg_eval_when_asked(self) -> str:
        if self._eval_sandbox_ready():
            return "читает сразу, а первое изменение в Telegram - по твоей кнопке"
        return "в ядре нет Landlock, поэтому код сначала показывается тебе, и работает только по твоей кнопке"

    def _gcfg_eval_note(self, provider: str, works: str, off: str) -> str:
        needed = self._bridge_eval_blockers(provider)
        if not needed:
            return works
        missing = utils.escape_html(", ".join(needed))
        if not self.config.get("bridge_eval", False):
            return f"{off} Чтобы заработал, нужно {missing}."
        return f"<b>eval в мосте</b> включён, но не работает: нужно {missing}."

    def _gcfg_script_note(self, provider: str) -> str:
        needed = self._bridge_script_blockers(provider)
        if not needed:
            return ("<b>Скрипты в мосте:</b> вкл - модель может собрать короткий скрипт из обычных действий моста "
                    "(цикл, фильтр, подсчёт); каждое действие внутри - с теми же проверками и кнопками.")
        missing = utils.escape_html(", ".join(needed))
        if not self.config.get("bridge_script", True):
            return f"<b>Скрипты в мосте:</b> <b>выключены</b>. Чтобы заработали, нужно {missing}."
        return f"<b>Скрипты в мосте</b> включены, но не работают: нужно {missing}."

    def _gcfg_provider_view(self, provider: str):
        provider = self._normalize_provider_name(provider)
        current = self._normalize_provider_name()
        fields = self._gcfg_provider_fields(provider)
        section_order = ["model", "api", "gen", "google", "cli"]
        section_labels = {
            "model": "Модель",
            "api": "API",
            "gen": "Генерация",
            "google": "Функции Google",
            "cli": "CLI",
        }
        sections = {}
        for alias, meta in fields.items():
            sec = meta.get("section", "gen")
            sections.setdefault(sec, []).append((alias, meta))
        p_icon = (
            self._ui_icon("orch", "🎭")
            if provider == "orchestrator"
            else (
                gnx_theme_engine.resolve_provider_icon(
                    provider,
                    self._provider_response_style(provider)["icon"],
                    self._ui_theme_mode(),
                    is_premium=self._user_is_premium(),
                )
                if gnx_theme_engine
                else self._ui_icon("spark", "✨")
            )
        )
        lines = [
            f"{p_icon} <b>{utils.escape_html(self._provider_label(provider))}</b>",
            f"Активен: <code>{'да' if current == provider else 'нет'}</code>",
        ]
        if provider == "orchestrator":
            cfg = self._get_orchestrator_config()
            enabled_slots = sum(1 for w in cfg.get("workers", []) if w.get("enabled", True))
            total_slots = len(cfg.get("workers", []))
            master = cfg.get("master", {})
            lines.extend([
                f"Режим: <code>{utils.escape_html(cfg.get('mode', 'council'))}</code>",
                f"Главная модель: <code>{utils.escape_html(str(master.get('provider', 'agy')))}/{utils.escape_html(str(master.get('model', 'auto')))}</code>",
                f"Слоты: <code>{enabled_slots}/{total_slots} вкл.</code>",
                "",
                f"<i>Используйте {self._hint('gorch')} для настройки слотов, ролей и пресетов.</i>",
            ])
            top_row = []
            if current != "orchestrator":
                top_row.append({"text": "Выбрать", "callback": self._gauth_cb, "args": ("orchestrator", True)})
            else:
                top_row.append({"text": "✓ Активен", "callback": self._gcfg_open_cb, "args": ("orchestrator",)})
            top_row.append({"text": "⬅️ Назад", "callback": self._gcfg_home_cb})
            return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons([
                top_row,
                [{"text": f"🎭 Открыть конструктор ({self._hint('gorch', html=False)})", "callback": self._gorch_home_cb}],
                [{"text": "❌ Закрыть", "callback": self._gcfg_close_cb}],
            ])
        toggles = []
        editors = []
        if provider in self.CLI_AUTH_KEYS:
            lines.append(self._cli_auth_summary(provider))
        if provider == "custom":
            custom_problem = self._custom_provider_problem(
                self._gcfg_current_value("provider", provider, "model", fields.get("model", {}))
            )
            lines.append(
                custom_problem
                or "🧩 Любой OpenAI-совместимый сервер (Ollama, LM Studio, vLLM, прокси). Ключ нужен, только если его требует сервер."
            )
        if provider not in self.CLI_PROVIDERS and provider != "orchestrator":
            lines.append(
                "🛡 <b>Доступ к серверу:</b> нет - модель работает у провайдера, без shell и файлов. Отправка файлов "
                "с сервера - только по твоей кнопке, секреты (сессия, ключи) не уходят никогда. "
                + self._gcfg_eval_note(
                    provider,
                    "<b>eval в мосте включён</b>: код выполняется в отдельном процессе - без сессии, "
                    "ключей и файлов сервера, без сети и shell; " + self._gcfg_eval_when_asked() + ". Telegram - через бота: "
                    "вход, безопасность аккаунта, платежи, коды входа (777000) и отложенные команды закрыты.",
                    "eval (код на сервере) <b>выключен</b>.")
            )
            lines.append("📜 " + self._gcfg_script_note(provider))
        extra_lines = lines[2:]
        for sec in section_order:
            items = sections.get(sec, [])
            if not items:
                continue
            lines.append(f"<i>{section_labels.get(sec, sec)}</i>")
            for alias, meta in items:
                value = self._gcfg_current_value("provider", provider, alias, meta)
                if meta.get("type") == "bool":
                    toggles.append((alias, meta["label"], bool(value)))
                else:
                    lines.append(f"• {utils.escape_html(meta['label'])}: {self._gcfg_format_value(meta, value)}")
                    if meta.get("type") in {"str", "float", "int", "ptemp", "choice", "model"}:
                        editors.append((alias, meta))
        lines.extend([
            "",
            "<b>Команды</b>",
            f"<code>.gauth {provider}</code>",
            f"<code>.gcfg {provider} model ...</code>",
        ])
        top_row = []
        if current != provider:
            top_row.append({"text": "Выбрать", "callback": self._gauth_cb, "args": (provider, True)})
        else:
            top_row.append({"text": "✓ Активен", "callback": self._gcfg_open_cb, "args": (provider,)})
        top_row.append({"text": "⬅️ Назад", "callback": self._gcfg_home_cb})
        btns = [top_row]
        if provider in self.CLI_AUTH_KEYS:
            btns.extend(self._cli_auth_buttons("prov", [provider]))
        quick = []
        if "key" in fields:
            quick.append({
                "text": "➕ Ключ",
                "input": f"API-ключ {self._provider_label(provider)} (проверю у провайдера)",
                "handler": self._gcfg_key_input,
                "kwargs": {"provider": provider},
            })
            if self._get_provider_keys(provider):
                quick.append({"text": "🗑 Ключи", "callback": self._gcfg_keys_clear_ask_cb, "args": (provider,)})
        if "model" in fields:
            quick.append({"text": "📋 Модели", "callback": self._gcfg_models_cb, "args": (provider, 0)})
        if quick:
            btns.append(quick)
        row = []
        prov_label = self._provider_label(provider)
        for alias, meta in editors:
            hint = meta.get("choices")
            row.append({
                "text": f"✏️ {meta['label'].split(' (')[0]}",
                "input": (
                    f"{meta['label']} для {prov_label}"
                    + (f" ({'/'.join(hint)})" if hint else "")
                    + (" - 0..2, «-» = общая" if meta.get("type") == "ptemp" else "")
                ),
                "handler": self._gcfg_input_handler,
                "kwargs": {"provider": provider, "field_alias": alias},
            })
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        row = []
        for alias, label, enabled in toggles:
            row.append({
                "text": self._gcfg_switch_label(label, enabled),
                "callback": self._gcfg_toggle_cb,
                "args": (provider, alias),
            })
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        btns.append([{"text": "❌ Закрыть", "callback": self._gcfg_close_cb}])
        text = self._apply_ui_theme_text("\n".join(lines), promote_leading=True)
        if self._rich_enabled():
            text = self._rich_panel_text(text, self._gcfg_provider_rich_sections(
                provider, current == provider, p_icon, fields, sections, section_order, section_labels, extra_lines, btns))
        return text, self._theme_buttons(btns)

    _RICH_PROVIDER_SECTION_ICONS = {"model": ("spark", "✨"), "api": ("keys", "🔑"), "gen": ("bolt", "⚡"),
                                    "google": ("globe", "🌐"), "cli": ("cli", "🖥")}

    def _gcfg_provider_rich_sections(self, provider, is_active, p_icon, fields, sections, section_order,
                                     section_labels, extra_lines, btns):
        esc = utils.escape_html

        def classify(btn):
            fn = self._rich_btn_fn(btn)
            if fn in {"_gauth_cb", "_gcfg_open_cb", "_gcfg_home_cb", "_gcfg_close_cb"}:
                return "nav"
            if fn in {"_cli_auth_set_cb", "_gcfg_key_input", "_gcfg_keys_clear_ask_cb"}:
                return "api"
            if fn == "_gcfg_models_cb":
                return "model"
            alias = (btn.get("kwargs") or {}).get("field_alias")
            if alias is None and fn == "_gcfg_toggle_cb":
                alias = (btn.get("args") or (None, None))[1]
            return fields.get(alias, {}).get("section", "gen") if alias else "other"

        groups = self._rich_group_buttons(btns, classify, set(section_order) | {"nav"})
        status = f"{self._ui_icon('ok', '✅')} активен" if is_active else "не выбран"
        head = [status] + [self._rich_strip_lead_icon(x) for x in extra_lines if str(x).strip()]
        out = [f"<h3>{p_icon} {esc(self._provider_label(provider))}</h3>", f"<p>{'<br>'.join(head)}</p>"]
        for sec in section_order:
            items = sections.get(sec, [])
            rows = groups.get(sec)
            if not items and not rows:
                continue
            icon_key, icon_fb = self._RICH_PROVIDER_SECTION_ICONS.get(sec, ("gear", "⚙️"))
            out.append(f"<h4>{self._ui_icon(icon_key, icon_fb)} {esc(section_labels.get(sec, sec))}</h4>")
            vals = [
                f"{esc(meta['label'])} - {self._gcfg_format_value(meta, self._gcfg_current_value('provider', provider, alias, meta))}"
                for alias, meta in items if meta.get("type") != "bool"
            ]
            if vals:
                out.append(f"<p>{'<br>'.join(vals)}</p>")
            if rows:
                out.append(rows)
        if groups.get("other"):
            out.append(groups["other"])
        out.append(
            "<details><summary>Команды</summary>\n\n"
            f"<p><code>.gauth {esc(provider)}</code><br><code>.gcfg {esc(provider)} model ...</code></p>\n\n</details>"
        )
        out.append(groups.get("nav") or [])
        return out

    def _gcfg_image_provider_view(self, provider: str):
        provider = self._normalize_image_provider_name(provider)
        current = self._current_image_provider()
        spec = self._image_provider_specs().get(provider, {})
        fields = self._gcfg_image_fields(provider)
        lines = [
            f"{self._ui_icon('paint', '🎨')} <b>Image / {utils.escape_html(spec.get('label', provider))}</b>",
            f"Активен: <code>{'да' if current == provider else 'нет'}</code>",
            "",
            "<b>Параметры</b>",
        ]
        editors = []
        for alias, meta in fields.items():
            value = self._gcfg_image_current_value(provider, alias, meta)
            lines.append(f"• {utils.escape_html(meta['label'])}: {self._gcfg_format_value(meta, value)}")
            editors.append((alias, meta["label"]))
        lines.extend([
            "",
            "<b>Команды</b>",
            f"<code>.gauth image {provider}</code>",
            f"<code>.gcfg image {provider} model ...</code>",
        ])
        top_row = []
        if current != provider:
            top_row.append({"text": "Выбрать", "callback": self._gauth_image_cb, "args": (provider, True)})
        else:
            top_row.append({"text": "✓ Активен", "callback": self._gcfg_image_open_cb, "args": (provider,)})
        top_row.append({"text": "⬅️ Назад", "callback": self._gcfg_image_home_cb})
        btns = [top_row]
        row = []
        for alias, label in editors:
            row.append({
                "text": f"✏️ {label}",
                "input": f"{label} для {spec.get('label', provider)}",
                "handler": self._gcfg_image_input_handler,
                "kwargs": {"provider": provider, "field_alias": alias},
            })
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    async def _gcfg_home_cb(self, call: InlineCall):
        text, btns = self._gcfg_home_view()
        await self._panel_edit(call, text, btns)

    async def _gcfg_close_cb(self, call: InlineCall):
        await call.delete()

    async def _gcfg_image_home_cb(self, call: InlineCall):
        text, btns = self._gcfg_image_home_view()
        await self._panel_edit(call, text, btns)

    async def _gcfg_open_cb(self, call: InlineCall, provider: str):
        provider = self._normalize_provider_name(provider)
        if not provider:
            return await self._ui_edit(call, "Unknown provider.", reply_markup=None)
        text, btns = self._gcfg_provider_view(provider)
        await self._panel_edit(call, text, btns)

    async def _gcfg_image_open_cb(self, call: InlineCall, provider: str):
        provider = self._normalize_image_provider_name(provider)
        if not provider:
            return await self._ui_edit(call, "Unknown image provider.", reply_markup=None)
        text, btns = self._gcfg_image_provider_view(provider)
        await self._panel_edit(call, text, btns)

    def _gcfg_global_home_view(self):
        cur_p = self._normalize_provider_name()
        win_on = bool(self.config.get("sliding_window", False))
        win_size = int(self.config.get("sliding_window_size") or 5)
        auto_win_on = bool(self.config.get("auto_sliding_window", True))
        log_on = bool(self.config.get("show_agent_log", True))
        cmd_on = bool(self.config.get("show_agent_commands", False))
        mem_on = bool(self.config.get("global_memory", False))
        stream_on = bool(self.config.get("streaming", True))
        rich_on = bool(self.config.get("rich_messages", False))
        bot_pm_on = bool(self.config.get("bot_pm_chat", False))
        notes_on = bool(self.config.get("ai_notes", True))
        inject_notes_on = bool(self.config.get("inject_notes", True))
        notes_max = int(self.config.get("ai_notes_max", 5) or 5)
        vec_on = bool(self.config.get("vector_memory", True))
        theme_mode = self._ui_theme_mode()
        theme_labels = {"premium": "Premium", "minimal": "Minimal", "emoji": "Emoji", "ascii": "ASCII", "hybrid": "ASCII+Prem"}
        theme_lbl = theme_labels.get(theme_mode, theme_mode)
        header_tpl = str(self.config.get("response_header_template") or "").strip()
        tpl_display = f"<code>{utils.escape_html(header_tpl[:40])}</code>" if header_tpl else "<i>по умолчанию</i>"
        div_raw = self.config.get("response_divider", " ▬▬▬▬▬▬▬▬▬ ◤◢ ▬▬▬▬▬▬▬▬▬")
        div_str = "" if div_raw is None else str(div_raw)
        if not div_str.strip():
            div_display = "<code>выкл</code>"
        elif div_str.strip() == "▬▬▬▬▬▬▬▬▬ ◤◢ ▬▬▬▬▬▬▬▬▬":
            div_display = "<i>по умолчанию</i>"
        else:
            div_display = f"<code>{utils.escape_html(div_str.strip()[:36])}</code>"

        ram_lbl = self._gcfg_ram_label()
        tr_modes = self._transcribe_modes()
        tr_whisper = "whisper" in tr_modes
        tr_api = "gemini_api" in tr_modes
        tr_whisper_lbl = ("вкл, но не в «Лёгком»" if self._memory_light() else "вкл") if tr_whisper else "выкл"
        tr_line = (
            f"Расшифровка речи: whisper <code>{tr_whisper_lbl}</code> · "
            f"Gemini API <code>{'вкл' if tr_api else 'выкл'}</code> (gemini-3.5-flash-lite, ключ: aistudio.google.com/apikey)"
        )
        sec_main = [
            f"{self._ui_icon('gear', '⚙️')} <b>Общие настройки</b>" if not self._is_ascii_layout() else f"{self._ui_icon('gear', '⚙')} <b>Провайдер:</b> <code>{utils.escape_html(self._provider_label(cur_p))}</code>",
        ]
        if not self._is_ascii_layout():
            sec_main.append(f"Провайдер: <code>{utils.escape_html(self._provider_label(cur_p))}</code>")
        sec_main.extend([
            f"• Скользящее окно: <code>{'вкл' if win_on else 'выкл'}</code> (размер: <code>{win_size}</code> пар, авто: <code>{'вкл' if auto_win_on else 'выкл'}</code>)",
            f"• Заметки ИИ: <code>{'вкл' if notes_on else 'выкл'}</code> (макс: <code>{notes_max}</code>) · Подмешивать: <code>{'вкл' if inject_notes_on else 'выкл'}</code>",
            f"• Векторная память: <code>{'вкл' if vec_on else 'выкл'}</code> (движок и модель - <code>.gthemes cfg</code>)",
        ])
        sec_ui = [
            f"• Тема (UI): <code>{theme_mode}</code> · Шапка ({self._hint('g')}): {tpl_display}",
            f"• Разделитель ({self._hint('g')}): {div_display}",
            f"• Лог агента: <code>{'вкл' if log_on else 'выкл'}</code> · Лог команд: <code>{'вкл' if cmd_on else 'выкл'}</code>",
            f"• Общая память: <code>{'вкл' if mem_on else 'выкл'}</code> · Стриминг: <code>{'вкл' if stream_on else 'выкл'}</code>",
            f"• Rich-ответы: <code>{'вкл' if rich_on else 'выкл'}</code> (таблицы, формулы, свёрнутый Agent Log)",
            f"• Чат в ЛС бота (бета, без {self._hint('g')}): <code>{'вкл' if bot_pm_on else 'выкл'}</code> (только владелец)",
            f"• Режим памяти: <code>{utils.escape_html(ram_lbl)}</code>",
            f"• {tr_line}",
        ]
        if self._is_ascii_layout():
            body_text = (
                self._ui_ascii_panel("G L O B A L  •  C O N F I G", [sec_main, sec_ui])
                + f"\n\n<i>Окно {self._hint('g')}:</i> <code>.gcfg global header ...</code> · <code>.gcfg global divider ...</code>"
            )
        else:
            lines = sec_main + [
                f"• Тема (UI): <code>{theme_mode}</code> · Шапка ({self._hint('g')}): {tpl_display}",
                f"• Разделитель ({self._hint('g')}): {div_display}",
                f"• Лог агента: <code>{'вкл' if log_on else 'выкл'}</code>",
                f"• Лог команд: <code>{'вкл' if cmd_on else 'выкл'}</code>",
                f"• Общая память: <code>{'вкл' if mem_on else 'выкл'}</code>",
                f"• Стриминг: <code>{'вкл' if stream_on else 'выкл'}</code>",
                f"• Rich-ответы: <code>{'вкл' if rich_on else 'выкл'}</code> (таблицы, формулы, свёрнутый Agent Log)",
                f"• Чат в ЛС бота (бета, без {self._hint('g')}): <code>{'вкл' if bot_pm_on else 'выкл'}</code> (только владелец)",
                f"{self._ui_icon('pc', '💻')} Режим памяти: <code>{utils.escape_html(ram_lbl)}</code>",
                f"• {tr_line}",
                "",
                f"<i>Окно {self._hint('g')}:</i> <code>.gcfg global header ...</code> · <code>.gcfg global divider ...</code>",
                "Кнопки ниже переключают параметры:",
            ]
            body_text = "\n".join(lines)
        btns = [
            [
                {"text": f"🔒 Окно: {'вкл' if win_on else 'выкл'}", "callback": self._gcfg_global_toggle_cb, "args": ("sliding_window",)},
                {"text": f"🔢 Размер: {win_size} пар", "callback": self._gcfg_global_cycle_size_cb},
                {"text": f"🔄 Авто: {'вкл' if auto_win_on else 'выкл'}", "callback": self._gcfg_global_toggle_cb, "args": ("auto_sliding_window",)},
            ],
            [
                {"text": f"📝 Заметки: {'вкл' if notes_on else 'выкл'}", "callback": self._gcfg_global_toggle_cb, "args": ("ai_notes",)},
                {"text": f"📌 Подмешивать: {'вкл' if inject_notes_on else 'выкл'}", "callback": self._gcfg_global_toggle_cb, "args": ("inject_notes",)},
                {"text": f"🧠 Вект. память: {'вкл' if vec_on else 'выкл'}", "callback": self._gcfg_global_toggle_cb, "args": ("vector_memory",)},
            ],
            [
                {"text": f"📋 Лог агента: {'вкл' if log_on else 'выкл'}", "callback": self._gcfg_global_toggle_cb, "args": ("show_agent_log",)},
                {"text": f"⌨️ Лог команд: {'вкл' if cmd_on else 'выкл'}", "callback": self._gcfg_global_toggle_cb, "args": ("show_agent_commands",)},
                {"text": f"📰 Rich: {'вкл' if rich_on else 'выкл'}", "callback": self._gcfg_global_toggle_cb, "args": ("rich_messages",)},
                {"text": f"🤖 ЛС бота (бета): {'вкл' if bot_pm_on else 'выкл'}", "callback": self._gcfg_global_toggle_cb, "args": ("bot_pm_chat",)},
            ],
            [
                {"text": f"🌍 Общая память: {'вкл' if mem_on else 'выкл'}", "callback": self._gcfg_global_toggle_cb, "args": ("global_memory",)},
                {"text": f"🌊 Стриминг: {'вкл' if stream_on else 'выкл'}", "callback": self._gcfg_global_toggle_cb, "args": ("streaming",)},
                {"text": f"🎨 Тема: {theme_lbl}", "callback": self._gcfg_global_cycle_theme_cb},
            ],
            [
                {"text": f"💻 Память: {ram_lbl}", "callback": self._gcfg_global_cycle_ram_cb},
            ],
            [
                {"text": f"🎙 Whisper: {'вкл' if tr_whisper else 'выкл'}", "callback": self._gcfg_global_toggle_transcribe_cb, "args": ("whisper",)},
                {"text": f"🎧 Речь через Gemini API: {'вкл' if tr_api else 'выкл'}", "callback": self._gcfg_global_toggle_transcribe_cb, "args": ("gemini_api",)},
            ],
            [
                {"text": "⬅️ Назад", "callback": self._gcfg_home_cb},
                {"text": "❌ Закрыть", "callback": self._gcfg_close_cb},
            ],
        ]
        text = self._apply_ui_theme_text(body_text, promote_leading=True)
        if self._rich_enabled():
            b = {(x.get("args") or (None,))[0] or x.get("callback").__name__: x for row in btns for x in row}
            onoff = self._rich_on_off
            text = self._rich_panel_text(text, [
                f"<h3>{self._ui_icon('gear', '⚙️')} Общие настройки</h3>",
                f"<p>Провайдер - <b>{utils.escape_html(self._provider_label(cur_p))}</b></p>",
                f"<h4>{self._ui_icon('brain', '🧠')} Память</h4>",
                f"<p>Скользящее окно - {onoff(win_on)} · {win_size} пар · авто {'вкл' if auto_win_on else 'выкл'}<br>"
                f"Заметки ИИ - {onoff(notes_on)} · до {notes_max} · подмешивать {'вкл' if inject_notes_on else 'выкл'}<br>"
                f"Векторная память - {onoff(vec_on)}<br>"
                f"Общая память - {onoff(mem_on)}<br>"
                f"{self._ui_icon('pc', '💻')} RAM сервера - <b>{utils.escape_html(ram_lbl)}</b></p>",
                [
                    [b["sliding_window"], b["_gcfg_global_cycle_size_cb"], b["auto_sliding_window"]],
                    [b["ai_notes"], b["inject_notes"], b["vector_memory"]],
                    [b["global_memory"], b["_gcfg_global_cycle_ram_cb"]],
                ],
                f"<h4>{self._ui_icon('mic', '🎙')} Расшифровка речи</h4>",
                f"<p>Только для моделей, которые не слышат звук: Claude Code, Codex, OpenAI-совместимые, agy на модели Claude. "
                f"Gemini API и agy на Gemini слушают файл сами. Сначала whisper (если установлен), потом Gemini API.<br>"
                f"Whisper (локально) - <b>{tr_whisper_lbl}</b><br>"
                f"Gemini API (gemini-3.5-flash-lite, звук уходит в Google) - {onoff(tr_api)}<br>"
                f"Ключ бесплатно: aistudio.google.com/apikey</p>",
                [[b["whisper"], b["gemini_api"]]],
                f"<h4>{self._ui_icon('paint', '🎨')} Вид</h4>",
                f"<p>Тема - <b>{utils.escape_html(theme_lbl)}</b><br>"
                f"Rich-ответы - {onoff(rich_on)}<br>"
                f"Чат в ЛС бота (бета, без {self._hint('g')}) - {onoff(bot_pm_on)}<br>"
                f"Шапка {self._hint('g')} - {tpl_display} · разделитель - {div_display}</p>",
                [[b["_gcfg_global_cycle_theme_cb"], b["rich_messages"], b["bot_pm_chat"]]],
                f"<h4>{self._ui_icon('stats', '📊')} Логи и вывод</h4>",
                f"<p>Agent Log - {onoff(log_on)}<br>Лог команд - {onoff(cmd_on)}<br>Стриминг - {onoff(stream_on)}</p>",
                [[b["show_agent_log"], b["show_agent_commands"], b["streaming"]]],
                f"<details><summary>Как поменять шапку и разделитель {self._hint('g')}</summary>\n\n"
                "<p><code>.gcfg global header ...</code><br><code>.gcfg global divider ...</code></p>\n\n</details>",
                [[b["_gcfg_home_cb"], b["_gcfg_close_cb"]]],
            ])
        return text, self._theme_buttons(btns)

    async def _gcfg_global_home_cb(self, call: InlineCall):
        text, btns = self._gcfg_global_home_view()
        await self._panel_edit(call, text, btns)

    async def _gcfg_global_toggle_cb(self, call: InlineCall, cfg_key: str):
        current = bool(self.config.get(cfg_key, False))
        new_val = not current
        self.config[cfg_key] = new_val
        if cfg_key == "sliding_window" and new_val:
            self._forget_agy_sessions()
        if cfg_key == "bot_pm_chat" and hasattr(self, "_sync_bot_pm_commands"):
            with contextlib.suppress(Exception):
                await self._sync_bot_pm_commands()
        if cfg_key == "premium_emojis":
            if new_val:
                self.config["ui_theme"] = "hybrid" if self._is_ascii_layout() else "premium"
            else:
                self.config["ui_theme"] = "ascii" if self._is_ascii_layout() else "emoji"
            self._cached_is_premium = None
        text, btns = self._gcfg_global_home_view()
        await self._panel_edit(call, text, btns)

    def _gcfg_ram_label(self) -> str:
        mode = str(self.config.get("memory_mode", "auto") or "auto").lower()
        names = {"light": "лёгкий", "normal": "обычный"}
        if mode in names:
            return names[mode]
        limit = self._memory_limit_mb()
        size = f" (~{limit} МБ)" if limit else ""
        return f"авто → {'лёгкий' if self._memory_light() else 'обычный'}{size}"

    async def _gcfg_global_toggle_transcribe_cb(self, call: InlineCall, item: str):
        if item not in {"whisper", "gemini_api"}:
            return
        modes = self._transcribe_modes()
        modes.symmetric_difference_update({item})
        self.config["transcribe"] = sorted(m for m in modes if m in {"whisper", "gemini_api"})
        text, btns = self._gcfg_global_home_view()
        await self._panel_edit(call, text, btns)

    async def _gcfg_global_cycle_ram_cb(self, call: InlineCall):
        order = ["auto", "light", "normal"]
        curr = str(self.config.get("memory_mode", "auto") or "auto").lower()
        self.config["memory_mode"] = order[(order.index(curr) + 1) % len(order)] if curr in order else "auto"
        text, btns = self._gcfg_global_home_view()
        await self._panel_edit(call, text, btns)

    async def _gcfg_global_cycle_theme_cb(self, call: InlineCall):
        order = ["premium", "minimal", "emoji", "ascii", "hybrid"]
        curr = self._ui_theme_mode()
        try:
            next_theme = order[(order.index(curr) + 1) % len(order)]
        except ValueError:
            next_theme = "premium"
        self.config["ui_theme"] = next_theme
        self.config["premium_emojis"] = next_theme in ("premium", "hybrid", "minimal")
        self._cached_is_premium = None
        text, btns = self._gcfg_global_home_view()
        await self._panel_edit(call, text, btns)

    async def _gcfg_global_cycle_size_cb(self, call: InlineCall):
        sizes = [3, 5, 10, 15, 20, 25, 30, 40, 50]
        try:
            curr = int(self.config.get("sliding_window_size") or 5)
        except (ValueError, TypeError):
            curr = 5
        try:
            idx = sizes.index(curr)
            next_size = sizes[(idx + 1) % len(sizes)]
        except ValueError:
            next_size = 5
        self.config["sliding_window_size"] = next_size
        text, btns = self._gcfg_global_home_view()
        await self._panel_edit(call, text, btns)

    def _gcfg_cli_fields(self, cli_provider: str) -> dict:
        fields = {}
        path_map = {
            "agy": "agy_path",
            "claude_code": "claude_code_path",
            "opencode": "opencode_path",
            "codex": "codex_path",
            "gh_copilot": "gh_copilot_path",
            "qwen_cli": "qwen_cli_path",
        }
        model_map = {
            "agy": "agy_model",
            "claude_code": "claude_code_model",
            "opencode": "opencode_model",
            "codex": "codex_model",
            "gh_copilot": "gh_copilot_model",
            "qwen_cli": "qwen_cli_model",
        }
        yolo_map = {
            "agy": "agy_yolo",
            "claude_code": "claude_code_yolo",
            "opencode": "opencode_yolo",
            "codex": "codex_yolo",
            "gh_copilot": "gh_copilot_yolo",
            "qwen_cli": "qwen_cli_yolo",
        }
        sys_prompt_map = {
            "agy": "agy_system_prompt",
            "claude_code": "claude_code_system_prompt",
            "opencode": "opencode_system_prompt",
            "codex": "codex_system_prompt",
            "gh_copilot": "gh_copilot_system_prompt",
            "qwen_cli": "qwen_cli_system_prompt",
        }
        fields["path"] = {"label": "Путь к CLI", "type": "str", "config_key": path_map.get(cli_provider, ""), "section": "binary"}
        fields["model"] = {"label": "Модель", "type": "str", "config_key": model_map.get(cli_provider, ""), "section": "binary"}
        fields["workdir"] = {"label": "Рабочая папка", "type": "str", "config_key": f"{cli_provider}_workdir", "section": "binary"}
        fields["yolo"] = {"label": "🖥 Полный доступ", "type": "bool", "config_key": yolo_map.get(cli_provider, ""), "section": "binary"}
        fields["isolation"] = {"label": "🔒 Изоляция (все CLI)", "type": "bool", "config_key": "cli_isolation", "section": "binary"}
        fields["cage"] = {"label": "Клетка CLI (бета)", "type": "bool", "config_key": "cli_cage", "section": "binary"}
        fields["sys_prompt"] = {"label": "Системный промпт", "type": "str", "config_key": sys_prompt_map.get(cli_provider, ""), "section": "gen"}
        fields["agent_log"] = {"label": "Лог агента", "type": "bool", "config_key": "show_agent_log", "section": "gen"}
        fields["cmdlog"] = {"label": "Лог команд", "type": "bool", "config_key": "show_agent_commands", "section": "gen"}
        fields["sliding_window"] = {"label": "Скользящее окно", "type": "bool", "config_key": "sliding_window", "section": "gen"}
        if cli_provider not in PRIVACY_CLI_PROVIDERS:
            fields["bridge_eval"] = {"label": "eval в мосте (песочница, все)", "type": "bool", "config_key": "bridge_eval", "section": "gen"}
        fields["bridge_script"] = {"label": "Скрипты в мосте (все)", "type": "bool", "config_key": "bridge_script", "section": "gen"}
        if cli_provider in self.CLI_EFFORT_CHOICES:
            fields["reasoning"] = {"label": "🧠 Рассуждения", "type": "choice", "config_key": f"{cli_provider}_reasoning_effort", "choices": list(self.CLI_EFFORT_CHOICES[cli_provider]), "section": "gen"}
        if cli_provider == "agy":
            fields["cleanup"] = {"label": "🧹 Чистка (7 дн)", "type": "bool", "config_key": "agy_cleanup", "section": "gen"}
        if cli_provider == "claude_code":
            fields["web_search"] = {"label": "Веб-поиск", "type": "bool", "config_key": "claude_code_web_search", "section": "gen"}
            fields["mcp"] = {"label": "Telegram MCP", "type": "bool", "config_key": "claude_code_mcp", "section": "gen"}
        return fields

    def _gcfg_isolation_note(self) -> tuple:
        try:
            from gnx import landlock as ll
        except Exception:
            ll = None
        if not self.config.get("cli_isolation", True):
            status = "Изоляция файлов: <b>выкл</b> - агенты могут открыть сессию и ключи бота."
        elif sys.platform in NO_ISOLATION_SYSTEMS:
            status = ("Изоляция файлов: <b>невозможна на этой системе</b> - CLI-агенты не запустятся, пока она не "
                      "выключена.")
        elif not ll or ll.supported_abi() < 1:
            status = "Изоляция файлов: <b>недоступна</b> - в ядре нет Landlock (нужно Linux 5.13+)."
        else:
            status = ("Изоляция файлов: <b>вкл</b> - Claude, Codex, OpenCode… физически не открывают сессию, ключи "
                      "и базу бота (запрет ядра Linux).")
            if self.config.get("cli_cage", False):
                try:
                    from gnx import cli_sandbox as sb
                    built = sb.known()
                except Exception:
                    built = False
                if built is False:
                    status += (" Клетка CLI включена, но на этом сервере её не собрать (нужны root и пространства имён "
                               "Linux): CLI работают с изоляцией файлов, как раньше.")
                elif built is None:
                    status += (" Клетка CLI включена: сможет ли сервер её собрать, выяснится при первом запуске агента.")
                else:
                    status += (" Клетка CLI: <b>вкл</b> - они работают в той же песочнице, что agy: без домашней папки, "
                               "/run и записи в систему.")
            else:
                status += " Клетка CLI: <b>выкл</b> - строже защита включается кнопкой «Клетка CLI (бета)» ниже."
        agy = re.sub(r"<[^>]+>", "", self._gcfg_agy_sandbox_note()).replace("🔒 ", "").replace("⚠️ ", "")
        return status, agy

    def _gcfg_agy_sandbox_note(self) -> str:
        if not self.config.get("cli_isolation", True):
            return ("⚠️ <b>Песочница agy:</b> выкл - agy работает как root и может <i>прочитать</i> сессию и ключи бота "
                    "(отправить файл с сервера - только после твоей кнопки, секреты - никогда).")
        if sys.platform in NO_ISOLATION_SYSTEMS:
            return ("⚠️ <b>Песочница agy:</b> на этой системе невозможна - agy не запустится, пока изоляция не "
                    "выключена.")
        try:
            from gnx import cli_sandbox as sb
        except Exception:
            sb = None
        state = sb.known() if sb else False
        if state is False:
            return ("⚠️ <b>Песочница agy:</b> недоступна на этом сервере (нужны root и пространства имён Linux) - "
                    "agy работает как root без изоляции.")
        tail = "" if state else " <i>(проверится при первом запуске)</i>"
        try:
            from gnx import landlock as ll
            net_limited = ll.supported_abi() >= 4
        except Exception:
            net_limited = False
        net = ("локальные сервисы закрыты, наружу - только 443/80." if net_limited else
               "⚠️ сеть <b>не ограничена</b> - ядро старше Linux 6.7 (нет Landlock ABI 4): agy может достучаться до "
               "локальных сервисов сервера.")
        return ("🔒 <b>Песочница agy:</b> вкл - не видит /root (кроме своих файлов), сессию, ключи и логины других CLI; "
                "система только для чтения, " + net + tail)

    def _gcfg_cli_home_view(self):
        current = self._normalize_provider_name()
        active_cli = current if current in self.CLI_PROVIDERS else ""
        if self._is_ascii_layout():
            body = self._ui_ascii_panel(
                "C L I  •  A G E N T S",
                [[
                    f"{self._ui_icon('cli', '🖥')} <b>Активен:</b> <code>{utils.escape_html(self._cli_label(active_cli)) if active_cli else 'нет (используется API-провайдер)'}</code>",
                    "<i>✓ - активен · ● - путь задан · ○ - не задан</i>",
                    *self._gcfg_isolation_note(),
                ]],
            )
        else:
            lines = [
                f"{self._ui_icon('cli', '🖥')} <b>CLI-агенты</b>",
                "Официальные CLI-агенты провайдеров.",
                f"Активен: <code>{utils.escape_html(self._cli_label(active_cli)) if active_cli else 'нет (используется API-провайдер)'}</code>",
                "<i>✓ - активен · ● - путь задан · ○ - не задан</i>",
                "",
                *(f"{self._ui_icon('lock', '🔒')} {line}" for line in self._gcfg_isolation_note()),
            ]
            body = "\n".join(lines)
        btns = []
        row = []
        for cli_p in self.CLI_PROVIDERS:
            path_key = {
                "agy": "agy_path",
                "claude_code": "claude_code_path",
                "opencode": "opencode_path", "codex": "codex_path",
                "gh_copilot": "gh_copilot_path", "qwen_cli": "qwen_cli_path",
            }.get(cli_p, "")
            path_val = str(self.config.get(path_key, "") or "").strip()
            status = "✓" if cli_p == active_cli else ("●" if path_val else "○")
            row.append({
                "text": f"{status} {self._cli_label(cli_p)}",
                **self._provider_button_icon(cli_p),
                "callback": self._gcfg_cli_open_cb,
                "args": (cli_p,),
            })
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        nav = [{"text": "⬅️ Назад", "callback": self._gcfg_home_cb}, {"text": "❌ Закрыть", "callback": self._gcfg_close_cb}]
        agents = [b for r in btns for b in r]
        btns.append(nav)
        text = self._apply_ui_theme_text(body, promote_leading=True)
        if self._rich_enabled():
            active_name = utils.escape_html(self._cli_label(active_cli)) if active_cli else "нет - используется API-провайдер"
            text = self._rich_panel_text(text, [
                f"<h3>{self._ui_icon('cli', '🖥')} CLI-агенты</h3>",
                f"<p>Активен - <b>{active_name}</b><br><i>✓ активен · ● путь задан · ○ не задан</i></p>",
                f"<h4>{self._ui_icon('lock', '🔒')} Изоляция файлов</h4>",
                "<p>" + "<br>".join(self._gcfg_isolation_note()) + "</p>",
                f"<h4>{self._ui_icon('bot', '🤖')} Агенты</h4>",
                [agents[i:i + 2] for i in range(0, len(agents), 2)],
                [nav],
            ])
        return text, self._theme_buttons(btns)

    def _npm_missing_hint(self, platform: str, *, html: bool = True) -> str:
        where = self._CLI_PLATFORM_NAMES[platform]
        tip = "Установи Node.js с npm"
        if platform == "userland":
            tip = "Установи Node.js и npm через apt"
        elif platform == "wsl":
            tip += " внутри WSL2"
        return f"{where} - npm не найден. {tip} и снова открой {self._hint('gcfg', html=html)} → CLI."

    def _gcfg_cli_provider_view(self, cli_provider: str):
        fields = self._gcfg_cli_fields(cli_provider)
        section_order = ["binary", "gen"]
        sections = {}
        for alias, meta in fields.items():
            sec = meta.get("section", "binary")
            sections.setdefault(sec, []).append((alias, meta))
        lines = [
            f"{self._ui_icon('ufo' if cli_provider == 'agy' else 'cli', '🖥')} <b>{utils.escape_html(self._cli_label(cli_provider))}</b>",
        ]
        path_key = {
            "agy": "agy_path",
            "claude_code": "claude_code_path",
            "opencode": "opencode_path", "codex": "codex_path",
            "gh_copilot": "gh_copilot_path", "qwen_cli": "qwen_cli_path",
        }.get(cli_provider, "")
        path_val = str(self.config.get(path_key, "") or "").strip()
        is_active = self._normalize_provider_name() == cli_provider
        lines.append(f"Активен: <code>{'да' if is_active else 'нет'}</code>")
        parts = {}
        n0 = len(lines)
        resolved_bin = ""
        with contextlib.suppress(Exception):
            resolved_bin = self._get_cli_binary(cli_provider)
        if path_val and resolved_bin and os.path.abspath(path_val) == resolved_bin:
            lines.append(f"Бинарник: <code>{utils.escape_html(resolved_bin)}</code> ✓")
        else:
            lines.append(f"Путь в конфиге: {'<code>' + utils.escape_html(path_val) + '</code>' if path_val else '<i>не задан</i>'}")
            lines.append(
                f"Найден: <code>{utils.escape_html(resolved_bin)}</code>"
                if resolved_bin
                else "Найден: <i>не найден - укажите путь или установите CLI</i>"
            )
        npm_pkg = self.CLI_BOOTSTRAP_SPECS.get(cli_provider, {}).get("npm_package", "")
        needs_npm = not resolved_bin and bool(npm_pkg)
        can_install = needs_npm and bool(gnx_paths.find_npm())
        if needs_npm and not can_install:
            lines.append(self._npm_missing_hint(gnx_paths.detect_environment()))
        parts["run"] = lines[n0:]
        model_key = self.CLI_MODEL_KEYS.get(cli_provider, "")
        model_val = str(self.config.get(model_key, "") or "").strip() if model_key else ""
        if cli_provider == "claude_code":
            model_val = self._sanitize_claude_code_model(model_val)
        lines.append(f"Модель: {'<code>' + utils.escape_html(model_val) + '</code>' if model_val else '<i>по умолчанию</i>'}")
        parts["model"] = [lines[-1]]
        if cli_provider in self.CLI_AUTH_KEYS:
            lines.append(self._cli_auth_summary(cli_provider))
            parts["auth"] = [lines[-1]]
        n1 = len(lines)
        if cli_provider in PRIVACY_CLI_PROVIDERS:
            lines.append(f"<b>{utils.escape_html(self._provider_privacy_note(cli_provider))}</b>")
            lines.append(
                "🛡 Модуль сам не передаёт ему сессию Telegram, ключи других провайдеров и окружение, "
                "вырезает секреты из запроса, eval в мосте закрыт. "
                "<i>С «Полным доступом» у него есть shell - не включайте без нужды.</i>"
            )
        workdir_val = str(self.config.get(f"{cli_provider}_workdir", "") or "").strip()
        yolo_on = bool(self.config.get(f"{cli_provider}_yolo", cli_provider == "agy"))
        default_wd = "cli_workdir" if yolo_on else "своя пустая папка ~/.gemini/gnx-workspace/" + cli_provider
        if cli_provider == "opencode":
            default_wd = "~/.gemini/gnx-workspace/" + self._opencode_workspace_name()
        parts["privacy"] = lines[n1:]
        lines.append(f"Рабочая папка: {'<code>' + utils.escape_html(workdir_val) + '</code>' if workdir_val else '<i>' + utils.escape_html(default_wd) + '</i>'}")
        parts["run"] = parts["run"] + [lines[-1]]
        n2 = len(lines)
        yolo_key = fields.get("yolo", {}).get("config_key", "")
        agy_sandboxed = cli_provider in {"agy", "antigravity"} and self.config.get("cli_isolation", True)
        if agy_sandboxed and yolo_key and bool(self.config.get(yolo_key, False)):
            lines.append("🖥 <b>Доступ:</b> shell в песочнице - своя папка и папка чата, система только для чтения. "
                         "<i>Администрировать сервер (nginx, docker, systemd…) - выключите «🔒 Изоляция».</i>")
        elif yolo_key and bool(self.config.get(yolo_key, False)):
            lines.append("🖥 <b>Доступ:</b> полный - shell, запись, любые папки (root). Модель может администрировать сервер.")
        else:
            lines.append(
                "🔒 <b>Доступ:</b> ограничен рабочей папкой"
                + (" (песочница)" if cli_provider == "codex" else ", только чтение")
                + ". <i>Для задач на сервере (nginx, docker, systemd…) включите «🖥 Полный доступ».</i>"
            )
        iso_status, _ = self._gcfg_isolation_note()
        if cli_provider in {"agy", "antigravity"}:
            lines.append(self._gcfg_agy_sandbox_note())
            lines.append(self._agy_cleanup_note())
        else:
            lines.append(f"🔒 {iso_status}")
        if "bridge_eval" in fields:
            lines.append("🐍 " + self._gcfg_eval_note(
                cli_provider,
                "<b>eval в мосте:</b> вкл - код в отдельной песочнице без сессии, ключей и сети; "
                + self._gcfg_eval_when_asked() + ".",
                "<b>eval в мосте:</b> <b>выключен</b> (переключатель ниже общий для всех провайдеров)."))
        if "bridge_script" in fields:
            lines.append("📜 " + self._gcfg_script_note(cli_provider))
        reasoning_meta = fields.get("reasoning")
        if reasoning_meta:
            eff_val = str(self.config.get(reasoning_meta["config_key"], "default") or "default")
            lines.append(f"🧠 Рассуждения: <code>{utils.escape_html(eff_val)}</code>")
            parts["model"] = parts["model"] + [lines[-1]]
            parts["access"] = lines[n2:-1]
        else:
            parts["access"] = lines[n2:]
        toggles = []
        for sec in section_order:
            items = sections.get(sec, [])
            if not items:
                continue
            for alias, meta in items:
                value = self.config.get(meta.get("config_key", ""), "")
                if meta.get("type") == "bool":
                    toggles.append((alias, meta["label"], bool(value)))
        if is_active:
            top_row = [{"text": "✓ Активен", "callback": self._gcfg_cli_open_cb, "args": (cli_provider,)}]
        else:
            top_row = [{"text": "Выбрать", "callback": self._gcfg_cli_use_cb, "args": (cli_provider,)}]
        top_row.append({"text": "⬅️ Назад", "callback": self._gcfg_cli_home_cb})
        btns = [top_row]
        if cli_provider in self.CLI_AUTH_KEYS:
            btns.extend(self._cli_auth_buttons("cli", [cli_provider]))
        if resolved_bin and os.path.abspath(path_val or "") != resolved_bin:
            btns.append([{"text": "🔍 Взять найденный", "callback": self._gcfg_cli_detect_cb, "args": (cli_provider,)}])
        if can_install:
            btns.append([{"text": f"📦 Установить ({npm_pkg.split('@latest')[0]})", "callback": self._gcfg_cli_install_cb, "args": (cli_provider,)}])
        for alias, meta in fields.items():
            if meta.get("type") == "choice" and meta.get("config_key"):
                cur_val = str(self.config.get(meta["config_key"], "default") or "default")
                btns.append([{
                    "text": f"{meta['label']}: {cur_val} ⟳",
                    "callback": self._gcfg_cli_cycle_cb,
                    "args": (cli_provider, alias),
                }])
        label_name = self._cli_label(cli_provider)
        edit_row = []
        for alias, meta in fields.items():
            if meta.get("type") != "str" or not meta.get("config_key"):
                continue
            edit_row.append({
                "text": f"✏️ {meta['label']}",
                "input": f"{meta['label']} для {label_name} (\"-\" - сбросить)",
                "handler": self._gcfg_cli_input_handler,
                "kwargs": {"provider": cli_provider, "field_alias": alias},
            })
            if len(edit_row) == 2:
                btns.append(edit_row)
                edit_row = []
        if edit_row:
            btns.append(edit_row)
        row = []
        for alias, label, enabled in toggles:
            row.append({
                "text": self._gcfg_switch_label(label, enabled),
                "callback": self._gcfg_cli_toggle_cb,
                "args": (cli_provider, alias),
            })
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        btns.append([{"text": "❌ Закрыть", "callback": self._gcfg_close_cb}])
        text = self._apply_ui_theme_text("\n".join(lines), promote_leading=True)
        if self._rich_enabled():
            text = self._rich_panel_text(text, self._gcfg_cli_rich_sections(cli_provider, is_active, lines[0], parts, btns))
        return text, self._theme_buttons(btns)

    def _gcfg_cli_rich_sections(self, cli_provider, is_active, title_line, parts, btns):
        def classify(btn):
            fn = self._rich_btn_fn(btn)
            if fn in {"_gcfg_cli_open_cb", "_gcfg_cli_use_cb", "_gcfg_cli_home_cb", "_gcfg_close_cb"}:
                return "nav"
            if fn == "_cli_auth_set_cb":
                return "auth"
            if fn in {"_gcfg_cli_detect_cb", "_gcfg_cli_install_cb"}:
                return "run"
            if fn == "_gcfg_cli_cycle_cb":
                return "model"
            if fn == "_gcfg_cli_input_handler":
                alias = (btn.get("kwargs") or {}).get("field_alias")
                return "model" if alias in {"model", "sys_prompt"} else "run"
            if fn == "_gcfg_cli_toggle_cb":
                return "access" if (btn.get("args") or (None, None))[1] == "yolo" else "opts"
            return "other"

        groups = self._rich_group_buttons(btns, classify, {"nav", "auth", "run", "model", "access", "opts"})

        def para(key):
            items = [self._rich_strip_lead_icon(x) for x in parts.get(key) or [] if str(x).strip()]
            items = [re.sub(r"^((?:<b>)?[^<:]{1,40}?(?:</b>)?):\s*", r"\1 - ", x, count=1) for x in items]
            return f"<p>{'<br>'.join(items)}</p>" if items else ""

        status = f"{self._ui_icon('ok', '✅')} активен" if is_active else "не выбран"
        out = [f"<h3>{re.sub(r'</?b>', '', title_line)}</h3>", f"<p>{status}</p>"]
        for key, icon, fb, title in (
            ("run", "cli", "🖥", "Запуск"),
            ("auth", "keys", "🔑", "Вход"),
            ("model", "brain", "🧠", "Модель"),
            ("access", "shield", "🛡️", "Доступ"),
            ("opts", "gear", "⚙️", "Параметры"),
        ):
            text_block = para(key) if key != "access" else (
                f"<p>{'<br>'.join(self._rich_strip_lead_icon(x) for x in (parts.get('access') or []) + (parts.get('privacy') or []) if str(x).strip())}</p>"
                if (parts.get("access") or parts.get("privacy")) else ""
            )
            rows = groups.get(key)
            if not text_block and not rows:
                continue
            out.append(f"<h4>{self._ui_icon(icon, fb)} {title}</h4>")
            if text_block:
                out.append(text_block)
            if rows:
                out.append(rows)
        if groups.get("other"):
            out.append(groups["other"])
        out.append(groups.get("nav") or [])
        return out

    async def _gcfg_cli_home_cb(self, call: InlineCall):
        text, btns = self._gcfg_cli_home_view()
        await self._panel_edit(call, text, btns)

    async def _gcfg_cli_open_cb(self, call: InlineCall, provider: str):
        if provider not in self.CLI_PROVIDERS:
            return await self._ui_edit(call, "Unknown CLI provider.", reply_markup=None)
        text, btns = self._gcfg_cli_provider_view(provider)
        await self._panel_edit(call, text, btns)

    async def _gcfg_cli_cycle_cb(self, call: InlineCall, provider: str, field_alias: str):
        if provider not in self.CLI_PROVIDERS:
            return await call.answer("Unknown CLI provider")
        meta = self._gcfg_cli_fields(provider).get(field_alias)
        if not meta or meta.get("type") != "choice":
            return await call.answer("Unavailable")
        choices = list(meta.get("choices") or [])
        cur = str(self.config.get(meta["config_key"], "default") or "default")
        nxt = choices[(choices.index(cur) + 1) % len(choices)] if cur in choices else choices[0]
        try:
            self.config[meta["config_key"]] = nxt
        except Exception as e:
            return await call.answer(str(e)[:150], show_alert=True)
        text, btns = self._gcfg_cli_provider_view(provider)
        await self._panel_edit(call, text, btns)
        with contextlib.suppress(Exception):
            await call.answer(f"{meta['label']}: {nxt}")

    async def _gcfg_cli_install_cb(self, call: InlineCall, provider: str):
        spec = self.CLI_BOOTSTRAP_SPECS.get(provider, {})
        pkg = spec.get("npm_package")
        if provider not in self.CLI_PROVIDERS or not pkg:
            return await call.answer("Для этого CLI нет установки через npm.", show_alert=True)
        platform = gnx_paths.detect_environment()
        npm = gnx_paths.find_npm()
        if not npm:
            return await call.answer(self._npm_missing_hint(platform, html=False), show_alert=True)
        with contextlib.suppress(Exception):
            await call.answer(f"Устанавливаю {pkg}…")
        text, btns = self._gcfg_cli_provider_view(provider)
        with contextlib.suppress(Exception):
            await self._ui_edit(call, text + f"\n\n📦 <i>Устанавливаю {utils.escape_html(pkg)}…</i>", reply_markup=btns)
        try:
            found = await self._install_cli_npm(provider, npm, platform)
        except (OSError, asyncio.TimeoutError, NotImplementedError):
            found = ""
        if found:
            self.config[spec["path_cfg"]] = found
            notice = "✅ CLI установлен."
            if self._normalize_provider_name() != provider:
                notice += " Нажми «Выбрать»."
        else:
            notice = (
                f"⚠️ {self._CLI_PLATFORM_NAMES[platform]} - не удалось установить или найти CLI. "
                f"Проверь интернет и свободное место, затем запусти <code>{self._hint('gdoctor')}</code>."
            )
        text, btns = self._gcfg_cli_provider_view(provider)
        await self._ui_edit(call, text + f"\n\n{notice}", reply_markup=btns)

    async def _gcfg_cli_detect_cb(self, call: InlineCall, provider: str):
        if provider not in self.CLI_PROVIDERS:
            return await call.answer("Unknown CLI provider")
        found = ""
        with contextlib.suppress(Exception):
            found = self._get_cli_binary(provider)
        path_key = self.CLI_BOOTSTRAP_SPECS.get(provider, {}).get("path_cfg", "")
        if not found or not path_key:
            return await call.answer("Бинарник не найден", show_alert=True)
        self.config[path_key] = found
        text, btns = self._gcfg_cli_provider_view(provider)
        await self._panel_edit(call, text, btns)
        with contextlib.suppress(Exception):
            await call.answer(f"Бинарник: {found}")

    async def _gcfg_cli_input_handler(
        self,
        call: InlineCall,
        query: str = None,
        *args,
        provider: str = None,
        field_alias: str = None,
        **kwargs,
    ):
        provider = str(provider or kwargs.get("provider") or "")
        field_alias = str(field_alias or kwargs.get("field_alias") or "")
        if provider not in self.CLI_PROVIDERS:
            return await call.answer("Unknown CLI provider.", show_alert=True)
        meta = self._gcfg_cli_fields(provider).get(field_alias)
        if not meta or meta.get("type") != "str" or not meta.get("config_key"):
            return await call.answer("Input unavailable.", show_alert=True)
        raw_value = query or kwargs.get("query") or kwargs.get("text") or kwargs.get("value")
        if not isinstance(raw_value, str):
            for arg in args:
                if isinstance(arg, str) and arg not in {provider, field_alias}:
                    raw_value = arg
                    break
        value = str(raw_value or "").strip()
        if field_alias == "model":
            value = self._clean_model_name(value)
        if value in {"-", "—", "none", "reset", "default"}:
            value = ""
        async def _reject(msg: str):
            text, btns = self._gcfg_cli_provider_view(provider)
            await self._ui_edit(call, text + f"\n\n⚠️ {utils.escape_html(msg)}", reply_markup=btns)

        if field_alias == "path" and value:
            value = os.path.expanduser(value)
            if not os.path.isfile(value):
                found = shutil.which(value, path=gnx_paths.build_cli_path_env())
                if not found:
                    return await _reject(f"Файл не найден: {value[:120]}")
                value = found
        if field_alias == "workdir" and value:
            value = os.path.realpath(os.path.expanduser(value))
            if not os.path.isdir(value):
                return await _reject(f"Папка не найдена: {value[:120]}")
            base = os.path.realpath(os.path.expanduser(str(self.config.get("cli_workdir") or "")))
            yolo_key = self._gcfg_cli_fields(provider).get("yolo", {}).get("config_key", "")
            if (
                self.config.get("cli_workdir_strict", True)
                and base
                and not (yolo_key and self.config.get(yolo_key))
                and os.path.commonpath([base, value]) != base
            ):
                return await _reject(
                    f"Папка вне {base}. Включите «🖥 Полный доступ» или выключите cli_workdir_strict."
                )
        self.config[meta["config_key"]] = value
        if field_alias == "model" and provider != "agy" and self._normalize_provider_name() == provider:
            self.config["model_name"] = value or self._provider_default_model(provider)
            self.config["model_profile"] = "manual"
            self.config["auto_model"] = False
            if value:
                self._remember_provider_model(provider, value, manual=True)
        text, btns = self._gcfg_cli_provider_view(provider)
        await self._panel_edit(call, text, btns)

    async def _gcfg_cli_use_cb(self, call: InlineCall, provider: str):
        if provider not in self.CLI_PROVIDERS:
            return await call.answer("Unknown CLI provider")
        try:
            self._switch_provider(provider)
        except Exception as e:
            return await call.answer(f"Не удалось переключить: {str(e)[:150]}", show_alert=True)
        text, btns = self._gcfg_cli_provider_view(provider)
        await self._panel_edit(call, text, btns)
        note = self._provider_privacy_note(provider)
        with contextlib.suppress(Exception):
            if note:
                await call.answer(f"✅ Активен: {self._cli_label(provider)}\n\n{note}", show_alert=True)
            else:
                await call.answer(f"✅ Активен: {self._cli_label(provider)}")

    async def _gcfg_cli_toggle_cb(self, call: InlineCall, provider: str, field_alias: str):
        if provider not in self.CLI_PROVIDERS:
            return await call.answer("Unknown CLI provider")
        fields = self._gcfg_cli_fields(provider)
        meta = fields.get(field_alias)
        if not meta or meta.get("type") != "bool":
            return await call.answer("Toggle unavailable")
        cfg_key = meta.get("config_key")
        if not cfg_key:
            return await call.answer("No config key")
        current = bool(self.config.get(cfg_key, False))
        self.config[cfg_key] = not current
        if cfg_key == "agy_cleanup" and not current:
            with contextlib.suppress(Exception):
                await call.answer("🧹 Чищу старые диалоги agy…")
            with contextlib.suppress(Exception):
                await self._agy_cleanup_once()
        text, btns = self._gcfg_cli_provider_view(provider)
        await self._panel_edit(call, text, btns)

    async def _gcfg_toggle_cb(self, call: InlineCall, provider: str, field_alias: str):
        provider = self._normalize_provider_name(provider)
        fields = self._gcfg_provider_fields(provider)
        meta = fields.get(field_alias)
        if not meta or meta.get("type") != "bool":
            return await call.answer("Toggle unavailable")
        current = bool(self._gcfg_current_value("provider", provider, field_alias, meta))
        self._gcfg_apply_field("provider", provider, field_alias, meta, "off" if current else "on")
        text, btns = self._gcfg_provider_view(provider)
        await self._panel_edit(call, text, btns)

    async def _gcfg_input_handler(
        self,
        call: InlineCall,
        query: str = None,
        *args,
        provider: str = None,
        field_alias: str = None,
        **kwargs,
    ):
        provider = self._normalize_provider_name(provider or kwargs.get("provider"))
        field_alias = self._gcfg_field_alias(field_alias or kwargs.get("field_alias"))
        if not provider:
            return await call.answer("Unknown provider.", show_alert=True)
        fields = self._gcfg_provider_fields(provider)
        meta = fields.get(field_alias)
        if not meta or meta.get("type") == "bool":
            return await call.answer("Input unavailable.", show_alert=True)
        raw_value = query or kwargs.get("query") or kwargs.get("text") or kwargs.get("value")
        if not isinstance(raw_value, str):
            for arg in args:
                if isinstance(arg, str) and arg not in {provider, field_alias}:
                    raw_value = arg
                    break
        raw_value = str(raw_value or "").strip()
        notice = ""
        try:
            self._gcfg_apply_field("provider", provider, field_alias, meta, raw_value)
        except ValueError:
            notice = f"\n\n⚠️ Неверное значение: <code>{utils.escape_html(raw_value[:80])}</code>"
        except Exception as e:
            notice = f"\n\n⚠️ {utils.escape_html(str(e)[:200])}"
        text, btns = self._gcfg_provider_view(provider)
        await self._ui_edit(call, text + notice, reply_markup=btns)

    async def _gcfg_image_input_handler(
        self,
        call: InlineCall,
        query: str = None,
        *args,
        provider: str = None,
        field_alias: str = None,
        **kwargs,
    ):
        provider = self._normalize_image_provider_name(provider or kwargs.get("provider"))
        field_alias = self._gcfg_image_field_alias(field_alias or kwargs.get("field_alias"))
        if not provider:
            return await call.answer("Unknown image provider.", show_alert=True)
        fields = self._gcfg_image_fields(provider)
        meta = fields.get(field_alias)
        if not meta:
            return await call.answer("Input unavailable.", show_alert=True)
        raw_value = query or kwargs.get("query") or kwargs.get("text") or kwargs.get("value")
        if not isinstance(raw_value, str):
            for arg in args:
                if isinstance(arg, str) and arg not in {provider, field_alias}:
                    raw_value = arg
                    break
        raw_value = str(raw_value or "").strip()
        try:
            self._gcfg_apply_image_field(provider, field_alias, meta, raw_value)
        except ValueError:
            return await call.answer("Invalid value.", show_alert=True)
        except Exception as e:
            return await call.answer(str(e), show_alert=True)
        text, btns = self._gcfg_image_provider_view(provider)
        await self._panel_edit(call, text, btns)

    def _gcfg_image_field_alias(self, field_name: str) -> str:
        aliases = {
            "img_model": "model",
            "image_model": "model",
            "image_provider": "provider",
            "route": "provider",
            "router": "provider",
            "router_provider": "provider",
            "step": "steps",
        }
        key = str(field_name or "").strip().lower().replace("-", "_")
        return aliases.get(key, key)

    def _gcfg_image_fields(self, provider: str) -> dict:
        provider = self._normalize_image_provider_name(provider)
        if not provider:
            return {}
        return dict(self._image_provider_specs().get(provider, {}).get("fields", {}))

    def _gcfg_image_current_value(self, provider: str, field_alias: str, meta: dict):
        if field_alias == "provider":
            return self.config.get(meta.get("config_key"), "auto")
        return self.config.get(meta.get("config_key"), "")

    def _gcfg_apply_image_field(self, provider: str, field_alias: str, meta: dict, raw_value: str):
        field_type = meta.get("type")
        raw_value = str(raw_value or "").strip()
        if field_type == "choice":
            value = raw_value.lower()
            choices = meta.get("choices") or []
            if value not in choices:
                raise ValueError("choice")
        elif field_type == "int":
            value = int(raw_value)
        else:
            value = raw_value
        cfg_key = meta.get("config_key")
        if not cfg_key:
            raise ValueError("field")
        self.config[cfg_key] = value
        return value

    async def _gcfg_cmd_model(self, message: Message, raw_args: str = None):
        args_raw = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip()
        args = args_raw.lower()
        provider = self._normalize_provider_name()
        if args == '--s' or args.startswith('--s '):
            status_msg = await self._ui_answer(message, self.strings["processing"])
            try:
                await self._show_provider_model_catalog(status_msg, provider)
            except Exception as e:
                await self._ui_answer(status_msg, self.strings["model_catalog_error"].format(utils.escape_html(str(e))))
            return
        args_raw = self._clean_model_name(args_raw)
        if not args_raw:
            effective = self._resolve_effective_model(provider, self.config.get("model_name"), [], "")
            await self._ui_answer(
                message,
                f"🔮 <b>Провайдер:</b> <code>{self._provider_label(provider)}</code>\n"
                f"🧠 <b>Модель в конфиге:</b> <code>{utils.escape_html(str(self.config.get('model_name') or ''))}</code>\n"
                f"🎯 <b>Эффективная модель:</b> <code>{utils.escape_html(effective)}</code>\n"
                f"🧭 <b>Профиль:</b> <code>{utils.escape_html(str(self.config.get('model_profile') or 'manual'))}</code>"
            )
            return
        if provider == "orchestrator":
            low_mode = args_raw.strip().lower()
            modes = tuple(gnx_orchestrator.ORCHESTRATOR_MODES) if gnx_orchestrator else ("council", "pipeline", "delegate")
            if low_mode not in modes:
                return await self._ui_answer(
                    message,
                    f"⚠️ Для оркестратора выберите режим: <code>{utils.escape_html(', '.join(modes))}</code>.\n"
                    "Модели слотов настраиваются в <code>.gorch</code>.",
                )
            cfg = self._get_orchestrator_config()
            cfg["mode"] = low_mode
            cfg["active_preset"] = ""
            self._save_orchestrator_config(cfg)
            return await self._ui_answer(message, f"✅ Режим оркестратора: <code>{utils.escape_html(low_mode)}</code>")
        self.config["model_name"] = args_raw
        self.config["model_profile"] = "manual"
        self.config["auto_model"] = False
        self.db.set(self.strings["name"], DB_AUTO_MODEL_OPTIN_KEY, False)
        self._remember_provider_model(provider, args_raw)
        cli_model_key = self.CLI_MODEL_KEYS.get(provider)
        if cli_model_key:
            self.config[cli_model_key] = "" if args_raw.lower() in {"default", "auto"} else args_raw
        warning = ""
        if not self._model_matches_provider(args_raw, provider) and args_raw.lower() not in {"default", "auto"}:
            warning = (
                f"\n\n⚠️ <b>Возможно несовместимость!</b>\n"
                f"Модель <code>{utils.escape_html(args_raw)}</code> может не поддерживаться провайдером <b>{self._provider_label(provider)}</b>.\n"
                "Если не работает, смените провайдера командой:\n"
                "<code>.gauth</code>"
            )
        await self._ui_answer(message, f"✅ Модель установлена: <code>{utils.escape_html(args_raw)}</code>\n🧭 Авто-подбор переключен в <code>manual</code>. Вернуть: <code>.gcfg profile auto</code>{warning}")

    _GCFG_MODELS_PAGE = 10

    async def _gcfg_key_input(self, call: InlineCall, query: str = None, *args, provider: str = None, **kwargs):
        provider = self._normalize_provider_name(provider or kwargs.get("provider") or "")
        key = str(query or kwargs.get("query") or kwargs.get("text") or "").strip()

        async def _show(notice: str):
            text, btns = self._gcfg_provider_view(provider)
            await self._ui_edit(call, text + f"\n\n{notice}", reply_markup=btns)

        if not provider or not key or any(ch.isspace() for ch in key):
            return await _show("⚠️ Пустой или неверный ключ - вставьте его целиком, без пробелов.")
        if key in self._get_provider_keys(provider):
            return await _show(f"ℹ️ Ключ …{utils.escape_html(key[-4:])} уже добавлен.")
        ok = await self._check_provider_key(provider, key)
        if ok is False:
            return await _show(f"⛔ {utils.escape_html(self._provider_label(provider))} не принял ключ …{utils.escape_html(key[-4:])} - он не сохранён.")
        cfg_name = self._provider_primary_key_name(provider)
        current = [k.strip() for k in str(self.config.get(cfg_name, "") or "").split(",") if k.strip()]
        self.config[cfg_name] = ",".join([*current, key])
        if provider == "google":
            self._sync_google_keys_cache()
        self._forget_model_catalog(provider)
        state = "работает" if ok else "проверить не удалось (сеть или у сервера нет проверки), но он сохранён"
        await _show(f"✅ Ключ …{utils.escape_html(key[-4:])} добавлен: {state}.")

    async def _gcfg_keys_clear_ask_cb(self, call: InlineCall, provider: str):
        provider = self._normalize_provider_name(provider)
        n = len(self._get_provider_keys(provider))
        text, _ = self._gcfg_provider_view(provider)
        await self._ui_edit(
            call,
            text + f"\n\n🗑 <b>Удалить все ключи {utils.escape_html(self._provider_label(provider))} ({n})?</b> Отменить нельзя.",
            reply_markup=[[
                {"text": f"🗑 Да, удалить {n}", "callback": self._gcfg_keys_clear_cb, "args": (provider,)},
                {"text": "Отмена", "callback": self._gcfg_open_cb, "args": (provider,)},
            ]],
        )

    async def _gcfg_keys_clear_cb(self, call: InlineCall, provider: str):
        provider = self._normalize_provider_name(provider)
        for cfg_name in self._provider_key_candidates(provider):
            if str(self.config.get(cfg_name, "") or "").strip():
                self.config[cfg_name] = ""
        if provider == "google":
            self._sync_google_keys_cache()
        self._forget_model_catalog(provider)
        text, btns = self._gcfg_provider_view(provider)
        await self._ui_edit(call, text + "\n\n🗑 Ключи удалены.", reply_markup=btns)

    def _forget_model_catalog(self, provider: str) -> None:
        cache = getattr(self, "_model_catalog_cache", None)
        if isinstance(cache, dict):
            for k in [k for k in cache if str(k).split("@", 1)[0] == provider]:
                cache.pop(k, None)

    async def _gcfg_models_cb(self, call: InlineCall, provider: str, page: int = 0):
        provider = self._normalize_provider_name(provider)
        with contextlib.suppress(Exception):
            await call.answer("Загружаю список моделей…")
        try:
            models = list(await self._get_provider_model_catalog(provider) or [])
        except Exception as e:
            text, btns = self._gcfg_provider_view(provider)
            return await self._ui_edit(call, text + f"\n\n⚠️ Список моделей не загрузился: <code>{utils.escape_html(str(e)[:150])}</code>", reply_markup=btns)
        text, btns = self._gcfg_models_view(provider, models, page)
        await self._ui_edit(call, text, reply_markup=btns)

    def _gcfg_models_view(self, provider: str, models: list, page: int = 0):
        filt = str((getattr(self, "_gcfg_model_filters", None) or {}).get(provider, "") or "")
        shown = [m for m in models if filt.lower() in str(m).lower()] if filt else list(models)
        per = self._GCFG_MODELS_PAGE
        pages = max(1, (len(shown) + per - 1) // per)
        page = max(0, min(int(page or 0), pages - 1))
        current = str(self._gcfg_current_value("provider", provider, "model", {"type": "model"}) or "")
        live = bool(models) and list(models) != list(self._provider_curated_models(provider))
        lines = [
            f"📋 <b>Модели · {utils.escape_html(self._provider_label(provider))}</b>",
            f"Сейчас: <code>{utils.escape_html(current)}</code>" if current else "Сейчас: <i>не задана</i>",
            ("Список с сервера провайдера" if live else "Встроенный список (сервер не ответил или ключ не задан)")
            + f" · всего <code>{len(models)}</code>"
            + (f" · по «{utils.escape_html(filt)}»: <code>{len(shown)}</code>" if filt else ""),
        ]
        if not shown:
            lines.append("<i>Ничего не найдено - измените поиск или введите модель вручную (✏️ Модель).</i>")
        btns = [
            [{
                "text": ("✓ " if m == current else "") + (str(m) if len(str(m)) <= 48 else str(m)[:47] + "…"),
                "callback": self._gcfg_model_pick_cb,
                "args": (provider, str(m)),
            }]
            for m in shown[page * per:(page + 1) * per]
        ]
        if pages > 1:
            nav = []
            if page > 0:
                nav.append({"text": "◀️", "callback": self._gcfg_models_page_cb, "args": (provider, page - 1)})
            nav.append({"text": f"{page + 1}/{pages}", "callback": self._gcfg_models_page_cb, "args": (provider, page)})
            if page < pages - 1:
                nav.append({"text": "▶️", "callback": self._gcfg_models_page_cb, "args": (provider, page + 1)})
            btns.append(nav)
        tools = [{
            "text": "🔍 Поиск",
            "input": "Часть названия модели",
            "handler": self._gcfg_models_search_input,
            "kwargs": {"provider": provider},
        }]
        if filt:
            tools.append({"text": "✖️ Сбросить поиск", "callback": self._gcfg_models_search_reset_cb, "args": (provider,)})
        btns.append(tools)
        btns.append([{"text": "⬅️ Назад", "callback": self._gcfg_open_cb, "args": (provider,)}])
        return self._apply_ui_theme_text("\n".join(lines), promote_leading=True), self._theme_buttons(btns)

    async def _gcfg_models_page_cb(self, call: InlineCall, provider: str, page: int):
        models = list(await self._get_provider_model_catalog(provider) or [])
        text, btns = self._gcfg_models_view(provider, models, page)
        await self._ui_edit(call, text, reply_markup=btns)

    async def _gcfg_models_search_input(self, call: InlineCall, query: str = None, *args, provider: str = None, **kwargs):
        provider = self._normalize_provider_name(provider or kwargs.get("provider") or "")
        filters = getattr(self, "_gcfg_model_filters", None)
        if filters is None:
            filters = self._gcfg_model_filters = {}
        filters[provider] = str(query or kwargs.get("query") or "").strip()[:60]
        models = list(await self._get_provider_model_catalog(provider) or [])
        text, btns = self._gcfg_models_view(provider, models, 0)
        await self._ui_edit(call, text, reply_markup=btns)

    async def _gcfg_models_search_reset_cb(self, call: InlineCall, provider: str):
        (getattr(self, "_gcfg_model_filters", None) or {}).pop(provider, None)
        models = list(await self._get_provider_model_catalog(provider) or [])
        text, btns = self._gcfg_models_view(provider, models, 0)
        await self._ui_edit(call, text, reply_markup=btns)

    async def _gcfg_model_pick_cb(self, call: InlineCall, provider: str, model: str):
        provider = self._normalize_provider_name(provider)
        try:
            self._set_provider_model_direct(provider, model)
        except Exception as e:
            return await call.answer(str(e)[:150], show_alert=True)
        text, btns = self._gcfg_provider_view(provider)
        await self._ui_edit(call, text + f"\n\n✅ Модель: <code>{utils.escape_html(model)}</code>", reply_markup=btns)

    _NET_ROUTE_LABELS = {"auto": "авто", "direct": "напрямую", "unlocker": "анлокер", "own": "свой"}
    _NET_ROUTE_TITLES = {"agy": "agy", "api": "API (Gemini, OpenRouter…)",
                         "accounts": "Аккаунты (Claude, Codex, Copilot, Anthropic, OpenAI)"}

    @staticmethod
    def _gcfg_net_mask_ip(ip: str) -> str:
        ip = str(ip or "")
        if not ip:
            return ""
        if ":" in ip:
            return "…" + ip[-6:]
        parts = ip.split(".")
        return "…" + ".".join(parts[-2:]) if len(parts) == 4 else "…" + ip[-6:]

    def _gcfg_net_effective(self, route: str) -> str:
        mode = self._net_routes().get(route, "direct")
        if route == "accounts" and mode not in {"direct", "own"}:
            mode = "direct"
        if mode != "auto":
            return self._NET_ROUTE_LABELS.get(mode, mode)
        if self._own_proxy_raw():
            eff = "свой"
        elif self._get_ag_unlocker_url():
            eff = "анлокер"
        else:
            eff = "напрямую"
        return f"авто → {eff}"

    def _gcfg_net_view(self, notice: str = "") -> tuple:
        from gnx import net_egress as eg
        try:
            from gnx import ag_unlocker as ul, xray_link as xl
        except Exception:
            ul = xl = None
        esc = utils.escape_html
        home = os.path.expanduser("~")
        checker = self._net_checker()
        notice = self._hide_proxy_address(notice) if notice else ""

        def where(proxy) -> str:
            hit = checker.cached(proxy) if checker is not None and proxy is not None else None
            if not hit:
                return "<i>не проверено</i>"
            country, ip, err = hit
            if not country:
                return f"<i>не удалось проверить</i> ({esc(self._hide_proxy_address(err)[:60])})"
            changes = checker.changes(proxy)
            stab = "IP не менялся" if not changes else f"⚠️ IP менялся {changes} раз за сутки"
            return f"{eg.flag(country)} <b>{esc(country)}</b> · IP {esc(self._gcfg_net_mask_ip(ip))} · {stab}"

        own_raw = self._own_proxy_raw()
        if own_raw and xl and xl.is_vless(own_raw):
            runner = getattr(self, "_xray_runner", None)
            up = runner is not None and runner.alive and runner.link == own_raw
            own_desc = f"<code>{esc(xl.describe(own_raw))}</code> - xray {'✓' if up else '✕ не запущен'}"
            if not up and runner is not None and runner.error:
                own_desc += f" ({esc(self._hide_proxy_address(runner.error)[:80])})"
        elif own_raw:
            own_desc = f"<code>{esc(eg.mask_proxy(own_raw))}</code>"
        else:
            own_desc = "<i>не задан</i>"
        own_proxy = None
        if own_raw:
            with contextlib.suppress(Exception):
                own_proxy = self._own_proxy_url()

        st = ul.status(home) if ul else {"installed": ""}
        if st.get("installed"):
            patch_on = st.get("patch") == "active"
            proxy_on = st.get("proxy") == "active" and bool(self.config.get("use_ag_unlocker", False))
            last = f" (последний: {esc(st['last_patch'])})" if st.get("last_patch") else ""
            unl_line = (f"Antigravity Unlocker <code>{esc(st.get('version') or '?')}</code> - патч agy: "
                        f"<b>{'вкл' if patch_on else 'выкл'}</b>{last} · прокси разработчика: "
                        f"<b>{'вкл' if proxy_on else 'выкл'}</b> · ключ группы: "
                        f"<b>{'есть' if ul.has_group_key(home) else 'нет'}</b>")
        else:
            patch_on = proxy_on = False
            unl_line = "Antigravity Unlocker: <i>не установлен</i>"
        routes = self._net_routes()
        guard_on = bool(self.config.get("region_guard", True))
        blocked = ", ".join(sorted(self._net_blocked_countries())) or "-"
        direct_hit = checker.cached("") if checker is not None else None
        direct_cc = direct_hit[0] if direct_hit else ""
        lines = [
            f"{self._ui_icon('globe', '🌐')} <b>Сеть и анлокер</b>",
            f"Выход сервера напрямую: {where('')}",
            f"Свой прокси/VPN: {own_desc}" + (f" → {where(own_proxy)}" if own_proxy else ""),
            unl_line,
            "",
            "<b>Маршруты</b>",
            f"• agy - {esc(self._gcfg_net_effective('agy'))}",
            f"• {self._NET_ROUTE_TITLES['api']} - {esc(self._gcfg_net_effective('api'))}",
            f"• {self._NET_ROUTE_TITLES['accounts']} - {esc(self._gcfg_net_effective('accounts'))} 🔒 анлокер никогда",
            f"Защита страны: <b>{'вкл' if guard_on else 'выкл'}</b> - не пускаю запросы к аккаунтам из {esc(blocked)}",
        ]
        memo = [
            "• <b>IP должен быть статичным.</b> Частая смена IP (ротация прокси, мобильный интернет, разные ноды) - "
            "риск бана аккаунтов Claude, Codex и Google. Выберите один выход и не меняйте его.",
            "• Сервер или ПК в РФ: agy нужен прокси/VPN (анлокер или свой). Claude и Codex - только если весь "
            "сервер/ПК выходит через VPN или через свой статичный прокси.",
            "• На ПК с включённым VPN свой прокси не добавляйте - двойной туннель может ломать соединение.",
            "• Прокси разработчика анлокера меняет выходы: только для agy и API, аккаунтам - никогда. "
            "По умолчанию выключен.",
            "• Ключ прокси (agk1.…) - в закрепе чата разработчика (кнопка «Где взять ключ»). Он его меняет: перестал "
            "работать - вставьте новый. Нужен только серверу или ПК в РФ.",
        ]
        if direct_cc and direct_cc in self._net_blocked_countries():
            lines += ["", f"⚠️ <b>Сервер выходит из {eg.flag(direct_cc)} {esc(direct_cc)}</b> - запросы к аккаунтам "
                          "напрямую будут заблокированы защитой."]
        lines += ["", "<b>Памятка</b>", "<blockquote expandable>" + "\n".join(memo) + "</blockquote>"]
        if notice:
            lines += ["", notice]
        b = {}
        b["patch"] = {"text": f"🩹 Патч agy: {'вкл' if patch_on else 'выкл'}", "callback": self._gcfg_net_unit_cb, "args": ("patch",)}
        b["proxy"] = {"text": f"↕️ Прокси разработчика: {'вкл' if proxy_on else 'выкл'}", "callback": self._gcfg_net_unit_cb, "args": ("proxy",)}
        b["gkey"] = {"text": "🔑 Ключ группы", "input": "Ключ agk1.… из группы анлокера («-» - убрать)",
                     "handler": self._gcfg_net_group_key_input}
        b["gkey_get"] = {"text": "🔗 Где взять ключ", "url": ul.GROUP_KEY_URL if ul else "https://t.me/nova_txt"}
        b["own"] = {"text": "✏️ Свой прокси/VPN", "input": "vless://… или http://host:port, socks5://… («-» - убрать)",
                    "handler": self._gcfg_net_proxy_input}
        b["own_clear"] = {"text": "🗑 Убрать свой", "callback": self._gcfg_net_proxy_clear_cb}
        b["r_agy"] = {"text": f"🛸 agy: {self._NET_ROUTE_LABELS[routes['agy']]}", "callback": self._gcfg_net_route_cb, "args": ("agy",)}
        b["r_api"] = {"text": f"🔌 API: {self._NET_ROUTE_LABELS[routes['api']]}", "callback": self._gcfg_net_route_cb, "args": ("api",)}
        b["r_acc"] = {"text": f"💸 Аккаунты: {self._NET_ROUTE_LABELS[routes['accounts']]}", "callback": self._gcfg_net_route_cb, "args": ("accounts",)}
        b["guard"] = {"text": f"🛡 Защита страны: {'вкл' if guard_on else 'выкл'}", "callback": self._gcfg_net_guard_cb}
        b["check"] = {"text": "🧪 Проверить", "callback": self._gcfg_net_check_cb}
        b["xray"] = {"text": "📦 Скачать xray", "callback": self._gcfg_net_xray_cb}
        b["back"] = {"text": "⬅️ Назад", "callback": self._gcfg_home_cb}
        b["close"] = {"text": "❌ Закрыть", "callback": self._gcfg_close_cb}
        rows = []
        if st.get("installed"):
            rows.append([b["patch"], b["proxy"]])
            rows.append([b["gkey"], b["gkey_get"]])
        rows.append([b["own"], b["own_clear"]] if own_raw else [b["own"]])
        rows.append([b["r_agy"], b["r_api"]])
        rows.append([b["r_acc"]])
        rows.append([b["guard"], b["check"]])
        need_xray = bool(own_raw and xl and xl.is_vless(own_raw) and not self._net_xray_binary())
        if need_xray:
            rows.append([b["xray"]])
        rows.append([b["back"], b["close"]])
        text = self._apply_ui_theme_text("\n".join(lines), promote_leading=True)
        if self._rich_enabled():
            sections = [
                f"<h3>{self._ui_icon('globe', '🌐')} Сеть и анлокер</h3>",
                f"<p>Выход напрямую - {where('')}<br>Свой прокси/VPN - {own_desc}"
                + (f" → {where(own_proxy)}" if own_proxy else "") + "</p>",
                [r for r in ([[b["own"], b["own_clear"]]] if own_raw else [[b["own"]]])],
                f"<h4>{self._ui_icon('rocket', '🚀')} Antigravity Unlocker</h4><p>{unl_line}</p>",
                [[b["patch"], b["proxy"]], [b["gkey"], b["gkey_get"]]] if st.get("installed") else [],
                f"<h4>{self._ui_icon('plug', '🔌')} Маршруты</h4>"
                f"<p>agy - {esc(self._gcfg_net_effective('agy'))}<br>"
                f"API - {esc(self._gcfg_net_effective('api'))}<br>"
                f"Аккаунты - {esc(self._gcfg_net_effective('accounts'))} · анлокер никогда</p>",
                [[b["r_agy"], b["r_api"]], [b["r_acc"]]],
                f"<h4>{self._ui_icon('lock', '🔒')} Защита страны</h4><p>{'вкл' if guard_on else 'выкл'} - не пускаю из {esc(blocked)}</p>",
                [[b["guard"], b["check"]]] + ([[b["xray"]]] if need_xray else []),
                "<details><summary>Памятка</summary>\n\n<p>" + "<br>".join(memo) + "</p>\n\n</details>",
                *(["<p>" + notice + "</p>"] if notice else []),
                [[b["back"], b["close"]]],
            ]
            text = self._rich_panel_text(text, [s for s in sections if s != []])
        return text, self._theme_buttons(rows)

    async def _gcfg_net_home_cb(self, call: InlineCall, notice: str = ""):
        text, btns = self._gcfg_net_view(notice)
        await self._panel_edit(call, text, btns)

    async def _gcfg_net_unit_cb(self, call: InlineCall, which: str):
        from gnx import ag_unlocker as ul
        home = os.path.expanduser("~")
        unit = ul.UNIT_PATCH if which == "patch" else ul.UNIT_PROXY
        on = ul.unit_state(home, unit) != "active"
        if which == "proxy":
            on = on or not self.config.get("use_ag_unlocker", False)
        ok, out = await utils.run_sync(ul.set_unit, home, unit, on)
        if ok and which == "proxy":
            self.config["use_ag_unlocker"] = on
        checker = self._net_checker()
        if checker is not None:
            checker.forget()
        if not ok:
            notice = f"⚠️ Не получилось: <code>{utils.escape_html(out[-150:])}</code>"
        elif which == "proxy" and on:
            notice = "🛰 Прокси разработчика включён - им ходят agy и API на «авто»; аккаунтам он не даётся никогда."
        else:
            notice = "✓ Готово."
        await self._gcfg_net_home_cb(call, notice)

    async def _gcfg_net_group_key_input(self, call: InlineCall, query: str = None, *args, **kwargs):
        from gnx import ag_unlocker as ul
        home = os.path.expanduser("~")
        raw = str(query or kwargs.get("query") or kwargs.get("text") or "").strip()
        key = "" if raw in {"-", "off"} else ul.extract_group_key(raw)
        if not key and raw not in {"-", "off"}:
            return await self._gcfg_net_home_cb(call, "⛔ Это не ключ группы: он начинается с <code>agk1.</code>")
        ok, why = await utils.run_sync(ul.set_group_key, home, key)
        if not ok:
            return await self._gcfg_net_home_cb(call, f"⚠️ {utils.escape_html(why)}")
        await utils.run_sync(ul.restart_running, home)
        if not key:
            return await self._gcfg_net_home_cb(call, "✓ Ключ группы убран.")
        tail = "" if self.config.get("use_ag_unlocker", False) else " Прокси разработчика сейчас выключен."
        await self._gcfg_net_home_cb(call, "✓ Ключ группы записан в анлокер." + tail)

    async def _gcfg_net_route_cb(self, call: InlineCall, route: str):
        choices = self._NET_ROUTE_CHOICES.get(route, ())
        cur = self._net_routes().get(route)
        if choices:
            self._net_set_route(route, choices[(choices.index(cur) + 1) % len(choices)] if cur in choices else choices[0])
        await self._gcfg_net_home_cb(call)

    async def _gcfg_net_guard_cb(self, call: InlineCall):
        on = not bool(self.config.get("region_guard", True))
        self.config["region_guard"] = on
        await self._gcfg_net_home_cb(call, "" if on else "⚠️ Защита страны выключена - запросы к аккаунтам уйдут "
                                                       "с любого IP, в том числе российского.")

    async def _gcfg_net_check_cb(self, call: InlineCall):
        from gnx import net_egress as eg
        lines = []
        targets = [("Напрямую", "")]
        try:
            own = await self._net_ensure_own() if self._own_proxy_raw() else ""
            if own:
                targets.append(("Свой прокси/VPN", own))
        except Exception as exc:
            lines.append(f"• Свой прокси/VPN: ⚠️ {utils.escape_html(self._hide_proxy_address(exc)[:160])}")
        unlocker = self._get_ag_unlocker_url()
        if unlocker:
            targets.append(("Прокси разработчика", unlocker))
        for label, proxy in targets:
            country, ip, err = await self._net_country(proxy, force=True)
            if country:
                bad = " - ⛔ из этой страны аккаунтам нельзя" if country in self._net_blocked_countries() else ""
                lines.append(f"• {label}: {eg.flag(country)} <b>{country}</b> · IP {utils.escape_html(self._gcfg_net_mask_ip(ip))}{bad}")
            else:
                lines.append(f"• {label}: <i>не удалось проверить</i> ({utils.escape_html(self._hide_proxy_address(err)[:100])})")
        await self._gcfg_net_home_cb(call, "<b>Проверка выхода</b>\n" + "\n".join(lines))

    async def _gcfg_net_proxy_clear_cb(self, call: InlineCall):
        self.config["proxy"] = ""
        runner = getattr(self, "_xray_runner", None)
        if runner is not None:
            await runner.stop()
        checker = self._net_checker()
        if checker is not None:
            checker.forget()
        await self._gcfg_net_home_cb(call, "✓ Свой прокси убран.")

    async def _gcfg_net_proxy_input(self, call: InlineCall, query: str = None, *args, **kwargs):
        from gnx import xray_link as xl
        raw = str(query or kwargs.get("query") or kwargs.get("text") or "").strip()
        if raw in {"", "-", "off"}:
            return await self._gcfg_net_proxy_clear_cb(call)
        previous = self._own_proxy_raw()
        if xl.is_vless(raw):
            try:
                xl.parse_vless(raw)
            except xl.LinkError as exc:
                return await self._gcfg_net_home_cb(call, f"⛔ Ссылка не сохранена: {utils.escape_html(str(exc))}")
        else:
            url, warning = self._normalize_proxy_url(raw)
            if not url:
                return await self._gcfg_net_home_cb(call, f"⛔ Не сохранено: {utils.escape_html(warning or 'пусто')}")
        self.config["proxy"] = raw
        checker = self._net_checker()
        if checker is not None:
            checker.forget()
        try:
            proxy = await self._net_ensure_own()
        except Exception as exc:
            if xl.is_vless(raw) and "не принял конфиг" in str(exc):
                self.config["proxy"] = previous
            return await self._gcfg_net_home_cb(call, f"⚠️ {utils.escape_html(self._hide_proxy_address(exc, raw)[:200])}")
        country, ip, err = await self._net_country(proxy, force=True)
        from gnx import net_egress as eg
        if country:
            bad = " - ⛔ аккаунтам из этой страны нельзя" if country in self._net_blocked_countries() else ""
            notice = f"✓ Свой прокси/VPN работает: выход {eg.flag(country)} <b>{country}</b>{bad}"
        else:
            notice = f"⚠️ Сохранено, но через него не удалось выйти в интернет ({utils.escape_html(self._hide_proxy_address(err)[:100])})."
        await self._gcfg_net_home_cb(call, notice)

    async def _gcfg_net_xray_cb(self, call: InlineCall):
        from gnx import xray_link as xl
        import urllib.request

        def fetch_bytes(url):
            req = urllib.request.Request(url, headers={"User-Agent": "gnx-xray-download"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()

        def fetch_json(url):
            import json as _json
            return _json.loads(fetch_bytes(url).decode("utf-8"))

        dest = os.path.join(os.path.expanduser("~"), ".gemini", "gnx-net", "bin")
        try:
            path = await utils.run_sync(xl.download_xray, dest, fetch_json, fetch_bytes)
            notice = f"✓ xray установлен: <code>{utils.escape_html(path)}</code> (контрольная сумма совпала)."
            with contextlib.suppress(Exception):
                await self._net_ensure_own()
        except Exception as exc:
            notice = (f"⚠️ Не удалось скачать xray: {utils.escape_html(str(exc)[:160])}. Можно положить его вручную в "
                      f"<code>{utils.escape_html(dest)}/xray</code>.")
        await self._gcfg_net_home_cb(call, notice)
