"""Мост: список действий, их схемы, псевдонимы и ограничения."""

from __future__ import annotations

import contextvars
import dataclasses
import json
import logging
import re
from pathlib import Path

try:
    from gnx import paths as gnx_paths
except ImportError:
    gnx_paths = None

from herokutl.errors import RPCError as _TL_RPCError

logger = logging.getLogger(__name__)

_BRIDGE_EXPECTED_TL_ERRORS = (
    _TL_RPCError,
    AttributeError,
    TypeError,
    ValueError,
    IndexError,
    KeyError,
    OSError,
    ConnectionError,
)

class BridgeActionError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code

class BridgeResult(str):

    def __new__(cls, text, *, data=None, ok=True, status=None, effect="read", error=None):
        value = super().__new__(cls, str(text or ""))
        value.data = data if data is not None else {}
        value.ok = ok
        value.status = status or ("success" if ok is True else "error" if ok is False else "unverified")
        value.effect = effect
        value.error = error
        return value

def _find_bridge_tools_json_path() -> str | None:
    if gnx_paths:
        candidates = gnx_paths.mcp_tools_json_candidates(__file__)
    else:
        candidates = []
        mod_file = __file__
        if mod_file:
            try:
                candidates.append(Path(mod_file).parent / "telegram_mcp_tools.json")
                candidates.append(Path(mod_file).parent.parent / "telegram_mcp_tools.json")
            except Exception:
                pass
        candidates.append(Path.home() / "telegram_mcp_tools.json")
    for c in candidates:
        try:
            if c.is_file():
                return str(c)
        except Exception:
            continue
    return None


def _load_bridge_catalog_data() -> tuple[dict, dict, dict, dict]:
    try:
        from gnx.bridge import _catalog_snapshot

        snap = getattr(_catalog_snapshot, "CATALOG_DATA", None)
        if isinstance(snap, dict) and snap.get("action_metadata"):
            return (
                snap.get("parameter_schemas", {}),
                snap.get("action_schemas", {}),
                snap.get("action_metadata", {}),
                snap.get("action_aliases", {}),
            )
    except ImportError:
        pass
    except Exception as exc:
        logger.warning("Could not load embedded bridge catalog snapshot: %s", exc)

    path = _find_bridge_tools_json_path()
    if path:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            params = data.get("parameter_schemas", {})
            action_schemas = data.get("action_schemas", {})
            metadata = data.get("action_metadata", {})
            aliases = data.get("action_aliases", {})
            if metadata:
                return params, action_schemas, metadata, aliases
        except Exception as exc:
            logger.warning("Could not load bridge catalog from %s: %s", path, exc)

    fallback_params = {
        "target": {"type": ["string", "integer"], "description": "Chat/recipient: current_chat, me, reply_user, @username or peer ID."},
        "text": {"type": "string", "description": "Message content."},
        "summary": {"type": "string", "description": "Short intended action."},
        "query": {"type": "string", "description": "Search text."},
        "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "Number of items."},
    }
    fallback_metadata = {
        "telegram_chat_interact": {
            "name": "session.chat.interact",
            "description": "Chat and converse in a Telegram chat: send a message or reply, optionally wait for responses, and read recent incoming messages.",
            "parameters": ["target", "text", "reply_to", "limit", "wait_seconds"],
            "effect": "write",
            "confirmation": "",
        },
        "telegram_send_message": {
            "name": "session.message.send",
            "description": "Send a Telegram message to target.",
            "parameters": ["target", "text"],
            "effect": "write",
            "confirmation": "",
        },
        "telegram_skill_list": {
            "name": "session.skill.list",
            "description": "List all saved AI custom skills and procedures from AI_SKILLS.md.",
            "parameters": [],
            "effect": "read",
            "confirmation": "",
        },
        "telegram_skill_create": {
            "name": "session.skill.create",
            "description": "Save or update a reusable AI skill or recipe in AI_SKILLS.md.",
            "parameters": ["name", "description", "content"],
            "effect": "local_write",
            "confirmation": "",
        },
        "telegram_skill_get": {
            "name": "session.skill.get",
            "description": "Retrieve instructions of a saved skill by number (1..N), ID, or name.",
            "parameters": ["name"],
            "effect": "read",
            "confirmation": "",
        },
        "telegram_skill_delete": {
            "name": "session.skill.delete",
            "description": "Delete a skill by number (1..N), ID, or name.",
            "parameters": ["name"],
            "effect": "local_write",
            "confirmation": "",
        },
        "telegram_skill_clear": {
            "name": "session.skill.clear",
            "description": "Delete all custom skills from AI_SKILLS.md.",
            "parameters": [],
            "effect": "local_write",
            "confirmation": "",
        },
        "telegram_memory_search": {
            "name": "session.memory.search",
            "description": "Search archival episodic memory themes (outside sliding window) via embeddings/FTS5, or read exact conversation pairs of a theme.",
            "parameters": ["query", "theme_id", "start_pair", "end_pair", "limit"],
            "effect": "read",
            "confirmation": "",
        },
    }
    fallback_schemas = {
        "telegram_chat_interact": {
            "description": "Interact and chat in Telegram: send a message or reply, optionally wait for responses, and read recent incoming messages to maintain a conversation.",
            "properties": {
                "target": {"type": ["string", "integer"], "description": "Target chat: current_chat, chat title, username or ID."},
                "text": {"type": "string", "description": "Message text to send to chat."},
                "reply_to": {"type": ["string", "integer", "boolean"], "description": "Message ID to reply to."},
                "limit": {"type": "integer", "description": "Number of recent messages to return (default 10)."},
                "wait_seconds": {"type": "integer", "description": "Seconds to wait for incoming replies (0-30)."},
            },
        },
    }
    fallback_aliases = {
        "session.chat.interact": "telegram_chat_interact",
        "session.message.send": "telegram_send_message",
        "session.skill.list": "telegram_skill_list",
        "session.skill.create": "telegram_skill_create",
        "session.skill.get": "telegram_skill_get",
        "session.skill.delete": "telegram_skill_delete",
        "session.skill.clear": "telegram_skill_clear",
        "session.memory.search": "telegram_memory_search",
    }
    return fallback_params, fallback_schemas, fallback_metadata, fallback_aliases


