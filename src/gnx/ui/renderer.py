"""Шаблон заголовка ответа и обрезка HTML, безопасная для Telegram."""

from __future__ import annotations

import re
from typing import Callable, Dict, Optional


def _extract_placeholder_tokens(raw: str, is_live: bool) -> str:
    marker = "{final:"
    out_parts = []
    i = 0
    n = len(raw)
    while i < n:
        idx = raw.find(marker, i)
        if idx == -1:
            out_parts.append(raw[i:])
            break
        prefix = raw[i:idx]
        depth = 1
        j = idx + len(marker)
        while j < n and depth > 0:
            ch = raw[j]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if depth != 0:
            out_parts.append(raw[idx:])
            break
        inner = raw[idx + len(marker) : j]
        if not is_live:
            out_parts.append(prefix)
            out_parts.append(inner)
        else:
            before_full = "".join(out_parts) + prefix
            after = raw[j + 1 :]
            at_line_start = (not before_full) or before_full.endswith("\n")
            at_line_end = (not after) or after.startswith("\n")
            if at_line_start and at_line_end:
                if after.startswith("\n"):
                    out_parts.append(prefix)
                    i = j + 2
                    continue
                if prefix.endswith("\n"):
                    out_parts.append(prefix[:-1])
                    i = j + 1
                    continue
                if out_parts and "".join(out_parts).endswith("\n") and not prefix:
                    out_parts.append("")
                    joined_prev = "".join(out_parts)
                    if joined_prev.endswith("\n"):
                        out_parts = [joined_prev[:-1]]
                    i = j + 1
                    continue
            out_parts.append(prefix)
        i = j + 1
    return "".join(out_parts)


def render_header_template(template: str, variables: Dict[str, object], *, is_live: bool = False) -> str:
    raw = str(template or "").replace("\\n", "\n")
    expanded = _extract_placeholder_tokens(raw, is_live=is_live)

    def _repl(match):
        key = match.group(1)
        if key in variables:
            return str(variables[key])
        return match.group(0)

    rendered = re.sub(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}", _repl, expanded)
    if is_live and not str(variables.get("divider") or "") and "{divider}" in expanded:
        cleaned_lines = []
        raw_exp_lines = expanded.splitlines()
        out_lines = rendered.splitlines()
        for orig_line, new_line in zip(raw_exp_lines, out_lines):
            if "{divider}" in orig_line and not new_line.strip():
                continue
            cleaned_lines.append(new_line)
        rendered = "\n".join(cleaned_lines)
    return rendered


def default_rendered_len(html_text: str) -> int:
    if not html_text:
        return 0
    try:
        from herokutl.extensions import html as tg_html

        text, _ = tg_html.parse(str(html_text))
        return len(text)
    except Exception:
        return len(re.sub(r"<[^>]+>", "", str(html_text)))


def clamp_rendered_html(
    html_text: str,
    max_chars: int = 4000,
    *,
    rendered_len_fn: Optional[Callable[[str], int]] = None,
) -> str:
    len_fn = rendered_len_fn or default_rendered_len
    if len_fn(html_text) <= max_chars:
        return html_text

    excess = len_fn(html_text) - max_chars + 60
    cut_pos = max(100, len(html_text) - excess)

    last_lt = html_text.rfind("<", 0, cut_pos)
    last_gt = html_text.rfind(">", 0, cut_pos)
    if last_lt != -1 and last_lt > last_gt:
        cut_pos = last_lt

    last_tg_open = html_text.rfind("<tg-emoji", 0, cut_pos)
    last_tg_close = html_text.rfind("</tg-emoji>", 0, cut_pos)
    if last_tg_open != -1 and last_tg_open > last_tg_close:
        cut_pos = last_tg_open

    trimmed = html_text[:cut_pos].rstrip() + "\n\n<i>[часть страницы перенесена]</i>"

    open_tags = []
    for m in re.finditer(r"<(/)?([a-zA-Z0-9_-]+)[^>]*>", trimmed):
        is_close, tag_name = m.group(1), m.group(2).lower()
        if tag_name in ("br", "hr", "img"):
            continue
        if is_close:
            if open_tags and open_tags[-1] == tag_name:
                open_tags.pop()
        else:
            open_tags.append(tag_name)
    for tag in reversed(open_tags):
        trimmed += f"</{tag}>"
    return trimmed


_TG_ALLOWED_TAGS = {
    "b", "strong", "i", "em", "u", "ins", "s", "strike", "del",
    "code", "pre", "a", "tg-emoji", "tg-spoiler", "span",
}
_TG_TAG_RE = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9-]*)([^<>]*)>")


def _tg_tag_allowed(name: str, attrs: str) -> bool:
    if name not in _TG_ALLOWED_TAGS:
        return False
    if name == "span":
        return "tg-spoiler" in attrs
    if name == "tg-emoji":
        return bool(re.search(r'emoji-id\s*=\s*["\']?\d+', attrs))
    return True


def telegram_safe_html(html_text: str) -> str:
    text = str(html_text or "")
    tail = text.rfind("<")
    if tail != -1 and ">" not in text[tail:]:
        text = text[:tail]
    out = []
    stack = []
    pos = 0
    for m in _TG_TAG_RE.finditer(text):
        out.append(text[pos:m.start()])
        pos = m.end()
        closing, name, attrs = m.group(1) == "/", m.group(2).lower(), m.group(3)
        if not _tg_tag_allowed(name, attrs if not closing else ('class="tg-spoiler" emoji-id="0"')):
            out.append(m.group(0).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
            continue
        if not closing:
            out.append(m.group(0))
            stack.append(name)
            continue
        if name in stack:
            while stack:
                top = stack.pop()
                out.append(f"</{top}>")
                if top == name:
                    break
    out.append(text[pos:])
    out.extend(f"</{name}>" for name in reversed(stack))
    return "".join(out)


_BLOCKQUOTE_RE = re.compile(r"<blockquote[^>]*>((?:(?!<blockquote)[\s\S])*?)</blockquote>", re.IGNORECASE)


def flatten_blockquotes(html_text: str, bar: str = "┃ ") -> str:
    def _flat(match):
        inner = match.group(1).strip("\n")
        if "<pre" in inner.lower():
            return f"\n{inner}\n"
        lines = [ln for ln in inner.split("\n")]
        while lines and not lines[-1].strip():
            lines.pop()
        body = "\n".join(f"{bar}{ln}" if ln.strip() else ln for ln in lines)
        return f"\n<i>{body}</i>\n" if body else ""

    text = str(html_text or "")
    prev = None
    while prev != text:
        prev = text
        text = _BLOCKQUOTE_RE.sub(_flat, text)
    return re.sub(r"\n{3,}", "\n\n", text)
