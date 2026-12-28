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
    decoder = json.JSONDecoder()
    kept_fences: list[tuple[int, int]] = []
    if "```" in cleaned:
        out_parts: list[str] = []
        out_len = 0
        pos = 0
        while True:
            open_idx = cleaned.find("```", pos)
            if open_idx == -1:
                out_parts.append(cleaned[pos:])
                break
            close_idx = cleaned.find("```", open_idx + 3)
            if close_idx == -1:
                out_parts.append(cleaned[pos:])
                break
            inner = cleaned[open_idx + 3 : close_idx]
            body = inner
            if body[:4].lower() == "json" and (len(body) == 4 or body[4] in " \t\r\n{"):
                body = body[4:]
            body = body.strip()
            drop = False
            if body.startswith("{"):
                try:
                    obj, end = decoder.raw_decode(body)
                except (ValueError, TypeError):
                    obj, end = None, 0
                if (
                    isinstance(obj, dict)
                    and (obj.get("action") or obj.get("telegram_action"))
                    and not body[end:].strip()
                ):
                    drop = True
            prefix = cleaned[pos:open_idx]
            out_parts.append(prefix)
            out_len += len(prefix)
            if not drop:
                fence = cleaned[open_idx : close_idx + 3]
                out_parts.append(fence)
                kept_fences.append((out_len, out_len + len(fence)))
                out_len += len(fence)
            pos = close_idx + 3
        cleaned = "".join(out_parts)
    for match in reversed(list(re.finditer(r"\{", cleaned))):
        start = match.start()
        if any(fs <= start < fe for fs, fe in kept_fences):
            continue
        with contextlib.suppress(ValueError, TypeError):
            obj, end = decoder.raw_decode(cleaned, start)
            if isinstance(obj, dict) and (
                obj.get("action") or obj.get("telegram_action")
            ):
                cleaned = cleaned[:start] + cleaned[end:]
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

    decoder = json.JSONDecoder()
    send_tags = ("chat.interact", "message.send", "telegram_send", "telegram_chat", "interact", "send")
    parts: list[str] = []
    pos = 0
    replaced = False
    while True:
        match = re.search(r'\{\s*"action"\s*:', text[pos:])
        if not match:
            break
        start = pos + match.start()
        try:
            data, end = decoder.raw_decode(text, start)
        except (ValueError, TypeError):
            pos = pos + match.end()
            continue
        if isinstance(data, dict):
            act = str(data.get("action") or "").lower()
            if any(k in act for k in send_tags):
                extracted = data.get("text") or data.get("message")
                if extracted and isinstance(extracted, str):
                    before = text[pos:start].strip()
                    if before:
                        parts.append(before)
                    parts.append(extracted.strip())
                    pos = end
                    replaced = True
                    continue
        pos = end
    if replaced:
        tail = text[pos:].strip()
        if tail:
            parts.append(tail)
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
