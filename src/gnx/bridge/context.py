"""Мост: запомненные цели и цепочки действий."""

import re
import json
from herokutl import types as tg_types
from herokutl.utils import get_display_name, get_peer_id


class BridgeContextMixin:
    @staticmethod
    def _looks_like_codex_bridge_placeholder(text: str) -> bool:
        normalized = " ".join(str(text or "").strip().lower().split())
        if not normalized:
            return False
        prefixes = (
            "fetching ",
            "fetching telegram",
            "fetching full telegram",
            "looking up ",
            "checking ",
            "getting ",
            "retrieving ",
            "собираю ",
            "ищу ",
            "получаю ",
            "проверяю ",
        )
        blocked_markers = (
            "telegram bridge сейчас недоступен",
            "telegram bridge недоступен",
            "telegram bridge is unavailable",
            "telegram bridge is not available",
            "telegram bridge is disabled",
            "bridge denied",
            "bridge rejected",
            "telegram bridge rejected",
            "telegram bridge denied",
            "telegram bridge blocked",
            "could not send through bridge",
            "cannot send through bridge",
            "telegram sending is unavailable",
            "current mode does not allow sending",
            "actions through telegram are blocked",
            "telegram actions are blocked",
            "действия через telegram заблокированы",
            "действия через telegram bridge заблокированы",
            "бридж отклонил",
            "бридж не разрешает отправку",
            "bridge не разрешает эту операцию",
            "не разрешает эту операцию",
            "телеграм-отправка недоступна",
            "действие не пропускается",
            "модуль отклонил действие",
            "заблокированы текущим режимом",
            "blocked by the current mode",
            "blocked in the current mode",
            "forbidden by the current mode",
        )
        if any(marker in normalized for marker in blocked_markers):
            return True
        if "bridge" in normalized and any(
            marker in normalized
            for marker in (
                "отклоняет действие",
                "отклоняет отправку",
                "не могу отправить",
                "не может отправить",
                "не удалось отправить",
                "не пропускает действие",
                "rejects the action",
                "rejects sending",
                "cannot send",
                "could not send",
            )
        ):
            return True
        if len(normalized) > 220:
            return False
        return normalized.startswith(prefixes)

    @staticmethod
    def _cleanup_codex_bridge_target_phrase(value: str) -> str:
        raw = str(value or "").strip()
        if not raw:
            return ""
        raw = raw.strip(" \n\t\r\"'«»“”()[]{}.,;:!?")
        raw = re.sub(r"^(?:в|во|to)\s+", "", raw, flags=re.IGNORECASE)
        raw = re.sub(
            r"^(?:чат(?:е|у|а)?|канал(?:е|у|а)?|групп(?:е|у|а|ы)?|channel|chat|group)\s+",
            "",
            raw,
            flags=re.IGNORECASE,
        )
        raw = re.sub(r"\s+(?:пожалуйста|пж|pls|please)$", "", raw, flags=re.IGNORECASE)
        raw = raw.strip(" \n\t\r\"'«»“”()[]{}.,;:!?")
        return raw

    @staticmethod
    def _extract_codex_bridge_repeat_count(prompt_text: str) -> int:
        lower = str(prompt_text or "").lower()
        patterns = (
            r"(\d{1,4})\s*(?:раз|times|раза|разочек|разиков|разочков)",
            r"(?:тегни|тэгни|пингани|упомяни|отметь|mention|tag|ping)\s+\S+\s+(\d{1,4})",
            r"(\d{1,4})\s*(?:соо|сообщ|messages?|msgs?)\b",
            r"по\s+(\d{1,4})\s*раз",
        )
        for pattern in patterns:
            match = re.search(pattern, lower)
            if match:
                val = int(match.group(1))
                if 2 <= val <= 200:
                    return val
        return 0

    @staticmethod
    def _looks_like_codex_bridge_eval_payload(prompt_text: str) -> bool:
        raw = str(prompt_text or "").strip()
        if not raw:
            return False
        if re.fullmatch(
            r"```(?:python|py)?\s*[\s\S]+?\s*```", raw, flags=re.IGNORECASE
        ):
            return True
        candidate = re.sub(
            r"^\s*(?:me|current_chat|this_chat|here|reply_user|reply_sender)\s+(?=(?:from\s+[A-Za-z0-9_\.]+\s+import\b|import\s+[A-Za-z0-9_\.]+\b|await\b|print\(|for\b|while\b|if\b|def\b|class\b|return\b))",
            "",
            raw,
            flags=re.IGNORECASE,
        ).strip()
        first_line = next(
            (line.strip() for line in candidate.splitlines() if line.strip()), ""
        )
        if re.match(r"^from\s+[A-Za-z0-9_\.]+\s+import\b", first_line):
            return True
        if re.match(
            r"^import\s+[A-Za-z0-9_\.]+(?:\s+as\s+[A-Za-z_][A-Za-z0-9_]*)?$", first_line
        ):
            return True
        if re.match(r"^(?:await\b|print\(|return\b)", first_line):
            return True
        if re.match(r"^(?:for|while|if)\b.*:\s*$", first_line):
            return True
        if re.match(r"^(?:def|class)\s+[A-Za-z_][A-Za-z0-9_]*", first_line):
            return True
        lower = candidate.lower()
        return any(
            marker in lower
            for marker in (
                "from herokutl import",
                "import herokutl",
                "from herokutl import",
                "import herokutl",
                "from telethon import",
                "import telethon",
                "from hikkatl import",
                "import hikkatl",
                "await client.",
                "await utils.",
                "await message.",
                "client.send_message(",
                "client.send_file(",
                "utils.answer(",
                "button.inline(",
                "lookup(",
            )
        )

    @staticmethod
    def _looks_like_codex_bridge_eval_code(value: str) -> bool:
        code = str(value or "").strip()
        if not code:
            return False
        if "\n" in code:
            return True
        if re.fullmatch(r"[\d\s+\-*/%().]+", code):
            return True
        if any(
            marker in code
            for marker in (
                "await ",
                "print(",
                "return ",
                "import ",
                "from ",
                "lambda ",
                "async ",
                "def ",
                "for ",
                "while ",
                "client",
                "message",
                "reply",
                "utils",
                "self",
                "db",
                "lookup",
                "main",
                "loader",
                "telethon",
                "herokutl",
            )
        ):
            return True
        if any(char in code for char in "()[]{}=:+-*/%\"'"):
            return True
        if " " not in code and not re.search(r"[А-Яа-яЁё]", code):
            return True
        return False

    @staticmethod
    def _cleanup_codex_bridge_eval_code(value: str) -> str:
        raw = str(value or "").strip()
        if not raw:
            return ""
        raw = re.sub(
            r"^\s*(?:me|current_chat|this_chat|here|reply_user|reply_sender)\s+(?=(?:from\s+[A-Za-z0-9_\.]+\s+import\b|import\s+[A-Za-z0-9_\.]+\b|await\b|print\(|for\b|while\b|if\b|def\b|class\b|return\b))",
            "",
            raw,
            flags=re.IGNORECASE,
        )
        fenced = re.fullmatch(
            r"```(?:python|py)?\s*([\s\S]+?)\s*```", raw, flags=re.IGNORECASE
        )
        if fenced:
            raw = fenced.group(1).strip()
        inline = re.fullmatch(r"`([^`\n]+)`", raw)
        if inline:
            raw = inline.group(1).strip()
        raw = re.sub(
            r"^\s*session\.(?:command|heroku|python)\.eval\s*[:=-]?\s*",
            "",
            raw,
            flags=re.IGNORECASE,
        )
        raw = re.sub(
            r"^\s*(?:heroku\s+)?\.(?:e|eval)\s+",
            "",
            raw,
            flags=re.IGNORECASE,
        )
        raw = re.sub(
            r"^\s*(?:через\s+)?(?:heroku\s+eval|heroku\s+\.e|хероку\s+eval|хероку\s+\.e)\s*[:=-]?\s*",
            "",
            raw,
            flags=re.IGNORECASE,
        )
        raw = re.sub(
            r"^\s*(?:код|code|python)\s*[:=-]\s*",
            "",
            raw,
            flags=re.IGNORECASE,
        )
        raw = re.sub(
            r"\s+(?:через|via)\s+(?:тг\s*)?бридж\s*$",
            "",
            raw,
            flags=re.IGNORECASE,
        )
        raw = re.sub(
            r"\s+(?:в|во|to)\s+(?:текущ\w+|эт(?:от|ом|у|а|ой)|this|current)\s+(?:чат\w*|сат\w*|канал\w*|групп\w*|chat\w*|channel\w*|group\w*)\s*$",
            "",
            raw,
            flags=re.IGNORECASE,
        )
        return raw.strip()

    @staticmethod
    def _normalize_codex_bridge_eval_imports(code: str) -> str:
        raw = str(code or "")
        if not raw:
            return ""
        normalized_lines = []
        for line in raw.splitlines():
            updated = re.sub(
                r"^(\s*)from\s+(?:telethon|hikkatl|herokutl)(\.[A-Za-z0-9_\.]+)?\s+import\s+",
                lambda match: f"{match.group(1)}from herokutl{match.group(2) or ''} import ",
                line,
                flags=re.IGNORECASE,
            )
            updated = re.sub(
                r"^(\s*)import\s+(telethon|hikkatl|herokutl)(?:\s+as\s+([A-Za-z_][A-Za-z0-9_]*))?\s*$",
                lambda match: (
                    f"{match.group(1)}import herokutl as {match.group(3) or match.group(2)}"
                ),
                updated,
                flags=re.IGNORECASE,
            )
            normalized_lines.append(updated)
        return "\n".join(normalized_lines).strip()

    def _extract_codex_bridge_eval_code(self, prompt_text: str) -> str:
        text = str(prompt_text or "").strip()
        if not text:
            return ""
        code_like_payload = self._looks_like_codex_bridge_eval_payload(text)
        if not code_like_payload:
            return ""
        if code_like_payload:
            lower = text.lower()
            runtime_markers = (
                "herokutl",
                "herokutl",
                "telethon",
                "hikkatl",
                "client.",
                "message.",
                "utils.",
                "loader",
                "self.",
                "db.",
                "lookup(",
            )
            if not any(marker in lower for marker in runtime_markers):
                return ""
        fenced = re.search(
            r"```(?:python|py)?\s*([\s\S]+?)\s*```", text, flags=re.IGNORECASE
        )
        if fenced:
            return self._normalize_codex_bridge_eval_imports(
                self._cleanup_codex_bridge_eval_code(fenced.group(1))
            )
        inline = re.search(r"`([^`\n]{1,3900})`", text)
        if inline:
            candidate = self._normalize_codex_bridge_eval_imports(
                self._cleanup_codex_bridge_eval_code(inline.group(1))
            )
            if candidate:
                return candidate
        for pattern in (
            r"(?:^|\n)\s*session\.(?:command|heroku|python)\.eval\s*(?P<code>[\s\S]+)$",
            r"(?:^|\n)\s*(?:heroku\s+)?\.(?:e|eval)\s+(?P<code>[\s\S]+)$",
            r"(?:выполни|выполнить|запусти|используй|использовать|run|execute|use)\s+(?:через\s+)?(?:heroku\s+)?\.(?:e|eval)\s*(?P<code>[\s\S]+)$",
            r"(?:через|команд(?:ой|у)|via|with)\s+(?:heroku\s+)?\.(?:e|eval)\s*(?::|-)?\s*(?P<code>[\s\S]+)$",
            r"(?:через|via)\s+heroku\s+eval\s*(?::|-)?\s*(?P<code>[\s\S]+)$",
        ):
            match = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
            if not match:
                continue
            candidate = self._cleanup_codex_bridge_eval_code(match.group("code"))
            if candidate and self._looks_like_codex_bridge_eval_code(candidate):
                return self._normalize_codex_bridge_eval_imports(candidate)
        if code_like_payload:
            candidate = self._normalize_codex_bridge_eval_imports(
                self._cleanup_codex_bridge_eval_code(text)
            )
            if candidate and self._looks_like_codex_bridge_eval_code(candidate):
                return candidate
        return ""

    @staticmethod
    def _extract_codex_bridge_send_text(prompt_text: str) -> str:
        text = str(prompt_text or "").strip()
        if not text:
            return ""
        for pattern in (
            r'"([^"\n]{1,1000})"',
            r"«([^»\n]{1,1000})»",
            r"“([^”\n]{1,1000})”",
            r"「([^」\n]{1,1000})」",
            r"'([^'\n]{1,1000})'",
        ):
            match = re.search(pattern, text)
            if match:
                return match.group(1).strip()
        return ""

    @staticmethod
    def _looks_like_codex_bridge_accidental_text_path(value: str) -> bool:
        raw = str(value or "").strip()
        if not raw:
            return False
        if raw.startswith("@"):
            return True
        if any(sep in raw for sep in ("/", "\\", "~/", "./", "../")):
            return False
        if re.fullmatch(r"[A-Za-z0-9_]{3,64}", raw):
            return True
        return False

    def _get_codex_reply_user_ref(
        self, reply_context: dict | None, chat_id: int | None = None
    ) -> str:
        context = reply_context or {}
        username = str(context.get("username") or "").strip().lstrip("@")
        if username:
            return f"@{username}"
        peer_id = str(context.get("peer_id") or "").strip()
        if peer_id:
            return peer_id
        if chat_id is not None:
            if context:
                return ""
            state = self._get_codex_state_for_chat(chat_id)
            fallback_ref = str(state.get("last_bridge_user_ref") or "").strip()
            if fallback_ref:
                return fallback_ref
        return ""

    def _remember_codex_bridge_user_ref(
        self,
        chat_id: int,
        *,
        ref: str = "",
        peer_id: str = "",
        username: str = "",
        name: str = "",
    ):
        ref_value = str(ref or "").strip()
        peer_id_value = str(peer_id or "").strip()
        username_value = str(username or "").strip().lstrip("@")
        name_value = str(name or "").strip()
        if not ref_value:
            if username_value:
                ref_value = f"@{username_value}"
            elif peer_id_value:
                ref_value = peer_id_value
        if not ref_value:
            return
        self._save_codex_state_for_chat(
            chat_id,
            last_bridge_user_ref=ref_value,
            last_bridge_user_id=peer_id_value,
            last_bridge_user_username=username_value,
            last_bridge_user_name=name_value,
        )

    def _remember_codex_bridge_user(self, chat_id: int, entity):
        if not isinstance(entity, tg_types.User):
            return
        peer_id = str(int(get_peer_id(entity)))
        username = str(getattr(entity, "username", None) or "").strip().lstrip("@")
        ref = f"@{username}" if username else peer_id
        self._remember_codex_bridge_user_ref(
            chat_id,
            ref=ref,
            peer_id=peer_id,
            username=username,
            name=get_display_name(entity) or "",
        )

    def _remember_codex_bridge_user_batch(
        self, chat_id: int, entities: list, *, state_prefix: str = "last_bridge_batch"
    ):
        refs = []
        names = []
        ids = []
        for entity in entities or []:
            if not isinstance(entity, tg_types.User):
                continue
            peer_id = str(int(get_peer_id(entity)))
            username = str(getattr(entity, "username", None) or "").strip().lstrip("@")
            ref = f"@{username}" if username else peer_id
            refs.append(ref)
            ids.append(peer_id)
            names.append(get_display_name(entity) or "")
        if not refs:
            return
        self._save_codex_state_for_chat(
            chat_id,
            **{
                f"{state_prefix}_refs": refs,
                f"{state_prefix}_ids": ids,
                f"{state_prefix}_names": names,
            },
        )

    def _get_codex_bridge_user_batch_refs(
        self, chat_id: int, *, state_prefix: str = "last_bridge_batch"
    ) -> list[str]:
        state = self._get_codex_state_for_chat(chat_id)
        refs = state.get(f"{state_prefix}_refs")
        if not isinstance(refs, list):
            return []
        result = []
        seen = set()
        for item in refs:
            ref = str(item or "").strip()
            if ref and ref not in seen:
                seen.add(ref)
                result.append(ref)
        return result

    def _get_codex_bridge_message_batch_refs(
        self, chat_id: int, *, state_prefix: str = "last_bridge_messages"
    ) -> list[tuple[int, int]]:
        state = self._get_codex_state_for_chat(chat_id)
        refs = state.get(f"{state_prefix}_refs")
        result = []
        seen = set()
        if isinstance(refs, list):
            for item in refs:
                raw = str(item or "").strip()
                if not raw:
                    continue
                if ":" in raw:
                    peer_raw, message_raw = raw.split(":", 1)
                else:
                    peer_raw, message_raw = "", raw
                if not message_raw.strip().lstrip("-").isdigit():
                    continue
                peer_id = int(peer_raw) if peer_raw.strip().lstrip("-").isdigit() else 0
                message_id = int(message_raw)
                key = (peer_id, message_id)
                if message_id and key not in seen:
                    seen.add(key)
                    result.append(key)
        if result:
            return result
        peer_ids = state.get(f"{state_prefix}_peer_ids")
        message_ids = state.get(f"{state_prefix}_message_ids")
        if not isinstance(peer_ids, list) or not isinstance(message_ids, list):
            return []
        for peer_raw, message_raw in zip(peer_ids, message_ids):
            try:
                peer_id = int(peer_raw or 0)
                message_id = int(message_raw or 0)
            except Exception:
                continue
            key = (peer_id, message_id)
            if message_id and key not in seen:
                seen.add(key)
                result.append(key)
        return result

    def _remember_codex_bridge_message_batch(
        self,
        chat_id: int,
        items: list,
        *,
        state_prefix: str = "last_bridge_messages",
    ):
        refs = []
        message_ids = []
        peer_ids = []
        for item in items or []:
            if not isinstance(item, dict):
                continue
            peer = item.get("peer")
            message = item.get("message")
            message_id = int(getattr(message, "id", 0) or 0)
            if not message_id:
                continue
            try:
                peer_id = int(get_peer_id(peer))
            except Exception:
                peer_id = 0
            refs.append(f"{peer_id}:{message_id}" if peer_id else str(message_id))
            message_ids.append(message_id)
            peer_ids.append(peer_id)
        if not refs:
            return
        self._save_codex_state_for_chat(
            chat_id,
            **{
                f"{state_prefix}_refs": refs,
                f"{state_prefix}_message_ids": message_ids,
                f"{state_prefix}_peer_ids": peer_ids,
            },
        )

    def _remember_codex_bridge_last_reactor_action(
        self, chat_id: int, action: dict | None
    ):
        current = dict(action or {})
        if not current:
            return
        allowed_keys = {
            "action",
            "target",
            "source_target",
            "query",
            "reply_to_source",
            "message_ids",
            "limit",
            "batch_count",
            "batch_min",
            "batch_max",
            "batch_all",
            "reaction",
            "reactions",
            "users_from_reactions",
            "user",
            "users",
        }
        snapshot = {}
        for key in allowed_keys:
            value = current.get(key)
            if isinstance(value, list):
                snapshot[key] = list(value)
            elif isinstance(value, dict):
                snapshot[key] = dict(value)
            elif value is not None:
                snapshot[key] = value
        if snapshot:
            self._save_codex_state_for_chat(chat_id, last_reactor_action=snapshot)

    def _should_auto_wrap_codex_action_in_smart_flow(
        self,
        action_name: str,
        action: dict | None,
        request_text: str = "",
    ) -> bool:
        prepared = dict(action or {})
        canonical = self._normalize_codex_tg_action_name(action_name)
        if not canonical or canonical == "telegram_smart_flow":
            return False
        if prepared.get("_disable_followup") or prepared.get("_disable_smartflow_auto"):
            return False
        if prepared.get("_smartflow_auto"):
            return False
        if canonical not in type(self)._CODEX_TG_ACTION_DISPATCH:
            return False
        if canonical in {
            "telegram_bridge_actions_list",
            "telegram_typing_send",
            "telegram_draft_clear",
            "telegram_poll_vote",
        }:
            return False
        for key in ("data", "data_items"):
            if prepared.get(key):
                return False
        try:
            json.dumps(prepared, ensure_ascii=False)
        except Exception:
            return False

        lower = str(request_text or "").lower()
        force_markers = (
            "smartflow",
            "smart flow",
            "смартфло",
            "смарт фло",
            "цепоч",
            "пайплайн",
            "pipeline",
            "workflow",
            "несколько action",
            "несколько действий",
            "много action",
            "много действий",
        )
        if any(marker in lower for marker in force_markers):
            return True

        multi_step_markers = (
            "сначала",
            "потом",
            "затем",
            "после этого",
            "дальше",
            "одновременно",
            "паралл",
            "собери",
            "проанализ",
            "анализ",
            "найди",
            "поищи",
            "и кинь",
            "и скинь",
            "и отправ",
            "и перешли",
            "и удали",
            "и постав",
            "и замуть",
            "и забань",
            "and send",
            "and forward",
            "and delete",
            "and react",
            "then",
            "after that",
            "parallel",
        )
        if any(marker in lower for marker in multi_step_markers):
            return True

        if canonical in {
            "telegram_user_analysis",
            "telegram_chat_analysis",
            "telegram_message_stats",
            "telegram_participants_list",
            "telegram_user_common_chats",
            "telegram_chat_owner",
        }:
            return True

        if canonical in {"telegram_message_search", "telegram_global_search"} and (
            bool(prepared.get("module_search"))
            or str(prepared.get("target") or "").strip().lower()
            in {"all", "all_chats", "all_dialogs", "dialogs", "everywhere"}
        ):
            return True

        return False

    def _wrap_codex_action_in_smart_flow(
        self,
        action_name: str,
        action: dict,
        *,
        request_text: str = "",
        reply_user_ref: str = "",
    ) -> tuple[dict, str]:
        step = {
            key: value
            for key, value in dict(action or {}).items()
            if not str(key).startswith("_")
        }
        step["action"] = action_name
        step.setdefault("save_as", "step_1")
        flow = {
            "action": "telegram_smart_flow",
            "target": "current_chat",
            "steps": [step],
            "max_steps": 1,
            "parallel_limit": 1,
            "summary": "",
            "_smartflow_auto": True,
            "_needs_ai_final": True,
            "_request_text": request_text,
            "_source_message_id": int((action or {}).get("_source_message_id") or 0),
            "_has_reply_context": bool((action or {}).get("_has_reply_context")),
        }
        reply_user_name = str((action or {}).get("_reply_user_name") or "").strip()
        if reply_user_ref:
            flow["_reply_user_ref"] = reply_user_ref
        if reply_user_name:
            flow["_reply_user_name"] = reply_user_name
        return flow, "telegram_smart_flow"