_loaded_params, _loaded_action_schemas, _loaded_metadata, _loaded_aliases = _load_bridge_catalog_data()

BRIDGE_PARAMETER_SCHEMAS: dict[str, dict] = dict(_loaded_params)
BRIDGE_ACTION_SCHEMAS: dict[str, dict] = dict(_loaded_action_schemas)
BRIDGE_ACTION_METADATA: dict[str, dict] = dict(_loaded_metadata)

BRIDGE_ACTION_METADATA.setdefault(
    "telegram_memory_search",
    {
        "name": "session.memory.search",
        "description": "Search archival episodic memory themes (outside sliding window) via embeddings/FTS5, or read exact conversation pairs of a theme.",
        "parameters": [],
        "effect": "read",
        "confirmation": "",
    },
)
for _canonical, _name, _effect, _confirm, _desc in (
    ("telegram_emoji_packs_list", "session.emoji.packs.list", "read", "",
     "List the owner's curated Telegram Premium emoji packs (the .tgp list the answers use)."),
    ("telegram_emoji_packs_send", "session.emoji.packs.send", "write", "medium",
     "Send the curated premium emoji list to a chat."),
    ("telegram_emoji_packs_add", "session.emoji.packs.add", "write", "",
     "Add a premium emoji pack to the curated list by link or short name."),
    ("telegram_emoji_packs_remove", "session.emoji.packs.remove", "write", "",
     "Remove a premium emoji pack from the curated list."),
    ("telegram_emoji_packs_clear", "session.emoji.packs.clear", "write", "medium",
     "Clear the whole curated premium emoji list."),
):
    BRIDGE_ACTION_METADATA.setdefault(_canonical, {
        "name": _name, "description": _desc, "parameters": [], "effect": _effect, "confirmation": _confirm,
    })
del _canonical, _name, _effect, _confirm, _desc
BRIDGE_ACTION_METADATA.setdefault(
    "telegram_message_click",
    {
        "name": "session.message.click",
        "description": "Click an inline button under a Telegram message (by text, row/col, flat index or callback data). "
                       "Refuses buttons on the userbot's own inline bot and unsafe button types (buy/auth/webview/game).",
        "parameters": ["target", "message_id", "text", "row", "col", "index", "data", "data_b64"],
        "effect": "write",
        "confirmation": "medium",
    },
)
BRIDGE_ACTION_SCHEMAS.setdefault(
    "telegram_message_click",
    {
        "description": "Click an inline button under a message in a Telegram chat. Returns the bot's callback answer "
                       "and the updated message text/buttons. If no selector matches, lists available buttons.",
        "properties": {
            "target": {"type": ["string", "integer"], "description": "Chat where the message is (default: current_chat)."},
            "message_id": {"type": "integer", "description": "Message ID with inline buttons (default: replied message or latest message with buttons)."},
            "text": {"type": "string", "description": "Button label text to match (exact case-insensitive first, then substring)."},
            "row": {"type": "integer", "description": "0-based button row index."},
            "col": {"type": "integer", "description": "0-based button column index within row."},
            "index": {"type": "integer", "description": "0-based flat button index across all rows."},
            "data": {"type": "string", "description": "Exact callback_data string (UTF-8, or prefixed with b64:) to match."},
            "data_b64": {"type": "string", "description": "Exact callback_data encoded as Base64 (lossless for binary payloads)."},
        },
        "required": [],
    },
)
BRIDGE_ACTION_METADATA.setdefault(
    "telegram_ask_user",
    {
        "name": "session.ask_user",
        "description": "Ask the owner a question mid-task and wait for the answer (buttons with options and/or free text). "
                       "Use it when the owner gave too little to do it well, the request is ambiguous and the answer would change what you do (which chat or person, which of several readings) or before something irreversible (sending, deleting, editing others' data); give 2-6 short button options. Don't ask what you can check yourself or trivial details. The result has the answer.",
        "parameters": ["question", "options", "allow_text", "multiple"],
        "effect": "read",
        "confirmation": "",
    },
)
BRIDGE_ACTION_METADATA.setdefault(
    "telegram_script",
    {
        "name": "session.script.run",
        "description": "Run a short script that calls other bridge actions with tg('<action>', key=value) and processes their "
                       "results (loops, filters, counts, dates, text). It has no imports, files, network, classes or eval; every tg() "
                       "call inside is an ordinary bridge call with its usual checks and owner buttons. Use it when a task needs "
                       "many calls or work on their results, not for a single call.",
        "parameters": ["code", "timeout", "summary"],
        "effect": "mixed",
        "confirmation": "",
    },
)
BRIDGE_ACTION_SCHEMAS.setdefault(
    "telegram_script",
    {
        "description": "Script (a restricted subset of Python) that calls bridge actions through tg(action, key=value) and returns "
                       "a value. tg returns the observation dict {ok, status, data, text, error}; ok is False when the action failed or "
                       "went through only partly (status 'partial': data.done and data.failed say what). Allowed: variables, if/for/while, "
                       "def/lambda, comprehensions, f-strings, try/except, str/list/dict/set methods, and the names re, json, math, "
                       "datetime, timedelta, timezone, Counter, defaultdict, print, chat_id. Not allowed: import, open, class, "
                       "with, await, names or attributes starting with an underscore, str.format (use f-strings), eval, nested "
                       "scripts or flows. Use `return` for the result. Calls inside keep the bridge mode, chat limits and "
                       "confirmations; after the owner declines one change, further changes in the run are refused.",
        "properties": {
            "code": {"type": "string", "description": "The script body. Up to 12000 characters; `return value` ends it."},
            "timeout": {"type": "integer", "description": "Seconds for the script itself, 1..300 (default 60); time spent waiting for the owner's buttons is not counted."},
            "summary": {"type": "string", "description": "One short line: what the script does (shown to the owner)."},
        },
        "required": ["code"],
        "examples": [{"action": "telegram_script", "code": "r = tg('session.dialogs.list', limit=50)\nrows = [d for d in r['data'].get('dialogs', []) if d.get('unread_count', 0) > 0]\nreturn [d['title'] for d in rows]"}],
    },
)
BRIDGE_ACTION_SCHEMAS.setdefault(
    "telegram_ask_user",
    {
        "description": "Ask the owner a clarifying question (use it when too little was given to do the task well) and wait for the answer. Prefer 2-6 short options; "
                       "set allow_text for a free-form answer. Returns data.answer, or data.status=timeout/skipped.",
        "properties": {
            "question": {"type": "string", "description": "The question, short and concrete."},
            "options": {"type": "array", "items": {"type": "string"}, "description": "Up to 8 answer options (button labels, <=60 chars)."},
            "allow_text": {"type": "boolean", "description": "Also allow a free-text answer (default: true when no options)."},
            "multiple": {"type": "boolean", "description": "Let the owner pick several options; the answer lists them separated by '; '."},
        },
        "required": ["question"],
    },
)
BRIDGE_ACTION_SCHEMAS.setdefault(
    "telegram_memory_search",
    {
        "description": "Search archival vector memory chapters (.gmem themes) via embeddings/FTS5 or inspect conversation pairs of a specific theme/range.",
        "properties": {
            "query": {"type": "string", "description": "Semantic search query for archival memory."},
            "theme_id": {"type": ["integer", "string"], "description": "Theme ID to read exact conversation pairs."},
            "start_pair": {"type": "integer", "description": "Optional start pair number."},
            "end_pair": {"type": "integer", "description": "Optional end pair number."},
            "limit": {"type": "integer", "description": "Max results (default 5)."},
        },
        "required": [],
    },
)


