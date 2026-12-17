"""Мост: извлечение и проверка параметров действия по схеме."""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ALIAS_GROUPS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("user", ("user",)),
    ("text", ("text", "message", "content", "body", "msg")),
    ("code", ("code", "python", "expr", "expression", "script", "source")),
    ("texts", ("texts", "message_texts", "send_texts")),
    ("path", ("path", "file_path", "filepath", "file")),
    ("paths", ("paths", "files", "attachments")),
    ("filename", ("filename",)),
    ("caption", ("caption",)),
    ("summary", ("summary",)),
    ("phone", ("phone",)),
    ("first_name", ("first_name",)),
    ("last_name", ("last_name",)),
    (
        "reveal_sensitive",
        (
            "reveal_sensitive",
            "full_sensitive",
            "sensitive",
            "include_private",
            "private_info",
            "show_phone",
        ),
    ),
    ("only_fields", ("only_fields", "fields", "field", "focus_field")),
    ("title", ("title",)),
    ("about", ("about",)),
    ("query", ("query",)),
    ("queries", ("queries", "query_variants")),
    ("search_mode", ("search_mode", "mode")),
    ("module_search", ("module_search", "module_catalog", "catalog_search")),
    ("skip_current_chat", ("skip_current_chat", "exclude_current_chat")),
    ("prefer_files", ("prefer_files", "include_files")),
    ("question", ("question",)),
    ("explanation", ("explanation",)),
    ("deliver_target", ("deliver_target",)),
    ("source_target", ("source_target", "from_target", "source_peer", "search_target")),
    ("pick_user_from", ("pick_user_from", "select_user_from", "source_chat", "from_chat")),
    ("pick_strategy", ("pick_strategy", "selection", "user_picker")),
    ("rank", ("rank", "admin_title")),
    ("link", ("link", "invite_link")),
    ("username", ("username", "public_username")),
    ("key", ("key", "privacy_key", "setting")),
    ("mode", ("mode", "privacy_mode", "value")),
    ("scope", ("scope", "notify_scope", "peer_scope")),
    ("hash", ("hash", "auth_hash", "session_hash")),
    ("days", ("days", "ttl_days", "account_days")),
    ("sensitive_enabled", ("sensitive_enabled", "sensitive", "sensitive_content")),
    ("avatar_url", ("avatar_url", "url")),
    ("download", ("download",)),
    ("reactions", ("reactions",)),
    ("reactions_mode", ("reactions_mode", "available_reactions")),
    ("options", ("options",)),
    ("users", ("users",)),
    ("operation", ("operation", "op", "topic_action")),
    ("topic_id", ("topic_id", "topic", "topic_ref", "topic_name")),
    ("folder_id", ("folder_id", "folder", "dialog_folder")),
    ("reaction", ("reaction", "emoji")),
    ("random_reaction", ("random_reaction", "random")),
    ("remove_reaction", ("remove_reaction", "clear_reaction")),
    (
        "users_from_reactions",
        (
            "users_from_reactions",
            "users_from_reactors",
            "from_reactions",
            "from_reactors",
            "reactors_only",
        ),
    ),
    (
        "users_from_silence",
        (
            "users_from_silence",
            "users_from_inactive",
            "inactive_users",
            "silent_users",
            "members_without_messages",
            "quiet_users",
        ),
    ),
    ("link_preview", ("link_preview",)),
    ("top", ("top", "top_n", "show")),
    ("message_id", ("message_id", "id")),
    ("message_ids", ("message_ids", "ids")),
    ("rights", ("rights",)),
    ("permissions", ("permissions",)),
    ("request_needed", ("request_needed", "join_request", "creates_join_request")),
    ("revoked", ("revoked", "revoke")),
    ("one_time", ("one_time", "single_use")),
    ("forum_enabled", ("forum_enabled", "topics_enabled", "topics")),
    ("reactions_enabled", ("reactions_enabled",)),
    ("admins_only", ("admins_only", "only_admins", "mention_admins")),
    ("just_clear", ("just_clear", "clear_only", "keep_dialog")),
    ("language", ("language", "target_language", "lang", "locale")),
    ("schedule_date", ("schedule_date", "schedule_at", "when", "send_at")),
    ("schedule_in_seconds", ("schedule_in_seconds", "delay_seconds", "in_seconds")),
    ("schedule_in_minutes", ("schedule_in_minutes", "delay_minutes", "in_minutes", "minutes")),
    ("schedule_in_hours", ("schedule_in_hours", "delay_hours", "in_hours", "hours")),
    (
        "reply_with_translation",
        ("reply_with_translation", "reply_translation", "send_reply", "reply_translated"),
    ),
    ("use_reply_media", ("use_reply_media", "reply_media")),
    ("anonymous", ("anonymous",)),
    ("multiple_choice", ("multiple_choice",)),
    ("quiz", ("quiz",)),
    ("share_phone", ("share_phone",)),
    ("include_bots", ("include_bots",)),
    ("include_self", ("include_self",)),
    ("until_date", ("until_date",)),
    ("expire_date", ("expire_date",)),
    ("expire_in_seconds", ("expire_in_seconds", "duration_seconds", "mute_seconds", "ttl")),
    ("message_scan_limit", ("message_scan_limit", "scan_messages", "history_limit", "message_limit")),
    ("participant_limit", ("participant_limit", "members_limit", "user_limit")),
    ("usage_limit", ("usage_limit", "member_limit")),
    ("limit", ("limit",)),
    ("reply_to_source", ("reply_to_source",)),
    ("skip_output", ("skip_output", "skip_result", "silent", "no_output")),
    ("timeout", ("timeout", "timeout_seconds", "seconds")),
    ("force_document", ("force_document",)),
    ("voice_note", ("voice_note",)),
    ("video_note", ("video_note",)),
    ("supports_streaming", ("supports_streaming",)),
    ("repeat", ("repeat", "times", "send_count", "count")),
    ("parallel_repeat", ("parallel_repeat", "parallel_send", "simultaneous", "concurrent")),
    ("parallel_limit", ("parallel_limit", "concurrency")),
    ("notify", ("notify",)),
    ("separate_messages", ("separate_messages", "separate", "one_per_message", "split_messages")),
    ("reply_text", ("reply_text", "reply_message")),
    ("reply_count", ("reply_count", "count", "times", "repeat")),
    ("reply_range", ("reply_range", "times_range", "repeat_range")),
    ("reply_min", ("reply_min", "min_times", "min_count")),
    ("reply_max", ("reply_max", "max_times", "max_count")),
    ("reply_all", ("reply_all", "all_matches", "reply_every_match", "reply_all_found")),
    ("batch_count", ("batch_count", "pick_count", "select_count", "react_count", "count", "times")),
    ("batch_range", ("batch_range", "pick_range", "select_range", "react_range", "range")),
    ("batch_min", ("batch_min", "pick_min", "select_min", "react_min", "min_count", "min_times")),
    ("batch_max", ("batch_max", "pick_max", "select_max", "react_max", "max_count", "max_times")),
    ("batch_all", ("batch_all", "pick_all", "select_all", "react_all", "all_matches")),
)

