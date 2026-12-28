# MIT License
#
# Copyright (c) 2025-2026 SenkoSan (@SenkoGuardianModules), AkiraApocalypse (@StarProject_01)
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

# dev source only: needs gnx/ beside it, so `.ml` must not hand it out (build_single.py drops these two lines)
# scope: no_ml
# requires: google-genai google-api-core pytz markdown-it-py aiohttp-socks certifi Pillow beautifulsoup4
__version__ = (1, 3, 0)

# meta banner: https://files.catbox.moe/kv80i7.mp4
# meta developer: SenkoSan (@SenkoGuardianModules) & AkiraApocalypse (@StarProject_01)

#  .------. .------. .------. .------. .------. .------.
#  |S.--. | |E.--. | |N.--. | |M.--. | |O.--. | |D.--. |
#  | :/\: | | :/\: | | :(): | | :/\: | | :/\: | | :/\: |
#  | :\/: | | :\/: | | ()() | | :\/: | | :\/: | | :\/: |
#  | '--'S| | '--'E| | '--'N| | '--'M| | '--'O| | '--'D|
#  `------' `------' `------' `------' `------' `------'
#  .------. .------. .------. .------.
#  |S.--. | |T.--. | |A.--. | |R.--. |
#  | :/\: | | :/\: | | (\/) | | :(): |
#  | :\/: | | (__) | | :\/: | | ()() |
#  | '--'S| | '--'T| | '--'A| | '--'R|
#  `------' `------' `------' `------'
#  ── Authors ──────────────────────────────────────────────────────
#     SenkoSan (@SenkoGuardianModules) - original module
#     AkiraApocalypse (@StarProject_01) - architecture, new features

import re
import os
import sys
import time
import asyncio
import logging
import aiohttp
import json
import contextlib
import copy
import inspect
from pathlib import Path

try:
    import herokutl
except ImportError as e:
    from .. import loader
    raise loader.LoadError("GeminiNexus работает только на юзерботе Heroku.") from e

try:
    import nexus_themes_engine
    import nexus_agy_pool
    import nexus_mcp_tools
    from gnx import paths as gnx_paths
    from gnx import net_security as gnx_net_security
    from gnx import timezone_utils as gnx_tz_utils
    from gnx.ui import theme_engine as gnx_theme_engine
    from gnx.ui import renderer as gnx_renderer
    from gnx.ui import placeholders as gnx_placeholders
    from gnx.storage import history_db as gnx_history_db
    from gnx.memory import session_tools as gnx_session_tools
    from gnx.bridge import action_extractor as gnx_bridge_extractor
    from gnx.bridge import catalog as gnx_bridge_catalog
    from gnx.bridge import text_protocol as gnx_bridge_text
    from gnx.providers import http_clients as gnx_provider_http
    from gnx.providers import orchestrator as gnx_orchestrator
    from gnx.providers import routing as gnx_provider_routing
    from gnx.providers import cli_subs_pool as gnx_cli_subs_pool
    from gnx import memguard as gnx_memguard
    from gnx import landlock as gnx_landlock
    from gnx import eval_worker as gnx_eval_worker
    from gnx import cli_sandbox as gnx_cli_sandbox
    from gnx import net_egress as gnx_net_egress
    from gnx import xray_link as gnx_xray
    from gnx import ag_unlocker as gnx_ag_unlocker
    from gnx import safe_fs as gnx_safe_fs
    from gnx import log_name as gnx_log_name
    gnx_log_name.NAME = __name__
    from gnx import base as gnx_base
    from gnx.bridge import actions as gnx_part_bridge_actions
    from gnx.bridge import analysis as gnx_part_bridge_analysis
    from gnx.bridge import arguments as gnx_part_bridge_arguments
    from gnx.bridge import ask_user as gnx_part_bridge_ask_user
    from gnx.bridge import chat_admin as gnx_part_bridge_chat_admin
    from gnx.bridge import context as gnx_part_bridge_context
    from gnx.bridge import execute as gnx_part_bridge_execute
    from gnx.bridge import files as gnx_part_bridge_files
    from gnx.bridge import guards as gnx_part_bridge_guards
    from gnx.bridge import helpers as gnx_part_bridge_helpers
    from gnx.bridge import ipc as gnx_part_bridge_ipc
    from gnx.bridge import loops as gnx_part_bridge_loops
    from gnx.bridge import peer_info as gnx_part_bridge_peer_info
    from gnx.bridge import people as gnx_part_bridge_people
    from gnx.bridge import protocol as gnx_part_bridge_protocol
    from gnx.bridge import reactions as gnx_part_bridge_reactions
    from gnx.bridge import results as gnx_part_bridge_results
    from gnx.bridge import search as gnx_part_bridge_search
    from gnx.bridge import send as gnx_part_bridge_send
    from gnx.bridge import targets as gnx_part_bridge_targets
    from gnx.bridge import tg_account as gnx_part_bridge_tg_account
    from gnx.bridge import tg_agent as gnx_part_bridge_tg_agent
    from gnx.bridge import tg_chats as gnx_part_bridge_tg_chats
    from gnx.bridge import tg_messages as gnx_part_bridge_tg_messages
    from gnx.bridge import tg_people as gnx_part_bridge_tg_people
    from gnx.bridge import tg_send as gnx_part_bridge_tg_send
    from gnx.bridge import tg_stickers as gnx_part_bridge_tg_stickers
    from gnx.bridge import web as gnx_part_bridge_web
    from gnx.cli import agy as gnx_part_cli_agy
    from gnx.cli import auth as gnx_part_cli_auth
    from gnx.cli import cage as gnx_part_cli_cage
    from gnx.cli import claude_codex as gnx_part_cli_claude_codex
    from gnx.cli import isolation as gnx_part_cli_isolation
    from gnx.cli import models as gnx_part_cli_models
    from gnx.cli import runner as gnx_part_cli_runner
    from gnx.commands import auto as gnx_part_commands_auto
    from gnx.commands import chat as gnx_part_commands_chat
    from gnx.commands import diagnostics as gnx_part_commands_diagnostics
    from gnx.commands import emoji_packs as gnx_part_commands_emoji_packs
    from gnx.commands import generation as gnx_part_commands_generation
    from gnx.commands import mcp as gnx_part_commands_mcp
    from gnx.commands import memory as gnx_part_commands_memory
    from gnx.commands import memory_tools as gnx_part_commands_memory_tools
    from gnx.commands import prompts as gnx_part_commands_prompts
    from gnx.commands import providers as gnx_part_commands_providers
    from gnx.commands import settings as gnx_part_commands_settings
    from gnx.commands import skills as gnx_part_commands_skills
    from gnx.commands import stop_answer as gnx_part_commands_stop_answer
    from gnx.commands import subscriptions as gnx_part_commands_subscriptions
    from gnx.commands import themes as gnx_part_commands_themes
    from gnx.media import audio_video as gnx_part_media_audio_video
    from gnx.media import emoji_files as gnx_part_media_emoji_files
    from gnx.media import prepare as gnx_part_media_prepare
    from gnx.media import rich_media as gnx_part_media_rich_media
    from gnx.memory import history as gnx_part_memory_history
    from gnx.memory import notes_skills as gnx_part_memory_notes_skills
    from gnx.memory import theme_panels as gnx_part_memory_theme_panels
    from gnx.network import routes as gnx_part_network_routes
    from gnx.providers import catalog as gnx_part_providers_catalog
    from gnx.providers import google as gnx_part_providers_google
    from gnx.providers import google_rest as gnx_part_providers_google_rest
    from gnx.providers import images as gnx_part_providers_images
    from gnx.providers import key_checks as gnx_part_providers_key_checks
    from gnx.providers import key_scan as gnx_part_providers_key_scan
    from gnx.providers import model_settings as gnx_part_providers_model_settings
    from gnx.providers import orchestrator_runtime as gnx_part_providers_orchestrator_runtime
    from gnx.providers import request as gnx_part_providers_request
    from gnx.providers import sub_switch as gnx_part_providers_sub_switch
    from gnx.providers import usage as gnx_part_providers_usage
    from gnx.ui import callbacks as gnx_part_ui_callbacks
    from gnx.ui import dispatch as gnx_part_ui_dispatch
    from gnx.ui import response as gnx_part_ui_response
    from gnx.ui import rich as gnx_part_ui_rich
    from gnx.ui import streaming as gnx_part_ui_streaming
    from gnx.ui import styles as gnx_part_ui_styles
    from gnx.ui import text as gnx_part_ui_text
    from gnx.bridge import tg_tools as gnx_tg_tools
    from gnx.ui import gcfg_panels as gnx_gcfg_panels
    from gnx.ui import model_picker as gnx_model_picker
    from gnx.ui import gsubs_panels as gnx_gsubs_panels
    from gnx.ui import gorch_panels as gnx_gorch_panels
    from gnx.ui import advanced_panels as gnx_advanced_panels
    from gnx.ui import guide_panels as gnx_guide_panels
    from gnx.bridge.catalog import (
        DB_GEMINI_BRIDGE_MEMORY_KEY,
        DB_GEMINI_BRIDGE_STATE_KEY,
    )
except ImportError as e:
    missing = (e.name or "").split(".")[0]
    if (isinstance(e, ModuleNotFoundError) and missing and missing != "gnx" and not missing.startswith("nexus_")
            and missing not in sys.stdlib_module_names):
        raise
    from .. import loader
    raise loader.LoadError(
        f"GeminiNexus не загружен: не подключилась часть модуля ({e}). Без неё отключились бы защиты. "
        "Скачайте GeminiNexus.py заново и перезапустите бота."
    ) from e

from .. import loader, utils
from ..inline.types import InlineCall
from herokutl.tl.types import DocumentAttributeAudio, DocumentAttributeFilename, Message
from gnx.base import (
    DB_AI_NOTES_KEY,
    DB_AI_SKILLS_KEY,
    DB_AUTO_MODEL_OPTIN_KEY,
    DB_AUTO_WINDOW_TRIGGERS_KEY,
    DB_GAUTO_HISTORY_KEY,
    DB_GEMINI_AUTOMOD_CHATS_KEY,
    DB_GEMINI_AUTOMOD_RULES_KEY,
    DB_GSKEY_INVALID_KEY,
    DB_GSKEY_PROVIDER_STATUS_KEY,
    DB_HISTORY_KEY,
    DB_IMPERSONATION_KEY,
    DB_KEY_MAP_KEY,
    DB_LEGACY_IMPORTED_KEY,
    DB_MEMORY_DISABLED_KEY,
    DB_PAGER_CACHE_KEY,
    DB_PRESETS_KEY,
    DB_PROVIDER_MODELS_KEY,
    DB_SESSION_STATS_KEY,
    DEFAULT_AI_SKILLS,
    GEMINI_DEEP_RESEARCH_AGENTS,
    GEMINI_THINKING_CHOICES,
    GEMINI_TIMEOUT,
    GOOGLE_AVAILABLE,
    MODEL_PROFILE_CHOICES,
    ProxyConnector,
    _ConfigCategory,
    _GNX_API_AUTH_CLIS,
    _GNX_CLI_NAMES,
    _GNX_GOOGLE_TOOL_ITEMS,
    _GNX_LEGACY_OPTIONS,
    _GNX_SHOW_ITEMS,
    _build_module_config,
    _default_mcp_ipc_socket_path,
    _gnx_multichoice,
    _normalize_newlines,
    _reported,
    _SECRET_SOURCE,
    _scrub_secrets,
    _set_secret_source,
    _spawn,
    _cancel_background_tasks,
    MODULE_TITLE,
    get_commands,
    logger,
)



_gemini_log_client = None
_gemini_log_channel = None
_gemini_log_topic_id = None

class _GeminiTopicHandler(logging.Handler):
    def emit(self, record):
        if _gemini_log_client is None or _gemini_log_channel is None or _gemini_log_topic_id is None:
            return
        try:
            text = f"<code>[{record.levelname}]</code> {self.format(record)}"
            text = _scrub_secrets(text)
            _spawn(
                _gemini_log_client.send_message(
                    int(f"-100{_gemini_log_channel}"),
                    text,
                    parse_mode="html",
                    reply_to=_gemini_log_topic_id,
                )
            )
        except Exception:
            pass

_gemini_topic_handler = _GeminiTopicHandler()
_gemini_topic_handler.setLevel(logging.WARNING)
logger.addHandler(_gemini_topic_handler)