AGENT_TOOL_CALL_JSON_RE = re.compile(
    r"```tool_call\s*(.*?)```", re.IGNORECASE | re.DOTALL
)

AGENT_HARMONY_TOOL_RE = re.compile(
    r"(?P<header>.*?)<\|message\|>(?P<body>.*?)(?:<\|call\|>|$)",
    re.DOTALL,
)

CHATGPT_AGENT_OBSERVATION_LIMIT = 12000

CODEX_TG_MEDIA_GROUP_BATCH_SIZE = 10

CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES = 50

CODEX_TG_MESSAGE_STATS_MAX_SCAN = 5000

CODEX_TG_BATCH_ACTION_MAX_MATCHES = 50

CODEX_TG_MESSAGE_LIMIT = 4096

CODEX_TG_MESSAGE_SAFE_LIMIT = 4000

CODEX_TG_CAPTION_LIMIT = 1024

CODEX_TG_CAPTION_SAFE_LIMIT = 1000

CODEX_TG_SEND_REPEAT_MAX = 200

CODEX_TG_SEND_PARALLEL_LIMIT = 12

CODEX_TG_FLOW_MAX_STEPS = 300

CODEX_TG_FLOW_MAX_ITEMS = 300

CODEX_TG_FLOW_PARALLEL_LIMIT = 100

CODEX_TG_DEFAULT_RANDOM_REACTIONS = (
    "👍",
    "👎",
    "❤️",
    "🔥",
    "🥰",
    "👏",
    "😁",
    "🤔",
    "🤯",
    "😱",
    "🤬",
    "😢",
    "🎉",
    "🤩",
    "🤮",
    "💩",
    "🙏",
    "👌",
    "🕊",
    "🤡",
    "🥱",
    "🥴",
    "😍",
    "🐳",
    "❤️‍🔥",
    "🌚",
    "🌭",
    "💯",
    "🤣",
    "⚡️",
    "🍌",
    "🏆",
    "💔",
    "🤨",
    "😐",
    "🍓",
    "🍾",
    "💋",
    "🖕",
    "😈",
    "😴",
    "😭",
    "🤓",
    "👻",
    "👨‍💻",
    "👀",
    "🎃",
    "🙈",
    "😇",
    "😨",
    "🤝",
    "✍️",
    "🤗",
    "🫡",
    "🎅",
    "🎄",
    "☃️",
    "💅",
    "🤪",
    "🗿",
    "🆒",
    "💘",
    "🙉",
    "🦄",
    "😘",
    "💊",
    "🙊",
    "😎",
    "👾",
    "🤷",
    "🤷‍♂️",
    "🤷‍♀️",
    "😡",
)

TEXT_MIME_TYPES = {
    "text/plain",
    "text/markdown",
    "text/html",
    "text/css",
    "text/csv",
    "application/json",
    "application/xml",
    "application/x-python",
    "text/x-python",
    "application/javascript",
    "application/x-sh",
}

CODEX_TG_ADMIN_RIGHT_KEYS = (
    "change_info",
    "post_messages",
    "edit_messages",
    "delete_messages",
    "ban_users",
    "invite_users",
    "pin_messages",
    "add_admins",
    "anonymous",
    "manage_call",
    "manage_topics",
)

