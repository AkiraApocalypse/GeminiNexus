"""«Расширенные настройки»: every option of the core `.cfg`, by buttons. The list is built from the config itself,
so a new option appears here without extra work; only its Russian name is written below.
"""

from __future__ import annotations

import re

from heroku import utils
from heroku.inline.types import InlineCall

from ..base import _GNX_EFFORT_CHOICES, _GNX_LEGACY_OPTIONS

_ADV_CATEGORIES = {
    "providers": "🔑 Провайдер и ключи",
    "cli_backends": "🖥 CLI-агенты",
    "generation": "🧠 Ответы модели",
    "gemini_tools": "🧰 Инструменты Gemini",
    "images": "🎨 Картинки",
    "memory_auto": "💾 Память и автоответы",
    "telegram_ui": "💬 Вид в Telegram",
    "telegram_bridge": "🌉 Доступ к Telegram (мост)",
    "network": "🌐 Сеть и сервер",
}

_ADV_ICONS = (
    ("🔑", ("api_key", "token")),
    ("📝", ("prompt", "instruction")),
    ("📁", ("workdir", "dirs", "path")),
    ("⏱", ("timeout", "interval", "delay", "poll")),
    ("🎨", ("image", "huggingface", "nvidia")),
    ("🌐", ("url", "proxy", "net_", "region", "unlocker")),
    ("🧠", ("model", "effort", "thinking", "temperature")),
    ("💾", ("memory", "history")),
)