@loader.tds
class GeminiNexus(
    gnx_tg_tools.TelegramToolsMixin,
    gnx_gcfg_panels.GcfgPanelsMixin,
    gnx_model_picker.ModelPickerMixin,
    gnx_gsubs_panels.GsubsPanelsMixin,
    gnx_gorch_panels.GorchPanelsMixin,
    gnx_advanced_panels.AdvancedSettingsMixin,
    gnx_guide_panels.GuideMixin,
    gnx_part_bridge_actions.BridgeActionsMixin,
    gnx_part_bridge_analysis.BridgeAnalysisMixin,
    gnx_part_bridge_arguments.BridgeArgumentsMixin,
    gnx_part_bridge_ask_user.BridgeAskUserMixin,
    gnx_part_bridge_chat_admin.BridgeChatAdminMixin,
    gnx_part_bridge_context.BridgeContextMixin,
    gnx_part_bridge_execute.BridgeExecuteMixin,
    gnx_part_bridge_files.BridgeFilesMixin,
    gnx_part_bridge_guards.BridgeGuardsMixin,
    gnx_part_bridge_helpers.BridgeHelpersMixin,
    gnx_part_bridge_ipc.BridgeIpcMixin,
    gnx_part_bridge_loops.BridgeLoopsMixin,
    gnx_part_bridge_peer_info.BridgePeerInfoMixin,
    gnx_part_bridge_people.BridgePeopleMixin,
    gnx_part_bridge_protocol.BridgeProtocolMixin,
    gnx_part_bridge_reactions.BridgeReactionsMixin,
    gnx_part_bridge_results.BridgeResultsMixin,
    gnx_part_bridge_search.BridgeSearchMixin,
    gnx_part_bridge_send.BridgeSendMixin,
    gnx_part_bridge_targets.BridgeTargetsMixin,
    gnx_part_bridge_tg_account.BridgeTgAccountMixin,
    gnx_part_bridge_tg_agent.BridgeTgAgentMixin,
    gnx_part_bridge_tg_chats.BridgeTgChatsMixin,
    gnx_part_bridge_tg_messages.BridgeTgMessagesMixin,
    gnx_part_bridge_tg_people.BridgeTgPeopleMixin,
    gnx_part_bridge_tg_send.BridgeTgSendMixin,
    gnx_part_bridge_tg_stickers.BridgeTgStickersMixin,
    gnx_part_bridge_web.BridgeWebMixin,
    gnx_part_cli_agy.CliAgyMixin,
    gnx_part_cli_auth.CliAuthMixin,
    gnx_part_cli_cage.CliCageMixin,
    gnx_part_cli_claude_codex.CliClaudeCodexMixin,
    gnx_part_cli_isolation.CliIsolationMixin,
    gnx_part_cli_models.CliModelsMixin,
    gnx_part_cli_runner.CliRunnerMixin,
    gnx_part_commands_auto.CommandsAutoMixin,
    gnx_part_commands_chat.CommandsChatMixin,
    gnx_part_commands_diagnostics.CommandsDiagnosticsMixin,
    gnx_part_commands_emoji_packs.CommandsEmojiPacksMixin,
    gnx_part_commands_generation.CommandsGenerationMixin,
    gnx_part_commands_mcp.CommandsMcpMixin,
    gnx_part_commands_memory.CommandsMemoryMixin,
    gnx_part_commands_memory_tools.CommandsMemoryToolsMixin,
    gnx_part_commands_prompts.CommandsPromptsMixin,
    gnx_part_commands_providers.CommandsProvidersMixin,
    gnx_part_commands_settings.CommandsSettingsMixin,
    gnx_part_commands_skills.CommandsSkillsMixin,
    gnx_part_commands_stop_answer.CommandsStopAnswerMixin,
    gnx_part_commands_subscriptions.CommandsSubscriptionsMixin,
    gnx_part_commands_themes.CommandsThemesMixin,
    gnx_part_media_audio_video.MediaAudioVideoMixin,
    gnx_part_media_emoji_files.MediaEmojiFilesMixin,
    gnx_part_media_prepare.MediaPrepareMixin,
    gnx_part_media_rich_media.MediaRichMediaMixin,
    gnx_part_memory_history.MemoryHistoryMixin,
    gnx_part_memory_notes_skills.MemoryNotesSkillsMixin,
    gnx_part_memory_theme_panels.MemoryThemePanelsMixin,
    gnx_part_network_routes.NetworkRoutesMixin,
    gnx_part_providers_catalog.ProvidersCatalogMixin,
    gnx_part_providers_google.ProvidersGoogleMixin,
    gnx_part_providers_google_rest.ProvidersGoogleRestMixin,
    gnx_part_providers_images.ProvidersImagesMixin,
    gnx_part_providers_key_checks.ProvidersKeyChecksMixin,
    gnx_part_providers_key_scan.ProvidersKeyScanMixin,
    gnx_part_providers_model_settings.ProvidersModelSettingsMixin,
    gnx_part_providers_orchestrator_runtime.ProvidersOrchestratorRuntimeMixin,
    gnx_part_providers_request.ProvidersRequestMixin,
    gnx_part_providers_sub_switch.ProvidersSubSwitchMixin,
    gnx_part_providers_usage.ProvidersUsageMixin,
    gnx_part_ui_callbacks.UiCallbacksMixin,
    gnx_part_ui_dispatch.UiDispatchMixin,
    gnx_part_ui_response.UiResponseMixin,
    gnx_part_ui_rich.UiRichMixin,
    gnx_part_ui_streaming.UiStreamingMixin,
    gnx_part_ui_styles.UiStylesMixin,
    gnx_part_ui_text.UiTextMixin,
    loader.Module,
):
    "GeminiNexus - MULTIMODAL AI INTEGRATION SYSTEM (GNX-Core v1.0). Unified AI, Persistent Memory, Telegram Native MCP Bridge."
    BANNER_URL = "https://files.catbox.moe/kv80i7.mp4"
    strings = {
        "name": "GeminiNexus",
        "codex_tg_action_disabled": "<tg-emoji emoji-id=5938215362473496448>🚫</tg-emoji> <b>Telegram bridge выключен.</b>",
        "codex_tg_action_done": "✅ {}",
        "codex_tg_action_file_too_big": "<tg-emoji emoji-id=6030563507299160824>⚠️</tg-emoji> <b>Файл <code>{}</code> слишком большой для Telegram bridge:</b> {} МБ > {} МБ.",
        "codex_tg_action_no_content": "<tg-emoji emoji-id=6030563507299160824>⚠️</tg-emoji> <b>telegram_send action должен содержать текст или путь к файлу.</b>",
        "codex_tg_action_sent_file": "✅ file sent: {}",
        "codex_tg_action_sent_text": "✅ message sent",
        "codex_tg_action_target_denied": "<tg-emoji emoji-id=5938215362473496448>🚫</tg-emoji> <b>Этот target запрещён для Telegram bridge:</b> <code>{}</code>",
        "codex_tg_action_target_not_found": "<tg-emoji emoji-id=6030563507299160824>⚠️</tg-emoji> <b>Не удалось найти target для Telegram bridge:</b> <code>{}</code>",
        "bridge_confirm_title": "🛡 <b>Модель просит разрешения</b>",
        "bridge_confirm_run": "✅ Разрешить",
        "bridge_confirm_cancel": "✖️ Отклонить",
        "bridge_confirm_eval_file": "Полный код - eval_review.py в Избранном.",
        "bridge_step_limit": "⚠️ Мост: достигнут лимит шагов ({}). Ответ может быть неполным - уточните запрос или увеличьте bridge_max_steps.",
        "bridge_model_failed": "⚠️ Мост: модель перестала отвечать после действий в Telegram ({}). Запрос не повторялся, чтобы не выполнить действия дважды. Ошибка: {}",
        "cfg_api_key_doc": "API ключи Google Gemini, разделенные запятой. Будут скрыты.",
        "cfg_model_name_doc": "Модель Gemini.",
        "cfg_buttons_doc": "Включить интерактивные кнопки.",
        "cfg_system_instruction_doc": "Системная инструкция (промпт) для Gemini.",
        "cfg_max_history_length_doc": "Макс. кол-во пар 'вопрос-ответ' в памяти (0 - без лимита).",
        "cfg_timezone_doc": "Ваш часовой пояс. Список: https://en.wikipedia.org/wiki/List_of_tz_database_time_zones",
        "cfg_proxy_doc": "Свой прокси или VPN (.gcfg → 🌐 Сеть): http://user:pass@host:port, socks5://… или ссылка vless:// (модуль сам запустит xray). Лучше статичный IP: частая смена IP - риск бана аккаунтов.",
        "cfg_impersonation_prompt_doc": "Промпт для режима авто-ответа. {my_name} и {chat_history} будут заменены.",
        "cfg_impersonation_history_limit_doc": "Сколько последних сообщений из чата отправлять в качестве контекста для авто-ответа.",
        "cfg_impersonation_reply_chance_doc": "Вероятность ответа в режиме gauto (от 0.0 до 1.0). 0.2 = 20% шанс.",
        "cfg_temperature_doc": "Температура генерации (креативность). От 0.0 до 2.0. По умолчанию 1.0.",
        "cfg_google_search_doc": "Включить поиск Google (Grounding) для актуальной информации.",
        "cfg_google_url_context_doc": "Автоматически подключать URL Context для ссылок в запросе.",
        "cfg_google_code_execution_doc": "Включить встроенное выполнение Python-кода Gemini для расчетов, анализа данных и сложных задач.",
        "cfg_thinking_effort_doc": "Thinking Gemini: default/none/minimal/low/medium/high. Для Gemini 3 используется thinkingLevel, для 2.5 - thinkingBudget.",
        "cfg_show_thought_summaries_doc": "Показывать безопасные thought summaries Gemini, если API их вернул.",
        "cfg_show_grounding_sources_doc": "Добавлять источники из Grounding/URL Context в ответ.",
        "cfg_deep_research_agent_doc": "Deep Research агент: быстрый или max preview.",
        "cfg_deep_research_timeout_doc": "Таймаут .ggen research в секундах.",
        "cfg_deep_research_poll_doc": "Интервал polling для .ggen research в секундах.",
        "cfg_global_memory_doc": "Включить ОБЩУЮ память для всех чатов.",
        "cfg_inline_pagination_doc": "Использовать инлайн-кнопки для длинных ответов.",
        "cfg_auto_model_doc": "Автоматически подбирать лучшую модель под провайдера, медиа и тип задачи.",
        "cfg_model_profile_doc": "Профиль авто-подбора модели: auto/balanced/fast/reasoning/coding/vision/research/manual.",
        "no_api_key": (
            '❗️ <b>Api ключ(и) не настроен(ы).</b>\nПолучить Api ключ можно <a href="https://aistudio.google.com/app/apikey">здесь</a>.\n'
            '<b>Добавьте ключ(и) в конфиге модуля:</b> <code>.cfg gemini api_key</code>\n'
            'Так же можно использовать провайдера Openrouter <code>.cfg gemini provider</code>\n'
            'ℹ️ Получить Openrouter ключ можно <a href="https://openrouter.ai/settings/keys">здесь</a>'
        ),
        "invalid_api_key": '❗️ <b>Предоставленный API ключ недействителен.</b>\nУбедитесь, что он правильно скопирован из <a href="https://aistudio.google.com/app/apikey">Google AI Studio</a> и что для него включен Gemini API.',
        "all_keys_exhausted": "❗️ <b>Все доступные API ключи ({}) исчерпали свою квоту.</b>\nПопробуйте позже или добавьте новые ключи в конфиге: <code>.cfg gemini api_key</code>",
        "no_prompt_or_media": "⚠️ <i>Нужен текст или ответ на медиа/файл.</i>",
        "processing": '<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji> <b>Обработка...</b>',
        "api_error": "❗️ <b>Ошибка API Google Gemini:</b>\n<code>{}</code>",
        "api_timeout": f"❗️ <b>Таймаут ответа от Gemini API ({GEMINI_TIMEOUT} сек).</b>",
        "blocked_error": "🚫 <b>Запрос/ответ заблокирован.</b>\n<code>{}</code>",
        "generic_error": "❗️ <b>Ошибка:</b>\n<code>{}</code>",
        "question_prefix": "💬 <b>Запрос:</b>",
        "response_prefix": '<tg-emoji emoji-id="5330529399064266580">✨</tg-emoji> <b>Gemini:</b>',
        "unsupported_media_type": "⚠️ <b>Формат медиа ({}) не поддерживается.</b>",
        "memory_status": "🧠 [ {}/{} ]",
        "memory_status_unlimited": "🧠 [ {}/∞ ]",
        "memory_status_global": "🧠 [ 🌍 GLOBAL/{} ]",
        "memory_cleared": "🧹 <b>Память диалога очищена.</b>",
        "memory_cleared_gauto": "🧹 <b>Память gauto в этом чате очищена.</b>",
        "memory_cleared_global": "🧹 <b>ОБЩАЯ память (Global Memory) очищена.</b>",
        "no_memory_to_clear": "ℹ️ <b>В этом чате нет истории.</b>",
        "no_gauto_memory_to_clear": "ℹ️ <b>В этом чате нет истории gauto.</b>",
        "memory_chats_title": "🧠 <b>Чаты с историей ({}):</b>",
        "memory_chat_line": "  • {} (<code>{}</code>)",
        "no_memory_found": "ℹ️ Память Gemini пуста.",
        "media_reply_placeholder": "[ответ на медиа]",
        "no_text_query": "[запрос без текста]",
        "btn_clear": "🧹 Очистить",
        "btn_regenerate": "🔄 Другой ответ",
        "no_last_request": "Последний запрос не найден для повторной генерации.",
        "memory_fully_cleared": "🧹 <b>Вся память Gemini полностью очищена (затронуто {} чатов).</b>",
        "gauto_memory_fully_cleared": "🧹 <b>Вся память gauto полностью очищена (затронуто {} чатов).</b>",
        "no_memory_to_fully_clear": "ℹ️ <b>Память Gemini и так пуста.</b>",
        "no_gauto_memory_to_fully_clear": "ℹ️ <b>Память gauto и так пуста.</b>",
        "response_too_long": "Ответ Gemini был слишком длинным и отправлен в виде файла.",
        "auto_mode_on": "🎭 <b>Режим авто-ответа включен в этом чате.</b>\nЯ буду отвечать на сообщения с вероятностью {}%.",
        "auto_mode_off": "🎭 <b>Режим авто-ответа выключен в этом чате.</b>",
        "auto_mode_chats_title": "🎭 <b>Чаты с активным авто-ответом ({}):</b>",
        "no_auto_mode_chats": "ℹ️ Нет чатов с включенным режимом авто-ответа.",
        "auto_mode_usage": "ℹ️ <b>Использование:</b> <code>.ggen auto on/off или[id/username] [on/off]</code>",
        "gauto_chat_not_found": "🚫 <b>Не удалось найти чат:</b> <code>{}</code>",
        "gauto_state_updated": "🎭 <b>Режим авто-ответа для чата {} {}</b>",
        "gauto_enabled": "включен",
        "gauto_disabled": "выключен",
        "gch_usage": "ℹ️ <b>Использование:</b>\n<code>.ggen ch <кол-во> <вопрос></code>\n<code>.ggen ch <id чата> <кол-во> <вопрос></code>",
        "gch_processing": '<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji> <b>Анализирую {} сообщений...</b>',
        "gch_result_caption": "Анализ последних {} сообщений",
        "gch_result_caption_from_chat": "Анализ последних {} сообщений из чата <b>{}</b>",
        "gch_invalid_args": "❗️ <b>Неверные аргументы.</b>\n{}",
        "gch_chat_error": "❗️ <b>Ошибка доступа к чату</b> <code>{}</code>: <i>{}</i>",
        "gprofile_usage": "ℹ️ <b>Использование:</b> <code>.gcfg profile [auto|balanced|fast|reasoning|coding|vision|research|manual]</code>",
        "gprofile_set": "✅ <b>Профиль модели:</b> <code>{}</code>\n🧠 <b>Для текущего провайдера:</b> <code>{}</code>",
        "gthink_usage": "ℹ️ <b>Использование:</b> <code>.gcfg think [default|none|minimal|low|medium|high]</code>\nПусто - текущий режим.",
        "gthink_set": "✅ <b>Gemini thinking:</b> <code>{}</code>",
        "gtools_usage": (
            "ℹ️ <b>Gemini tools:</b>\n"
            "<code>.gcfg tools</code> - статус\n"
            "<code>.gcfg tools search on/off</code> - Google Search Grounding\n"
            "<code>.gcfg tools url on/off</code> - URL Context для ссылок\n"
            "<code>.gcfg tools code on/off</code> - Code Execution\n"
            "<code>.gcfg tools thoughts on/off</code> - thought summaries\n"
            "<code>.gcfg tools sources on/off</code> - источники"
        ),
        "gresearch_usage": (
            "ℹ️ <b>Deep Research:</b> <code>.ggen research [--max] [--plan] [--viz] запрос</code>\n"
            "• <code>--max</code> - Deep Research Max\n"
            "• <code>--plan</code> - сначала вернуть план исследования\n"
            "• <code>--viz</code> - разрешить графики/визуализации"
        ),
        "gresearch_processing": "🔎 <b>Gemini Deep Research запущен...</b>\nАгент: <code>{}</code>\nСтатус: <code>{}</code>",
        "gresearch_timeout": "⏱ <b>Deep Research еще выполняется.</b>\nID: <code>{}</code>\nПопробуйте позже или увеличьте <code>deep_research_timeout</code>.",
        "gresearch_no_output": "⚠️ Deep Research завершился, но не вернул текстовый отчет.",
        "gme_chat_not_found": "🚫 <b>Не удалось найти чат для экспорта:</b> <code>{}</code>",
        "gme_sent_to_saved": "💾 История экспортирована в избранное.",
        "new_sdk_missing": "⚠️ <b>Для работы поиска (Grounding) нужна библиотека google-genai.</b>\nВыполните: <code>pip install google-genai</code>",
        "gprompt_usage": "ℹ️ <b>Использование:</b>\n<code>.gmem prompt <текст/пресет></code> - установить.\n<code>.gmem prompt -c</code> - очистить.\n<code>.gmem presets</code> - база пресетов.",
        "gprompt_updated": "✅ <b>Системный промпт обновлен!</b>\nДлина: {} симв.",
        "gprompt_cleared": "🗑 <b>Системный промпт очищен.</b>",
        "gprompt_current": "📝 <b>Текущий системный промпт:</b>",
        "gprompt_file_error": "❗️ <b>Ошибка чтения файла:</b> {}",
        "gprompt_file_too_big": "❗️ <b>Файл слишком большой</b> (лимит 1 МБ).",
        "gprompt_not_text": "❗️ Это не похоже на текстовый файл.(txt)",
        "gpresets_usage": (
            "ℹ️ <b>Управление пресетами:</b>\n"
            "• <code>.gmem presets save [Имя] текст</code> - сохранить (имя в скобках, если с пробелами).\n"
            "• <code>.gmem presets load 1</code> или <code>имя</code> - загрузить по номеру/имени.\n"
            "• <code>.gmem presets del 1</code> или <code>имя</code> - удалить.\n"
            "• <code>.gmem presets list</code> - список."
        ),
        "gpreset_loaded": "✅ <b>Установлен пресет:</b> [<code>{}</code>]\nДлина: {} симв.",
        "gpreset_saved": "💾 <b>Пресет сохранен!</b>\n🏷 <b>Имя:</b> {}\n№ <b>Индекс:</b> {}",
        "gpreset_deleted": "🗑 <b>Пресет удален:</b> {}",
        "gpreset_not_found": "🚫 Пресет с таким именем или индексом не найден.",
        "gpreset_list_head": "📋 <b>Ваши пресеты:</b>\n",
        "gpreset_empty": "📂 Список пресетов пуст.",
        "model_catalog_empty": "⚠️ Не удалось получить список моделей.",
        "model_catalog_error": "❗️ Ошибка получения списка: {}",
        "gres_usage": "ℹ️ <b>Использование:</b> <code>.gmem reset [global/auto]</code>\n• Пусто: удалить ВСЮ память всех чатов.\n• global: удалить только ОБЩУЮ память.\n• auto: удалить всю базу gauto.",
        "gres_global_cleared": "🧹 <b>ОБЩАЯ память (Global Memory) была полностью удалена.</b>",
        "gres_no_global": "ℹ️ <b>ОБЩАЯ память (Global Memory) и так пуста.</b>",
        "gclear_usage": "ℹ️ <b>Использование:</b> <code>.gmem clear [global/auto]</code>",
        "cfg_image_model_doc": "Модель Gemini для генерации (например: gemini-3.1-flash-image).",
        "cfg_request_timeout_doc": "Таймаут CLI-запроса в секундах.",
        "cfg_qwen_cli_path_doc": "Путь к Qwen CLI бинарнику (qwen).",
        "cfg_qwen_cli_model_doc": "Модель для Qwen CLI.",
        "cfg_qwen_cli_workdir_doc": "Рабочая директория Qwen CLI (внутри sandbox).",
        "cfg_qwen_cli_yolo_doc": "YOLO-режим Qwen CLI (пропускать подтверждения).",
        "cfg_qwen_cli_system_prompt_doc": "Системный промпт для Qwen CLI.",
        "gimg_process": '<tg-emoji emoji-id="5330529399064266580">✨</tg-emoji> <b>Генерация...</b>\n🧠 <i>Модель: {model}</i>',
        "gimg_no_args": "🎨 <b>Введите описание.</b>\nПример: <code>.ggen img кот в космосе</code>",
        "gimg_success": "🖼 <b>Готово!</b>\n🔮 <b>Промпт:</b> <code>{prompt}</code>",
        "gimg_error": "❗️ <b>Ошибка:</b>\n<code>{error}</code>",
        "no_api_key_Openrouter": '❗️ <b>API ключ для OpenRouter не настроен.</b>\nПолучить ключ можно <a href="https://openrouter.ai/settings/keys">здесь</a>.\n<b>Добавьте ключ в конфиге модуля:</b> <code>.cfg gemini Openrouter_api_key</code>',
        "invalid_api_key_Openrouter": '❗️ <b>Предоставленный API ключ OpenRouter недействителен.</b>\nУбедитесь, что он правильно скопирован из <a href="https://openrouter.ai/settings/keys">OpenRouter</a>.',
        "gskey_status_cache": "📊 <b>Текущий статус (кеш):</b>",
        "gskey_premium": "💎 <b>Premium:</b> {}",
        "gskey_free": "👻 <b>Free/Standard:</b> {}",
        "gskey_total_active": "🔑 <b>Всего активных:</b> {}",

        "gskey_scan_title": "📊 <b>Gemini Key Scan Report</b>",
        "gskey_scan_total": "🔑 <b>Total:</b> {}",
        "gskey_scan_paid": "💎 <b>Paid (Active):</b> {}",
        "gskey_scan_free": "👻 <b>Free (Limited):</b> {}",
        "gskey_scan_dead": "🗑 <b>Dead (Invalid):</b> {}",
        "gskey_scan_active_list": "💎 <b>Active Keys ({}):</b>",
        "gskey_scan_free_list": "👻 <b>Free/Limited Keys ({}):</b>",
        "gskey_scan_dead_list": "🗑 <b>DEAD KEYS ({}):</b>",
        "gskey_scan_short_report": (
            "✅ <b>Скан завершен.</b>\n"
            "🔑 <b>Всего:</b> {total}\n"
            "💎 <b>Paid:</b> {paid}\n"
            "👻 <b>Free:</b> {free}\n"
            "🗑 <b>Dead:</b> {dead}"
        ),

        "gask_no_prompt": "⚠️ <i>Введите вопрос для быстрого ответа.</i>",
        "gstat_title": "📊 <b>Статистика сессии Gemini</b>",
        "gstat_body": (
            "📊 <b>Статистика сессии Gemini</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🔢 <b>Запросов:</b> {requests}\n"
            "🪙 <b>Токены вход:</b> {tok_in}\n"
            "🪙 <b>Токены выход:</b> {tok_out}\n"
            "⏱ <b>Среднее время:</b> {avg_time}с\n"
            "🏃 <b>Самый быстрый:</b> {min_time}с\n"
            "🐌 <b>Самый медленный:</b> {max_time}с\n"
            "🕐 <b>Сессия идёт:</b> {uptime}\n"
            "🤖 <b>Модель:</b> <code>{model}</code>\n"
            "🌐 <b>Провайдер:</b> {provider}"
        ),
        "pdf_read_ok": "📄 <i>PDF прочитан ({pages} стр., {chars} символов)</i>",
        "pdf_read_error": "⚠️ <b>Ошибка чтения PDF:</b> {error}",
        "docx_read_ok": "📝 <i>DOCX прочитан ({chars} символов)</i>",
        "docx_read_error": "⚠️ <b>Ошибка чтения DOCX:</b> {error}",
        "gkeys_status": (
            "🔑 <b>Статус ключей по провайдерам:</b>\n"
            "{entries}\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>Ключи на кулдауне не учитываются как активные.</i>"
        ),
    }

    strings_jp = {
        "name": "GeminiNexus",
        "cfg_api_key_doc": "Google GeminiのAPIキー（カンマ区切り）。これらはログには表示されません。",
        "cfg_model_name_doc": "使用するGeminiのモデル名。",
        "cfg_buttons_doc": "インタラクティブなボタン操作を有効にする。",
        "cfg_system_instruction_doc": "Geminiのシステムプロンプト（AIへの役割指示）。",
        "cfg_max_history_length_doc": "会話履歴の最大保持数（「質問と回答」のペア数。0で無制限）。",
        "cfg_timezone_doc": "タイムゾーン設定。一覧: https://en.wikipedia.org/wiki/List_of_tz_database_time_zones",
        "cfg_proxy_doc": "地域制限回避用のプロキシ。形式: http://user:pass@host:port",
        "cfg_impersonation_prompt_doc": "自動応答（なりきり）モードのプロンプト。{my_name} と {chat_history} が自動置換されます。",
        "cfg_impersonation_history_limit_doc": "自動応答時にAIに読ませる直近のメッセージ数。",
        "cfg_impersonation_reply_chance_doc": "gautoモードでの返信確率（0.0〜1.0）。例: 0.2 = 20%の確率で返信。",
        "cfg_temperature_doc": "生成の温度（創造性）。0.0〜2.0。デフォルトは1.0。",
        "cfg_google_search_doc": "Google検索（Grounding）を有効にし、最新情報を反映させる。",
        "cfg_global_memory_doc": "全チャットで共有される「グローバルメモリ」を有効にする。",
        "cfg_inline_pagination_doc": "長い回答をインラインボタン（ページ送り）で表示する。",
        "cfg_auto_model_doc": "プロバイダー、メディア、タスク内容に合わせてモデルを自動選択する。",
        "cfg_model_profile_doc": "モデル選択プロファイル: auto/balanced/fast/reasoning/coding/vision/manual。",
        "cfg_image_model_doc": "画像生成用モデル (例: gemini-3.1-flash-image)。",
        "cfg_report_as_file_doc": "キーのレポート(.ggen skey)をテキストではなくファイルとして送信する。",
        "no_api_key": (
            '❗️ <b>APIキーが設定されていません。</b>\n'
            '<a href="https://aistudio.google.com/app/apikey">こちら</a>から取得できます。\n'
            '<b>設定コマンド:</b> <code>.cfg gemini api_key</code>\n'
            'OpenRouterも利用可能です: <code>.cfg gemini provider</code>\n'
            'ℹ️ OpenRouterキーは<a href="https://openrouter.ai/settings/keys">こちら</a>'
        ),
        "invalid_api_key": '❗️ <b>APIキーが無効です。</b>\n<a href="https://aistudio.google.com/app/apikey">Google AI Studio</a>から正しくコピーされているか、APIが有効化されているか確認してください。',
        "all_keys_exhausted": "❗️ <b>登録された全APIキー ({}) の割り当て（クォータ）が上限に達しました。</b>\n時間を置くか、新しいキーを追加してください: <code>.cfg gemini api_key</code>",
        "no_prompt_or_media": "⚠️ <i>テキストを入力するか、メディア（画像/ファイル）にリプライしてください。</i>",
        "processing": '<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji> <b>処理中...</b>',
        "api_error": "❗️ <b>Google Gemini API エラー:</b>\n<code>{}</code>",
        "api_timeout": f"❗️ <b>APIタイムアウト ({GEMINI_TIMEOUT}秒)。応答がありませんでした。</b>",
        "blocked_error": "🚫 <b>リクエストまたは回答がブロックされました（安全フィルターなど）。</b>\n<code>{}</code>",
        "generic_error": "❗️ <b>エラー:</b>\n<code>{}</code>",
        "question_prefix": "💬 <b>リクエスト:</b>",
        "response_prefix": '<tg-emoji emoji-id="5330529399064266580">✨</tg-emoji> <b>Gemini:</b>',
        "unsupported_media_type": "⚠️ <b>このメディア形式 ({}) はサポートされていません。</b>",
        "memory_status": "🧠 [ {}/{} ]",
        "memory_status_unlimited": "🧠 [ {}/∞ ]",
        "memory_status_global": "🧠 [ 🌍 GLOBAL/{} ]",
        "memory_cleared": "🧹 <b>このチャットの記憶（メモリ）を消去しました。</b>",
        "memory_cleared_gauto": "🧹 <b>このチャットの自動応答（gauto）メモリを消去しました。</b>",
        "memory_cleared_global": "🧹 <b>グローバルメモリ（共有記憶）を消去しました。</b>",
        "no_memory_to_clear": "ℹ️ <b>このチャットに履歴はありません。</b>",
        "no_gauto_memory_to_clear": "ℹ️ <b>このチャットに自動応答の履歴はありません。</b>",
        "memory_chats_title": "🧠 <b>記憶が有効なチャット一覧 ({}):</b>",
        "memory_chat_line": "  • {} (<code>{}</code>)",
        "no_memory_found": "ℹ️ Geminiのメモリは空です。",
        "media_reply_placeholder": "[メディアへのリプライ]",
        "no_text_query": "[テキストなしのリクエスト]",
        "btn_clear": "🧹 記憶消去",
        "btn_regenerate": "🔄 再生成",
        "no_last_request": "再生成元のリクエストが見つかりません。",
        "memory_fully_cleared": "🧹 <b>Geminiの全メモリを完全消去しました（計 {} チャット）。</b>",
        "gauto_memory_fully_cleared": "🧹 <b>gautoの全メモリを完全消去しました（計 {} チャット）。</b>",
        "no_memory_to_fully_clear": "ℹ️ <b>Geminiのメモリは既に空です。</b>",
        "no_gauto_memory_to_fully_clear": "ℹ️ <b>gautoのメモリは既に空です。</b>",
        "response_too_long": "回答が長すぎるため、ファイルとして送信しました。",
        "auto_mode_on": "🎭 <b>このチャットで自動応答モードを有効にしました。</b>\n約 {}% の確率で反応します。",
        "auto_mode_off": "🎭 <b>このチャットの自動応答モードを無効にしました。</b>",
        "auto_mode_chats_title": "🎭 <b>自動応答が有効なチャット一覧 ({}):</b>",
        "no_auto_mode_chats": "ℹ️ 自動応答が有効なチャットはありません。",
        "auto_mode_usage": "ℹ️ <b>使い方:</b> <code>.gcfg auto on/off</code> または <code>.gcfg auto [ID/ユーザー名] [on/off]</code>",
        "gauto_chat_not_found": "🚫 <b>チャットが見つかりません:</b> <code>{}</code>",
        "gauto_state_updated": "🎭 <b>チャット {} の自動応答を {} しました。</b>",
        "gauto_enabled": "有効化",
        "gauto_disabled": "無効化",
        "gch_usage": "ℹ️ <b>使い方:</b>\n<code>.ggen ch <件数> <質問></code>\n<code>.ggen ch <チャットID> <件数> <質問></code>",
        "gch_processing": '<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji> <b>直近 {} 件のメッセージを分析中...</b>',
        "gch_result_caption": "直近 {} 件の分析結果",
        "gch_result_caption_from_chat": "チャット <b>{}</b> の直近 {} 件の分析結果",
        "gch_invalid_args": "❗️ <b>引数が正しくありません。</b>\n{}",
        "gch_chat_error": "❗️ <b>チャットへのアクセスに失敗しました</b> <code>{}</code>: <i>{}</i>",
        "gprofile_usage": "ℹ️ <b>使い方:</b> <code>.gcfg profile [auto|balanced|fast|reasoning|coding|vision|manual]</code>",
        "gprofile_set": "✅ <b>モデルプロファイル:</b> <code>{}</code>\n🧠 <b>現在のプロバイダー:</b> <code>{}</code>",
        "gme_chat_not_found": "🚫 <b>エクスポート対象のチャットが見つかりません:</b> <code>{}</code>",
        "gme_sent_to_saved": "💾 履歴を「保存用メッセージ」にエクスポートしました。",
        "new_sdk_missing": "⚠️ <b>検索 (Grounding) 機能には google-genai ライブラリが必要です。</b>\nインストールしてください: <code>pip install google-genai</code>",
        "gprompt_usage": "ℹ️ <b>使い方:</b>\n<code>.gmem prompt <テキスト/プリセット></code> - プロンプトを設定。\n<code>.gmem prompt -c</code> - 消去。\n<code>.gmem presets</code> - プリセット一覧。",
        "gprompt_updated": "✅ <b>システムプロンプトを更新しました！</b>\n長さ: {} 文字",
        "gprompt_cleared": "🗑 <b>システムプロンプトを消去しました。</b>",
        "gprompt_current": "📝 <b>現在のシステムプロンプト:</b>",
        "gprompt_file_error": "❗️ <b>ファイル読込エラー:</b> {}",
        "gprompt_file_too_big": "❗️ <b>ファイルが大きすぎます</b> (上限 1MB)。",
        "gprompt_not_text": "❗️ テキストファイル(.txt)ではないようです。",
        "gpresets_usage": (
            "ℹ️ <b>プリセット管理:</b>\n"
            "• <code>.gmem presets save [名前] テキスト</code> - 保存 (名前にスペースを含む場合は[ ]で囲む)。\n"
            "• <code>.gmem presets load 1</code> または <code>名前</code> - 番号か名前で読込。\n"
            "• <code>.gmem presets del 1</code> または <code>名前</code> - 削除。\n"
            "• <code>.gmem presets list</code> - 一覧表示。"
        ),
        "gpreset_loaded": "✅ <b>プリセットを適用しました:</b> [<code>{}</code>]\n長さ: {} 文字",
        "gpreset_saved": "💾 <b>プリセットを保存しました！</b>\n🏷 <b>名前:</b> {}\n№ <b>番号:</b> {}",
        "gpreset_deleted": "🗑 <b>プリセットを削除しました:</b> {}",
        "gpreset_not_found": "🚫 その名前または番号のプリセットは見つかりません。",
        "gpreset_list_head": "📋 <b>保存済みプリセット:</b>\n",
        "gpreset_empty": "📂 プリセットはありません。",
        "model_catalog_empty": "⚠️ モデルリストを取得できませんでした。",
        "model_catalog_error": "❗️ リスト取得エラー: {}",
        "gres_usage": "ℹ️ <b>使い方:</b> <code>.gmem reset [global/auto]</code>\n• 引数なし: 全チャットの全メモリを削除。\n• global: グローバルメモリのみ削除。\n• auto: gautoデータベースを全削除。",
        "gres_global_cleared": "🧹 <b>グローバルメモリ (Global Memory) を完全削除しました。</b>",
        "gres_no_global": "ℹ️ <b>グローバルメモリ (Global Memory) は既に空です。</b>",
        "gclear_usage": "ℹ️ <b>使い方:</b> <code>.gmem clear [global/auto]</code>",
        "gimg_process": '<tg-emoji emoji-id="5330529399064266580">✨</tg-emoji> <b>生成中...</b>\n🧠 <i>モデル: {model}</i>',
        "gimg_no_args": "🎨 <b>プロンプト（指示）を入力してください。</b>\n例: <code>.ggen img 宇宙にいる猫</code>",
        "gimg_success": "🖼 <b>完了！</b>\n🔮 <b>プロンプト:</b> <code>{prompt}</code>",
        "gimg_error": "❗️ <b>エラー:</b>\n<code>{error}</code>",
        "no_api_key_Openrouter": '❗️ <b>OpenRouterのAPIキーが設定されていません。</b>\nキーは<a href="https://openrouter.ai/settings/keys">こちら</a>で取得できます。\n<b>設定コマンド:</b> <code>.cfg gemini Openrouter_api_key</code>',
        "invalid_api_key_Openrouter": '❗️ <b>OpenRouter APIキーが無効です。</b>\n<a href="https://openrouter.ai/settings/keys">ダッシュボード</a>から正しくコピーされているか確認してください。',
        "gskey_status_cache": "📊 <b>現在のステータス (キャッシュ):</b>",
        "gskey_premium": "💎 <b>プレミアム:</b> {}",
        "gskey_free": "👻 <b>無料 (Free):</b> {}",
        "gskey_total_active": "🔑 <b>有効キー総数:</b> {}",

        "gskey_scan_title": "📊 <b>Geminiキー スキャンレポート</b>",
        "gskey_scan_total": "🔑 <b>合計:</b> {}",
        "gskey_scan_paid": "💎 <b>有料 (有効):</b> {}",
        "gskey_scan_free": "👻 <b>無料 (制限あり):</b> {}",
        "gskey_scan_dead": "🗑 <b>無効 (Dead):</b> {}",
        "gskey_scan_active_list": "💎 <b>有効なキー ({}):</b>",
        "gskey_scan_free_list": "👻 <b>無料/制限付きキー ({}):</b>",
        "gskey_scan_dead_list": "🗑 <b>無効なキー ({}):</b>",
        "gskey_scan_short_report": (
            "✅ <b>スキャン完了。</b>\n"
            "🔑 <b>合計:</b> {total}\n"
            "💎 <b>有料:</b> {paid}\n"
            "👻 <b>無料:</b> {free}\n"
            "🗑 <b>無効:</b> {dead}"
        ),

    }

    TEXT_MIME_TYPES = {
        "text/plain", "text/markdown", "text/html", "text/css", "text/csv",
        "application/json", "application/xml", "application/x-python", "text/x-python",
        "application/javascript", "application/x-sh",
    }

    RANDOM_REACTIONS = (
        "👍", "❤️", "🔥", "🎉", "👏", "😁", "🤔", "😢", "😱",
        "🤯", "👀", "🤝", "💯", "✨", "🥰", "😎", "🙌", "💪",
    )

    CORE_PROVIDER_ORDER = (
        "google",
        "openai",
        "deepseek",
        "openrouter",
        "huggingface",
        "anthropic",
    )

    EXTRA_PROVIDER_ORDER = ("qwen", "perplexity", "groq", "xai", "nvidia", "cohere", "custom", "orchestrator")

    CLI_BOOTSTRAP_SPECS = {
        "agy": {
            "binary_name": "agy",
            "npm_package": "",
            "user_config_dir": ".gemini/antigravity-cli",
            "env_prefix": "AGY_",
            "verify_pattern": "agy",
            "path_cfg": "agy_path",
            "is_node_based": False,
        },
        "claude_code": {
            "binary_name": "claude",
            "npm_package": "@anthropic-ai/claude-code@latest",
            "user_config_dir": ".claude",
            "env_prefix": "CLAUDE_",
            "verify_pattern": "claude",
            "path_cfg": "claude_code_path",
            "is_node_based": True,
        },
        "opencode": {
            "binary_name": "opencode",
            "npm_package": "opencode-ai@latest",
            "user_config_dir": ".config/opencode",
            "env_prefix": "OPENCODE_",
            "verify_pattern": "opencode",
            "path_cfg": "opencode_path",
            "is_node_based": True,
        },
        "codex": {
            "binary_name": "codex",
            "npm_package": "@openai/codex@latest",
            "user_config_dir": ".codex",
            "env_prefix": "CODEX_",
            "verify_pattern": "codex",
            "path_cfg": "codex_path",
            "is_node_based": True,
        },
        "gh_copilot": {
            "binary_name": "copilot",
            "npm_package": "@github/copilot@latest",
            "user_config_dir": ".copilot",
            "env_prefix": "COPILOT_",
            "verify_pattern": "copilot",
            "path_cfg": "gh_copilot_path",
            "is_node_based": True,
        },
        "qwen_cli": {
            "binary_name": "qwen",
            "npm_package": "@qwen-code/qwen-code@latest",
            "user_config_dir": ".qwen",
            "env_prefix": "QWEN_CODE_",
            "verify_pattern": "Qwen Code",
            "path_cfg": "qwen_cli_path",
            "is_node_based": True,
        },
    }

    _RESOURCE_PROFILES = {
        "off": {
            "pre_cleanup": False,
            "force_lean": False,
            "heap_mb": None,
            "minimal_runtime_settings": False,
        },
        "medium": {
            "pre_cleanup": True,
            "force_lean": True,
            "heap_mb": 384,
            "minimal_runtime_settings": True,
        },
        "max": {
            "pre_cleanup": True,
            "force_lean": True,
            "heap_mb": 768,
            "minimal_runtime_settings": True,
        },
    }

    PROVIDER_SPECS = {
        "google": {
            "label": "Gemini",
            "default_model": "gemini-3-flash-preview",
            "base_url": "",
            "docs_url": "https://ai.google.dev/gemini-api/docs/models",
            "model_prefixes": ("gemini", "imagen", "lyria", "veo"),
            "capabilities": ("text", "vision", "audio", "video", "pdf", "tools", "search", "structured", "thinking", "maps"),
            "profiles": {
                "balanced": "gemini-3-flash-preview",
                "fast": "gemini-3.1-flash-lite-preview",
                "reasoning": "gemini-3.1-pro-preview",
                "coding": "gemini-3.1-pro-preview",
                "vision": "gemini-3.1-pro-preview",
                "research": "gemini-3.1-pro-preview",
            },
            "fallback_models": (
                "gemini-3.1-pro-preview",
                "gemini-3-flash-preview",
                "gemini-3.8-flash",
                "gemini-3.6-flash",
                "gemini-3.1-flash-lite-preview",
                "gemini-2.5-flash-lite",
                "gemini-3.1-flash-image",
                "gemini-3-pro-image",
                "gemini-2.5-flash-image",
                "gemini-3.1-flash-live-preview",
            ),
        },
        "agy": {
            "label": "Antigravity",
            "default_model": "gemini-3.8-flash-high",
            "base_url": "",
            "docs_url": "https://github.com/google-deepmind/antigravity",
            "model_prefixes": (
                "gemini-4",
                "carbon",
                "argon",
                "hydrogen",
                "orchestrator",
                "gemini-pro-orchestrator",
                "gemini-3.8",
                "gemini-3.7",
                "gemini-3.6",
                "gemini-3.1",
                "claude-opus-5",
                "claude-sonnet-5",
                "claude-sonnet-4-6",
                "claude-opus-4-6",
                "gpt-oss-120b",
                "agy",
            ),
            "capabilities": ("text", "vision", "tools", "coding", "reasoning", "cli"),
            "profiles": {
                "balanced": "gemini-4-hydrogen-medium",
                "fast": "gemini-3.8-flash-low",
                "reasoning": "gemini-4-hydrogen-high",
                "coding": "gemini-4-argon-high",
                "vision": "gemini-4-hydrogen-high",
                "research": "gemini-4-argon-high",
            },
            "fallback_models": (
                "gemini-4-neon-xhigh",
                "gemini-4-neon-high",
                "gemini-4-neon-medium",
                "gemini-4-neon-low",
                "gemini-4-carbon-high",
                "gemini-4-carbon-medium",
                "gemini-4-carbon-low",
                "gemini-pro-orchestrator",
                "gemini-pro-orchestrator-neon",
                "gemini-pro-orchestrator-argon",
                "gemini-4-argon-high",
                "gemini-4-argon-medium",
                "gemini-4-argon-low",
                "gemini-4-hydrogen-xhigh",
                "gemini-4-hydrogen-high",
                "gemini-4-hydrogen-medium",
                "gemini-4-hydrogen-low",
                "gemini-3.8-flash-high",
                "gemini-3.8-flash-medium",
                "gemini-3.8-flash-low",
                "claude-opus-5-5-high",
                "claude-opus-5-5-medium",
                "claude-opus-5-5-low",
                "claude-sonnet-5-5-high",
                "claude-sonnet-5-5-medium",
                "claude-sonnet-5-5-low",
                "gpt-oss-120b-medium",
            ),
        },
        "openai": {
            "label": "OpenAI",
            "default_model": "gpt-5.4",
            "base_url": "https://api.openai.com/v1",
            "base_url_config": "Openai_base_url",
            "docs_url": "https://developers.openai.com/api/docs/models",
            "model_prefixes": ("gpt", "o1", "o3", "o4", "omni"),
            "capabilities": ("text", "vision", "tools", "structured", "thinking"),
            "profiles": {
                "balanced": "gpt-5.4",
                "fast": "gpt-5.4-mini",
                "reasoning": "gpt-5.4",
                "coding": "gpt-5.4",
                "vision": "gpt-5.4",
            },
            "fallback_models": (
                "gpt-5.4",
                "gpt-5.4-mini",
                "gpt-5.4-nano",
                "gpt-5.2",
                "gpt-5.2-chat-latest",
                "gpt-4.1",
            ),
        },
        "deepseek": {
            "label": "DeepSeek",
            "default_model": "deepseek-v4-flash",
            "base_url": "https://api.deepseek.com/v1",
            "base_url_config": "Deepseek_base_url",
            "docs_url": "https://api-docs.deepseek.com/api/list-models",
            "model_prefixes": ("deepseek",),
            "capabilities": ("text", "tools", "structured", "thinking"),
            "profiles": {
                "balanced": "deepseek-v4-flash",
                "fast": "deepseek-v4-flash",
                "reasoning": "deepseek-v4-pro",
                "coding": "deepseek-v4-pro",
                "vision": "deepseek-v4-flash",
            },
            "fallback_models": (
                "deepseek-v4-flash",
                "deepseek-v4-pro",
                "deepseek-chat",
                "deepseek-reasoner",
            ),
        },
        "openrouter": {
            "label": "OpenRouter",
            "default_model": "google/gemini-3-flash-preview",
            "base_url": "https://openrouter.ai/api/v1",
            "base_url_config": "Openrouter_base_url",
            "docs_url": "https://openrouter.ai/docs/docs/overview/models",
            "model_prefixes": ("/",),
            "capabilities": ("text", "vision", "tools", "structured", "routing", "thinking"),
            "profiles": {
                "balanced": "google/gemini-3-flash-preview",
                "fast": "google/gemini-2.5-flash",
                "reasoning": "google/gemini-3.1-pro-preview",
                "coding": "anthropic/claude-sonnet-4",
                "vision": "google/gemini-3-flash-preview",
                "research": "google/gemini-3.1-pro-preview",
            },
            "fallback_models": (
                "google/gemini-3-flash-preview",
                "google/gemini-3.1-pro-preview",
                "google/gemini-2.5-flash",
                "google/gemini-2.5-pro",
                "anthropic/claude-sonnet-4",
                "openai/gpt-5.4",
                "deepseek/deepseek-v4-pro",
                "qwen/qwen3-coder-plus",
            ),
        },
        "huggingface": {
            "label": "HuggingFace",
            "default_model": "meta-llama/Llama-3.3-70B-Instruct",
            "base_url": "https://router.huggingface.co/v1",
            "base_url_config": "Huggingface_base_url",
            "docs_url": "https://huggingface.co/docs/inference-providers/tasks/chat-completion",
            "model_prefixes": ("meta-llama/", "qwen/", "deepseek", "mistral", "zai-org/", "openai/", "/"),
            "capabilities": ("text", "tools", "routing"),
            "profiles": {
                "balanced": "meta-llama/Llama-3.3-70B-Instruct",
                "fast": "meta-llama/Llama-3.3-70B-Instruct:fastest",
                "reasoning": "deepseek-ai/DeepSeek-R1:fastest",
                "coding": "Qwen/Qwen3-Coder-480B-A35B-Instruct:preferred",
                "vision": "zai-org/GLM-4.5V:preferred",
            },
            "fallback_models": (
                "meta-llama/Llama-3.3-70B-Instruct",
                "meta-llama/Llama-3.3-70B-Instruct:fastest",
                "Qwen/Qwen3-Coder-480B-A35B-Instruct:preferred",
                "Qwen/Qwen2.5-Coder-32B-Instruct:preferred",
                "deepseek-ai/DeepSeek-R1:fastest",
                "zai-org/GLM-4.5:preferred",
                "zai-org/GLM-4.5V:preferred",
            ),
        },
        "anthropic": {
            "label": "Anthropic",
            "default_model": "claude-sonnet-5-5",
            "base_url": "https://api.anthropic.com",
            "base_url_config": "Anthropic_base_url",
            "docs_url": "https://platform.claude.com/docs/claude/docs/models-overview",
            "model_prefixes": ("claude",),
            "capabilities": ("text", "vision", "tools", "thinking"),
            "profiles": {
                "balanced": "claude-sonnet-5-5",
                "fast": "claude-haiku-5-5",
                "reasoning": "claude-opus-5-5",
                "coding": "claude-opus-5-5",
                "vision": "claude-opus-5-5",
            },
            "fallback_models": (
                "claude-opus-5-5",
                "claude-sonnet-5-5",
                "claude-haiku-5-5",
                "claude-fable-5-2",
                "claude-opus-4-8",
                "claude-opus-4-7",
                "claude-sonnet-4-6",
                "claude-haiku-4-5",
            ),
        },
        "qwen": {
            "label": "Qwen",
            "default_model": "qwen-plus",
            "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "base_url_config": "Qwen_base_url",
            "docs_url": "https://www.alibabacloud.com/help/en/model-studio/compatibility-of-openai-with-dashscope",
            "model_prefixes": ("qwen", "qwq"),
            "capabilities": ("text", "vision", "tools", "structured", "thinking"),
            "profiles": {
                "balanced": "qwen-plus",
                "fast": "qwen-flash",
                "reasoning": "qwq-plus",
                "coding": "qwen3-coder-plus",
                "vision": "qwen-vl-plus",
            },
            "fallback_models": (
                "qwen-plus",
                "qwen-plus-latest",
                "qwen-flash",
                "qwen3.5-plus",
                "qwen3.5-flash",
                "qwen3-max",
                "qwen3-coder-plus",
                "qwen3-coder-flash",
                "qwq-plus",
                "qwen-vl-plus",
                "qwen-omni-turbo",
            ),
        },
        "perplexity": {
            "label": "Perplexity",
            "default_model": "sonar-pro",
            "base_url": "https://api.perplexity.ai",
            "base_url_config": "Perplexity_base_url",
            "docs_url": "https://docs.perplexity.ai",
            "model_prefixes": ("sonar", "r1-", "llama-3"),
            "capabilities": ("text", "vision", "tools", "web_search"),
            "profiles": {
                "balanced": "sonar-pro",
                "fast": "sonar",
                "reasoning": "sonar-reasoning-pro",
                "coding": "sonar-pro",
                "research": "sonar-deep-research",
            },
            "fallback_models": (
                "sonar-pro",
                "sonar",
                "sonar-reasoning",
                "sonar-reasoning-pro",
            ),
        },
        "groq": {
            "label": "Groq",
            "default_model": "openai/gpt-oss-120b",
            "base_url": "https://api.groq.com/openai/v1",
            "base_url_config": "Groq_base_url",
            "docs_url": "https://console.groq.com/docs/openai",
            "model_prefixes": ("gpt-oss", "llama", "qwen", "minimax", "gemma", "mistral", "mixtral", "deepseek", "moonshotai"),
            "capabilities": ("text", "vision", "tools", "structured"),
            "profiles": {
                "balanced": "openai/gpt-oss-120b",
                "fast": "openai/gpt-oss-20b",
                "reasoning": "openai/gpt-oss-120b",
                "coding": "openai/gpt-oss-120b",
                "vision": "qwen/qwen3.8-27b",
            },
            "fallback_models": (
                "openai/gpt-oss-120b",
                "openai/gpt-oss-20b",
                "qwen/qwen3.8-27b",
                "minimaxai/minimax-m2.7",
            ),
        },
        "xai": {
            "label": "xAI (Grok)",
            "default_model": "grok-3-mini",
            "base_url": "https://api.x.ai/v1",
            "base_url_config": "Xai_base_url",
            "docs_url": "https://docs.x.ai/docs",
            "model_prefixes": ("grok",),
            "capabilities": ("text", "vision", "tools", "structured", "thinking"),
            "profiles": {
                "balanced": "grok-3",
                "fast": "grok-3-mini",
                "reasoning": "grok-3-mini-fast",
                "coding": "grok-3",
                "vision": "grok-2-vision-1212",
            },
            "fallback_models": (
                "grok-3",
                "grok-3-mini",
                "grok-2-1212",
                "grok-2-vision-1212",
            ),
        },
        "nvidia": {
            "label": "NVIDIA",
            "default_model": "nvidia/llama-3.3-nemotron-super-49b-v1.5",
            "base_url": "https://integrate.api.nvidia.com/v1",
            "base_url_config": "Nvidia_base_url",
            "docs_url": "https://build.nvidia.com/explore/discover",
            "model_prefixes": ("nvidia/", "meta/", "microsoft/", "black-forest-labs/", "qwen/", "deepseek-ai/"),
            "capabilities": ("text", "vision", "image_gen", "3d", "tools"),
            "profiles": {
                "balanced": "nvidia/llama-3.3-nemotron-super-49b-v1.5",
                "fast": "meta/llama-3.1-8b-instruct",
                "reasoning": "deepseek-ai/deepseek-r1",
                "coding": "qwen/qwen2.5-coder-32b-instruct",
                "vision": "nvidia/llama-3.3-nemotron-super-49b-v1.5",
            },
            "fallback_models": (
                "nvidia/llama-3.3-nemotron-super-49b-v1.5",
                "meta/llama-3.1-8b-instruct",
                "meta/llama-3.1-70b-instruct",
                "qwen/qwen2.5-coder-32b-instruct",
            ),
        },
        "cohere": {
            "label": "Cohere",
            "default_model": "command-r-plus",
            "base_url": "https://api.cohere.ai/compatibility/v1",
            "base_url_config": "Cohere_base_url",
            "docs_url": "https://docs.cohere.com/reference/about",
            "model_prefixes": ("command", "c4ai"),
            "capabilities": ("text", "tools", "structured"),
            "profiles": {
                "balanced": "command-r-plus",
                "fast": "command-r",
                "reasoning": "command-r-plus",
                "coding": "command-r-plus",
            },
            "fallback_models": (
                "command-r-plus",
                "command-r",
                "command-r-plus-08-2024",
                "command-r-08-2024",
            ),
        },
        "custom": {
            "label": "Custom",
            "default_model": "",
            "base_url": "",
            "base_url_config": "Custom_base_url",
            "docs_url": "",
            "model_prefixes": ("/",),
            "capabilities": ("text", "vision", "tools", "structured"),
            "profiles": {},
            "fallback_models": (),
        },
        "orchestrator": {
            "label": "🎭 Orchestrator",
            "default_model": "council",
            "capabilities": ("text", "tools", "reasoning", "coding"),
            "profiles": {
                "balanced": "council",
                "fast": "council",
                "reasoning": "delegate",
                "coding": "pipeline",
                "vision": "council",
            },
            "fallback_models": ("council", "pipeline", "delegate"),
        },
        "claude_code": {
            "label": "Claude Code",
            "default_model": "sonnet",
            "docs_url": "https://docs.claude.com/en/docs/claude-code/model-config",
            "model_prefixes": ("claude", "sonnet", "opus", "haiku", "fable", "opusplan", "best"),
            "capabilities": ("text", "vision", "tools", "thinking", "coding"),
            "profiles": {
                "balanced": "sonnet",
                "fast": "haiku",
                "reasoning": "opus",
                "coding": "opus",
                "vision": "sonnet",
            },
            "fallback_models": (
                "sonnet",
                "opus",
                "haiku",
                "fable",
                "opusplan",
                "sonnet[1m]",
                "opus[1m]",
                "claude-opus-5-5",
                "claude-sonnet-5-5",
                "claude-haiku-5-5",
                "claude-fable-5-2",
            ),
        },
    }

    _CLI_MODEL_SPECS = {
        "codex": {
            "label": "Codex (OpenAI)",
            "default_model": "",
            "docs_url": "https://developers.openai.com/codex/models",
            "model_prefixes": ("gpt", "o1", "o3", "o4", "codex"),
            "fallback_models": (
                "gpt-6.1-sol", "gpt-6-astra", "gpt-6-sol", "gpt-6-luna",
                "gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna", "gpt-5.5",
            ),
        },
        "opencode": {
            "label": "OpenCode",
            "default_model": "opencode/big-pickle",
            "model_prefixes": ("/",),
            "fallback_models": (
                "opencode/big-pickle",
                "opencode/deepseek-v4.1-flash-free",
                "opencode/glm-5.3-flash-free",
                "opencode/mimo-v2.6-flash-free",
                "opencode/nemotron-3.5-super-vl-free",
                "deepseek/deepseek-v4-pro",
                "deepseek/deepseek-v4-flash",
                "zai/glm-5.3",
                "zai-coding-plan/glm-5.3",
                "zhipuai/glm-5.3",
            ),
        },
        "gh_copilot": {
            "label": "GitHub Copilot",
            "default_model": "",
            "model_prefixes": ("gpt", "claude", "gemini", "o3", "o4", "grok"),
            "fallback_models": ("gpt-4.1",),
        },
        "qwen_cli": {
            "label": "Qwen Code",
            "default_model": "",
            "model_prefixes": ("qwen",),
            "fallback_models": ("qwen3-coder-plus", "qwen3-coder-flash"),
        },
    }
    PROVIDER_SPECS.update(_CLI_MODEL_SPECS)

    CLI_EFFORT_CHOICES = {
        "agy": ("default", "low", "medium", "high", "xhigh", "max"),
        "claude_code": ("default", "low", "medium", "high", "xhigh", "max"),
        "codex": ("default", "minimal", "low", "medium", "high", "xhigh", "max"),
        "opencode": ("default", "minimal", "low", "medium", "high", "max"),
    }

    CLI_MODEL_KEYS = {
        "agy": "agy_model",
        "claude_code": "claude_code_model",
        "opencode": "opencode_model",
        "codex": "codex_model",
        "gh_copilot": "gh_copilot_model",
        "qwen_cli": "qwen_cli_model",
    }

    def __init__(self):
        self._MCP_IPC_SOCKET_PATH = _default_mcp_ipc_socket_path()
        self._mcp_ipc_server = None
        self._mcp_ipc_legacy_server = None
        self.config = _build_module_config(
            _ConfigCategory(
                "providers",
                loader.ConfigValue(
                    "provider", "google",
                    "Провайдер: 'google', 'agy', 'openai', 'deepseek', 'openrouter', 'huggingface', 'anthropic', 'qwen', 'claude_code', 'opencode', 'codex', 'gh_copilot', 'qwen_cli', 'nvidia', 'cohere', 'custom', 'orchestrator'.",
                    validator=loader.validators.Choice([
                        "google",
                        "agy",
                        "openai",
                        "deepseek",
                        "openrouter",
                        "huggingface",
                        "anthropic",
                        "chatgpt",
                        "qwen",
                        "claude_code",
                        "opencode",
                        "codex",
                        "gh_copilot",
                        "qwen_cli",
                        "perplexity",
                        "groq",
                        "xai",
                        "grok",
                        "nvidia",
                        "cohere",
                        "custom",
                        "orchestrator",
                    ])
                ),
                loader.ConfigValue("api_key", "", self.strings["cfg_api_key_doc"], validator=loader.validators.Hidden()),
                loader.ConfigValue("Openrouter_api_key", "", "API Key от OpenRouter.", validator=loader.validators.Hidden()),
                loader.ConfigValue("Openai_api_key", "", "API Key от OpenAI.", validator=loader.validators.Hidden()),
                loader.ConfigValue("Deepseek_api_key", "", "API Key от DeepSeek.", validator=loader.validators.Hidden()),
                loader.ConfigValue("Huggingface_api_key", "", "API Key от HuggingFace.", validator=loader.validators.Hidden()),
                loader.ConfigValue("Anthropic_api_key", "", "API Key от Anthropic.", validator=loader.validators.Hidden()),
                loader.ConfigValue("Chatgpt_api_key", "", "API Key от ChatGPT.", validator=loader.validators.Hidden()),
                loader.ConfigValue("Qwen_api_key", "", "API Key от Qwen.", validator=loader.validators.Hidden()),
                loader.ConfigValue("Perplexity_api_key", "", "API ключ Perplexity (sonar-pro, sonar-reasoning и др.). Получить: https://www.perplexity.ai/settings/api", validator=loader.validators.Hidden()),
                loader.ConfigValue("Groq_api_key", "", "API ключ Groq (llama3, gemma, mixtral и др. - ultrafast inference). Получить: https://console.groq.com/keys", validator=loader.validators.Hidden()),
                loader.ConfigValue("Xai_api_key", "", "API ключ xAI / Grok (grok-3, grok-3-mini и др.). Получить: https://console.x.ai/", validator=loader.validators.Hidden()),
                loader.ConfigValue("Nvidia_api_key", "", "API ключ NVIDIA (FLUX, TRELLIS 3D, Llama Nemotron). Получить: https://build.nvidia.com/explore/discover", validator=loader.validators.Hidden()),
                loader.ConfigValue("Zhipu_api_key", "", "API ключ Z.AI / Zhipu (GLM) - для OpenCode (модели zai/…, zhipuai/…). Получить: https://z.ai/manage-apikey/apikey-list", validator=loader.validators.Hidden()),
                loader.ConfigValue("Cohere_api_key", "", "API ключ Cohere (Command R+, Aya и др.). Получить: https://dashboard.cohere.com/api-keys", validator=loader.validators.Hidden()),
                loader.ConfigValue("Custom_api_key", "", "API ключ для Custom OpenAI-совместимого провайдера.", validator=loader.validators.Hidden()),
                loader.ConfigValue(
                    "base_urls", "",
                    "Свои base URL провайдеров через «;»: groq=https://…; openai=https://…. "
                    "Ключи: openai, openrouter, deepseek, huggingface, anthropic, qwen, perplexity, groq, xai, nvidia, cohere. "
                    "Пусто = официальные адреса.",
                    validator=loader.validators.String(),
                ),
                loader.ConfigValue("Custom_base_url", "", "Base URL для Custom OpenAI-совместимого провайдера.", validator=loader.validators.String()),
                loader.ConfigValue(
                    "Custom_bridge", False,
                    "Давать Custom-модели Telegram-инструменты (мост, eval). Выключено: чужой сервер видит только переписку. Включай для своего сервера (Ollama, vLLM, свой прокси).",
                    validator=loader.validators.Boolean(),
                ),
                doc="Выбор текстового провайдера, API-ключи и base URL для всех поддерживаемых бэкендов.",
            ),
            _ConfigCategory(
                "cli_backends",
                loader.ConfigValue(
                    "cli_paths", "",
                    "Пути к CLI, если не стандартные (через «;»): agy=…; claude_code=…; opencode=…; codex=…; gh_copilot=…; qwen_cli=…. "
                    "Пусто = agy из GeminiNexus, claude, opencode, codex, copilot, qwen.",
                    validator=loader.validators.String(),
                ),
                loader.ConfigValue(
                    "cli_models", "",
                    "Модели CLI (через «;»): claude_code=opus; codex=…; opencode=…; agy=…; gh_copilot=…; qwen_cli=…. "
                    "Пусто = по умолчанию (claude_code=sonnet, gh_copilot=gpt-4.1, у остальных - модель самого CLI).",
                    validator=loader.validators.String(),
                ),
                loader.ConfigValue(
                    "cli_effort", "",
                    "Reasoning effort CLI (через «;»): agy=high; codex=medium. "
                    "agy / claude_code: low|medium|high|xhigh|max; codex: minimal|low|medium|high|xhigh; "
                    "opencode: minimal|low|medium|high|max. Пусто = default.",
                    validator=loader.validators.String(),
                ),
                loader.ConfigValue(
                    "cli_isolation", True,
                    "Физически закрыть CLI-агентам (agy, Claude, Codex…) папки Heroku (сессия, ключи, база) и ~/.ssh - "
                    "через Landlock ядра Linux, даже в YOLO. Касается только самих агентов; бот и терминал не затронуты.",
                    validator=loader.validators.Boolean(),
                ),
                loader.ConfigValue(
                    "cli_cage", False,
                    "Клетка для CLI-агентов (Claude Code, Codex, OpenCode, Copilot, Qwen): та же песочница, что у agy. "
                    "Домашняя папка скрыта, система только для чтения, /run пуст. Агент видит свою рабочую папку "
                    "(не папку бота), свой вход и файлы моста. Строже Landlock; после включения сделайте один "
                    "запрос на каждый CLI.",
                    validator=loader.validators.Boolean(),
                ),
                loader.ConfigValue(
                    "agy_cleanup", False,
                    "Раз в сутки удалять диалоги Antigravity, которых не трогали 7 дней, вместе с копиями присланных "
                    "ему видео и картинок. Диалоги, за которыми закреплены чаты, остаются.",
                    validator=loader.validators.Boolean(),
                ),
                loader.ConfigValue(
                    "cli_yolo", ["agy"],
                    "CLI с авто-подтверждением действий (yolo: --dangerously-skip-permissions / --full-auto).",
                    validator=_gnx_multichoice(_GNX_CLI_NAMES),
                ),
                loader.ConfigValue(
                    "cli_api_auth", [],
                    "CLI, которые входят по API-ключам вместо подписки из .gsubs: agy - Google-ключи из api_key "
                    "(GEMINI_API_KEY, ротация); claude_code - ключи Anthropic; codex - ключи OpenAI.",
                    validator=_gnx_multichoice(_GNX_API_AUTH_CLIS),
                ),
                loader.ConfigValue("cli_workdir", str(gnx_paths.heroku_root()) if gnx_paths else os.getcwd(), "Рабочая директория CLI (путь)."),
                loader.ConfigValue(
                    "cli_workdirs", "",
                    "Свои рабочие директории отдельных CLI (через «;»): codex=/path; agy=/path. Пусто = cli_workdir.",
                    validator=loader.validators.String(),
                ),
                loader.ConfigValue(
                    "cli_workdir_strict",
                    True,
                    "Запрещать CLI выходить за пределы cli_workdir (защита от path traversal в ответах LLM).",
                    validator=loader.validators.Boolean(),
                ),
                loader.ConfigValue(
                    "cli_system_prompts", "",
                    "Свои системные промпты CLI блоками: строка [agy] (или [claude_code], [codex], [opencode], "
                    "[gh_copilot], [qwen_cli]), под ней текст. Пусто = общий system_instruction.",
                    validator=loader.validators.String(),
                ),
                loader.ConfigValue("claude_code_web_search", True, "Разрешить web search в Claude Code.", validator=loader.validators.Boolean()),
                loader.ConfigValue("claude_code_mcp", True, "Подключать Telegram-мост к Claude Code нативно (MCP telegram-bridge).", validator=loader.validators.Boolean()),
                loader.ConfigValue("request_timeout", 520, self.strings["cfg_request_timeout_doc"], validator=loader.validators.Integer(minimum=30, maximum=3600)),
                doc="Настройки CLI-провайдеров (Antigravity, Claude Code, OpenCode, Codex, GH Copilot, Qwen Code): вход, пути, модели, yolo, web search, thinking, system prompt.",
            ),
            _ConfigCategory(
                "generation",
                loader.ConfigValue("model_name", "gemini-3-flash-preview", self.strings["cfg_model_name_doc"]),
                loader.ConfigValue("auto_model", False, self.strings["cfg_auto_model_doc"], validator=loader.validators.Boolean()),
                loader.ConfigValue("model_profile", "manual", self.strings["cfg_model_profile_doc"], validator=loader.validators.Choice(list(MODEL_PROFILE_CHOICES))),
                loader.ConfigValue("resource_profile", "medium",
                    "Профиль ресурсов запроса: off (быстро/мало токенов) / medium / max (много токенов).",
                    validator=loader.validators.Choice(["off", "medium", "max"])),
                loader.ConfigValue("temperature", 1.0, self.strings["cfg_temperature_doc"], validator=loader.validators.Float(minimum=0.0, maximum=2.0)),
                loader.ConfigValue("generation_retries", 1, "Сколько раз ретраить генерацию при временных ошибках.", validator=loader.validators.Integer(minimum=0, maximum=5)),
                loader.ConfigValue("streaming", True, "Включить streaming по умолчанию для всех `.g` запросов.", validator=loader.validators.Boolean()),
                loader.ConfigValue(
                    "response_show", ["timing", "tokens", "thinking", "sources", "agent_log"],
                    "Что показывать в ответе: timing - время; tokens - токены; thinking - thinking-статус в live; "
                    "thought_summaries - сводки размышлений Gemini; sources - источники grounding; "
                    "agent_log - Agent Log; agent_commands - shell-команды агента (CLI).",
                    validator=_gnx_multichoice(_GNX_SHOW_ITEMS.values()),
                ),
                doc="Базовые параметры текстовой генерации, профили моделей, streaming и отображение метрик ответа.",
            ),
            _ConfigCategory(
                "gemini_tools",
                loader.ConfigValue(
                    "google_tools", ["url_context"],
                    "Инструменты Gemini: search - Google Search grounding; url_context - чтение ссылок из запроса; "
                    "code_execution - выполнение кода; maps - Google Maps grounding.",
                    validator=_gnx_multichoice(_GNX_GOOGLE_TOOL_ITEMS.values()),
                ),
                loader.ConfigValue(
                    "transcribe", ["whisper"],
                    "Расшифровка речи для моделей, которые не слышат звук (Claude Code, Codex, OpenAI…; Gemini и agy на Gemini слушают сами): "
                    "whisper - локальный whisper.cpp, если установлен; gemini_api - через Gemini API "
                    "(gemini-3.5-flash-lite, нужен ключ: aistudio.google.com/apikey; звук уходит в Google).",
                    validator=_gnx_multichoice(["whisper", "gemini_api"]),
                ),
                loader.ConfigValue("thinking_effort", "default", self.strings["cfg_thinking_effort_doc"], validator=loader.validators.Choice(list(GEMINI_THINKING_CHOICES))),
                loader.ConfigValue("deep_research_agent", "deep-research-preview-04-2026", self.strings["cfg_deep_research_agent_doc"], validator=loader.validators.Choice(list(GEMINI_DEEP_RESEARCH_AGENTS))),
                loader.ConfigValue("deep_research_timeout", 900, self.strings["cfg_deep_research_timeout_doc"], validator=loader.validators.Integer(minimum=60, maximum=3600)),
                loader.ConfigValue("deep_research_poll_interval", 10, self.strings["cfg_deep_research_poll_doc"], validator=loader.validators.Integer(minimum=3, maximum=60)),
                doc="Инструменты Gemini: grounding, URL context, code execution, thinking и Deep Research.",
            ),
            _ConfigCategory(
                "images",
                loader.ConfigValue("image_model_name", "gemini-3.1-flash-image", self.strings["cfg_image_model_doc"]),
                loader.ConfigValue(
                    "image_auth_method",
                    "google",
                    "Провайдер для генерации изображений: google / openai / openrouter / huggingface / nvidia.",
                    validator=loader.validators.Choice(["google", "openai", "openrouter", "huggingface", "nvidia"]),
                ),
                loader.ConfigValue(
                    "image_models", "",
                    "Модели картинок не-Google провайдеров (через «;»): openai=gpt-image-1; openrouter=…; huggingface=…; nvidia=…. "
                    "Пусто = по умолчанию.",
                    validator=loader.validators.String(),
                ),
                loader.ConfigValue(
                    "huggingface_image_provider",
                    "auto",
                    "Роутинг-провайдер Hugging Face Image: auto / hf-inference / fal-ai / replicate / together / nscale / wavespeed / nebius.",
                    validator=loader.validators.Choice(["auto", "hf-inference", "fal-ai", "replicate", "together", "nscale", "wavespeed", "nebius"]),
                ),
                loader.ConfigValue("nvidia_image_steps", 4, "Число шагов генерации изображения NVIDIA.", validator=loader.validators.Integer(minimum=1, maximum=50)),
                doc="Отдельный image-layer: провайдер картинок, модели и route-параметры.",
            ),
            _ConfigCategory(
                "memory_auto",
                loader.ConfigValue("system_instruction", "", self.strings["cfg_system_instruction_doc"], validator=loader.validators.String()),
                loader.ConfigValue("max_history_length", 800, self.strings["cfg_max_history_length_doc"], validator=loader.validators.Integer(minimum=0)),
                loader.ConfigValue("global_memory", False, "Включить ОБЩУЮ память для всех чатов.", validator=loader.validators.Boolean()),
                loader.ConfigValue(
                    "impersonation_prompt",
                    (
                        "Ты - это я, пользователь Telegram по имени {my_name}. Твоя задача - отвечать в чате от моего имени, основываясь на последних сообщениях. "
                        "Веди себя естественно, как обычный человек, а не как ассистент. Не признавайся, что ты - ИИ, даже если тебя спросят напрямую. "
                        "Твоя личность: [Здесь опишите свой характер: остроумный, серьезный, саркастичный, дружелюбный и т.д.].\n"
                        "Правила:\n- Отвечай кратко и по делу.\n- Используй неформальный язык, сленг.\n- Не отвечай на каждое сообщение.\n- На медиа (стикер, фото) реагируй как человек ('лол', 'ору', 'жиза').\n- Не используй префиксы и кавычки.\n\n"
                        "ИСТОРИЯ ЧАТА:\n{chat_history}\n\n{my_name}:"
                    ),
                    self.strings["cfg_impersonation_prompt_doc"], validator=loader.validators.String()
                ),
                loader.ConfigValue("impersonation_history_limit", 20, self.strings["cfg_impersonation_history_limit_doc"], validator=loader.validators.Integer(minimum=5, maximum=100)),
                loader.ConfigValue("impersonation_reply_chance", 0.25, self.strings["cfg_impersonation_reply_chance_doc"], validator=loader.validators.Float(minimum=0.0, maximum=1.0)),
                loader.ConfigValue("gauto_in_pm", False, "Разрешить авто-ответы в личных сообщениях (ЛС).", validator=loader.validators.Boolean()),
                loader.ConfigValue(
                    "gauto_daily_limit",
                    100,
                    "Сколько раз в сутки .ggen auto может обратиться к модели в одном чате (0 = без лимита). "
                    "Защищает API-ключи от расхода в активных чатах.",
                    validator=loader.validators.Integer(minimum=0, maximum=100000),
                ),
                loader.ConfigValue("gauto_reactions", False, "Ставить случайные реакции при авто-ответах.", validator=loader.validators.Boolean()),
                loader.ConfigValue("sliding_window", False, "Включить скользящее окно контекста пар диалога.", validator=loader.validators.Boolean()),
                loader.ConfigValue("sliding_window_size", 5, "Размер скользящего окна (число пар вопрос-ответ).", validator=loader.validators.Integer(minimum=1, maximum=100)),
                loader.ConfigValue("auto_sliding_window", True, "Автоматически сжимать скользящее окно при ошибках нагрузки (503/429/overload) или блокировках (лесенка: 15 -> 10 -> 5 -> 3).", validator=loader.validators.Boolean()),
                loader.ConfigValue(
                    "auto_window_triggers",
                    "",
                    "Слова и фразы-триггеры для авто-сжатия окна через запятую (например: как ии я не могу, запрещено политикой, re:шаблон). При срабатывании в ответе или ошибке авто-окно само сожмётся (15 -> 10 -> 5 -> 3).",
                    validator=loader.validators.String(),
                ),
                loader.ConfigValue("ai_notes", True, "Разрешить ИИ сохранять постоянные личные заметки вне скользящего окна памяти.", validator=loader.validators.Boolean()),
                loader.ConfigValue("inject_notes", True, "Всегда инжектить сохранённые личные заметки ИИ в промпт.", validator=loader.validators.Boolean()),
                loader.ConfigValue("ai_notes_max", 5, "Максимальное количество постоянных заметок ИИ на чат.", validator=loader.validators.Integer(minimum=1, maximum=20)),
                loader.ConfigValue("vector_memory", True, "Включить якорную эпизодическую память тем (Hierarchical Topic Indexing).", validator=loader.validators.Boolean()),
                loader.ConfigValue("auto_themes", True, "Автоматически озаглавливать темы каждые 25 пар диалога.", validator=loader.validators.Boolean()),
                loader.ConfigValue("embedding_engine", "api", "Движок эмбеддингов для якорной памяти тем: api / local / fts.", validator=loader.validators.Choice(["api", "local", "fts"])),
                loader.ConfigValue("embedding_api_key", "", "Отдельный API-ключ для эмбеддингов (опционально, если не задан - используются ключи Google/OpenAI/OpenRouter).", validator=loader.validators.Hidden()),
                loader.ConfigValue("chat_reply_chances", "", "Персональные шансы авто-ответа по чатам: chat_id:chance (0..1 или 0..100), по одному на строку."),
                loader.ConfigValue("automod_action", "delete", "Действие автомодератора при нарушении: delete / warn / both.", validator=loader.validators.Choice(["delete", "warn", "both"])),
                doc="Память, автоответы, impersonation и поведение автомодератора.",
            ),
            _ConfigCategory(
                "telegram_ui",
                loader.ConfigValue("interactive_buttons", True, self.strings["cfg_buttons_doc"], validator=loader.validators.Boolean()),
                loader.ConfigValue("inline_pagination", True, "Использовать инлайн-кнопки для длинных ответов.", validator=loader.validators.Boolean()),
                loader.ConfigValue(
                    "rich_messages",
                    False,
                    "Отвечать rich-сообщениями Telegram: настоящие таблицы, заголовки, формулы, сноски, Agent Log в свёрнутом блоке, до ~32 тыс. символов без страниц. "
                    "Если Telegram откажет или ответ не влезет - обычный HTML. Старые клиенты Telegram покажут rich как простой текст.",
                    validator=loader.validators.Boolean(),
                ),
                loader.ConfigValue(
                    "bot_pm_chat",
                    False,
                    "Прямой чат с инлайн-ботом в личке без команды .g (бета, строго только для владельца; с Rich включает живой draft-стриминг с <tg-thinking> и кнопкой Стоп).",
                    validator=loader.validators.Boolean(),
                ),
                loader.ConfigValue("report_as_file", False, "Отправлять отчет о ключах файлом.", validator=loader.validators.Boolean()),
                loader.ConfigValue("premium_emojis", True, "Использовать Telegram Premium эмодзи в ответах и интерфейсе.", validator=loader.validators.Boolean()),
                loader.ConfigValue(
                    "ui_theme",
                    "premium",
                    "Тема оформления интерфейса (ThemeMod): premium (TG Premium) / minimal (минимализм) / emoji (обычные) / ascii (ASCII + рамки) / hybrid (ASCII + рамки + TG Premium).",
                    validator=loader.validators.Choice(["premium", "minimal", "emoji", "ascii", "hybrid"]),
                ),
                loader.ConfigValue(
                    "response_header_template",
                    "",
                    lambda: (
                        gnx_placeholders.format_header_config_doc(
                            "Кастомный шаблон окна ответа `.g`. Плейсхолдеры: {icon}, {title}, {provider}, {provider_name}, {model}, {elapsed}, {elapsed_str}, {ping}, {uptime}, {hostname}, {user}, {platform}, {mode}, {attempt}, {in_tokens}, {out_tokens}, {total_tokens}, {tools}, {memory}, {divider}. Блок {final:...} скрыт при стриминге и появляется в готовом ответе. Пусто = стандартный."
                        )
                        if gnx_placeholders
                        else "Кастомный шаблон окна ответа `.g`."
                    ),
                    validator=loader.validators.String(),
                ),
                loader.ConfigValue(
                    "response_divider",
                    " ▬▬▬▬▬▬▬▬▬ ◤◢ ▬▬▬▬▬▬▬▬▬",
                    "Интерактивный разделитель окна `.g`: скрыт во время стриминга, появляется в готовом ответе (любой текст, HTML-теги, эмодзи и плейсхолдеры `{...}` / `{final:...}`; пусто/off - скрыть).",
                    validator=loader.validators.String(),
                ),
                doc="Интеграция с Telegram, тема оформления (ThemeMod), inline-кнопки, пагинация и шаблон окна `.g`.",
            ),
            _ConfigCategory(
                "telegram_bridge",
                loader.ConfigValue("bridge_enabled", False, "Разрешить моделям действия в Telegram (только из команд владельца).", validator=loader.validators.Boolean()),
                loader.ConfigValue(
                    "bridge_eval", False,
                    "Разрешить модели eval (Python внутри бота) в мосте. По умолчанию выкл: eval работает с правами бота. "
                    "Даже включённый - в песочнице (без сессии, ключей, shell): читает сразу, первое изменение в Telegram - по кнопке.",
                    validator=loader.validators.Boolean(),
                ),
                loader.ConfigValue(
                    "bridge_script", True,
                    "Разрешить модели скрипты в мосте (session.script.run): урезанный eval без файлов, импортов и сети, "
                    "только вызовы обычных действий моста с их проверками и кнопками. Linux/WSL.",
                    validator=loader.validators.Boolean(),
                ),
                loader.ConfigValue("bridge_mode", "lookup", "Что доступно мосту: lookup / send / manage / full / eval (только Heroku eval без моста).", validator=loader.validators.Choice(["lookup", "send", "manage", "full", "eval"])),
                loader.ConfigValue("bridge_confirm_threshold", "medium", "С какого уровня спрашивать подтверждение: low / medium / high / never (yolo).", validator=loader.validators.Choice(["low", "medium", "high", "never", "off", "yolo"])),
                loader.ConfigValue("api_bridge", True, "Мост для API-провайдеров (Gemini API, OpenAI, …): Telegram-инструменты в запросе. Выключи для слабых моделей или ради экономии токенов. У CLI-агентов и Custom свои настройки.", validator=loader.validators.Boolean()),
                loader.ConfigValue("api_yolo", False, "YOLO для API-провайдеров (Gemini API, OpenAI, …): действия в Telegram без кнопки подтверждения. У CLI-агентов свой YOLO (cli_yolo).", validator=loader.validators.Boolean()),
                loader.ConfigValue("bridge_ask_timeout", 360, "Сколько секунд модель ждёт ответа на свой вопрос (session.ask_user); потом продолжает сама.", validator=loader.validators.Integer(minimum=60, maximum=900)),
                loader.ConfigValue("bridge_confirm_timeout", 900, "Сколько секунд ждать кнопку подтверждения; потом - отмена.", validator=loader.validators.Integer(minimum=30)),
                loader.ConfigValue("bridge_max_steps", 8, "Максимум вызовов моста за один запрос.", validator=loader.validators.Integer(minimum=1, maximum=50)),
                loader.ConfigValue("bridge_max_file_mb", 100, "Максимальный размер файла, который мост отправляет или скачивает, МБ.", validator=loader.validators.Integer(minimum=1, maximum=2048)),
                loader.ConfigValue("bridge_allowed_chats", "", "CSV chat_id: если не пусто, действия medium/high только в этих чатах."),
                loader.ConfigValue("bridge_blocked_chats", "", "CSV chat_id, закрытые для любых действий моста."),
                doc="TG-мост: модель действует в Telegram по командам владельца, рискованное - по кнопке.",
            ),
            _ConfigCategory(
                "network",
                loader.ConfigValue("timezone", "Europe/Moscow", self.strings["cfg_timezone_doc"]),
                loader.ConfigValue("proxy", "", self.strings["cfg_proxy_doc"], validator=loader.validators.Hidden()),
                loader.ConfigValue("use_ag_unlocker", False, "Использовать прокси разработчика Antigravity Unlocker (127.0.0.1:53129) на маршрутах «авто», если proxy не задан. По умолчанию выключено.", validator=loader.validators.Boolean()),
                loader.ConfigValue("ag_unlocker_proxy", "http://127.0.0.1:53129", "URL локального прокси Antigravity Unlocker."),
                loader.ConfigValue(
                    "net_routes", "agy=auto, api=auto, accounts=direct",
                    "Через что ходят запросы (.gcfg → 🌐 Сеть): agy и api = auto / direct / unlocker / own; "
                    "accounts (Claude, Codex, Copilot, API Anthropic/OpenAI, .gsubs) = direct / own - анлокер им никогда "
                    "(смена IP = бан аккаунта).",
                    validator=loader.validators.String(),
                ),
                loader.ConfigValue(
                    "region_guard", True,
                    "Не отправлять запросы к Claude, Codex, Copilot, API Anthropic/OpenAI (и agy), если выход в интернет "
                    "сейчас из страны region_guard_countries (за такой IP банят аккаунт).",
                    validator=loader.validators.Boolean(),
                ),
                loader.ConfigValue(
                    "region_guard_countries", "RU, BY, CN, HK, IR, KP, SY, CU",
                    "Коды стран (через запятую), откуда защита не пускает запросы к аккаунтам.",
                    validator=loader.validators.String(),
                ),
                loader.ConfigValue(
                    "keycheck_proxy",
                    "",
                    "Прокси только для проверки ключей (.ggen skey): http://host:port, socks5://host:port или tg://socks?... MTProto tg://proxy для HTTP API не подходит.",
                    validator=loader.validators.Hidden(),
                ),
                loader.ConfigValue("check_keys_timeout", 20, "Таймаут одной проверки ключа (сек).", validator=loader.validators.Integer(minimum=3, maximum=120)),
                loader.ConfigValue("check_keys_retries", 2, "Сколько раз ретраить проверку ключа при временных ошибках.", validator=loader.validators.Integer(minimum=0, maximum=10)),
                loader.ConfigValue(
                    "memory_mode", "auto",
                    "Память: auto - «лёгкий», если RAM меньше 2 ГБ; light - без распознавания речи, видео для CLI только кадрами, CLI не запускается при нехватке памяти; normal - без ограничений.",
                    validator=loader.validators.Choice(["auto", "light", "normal"]),
                ),
                doc="Сеть, прокси, таймзона, проверка ключей и режим памяти для слабых серверов.",
            ),
        )
        self.me = None
        self.api_keys = []
        self.current_api_key_index = 0
        self.current_huggingface_api_key_index = 0
        self.conversations = {}
        self.gauto_conversations = {}
        self.impersonation_chats = set()
        self.prompt_presets = []
        self.knowledge_base = []
        self.ai_notes = {}
        self._theming_chats: set = set()
        self._memory_removals: dict = {}
        self.ai_skills = []
        self.pager_cache = {}
        self.key_model_map = {}
        self.key_cooldowns = {}
        self.gimg_sessions = {}
        self.gskey_invalid_keys = []
        self.gskey_provider_status = {}
        self.memory_disabled_chats = set()
        self.last_requests = {}
        self._background_tasks = set()
        self._agent_tool_confirmation_waiters = {}
        self._ask_user_waiters = {}
        self._agent_tool_memory = {}
        self._bridge_chat_state = {}
        self._codex_bridge_entity_cache = {}
        self._codex_bridge_entity_cache_ts = 0.0
        self.provider_models = {}
        self._last_provider_usage = {}
        self._agy_conversations: dict = {}
        self.session_stats: dict = {
            "requests": 0,
            "tokens_in": 0,
            "tokens_out": 0,
            "times": [],
            "start_time": time.time(),
        }
        self._aiohttp_pool = None
        self._model_catalog_cache: dict = {}
        self._history_db = None
        self._history_dirty: dict = {"main": False, "gauto": False}
        self._history_dirty_keys: dict = {"main": set(), "gauto": set()}
        self._history_dirty_full: dict = {"main": False, "gauto": False}
        self._history_writer_task = None
        self._gemini_topic_handler_ref = None

    @property
    def commands(self) -> dict:
        raw_cmds = get_commands(self) if callable(get_commands) else super().commands
        desired_order = [
            "g",
            "gask",
            "gimg",
            "gcode",
            "gresearch",
            "gmusic",
            "g3d",
            "gmem",
            "gwindow",
            "gcompact",
            "gnotes",
            "gprompt",
            "gpresets",
            "gkb",
            "gch",
            "gcfg",
            "gtheme",
            "gauth",
            "gskey",
            "gsubs",
            "gproxy",
            "gstat",
            "ginfo",
            "gdoctor",
            "gstop",
            "gauto",
            "gsh",
            "tgp",
            "gtgp",
        ]
        ordered = {}
        for c in desired_order:
            if c in raw_cmds:
                ordered[c] = raw_cmds[c]
        for c, f in raw_cmds.items():
            if c not in ordered:
                ordered[c] = f
        return ordered

    @property
    def heroku_commands(self) -> dict:
        return self.commands

    @commands.setter
    def commands(self, _):
        pass

    @heroku_commands.setter
    def heroku_commands(self, _):
        pass


    _LEGACY_DB_OWNER = "Gemini"

    def config_complete(self, *args, **kwargs):
        super_complete = getattr(super(), "config_complete", None)
        steps = [
            ("_migrate_legacy_options", self._migrate_legacy_options),
            ("_migrate_removed_gemini_cli", self._migrate_removed_gemini_cli),
            ("_migrate_retired_image_model", self._migrate_retired_image_model),
            ("_normalize_stored_newlines", self._normalize_stored_newlines),
            ("_drop_redundant_config_save_markers", self._drop_redundant_config_save_markers),
        ]
        if callable(super_complete):
            try:
                super_complete(*args, **kwargs)
            except Exception as exc:
                logger.warning("Gemini: config_complete step super.config_complete failed (%s)", type(exc).__name__)
        for name, fn in steps:
            try:
                fn()
            except Exception as exc:
                logger.warning("Gemini: config_complete step %s failed (%s)", name, type(exc).__name__)

    def _normalize_stored_newlines(self) -> list:
        fixed = []
        for option in list(self.config._config):
            value = self.config[option]
            clean = _normalize_newlines(value)
            if clean is not value and clean != value:
                self.config[option] = clean
                fixed.append(option)
        if fixed:
            logger.info("Gemini: переводы строк \\r\\n заменены на \\n в опциях: %s", ", ".join(fixed))
        return fixed

    def _migrate_legacy_options(self) -> list:
        stored = {}
        with contextlib.suppress(Exception):
            stored = self._db.get(self.__class__.__name__, "__config__", {}) or {}
        if not isinstance(stored, dict):
            return []
        options = getattr(self.config, "_config", {})
        moved = []
        for old_key, (composite, _sub, _kind) in _GNX_LEGACY_OPTIONS.items():
            if old_key not in stored or old_key in options or composite not in options or composite in stored:
                continue
            before = options[composite].value
            try:
                self.config[old_key] = stored[old_key]
            except Exception as e:
                logger.warning("Gemini: не удалось перенести %s → %s: %s", old_key, composite, e)
                continue
            if not self._same_config_value(before, options[composite].value):
                moved.append(old_key)
        if moved:
            logger.info("Gemini: старые опции перенесены в объединённые (%d): %s", len(moved), ", ".join(moved))
        return moved

    def _migrate_removed_gemini_cli(self) -> bool:
        stored = {}
        with contextlib.suppress(Exception):
            stored = self._db.get(self.__class__.__name__, "__config__", {}) or {}
        if str(stored.get("provider") or "").strip().lower() != "gemini_cli":
            return False
        self.config["provider"] = "agy"
        self.config["agy_auth"] = "api_key"
        logger.info("Gemini: провайдер Gemini CLI удалён - включён agy по API-ключам (те же ключи).")
        return True

    def _migrate_retired_image_model(self) -> None:
        if self.config["image_model_name"] == "gemini-3.1-flash-image-preview":
            self.config["image_model_name"] = "gemini-3.1-flash-image"

    def _drop_redundant_config_save_markers(self) -> int:
        options = getattr(getattr(self, "config", None), "_config", None)
        if not isinstance(options, dict):
            return 0
        stored = {}
        with contextlib.suppress(Exception):
            stored = self._db.get(self.__class__.__name__, "__config__", {}) or {}
        if not isinstance(stored, dict):
            stored = {}
        dropped = 0
        for option, cfg_value in options.items():
            if not hasattr(cfg_value, "_save_marker"):
                continue
            value = getattr(cfg_value, "value", None)
            try:
                other = stored[option] if option in stored else getattr(cfg_value, "default", None)
                unchanged = self._same_config_value(other, value)
            except Exception:
                unchanged = False
            if unchanged:
                with contextlib.suppress(AttributeError):
                    delattr(cfg_value, "_save_marker")
                    dropped += 1
        return dropped

    @staticmethod
    def _same_config_value(a, b) -> bool:
        if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
            try:
                return sorted(map(str, a)) == sorted(map(str, b))
            except Exception:
                return list(a) == list(b)
        return a == b

    def _set_config_if_changed(self, option: str, value) -> None:
        with contextlib.suppress(Exception):
            if self._same_config_value(self.config[option], value):
                return
        self.config[option] = value

    def _db_section(self, owner: str):
        section = dict.get(self.db, owner)
        return section if isinstance(section, dict) else None

    def _import_legacy_gemini_db(self) -> None:
        legacy = self._db_section(self._LEGACY_DB_OWNER)
        if not legacy:
            return
        owner = self.strings["name"]
        section = self._db_section(owner) or {}
        if section.get(DB_LEGACY_IMPORTED_KEY) or any(str(k).startswith("gemini_") for k in section):
            return
        merged = copy.deepcopy(legacy)
        merged_cfg = dict(section.get("__config__") or {})
        merged_cfg.update(merged.get("__config__") or {})
        merged.update({k: v for k, v in section.items() if k != "__config__"})
        merged["__config__"] = merged_cfg
        merged[DB_LEGACY_IMPORTED_KEY] = int(time.time())
        self.db[owner] = merged
        self.db.save()
        with contextlib.suppress(Exception):
            self.allmodules.send_config_one(self, skip_hook=True)
        logger.info("Gemini: данные старого модуля «Gemini» импортированы в GeminiNexus.")

    def _drop_migrated_legacy_history(self) -> bool:
        hdb = getattr(self, "_history_db", None)
        section = self._db_section(self.strings["name"])
        if not hdb or section is None:
            return False
        loaded_ok = getattr(self, "_history_sqlite_loaded", set())
        changed = False
        for ns, key in (("main", DB_HISTORY_KEY), ("gauto", DB_GAUTO_HISTORY_KEY)):
            if key not in section or ns not in loaded_ok:
                continue
            try:
                migrated = hdb.get_meta(f"migrated:{ns}") == "1"
            except Exception:
                migrated = False
            if migrated:
                section.pop(key, None)
                changed = True
        if DB_PAGER_CACHE_KEY in section and section.get(DB_PAGER_CACHE_KEY) is None:
            section.pop(DB_PAGER_CACHE_KEY, None)
            changed = True
        return changed

    async def _cleanup_legacy_gemini_db_later(self) -> None:
        try:
            for _ in range(180):
                loader_mod = self.lookup("loader")
                if not loader_mod or getattr(loader_mod, "fully_loaded", True):
                    break
                await asyncio.sleep(5)
            await asyncio.sleep(5)
            legacy = self._db_section(self._LEGACY_DB_OWNER)
            section = self._db_section(self.strings["name"])
            if not legacy or not section:
                return
            if not any(str(k).startswith("gemini_") for k in legacy):
                return
            if not any(str(k).startswith("gemini_") for k in section):
                return
            for mod in list(getattr(self.allmodules, "modules", []) or []):
                if mod.__class__.__name__ == self._LEGACY_DB_OWNER:
                    return
            backup_dir = (
                Path(gnx_paths.history_db_file()).parent
                if gnx_paths
                else Path(utils.get_base_dir()).parent
            )
            backup_path = backup_dir / f"gemini_legacy_db_backup_{int(time.time())}.json"
            payload = json.dumps(legacy, ensure_ascii=False)

            def _write_backup():
                fd = os.open(str(backup_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(payload)

            await asyncio.to_thread(_write_backup)
            if self._db_section(self._LEGACY_DB_OWNER) is not legacy:
                return
            self.db.pop(self._LEGACY_DB_OWNER, None)
            self.db.save()
            logger.info(
                "Gemini: удалён устаревший раздел БД «Gemini» (%.1f МБ), бэкап: %s",
                len(payload.encode("utf-8")) / 1e6,
                backup_path,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Gemini: legacy DB cleanup skipped: %s", exc)

    def _patch_module_meta(self) -> None:
        if not (hasattr(self, "__source__") and self.__source__):
            return
        banner_url = getattr(self, "BANNER_URL", "https://files.catbox.moe/kv80i7.mp4")
        if "# meta banner:" not in self.__source__:
            self.__source__ = f"# meta banner: {banner_url}\n" + self.__source__
        else:
            self.__source__ = re.sub(
                r"# ?meta banner: ?.+",
                f"# meta banner: {banner_url}",
                self.__source__,
            )
        self.__source__ = re.sub(
            r"# ?meta developer: ?.+",
            "# meta developer: SenkoSan (@SenkoGuardianModules) & AkiraApocalypse (@StarProject_01)",
            self.__source__,
        )
        self.heroku_meta_banner = banner_url

    def _init_storage_and_memory(self) -> None:
        self.automod_chats: set = set(self.db.get(self.strings["name"], DB_GEMINI_AUTOMOD_CHATS_KEY, []))
        self.automod_rules: dict = self.db.get(self.strings["name"], DB_GEMINI_AUTOMOD_RULES_KEY, {})
        if not GOOGLE_AVAILABLE:
            logger.warning("Gemini: 'google-genai' библиотека отсутствует - провайдер 'google' недоступен.")
        api_key_str = self.config["api_key"]
        self.api_keys = [k.strip() for k in api_key_str.split(",") if k.strip()] if api_key_str else []
        self.current_api_key_index = 0
        self.current_huggingface_api_key_index = 0
        if gnx_history_db and gnx_paths:
            try:
                self._history_db = gnx_history_db.HistoryDB(gnx_paths.history_db_file())
            except Exception as exc:
                logger.warning("Gemini: не удалось открыть SQLite history DB, fallback на JSON DB: %s", exc)
                self._history_db = None
        self.conversations = self._load_history_from_db(DB_HISTORY_KEY)
        self.gauto_conversations = self._load_history_from_db(DB_GAUTO_HISTORY_KEY)
        self.impersonation_chats = set(self.db.get(self.strings["name"], DB_IMPERSONATION_KEY, []))
        self._agent_tool_memory = dict(self.db.get(self.strings["name"], DB_GEMINI_BRIDGE_MEMORY_KEY, {}) or {})
        self._bridge_chat_state = dict(self.db.get(self.strings["name"], DB_GEMINI_BRIDGE_STATE_KEY, {}) or {})
        self._register_extra_bridge_actions()
        self.prompt_presets = self.db.get(self.strings["name"], DB_PRESETS_KEY, [])
        if isinstance(self.prompt_presets, dict):
            self.prompt_presets = [{"name": k, "content": v} for k, v in self.prompt_presets.items()]
        self.knowledge_base = self.db.get(self.strings["name"], "gemini_kb", [])
        self.ai_notes = dict(self.db.get(self.strings["name"], DB_AI_NOTES_KEY, {}) or {})
        notes_reindexed = False
        for ck, cnotes in list(self.ai_notes.items()):
            if isinstance(cnotes, list):
                for idx, n in enumerate(cnotes, 1):
                    if isinstance(n, dict) and n.get("id") != idx:
                        n["id"] = idx
                        notes_reindexed = True
        if notes_reindexed:
            self._save_ai_notes()
        skills_stored = self.db.get(self.strings["name"], DB_AI_SKILLS_KEY, None)
        if skills_stored is None:
            self.ai_skills = list(DEFAULT_AI_SKILLS)
            self.db.set(self.strings["name"], DB_AI_SKILLS_KEY, self.ai_skills)
        else:
            self.ai_skills = list(skills_stored or [])
        self._sync_ai_skills_file()
        self._orch_trace_cache = {}
        self._orch_request_keys = set()
        if nexus_themes_engine:
            self.themes_engine = nexus_themes_engine.NexusThemesEngine()
        else:
            self.themes_engine = None

    def _init_cli_pools_and_mcp(self) -> None:
        if nexus_agy_pool:
            self.agy_pool = nexus_agy_pool.NexusAgyPool()
            self.agy_pool.sandbox_wrap = self._agy_sandbox_wrap_sync
            with _reported("reading the server's agy login"):
                self.agy_pool.sync_server_active_account()
        else:
            self.agy_pool = None
        if gnx_cli_subs_pool:
            self.cli_subs_pool = gnx_cli_subs_pool.NexusCliSubsPool()
            with _reported("reading the server's claude/codex logins"):
                self.cli_subs_pool.sync_server_accounts()
        else:
            self.cli_subs_pool = None
        migrated_key = f"{DB_AUTO_WINDOW_TRIGGERS_KEY}_cfg_migrated"
        cfg_raw = str(self.config.get("auto_window_triggers") or "").strip()
        raw_triggers = self.db.get(self.strings["name"], DB_AUTO_WINDOW_TRIGGERS_KEY, [])
        if (
            not cfg_raw
            and not self.db.get(self.strings["name"], migrated_key, False)
            and isinstance(raw_triggers, list)
            and raw_triggers
        ):
            legacy = [str(x).strip() for x in raw_triggers if str(x).strip()]
            self.config["auto_window_triggers"] = (
                gnx_session_tools.format_comma_triggers(legacy)
                if gnx_session_tools
                else ", ".join(legacy)
            )
        if not self.db.get(self.strings["name"], migrated_key, False):
            self.db.set(self.strings["name"], migrated_key, True)
        self.auto_window_triggers = self._get_auto_window_triggers()
        if gnx_xray and gnx_xray.is_vless(self._own_proxy_raw()):
            async def _start_own_vpn():
                try:
                    await self._net_ensure_own()
                except Exception as exc:
                    logger.warning("Gemini: own VPN (vless) didn't start: %s", exc)

            self._net_start_task = asyncio.ensure_future(_start_own_vpn())
        if nexus_mcp_tools:
            self.custom_mcp = nexus_mcp_tools.CustomMcpToolManager()
            with contextlib.suppress(Exception):
                self._sync_mcp_tools_json_files()
        else:
            self.custom_mcp = None

    def _init_provider_models_and_stats(self) -> None:
        self.pager_cache = self._load_pager_cache_from_db()
        self.gimg_sessions = {}
        with _reported("removing the history copy left in the userbot database"):
            if self._drop_migrated_legacy_history():
                self.db.save()
        logger.info(f"Gemini: Загружено {len(self.pager_cache)} сессий пагинации.")
        self.key_model_map = self.db.get(self.strings["name"], DB_KEY_MAP_KEY, {})
        if not isinstance(self.key_model_map, dict):
            self.key_model_map = {}
        self.gskey_invalid_keys = self.db.get(self.strings["name"], DB_GSKEY_INVALID_KEY, [])
        if not isinstance(self.gskey_invalid_keys, list):
            self.gskey_invalid_keys = []
        self.gskey_provider_status = self.db.get(self.strings["name"], DB_GSKEY_PROVIDER_STATUS_KEY, {})
        if not isinstance(self.gskey_provider_status, dict):
            self.gskey_provider_status = {}
        disabled_memory = self.db.get(self.strings["name"], DB_MEMORY_DISABLED_KEY, [])
        self.memory_disabled_chats = {str(chat_id) for chat_id in disabled_memory} if isinstance(disabled_memory, (list, set, tuple)) else set()
        self.last_requests = {}
        self._last_provider_usage = {}
        saved_agy = self.db.get(self.strings["name"], "agy_conversations", {})
        self._agy_conversations = dict(saved_agy) if isinstance(saved_agy, dict) else {}
        if self.config.get("auto_model", False) and not self.db.get(self.strings["name"], DB_AUTO_MODEL_OPTIN_KEY, False):
            self._set_config_if_changed("auto_model", False)
            self._set_config_if_changed("model_profile", "manual")
        raw_provider_models = self.db.get(self.strings["name"], DB_PROVIDER_MODELS_KEY, {})
        self.provider_models = raw_provider_models if isinstance(raw_provider_models, dict) else {}
        current_provider = self._normalize_provider_name()
        saved_current_model = self._saved_provider_model(current_provider)
        if saved_current_model:
            self._set_config_if_changed("model_name", saved_current_model)
            if self._provider_model_entry(current_provider).get("manual", True):
                self._set_config_if_changed("auto_model", False)
                self._set_config_if_changed("model_profile", "manual")
        saved_stats = self.db.get(self.strings["name"], DB_SESSION_STATS_KEY, {}) or {}
        if not isinstance(saved_stats, dict):
            saved_stats = {}
        self.session_stats = {
            "requests": int(saved_stats.get("requests", 0)),
            "tokens_in": int(saved_stats.get("tokens_in", 0)),
            "tokens_out": int(saved_stats.get("tokens_out", 0)),
            "times": list(saved_stats.get("times", []))[-200:],
            "start_time": float(saved_stats.get("start_time", time.time())),
        }
        keys_to_remove = [k for k in self.key_model_map if k not in self.api_keys]
        if keys_to_remove:
            for k in keys_to_remove: del self.key_model_map[k]
            self.db.set(self.strings["name"], DB_KEY_MAP_KEY, self.key_model_map)
        if not self.api_keys:
            logger.warning("Gemini: API ключ(и) не настроен(ы)!")

    async def _init_log_topic_and_background_tasks(self) -> None:
        global _gemini_log_client, _gemini_log_channel, _gemini_log_topic_id
        try:
            asset_channel = self._db.get("heroku.forums", "channel_id", 0)
            if asset_channel:
                notif_topic = await utils.asset_forum_topic(
                    self._client,
                    self._db,
                    asset_channel,
                    "Gemini Logs",
                    description="Gemini module warnings & errors.",
                    icon_emoji_id=5325547803936572038,
                )
                _gemini_log_client = self._client
                _gemini_log_channel = asset_channel
                _gemini_log_topic_id = notif_topic.id
                logger.info("Gemini log topic ready (id=%s)", _gemini_log_topic_id)
        except Exception as _e:
            logger.debug("Gemini log topic setup skipped: %s", _e)
        try:
            existing = [h for h in logger.handlers if isinstance(h, _GeminiTopicHandler)]
            for h in existing[1:]:
                logger.removeHandler(h)
            if not existing:
                _new_handler = _GeminiTopicHandler()
                _new_handler.setLevel(logging.WARNING)
                logger.addHandler(_new_handler)
                self._gemini_topic_handler_ref = _new_handler
            else:
                self._gemini_topic_handler_ref = existing[0]
        except Exception:
            pass
        with contextlib.suppress(Exception):
            timeout = aiohttp.ClientTimeout(total=GEMINI_TIMEOUT)
            connector = None
            keycheck_proxy = self._keycheck_proxy() if hasattr(self, "_keycheck_proxy") else ""
            if keycheck_proxy and ProxyConnector:
                with contextlib.suppress(Exception):
                    connector = ProxyConnector.from_url(keycheck_proxy)
            self._aiohttp_pool = aiohttp.ClientSession(connector=connector, timeout=timeout)
        with _reported("starting the background memory writer"):
            self._history_writer_task = asyncio.create_task(self._history_writer_loop())
        with contextlib.suppress(Exception):
            _spawn(self._start_mcp_ipc_server())
        with contextlib.suppress(Exception):
            _spawn(self._sweep_agy_copies_later())
        with contextlib.suppress(Exception):
            self._legacy_db_cleanup_task = asyncio.create_task(self._cleanup_legacy_gemini_db_later())
        with contextlib.suppress(Exception):
            self._heap_trim_task = asyncio.create_task(self._heap_trim_loop())
        with contextlib.suppress(Exception):
            self._claude_token_task = asyncio.create_task(self._claude_token_loop())
        with contextlib.suppress(Exception):
            self._agy_cleanup_task = asyncio.create_task(self._agy_cleanup_loop())

    async def client_ready(self, client, db):
        self.client = client
        self.db = db
        self._register_secret_source()
        self.me = await client.get_me()
        self._request_sessions: dict = {}
        self._chat_running: set = set()
        with contextlib.suppress(Exception):
            self._import_legacy_gemini_db()
        self._patch_module_meta()
        self._apply_timezone_env()
        self._init_storage_and_memory()
        self._init_cli_pools_and_mcp()
        self._init_provider_models_and_stats()
        await self._init_log_topic_and_background_tasks()

    _WELCOME_DB_KEY = "welcome_v1"
    _WELCOME_TRIES_KEY = "welcome_tries"

    async def inline_ready(self):
        with contextlib.suppress(Exception):
            await self._send_welcome_once()
        with contextlib.suppress(Exception):
            await self._sync_bot_pm_commands()

    def _welcome_view(self, notice: str = ""):
        limit = self._memory_limit_mb()
        light = self._memory_light()
        mode = str(self.config.get("memory_mode", "auto") or "auto").lower()
        lines = [
            f"{self._ui_icon('wave', '👋')} <b>{MODULE_TITLE} установлен</b>",
            "",
            "<b>Начало:</b> напиши <code>.g привет</code> - если модель ещё не подключена, покажу кнопки: "
            "бесплатный ключ Gemini (aistudio.google.com/apikey), бесплатный CLI OpenCode или подписка agy / Claude / Codex.",
            "Все настройки - <code>.gcfg</code>.",
            "",
        ]
        size = f"~{limit} МБ" if limit else "не удалось определить"
        if limit and limit < 2048:
            lines += [
                f"{self._ui_icon('pc', '💻')} <b>Память сервера: {size}</b> - этого мало.",
                "Хостинг убивает юзербот целиком, если памяти не хватает. Сколько берут сверх самого бота:",
                "• CLI-агент (agy, Claude, Codex) - около +400 МБ на запрос;",
                "• видео или гиф, отданные CLI-агенту, - до +1 ГБ;",
                "• распознавание речи (whisper, если установлен) - до +800 МБ;",
                f"• несколько {self._hint('g')} одновременно - всё складывается.",
                "",
                "<b>Рекомендую «Лёгкий»:</b> без распознавания речи, видео для CLI только кадрами, "
                "CLI не запускается, если свободной памяти нет. На слабом сервере лучше API-провайдер (ключ), а не CLI.",
            ]
        else:
            lines += [f"{self._ui_icon('pc', '💻')} <b>Память сервера: {size}</b> - ограничения не нужны."]
        cur = {"light": "лёгкий", "normal": "обычный"}.get(mode, f"авто → {'лёгкий' if light else 'обычный'}")
        lines += ["", f"Режим памяти сейчас: <b>{cur}</b> (меняется в <code>.gcfg</code> → Общие)."]
        if notice:
            lines += ["", notice]

        def btn(label, value):
            mark = "✓ " if mode == value else ""
            return {"text": mark + label, "callback": self._welcome_mode_cb, "args": (value,)}

        btns = [[btn("Лёгкий", "light"), btn("Обычный", "normal"), btn("Авто", "auto")], self._setup_entry_row()]
        return self._own_prefix("\n".join(lines)), btns

    async def _send_welcome_once(self) -> bool:
        name = self.strings["name"]
        if self.db.get(name, self._WELCOME_DB_KEY, False):
            return False
        tries = int(self.db.get(name, self._WELCOME_TRIES_KEY, 0) or 0)
        if tries >= 3:
            return False
        self.db.set(name, self._WELCOME_TRIES_KEY, tries + 1)
        text, btns = self._welcome_view()
        markup = self.inline.generate_markup(self._theme_buttons(btns))
        try:
            await self.inline.bot.send_message(
                self.client.tg_id, text, parse_mode="HTML", disable_web_page_preview=True, reply_markup=markup,
            )
        except Exception as exc:
            if "tg-emoji" not in text or "emoji" not in str(exc).lower():
                raise
            plain = re.sub(r"<tg-emoji[^>]*>(.*?)</tg-emoji>", r"\1", text, flags=re.S)
            markup = self.inline.generate_markup(btns)
            await self.inline.bot.send_message(
                self.client.tg_id, plain, parse_mode="HTML", disable_web_page_preview=True, reply_markup=markup,
            )
        self.db.set(name, self._WELCOME_DB_KEY, True)
        return True

    async def _welcome_mode_cb(self, call: InlineCall, mode: str):
        if mode not in {"auto", "light", "normal"}:
            return
        self.config["memory_mode"] = mode
        text, btns = self._welcome_view("✓ Сохранено.")
        try:
            await call.edit(text, reply_markup=self._theme_buttons(btns))
        except Exception:
            with contextlib.suppress(Exception):
                await call.edit(text, reply_markup=btns)

    async def on_unload(self):
        if _SECRET_SOURCE == [self._secret_values_cached]:
            _set_secret_source(None)
        with contextlib.suppress(Exception):
            self._stop_mcp_ipc_server()
        with contextlib.suppress(Exception):
            runner = getattr(self, "_xray_runner", None)
            if runner is not None:
                await runner.stop()
        with contextlib.suppress(Exception):
            if self._history_writer_task:
                self._history_writer_task.cancel()
        for task_attr in ("_legacy_db_cleanup_task", "_heap_trim_task", "_claude_token_task", "_agy_cleanup_task"):
            with contextlib.suppress(Exception):
                bg_task = getattr(self, task_attr, None)
                if bg_task and not bg_task.done():
                    bg_task.cancel()
        for bg_task in list(getattr(self, "_background_tasks", None) or ()):
            with contextlib.suppress(Exception):
                if not bg_task.done():
                    bg_task.cancel()
        with contextlib.suppress(Exception):
            _cancel_background_tasks()
        with contextlib.suppress(Exception):
            if self._aiohttp_pool and not self._aiohttp_pool.closed:
                await self._aiohttp_pool.close()
        with contextlib.suppress(Exception):
            if self._gemini_topic_handler_ref and self._gemini_topic_handler_ref in logger.handlers:
                logger.removeHandler(self._gemini_topic_handler_ref)
        with _reported("saving session stats on unload"):
            if getattr(self, "_session_stats_dirty", False):
                self._save_session_stats(force=True)
        with _reported("saving the memory on unload"):
            self._save_history_sync(False, force_flush=True)
            self._save_history_sync(True, force_flush=True)
        with contextlib.suppress(Exception):
            if self._history_db:
                self._history_db.close()
                self._history_db = None

    _UI_ICON_SPECS = gnx_theme_engine.UI_ICON_SPECS if gnx_theme_engine else {}
    _ASCII_EMOJI_MAP = gnx_theme_engine.ASCII_EMOJI_MAP if gnx_theme_engine else {}

    _TRACE_LINES = {"orchestrator": 12}

    _PROVIDER_TEMPS_DB_KEY = "provider_temperatures"

    _SESSION_STATS_SAVE_INTERVAL = 30.0

    _CUSTOM_EMOJI_IMG_LIMIT = 4

    _OPENCODE_KEY_ENV = {
        "deepseek": ("DEEPSEEK_API_KEY", ("Deepseek_api_key",)),
        "zai": ("ZHIPU_API_KEY", ("Zhipu_api_key",)),
        "zai-coding-plan": ("ZHIPU_API_KEY", ("Zhipu_api_key",)),
        "zhipuai": ("ZHIPU_API_KEY", ("Zhipu_api_key",)),
        "zhipuai-coding-plan": ("ZHIPU_API_KEY", ("Zhipu_api_key",)),
        "openrouter": ("OPENROUTER_API_KEY", ("Openrouter_api_key",)),
        "openai": ("OPENAI_API_KEY", ("Openai_api_key",)),
        "anthropic": ("ANTHROPIC_API_KEY", ("Anthropic_api_key",)),
        "google": ("GEMINI_API_KEY", ("api_key",)),
        "groq": ("GROQ_API_KEY", ("Groq_api_key",)),
        "xai": ("XAI_API_KEY", ("Xai_api_key",)),
        "alibaba": ("DASHSCOPE_API_KEY", ("Qwen_api_key",)),
    }

    _OPENCODE_ENV_ALLOW = frozenset({
        "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "TERM", "TZ", "TMPDIR",
        "PWD", "CI", "PAGER", "NO_COLOR", "PYTHONIOENCODING",
        "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS",
        "http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "no_proxy", "NO_PROXY", "all_proxy", "ALL_PROXY",
    })
    _OPENCODE_ENV_DROP_PREFIXED = frozenset({"OPENCODE_API_KEY", "OPENCODE_AUTH_CONTENT", "OPENCODE_CONSOLE_TOKEN", "OPENCODE_AUTO_SHARE"})
    _OPENCODE_SECRET_READ_GLOBS = (
        "*.session", "*.session-journal", "*/.env", "*/.env.*", "*/config-*.json", "*/.config-*",
        "*/config.json", "*/auth.json", "*/.credentials.json", "*/.claude.json", "*oauth-token*",
        "*/database.db", "*/gemini_history.db*", "*/.ssh/*", "*/.netrc", "*/.git-credentials", "*/.config/gh/*",
    )

    _PRIVATE_CLI_AUTH_ENV = {
        "gh_copilot": ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN", "GH_HOST", "GH_ENTERPRISE_TOKEN"),
        "qwen_cli": ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL", "DASHSCOPE_API_KEY"),
    }
    _PRIVATE_CLI_ENV_PREFIXES = {"gh_copilot": ("COPILOT_",), "qwen_cli": ("QWEN_",)}

    CLI_PROVIDERS = ("agy", "claude_code", "opencode", "codex", "gh_copilot", "qwen_cli")

    _ONBOARD_PROVIDERS = (
        ("google", "🔑 Gemini - бесплатный ключ", "aistudio.google.com/apikey"),
        ("openrouter", "🔑 OpenRouter", "openrouter.ai/keys"),
        ("openai", "🔑 OpenAI", "platform.openai.com/api-keys"),
        ("deepseek", "🔑 DeepSeek", "platform.deepseek.com/api_keys"),
    )

    _RICH_BODY_MARK = "GNXRICHBODYMARK"
    _RICH_MAX_CHARS = 32000

    _RICH_KV_RE = re.compile(
        r"^\s*((?:[•·▸◦\-–]|<tg-emoji\b[^>]*>[^<]*</tg-emoji>|[^\w\s<]{1,2})\s*)"
        r"(?:<b>)?([^<>:\n]{1,48}?)(?::\s*</b>|</b>\s*:|:)\s+(.+)$")
    _RICH_FRAME_TOP_RE = re.compile(r"^\s*╭─+\s*⟨\s*(.*?)\s*⟩\s*─+╮\s*$")
    _RICH_FRAME_SKIP_RE = re.compile(r"^\s*(?:╰.*╯|﹏+|[─━═]{6,})\s*$")
    _RICH_HEAD_RE = re.compile(r"^\s*((?:<tg-emoji\b[^>]*>[^<]*</tg-emoji>|[^\w\s<]{1,3})\s*)?<([bi])>([^<]{1,80})</\2>\s*:?\s*$")

    _RICH_ICON_PROMPT = "5116468787377341336"
    _RICH_ICON_LOG_OK = "5123248930124989216"
    _RICH_ICON_LOG_ERR = "5287611315588707430"

    _RICH_CODE_LANGS = frozenset("""
        python py python3 js javascript mjs ts typescript jsx tsx json json5 jsonc bash sh shell zsh fish console
        powershell ps1 bat cmd html htm xml svg css scss sass less sql yaml yml toml ini cfg conf env go golang rust
        rs c h cpp cc cxx hpp c++ cs csharp java kotlin kt swift objc php ruby rb lua perl pl r scala haskell hs
        elixir ex erlang dart vue svelte graphql gql nginx apache dockerfile docker makefile make cmake diff patch
        log text txt plaintext plain markdown md tex latex math mermaid regex proto protobuf solidity sol zig nim
        clojure clj lisp scheme ocaml fsharp vb vba asm nasm wasm terraform tf hcl groovy gradle julia matlab
        """.split())

    _RICH_EMOJI_TAG_RE = re.compile(r'<tg-emoji\s+emoji-id="([^"]{0,64})"\s*>(.{0,64}?)</tg-emoji>', re.S)

    _SUBSW_TABS = {"agy": "a", "claude_code": "c", "codex": "x"}
    _SUBSW_LIMIT_MARKERS = ("лимит", "на паузе", "квот", "quota", "rate limit", "rate_limit", "usage limit", "429", "resource_exhausted")

    _LOW_QUOTA_PCT = 10.0

    _TRANSCRIBE_MODELS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")

    _AGY_API_KEY_SETTINGS = '{"modelProvider": "gemini"}'
    _AGY_API_KEY_MAX_KEYS = 15

    CLI_AUTH_KEYS = {"agy": "agy_auth", "claude_code": "claude_code_auth", "codex": "codex_auth"}

    _CLI_CONFIG_KEY_NAMES = {"claude_code": ("Anthropic_api_key",), "codex": ("Openai_api_key", "Chatgpt_api_key")}

    _CLAUDE_CODE_MODEL_ALIASES = frozenset({"sonnet", "opus", "haiku", "fable", "opusplan", "best", "default"})

    _TIER_CYCLE = ("auto", "standard", "pro", "ultra")
    _TIER_SHORT = {"standard": "STD", "pro": "PRO", "ultra": "ULTRA", "unknown": "?"}

    _PRIVACY_NOTE = (
        "⚠️ {name}: на бесплатном тарифе владельцы моделей могут собирать и использовать ваши запросы. "
        "Не отправляйте секреты, пароли, ключи и личные данные."
    )

    _PRIVACY_NOTE_COPILOT = (
        "⚠️ GitHub Copilot: на тарифах Free/Pro GitHub может обучать модели на ваших запросах. "
        "Отключить: github.com/settings/copilot/features → Privacy."
    )

    _ORCH_TRACE_PER_PAGE = 2

    async def ginfo(self, message: Message, raw_args: str = None):
        ver = ".".join(map(str, __version__)) if isinstance(__version__, (list, tuple)) else str(__version__)
        banner_url = getattr(self, "BANNER_URL", "https://files.catbox.moe/kv80i7.mp4")
        prefix = utils.escape_html(self.get_prefix())

        def c(cmd: str) -> str:
            return f"<code>{prefix}{cmd}</code>"

        header = (
            "<blockquote>"
            f'<a href="{banner_url}">&#8203;</a>'
            f'<tg-emoji emoji-id="5134452506935427991">🪐</tg-emoji> <b>{MODULE_TITLE}</b> <code>v{ver}</code>\n'
            "<i>ИИ в Telegram: чат с памятью, API и CLI-агенты, медиа.</i>\n"
            "<b>Авторы:</b> SenkoSan &amp; AkiraApocalypse · "
            '<a href="https://t.me/SenkoGuardianModules">@SenkoGuardianModules</a> · '
            '<a href="https://t.me/StarProject_01">@StarProject_01</a>'
            "</blockquote>"
        )

        blocks = [
            header,
            self._help_block(
                '<tg-emoji emoji-id="5116599934203724812">🧠</tg-emoji> Провайдеры',
                "• <b>API:</b> Gemini, OpenAI, Anthropic, DeepSeek, OpenRouter, Hugging Face, Qwen, "
                "Perplexity, Groq, xAI, NVIDIA, Cohere, любой OpenAI-совместимый.",
                "• <b>CLI:</b> Antigravity, Claude Code, Codex (по подписке или API-ключу), "
                "OpenCode, Copilot CLI, Qwen Code.",
                f"• {c('gcfg')} - настройки, {c('gcfg auth')} - выбор провайдера и входа, "
                f"{c('gsubs')} - подписки и лимиты, {c('gcfg keys')} - проверка ключей.",
                f"• {c('gorch')} - несколько моделей вместе: совет, конвейер, делегирование.",
            ),
            self._help_block(
                '<tg-emoji emoji-id="5332655631214088416">🤔</tg-emoji> Диалог и память',
                f"• {c('g')} - запрос с памятью: текст, реплай, фото, видео, аудио, документы. "
                f"{c('gask')} - без памяти, {c('ggen ch')} - разбор чата, {c('ggen code')} - ответ файлом.",
                f"• {c('gmem')} - история (поиск, экспорт), {c('gmem window')} - скользящее окно, "
                f"{c('gmem compact')} - сжать контекст.",
                f"• {c('gmem notes')} - заметки ИИ, {c('gmem kb')} - база знаний, {c('gmem themes')} - память по темам.",
                f"• {c('gmem prompt')} / {c('gmem presets')} - системный промпт, {c('gcfg skills')} - навыки.",
            ),
            self._help_block(
                '<tg-emoji emoji-id="5332444344592926702">👩\u200d💻</tg-emoji> Telegram и MCP',
                "• Модель читает и ищет по чатам, отправляет и пересылает, модерирует. Платежи и звёзды закрыты.",
                f"• Мало данных - спросит кнопками в чате; ответить фото, файлом или голосовым: {c('gans')}.",
                f"• CLI-агенты получают те же инструменты через локальный MCP, {c('gcfg mcp')} - свои MCP-тулы.",
            ),
            self._help_block(
                '<tg-emoji emoji-id="5352830479877843657">🌐</tg-emoji> Сеть',
                f"• {c('gcfg')} → «🌐 Сеть»: свой прокси/VPN (http, socks5, vless), маршруты для agy, API и "
                "аккаунтов, Antigravity Unlocker.",
                "• Защита страны: из РФ и других закрытых стран запросы к Claude, Codex, Copilot, Anthropic и "
                "OpenAI не уходят - чтобы не получить бан.",
                f"• Адрес прокси на экране скрыт. {c('gcfg proxy')} - прокси для проверки ключей.",
            ),
            self._help_block(
                '<tg-emoji emoji-id="5408921580237522074">🎨</tg-emoji> Медиа',
                f"• {c('ggen img')} - картинки, {c('ggen music')} - музыка (Lyria), {c('ggen 3d')} - 3D (TRELLIS).",
                f"• {c('ggen research')} - глубокое исследование (Gemini Deep Research).",
            ),
            self._help_block(
                '<tg-emoji emoji-id="5404870695932956023">🛡️</tg-emoji> Безопасность',
                "• Опасное (файлы с сервера, права, удаление) - только по кнопке. eval выключен, пока не включите.",
                "• CLI-агентам закрыты сессия, база и ключи Heroku (на ядре Linux с Landlock).",
                "• Ключи и токены скрываются в логах и ответах.",
            ),
            self._help_block(
                '<tg-emoji emoji-id="5118686540985271080">🧰</tg-emoji> Сервис',
                f"• {c('gcfg auto')} - автоответ в чатах (только API-ключи), {c('gcfg auto')} <code>mod</code> - ИИ-модерация.",
                f"• {c('gcfg theme')} - оформление, {c('gcfg tgp')} - премиум-эмодзи; Rich-разметка: {c('gcfg')} → «⚙️ Общие».",
                f"• {c('gstop')} - стоп, {c('gcfg stat')} - статистика, {c('gcfg doctor')} - диагностика, "
                f"{c('gcfg map')} - все команды, {c('ggen')} - меню расширенных.",
            ),
        ]

        text = "\n\n".join(blocks)
        banner_kwargs = {}
        try:
            from herokutl.types import InputMediaWebPage
            banner_kwargs = {
                "file": InputMediaWebPage(banner_url, optional=True),
                "invert_media": True,
            }
        except Exception:
            pass
        await utils.answer_with_media_fallback(message, self._apply_ui_theme_text(text), **banner_kwargs)

    _NET_ACCOUNT_PROVIDERS = frozenset({"claude_code", "codex", "gh_copilot", "opencode", "qwen_cli",
                                        "anthropic", "openai", "chatgpt"})
    _NET_GUARDED = {"claude_code": True, "codex": True, "gh_copilot": True, "anthropic": True, "openai": True,
                    "chatgpt": True, "agy": False}
    _NET_ROUTE_CHOICES = {"agy": ("auto", "direct", "unlocker", "own"), "api": ("auto", "direct", "unlocker", "own"),
                          "accounts": ("direct", "own")}
    _NET_PROXY_ENV_KEYS = ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "all_proxy",
                           "AG_LS_PROXY")

    class NetRouteError(RuntimeError):
        pass

    _GANS_MAX_IMAGES = 20
    _GANS_NOTE_MAX = 12000
    _GANS_FILE_TTL = 2 * 3600

    @staticmethod
    def _format_codex_saved_music_document(document) -> str:
        if not document:
            return ""
        attributes = getattr(document, "attributes", None) or []
        audio_attr = next(
            (attr for attr in attributes if isinstance(attr, DocumentAttributeAudio)),
            None,
        )
        filename_attr = next(
            (
                attr
                for attr in attributes
                if isinstance(attr, DocumentAttributeFilename)
            ),
            None,
        )
        performer = str(getattr(audio_attr, "performer", None) or "").strip()
        title = str(getattr(audio_attr, "title", None) or "").strip()
        filename = str(getattr(filename_attr, "file_name", None) or "").strip()
        duration = GeminiNexus._format_codex_audio_duration(
            getattr(audio_attr, "duration", None)
        )
        primary = ""
        if performer and title:
            primary = f"{performer} - {title}"
        else:
            primary = title or performer or filename
        parts = []
        if primary:
            parts.append(f"<b>{utils.escape_html(primary)}</b>")
        if duration:
            parts.append(f"<code>{utils.escape_html(duration)}</code>")
        if filename and filename != primary:
            parts.append(f"<code>{utils.escape_html(filename)}</code>")
        mime_type = str(getattr(document, "mime_type", None) or "").strip()
        if not parts and mime_type:
            parts.append(f"<code>{utils.escape_html(mime_type)}</code>")
        return " · ".join(parts)

    _BRIDGE_SECRET_NAME_RE = re.compile(
        r"(\.session(-journal)?$|^database\.db|^config-\d+\.json$|^\.env(?!\.(?:example|sample|template|dist)$)|\.(pem|key|p12|pfx|kdbx|keystore)$"
        r"|^id_(rsa|ed25519|ecdsa|dsa)|^\.?credentials(\.json)?$|^auth\.json$|antigravity-oauth-token"
        r"|^\.claude\.json$|^gemini_legacy_db_backup|cookies?(\.txt|\.json|\.sqlite)?$|^keybox.*\.xml$"
        r"|^\.netrc$|^\.pgpass$|^\.git-credentials$|^oauth_creds\.json$"
        r"|^db(-backup|-converted)?(-[\d-]+)?\.json$|\.backup$)",
        re.I,
    )
    _BRIDGE_SECRET_DIR_PARTS = (
        "/.ssh/", "/.gnupg/", "/.claude/", "/.codex/", "/antigravity-pool/", "/antigravity-cli/",
        "/.config/antigravity", "/sessions/", "/.aws/", "/.docker/", "/.kube/", "/agunlocker/",
        "/.config/gh/", "/.config/git/credentials", "/.copilot/",
    )
    _BRIDGE_FILE_KEYS = (
        "path", "paths", "file", "files", "media", "document", "documents", "photo", "photos", "video",
        "audio", "voice", "attachment", "attachments", "thumb", "image", "images", "file_path", "local_path",
        "filepath", "target_path", "collage", "slideshow", "items",
    )
    _KNOWN_SECRET_OPTION_RE = re.compile(r"(key|token|secret|hash|passw|cookie|auth)", re.I)

    _BRIDGE_LAYOUT_TRANSLATION = str.maketrans(
        'ёйцукенгшщзхъфывапролджэячсмитьбю.Ё"№;%:?ЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭ/ЯЧСМИТЬБЮ,'
        + "`qwertyuiop[]asdfghjkl;'zxcvbnm,./~@#$%^&QWERTYUIOP{}ASDFGHJKL:\"|ZXCVBNM<>?",
        "`qwertyuiop[]asdfghjkl;'zxcvbnm,./~@#$%^&QWERTYUIOP{}ASDFGHJKL:\"|ZXCVBNM<>?"
        + 'ёйцукенгшщзхъфывапролджэячсмитьбю.Ё"№;%:?ЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭ/ЯЧСМИТЬБЮ,',
    )

    _BRIDGE_TEXT_KEY_RE = re.compile(r"(text|message|caption|content)", re.I)

    _BRIDGE_BOT_REF_KEYS = ("bot", "via", "inline_bot", "bot_username")

    @staticmethod
    def _bridge_public_payload(value):
        if isinstance(value, dict):
            return {key: GeminiNexus._bridge_public_payload(item) for key, item in value.items() if not str(key).startswith("_")}
        if isinstance(value, list):
            return [GeminiNexus._bridge_public_payload(item) for item in value]
        return value

    _MCP_IPC_SOCKET_PATH = _default_mcp_ipc_socket_path()

    _BRIDGE_BOILERPLATE_LEAD_RE = (
        gnx_bridge_text.BRIDGE_BOILERPLATE_LEAD_RE
        if gnx_bridge_text
        else re.compile(r"^\s*$")
    )

    _CTGBRIDGE_GROUP_ICONS = {
        "lookup": "<tg-emoji emoji-id=6037397706505195857>👁</tg-emoji>",
        "send": "<tg-emoji emoji-id=6030784887093464891>💬</tg-emoji>",
        "manage": "<tg-emoji emoji-id=5940433880585605708>🔨</tg-emoji>",
        "full": "<tg-emoji emoji-id=6037496202990194718>🔓</tg-emoji>",
    }

    _AGENT_LOCAL_TOOL_ACTIONS = {
        "utility.tool_help": "telegram_agent_tool_help",
        "utility.list_tools": "telegram_agent_tools_list",
        "context.clear": "telegram_agent_context_clear",
        "context.prune": "telegram_agent_context_prune",
        "session.new": "telegram_agent_session_new",
        "session.list": "telegram_agent_session_list",
        "session.use": "telegram_agent_session_use",
        "thinking.note": "telegram_agent_thinking_note",
        "session.skill.list": "telegram_skill_list",
        "session.skills.list": "telegram_skill_list",
        "session.skill.create": "telegram_skill_create",
        "session.skill.add": "telegram_skill_create",
        "session.skill.save": "telegram_skill_create",
        "session.skill.get": "telegram_skill_get",
        "session.skill.show": "telegram_skill_get",
        "session.skill.delete": "telegram_skill_delete",
        "session.skill.remove": "telegram_skill_delete",
        "session.skill.del": "telegram_skill_delete",
        "session.skill.clear": "telegram_skill_clear",
        "session.memory.search": "telegram_memory_search",
        "session.themes.search": "telegram_memory_search",
        "session.ask_user": "telegram_ask_user",
        "ask_user": "telegram_ask_user",
        "web.search": "telegram_web_search",
        "web.fetch": "telegram_web_fetch",
        "utility.web_search": "telegram_web_search",
        "utility.web_fetch": "telegram_web_fetch",
    }

    _TL_ERROR_CODES = {
        "FloodWaitError": "FLOOD_WAIT",
        "FloodPremiumWaitError": "FLOOD_WAIT",
        "SlowModeWaitError": "SLOWMODE_WAIT",
        "FloodError": "FLOOD_WAIT",
        "PeerFloodError": "PEER_FLOOD",
        "ChatWriteForbiddenError": "CHAT_WRITE_FORBIDDEN",
        "UserBannedInChannelError": "USER_BANNED_IN_CHANNEL",
        "ChatAdminRequiredError": "CHAT_ADMIN_REQUIRED",
        "MessageTooLongError": "MESSAGE_TOO_LONG",
        "MediaInvalidError": "MEDIA_INVALID",
        "MediaEmptyError": "MEDIA_EMPTY",
        "UserNotParticipantError": "USER_NOT_PARTICIPANT",
        "ChannelPrivateError": "CHANNEL_PRIVATE",
        "ChannelInvalidError": "CHANNEL_INVALID",
        "ParticipantJoinMissingError": "PARTICIPANT_JOIN_MISSING",
        "UserPrivacyRestrictedError": "USER_PRIVACY_RESTRICTED",
        "UserIsBlockedError": "USER_IS_BLOCKED",
        "PaymentRequiredError": "PAYMENT_REQUIRED",
    }

    class _CodexEvalFallbackMessage:
        def __init__(
            self,
            module,
            chat_id: int,
            *,
            sender_id: int = 0,
            message_id: int = 0,
            text: str = "",
            reply_to: int | None = None,
            topic_id: int | None = None,
        ):
            self._module = module
            self.client = module.client
            self.chat_id = int(chat_id or 0)
            self.peer_id = self.chat_id
            self.sender_id = int(sender_id or 0)
            self.id = int(message_id or 0)
            self.raw_text = str(text or "")
            self.text = self.raw_text
            self.message = self.raw_text
            self.reply_to_msg_id = int(reply_to or 0) or None
            self.topic_id = int(topic_id or 0) or None
            self.out = True

        async def _send(self, text=None, **kwargs):
            payload = "" if text is None else str(text)
            file_payload = kwargs.pop("file", None)
            allowed = {
                key: value
                for key, value in kwargs.items()
                if key
                in {
                    "reply_to",
                    "parse_mode",
                    "link_preview",
                    "buttons",
                }
            }
            if "reply_to" not in allowed and self.topic_id and self.topic_id > 1:
                allowed["reply_to"] = self.topic_id
            if file_payload is not None:
                caption = payload or kwargs.get("caption") or None
                file_allowed = {
                    key: value for key, value in allowed.items() if key != "link_preview"
                }
                return await self.client.send_file(
                    self.chat_id,
                    file_payload,
                    caption=caption,
                    **file_allowed,
                )
            return await self.client.send_message(self.chat_id, payload, **allowed)

        async def reply(self, text=None, **kwargs):
            if "reply_to" not in kwargs and self.reply_to_msg_id:
                kwargs["reply_to"] = self.reply_to_msg_id
            return await self._send(text, **kwargs)

        async def respond(self, text=None, **kwargs):
            return await self._send(text, **kwargs)

        async def get_reply_message(self):
            return None

    _TG_EVAL_BLOCKED_PAYMENT_CALLS = {
        "sendpaymentform", "sendstarsform",
        "assignappstoretransaction", "assignplaymarkettransaction",
        "transferstargift", "convertstargift", "upgradestargift", "craftstargift",
        "sendstargiftoffer", "resolvestargiftoffer", "updatestargiftprice",
        "refundstarscharge", "launchprepaidgiveaway",
        "changestarssubscription", "fulfillstarssubscription",
        "getstarsrevenuewithdrawalurl", "getstargiftwithdrawalurl",
        "sendpaidreaction", "upgrade_gift", "sendtransfer",
    }

    _GLOBAL_SEARCH_FILTERS = {
        "music": "InputMessagesFilterMusic",
        "audio": "InputMessagesFilterMusic",
        "song": "InputMessagesFilterMusic",
        "voice": "InputMessagesFilterVoice",
        "video": "InputMessagesFilterVideo",
        "photo": "InputMessagesFilterPhotos",
        "gif": "InputMessagesFilterGif",
        "doc": "InputMessagesFilterDocument",
        "file": "InputMessagesFilterDocument",
        "url": "InputMessagesFilterUrl",
        "link": "InputMessagesFilterUrl",
    }

    _GLOBAL_SEARCH_MUSIC_MARKERS = (
        "песн",
        "трек",
        "музык",
        "аудиозап",
        "song",
        "track",
        "mp3",
    )

    _BRIDGE_FLOOD_AUTORETRY_MAX = 30

    _BRIDGE_FLOOD_AUTORETRY_ATTEMPTS = 2


    _BRIDGE_MEMORY_SKIP_ACTIONS = ("telegram_agent_tools_list", "telegram_agent_tool_help")

    _BRIDGE_MEMORY_IDS_PER_CHAT = 25

    _BRIDGE_MEMORY_LIST_ITEMS = 10

    _TG_INLINE_HTML_TAGS_RE = re.compile(
        r"</?(b|strong|i|em|u|ins|s|strike|del|code|pre|a|blockquote|tg-emoji|tg-spoiler|span|br)\b",
        re.IGNORECASE,
    )

    _BRIDGE_REPLY_ALIASES = frozenset(
        {"reply_user", "reply_sender", "replied_user", "reply_author", "reply"}
    )

    _BRIDGE_ME_ALIASES = frozenset(
        {"me", "self", "i", "my_account", "myself", "я", "сам", "себе"}
    )

    _BRIDGE_CURRENT_CHAT_ALIASES = frozenset(
        {
            "",
            "current_chat",
            "currentchat",
            "thischat",
            "this_chat",
            "here",
            "тут",
            "сюда",
            "здесь",
            "этотчат",
            "этот_чат",
            "текущий",
            "текущийчат",
            "текущий_чат",
        }
    )

    _BRIDGE_PLACEHOLDER_USERNAMES = frozenset(
        {
            "@username", "username", "<username>", "{username}", "[username]",
            "@user", "user", "<user>", "{user}", "[user]",
            "@ник", "ник", "<ник>", "{ник}", "[ник]",
            "@пользователь", "пользователь", "<пользователь>", "{пользователь}",
            "@name", "name", "<name>", "{name}",
            "@someone", "someone", "<someone>",
            "@placeholder", "placeholder", "<placeholder>",
            "none", "null", "undefined",
        }
    )

    _BRIDGE_CATALOG_PIN = {"utility.list_tools": 0, "utility.tool_help": 1, "session.command.eval": 2}

    _BRIDGE_ACTION_HUMAN = {
        "telegram_send": "Отправить сообщение",
        "telegram_media_group_send": "Отправить альбом",
        "telegram_scheduled_send": "Запланировать сообщение",
        "telegram_eval": "Выполнить код (eval в песочнице)",
        "telegram_message_delete": "Удалить сообщения",
        "telegram_message_edit": "Изменить сообщение",
        "telegram_forward": "Переслать сообщения",
        "telegram_message_forward": "Переслать сообщения",
        "telegram_chat_interact": "Написать в чат",
        "telegram_story_send": "Опубликовать историю",
        "telegram_profile_photo_set": "Сменить фото профиля",
    }


def _present_parts_as_own(cls) -> None:
    for part in cls.__mro__:
        if not part.__name__.endswith("Mixin"):
            continue
        sys.modules[part.__module__].GeminiNexus = cls
        for value in vars(part).values():
            func = getattr(value, "__func__", value)
            if inspect.isfunction(func) and func.__globals__.get("__name__") == part.__module__:
                func.__module__, func.__qualname__ = __name__, f"{cls.__name__}.{func.__name__}"


_present_parts_as_own(GeminiNexus)



Gemini = GeminiNexus


# dev-only begin (build_single.py drops this block)
class _ShareTheBuild:
    def __init__(self, real, built: str):
        self._real, self._built = real, built

    @property
    def data(self) -> bytes:
        try:
            with open(self._built, "rb") as fh:
                return fh.read()
        except OSError:
            return self._real.data

    def __getattr__(self, name):
        return getattr(self._real, name)


if gnx_paths and getattr(globals().get("__loader__"), "data", None) is not None:
    __loader__ = _ShareTheBuild(__loader__, os.path.join(str(gnx_paths.heroku_root()), "dist", "GeminiNexus.py"))
# dev-only end