CODEX_TG_PERMISSION_KEYS = (
    "view_messages",
    "send_messages",
    "send_media",
    "send_stickers",
    "send_gifs",
    "send_games",
    "send_inline",
    "embed_links",
    "send_polls",
    "change_info",
    "invite_users",
    "pin_messages",
    "manage_topics",
)

CODEX_TG_META_ACTIONS = frozenset(
    {
        'telegram_skill_list',
        'telegram_skill_create',
        'telegram_skill_get',
        'telegram_skill_delete',
        'telegram_skill_clear',
        'telegram_memory_search',
        'telegram_ask_user',
        'telegram_script',
        'telegram_web_search',
        'telegram_web_fetch',
        'telegram_media_download',
        'telegram_public_search',
        'telegram_dialogs_search',
        'telegram_message_history_get',
        'telegram_global_search',
        "telegram_bridge_actions_list",
        "telegram_dialogs_list",
        "telegram_dialog_folder_list",
        "telegram_lookup",
        "telegram_message_stats",
        "telegram_message_get",
        "telegram_message_links",
        "telegram_message_replies_list",
        "telegram_message_reactions_list",
        "telegram_pinned_messages_list",
        "telegram_peer_info",
        "telegram_chat_analysis",
        "telegram_user_analysis",
        "telegram_participants_list",
        "telegram_member_request_list",
        "telegram_recent_actions",
        "telegram_stats",
        "telegram_topic_list",
        "telegram_chat_owner",
        "telegram_smart_flow",
        "telegram_permissions_get",
        "telegram_poll_results",
        "telegram_sticker_packs_list",
        "telegram_drafts_list",
        "telegram_emoji_packs_list",
        "telegram_agent_tool_help",
        "telegram_agent_tools_list",
        "telegram_agent_context_clear",
        "telegram_agent_context_prune",
        "telegram_agent_session_new",
        "telegram_agent_session_list",
        "telegram_agent_session_use",
        "telegram_agent_thinking_note",
    }
)

CODEX_TG_SEND_ACTIONS = frozenset(
    {
        "telegram_chat_interact",
        "telegram_send",
        "telegram_rich_send",
        "telegram_scheduled_send",
        "telegram_message_forward",
        "telegram_message_copy",
        "telegram_mentions_send",
        "telegram_media_group_send",
        "telegram_message_edit",
        "telegram_reply_batch",
        "telegram_message_react",
        "telegram_message_click",
        "telegram_message_translate",
        "telegram_poll",
        "telegram_poll_stop",
        "telegram_poll_vote",
        "telegram_profile_photos_send",
        "telegram_profile_music_send",
        "telegram_message_search",
        "telegram_message_history_get",
        "telegram_dialog_read",
        "telegram_typing_send",
        "telegram_bot_start",
        "telegram_location_send",
        "telegram_venue_send",
        "telegram_contact_send",
        "telegram_dice_send",
        "telegram_sticker_send",
        "telegram_draft_set",
        "telegram_draft_clear",
        "telegram_reaction_paid_send",
        "telegram_message_unpin_all",
        "telegram_global_search",
        "telegram_user_common_chats",
        "telegram_found_module_send",
        "telegram_inline_query",
        "telegram_sticker_send_by_pack",
        "telegram_emoji_packs_send",
    }
)

CODEX_TG_CONTACT_ACTIONS = frozenset(
    {
        "telegram_contact_add",
        "telegram_contact_delete",
        "telegram_user_block",
        "telegram_user_unblock",
    }
)

CODEX_TG_SELF_ACTIONS = frozenset(
    {
        "telegram_self_profile_update",
        "telegram_self_username_check",
        "telegram_self_username_set",
        "telegram_account_status_set",
        "telegram_account_ttl_get",
        "telegram_account_ttl_set",
        "telegram_account_privacy_get",
        "telegram_account_privacy_set",
        "telegram_account_notify_settings_get",
        "telegram_account_notify_settings_set",
        "telegram_account_notify_settings_reset",
        "telegram_account_content_settings_get",
        "telegram_account_content_settings_set",
        "telegram_account_emoji_status_set",
        "telegram_account_emoji_status_clear",
        "telegram_account_color_set",
        "telegram_account_birthday_set",
        "telegram_account_birthday_clear",
        "telegram_account_personal_channel_set",
        "telegram_eval",
        "telegram_stickerset_install",
        "telegram_stickerset_uninstall",
        "telegram_default_reaction_set",
        "telegram_user_photos_get",
        "telegram_message_history_get",
        "telegram_profile_photo_set",
        "telegram_profile_photo_remove",
        "telegram_scheduled_list",
        "telegram_scheduled_delete",
        "telegram_scheduled_send_now",
        "telegram_story_list",
        "telegram_story_view",
        "telegram_story_send",
        "telegram_story_delete",
        "telegram_business_intro_set",
        "telegram_business_location_set",
        "telegram_dialogs_search",
        "telegram_blocked_list",
        "telegram_top_peers_list",
        "telegram_resolve_phone",
        "telegram_gif_list",
        "telegram_gif_save",
        "telegram_gif_unsave",
        "telegram_sticker_recent_list",
        "telegram_sticker_recent_clear",
        "telegram_folder_create",
        "telegram_folder_delete",
        "telegram_emoji_packs_clear",
    }
)