_ADV_TITLES = {
    "provider": "Провайдер",
    "api_key": "Ключи Gemini",
    "Openrouter_api_key": "Ключи OpenRouter",
    "Openai_api_key": "Ключи OpenAI",
    "Deepseek_api_key": "Ключи DeepSeek",
    "Huggingface_api_key": "Ключи Hugging Face",
    "Anthropic_api_key": "Ключи Anthropic",
    "Chatgpt_api_key": "Ключи ChatGPT",
    "Qwen_api_key": "Ключи Qwen",
    "Perplexity_api_key": "Ключи Perplexity",
    "Groq_api_key": "Ключи Groq",
    "Xai_api_key": "Ключи xAI",
    "Nvidia_api_key": "Ключи NVIDIA",
    "Zhipu_api_key": "Ключи Zhipu",
    "Cohere_api_key": "Ключи Cohere",
    "Custom_api_key": "Ключи своего сервера",
    "base_urls": "Адреса API провайдеров",
    "Custom_base_url": "Адрес своего сервера",
    "Custom_bridge": "Мост для своего сервера",
    "cli_paths": "Где лежат CLI",
    "cli_models": "Модели CLI",
    "cli_effort": "Усилие рассуждений CLI",
    "cli_isolation": "Изоляция файлов",
    "cli_cage": "Клетка CLI (бета)",
    "agy_cleanup": "Чистка диалогов agy",
    "cli_yolo": "Полный доступ CLI",
    "cli_api_auth": "CLI по API-ключу",
    "cli_workdir": "Рабочая папка CLI",
    "cli_workdirs": "Свои папки CLI",
    "cli_workdir_strict": "Не выпускать из рабочей папки",
    "cli_system_prompts": "Промпты CLI",
    "claude_code_web_search": "Веб-поиск Claude Code",
    "claude_code_mcp": "MCP у Claude Code",
    "request_timeout": "Таймаут запроса, с",
    "model_name": "Модель Gemini",
    "auto_model": "Модель выбирает модуль",
    "model_profile": "Профиль модели",
    "resource_profile": "Расход ресурсов",
    "temperature": "Температура",
    "generation_retries": "Повторы при ошибке",
    "streaming": "Ответ по частям",
    "response_show": "Что показывать в ответе",
    "google_tools": "Инструменты Google",
    "transcribe": "Расшифровка речи",
    "thinking_effort": "Глубина размышления",
    "deep_research_agent": "Агент Deep Research",
    "deep_research_timeout": "Deep Research: таймаут, с",
    "deep_research_poll_interval": "Deep Research: опрос, с",
    "image_model_name": "Модель картинок",
    "image_auth_method": "Провайдер картинок",
    "image_models": "Модели картинок по провайдерам",
    "huggingface_image_provider": "Маршрут картинок Hugging Face",
    "nvidia_image_steps": "Шаги картинок NVIDIA",
    "system_instruction": "Системный промпт",
    "max_history_length": "Длина памяти",
    "global_memory": "Общая память на все чаты",
    "impersonation_prompt": "Промпт автоответа",
    "impersonation_history_limit": "Автоответ: сколько читать",
    "impersonation_reply_chance": "Автоответ: шанс ответа",
    "gauto_in_pm": "Автоответ в личке",
    "gauto_daily_limit": "Автоответов в день",
    "gauto_reactions": "Реакции автоответа",
    "sliding_window": "Скользящее окно",
    "sliding_window_size": "Размер окна",
    "auto_sliding_window": "Окно включается само",
    "auto_window_triggers": "Слова для авто-окна",
    "ai_notes": "Заметки ИИ",
    "inject_notes": "Подмешивать заметки",
    "ai_notes_max": "Сколько заметок",
    "vector_memory": "Векторная память",
    "auto_themes": "Темы диалога сами",
    "embedding_engine": "Чем считать темы",
    "embedding_api_key": "Ключ для тем",
    "chat_reply_chances": "Шансы ответа по чатам",
    "automod_action": "Действие автомодерации",
    "interactive_buttons": "Кнопки под ответом",
    "inline_pagination": "Листание длинных ответов",
    "rich_messages": "Rich-сообщения",
    "bot_pm_chat": "Чат в ЛС бота (бета)",
    "report_as_file": "Большие отчёты файлом",
    "premium_emojis": "Премиум-эмодзи",
    "ui_theme": "Тема оформления",
    "response_header_template": "Шапка ответа",
    "response_divider": "Разделитель ответа",
    "bridge_enabled": "Доступ к Telegram",
    "bridge_eval": "Eval (Python в боте)",
    "bridge_script": "Скрипты в мосте (урезанный eval)",
    "bridge_mode": "Что разрешено в Telegram",
    "bridge_confirm_threshold": "Когда спрашивать кнопкой",
    "api_bridge": "Мост для API-провайдеров",
    "api_yolo": "API: действия без кнопок",
    "bridge_ask_timeout": "Ждать ответа на вопрос, с",
    "bridge_confirm_timeout": "Ждать подтверждения, с",
    "bridge_max_steps": "Вызовов моста на запрос",
    "bridge_max_file_mb": "Размер файла моста, МБ",
    "bridge_allowed_chats": "Действия только в чатах",
    "bridge_blocked_chats": "Закрытые чаты",
    "timezone": "Часовой пояс",
    "proxy": "Прокси или VPN",
    "use_ag_unlocker": "Анлокер Antigravity",
    "ag_unlocker_proxy": "Адрес анлокера",
    "net_routes": "Маршруты сети",
    "region_guard": "Защита страны",
    "region_guard_countries": "Запрещённые страны",
    "keycheck_proxy": "Прокси проверки ключей",
    "check_keys_timeout": "Проверка ключей: таймаут, с",
    "check_keys_retries": "Проверка ключей: повторы",
    "memory_mode": "Режим памяти сервера",
}

_ADV_VALUES = {
    "bridge_mode": {
        "lookup": "только читать", "send": "читать и писать", "manage": "и управлять чатами", "full": "всё",
        "eval": "только Heroku eval (без моста)",
    },
    "bridge_confirm_threshold": {
        "low": "почти всегда", "medium": "на заметные действия", "high": "только на опасные", "never": "никогда",
    },
    "memory_mode": {"auto": "сам по объёму памяти", "light": "лёгкий", "normal": "обычный"},
}

