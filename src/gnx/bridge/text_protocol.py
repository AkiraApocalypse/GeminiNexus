"""Мост для моделей без вызова инструментов: разбор действий из текста ответа."""

from __future__ import annotations

import contextlib
import json
import re
from typing import Any

from .catalog import CHATGPT_AGENT_OBSERVATION_LIMIT

BRIDGE_BOILERPLATE_LEAD_RE = re.compile(
    r"^\s*(?:готово|конечно|конешно|разумеется|ладно|окей|"
    r"звісно|гаразд|done|sure|alright|of\s+course|got\s+it|"
    r"fertig|nat[uü]rlich)"
    r"\s*[,.!:;—–\-…]+\s*",
    re.IGNORECASE,
)


def strip_bridge_boilerplate_lead(text: str) -> str:
    value = str(text or "")
    if not value.strip():
        return value
    stripped = value.lstrip()
    leading_ws = value[: len(value) - len(stripped)]
    match = BRIDGE_BOILERPLATE_LEAD_RE.match(stripped)
    if not match:
        return value
    remainder = stripped[match.end() :]
    body = remainder.strip()
    if len(body) < 25 or " " not in body:
        return value
    return leading_ws + remainder


def truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    text = str(value).strip().lower()
    return text in {
        "1",
        "true",
        "yes",
        "y",
        "on",
        "enable",
        "enabled",
        "да",
        "ага",
        "вкл",
    }


def coerce_positive_int(
    value: Any,
    default: int = 1,
    minimum: int = 1,
    maximum: int | None = 200,
) -> int:
    if value is None or value == "":
        return default
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    parsed = max(minimum, parsed)
    return min(parsed, maximum) if maximum is not None else parsed


def text_is_pure_bridge_json(text: str) -> bool:
    raw = str(text or "").strip()
    if not raw:
        return False
    stripped = raw
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped, flags=re.IGNORECASE)
        stripped = re.sub(r"\s*```$", "", stripped)
    stripped = stripped.strip()
    if not stripped.startswith("{"):
        return False
    try:
        obj, consumed = json.JSONDecoder().raw_decode(stripped)
    except Exception:
        return False
    if not isinstance(obj, dict):
        return False
    has_action = bool(
        obj.get("action")
        or (
            isinstance(obj.get("telegram_action"), dict)
            and obj["telegram_action"].get("action")
        )
    )
    if not has_action:
        return False
    tail = stripped[consumed:].strip()
    return len(tail) < 5


def strip_bridge_json_from_text(text: str) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    cleaned = raw
    if "```" in cleaned:
        cleaned = re.sub(
            r"```(?:json)?\s*\{[\s\S]*?\}\s*```", "", cleaned, flags=re.IGNORECASE
        )
    for match in reversed(list(re.finditer(r"\{", cleaned))):
        with contextlib.suppress(Exception):
            obj, consumed = json.JSONDecoder().raw_decode(cleaned[match.start() :])
            if isinstance(obj, dict) and (
                obj.get("action") or obj.get("telegram_action")
            ):
                cleaned = (
                    cleaned[: match.start()] + cleaned[match.start() + consumed :]
                )
                break
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def sanitize_raw_action_leak(text: str) -> str:
    if not text or "action" not in text:
        return text

    clean = str(text).strip()
    trimmed = re.sub(r"^```(?:json)?\s*", "", clean, flags=re.IGNORECASE)
    trimmed = re.sub(r"\s*```$", "", trimmed).strip()
    try:
        data = json.loads(trimmed)
        if isinstance(data, dict) and isinstance(data.get("action"), str):
            act = str(data.get("action") or "").lower()
            if any(k in act for k in ("chat.interact", "message.send", "telegram_send", "telegram_chat", "interact", "send")):
                extracted = data.get("text") or data.get("message")
                if extracted and isinstance(extracted, str):
                    return extracted.strip()
    except Exception:
        pass

    pattern = r'(\{[\s\r\n]*"action"[\s\r\n]*:[\s\r\n]*"[^"]+"[\s\S]*?\})'
    match = re.search(pattern, text)
    if match:
        try:
            data = json.loads(match.group(1))
            if isinstance(data, dict):
                act = str(data.get("action") or "").lower()
                if any(k in act for k in ("chat.interact", "message.send", "telegram_send", "telegram_chat", "interact", "send")):
                    extracted = data.get("text") or data.get("message")
                    if extracted and isinstance(extracted, str):
                        before = text[: match.start()].strip()
                        after = text[match.end() :].strip()
                        parts = [p for p in (before, extracted.strip(), after) if p]
                        return "\n\n".join(parts)
        except Exception:
            pass

    act_match = re.search(r'"action"\s*:\s*"([^"]+)"', text)
    if act_match:
        act = act_match.group(1).lower()
        if any(k in act for k in ("chat.interact", "message.send", "telegram_send", "telegram_chat", "interact", "send")):
            m = re.search(r'"(?:text|message)"\s*:\s*"([\s\S]*?)"\s*(?:,\s*"[a-zA-Z_]+"\s*:|\}\s*(?:```)?\s*$)', text)
            if m:
                extracted = m.group(1)
                extracted = extracted.replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")
                start_json = text.find("{")
                end_json = text.rfind("}")
                before = text[:start_json].strip() if start_json > 0 else ""
                after = text[end_json + 1 :].strip() if end_json != -1 and end_json + 1 < len(text) else ""
                after = re.sub(r"^\s*```\s*", "", after).strip()
                before = re.sub(r"\s*```(?:json)?\s*$", "", before).strip()
                parts = [p for p in (before, extracted.strip(), after) if p]
                return "\n\n".join(parts)

    return text


def truncate_observation_text(
    text: str, limit: int = CHATGPT_AGENT_OBSERVATION_LIMIT
) -> str:
    value = str(text or "").replace("\x00", "")
    if len(value) > limit:
        return value[: limit - 1].rstrip() + "…"
    return value


def get_agent_action_path(action: dict, default: str = "") -> str:
    if not isinstance(action, dict):
        return default
    for key in ("path", "file_path", "filepath", "file", "target_path"):
        value = str(action.get(key) or "").strip()
        if value:
            return value
    return default