CODEX_TG_MANAGE_ACTIONS = frozenset(
    {
        "telegram_emoji_packs_add",
        "telegram_emoji_packs_remove",
        "telegram_channel_create",
        "telegram_group_create",
        "telegram_chat_create",
        "telegram_peer_delete",
        "telegram_history_delete",
        "telegram_chat_edit",
        "telegram_chat_username_set",
        "telegram_chat_username_clear",
        "telegram_chat_reactions_set",
        "telegram_chat_forum_toggle",
        "telegram_chat_avatar_set",
        "telegram_chat_photo_remove",
        "telegram_topic_manage",
        "telegram_topic_list",
        "telegram_chat_join",
        "telegram_chat_leave",
        "telegram_invite_accept",
        "telegram_invite_link_create",
        "telegram_invite_link_edit",
        "telegram_invite_link_delete",
        "telegram_invite_link_reset",
        "telegram_dialog_archive",
        "telegram_dialog_unarchive",
        "telegram_dialog_mute",
        "telegram_dialog_unmute",
        "telegram_dialog_pin",
        "telegram_dialog_unpin",
        "telegram_dialog_delete",
        "telegram_dialog_mark_unread",
        "telegram_dialog_folder_set",
        "telegram_messages_delete",
        "telegram_message_pin",
        "telegram_message_unpin",
        "telegram_message_pin_batch",
        "telegram_admin_set",
        "telegram_admin_remove",
        "telegram_member_invite",
        "telegram_member_ban",
        "telegram_member_mute",
        "telegram_member_unban",
        "telegram_member_kick",
        "telegram_member_request_approve",
        "telegram_member_request_reject",
        "telegram_member_request_approve_all",
        "telegram_member_request_reject_all",
        "telegram_default_permissions",
        "telegram_chat_slowmode_set",
        "telegram_chat_boost_apply",
    }
)

CODEX_TG_BRIDGE_MODE_ALIASES = {
    "lookup": "lookup",
    "read": "lookup",
    "info": "lookup",
    "meta": "lookup",
    "send": "send",
    "write": "send",
    "media": "send",
    "message": "send",
    "manage": "manage",
    "admin": "manage",
    "moderate": "manage",
    "group": "manage",
    "channel": "manage",
    "full": "full",
    "all": "full",
    "max": "full",
    "skip_full": "skip_full",
    "skip+full": "skip_full",
    "skip-full": "skip_full",
    "skip full": "skip_full",
    "skipfull": "skip_full",
    "full+skip": "skip_full",
    "full-skip": "skip_full",
    "full skip": "skip_full",
    "fullskip": "skip_full",
    "nofullconfirm": "skip_full",
    "no-confirm-full": "skip_full",
    "current_chat": "send",
    "allowed_peers": "send",
    "any_peer": "full",
    "eval": "eval",
    "heroku_eval": "eval",
    "eval_only": "eval",
}