_ADV_HELP = {
    "bridge_enabled": "Разрешает модели пользоваться твоим Telegram по твоим просьбам: искать, читать, писать. "
                      "Что именно можно - в «Что разрешено в Telegram».",
    "bridge_mode": "Насколько далеко модель может зайти в Telegram. Работает, когда включён «Доступ к Telegram».",
    "bridge_confirm_threshold": "Перед какими действиями в Telegram модуль спросит тебя кнопкой.",
    "bridge_script": "Модель может написать короткий скрипт из вызовов обычных действий моста (цикл, фильтр, подсчёт). "
                     "Без файлов, импортов и сети; каждое действие внутри проверяется и спрашивает кнопкой так же, как отдельный вызов. "
                     "Работает на любом движке с мостом, нужен «Доступ к Telegram».",
    "bridge_eval": "Позволяет модели выполнять Python: нужен ещё «Доступ к Telegram» и режим «всё». Код работает в "
                   "отдельном процессе без сессии и ключей: читает сразу, первое изменение в Telegram - по твоей кнопке "
                   "(с YOLO до 5 простых изменений без кнопки; без Landlock в ядре - каждый запуск по кнопке). "
                   "На OpenCode, Qwen и Copilot закрыт.",
}

_ADV_NETWORK_PAGE = frozenset({"proxy", "use_ag_unlocker", "ag_unlocker_proxy", "net_routes"})
_ADV_PRIVATE_TEXT = frozenset({"system_instruction", "impersonation_prompt", "cli_system_prompts"})
_ADV_LINKS = frozenset({"proxy", "keycheck_proxy", "ag_unlocker_proxy", "base_urls", "Custom_base_url", "net_routes"})

_ADV_RISKS = {
    ("bridge_enabled", True): "Модель сможет читать твои чаты по твоим запросам, а прочитанное уходит провайдеру ИИ.",
    ("bridge_mode", "send"): "Модель сможет писать от твоего имени.",
    ("bridge_mode", "manage"): "Модель сможет писать от твоего имени и управлять чатами.",
    ("bridge_mode", "full"): "Модель получит всё, что умеет мост: сообщения, чаты, контакты, твой профиль.",
    ("bridge_mode", "eval"): "Включает песочный Heroku eval (без 100+ инструментов моста; нужен включённый bridge_eval).",
    ("bridge_eval", True): "Модель сможет выполнять Python (в отдельном процессе; изменения в Telegram - по твоей кнопке).",
    ("bridge_confirm_threshold", "never"): "Действия в Telegram будут выполняться без кнопки подтверждения.",
    ("bridge_confirm_threshold", "off"): "Действия в Telegram будут выполняться без кнопки подтверждения.",
    ("bridge_confirm_threshold", "yolo"): "Действия в Telegram будут выполняться без кнопки подтверждения.",
    ("bridge_confirm_threshold", "high"): "Действия среднего риска будут выполняться без кнопки подтверждения.",
    ("api_yolo", True): "Действия в Telegram будут выполняться без кнопки подтверждения.",
    ("cli_isolation", False): "Агенты смогут открыть сессию Telegram, ключи и базу бота.",
    ("cli_yolo", True): "Этот агент будет выполнять команды и менять файлы на сервере без вопросов.",
    ("cli_workdir_strict", False): "Агент сможет работать вне своей рабочей папки.",
    ("region_guard", False): "Запрос может уйти из запрещённой страны: за это Claude, Codex и OpenAI банят аккаунт.",
    ("gauto_in_pm", True): "Модуль будет сам отвечать людям в личке от твоего имени.",
    ("Custom_bridge", True): "Чужой сервер сможет просить действия в твоём Telegram.",
}