_STR_FIELDS: Tuple[str, ...] = (
    "link",
    "username",
    "key",
    "mode",
    "scope",
    "avatar_url",
    "pick_strategy",
    "reactions_mode",
    "operation",
    "reaction",
    "summary",
    "phone",
    "first_name",
    "last_name",
    "title",
    "about",
    "query",
    "search_mode",
    "question",
    "explanation",
    "rank",
    "reply_text",
    "language",
)

_INT_OR_STR_FIELDS: Tuple[str, ...] = (
    "hash",
    "days",
    "topic_id",
    "reply_count",
    "reply_range",
    "reply_min",
    "reply_max",
    "batch_count",
    "batch_range",
    "batch_min",
    "batch_max",
    "repeat",
    "parallel_limit",
    "timeout",
    "schedule_in_seconds",
    "schedule_in_minutes",
    "schedule_in_hours",
    "message_scan_limit",
    "participant_limit",
)

_STRICT_INT_FIELDS: Tuple[str, ...] = (
    "folder_id",
    "limit",
    "top",
    "usage_limit",
    "expire_in_seconds",
    "message_id",
)

_BOOL_OR_STR_FIELDS: Tuple[str, ...] = (
    "reply_all",
    "batch_all",
    "module_search",
    "skip_current_chat",
    "prefer_files",
)

_STRICT_BOOL_WORDS = frozenset({"true", "false", "1", "0", "yes", "no"})

_STRICT_BOOL_FIELDS: Tuple[str, ...] = (
    "reply_to_source",
    "force_document",
    "voice_note",
    "video_note",
    "supports_streaming",
    "anonymous",
    "multiple_choice",
    "quiz",
    "share_phone",
    "reveal_sensitive",
    "notify",
    "include_bots",
    "include_self",
    "request_needed",
    "revoked",
    "one_time",
    "forum_enabled",
    "reactions_enabled",
    "sensitive_enabled",
    "admins_only",
    "separate_messages",
    "just_clear",
    "reply_with_translation",
    "use_reply_media",
    "random_reaction",
    "remove_reaction",
    "users_from_reactions",
    "users_from_silence",
    "link_preview",
    "skip_output",
)

_LIST_OR_STR_FIELDS: Tuple[str, ...] = (
    "paths",
    "queries",
    "only_fields",
    "reactions",
)

_ABSENT_MEANS_UNCHANGED = ("first_name", "last_name", "about", "username")

_SELF_INFO_RAW_NAMES = frozenset(
    {"session.self.info", "session.me.info", "session.account.info"}
)

_ALLOWED_TOPIC_OPS = frozenset(
    {"list", "create", "edit", "rename", "close", "open", "delete", "hide", "unhide"}
)

_BATCH_MESSAGE_ACTIONS = frozenset(
    {
        "telegram_message_forward",
        "telegram_message_copy",
        "telegram_message_pin_batch",
        "telegram_poll_stop",
        "telegram_message_translate",
    }
)