CODEX_TG_ACTION_ALIASES = {
    "session.ask_user": "telegram_ask_user",
    "session.user.ask": "telegram_ask_user",
    "utility.ask_user": "telegram_ask_user",
    "ask_user": "telegram_ask_user",
    "telegram_ask_user": "telegram_ask_user",
    "session.script.run": "telegram_script",
    "session.script": "telegram_script",
    "tg_script": "telegram_script",
    "eval_lite": "telegram_script",
    "telegram_eval_lite": "telegram_script",
    "telegram_script": "telegram_script",
    "session.chat.interact": "telegram_chat_interact",
    "session.chat.dialogue": "telegram_chat_interact",
    "session.chat.talk": "telegram_chat_interact",
    "session.chat": "telegram_chat_interact",
    "session.message.chat": "telegram_chat_interact",
    "telegram_chat_interact": "telegram_chat_interact",
    "telegram_chat_dialogue": "telegram_chat_interact",
    "telegram_chat": "telegram_chat_interact",
    "chat_interact": "telegram_chat_interact",
    "chat": "telegram_chat_interact",
    "session.memory.search": "telegram_memory_search",
    "session.themes.search": "telegram_memory_search",
    "telegram_memory_search": "telegram_memory_search",
    "telegram_themes_search": "telegram_memory_search",
    "telegram_bridge_actions": "telegram_bridge_actions_list",
    "telegram_actions_list": "telegram_bridge_actions_list",
    "heroku_eval": "telegram_eval",
    "tg_eval": "telegram_eval",
    "session.telegram.eval": "telegram_eval",
    "telegram_python_eval": "telegram_eval",
    "telegram_command_eval": "telegram_eval",
    "tg_send": "telegram_send",
    "session.reply.attach": "telegram_rich_attach",
    "telegram_rich_attach": "telegram_rich_attach",
    "rich_attach": "telegram_rich_attach",
    "session.message.rich_send": "telegram_rich_send",
    "telegram_rich_send": "telegram_rich_send",
    "rich_send": "telegram_rich_send",
    "telegram_schedule_send": "telegram_scheduled_send",
    "telegram_forward": "telegram_message_forward",
    "telegram_copy": "telegram_message_copy",
    "telegram_mentions": "telegram_mentions_send",
    "telegram_mention": "telegram_mentions_send",
    "telegram_tag": "telegram_mentions_send",
    "telegram_ping": "telegram_mentions_send",
    "telegram_channel_delete": "telegram_peer_delete",
    "telegram_group_delete": "telegram_peer_delete",
    "telegram_chat_delete": "telegram_peer_delete",
    "telegram_block": "telegram_user_block",
    "telegram_unblock": "telegram_user_unblock",
    "telegram_user_blacklist_add": "telegram_user_block",
    "telegram_user_blacklist_remove": "telegram_user_unblock",
    "telegram_history_clear": "telegram_history_delete",
    "telegram_chat_history_delete": "telegram_history_delete",
    "telegram_dialog_history_delete": "telegram_history_delete",
    "telegram_conversation_delete": "telegram_history_delete",
    "telegram_invite_link_revoke": "telegram_invite_link_delete",
    "telegram_invite_link_remove": "telegram_invite_link_delete",
    "telegram_chat_recent_actions": "telegram_recent_actions",
    "telegram_chat_stats": "telegram_stats",
    "telegram_chat_message_stats": "telegram_message_stats",
    "telegram_top_posters": "telegram_message_stats",
    "telegram_top_senders": "telegram_message_stats",
    "telegram_message_read": "telegram_message_get",
    "telegram_messages_get": "telegram_message_get",
    "telegram_message_link": "telegram_message_links",
    "telegram_message_links": "telegram_message_links",
    "telegram_message_thread": "telegram_message_replies_list",
    "telegram_message_replies": "telegram_message_replies_list",
    "telegram_message_comments": "telegram_message_replies_list",
    "telegram_message_reactions": "telegram_message_reactions_list",
    "telegram_message_reactors": "telegram_message_reactions_list",
    "telegram_pinned_messages": "telegram_pinned_messages_list",
    "telegram_messages_pinned": "telegram_pinned_messages_list",
    "telegram_chat_analyze": "telegram_chat_analysis",
    "telegram_group_analyze": "telegram_chat_analysis",
    "telegram_peer_chat_analyze": "telegram_chat_analysis",
    "telegram_user_analyze": "telegram_user_analysis",
    "telegram_profile_analyze": "telegram_user_analysis",
    "telegram_peer_analyze": "telegram_user_analysis",
    "telegram_flow": "telegram_smart_flow",
    "telegram_actions": "telegram_smart_flow",
    "telegram_batch": "telegram_smart_flow",
    "smartflow": "telegram_smart_flow",
    "smart_flow": "telegram_smart_flow",
    "flow": "telegram_smart_flow",
    "telegram_chat_photo_set": "telegram_chat_avatar_set",
    "telegram_chat_photo_remove": "telegram_chat_photo_remove",
    "telegram_album_send": "telegram_media_group_send",
    "telegram_media_album_send": "telegram_media_group_send",
    "telegram_message_reply_batch": "telegram_reply_batch",
    "telegram_found_module_send": "telegram_found_module_send",
    "telegram_module_send": "telegram_found_module_send",
    "telegram_module_file_send": "telegram_found_module_send",
    "telegram_react": "telegram_message_react",
    "telegram_unreact": "telegram_message_react",
    "session.message.click": "telegram_message_click",
    "telegram_message_click": "telegram_message_click",
    "telegram_button_click": "telegram_message_click",
    "button_click": "telegram_message_click",
    "click_button": "telegram_message_click",
    "telegram_message_reply": "telegram_reply_batch",
    "telegram_pin_batch": "telegram_message_pin_batch",
    "telegram_unpin_batch": "telegram_message_pin_batch",
    "telegram_topics_list": "telegram_topic_list",
    "telegram_message_translate": "telegram_message_translate",
    "telegram_translate_message": "telegram_message_translate",
    "telegram_poll_close": "telegram_poll_stop",
    "telegram_poll_finish": "telegram_poll_stop",
    "telegram_member_mute": "telegram_member_mute",
    "telegram_mute": "telegram_member_mute",
    "telegram_member_unmute": "telegram_member_unban",
    "telegram_unmute": "telegram_member_unban",
    "telegram_join": "telegram_chat_join",
    "telegram_leave": "telegram_chat_leave",
    "telegram_accept_invite": "telegram_invite_accept",
    "telegram_dialog_read": "telegram_dialog_read",
    "telegram_dialog_archive": "telegram_dialog_archive",
    "telegram_dialog_unarchive": "telegram_dialog_unarchive",
    "telegram_dialog_mute": "telegram_dialog_mute",
    "telegram_dialog_unmute": "telegram_dialog_unmute",
    "telegram_dialog_pin": "telegram_dialog_pin",
    "telegram_dialog_unpin": "telegram_dialog_unpin",
    "telegram_dialog_delete": "telegram_dialog_delete",
    "telegram_dialog_remove": "telegram_dialog_delete",
    "telegram_dialog_mark_unread": "telegram_dialog_mark_unread",
    "telegram_dialog_folder_set": "telegram_dialog_folder_set",
    "telegram_dialog_folder_list": "telegram_dialog_folder_list",
    "telegram_member_request_list": "telegram_member_request_list",
    "telegram_member_request_approve": "telegram_member_request_approve",
    "telegram_member_request_reject": "telegram_member_request_reject",
    "telegram_member_request_approve_all": "telegram_member_request_approve_all",
    "telegram_member_request_reject_all": "telegram_member_request_reject_all",
}

