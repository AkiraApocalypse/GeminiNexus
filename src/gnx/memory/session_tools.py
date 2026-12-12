"""Свои триггеры скользящего окна и сжатие рабочей сессии."""

from __future__ import annotations

import re
from typing import Iterable, List, Optional, Tuple


def _parse_trigger_spec(raw: str) -> Tuple[bool, bool, str]:
    s = str(raw or "").strip()
    unlimited = False
    is_regex = False
    if s[:5].lower() == "hard:":
        unlimited = True
        s = s[5:].lstrip()
    if s[:3].lower() == "re:":
        is_regex = True
        s = s[3:].strip()
    elif s[:6].lower() == "regex:":
        is_regex = True
        s = s[6:].strip()
    return unlimited, is_regex, s


def validate_and_normalize_trigger(raw: str) -> str:
    s = str(raw or "").strip()
    if len(s) < 2:
        raise ValueError("Триггер не может быть короче 2 символов.")
    unlimited, is_regex, body = _parse_trigger_spec(s)
    if len(body) < 2:
        raise ValueError("Шаблон триггера не может быть короче 2 символов.")
    if is_regex:
        try:
            re.compile(body, re.IGNORECASE)
        except (re.error, OverflowError, RecursionError) as exc:
            raise ValueError(f"Некорректное регулярное выражение: {exc}") from exc
        norm = f"re:{body}"
    else:
        norm = body
    return f"hard:{norm}" if unlimited else norm


def split_trigger_inputs(raw: str) -> List[str]:
    text = str(raw or "")
    if not text.strip():
        return []

    raw_segments: List[str] = []
    buf: List[str] = []
    depth_paren = 0
    depth_bracket = 0
    depth_brace = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == ",":
                buf.append(",")
                i += 2
                continue
            buf.append(ch)
            buf.append(nxt)
            i += 2
            continue
        if ch == "(":
            depth_paren += 1
        elif ch == ")" and depth_paren > 0:
            depth_paren -= 1
        elif ch == "[":
            depth_bracket += 1
        elif ch == "]" and depth_bracket > 0:
            depth_bracket -= 1
        elif ch == "{":
            depth_brace += 1
        elif ch == "}" and depth_brace > 0:
            depth_brace -= 1

        at_top = depth_paren == 0 and depth_bracket == 0 and depth_brace == 0
        if at_top and ch in {",", "\n"}:
            seg = "".join(buf).strip()
            if seg:
                raw_segments.append(seg)
            buf.clear()
        else:
            buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        raw_segments.append(tail)

    out: List[str] = []
    for seg in raw_segments:
        _, is_regex, _ = _parse_trigger_spec(seg)
        if not is_regex and "|" in seg:
            for part in seg.split("|"):
                cleaned = part.strip()
                if cleaned:
                    out.append(cleaned)
        else:
            out.append(seg)
    return out


def parse_comma_triggers(raw: str) -> List[str]:
    result: List[str] = []
    seen = set()
    for cand in split_trigger_inputs(raw):
        try:
            norm = validate_and_normalize_trigger(cand)
        except ValueError:
            continue
        key = norm.lower()
        if key not in seen:
            seen.add(key)
            result.append(norm)
    return result


def format_comma_triggers(triggers: Iterable[str]) -> str:
    formatted: List[str] = []
    for raw in triggers or ():
        item = str(raw or "").strip()
        if not item:
            continue
        _, is_regex, _ = _parse_trigger_spec(item)
        if not is_regex:
            item = item.replace(",", "\\,")
        formatted.append(item)
    return ", ".join(formatted)


def matches_custom_trigger(
    text: str,
    triggers: Iterable[str],
    *,
    default_max_len: int = 2500,
) -> Optional[Tuple[int, str]]:
    stripped = str(text or "").strip()
    if not stripped:
        return None
    low = stripped.lower()
    for idx, raw in enumerate(triggers or (), 1):
        if not isinstance(raw, str):
            continue
        raw_clean = raw.strip()
        if not raw_clean:
            continue
        unlimited, is_regex, body = _parse_trigger_spec(raw_clean)
        if not body:
            continue
        if not unlimited and len(stripped) > default_max_len:
            continue
        if is_regex:
            try:
                if re.search(body, stripped, re.IGNORECASE):
                    return idx, raw_clean
            except (re.error, OverflowError, RecursionError):
                continue
        else:
            if body.lower() in low:
                return idx, raw_clean
    return None


def parse_compact_args(raw_args: str, default_keep: int = 4) -> Tuple[int, str]:
    text = str(raw_args or "").strip()
    keep = max(1, min(15, int(default_keep)))
    pattern = r"(?:^|\s)(?:keep\s*=\s*|-(?:k|keep)\s+)(\d+)(?=\s|$)"
    m = re.search(pattern, text, re.IGNORECASE)
    if m:
        keep = max(1, min(15, int(m.group(1))))
        text = re.sub(pattern, " ", text, count=1, flags=re.IGNORECASE)
    clean_hint = re.sub(r"\s+", " ", text).strip()
    return keep, clean_hint


def build_compaction_prompt(older_messages: List[dict], focus_hint: str = "") -> str:
    formatted_turns = []
    for idx, msg in enumerate(older_messages or (), 1):
        if not isinstance(msg, dict):
            continue
        role = "Пользователь" if msg.get("role") == "user" else "Ассистент"
        content = str(msg.get("content") or "").strip()
        if not content:
            continue
        if len(content) > 3000:
            content = content[:3000].rstrip() + "\n...[обрезано]"
        formatted_turns.append(f"[{idx}] {role}: {content}")

    transcript = "\n\n".join(formatted_turns)
    lines = [
        "Ты сжимаешь историю рабочей ИИ-сессии перед её продолжением.",
        "Сформируй плотную, информативную и структурированную сводку на русском языке,",
        "сохраняя точные пути файлов, имена символов/команд, параметры, числа, ошибки и договорённости.",
        "Не придумывай фактов и не добавляй вступлений - верни только структурированную сводку.",
        "",
        "Обязательные разделы:",
        "1. Контекст и цель задачи",
        "2. Принятые решения и ключевые детали/файлы",
        "3. Важные факты и ограничения",
        "4. Текущий статус и открытые шаги",
    ]
    if focus_hint:
        lines.extend(["", f"Фокус сжатия от пользователя: {focus_hint}"])
    lines.extend(["", "История для сжатия:", "---", transcript, "---"])
    return "\n".join(lines)


def build_compacted_history(
    summary_text: str,
    recent_tail: List[dict],
    compressed_pairs: int,
    now_ts: int,
) -> List[dict]:
    ts = int(now_ts)
    pairs = max(1, int(compressed_pairs))
    anchor = {
        "role": "user",
        "type": "text",
        "content": f"[Контекст рабочей сессии - сжато {pairs} предыдущих пар диалога]",
        "date": ts,
    }
    summary = {
        "role": "model",
        "type": "text",
        "content": f"📋 [Сводка рабочей сессии ({pairs} пар)]:\n{str(summary_text or '').strip()}",
        "date": ts,
    }
    return [anchor, summary, *list(recent_tail or ())]


def history_char_len(messages: List[dict]) -> int:
    total = 0
    for msg in messages or ():
        if isinstance(msg, dict):
            total += len(str(msg.get("content") or ""))
    return total