class AdvancedSettingsMixin:
    def _adv_title(self, name: str) -> str:
        return _ADV_TITLES.get(name, name)

    def _adv_kind(self, name: str) -> str:
        validator = getattr(self.config._config[name], "validator", None)
        return getattr(validator, "internal_id", None) or ""

    def _adv_choices(self, name: str) -> list:
        validator = getattr(self.config._config[name], "validator", None)
        keywords = getattr(getattr(validator, "validate", None), "keywords", None) or {}
        return list(keywords.get("possible_values") or [])

    def _adv_items(self, name: str) -> dict:
        return {
            item: old for old, (merged, item, kind) in _GNX_LEGACY_OPTIONS.items()
            if merged == name and kind in {"kv", "sections"}
        }

    def _adv_icon(self, name: str) -> str:
        if self._adv_kind(name) == "Boolean":
            return "🔘" if self.config[name] else "⭕"
        low = name.lower()
        for emoji, parts in _ADV_ICONS:
            if any(part in low for part in parts):
                return emoji
        return "⚙️"

    def _adv_item_label(self, item: str) -> str:
        if item in self.CLI_PROVIDERS:
            return self._cli_label(item)
        return self._provider_label(item)

    def _adv_shown(self, name: str, value, limit: int = 0) -> str:
        if self._adv_kind(name) == "Hidden":
            keys = [k for k in str(value or "").split(",") if k.strip()]
            return f"задано: {len(keys)}" if keys else "не задано"
        if isinstance(value, bool):
            return "вкл" if value else "выкл"
        if name in _ADV_VALUES and str(value) in _ADV_VALUES[name]:
            return _ADV_VALUES[name][str(value)]
        if name in _ADV_PRIVATE_TEXT:
            return f"задано ({len(str(value))} симв.)" if value else "не задано"
        if name in _ADV_LINKS and value:
            return "задано" if limit else self._adv_without_logins(str(value))
        if isinstance(value, (list, tuple, set)):
            value = ", ".join(map(str, value))
        text = " ".join(str("" if value is None else value).split())
        if not text:
            return "по умолчанию" if self._adv_items(name) else "не задано"
        limit = limit or 300
        return text if len(text) <= limit else text[: limit - 1] + "…"

    @staticmethod
    def _adv_without_logins(text: str) -> str:
        text = re.sub(r"//[^/@\s]*@", "//***@", text)
        return re.sub(r"(?i)(?<![A-Za-z0-9])(user|username|pass|password|secret|id|key|token|sig|signature)=[^&;\s]*", r"\1=***", text)[:300]

    def _adv_nav(self, back, *args) -> list:
        return [
            {"text": "⬅️ Назад", "callback": back, "args": args},
            {"text": "❌ Закрыть", "callback": self._gcfg_close_cb},
        ]

    def _adv_home_view(self):
        lines = [
            f"{self._ui_icon('gear', '⚙️')} <b>Расширенные настройки</b>",
            "Всё, что есть в <code>" + utils.escape_html(self._hint("cfg", html=False))
            + " GeminiNexus</code>. Выбери раздел.",
        ]
        btns = [
            {"text": _ADV_CATEGORIES.get(category, category), "callback": self._adv_category_cb, "args": (category,)}
            for category in self.config.grouped_options()
        ]
        rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
        rows.append(self._adv_nav(self._gcfg_home_cb))
        return "\n".join(lines), rows

    def _adv_category_view(self, category: str):
        names = self.config.grouped_options().get(category) or []
        title = _ADV_CATEGORIES.get(category, str(category))
        btns = [
            {
                "text": f"{self._adv_icon(name)} {self._adv_title(name)}: "
                        f"{self._adv_shown(name, self.config[name], limit=14)}",
                "callback": self._adv_option_cb,
                "args": (name,),
            }
            for name in names
        ]
        rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
        rows.append(self._adv_nav(self._adv_home_cb))
        return f"<b>{title}</b>\nНажми на настройку - покажу, что она делает.", rows

    def _adv_category_of(self, name: str) -> str:
        for category, names in self.config.grouped_options().items():
            if name in names:
                return category
        return ""

    def _adv_option_view(self, name: str, notice: str = ""):
        option = self.config._config[name]
        value = self.config[name]
        kind = self._adv_kind(name)
        lines = [
            f"{self._adv_icon(name)} <b>{self._adv_title(name)}</b> · <code>{name}</code>",
            utils.escape_html(_ADV_HELP.get(name) or str(self.config.getdoc(name) or "").strip()[:1500]),
            "",
            f"Сейчас: <code>{utils.escape_html(self._adv_shown(name, value))}</code>",
        ]
        if kind != "Hidden" and name not in _ADV_PRIVATE_TEXT:
            lines.append(f"По умолчанию: <code>{utils.escape_html(self._adv_shown(name, option.default))}</code>")
        rows, choices, items = [], self._adv_choices(name), self._adv_items(name)

        def button(text, target):
            return {"text": text, "callback": self._adv_set_cb, "args": (name, target)}

        if name in _ADV_NETWORK_PAGE:
            rows.append([{"text": "🌐 Открыть «Сеть»", "callback": self._gcfg_net_home_cb}])
        elif items:
            btns = [
                {
                    "text": f"{self._adv_icon(name)} {self._adv_item_label(item)}: "
                            f"{self._adv_shown(name, self.config[old], limit=14)}",
                    "callback": self._adv_item_cb,
                    "args": (name, item),
                }
                for item, old in items.items()
            ]
            rows += [btns[i:i + 2] for i in range(0, len(btns), 2)]
        elif kind == "Boolean":
            rows.append([button("⭕ Выключить" if value else "🔘 Включить", not value)])
        elif kind == "Choice" and choices:
            words = _ADV_VALUES.get(name, {})
            btns = [
                button(("✓ " if choice == value else "")
                       + (f"{words[choice]} ({choice})" if choice in words else str(choice)), choice)
                for choice in choices
            ]
            step = 2 if words else 3
            rows += [btns[i:i + step] for i in range(0, len(btns), step)]
        elif kind == "MultiChoice" and choices:
            on = set(value or [])
            btns = [
                {
                    "text": ("✓ " if choice in on else "")
                    + (self._adv_item_label(choice) if choice in self.CLI_PROVIDERS else str(choice)),
                    "callback": self._adv_toggle_item_cb,
                    "args": (name, choice),
                }
                for choice in choices
            ]
            rows += [btns[i:i + 2] for i in range(0, len(btns), 2)]
        else:
            rows.append([{
                "text": "✏️ Изменить", "input": "Новое значение (до 256 символов)",
                "handler": self._adv_input, "kwargs": {"name": name},
            }])
        if name == "system_instruction":
            lines.append(f"Длинный текст удобнее командой <code>{utils.escape_html(self._hint('gmem prompt', html=False))}"
                         " текст</code>.")
        if name not in _ADV_NETWORK_PAGE:
            rows.append([button("🔄 По умолчанию", option.default)])
        rows.append(self._adv_nav(self._adv_category_cb, self._adv_category_of(name)))
        if notice:
            lines += ["", notice]
        return "\n".join(lines), rows

    def _adv_item_view(self, name: str, item: str, notice: str = ""):
        old = self._adv_items(name)[item]
        value = self.config[old]
        lines = [
            f"{self._adv_icon(name)} <b>{self._adv_title(name)}: {utils.escape_html(self._adv_item_label(item))}</b>",
            f"Сейчас: <code>{utils.escape_html(self._adv_shown(name, value))}</code>",
        ]
        rows = []
        if name == "cli_effort":
            btns = [
                {"text": ("✓ " if choice == value else "") + choice, "callback": self._adv_set_item_cb,
                 "args": (name, item, choice)}
                for choice in _GNX_EFFORT_CHOICES.get(item, ())
            ]
            rows += [btns[i:i + 3] for i in range(0, len(btns), 3)]
        else:
            rows.append([{
                "text": "✏️ Изменить", "input": "Новое значение (до 256 символов)",
                "handler": self._adv_input, "kwargs": {"name": name, "item": item},
            }])
        rows.append([{"text": "🔄 По умолчанию", "callback": self._adv_set_item_cb, "args": (name, item, "")}])
        rows.append(self._adv_nav(self._adv_option_cb, name))
        if notice:
            lines += ["", notice]
        return "\n".join(lines), rows

    def _adv_apply(self, name: str, value) -> None:
        if name == "provider":
            self._switch_provider(str(value))
            return
        self.config[name] = value
        if name == "api_key":
            self._sync_google_keys_cache()
        if name == "timezone" and hasattr(self, "_apply_timezone_env"):
            self._apply_timezone_env()
        if name == "sliding_window" and value:
            self._forget_agy_sessions()
        if name == "premium_emojis":
            ascii_layout = self._is_ascii_layout()
            self.config["ui_theme"] = (
                ("hybrid" if ascii_layout else "premium") if value else ("ascii" if ascii_layout else "emoji"))
            self._cached_is_premium = None

    async def _adv_show(self, call: InlineCall, view) -> None:
        text, rows = view
        await self._panel_edit(call, self._apply_ui_theme_text(text), self._theme_buttons(rows))

    async def _adv_home_cb(self, call: InlineCall):
        await self._adv_show(call, self._adv_home_view())

    async def _adv_category_cb(self, call: InlineCall, category: str):
        await self._adv_show(call, self._adv_category_view(category))

    async def _adv_option_cb(self, call: InlineCall, name: str):
        await self._adv_show(call, self._adv_option_view(name))

    async def _adv_item_cb(self, call: InlineCall, name: str, item: str):
        await self._adv_show(call, self._adv_item_view(name, item))

    async def _adv_ask(self, call: InlineCall, name: str, risk: str, confirm, args: tuple) -> None:
        text = f"⚠️ <b>{self._adv_title(name)}</b>\n{risk}\n\nВключить?"
        rows = [[
            {"text": "⚠️ Да, включить", "callback": confirm, "args": args},
            {"text": "❌ Нет", "callback": self._adv_option_cb, "args": (name,)},
        ]]
        await self._adv_show(call, (text, rows))

    async def _adv_set_cb(self, call: InlineCall, name: str, value, agreed: bool = False):
        risk = _ADV_RISKS.get((name, value)) if isinstance(value, (bool, str)) else None
        if risk and not agreed and self.config[name] != value:
            return await self._adv_ask(call, name, risk, self._adv_set_cb, (name, value, True))
        notice = ""
        try:
            self._adv_apply(name, value)
        except Exception as exc:
            notice = f"⚠️ {utils.escape_html(str(exc)[:200])}"
        if name == "bot_pm_chat" and not notice and hasattr(self, "_sync_bot_pm_commands"):
            with contextlib.suppress(Exception):
                await self._sync_bot_pm_commands()
        await self._adv_show(call, self._adv_option_view(name, notice))

    async def _adv_toggle_item_cb(self, call: InlineCall, name: str, item: str, agreed: bool = False):
        current = list(self.config[name] or [])
        if item not in current:
            risk = _ADV_RISKS.get((name, True))
            if risk and not agreed:
                return await self._adv_ask(call, name, risk, self._adv_toggle_item_cb, (name, item, True))
            current.append(item)
        else:
            current.remove(item)
        notice = ""
        try:
            self._adv_apply(name, current)
        except Exception as exc:
            notice = f"⚠️ {utils.escape_html(str(exc)[:200])}"
        await self._adv_show(call, self._adv_option_view(name, notice))

    async def _adv_set_item_cb(self, call: InlineCall, name: str, item: str, value: str):
        notice = ""
        try:
            self.config[self._adv_items(name)[item]] = value
        except Exception as exc:
            notice = f"⚠️ {utils.escape_html(str(exc)[:200])}"
        await self._adv_show(call, self._adv_item_view(name, item, notice))

    async def _adv_input(self, call: InlineCall, query: str = None, *args, name: str = "", item: str = "", **kwargs):
        if name not in self.config._config:
            return
        raw = str(query or "").strip()
        notice = ""
        try:
            if item:
                self.config[self._adv_items(name)[item]] = raw
            elif raw:
                self._adv_apply(name, raw)
        except Exception as exc:
            shown = "" if self._adv_kind(name) == "Hidden" else f": {utils.escape_html(str(exc)[:200])}"
            notice = f"⚠️ Значение не принято{shown}"
        view = self._adv_item_view(name, item, notice) if item else self._adv_option_view(name, notice)
        await self._adv_show(call, view)