CODEX_TG_V2_ACTION_GROUPS = {
    "lookup": (
        "session.bridge.actions",
        "session.dialogs.list",
        "session.dialog.folder.list",
        "session.lookup",
        "session.chat.info",
        "session.chat.analyze",
        "session.peer.info",
        "session.user.info",
        "session.user.analyze",
        "session.self.info",
        "session.participants.list",
        "session.member.request.list",
        "session.recent_actions",
        "session.stats.peer",
        "session.stats.messages",
        "session.flow.run",
        "session.script.run",
        "session.message.get",
        "session.message.link",
        "session.message.replies",
        "session.message.reactions.list",
        "session.message.pinned.list",
        "session.topic.list",
        "session.chat.owner",
        "session.member.permissions",
        "session.drafts.list",
        "session.poll.results",
        "session.stickers.my_packs",
        "session.emoji.packs.list",
    ),
    "send": (
        "session.message.send",
        "session.message.rich_send",
        "session.reply.attach",
        "session.message.schedule",
        "session.message.forward",
        "session.message.copy",
        "session.message.edit",
        "session.message.reply",
        "session.message.react",
        "session.message.click",
        "session.message.unreact",
        "session.message.translate",
        "session.message.search",
        "session.flow.run",
        "session.module.send",
        "session.message.delete",
        "session.messages.delete",
        "session.message.pin",
        "session.message.unpin",
        "session.message.pin_batch",
        "session.media.group_send",
        "session.mentions.send",
        "session.poll.create",
        "session.poll.stop",
        "session.profile.photos.send",
        "session.profile.music.send",
        "session.dialog.read",
        "session.typing.send",
        "session.poll.vote",
        "session.bot.start",
        "session.location.send",
        "session.venue.send",
        "session.contact.send",
        "session.dice.send",
        "session.sticker.send",
        "session.sticker.send_by_pack",
        "session.emoji.packs.send",
        "session.draft.set",
        "session.draft.clear",
        "session.reaction.paid.send",
        "session.message.unpin_all",
        "session.global.search",
        "session.user.common_chats",
        "session.inline.query",
    ),
    "manage": (
        "session.channel.create",
        "session.emoji.packs.add",
        "session.emoji.packs.remove",
        "session.group.create",
        "session.chat.create",
        "session.chat.delete",
        "session.chat.history.delete",
        "session.chat.edit",
        "session.chat.title.set",
        "session.chat.about.set",
        "session.chat.username.set",
        "session.chat.username.clear",
        "session.chat.reactions.set",
        "session.chat.reactions.enable_all",
        "session.chat.reactions.disable",
        "session.chat.reactions.clear",
        "session.chat.forum.set",
        "session.chat.avatar.set",
        "session.chat.avatar.remove",
        "session.chat.join",
        "session.chat.leave",
        "session.invite.accept",
        "session.invite.link.create",
        "session.invite.link.edit",
        "session.invite.link.delete",
        "session.invite.link.reset",
        "session.topic.manage",
        "session.topic.create",
        "session.topic.edit",
        "session.topic.rename",
        "session.topic.open",
        "session.topic.close",
        "session.topic.delete",
        "session.topic.hide",
        "session.topic.unhide",
        "session.admin.add",
        "session.admin.remove",
        "session.member.invite",
        "session.member.ban",
        "session.member.mute",
        "session.member.unban",
        "session.member.kick",
        "session.member.request.approve",
        "session.member.request.reject",
        "session.member.request.approve_all",
        "session.member.request.reject_all",
        "session.permissions.default",
        "session.dialog.archive",
        "session.dialog.unarchive",
        "session.dialog.mute",
        "session.dialog.unmute",
        "session.dialog.pin",
        "session.dialog.unpin",
        "session.dialog.delete",
        "session.dialog.mark_unread",
        "session.dialog.folder.set",
        "session.chat.slowmode.set",
        "session.chat.boost.apply",
    ),
    "full": (
        "session.contact.add",
        "session.contact.delete",
        "session.user.block",
        "session.user.unblock",
        "session.self.profile.update",
        "session.self.username.check",
        "session.self.username.set",
        "session.account.status.set",
        "session.account.ttl.get",
        "session.account.ttl.set",
        "session.account.authorizations.list",
        "session.account.authorization.revoke",
        "session.account.privacy.get",
        "session.account.privacy.set",
        "session.account.notify.get",
        "session.account.notify.set",
        "session.account.notify.reset",
        "session.account.content.get",
        "session.account.content.set",
        "session.account.global_privacy.get",
        "session.account.global_privacy.set",
        "session.account.web_browser.get",
        "session.account.web_browser.set",
        "session.account.settings.set",
        "session.account.default_emoji_statuses.get",
        "session.account.recent_emoji_statuses.get",
        "session.account.recent_emoji_statuses.clear",
        "session.account.connected_bots.list",
        "session.account.web_authorizations.list",
        "session.account.web_authorization.revoke",
        "session.account.web_authorizations.reset",
        "session.account.contact_signup.get",
        "session.account.contact_signup.set",
        "session.account.reactions_notify.get",
        "session.account.emoji_status.set",
        "session.account.emoji_status.clear",
        "session.account.color.set",
        "session.account.birthday.set",
        "session.account.birthday.clear",
        "session.account.personal_channel.set",
        "session.stickerset.install",
        "session.stickerset.uninstall",
        "session.default_reaction.set",
        "session.user.photos",
        "session.message.history",
        "session.self.profile_photo.set",
        "session.self.profile_photo.remove",
        "session.scheduled.list",
        "session.scheduled.delete",
        "session.scheduled.send_now",
        "session.story.list",
        "session.story.view",
        "session.story.send",
        "session.story.delete",
        "session.gifts.available",
        "session.gifts.saved",
        "session.business.intro.set",
        "session.business.location.set",
        "session.business.away_message.set",
        "session.business.away_message.clear",
        "session.business.greeting_message.set",
        "session.business.greeting_message.clear",
        "session.business.work_hours.set",
        "session.business.work_hours.clear",
        "session.dialogs.search",
        "session.blocked.list",
        "session.top_peers.list",
        "session.user.resolve_phone",
        "session.gif.list",
        "session.gif.save",
        "session.gif.unsave",
        "session.sticker.recent.list",
        "session.sticker.recent.clear",
        "session.folder.create",
        "session.folder.delete",
        "session.emoji.packs.clear",
        "session.gift.upgrade",
        "session.command.eval",
    ),
}

CODEX_TG_CYR_TO_LAT_MAP = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "ґ": "g",
    "д": "d",
    "е": "e",
    "ё": "e",
    "є": "e",
    "ж": "zh",
    "з": "z",
    "и": "i",
    "і": "i",
    "ї": "yi",
    "й": "y",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "h",
    "ц": "c",
    "ч": "ch",
    "ш": "sh",
    "щ": "sch",
    "ъ": "",
    "ы": "y",
    "ь": "",
    "э": "e",
    "ю": "yu",
    "я": "ya",
}

if _loaded_aliases:
    CODEX_TG_ACTION_ALIASES.update(_loaded_aliases)