_USER_TARGET_MOD_ACTIONS = frozenset(
    {
        "telegram_admin_set",
        "telegram_admin_remove",
        "telegram_member_ban",
        "telegram_member_mute",
        "telegram_member_unban",
        "telegram_member_kick",
        "telegram_user_block",
        "telegram_user_unblock",
    }
)

_MODULE_SEARCH_MARKERS: Tuple[str, ...] = (
    "модул",
    "module",
    "плагин",
    "plugin",
    "аддон",
    "addon",
    "скрипт",
    "script",
    "hikka",
    "heroku",
    "fheta",
    "fhёta",
)


_OPTIONS_POLL = frozenset({"telegram_poll", "telegram_poll_send"})
_OPTIONS_VOTE = frozenset({"telegram_poll_vote"})
_OPTIONS_AS_GIVEN = frozenset({"telegram_ask_user"})


def parse_optional_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if value is not None and str(value).strip().lstrip("-").isdigit():
        return int(str(value).strip())
    return None


def is_int_or_numeric_str(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (
        isinstance(value, str) and str(value).strip().lstrip("-").isdigit()
    )


def split_text_list(
    value: Any, *, sep_pattern: str = r"[\n,]", lower: bool = False
) -> List[str]:
    if isinstance(value, str):
        items = [item.strip() for item in re.split(sep_pattern, value) if item.strip()]
    elif isinstance(value, (list, tuple, set)):
        items = [str(item).strip() for item in value if str(item).strip()]
    else:
        return []
    return [item.lower() for item in items] if lower else items


def pick_first(action: Dict[str, Any], keys: Sequence[str], default: Any = None) -> Any:
    for key in keys:
        if key in action and action[key] is not None:
            return action[key]
    return default


def unwrap_flow_envelope(action: Dict[str, Any]) -> Dict[str, Any]:
    if "action" not in action and isinstance(action.get("telegram_action"), dict):
        action = dict(action["telegram_action"])
    if isinstance(action, dict) and "action" not in action:
        flow_steps = None
        if isinstance(action.get("steps"), list):
            flow_steps = action.get("steps")
        elif isinstance(action.get("actions"), list):
            flow_steps = action.get("actions")
        elif isinstance(action.get("parallel"), list):
            flow_steps = [
                {
                    "parallel": action.get("parallel"),
                    "save_as": str(action.get("save_as") or "parallel").strip()
                    or "parallel",
                    "parallel_limit": action.get("parallel_limit"),
                    "continue_on_error": bool(action.get("continue_on_error")),
                }
            ]
        elif isinstance(action.get("flow"), dict):
            flow = dict(action.get("flow") or {})
            if (
                isinstance(flow.get("steps"), list)
                or isinstance(flow.get("actions"), list)
                or isinstance(flow.get("parallel"), list)
            ):
                return {"action": "session.flow.run", **flow}
        if flow_steps is not None:
            return {**action, "action": "session.flow.run", "steps": flow_steps}
    return action


def normalize_smart_flow_action(
    action: Dict[str, Any], action_name: str, *, max_steps_cap: int
) -> Optional[Dict[str, Any]]:
    flow = action.get("flow") if isinstance(action.get("flow"), dict) else action
    steps = flow.get("steps") or flow.get("actions")
    if not isinstance(steps, list) or not steps:
        parallel_steps = flow.get("parallel")
        if isinstance(parallel_steps, list) and parallel_steps:
            steps = [
                {
                    "parallel": parallel_steps,
                    "save_as": str(flow.get("save_as") or "parallel").strip()
                    or "parallel",
                    "parallel_limit": flow.get("parallel_limit"),
                    "continue_on_error": bool(flow.get("continue_on_error")),
                }
            ]
    if not isinstance(steps, list) or not steps:
        return None
    normalized_steps = [
        dict(step) for step in steps[:max_steps_cap] if isinstance(step, dict)
    ]
    if not normalized_steps:
        return None
    try:
        max_steps = int(
            flow.get("max_steps") or min(len(normalized_steps), max_steps_cap)
        )
    except Exception:
        max_steps = min(len(normalized_steps), max_steps_cap)
    return {
        "action": action_name,
        "target": "current_chat",
        "summary": str(action.get("summary") or flow.get("summary") or "").strip(),
        "steps": normalized_steps,
        "parallel": flow.get("parallel") if flow.get("parallel") is True else None,
        "mode": str(flow.get("mode") or "").strip().lower(),
        "continue_on_error": bool(flow.get("continue_on_error")),
        "parallel_limit": flow.get("parallel_limit"),
        "max_steps": max(1, min(max_steps, max_steps_cap)),
    }


def extract_raw_action_fields(
    action: Dict[str, Any], action_name: str, raw_action_name: str
) -> Tuple[str, Dict[str, Any]]:
    target = pick_first(action, ("target", "peer"))
    if raw_action_name in _SELF_INFO_RAW_NAMES and not str(target or "").strip():
        target = "me"
    elif raw_action_name == "session.chat.info" and not str(target or "").strip():
        target = "current_chat"
    elif raw_action_name == "session.user.info" and not str(target or "").strip():
        target = pick_first(
            action, ("user", "target_user", "peer_user"), "current_chat"
        )
    if not str(target or "").strip():
        target = "current_chat"

    fields: Dict[str, Any] = {
        canonical: pick_first(action, aliases)
        for canonical, aliases in ALIAS_GROUPS
    }
    fields["target"] = target
    fields["raw_url"] = action.get("url")

    if fields["code"] is None and action_name == "telegram_eval":
        fields["code"] = fields["text"]

    if (
        fields["texts"] is None
        and action_name in {"telegram_send", "telegram_scheduled_send"}
        and isinstance(action.get("messages"), (list, tuple, set, str))
    ):
        fields["texts"] = action.get("messages")

    if fields["reveal_sensitive"] is None:
        if raw_action_name in _SELF_INFO_RAW_NAMES or str(target or "").strip().lower() in {
            "me",
            "self",
            "myself",
            "я",
        }:
            fields["reveal_sensitive"] = True

    keywords = action.get("keywords")
    if fields["query"] is None:
        fields["query"] = pick_first(
            action, ("search_query", "search_term", "search_terms", "term"), keywords
        )
    if fields["queries"] is None:
        fields["queries"] = pick_first(action, ("search_queries", "terms"))
    if fields["queries"] is None and isinstance(keywords, (list, tuple, set)):
        fields["queries"] = keywords

    if action_name == "telegram_message_search":
        q_val = fields["query"]
        if isinstance(q_val, (list, tuple, set)):
            q_items = [str(item).strip() for item in q_val if str(item).strip()]
            if fields["queries"] is None:
                fields["queries"] = q_items
            fields["query"] = " ".join(q_items)
        elif isinstance(q_val, dict):
            nested_query = (
                q_val.get("query")
                or q_val.get("search_query")
                or q_val.get("term")
                or q_val.get("keywords")
            )
            if isinstance(nested_query, (list, tuple, set)):
                q_items = [
                    str(item).strip() for item in nested_query if str(item).strip()
                ]
                if fields["queries"] is None:
                    fields["queries"] = q_items
                fields["query"] = " ".join(q_items)
            else:
                fields["query"] = nested_query

    if raw_action_name == "session.account.online" and not str(fields["mode"] or "").strip():
        fields["mode"] = "online"
    elif raw_action_name == "session.account.offline" and not str(fields["mode"] or "").strip():
        fields["mode"] = "offline"

    if action_name == "telegram_message_search" and (
        fields["reaction"] is not None
        or fields["reactions"] is not None
        or fields["random_reaction"] is not None
        or fields["remove_reaction"] is not None
    ):
        action_name = "telegram_message_react"

    return action_name, fields


def validate_raw_action_fields(fields: Dict[str, Any], action_name: str) -> None:
    if fields["text"] is not None and not isinstance(fields["text"], str):
        raise ValueError("telegram_send action field 'text' must be a string")
    if fields["texts"] is not None and not isinstance(
        fields["texts"], (list, tuple, set, str)
    ):
        raise ValueError("telegram_send action field 'texts' must be a list or string")
    if fields["path"] is not None and not isinstance(fields["path"], str):
        raise ValueError("telegram_send action field 'path' must be a string")
    if fields["code"] is not None and not isinstance(fields["code"], str):
        raise ValueError("telegram_eval action field 'code' must be a string")
    if fields["filename"] is not None and not isinstance(fields["filename"], str):
        raise ValueError("telegram_send action field 'filename' must be a string")
    if fields["caption"] is not None and not isinstance(fields["caption"], str):
        raise ValueError("telegram_send action field 'caption' must be a string")

    for name in _STR_FIELDS:
        val = fields[name]
        if val is not None and not isinstance(val, str):
            raise ValueError(f"telegram action field '{name}' must be a string")

    for name in _INT_OR_STR_FIELDS:
        val = fields[name]
        if val is not None and not isinstance(val, (int, str)):
            raise ValueError(
                f"telegram action field '{name}' must be an integer or string"
            )

    for name in _STRICT_INT_FIELDS:
        val = fields[name]
        if val is not None and not is_int_or_numeric_str(val):
            raise ValueError(f"telegram action field '{name}' must be an integer")

    for name in _BOOL_OR_STR_FIELDS:
        val = fields[name]
        if val is not None and not isinstance(val, (bool, str)):
            raise ValueError(
                f"telegram action field '{name}' must be boolean or string"
            )

    for name in _LIST_OR_STR_FIELDS:
        val = fields[name]
        if val is not None and not isinstance(val, (list, tuple, set, str)):
            raise ValueError(f"telegram action field '{name}' must be a list or string")

    if fields["schedule_date"] is not None and not isinstance(
        fields["schedule_date"], (int, str)
    ):
        raise ValueError(
            "telegram action field 'schedule_date' must be a unix timestamp or string"
        )
    if fields["expire_date"] is not None and not isinstance(
        fields["expire_date"], (int, str)
    ):
        raise ValueError(
            "telegram action field 'expire_date' must be a unix timestamp or ISO datetime string"
        )
    if fields["message_ids"] is not None and not isinstance(
        fields["message_ids"], (list, tuple, set, str, int)
    ):
        raise ValueError(
            "telegram action field 'message_ids' must be a list, string or integer"
        )

    options = fields["options"]
    if options is None or action_name in _OPTIONS_AS_GIVEN:
        pass
    elif action_name in _OPTIONS_POLL:
        if (
            not isinstance(options, list)
            or not options
            or not all(isinstance(item, str) and item.strip() for item in options)
        ):
            raise ValueError(
                "telegram action field 'options' must be a non-empty list of strings"
            )
    elif action_name in _OPTIONS_VOTE:
        items = options if isinstance(options, list) else [options]
        if not items or not all(
            (isinstance(item, int) and not isinstance(item, bool) and item >= 0)
            or (isinstance(item, str) and item.strip())
            for item in items
        ):
            raise ValueError(
                "telegram_poll_vote 'options' must be answer numbers from 0 or answer texts"
            )
        fields["options"] = items
    else:
        fields["options"] = None

    if fields["users"] is not None and not isinstance(
        fields["users"], (list, tuple, set, str, int, dict)
    ):
        raise ValueError(
            "telegram action field 'users' must be a list, string or integer"
        )
    if fields["rights"] is not None and not isinstance(fields["rights"], dict):
        raise ValueError("telegram action field 'rights' must be an object")
    if fields["permissions"] is not None and not isinstance(
        fields["permissions"], dict
    ):
        raise ValueError("telegram action field 'permissions' must be an object")

    for name in _STRICT_BOOL_FIELDS:
        val = fields[name]
        if val is not None and not isinstance(val, bool):
            if isinstance(val, str) and val.strip().lower() in _STRICT_BOOL_WORDS:
                continue
            raise ValueError(f"telegram_send action field '{name}' must be boolean")


def infer_search_flags(
    action_name: str,
    *,
    module_search: Any,
    skip_current_chat: Any,
    prefer_files: Any,
    target: str,
    query: Any,
    search_mode: Any,
    prompt_text: str,
) -> Tuple[bool, bool, bool]:
    inferred_module_search = (
        bool(module_search)
        if isinstance(module_search, bool)
        else str(module_search or "").strip().lower()
        in {"1", "true", "yes", "on", "module", "modules", "catalog"}
    )
    search_hint_lower = f"{prompt_text} {query or ''} {search_mode or ''}".lower()
    if action_name == "telegram_message_search" and any(
        marker in search_hint_lower for marker in _MODULE_SEARCH_MARKERS
    ):
        inferred_module_search = True

    skip_current_chat_bool = (
        bool(skip_current_chat)
        if isinstance(skip_current_chat, bool)
        else str(skip_current_chat or "").strip().lower()
        in {"1", "true", "yes", "on"}
    )
    prefer_files_bool = (
        bool(prefer_files)
        if isinstance(prefer_files, bool)
        else str(prefer_files or "").strip().lower() in {"1", "true", "yes", "on"}
    )
    if inferred_module_search:
        prefer_files_bool = True
        if (
            str(target or "").strip().lower()
            in {"all", "all_chats", "all_dialogs", "dialogs", "everywhere"}
            and skip_current_chat is None
        ):
            skip_current_chat_bool = True
    return inferred_module_search, skip_current_chat_bool, prefer_files_bool


def validate_action_requirements(
    action_name: str,
    fields: Dict[str, Any],
    *,
    action: Dict[str, Any],
    target: str,
    user: str,
    text_value: str,
    code: str,
    caption: str,
    path: str,
    path_list: List[str],
    text_items: List[str],
    user_list: List[str],
    reaction_list: List[str],
    message_ids_list: List[int],
    folder_id: Optional[int],
    has_batch_selector: bool,
    has_reaction_limit_selector: bool,
) -> str:
    query_str = str(fields["query"] or "").strip()
    title_str = str(fields["title"] or "").strip()
    operation = str(fields["operation"] or "").strip().lower()
    link = str(fields["link"] or "").strip()
    username = str(fields["username"] or "").strip()
    avatar_url = str(fields["avatar_url"] or "").strip()
    language = str(fields["language"] or "").strip()
    pick_user_from = str(fields["pick_user_from"] or "").strip()
    topic_ref = str(fields["topic_id"] or "").strip()
    reactions_mode = str(fields["reactions_mode"] or "").strip().lower()

    if action_name in {"telegram_eval", "telegram_script"} and not code:
        raise ValueError(f"{action_name} action requires non-empty code")
    if (
        action_name == "telegram_send"
        and not text_value
        and not text_items
        and not path
    ):
        raise ValueError("telegram_send action requires non-empty text or path")
    if (
        action_name == "telegram_scheduled_send"
        and not text_value
        and not text_items
        and not path
        and not path_list
    ):
        raise ValueError(
            "telegram_scheduled_send requires non-empty text, path or paths"
        )
    if action_name == "telegram_scheduled_send" and not (
        fields["schedule_date"]
        or fields["schedule_in_seconds"] is not None
        or fields["schedule_in_minutes"] is not None
        or fields["schedule_in_hours"] is not None
    ):
        raise ValueError(
            "telegram_scheduled_send requires schedule_date or schedule_in_seconds/minutes/hours"
        )
    if action_name == "telegram_mentions_send" and not (
        str(user or "").strip()
        or bool(user_list)
        or bool(fields["reply_to_source"])
        or bool(pick_user_from)
        or bool(fields["admins_only"])
        or has_batch_selector
        or str(target or "").strip() not in {"", "current_chat"}
    ):
        raise ValueError(
            "telegram_mentions_send requires user, users, reply_to_source, pick_user_from or admins_only"
        )
    if action_name == "telegram_media_group_send" and not path_list:
        raise ValueError("telegram_media_group_send requires non-empty paths")
    if action_name == "telegram_message_edit" and not message_ids_list:
        raise ValueError("telegram_message_edit requires non-empty message_id")
    if (
        action_name == "telegram_message_edit"
        and not text_value
        and not caption.strip()
    ):
        raise ValueError("telegram_message_edit requires non-empty text or caption")
    if (
        action_name == "telegram_reply_batch"
        and not str(fields["reply_text"] or "").strip()
    ):
        raise ValueError("telegram_reply_batch requires non-empty reply_text")
    if action_name == "telegram_reply_batch" and not (
        message_ids_list
        or query_str
        or bool(fields["reply_to_source"])
        or has_batch_selector
    ):
        raise ValueError(
            "telegram_reply_batch requires message_ids, query or reply_to_source"
        )

    reaction_str = str(fields["reaction"] or "").strip()
    reaction_clear_requested = (
        bool(fields["remove_reaction"])
        or operation in {"remove", "clear", "delete", "unset", "off"}
        or reaction_str.lower()
        in {"remove", "clear", "delete", "unset", "off", "none", "null"}
    )
    if action_name == "telegram_message_react" and not (
        reaction_str
        or reaction_list
        or bool(fields["random_reaction"])
        or reaction_clear_requested
    ):
        raise ValueError(
            "telegram_message_react requires reaction, reactions, random_reaction or remove_reaction"
        )
    if action_name == "telegram_message_react" and not (
        message_ids_list
        or query_str
        or bool(fields["reply_to_source"])
        or has_batch_selector
        or has_reaction_limit_selector
    ):
        raise ValueError(
            "telegram_message_react requires message_ids, query or reply_to_source"
        )

    if action_name in _BATCH_MESSAGE_ACTIONS and not (
        message_ids_list
        or query_str
        or bool(fields["reply_to_source"])
        or has_batch_selector
    ):
        raise ValueError(
            f"{action_name} requires message_ids, query or reply_to_source"
        )

    if action_name in _USER_TARGET_MOD_ACTIONS and not (
        str(user or "").strip()
        or str(target or "").strip()
        or bool(user_list)
        or bool(pick_user_from)
        or bool(fields["users_from_reactions"])
        or bool(fields["users_from_silence"])
    ):
        raise ValueError(f"{action_name} requires non-empty user")

    if action_name == "telegram_member_invite" and not (
        str(user or "").strip() or user_list
    ):
        raise ValueError("telegram_member_invite requires non-empty user or users")
    if (
        action_name
        in {"telegram_channel_create", "telegram_group_create", "telegram_chat_create"}
        and not title_str
    ):
        raise ValueError(f"{action_name} requires non-empty title")
    if (
        action_name == "telegram_chat_create"
        and not user_list
        and not str(user or "").strip()
    ):
        raise ValueError("telegram_chat_create requires at least one user")
    if action_name == "telegram_history_delete" and not str(target or "").strip():
        raise ValueError("telegram_history_delete requires non-empty target")
    if action_name == "telegram_dialog_folder_set" and folder_id is None:
        raise ValueError("telegram_dialog_folder_set requires non-empty folder_id")
    if action_name == "telegram_chat_username_set" and not username:
        raise ValueError("telegram_chat_username_set requires non-empty username")
    if action_name == "telegram_self_username_check" and not username:
        raise ValueError("telegram_self_username_check requires non-empty username")
    if (
        action_name in {"telegram_account_privacy_get", "telegram_account_privacy_set"}
        and not str(fields["key"] or "").strip()
    ):
        raise ValueError(f"{action_name} requires non-empty key")
    if (
        action_name == "telegram_account_privacy_set"
        and not str(fields["mode"] or "").strip()
    ):
        raise ValueError("telegram_account_privacy_set requires non-empty mode")
    if action_name == "telegram_account_content_settings_set" and (
        fields["sensitive_enabled"] is None
        and not str(fields["mode"] or operation or "").strip()
    ):
        raise ValueError(
            "telegram_account_content_settings_set requires sensitive_enabled or mode"
        )
    if action_name == "telegram_account_ttl_set" and (
        fields["days"] is None or not str(fields["days"]).strip().lstrip("-").isdigit()
    ):
        raise ValueError("telegram_account_ttl_set requires numeric days")
    if action_name in {"telegram_message_pin", "telegram_message_unpin"} and not (
        message_ids_list or bool(fields["reply_to_source"])
    ):
        raise ValueError(
            f"{action_name} requires non-empty message_id, message_ids or reply_to_source"
        )
    if action_name == "telegram_messages_delete" and not message_ids_list:
        raise ValueError(
            f"{action_name} requires non-empty message_id or message_ids"
        )
    if action_name == "telegram_invite_link_edit" and not link:
        raise ValueError(f"{action_name} requires non-empty link")
    if action_name == "telegram_chat_avatar_set" and not (
        path or avatar_url or fields["use_reply_media"]
    ):
        raise ValueError(
            "telegram_chat_avatar_set requires path, avatar_url or use_reply_media=true"
        )
    if action_name == "telegram_chat_reactions_set":
        if not (
            reactions_mode
            or reaction_list
            or isinstance(fields["reactions_enabled"], bool)
        ):
            raise ValueError(
                "telegram_chat_reactions_set requires reactions_mode, reactions or reactions_enabled"
            )
    if action_name == "telegram_lookup" and not query_str:
        raise ValueError("telegram_lookup requires non-empty query")
    if action_name == "telegram_message_stats" and not (
        str(action.get("target") or "").strip() or str(target or "").strip()
    ):
        raise ValueError("telegram_message_stats requires non-empty target")
    if action_name == "telegram_message_translate" and not language:
        raise ValueError("telegram_message_translate requires non-empty language")
    if action_name == "telegram_topic_manage":
        operation = operation or "list"
        if operation not in _ALLOWED_TOPIC_OPS:
            raise ValueError(
                "telegram_topic_manage operation must be list/create/edit/rename/close/open/delete/hide/unhide"
            )
        if operation == "create" and not title_str:
            raise ValueError(
                "telegram_topic_manage create requires non-empty title"
            )
        if operation != "list" and operation != "create" and not topic_ref:
            raise ValueError(
                f"telegram_topic_manage {operation} requires topic_id or topic title"
            )
    if action_name == "telegram_message_pin_batch":
        operation = operation or "pin"
        if operation not in {"pin", "unpin"}:
            raise ValueError(
                "telegram_message_pin_batch operation must be pin/unpin"
            )
    if action_name == "telegram_poll":
        if not str(fields["question"] or "").strip():
            raise ValueError("telegram_poll requires non-empty question")
        if not fields["options"] or len(fields["options"]) < 2:
            raise ValueError("telegram_poll requires at least 2 options")
    return operation


def build_normalized_action_payload(
    *,
    action: Dict[str, Any],
    allowed_properties: Iterable[str],
    action_name: str,
    fields: Dict[str, Any],
    target: str,
    user: str,
    text_value: str,
    code: str,
    caption: str,
    path: str,
    path_list: List[str],
    text_items: List[str],
    user_list: List[str],
    reaction_list: List[str],
    only_fields_list: List[str],
    queries_list: List[str],
    message_ids_list: List[int],
    folder_id: Optional[int],
    operation: str,
    inferred_module_search: bool,
    skip_current_chat_bool: bool,
    prefer_files_bool: bool,
    reply_options: Dict[str, Any],
    batch_options: Dict[str, Any],
    parallel_repeat_bool: bool,
) -> Dict[str, Any]:
    allowed_set = set(allowed_properties)

    def _opt_bool(key: str, default: Optional[bool] = None) -> Optional[bool]:
        val = fields.get(key)
        return val if isinstance(val, bool) else default

    def _req_bool(key: str, default: bool = False) -> bool:
        val = fields.get(key)
        return bool(val) if isinstance(val, bool) else default

    payload = {
        **{
            k: v
            for k, v in action.items()
            if k in allowed_set and not k.startswith("_")
        },
        "action": action_name,
        "target": (target or "current_chat").strip() or "current_chat",
        "user": (user or "").strip(),
        "text": text_value,
        "code": code,
        "texts": text_items,
        "path": path,
        "paths": path_list,
        "filename": (fields["filename"] or "").strip(),
        "caption": caption,
        "summary": (fields["summary"] or "").strip(),
        "phone": (fields["phone"] or "").strip(),
        "first_name": (fields["first_name"] or "").strip(),
        "last_name": (fields["last_name"] or "").strip(),
        "title": (fields["title"] or "").strip(),
        "about": (fields["about"] or "").strip(),
        "query": (fields["query"] or "").strip(),
        "queries": queries_list,
        "search_mode": (
            (fields["search_mode"] or "").strip()
            if isinstance(fields["search_mode"], str)
            else ""
        ),
        "module_search": inferred_module_search,
        "skip_current_chat": skip_current_chat_bool,
        "prefer_files": prefer_files_bool,
        "question": (fields["question"] or "").strip(),
        "explanation": (fields["explanation"] or "").strip(),
        "deliver_target": (fields["deliver_target"] or "").strip(),
        "source_target": (fields["source_target"] or "").strip(),
        "pick_user_from": (fields["pick_user_from"] or "").strip(),
        "pick_strategy": (fields["pick_strategy"] or "").strip().lower(),
        "operation": operation,
        "topic_id": str(fields["topic_id"] or "").strip(),
        "folder_id": folder_id,
        "rank": (fields["rank"] or "").strip(),
        "link": (fields["link"] or "").strip(),
        "username": (fields["username"] or "").strip(),
        "key": (fields["key"] or "").strip(),
        "mode": (fields["mode"] or "").strip(),
        "scope": (fields["scope"] or "").strip(),
        "hash": parse_optional_int(fields["hash"]),
        "days": parse_optional_int(fields["days"]),
        "avatar_url": (fields["avatar_url"] or "").strip(),
        "url": str(fields["raw_url"]).strip()
        if isinstance(fields["raw_url"], str)
        else "",
        "download": _req_bool("download", False),
        "reaction": (fields["reaction"] or "").strip(),
        "reactions": reaction_list,
        "reactions_mode": (fields["reactions_mode"] or "").strip().lower(),
        "options": (
            fields["options"]
            if action_name in _OPTIONS_AS_GIVEN or action_name in _OPTIONS_VOTE
            else [
                item.strip()
                for item in (fields["options"] or [])
                if isinstance(item, str) and item.strip()
            ]
        ),
        "users": user_list,
        "message_ids": message_ids_list,
        "rights": fields["rights"] or {},
        "permissions": fields["permissions"] or {},
        "request_needed": _opt_bool("request_needed"),
        "revoked": _opt_bool("revoked"),
        "one_time": _opt_bool("one_time"),
        "forum_enabled": _opt_bool("forum_enabled"),
        "reactions_enabled": _opt_bool("reactions_enabled"),
        "sensitive_enabled": _opt_bool("sensitive_enabled"),
        "admins_only": _req_bool("admins_only", False),
        "separate_messages": _req_bool("separate_messages", False),
        "just_clear": _opt_bool("just_clear"),
        "use_reply_media": _opt_bool("use_reply_media"),
        "random_reaction": _opt_bool("random_reaction"),
        "remove_reaction": _opt_bool("remove_reaction"),
        "users_from_reactions": _req_bool("users_from_reactions", False),
        "users_from_silence": _req_bool("users_from_silence", False),
        "language": (fields["language"] or "").strip(),
        "schedule_date": (
            str(fields["schedule_date"]).strip()
            if fields["schedule_date"] is not None
            else ""
        ),
        "schedule_in_seconds": parse_optional_int(fields["schedule_in_seconds"]),
        "schedule_in_minutes": parse_optional_int(fields["schedule_in_minutes"]),
        "schedule_in_hours": parse_optional_int(fields["schedule_in_hours"]),
        "reply_with_translation": _req_bool("reply_with_translation", False),
        "anonymous": _req_bool("anonymous", True),
        "multiple_choice": _req_bool("multiple_choice", False),
        "quiz": _req_bool("quiz", False),
        "share_phone": _req_bool("share_phone", False),
        "reveal_sensitive": _req_bool("reveal_sensitive", False),
        "only_fields": only_fields_list,
        "include_bots": _req_bool("include_bots", False),
        "include_self": _req_bool("include_self", False),
        "until_date": fields["until_date"],
        "expire_date": fields["expire_date"],
        "expire_in_seconds": parse_optional_int(fields["expire_in_seconds"]),
        "usage_limit": parse_optional_int(fields["usage_limit"]),
        "limit": parse_optional_int(fields["limit"]),
        "message_scan_limit": parse_optional_int(fields["message_scan_limit"]),
        "participant_limit": parse_optional_int(fields["participant_limit"]),
        "top": parse_optional_int(fields["top"]),
        "reply_to_source": _opt_bool("reply_to_source"),
        "skip_output": _req_bool("skip_output", False),
        "timeout": parse_optional_int(fields["timeout"]),
        "force_document": _opt_bool("force_document"),
        "voice_note": _req_bool("voice_note", False),
        "video_note": _req_bool("video_note", False),
        "supports_streaming": _req_bool("supports_streaming", False),
        "repeat": parse_optional_int(fields["repeat"]),
        "parallel_repeat": parallel_repeat_bool,
        "parallel_limit": parse_optional_int(fields["parallel_limit"]),
        "notify": _req_bool("notify", False),
        "notify_explicit": isinstance(fields["notify"], bool),
        "link_preview": _opt_bool("link_preview"),
        "reply_text": (fields["reply_text"] or "").strip(),
        "reply_count": reply_options["reply_count"],
        "reply_min": reply_options["reply_min"],
        "reply_max": reply_options["reply_max"],
        "reply_all": reply_options["reply_all"],
        "batch_count": batch_options["count"],
        "batch_min": batch_options["min_count"],
        "batch_max": batch_options["max_count"],
        "batch_all": batch_options["all_matches"],
    }
    for key in _ABSENT_MEANS_UNCHANGED:
        if fields.get(key) is None:
            payload.pop(key, None)
    return payload