DB_GEMINI_BRIDGE_MEMORY_KEY = "bridge_tool_memory"
DB_GEMINI_BRIDGE_STATE_KEY = "bridge_chat_state"
BRIDGE_MEMORY_ITEMS = 20
BRIDGE_MEMORY_MAX_CHARS = 700

BRIDGE_TOOL_NAME = "telegram_bridge"
BRIDGE_TOOL_DESCRIPTION = (
    "Execute a Telegram action and receive its observation. Use action=utility.list_tools with "
    "arguments.query/offset/limit to discover tools; use action=utility.tool_help with arguments.tool "
    "for the exact schema. Act only on the owner's request."
)
BRIDGE_TOOL_PARAMETERS = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "description": "Bridge tool name, e.g. utility.list_tools"},
        "arguments": {"type": "object", "description": "Arguments of that tool, see utility.tool_help"},
    },
    "required": ["action", "arguments"],
}
BRIDGE_OPENAI_TOOLS = [{
    "type": "function",
    "function": {"name": BRIDGE_TOOL_NAME, "description": BRIDGE_TOOL_DESCRIPTION, "parameters": BRIDGE_TOOL_PARAMETERS},
}]
BRIDGE_ANTHROPIC_TOOLS = [{"name": BRIDGE_TOOL_NAME, "description": BRIDGE_TOOL_DESCRIPTION, "input_schema": BRIDGE_TOOL_PARAMETERS}]
BRIDGE_NATIVE_HINT = "Call the telegram_bridge tool with action and arguments; its observation comes back as the tool result."
BRIDGE_TEXT_HINT = (
    'To act in Telegram, reply with only one JSON object: {"action": "<tool>", ...arguments}. '
    'Example for sending a prepared file/photo: {"action": "session.message.send", "target": "current_chat", "path": "/path/to/file", "caption": "..."}. '
    'Example for sending text: {"action": "session.message.send", "target": "current_chat", "text": "..."}. '
    "The observation comes back in the next message. When the task is done, answer in plain prose without JSON."
)
BRIDGE_TEXT_OBSERVATION_PROMPT = (
    "Observation: {}\nContinue the original task from this observation. "
    "Do not repeat completed writes. When done, answer in prose without JSON."
)
BRIDGE_TEXT_PROVIDERS = frozenset({"perplexity"})
BRIDGE_DISABLED_ACTIONS = frozenset({
    "telegram_account_web_authorizations_list",
    "telegram_account_web_authorization_revoke",
    "telegram_account_web_authorizations_reset",
    "telegram_reaction_paid_send",
})
BRIDGE_CRITICAL_ACTIONS = {
    "telegram_admin_set": "права админа в твоём чате",
    "telegram_admin_remove": "права админа в твоём чате",
    "telegram_self_username_set": "твой юзернейм (старый могут занять)",
    "telegram_chat_username_set": "юзернейм чата (старый могут занять)",
    "telegram_chat_username_clear": "юзернейм чата (его могут занять)",
    "telegram_account_privacy_set": "приватность аккаунта",
    "telegram_account_global_privacy_set": "приватность аккаунта",
    "telegram_account_ttl_set": "срок самоудаления аккаунта",
    "telegram_history_delete": "удаление истории чата",
    "telegram_dialog_delete": "удаление чата",
    "telegram_peer_delete": "удаление чата",
    "telegram_chat_leave": "выход из чата (в своём канале можно потерять владение)",
    "telegram_skill_create": "навык попадёт в подсказки всех будущих запросов во всех чатах",
    "telegram_skill_delete": "удаление навыка",
    "telegram_skill_clear": "удаление всех навыков",
}
BRIDGE_SENSITIVE_BOTS = ("BotFather", "wallet", "CryptoBot", "send", "xrocket", "tonRocketBot", "CryptoTestnetBot")
BRIDGE_BOTFATHER_ID = 93372553
_SUBJECT_TARGET_ACTIONS = frozenset({"telegram_profile_photos_send", "telegram_profile_music_send"})
BRIDGE_CHAT_REF_KEYS = (
    "target", "deliver_target", "source_target", "search_target", "pick_user_from",
    "peer", "chat", "send_to", "deliver_to", "forward_to",
)
BRIDGE_CURRENT_CHAT_REFS = frozenset({"", "current_chat", "this_chat", "here", "current"})
BRIDGE_SELF_REFS = frozenset({"me", "self", "saved", "saved_messages"})
BRIDGE_REPLY_REFS = frozenset({"reply_user", "reply_sender", "replied_user", "reply_author"})
BRIDGE_ACCOUNT_WIDE_SCOPES = frozenset({"account", "global", "all", "dialogs", "everywhere"})
BRIDGE_ACCOUNT_WIDE_ACTIONS = frozenset({"telegram_global_search"})
BRIDGE_PREVIEW_FIELD_CHARS = 300


@dataclasses.dataclass(frozen=True)
class BridgeRequest:

    source_message_id: int = 0
    reply_context: dict = dataclasses.field(default_factory=dict)
    chat_id: int = 0
    chat_title: str = ""
    chat_type: str = ""
    topic_id: int = 0
    origin_chat_id: int = 0
    origin_message_id: int = 0
    provider: str = ""
    agy_conv_id: str = ""


_BRIDGE_REQUEST = contextvars.ContextVar("gemini_bridge_request", default=None)


def build_google_bridge_tool(types_mod):
    return types_mod.Tool(
        function_declarations=[
            types_mod.FunctionDeclaration(
                name=BRIDGE_TOOL_NAME,
                description=BRIDGE_TOOL_DESCRIPTION,
                parameters_json_schema=BRIDGE_TOOL_PARAMETERS,
            )
        ]
    )


